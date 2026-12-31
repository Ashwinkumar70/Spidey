import os, json, getpass, logging, webbrowser, sys
from threading import Lock
import numpy as np
from voice.stt_engine import FasterWhisperSTT
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from ai.brain import SpideyBrain
from ai.env_loader import load_dotenv_file
from ai.gemini_provider import GeminiProvider

load_dotenv_file()
from ai.openai_provider import OpenAIProvider
from ai.provider_manager import ProviderManager
from voice.config import VoiceConfigStore
from voice.mic_manager import MicrophoneManager
from voice.startup import WindowsStartupManager, listening_status
from voice.tts_engine import LocalTTSEngine
from voice.agent import DEFAULT_VOICE_HISTORY_PATH
from ai.orchestrator import Orchestrator
from windows_agent.action_planner import ActionPlanner
from windows_agent.executor import ActionExecutor, SETTINGS_PATH

BASE = 'http://127.0.0.1:8765'
KEY = os.getenv('OPENAI_API_KEY')
MODEL = os.getenv('OPENAI_MODEL','gpt-6.1-terra')
GEMINI_KEY = os.getenv('GEMINI_API_KEY')
GEMINI_MODEL = os.getenv('GEMINI_MODEL','gemini-3.5-flash-lite')
BRAIN = SpideyBrain(ProviderManager(
    openai=OpenAIProvider(api_key=KEY or '', default_model=MODEL),
    gemini=GeminiProvider(api_key=GEMINI_KEY or '', default_model=GEMINI_MODEL),
))
VOICE_CONFIG = VoiceConfigStore()
DICTATION = FasterWhisperSTT()
DICTATION_LOCK = Lock()
VOICE_STARTUP = WindowsStartupManager()
WINDOWS_PLANNER = ActionPlanner()
WINDOWS_EXECUTOR = ActionExecutor(settings_path=SETTINGS_PATH, gemini_provider=BRAIN.manager.gemini,
                                  nvidia_provider=BRAIN.manager.nvidia)
ORCHESTRATOR = Orchestrator(BRAIN, WINDOWS_PLANNER, WINDOWS_EXECUTOR, Path(__file__).parent / "ai/tasks.sqlite3")

def _sync_openai_from_module():
    # Keep module-level KEY/MODEL patches (e.g. in unit tests or CLI prompt) in sync with BRAIN
    BRAIN.manager.openai.api_key = KEY or ''
    BRAIN.manager.openai.default_model = MODEL
    BRAIN.manager.gemini.api_key = GEMINI_KEY or ''
    BRAIN.manager.gemini.default_model = GEMINI_MODEL
    if KEY and not GEMINI_KEY and BRAIN.manager.preferred_provider == 'gemini':
        BRAIN.manager.preferred_provider = 'openai'

def answer(q, lang, detail, history=None):
    _sync_openai_from_module()
    return BRAIN.reply(q=q, lang=lang or 'en', detail=bool(detail), history=history)

WEB_DIR = Path(__file__).resolve().parent / 'web'
# Only expose these assets. Public URLs remain stable for existing clients.
STATIC_FILES = {
    '/styles.css': (WEB_DIR / 'css/styles.css', 'text/css'),
    '/three.min.js': (WEB_DIR / 'vendor/three.min.js', 'application/javascript'),
    **{
        '/' + name: (WEB_DIR / 'js' / name, 'application/javascript')
        for name in ('core.js', 'markdown.js', 'app.js', 'mic.js', 'live_voice.js')
    },
}


class Handler(BaseHTTPRequestHandler):
    def reply(self,body,kind='text/plain',desktop=False):
        self.send_response(200)
        if desktop:
            self.send_header('X-Spidey-Provider', 'WindowsAgent')
            self.send_header('X-Spidey-Model', 'planner')
        self.send_header('Content-Type',kind+'; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('X-Content-Type-Options','nosniff')
        self.end_headers()
        self.wfile.write(body.encode())
    def do_GET(self):
        if self.headers.get('Host')!=BASE[7:]:
            return self.send_error(404)
        if self.path=='/':
            _sync_openai_from_module()
            st = BRAIN.manager.get_status()
            label = f"{st['provider']} · {st['model']}" if st['connected'] else 'Demo mode'
            return self.reply((WEB_DIR / 'index.html').read_text(encoding='utf8').replace('MODE_LABEL', escape(label)),'text/html')
        if self.path=='/status':
            _sync_openai_from_module()
            status = BRAIN.manager.get_status()
            status['version'] = '0.3'
            return self.reply(json.dumps(status), 'application/json')
        if self.path=='/metrics':
            return self.reply(json.dumps(BRAIN.metrics.summary()), 'application/json')
        if self.path=='/personalization':
            return self.reply(json.dumps(BRAIN.personalization.get_state()), 'application/json')
        if self.path=='/voice/status':
            mic = MicrophoneManager(device=VOICE_CONFIG.get().get('mic_device'))
            tts = LocalTTSEngine()
            try:
                voices = tts.list_voices()
            finally:
                tts.shutdown()
            vhist = []
            if DEFAULT_VOICE_HISTORY_PATH.is_file():
                try:
                    vhist = json.loads(DEFAULT_VOICE_HISTORY_PATH.read_text(encoding='utf8'))
                except Exception:
                    vhist = []
            return self.reply(json.dumps({
                'ok': True,
                'config': VOICE_CONFIG.get(),
                'startup': VOICE_STARTUP.get_status(),
                'listening': listening_status(),
                'microphones': mic.list_input_devices(),
                'voices': voices,
                'history': vhist[-10:] if isinstance(vhist, list) else [],
            }), 'application/json')
        if self.path=='/windows/status':
            WINDOWS_EXECUTOR.refresh_settings()
            return self.reply(json.dumps({
                'ok': True,
                'enabled': WINDOWS_EXECUTOR.permissions.enabled,
                'emergency_stopped': WINDOWS_EXECUTOR.permissions.emergency_stopped,
                'confirm_medium': WINDOWS_EXECUTOR.permissions.confirm_medium,
                'allowed_roots': [str(p) for p in WINDOWS_EXECUTOR.files.allowed_roots],
                'apps': WINDOWS_EXECUTOR.apps.list_discovered(),
                'audit': WINDOWS_EXECUTOR.audit.get_recent(25),
            }), 'application/json')
        if self.path in STATIC_FILES:
            target, content_type = STATIC_FILES[self.path]
            if target.is_file():
                return self.reply(target.read_text(encoding='utf8'), content_type)
        return self.send_error(404)
    def do_POST(self):
        if self.path not in ('/voice/prepare', '/voice/transcribe', '/task/status', '/ask', '/ask_stream', '/provider', '/test_connection', '/personalization', '/voice/config', '/voice/speech', '/voice/action', '/windows/action') or self.headers.get('Origin')!=BASE or self.headers.get('Host')!=BASE[7:]:
            return self.send_error(403)
        try:
            n=int(self.headers['Content-Length'])
            if self.path == '/voice/transcribe':
                if self.headers.get('Content-Type') != 'application/octet-stream' or n % 2 or not 3200 <= n <= 640000:
                    return self.send_error(400)
                raw = self.rfile.read(n)
                if len(raw) != n:
                    return self.send_error(400)
                if not DICTATION_LOCK.acquire(False):
                    return self.send_error(429)
                try:
                    cfg = VOICE_CONFIG.get()
                    DICTATION.set_model_size(cfg['stt_model'])
                    DICTATION.names = cfg.get('stt_names', '')
                    audio = np.frombuffer(raw, dtype='<i2').astype(np.float32) / 32768
                    result = DICTATION.transcribe(audio, language=cfg['stt_language'])
                    return self.reply(json.dumps({'ok': result.ok, 'text': result.text,
                                                  'language': result.language}), 'application/json')
                finally:
                    DICTATION_LOCK.release()
            limit = 512_000 if self.path == '/ask_stream' else 64_000
            if not 0 < n <= limit: raise ValueError
            d=json.loads(self.rfile.read(n))
            if not isinstance(d, dict):
                return self.send_error(400)
            if self.path in ('/provider', '/test_connection'):
                model = d.get('model')
                if model is not None and (not isinstance(model, str) or len(model) > 256 or
                                          any(not 32 <= ord(c) <= 126 for c in model)):
                    return self.send_error(400)
                if d.get('provider') not in (None, 'openai', 'gemini', 'ollama', 'nvidia', 'auto'):
                    return self.send_error(400)
        except (ValueError,KeyError,TypeError,AttributeError):
            return self.send_error(400)

        token = str(d.get('task_id') or '')[:96]
        if self.path == '/task/status':
            status = ORCHESTRATOR.status(token, cancel=d.get('cancel') is True)
            return self.reply(json.dumps(status), 'application/json')

        if self.path == '/voice/prepare':
            if not DICTATION_LOCK.acquire(False):
                return self.send_error(429)
            try:
                DICTATION.set_model_size(VOICE_CONFIG.get()['stt_model'])
                DICTATION.warm_up()
            finally:
                DICTATION_LOCK.release()
            return self.reply('{}', 'application/json')

        if self.path == '/voice/speech':
            from voice.neural import wav_bytes
            from voice.tts_engine import _clean_for_speech
            text = d.get('text')
            if not isinstance(text, str) or not 0 < len(text) <= 1200:
                return self.send_error(400)
            cfg = VOICE_CONFIG.get()
            try:
                sound = wav_bytes(_clean_for_speech(text), voice_id=cfg['tts_voice_id'],
                                  rate=cfg['tts_rate'], volume=cfg['tts_volume'])
            except Exception:
                return self.send_error(503, 'Local neural voice unavailable')
            self.send_response(200)
            self.send_header('Content-Type', 'audio/wav')
            self.send_header('Cache-Control', 'no-store')
            self.send_header('Content-Length', str(len(sound)))
            self.end_headers()
            try:
                self.wfile.write(sound)
            except ConnectionError:
                # Talking over a reply cancels any queued audio download.
                self.close_connection = True
            return

        if self.path == '/voice/config':
            cfg = VOICE_CONFIG.update(d)
            return self.reply(json.dumps({'ok': True, 'config': cfg}), 'application/json')

        if self.path == '/voice/action':
            act = d.get('action')
            if act == 'test_mic':
                mic = MicrophoneManager(device=VOICE_CONFIG.get().get('mic_device'))
                return self.reply(json.dumps(mic.test_microphone()), 'application/json')
            if act == 'test_speaker':
                cfg = VOICE_CONFIG.get()
                tts = LocalTTSEngine(rate=int(cfg.get('tts_rate', 175)), volume=float(cfg.get('tts_volume', 1.0)), voice_id=str(cfg.get('tts_voice_id', '')))
                try:
                    return self.reply(json.dumps(tts.test_speaker()), 'application/json')
                finally:
                    tts.shutdown()
            if act == 'set_startup':
                if not isinstance(d.get('enabled'), bool):
                    return self.send_error(400)
                enable = d['enabled']
                res = VOICE_STARTUP.enable() if enable else VOICE_STARTUP.disable()
                if res.get('ok'):
                    VOICE_CONFIG.update({'startup_enabled': bool(res.get('enabled'))})
                return self.reply(json.dumps(res), 'application/json')
            if act == 'toggle_mute':
                cfg = VOICE_CONFIG.update({'muted': not VOICE_CONFIG.get().get('muted', False)})
                return self.reply(json.dumps({'ok': True, 'config': cfg}), 'application/json')
            return self.send_error(400)

        if self.path == '/windows/action':
            act = d.get('action')
            if act == 'confirm':
                active_provider = BRAIN.manager.preferred_provider or 'openai'
                res = ORCHESTRATOR.confirm(
                    str(d.get('action_id', '')),
                    d.get('parameters') if isinstance(d.get('parameters'), dict) else None,
                    active_provider, 'chat',
                )
                return self.reply(json.dumps(res.to_dict()), 'application/json')
            if act == 'cancel':
                res = WINDOWS_EXECUTOR.cancel_action(str(d.get('action_id', '')))
                return self.reply(json.dumps(res.to_dict()), 'application/json')
            if act == 'set_config':
                try:
                    WINDOWS_EXECUTOR.update_settings(d)
                except (ValueError, OSError, RuntimeError):
                    return self.send_error(400, 'Could not save Windows control settings')
                return self.reply(json.dumps({'ok': True}), 'application/json')
            if act == 'clear_audit':
                WINDOWS_EXECUTOR.audit.clear()
                return self.reply(json.dumps({'ok': True}), 'application/json')
            if act == 'test_apps':
                return self.reply(json.dumps({'ok': True, 'apps': WINDOWS_EXECUTOR.apps.list_discovered()}), 'application/json')
            return self.send_error(400)

        if self.path == '/provider':
            _sync_openai_from_module()
            status = BRAIN.manager.set_provider(
                provider=d.get('provider'),
                model=d.get('model'),
                mode=d.get('mode'),
                auto_fallback=d.get('auto_fallback') if isinstance(d.get('auto_fallback'), bool) else None,
                fallback_provider=d.get('fallback_provider'),
            )
            status['version'] = '0.3'
            return self.reply(json.dumps(status), 'application/json')

        if self.path == '/test_connection':
            _sync_openai_from_module()
            res = BRAIN.manager.test_provider(d.get('provider'), d.get('model'))
            return self.reply(json.dumps(res), 'application/json')

        if self.path == '/personalization':
            action = d.get('action') or 'update_profile'
            if action == 'set_memory_enabled':
                state = BRAIN.personalization.set_memory_enabled(bool(d.get('enabled', True)))
                return self.reply(json.dumps({'ok': True, 'state': state}), 'application/json')
            if action == 'update_profile':
                state = BRAIN.personalization.update_profile(d.get('profile') if isinstance(d.get('profile'), dict) else d)
                return self.reply(json.dumps({'ok': True, 'state': state}), 'application/json')
            if action == 'add_memory':
                entry = BRAIN.personalization.add_memory(d.get('text', ''), d.get('category', 'preference'))
                if entry is None:
                    return self.send_error(400)
                return self.reply(json.dumps({'ok': True, 'entry': entry, 'state': BRAIN.personalization.get_state()}), 'application/json')
            if action == 'update_memory':
                ok = BRAIN.personalization.update_memory(str(d.get('id', '')), d.get('text', ''))
                if not ok:
                    return self.send_error(400)
                return self.reply(json.dumps({'ok': True, 'state': BRAIN.personalization.get_state()}), 'application/json')
            if action == 'delete_memory':
                ok = BRAIN.personalization.delete_memory(str(d.get('id', '')))
                return self.reply(json.dumps({'ok': ok, 'state': BRAIN.personalization.get_state()}), 'application/json')
            if action == 'clear_all':
                state = BRAIN.personalization.clear_all(reset_defaults=bool(d.get('reset_defaults', False)))
                return self.reply(json.dumps({'ok': True, 'state': state}), 'application/json')
            return self.send_error(400)

        try:
            q=d['q'].strip()
            attached = self.path == '/ask_stream' and (d.get('has_attachment') is True or q.startswith('[Attached file:'))
            if not q or len(q) > (37_000 if attached else 12_000): raise ValueError
            if not isinstance(d.get('mode', ''), (str, type(None))): raise ValueError
            if not isinstance(d.get('lang', ''), (str, type(None))): raise ValueError
        except (ValueError,KeyError,TypeError,AttributeError):
            return self.send_error(400)

        if self.path == '/ask_stream':
            _sync_openai_from_module()
            history = d.get('history') if isinstance(d.get('history'), list) else None
            tools_enabled = not attached and d.get('tools') is not False
            if tools_enabled:
                req, plan_err, act_res = ORCHESTRATOR.route(q, 'chat', d.get('session') or 'default', token)
                if req is None and plan_err:
                    return self.reply(plan_err, desktop=True)
                if req is not None:
                    if act_res.status == 'awaiting_confirmation' and act_res.confirmation:
                        payload = f"[[SPIDEY_CONFIRM:{json.dumps(act_res.confirmation, ensure_ascii=False)}]]"
                    else:
                        payload = act_res.message or plan_err or 'Done.'
                        if act_res.data.get('files'):
                            payload += '\n\n' + '\n'.join(f'- `{f}`' for f in act_res.data['files'][:10])
                        elif act_res.data.get('items'):
                            payload += '\n\n' + '\n'.join(f'- {item}' for item in act_res.data['items'])
                        elif act_res.data.get('windows'):
                            payload += '\n\n' + '\n'.join(f'- {w["title"]}' for w in act_res.data['windows'][:10])
                    self.send_response(200)
                    self.send_header('Content-Type', 'text/plain; charset=utf-8')
                    self.send_header('Cache-Control', 'no-store')
                    self.send_header('X-Spidey-Provider', 'WindowsAgent')
                    self.send_header('X-Spidey-Model', req.action_name)
                    self.end_headers()
                    self.wfile.write(payload.encode('utf8'))
                    return
            cancelled = False
            stream_it = iter(
                BRAIN.stream_reply(
                    q=q,
                    lang=d.get('lang') or 'en',
                    detail=d.get('detail') is True,
                    history=history,
                    is_cancelled=lambda: cancelled,
                    mode=d.get('mode'),
                    web_search=False if attached else (d.get('web_search') if isinstance(d.get('web_search'), bool) else None),
                    tools_enabled=tools_enabled,
                    spoken=d.get('spoken') is True,
                )
            )
            first_chunk = next(stream_it, '')
            self.send_response(200)
            self.send_header('Content-Type','text/plain; charset=utf-8')
            self.send_header('Cache-Control','no-store')
            self.send_header('X-Frame-Options','DENY')
            self.send_header('X-Content-Type-Options','nosniff')
            self.send_header('X-Spidey-Provider', BRAIN.last_provider or 'Unknown')
            self.send_header('X-Spidey-Model', BRAIN.last_model or '')
            self.end_headers()
            try:
                if first_chunk:
                    self.wfile.write(first_chunk.encode('utf-8'))
                    self.wfile.flush()
                for chunk in stream_it:
                    self.wfile.write(chunk.encode('utf-8'))
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError, OSError):
                cancelled = True
            return

        history = d.get('history') if isinstance(d.get('history'), list) else None
        out_text = answer(q, d.get('lang'), d.get('detail') is True, history=history)
        self.send_response(200)
        self.send_header('Content-Type','text/plain; charset=utf-8')
        self.send_header('Cache-Control','no-store')
        self.send_header('X-Frame-Options','DENY')
        self.send_header('X-Content-Type-Options','nosniff')
        self.send_header('X-Spidey-Provider', BRAIN.last_provider or 'Unknown')
        self.send_header('X-Spidey-Model', BRAIN.last_model or '')
        self.end_headers()
        self.wfile.write(out_text.encode('utf-8'))

class DashboardServer(ThreadingHTTPServer):
    # Windows allows two servers to bind the same port with SO_REUSEADDR.
    allow_reuse_address = os.name != 'nt'


if __name__=='__main__':
    logging.basicConfig(level=logging.INFO, format='%(asctime)s [%(levelname)s] %(name)s: %(message)s')
    try:
        server = DashboardServer(('127.0.0.1', 8765), Handler)
    except OSError as exc:
        if getattr(exc, 'winerror', None) == 10048:
            sys.exit(f'Port 8765 is in use. Check for an existing Spidey dashboard at {BASE}.')
        raise
    if not KEY and not GEMINI_KEY and not BRAIN.manager.nvidia.is_configured() and BRAIN.manager.preferred_provider != 'ollama' and sys.stdin and sys.stdin.isatty():
        KEY=getpass.getpass('OpenAI API key (hidden). Press Enter to skip: ').strip()
    _sync_openai_from_module()
    if KEY and BRAIN.manager.preferred_provider == 'openai':
        chk = BRAIN.manager.openai.verify_model(MODEL)
        if chk.get('ok'):
            logging.getLogger('spidey.ai').info('OpenAI model verified: %s', chk.get('model'))
        else:
            logging.getLogger('spidey.ai').warning('OpenAI model check warning: %s', chk.get('error'))
    print(BASE,'  Ctrl+C to stop')
    from threading import Thread
    from voice.neural import warm_up
    Thread(target=warm_up, args=(VOICE_CONFIG.get()['tts_voice_id'],), daemon=True).start()
    webbrowser.open(BASE)
    try: server.serve_forever()
    except KeyboardInterrupt: server.server_close()
