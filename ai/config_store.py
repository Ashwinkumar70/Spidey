"""Non-sensitive provider configuration persistence (never stores API keys)."""

import json
from pathlib import Path
from typing import Any, Dict, Optional

DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / 'spidey_config.json'

DEFAULT_CONFIG: Dict[str, Any] = {
    'mode': 'cloud',              # 'cloud' | 'local'
    'provider': 'gemini',         # 'openai' | 'gemini' | 'ollama'
    'models': {
        'openai': None,
        'gemini': None,
        'nvidia': None,
        'ollama': 'qwen3:4b',
    },
    'auto_fallback': False,
    'fallback_provider': 'ollama',
}


def load_config(path: Optional[Path] = None) -> Dict[str, Any]:
    target = path or DEFAULT_CONFIG_PATH
    cfg = json.loads(json.dumps(DEFAULT_CONFIG))
    try:
        if target.is_file():
            raw = json.loads(target.read_text(encoding='utf-8'))
            if isinstance(raw, dict):
                if raw.get('mode') in ('cloud', 'local'):
                    cfg['mode'] = raw['mode']
                if raw.get('provider') in ('openai', 'gemini', 'ollama', 'nvidia', 'auto'):
                    cfg['provider'] = raw['provider']
                if isinstance(raw.get('models'), dict):
                    for k in ('openai', 'gemini', 'ollama', 'nvidia'):
                        if k in raw['models']:
                            cfg['models'][k] = raw['models'][k]
                if isinstance(raw.get('auto_fallback'), bool):
                    cfg['auto_fallback'] = raw['auto_fallback']
                if raw.get('fallback_provider') in ('openai', 'gemini', 'ollama', 'nvidia'):
                    cfg['fallback_provider'] = raw['fallback_provider']
    except (OSError, ValueError):
        pass
    return cfg


def save_config(cfg: Dict[str, Any], path: Optional[Path] = None) -> None:
    target = path or DEFAULT_CONFIG_PATH
    safe = {
        'mode': cfg.get('mode', 'cloud'),
        'provider': cfg.get('provider', 'openai'),
        'models': {
            'openai': (cfg.get('models') or {}).get('openai'),
            'nvidia': (cfg.get('models') or {}).get('nvidia'),
            'gemini': (cfg.get('models') or {}).get('gemini'),
            'ollama': (cfg.get('models') or {}).get('ollama', 'qwen3:4b'),
        },
        'auto_fallback': bool(cfg.get('auto_fallback', False)),
        'fallback_provider': cfg.get('fallback_provider', 'ollama'),
    }
    try:
        target.write_text(json.dumps(safe, indent=2), encoding='utf-8')
    except OSError:
        pass
