"""Zero-dependency .env loader for SPIDEY AI."""

import os
from pathlib import Path
from typing import Dict, Optional

DEFAULT_ENV_PATH = Path(__file__).resolve().parent.parent / '.env'


def clean_env_value(raw: str) -> str:
    val = str(raw or '').strip()
    if len(val) >= 2 and ((val[0] == '"' and val[-1] == '"') or (val[0] == "'" and val[-1] == "'")):
        val = val[1:-1].strip()
    return val


def load_dotenv_file(env_path: Optional[Path] = None, override_empty: bool = True) -> Dict[str, str]:
    """Load KEY=VALUE pairs from .env into os.environ before provider initialization."""
    path = Path(env_path) if env_path else DEFAULT_ENV_PATH
    loaded: Dict[str, str] = {}
    if not path.is_file():
        return loaded

    for line in path.read_text(encoding='utf8').splitlines():
        stripped = line.strip()
        if not stripped or stripped.startswith('#'):
            continue
        if stripped.startswith('export '):
            stripped = stripped[7:].strip()
        if '=' not in stripped:
            continue
        key, raw_val = stripped.split('=', 1)
        key = key.strip()
        val = clean_env_value(raw_val)
        if not key:
            continue
        existing = clean_env_value(os.environ.get(key, ''))
        if not existing and override_empty:
            os.environ[key] = val
        elif key not in os.environ:
            os.environ[key] = val
        loaded[key] = os.environ.get(key, '')
    return loaded
