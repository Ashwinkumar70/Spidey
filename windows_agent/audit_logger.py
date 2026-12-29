"""Thread-safe, secret-redacting JSONL audit logger for Windows actions."""

import json
from pathlib import Path
import threading
from typing import Any, Dict, List, Optional

from ai.personalization import redact_secrets
from .models import utc_now_iso

DEFAULT_AUDIT_LOG_PATH = Path(__file__).with_name('audit_log.jsonl')


class AuditLogger:
    def __init__(self, log_path: Optional[Path] = None):
        self.log_path = Path(log_path) if log_path else DEFAULT_AUDIT_LOG_PATH
        self._lock = threading.Lock()

    def _sanitize(self, obj: Any) -> Any:
        if isinstance(obj, str):
            return redact_secrets(obj)[:300]
        if isinstance(obj, dict):
            return {str(k): self._sanitize(v) for k, v in obj.items()}
        if isinstance(obj, list):
            return [self._sanitize(x) for x in obj[:30]]
        return obj

    def log(
        self,
        action_id: str,
        action_name: str,
        parameters: Dict[str, Any],
        source: str,
        permission_decision: str,
        confirmation_status: str,
        execution_status: str,
        message: str = '',
        error: str = '',
    ) -> None:
        if action_name == 'navigate_ui':
            parameters = {'steps': len(parameters.get('steps', []))}
            message = execution_status
        entry = {
            'timestamp': utc_now_iso(),
            'action_id': action_id,
            'action_name': action_name,
            'parameters': {'characters': len(parameters.get('text', ''))}
            if action_name in ('notepad_write', 'office_write') else self._sanitize(parameters),
            'source': source,
            'permission_decision': permission_decision,
            'confirmation_status': confirmation_status,
            'execution_status': execution_status,
            'message': redact_secrets(message)[:300],
            'error': redact_secrets(error)[:300],
        }
        with self._lock:
            self.log_path.parent.mkdir(parents=True, exist_ok=True)
            with self.log_path.open('a', encoding='utf8') as fh:
                fh.write(json.dumps(entry, ensure_ascii=False) + '\n')

    def get_recent(self, limit: int = 40) -> List[Dict[str, Any]]:
        with self._lock:
            if not self.log_path.is_file():
                return []
            lines = self.log_path.read_text(encoding='utf8').splitlines()
            out: List[Dict[str, Any]] = []
            for line in lines[-limit:]:
                try:
                    out.append(json.loads(line))
                except Exception:
                    continue
            return list(reversed(out))

    def clear(self) -> None:
        with self._lock:
            if self.log_path.is_file():
                self.log_path.write_text('', encoding='utf8')
