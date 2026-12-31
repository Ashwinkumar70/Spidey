"""Spidey Desktop Voice Agent state machine connecting local audio to SpideyBrain."""

from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import tempfile
import threading
import time
from typing import Any, Callable, Dict, List, Optional

import numpy as np

from ai.brain import SpideyBrain
from ai.orchestrator import Orchestrator, YOUTUBE_QUESTION
from ai.spoken_requests import APPLE_QUESTION, SONG_QUESTION
from windows_agent.action_planner import ActionPlanner
from windows_agent.executor import ActionExecutor, SETTINGS_PATH
from .config import VoiceConfigStore
from .mic_manager import MicrophoneError, MicrophoneManager, SAMPLE_RATE, sd
from .stt_engine import FasterWhisperSTT, STTEngine
from .tts_engine import LocalTTSEngine
from .startup import listener_event, win32event
from .wake_word import HeySpideyWakeDetector, HybridWakeWordDetector, wake_command

VOICE_STATES = (
    'SLEEPING',
    'WAKE_DETECTED',
    'LISTENING',
    'TRANSCRIBING',
    'THINKING',
    'SPEAKING',
    'INTERRUPTED',
    'ERROR',
)

DEFAULT_VOICE_HISTORY_PATH = Path(__file__).with_name('voice_history.json')


class VoiceAgentStateMachine:
    """Manages SLEEPING -> WAKE_DETECTED -> LISTENING -> TRANSCRIBING -> THINKING -> SPEAKING."""

    def __init__(
        self,
        brain: Optional[SpideyBrain] = None,
        config_store: Optional[VoiceConfigStore] = None,
        mic: Optional[MicrophoneManager] = None,
        stt: Optional[STTEngine] = None,
        tts: Optional[LocalTTSEngine] = None,
        wake_detector: Optional[HeySpideyWakeDetector] = None,
        history_path: Optional[Path] = None,
        on_state_change: Optional[Callable[[str, str], None]] = None,
        action_planner: Optional[ActionPlanner] = None,
        action_executor: Optional[ActionExecutor] = None,
    ):
        self.brain = brain or SpideyBrain()
        self.config_store = config_store or VoiceConfigStore()
        cfg = self.config_store.get()

        self.mic = mic or MicrophoneManager(
            sample_rate=int(cfg.get('sample_rate', SAMPLE_RATE)),
            device=cfg.get('mic_device'),
        )
        self.mic.set_muted(bool(cfg.get('muted', False)))
        self.stt = stt or FasterWhisperSTT(model_size=str(cfg.get('stt_model', 'tiny')))
        if isinstance(self.stt, FasterWhisperSTT):
            self.stt.names = cfg.get('stt_names', '')
        self.tts = tts or LocalTTSEngine(
            rate=int(cfg.get('tts_rate', 175)),
            volume=float(cfg.get('tts_volume', 1.0)),
            voice_id=str(cfg.get('tts_voice_id', '')),
        )
        self.wake_detector = wake_detector or HybridWakeWordDetector(
            engine=str(cfg.get('wake_engine', 'auto')),
            model_path=str(cfg.get('wake_model_path', '')),
            sample_rate=int(cfg.get('sample_rate', SAMPLE_RATE)),
            oww_threshold=float(cfg.get('oww_threshold', 0.50)),
            vad_threshold=float(cfg.get('vad_threshold', 0.50)),
            whisper_threshold=float(cfg.get('wake_threshold', 0.72)),
            cooldown_s=float(cfg.get('wake_cooldown_s', 2.5)),
            fallback_enabled=bool(cfg.get('wake_fallback_enabled', True)),
            language=str(cfg.get('stt_language', 'auto')),
            transcribe_fn=getattr(self.stt, 'quick_wake_transcribe', None),
            silence_s=float(cfg.get('silence_duration_s', .75)),
        )
        self.history_path = Path(history_path) if history_path else DEFAULT_VOICE_HISTORY_PATH
        self.on_state_change = on_state_change
        self.action_planner = action_planner or ActionPlanner()
        self.action_executor = action_executor or ActionExecutor(settings_path=SETTINGS_PATH, gemini_provider=self.brain.manager.gemini,
                                                                nvidia_provider=getattr(self.brain.manager, 'nvidia', None))
        journal = None if history_path else Path(__file__).resolve().parents[1] / 'ai/tasks.sqlite3'
        self.orchestrator = Orchestrator(self.brain, self.action_planner, self.action_executor, journal)

        self._state = 'SLEEPING'
        self._last_error = ''
        self._last_transcript = ''
        self._last_reply = ''
        self._state_lock = threading.RLock()
        self._cmd_lock = threading.Lock()
        self._cancel_event = threading.Event()
        self._stop_event = threading.Event()
        self._loop_thread: Optional[threading.Thread] = None

    @property
    def state(self) -> str:
        with self._state_lock:
            return self._state

    def _set_state(self, new_state: str, detail: str = '') -> None:
        with self._state_lock:
            self._state = new_state
            if new_state == 'ERROR':
                self._last_error = detail
        if self.on_state_change:
            try:
                self.on_state_change(new_state, detail)
            except Exception:
                pass

    def apply_config(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        return self._configure_devices(self.config_store.update(patch))

    def _refresh_config(self) -> bool:
        cfg = self.config_store.reload_if_changed()
        if cfg is None:
            return False
        self._configure_devices(cfg)
        return True

    def _configure_devices(self, cfg: Dict[str, Any]) -> Dict[str, Any]:
        self.mic.set_muted(bool(cfg.get('muted', False)))
        self.mic.set_device(cfg.get('mic_device'))
        if hasattr(self.wake_detector, 'configure'):
            self.wake_detector.configure(
                engine=str(cfg.get('wake_engine', 'auto')),
                model_path=str(cfg.get('wake_model_path', '')),
                oww_threshold=float(cfg.get('oww_threshold', 0.50)),
                vad_threshold=float(cfg.get('vad_threshold', 0.50)),
                whisper_threshold=float(cfg.get('wake_threshold', 0.72)),
                cooldown_s=float(cfg.get('wake_cooldown_s', 2.5)),
                fallback_enabled=bool(cfg.get('wake_fallback_enabled', True)),
                language=str(cfg.get('stt_language', 'auto')),
                silence_s=float(cfg.get('silence_duration_s', .75)),
            )
        else:
            self.wake_detector.set_threshold(float(cfg.get('wake_threshold', 0.72)))
        if hasattr(self.stt, 'set_model_size'):
            self.stt.set_model_size(str(cfg.get('stt_model', 'tiny')))
        if isinstance(self.stt, FasterWhisperSTT):
            self.stt.names = cfg.get('stt_names', '')
        self.tts.configure(
            rate=int(cfg.get('tts_rate', 175)),
            volume=float(cfg.get('tts_volume', 1.0)),
            voice_id=str(cfg.get('tts_voice_id', '')),
        )
        return cfg

    def _load_history(self) -> List[Dict[str, str]]:
        if self.history_path.is_file():
            try:
                data = json.loads(self.history_path.read_text(encoding='utf8'))
                if isinstance(data, list):
                    return data[-20:]
            except Exception:
                pass
        return []

    def _append_history(self, user_text: str, assistant_text: str, provider: str, model: str) -> None:
        history = self._load_history()
        ts = datetime.now(timezone.utc).isoformat(timespec='seconds')
        history.append({'role': 'user', 'text': user_text, 'source': 'voice', 'ts': ts, 'provider': provider})
        history.append({'role': 'assistant', 'text': assistant_text, 'source': 'voice', 'provider': provider, 'model': model, 'ts': ts})
        history = history[-20:]
        self.history_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix='.spidey_vh_', suffix='.tmp', dir=str(self.history_path.parent))
        try:
            with os.fdopen(fd, 'w', encoding='utf8') as fh:
                fh.write(json.dumps(history, indent=2, ensure_ascii=False))
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.history_path)
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)

    def get_history(self) -> List[Dict[str, str]]:
        return self._load_history()

    def get_status(self) -> Dict[str, Any]:
        cfg = self.config_store.get()
        st = self.brain.manager.get_status(skip_ollama_if_openai=True)
        return {
            'state': self.state,
            'running': bool(self._loop_thread and self._loop_thread.is_alive()),
            'enabled': bool(cfg.get('enabled', True)),
            'muted': self.mic.is_muted(),
            'wake_phrase': cfg.get('wake_phrase', 'hey spidey'),
            'wake_engine': getattr(self.wake_detector, 'active_engine_name', 'whisper_vad'),
            'wake_threshold': cfg.get('wake_threshold', 0.72),
            'has_microphone': self.mic.has_microphone(),
            'provider': st.get('provider'),
            'model': st.get('model'),
            'last_transcript': self._last_transcript,
            'last_reply': self._last_reply,
            'last_error': self._last_error,
        }

    def interrupt(self) -> None:
        self._cancel_event.set()
        self.tts.interrupt()
        if self.state in ('LISTENING', 'TRANSCRIBING', 'THINKING', 'SPEAKING', 'WAKE_DETECTED'):
            self._set_state('INTERRUPTED', 'Interrupted by user.')
            self._set_state('SLEEPING')

    def handle_spoken_audio(self, audio: np.ndarray, speak_response: bool = True) -> Dict[str, Any]:
        """Process captured audio: TRANSCRIBING -> THINKING -> SPEAKING -> SLEEPING."""
        if not self._cmd_lock.acquire(blocking=False):
            return {'ok': False, 'error': 'Command already in progress.'}
        try:
            self._cancel_event.clear()
            cfg = self.config_store.get()
            self._set_state('TRANSCRIBING')
            lang_pref = str(cfg.get('stt_language', 'auto'))
            res = self.stt.transcribe(audio, language=lang_pref)
            if not res.ok or not res.text.strip():
                retry = speak_response and not self._cancel_event.is_set() and not self.mic.is_muted()
                if retry:
                    self._set_state('SPEAKING')
                    self.tts.speak_blocking("I missed that. Could you say it again?")
                self._set_state('SLEEPING')
                return {'ok': False, 'follow_up': retry, 'error': res.error or 'Empty transcription.'}

            transcript = res.text.strip()
            self._last_transcript = transcript
            if self._cancel_event.is_set():
                self._set_state('SLEEPING')
                return {'ok': False, 'error': 'Cancelled.'}

            lang = 'ta' if res.language == 'ta' else 'en'
            return self._respond(transcript, lang, speak_response)
        except Exception as exc:
            self._set_state('ERROR', str(exc))
            self._set_state('SLEEPING')
            return {'ok': False, 'error': str(exc)}
        finally:
            self._cmd_lock.release()

    def run_single_turn(self, speak_response: bool = True) -> Dict[str, Any]:
        """Trigger manual WAKE_DETECTED -> LISTENING -> handle_spoken_audio."""
        if self.mic.is_muted():
            return {'ok': False, 'error': 'Microphone is muted.'}
        if not self._cmd_lock.acquire(blocking=False):
            return {'ok': False, 'error': 'Already processing a voice command.'}
        self._cmd_lock.release()

        try:
            self._cancel_event.clear()
            cfg = self.config_store.get()
            self._set_state('WAKE_DETECTED')
            self._set_state('LISTENING')
            audio = self.mic.capture_utterance(
                timeout_s=float(cfg.get('listen_timeout_s', 10.0)),
                silence_s=float(cfg.get('command_pause_s', 1.1)),
                is_cancelled=self._cancel_event.is_set,
            )
            if audio.size == 0:
                self._set_state('SLEEPING')
                return {'ok': False, 'error': 'No speech captured.'}
            return self.handle_spoken_audio(audio, speak_response=speak_response)
        except MicrophoneError as exc:
            self._set_state('ERROR', str(exc))
            self._set_state('SLEEPING')
            return {'ok': False, 'error': str(exc)}

    def _handle_text_command(self, transcript: str, lang: str = 'en', speak_response: bool = True) -> Dict[str, Any]:
        if not self._cmd_lock.acquire(blocking=False):
            return {'ok': False, 'error': 'Command already in progress.'}
        try:
            self._cancel_event.clear()
            self._last_transcript = transcript
            return self._respond(transcript, lang, speak_response)
        finally:
            self._cmd_lock.release()

    def _confirm_spoken(self, result, req, provider, speak):
        # Accept only an explicit follow-up immediately after reading the action.
        approved = False
        try:
            if speak and not self._cancel_event.is_set():
                self._set_state('SPEAKING')
                prompt = result.message + ' Say confirm action to proceed, or cancel.'
                if self.tts.speak_blocking(prompt) and not self._cancel_event.is_set():
                    self._set_state('LISTENING')
                    audio = self.mic.capture_utterance(timeout_s=6, silence_s=.65,
                                                       is_cancelled=self._cancel_event.is_set)
                    if audio.size and not self._cancel_event.is_set():
                        response = self.stt.transcribe(audio, language='en')
                        approved = response.ok and response.text.strip(' .,!?\n').lower() == 'confirm action'
        except (MicrophoneError, OSError):
            approved = False
        self._refresh_config()
        if (approved and not self._cancel_event.is_set() and not self.mic.is_muted()
                and self.config_store.get().get('enabled')):
            return self.orchestrator.confirm(req.action_id, req.parameters, provider, 'voice', self._cancel_event.is_set)
        return self.action_executor.cancel_action(req.action_id)

    def _respond(self, transcript, lang, speak):
        self._set_state('THINKING')
        req, error, result = self.orchestrator.route(transcript, 'voice', cancelled=self._cancel_event.is_set)
        if req or error:
            provider, model = 'WindowsAgent', 'command'
            if req:
                model = req.action_name
                active = self.brain.manager.preferred_provider or 'openai'
                if result.status == 'awaiting_confirmation':
                    result = self._confirm_spoken(result, req, active, speak)
                reply = result.message
                if result.data.get('items'):
                    reply += ' ' + ', '.join(result.data['items'][:5])
                if result.data.get('files'):
                    reply += ' ' + ', '.join(Path(f).name for f in result.data['files'][:5])
                if result.data.get('windows'):
                    reply += ' ' + ', '.join(w['title'] for w in result.data['windows'][:5])
            else:
                reply = error
            if speak and not self._cancel_event.is_set():
                self._set_state('SPEAKING')
                self.tts.speak_blocking(reply)
        else:
            from concurrent.futures import ThreadPoolExecutor
            chunks, pending = [], ''
            def say(sentence):
                if not self._cancel_event.is_set():
                    self._set_state('SPEAKING')
                    self.tts.speak_blocking(sentence)
            with ThreadPoolExecutor(max_workers=1) as speech:
                for chunk in self.brain.stream_reply(
                        q=transcript, lang=lang, detail=False,
                        history=[m for m in self._load_history() if m.get('provider') != 'WindowsAgent'],
                        is_cancelled=self._cancel_event.is_set, mode='fast', spoken=True):
                    if self._cancel_event.is_set():
                        break
                    chunks.append(chunk)
                    if speak:
                        pending += chunk
                        sentences = re.split(r'(?<=[.!?])\s+|\n+', pending)
                        pending = sentences.pop()
                        for sentence in sentences:
                            if sentence.strip():
                                speech.submit(say, sentence.strip())
                if pending.strip():
                    speech.submit(say, pending.strip())
            reply = ''.join(chunks).strip()
            provider, model = self.brain.last_provider, self.brain.last_model
        self._set_state('SLEEPING')
        if not reply:
            return {'ok': False, 'error': 'No response.'}
        self._last_reply = reply
        self._append_history(transcript, reply, provider, model)
        output = {'ok': not error and not self._cancel_event.is_set(), 'transcript': transcript,
                  'reply': reply, 'provider': provider, 'model': model}
        if error in (YOUTUBE_QUESTION, APPLE_QUESTION, SONG_QUESTION):
            output.update(ok=True, follow_up=True)
        if result:
            output.update(ok=result.ok and result.status == 'completed', action_result=result.to_dict())
        return output

    def start_background(self) -> None:
        if self._loop_thread and self._loop_thread.is_alive():
            return
        self._stop_event.clear()
        if isinstance(self.stt, FasterWhisperSTT):
            threading.Thread(target=self.stt.warm_up, daemon=True).start()
        if isinstance(self.tts, LocalTTSEngine):
            from .neural import warm_up
            threading.Thread(target=warm_up, args=(self.tts.voice_id,), daemon=True).start()
        self._loop_thread = threading.Thread(target=self._wake_loop, daemon=True)
        self._loop_thread.start()

    def stop_background(self) -> None:
        self._stop_event.set()
        self.interrupt()
        if self._loop_thread and self._loop_thread.is_alive():
            self._loop_thread.join(timeout=2.0)
        self.tts.shutdown()

    def _wake_loop(self) -> None:
        """Background local wake-word listening loop (SLEEPING -> WAKE_DETECTED)."""
        block_samples = int(SAMPLE_RATE * 0.08)
        ready = listener_event()
        while not self._stop_event.is_set():
            self._refresh_config()
            cfg = self.config_store.get()
            if self.state != 'SLEEPING' or not cfg.get('enabled', True) or self.mic.is_muted() or sd is None or not self.mic.has_microphone():
                time.sleep(0.25)
                continue

            wake_txt = ''
            detected = False
            try:
                self.wake_detector.reset()
                with sd.InputStream(
                    samplerate=SAMPLE_RATE,
                    channels=1,
                    dtype='float32',
                    device=cfg.get('mic_device'),
                    blocksize=block_samples,
                ) as stream:
                    self._set_state('SLEEPING')
                    while not self._stop_event.is_set():
                        if self.state != 'SLEEPING' or self._refresh_config():
                            break
                        cfg = self.config_store.get()
                        if not cfg.get('enabled', True) or self.mic.is_muted():
                            break
                        chunk, overflow = stream.read(block_samples)
                        if overflow:
                            self.wake_detector.reset()
                            continue
                        if ready is not None:
                            win32event.SetEvent(ready)
                        mono = np.asarray(chunk[:, 0], dtype=np.float32)
                        self.mic.level = (time.monotonic(), float(np.sqrt(np.mean(mono * mono))))
                        detected, _score, txt = self.wake_detector.feed_frame(mono)
                        if detected:
                            if self._refresh_config() or self.mic.is_muted() or self.state != 'SLEEPING':
                                detected = False
                                break
                            wake_txt = txt
                            break
                if ready is not None:
                    win32event.ResetEvent(ready)
                if detected and not self._stop_event.is_set() and cfg.get('enabled', True) and not self.mic.is_muted():
                    tail_cmd = wake_command(wake_txt or '')
                    if tail_cmd:
                        turn = self._handle_text_command(tail_cmd, speak_response=True)
                    else:
                        self._set_state('WAKE_DETECTED')
                        self.tts.speak_blocking("I'm listening.")
                        turn = self.run_single_turn(speak_response=True)
                    if (turn and turn.get('follow_up') and not self._stop_event.is_set()
                            and not self._cancel_event.is_set() and self.config_store.get()['enabled']):
                        self.run_single_turn(speak_response=True)
            except Exception as exc:
                if ready is not None:
                    win32event.ResetEvent(ready)
                self._set_state('ERROR', f'Audio stream error: {exc}')
                time.sleep(2.0)
                self._set_state('SLEEPING')
