"""Persistent thread-safe configuration for the Spidey Desktop Voice Agent."""

from copy import deepcopy
import json
import os
from pathlib import Path
import tempfile
import threading
from typing import Any, Dict, Optional

DEFAULT_VOICE_CONFIG_PATH = Path(__file__).with_name('voice_config.json')


def default_voice_config() -> Dict[str, Any]:
    return {
        'enabled': True,
        'startup_enabled': False,
        'muted': False,
        'mic_device': None,
        'wake_phrase': 'hey spidey',
        'wake_engine': 'auto',
        'wake_model_path': '',
        'wake_threshold': 0.72,
        'oww_threshold': 0.50,
        'vad_threshold': 0.50,
        'wake_fallback_enabled': True,
        'wake_cooldown_s': 2.5,
        'sample_rate': 16000,
        'stt_model': 'tiny',
        'stt_language': 'auto',
        'stt_names': '',
        'tts_voice_id': '',
        'tts_rate': 175,
        'tts_volume': 1.0,
        'listen_timeout_s': 10.0,
        'silence_duration_s': 0.75,
        'command_pause_s': 1.1,
        'floating_orb_enabled': True,
        'retain_temp_audio': False,
    }


class VoiceConfigStore:
    def __init__(self, config_path: Optional[Path] = None):
        self.config_path = Path(config_path) if config_path else DEFAULT_VOICE_CONFIG_PATH
        self._lock = threading.RLock()
        self._version = self._file_version()
        self._data = self._load_or_init()

    def _file_version(self):
        try:
            stat = self.config_path.stat()
            return stat.st_mtime_ns, stat.st_ino, stat.st_size
        except OSError:
            return None

    def reload_if_changed(self):
        # The dashboard and desktop listener run in separate processes.
        with self._lock:
            version = self._file_version()
            if version is None or version == self._version:
                return None
            try:
                raw = json.loads(self.config_path.read_text(encoding='utf8'))
            except (OSError, ValueError):
                return None
            if not isinstance(raw, dict):
                return None
            cfg = default_voice_config()
            cfg.update({k: v for k, v in raw.items() if k in cfg})
            self._version = version
            if cfg == self._data:
                return None
            self._data = cfg
            return deepcopy(cfg)

    def _load_or_init(self) -> Dict[str, Any]:
        defaults = default_voice_config()
        if self.config_path.is_file():
            try:
                raw = json.loads(self.config_path.read_text(encoding='utf8'))
                if isinstance(raw, dict):
                    for k, v in raw.items():
                        if k in defaults:
                            defaults[k] = v
                    return defaults
            except Exception:
                pass
        self._write_atomic(defaults)
        return defaults

    def _write_atomic(self, data: Dict[str, Any]) -> None:
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp = tempfile.mkstemp(prefix='.spidey_vc_', suffix='.tmp', dir=str(self.config_path.parent))
        try:
            with os.fdopen(fd, 'w', encoding='utf8') as fh:
                fh.write(json.dumps(data, indent=2))
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp, self.config_path)
        except Exception:
            if os.path.exists(tmp):
                os.unlink(tmp)
            raise

    def get(self) -> Dict[str, Any]:
        with self._lock:
            return deepcopy(self._data)

    def update(self, patch: Dict[str, Any]) -> Dict[str, Any]:
        if not isinstance(patch, dict):
            return self.get()
        with self._lock:
            self.reload_if_changed()
            if isinstance(patch.get('enabled'), bool):
                self._data['enabled'] = patch['enabled']
            if isinstance(patch.get('startup_enabled'), bool):
                self._data['startup_enabled'] = patch['startup_enabled']
            if isinstance(patch.get('muted'), bool):
                self._data['muted'] = patch['muted']
            if 'mic_device' in patch:
                dev = patch['mic_device']
                self._data['mic_device'] = int(dev) if isinstance(dev, int) or (isinstance(dev, str) and dev.isdigit()) else None
            if patch.get('wake_engine') in ('auto', 'openwakeword', 'whisper_vad'):
                self._data['wake_engine'] = patch['wake_engine']
            if isinstance(patch.get('wake_model_path'), str):
                self._data['wake_model_path'] = patch['wake_model_path'].strip()[:300]
            if isinstance(patch.get('wake_threshold'), (int, float)):
                self._data['wake_threshold'] = max(0.4, min(0.95, float(patch['wake_threshold'])))
            if isinstance(patch.get('oww_threshold'), (int, float)):
                self._data['oww_threshold'] = max(0.1, min(0.95, float(patch['oww_threshold'])))
            if isinstance(patch.get('vad_threshold'), (int, float)):
                self._data['vad_threshold'] = max(0.0, min(0.95, float(patch['vad_threshold'])))
            if isinstance(patch.get('wake_fallback_enabled'), bool):
                self._data['wake_fallback_enabled'] = patch['wake_fallback_enabled']
            if isinstance(patch.get('wake_cooldown_s'), (int, float)):
                self._data['wake_cooldown_s'] = max(0.5, min(10.0, float(patch['wake_cooldown_s'])))
            if patch.get('sample_rate') in (16000, 44100, 48000):
                self._data['sample_rate'] = int(patch['sample_rate'])
            if patch.get('stt_model') in ('tiny', 'base', 'small'):
                self._data['stt_model'] = patch['stt_model']
            if isinstance(patch.get('command_pause_s'), (int, float)):
                self._data['command_pause_s'] = max(.4, min(2., float(patch['command_pause_s'])))
            if patch.get('stt_language') in ('auto', 'en', 'ta'):
                self._data['stt_language'] = patch['stt_language']
            if isinstance(patch.get('stt_names'), str):
                names = [' '.join(n.split()) for n in patch['stt_names'][:300].split(',')]
                self._data['stt_names'] = ', '.join(dict.fromkeys(n for n in names if 0 < len(n) <= 60))[:300]
            if isinstance(patch.get('tts_voice_id'), str):
                self._data['tts_voice_id'] = patch['tts_voice_id'][:240]
            if isinstance(patch.get('tts_rate'), (int, float)):
                self._data['tts_rate'] = max(100, min(280, int(patch['tts_rate'])))
            if isinstance(patch.get('tts_volume'), (int, float)):
                self._data['tts_volume'] = max(0.1, min(1.0, float(patch['tts_volume'])))
            if isinstance(patch.get('floating_orb_enabled'), bool):
                self._data['floating_orb_enabled'] = patch['floating_orb_enabled']
            if isinstance(patch.get('retain_temp_audio'), bool):
                self._data['retain_temp_audio'] = patch['retain_temp_audio']
            self._write_atomic(self._data)
            return deepcopy(self._data)
