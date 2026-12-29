"""Permission engine and tamper-proof pending confirmation manager."""

import threading
from copy import deepcopy
import time
from typing import Any, Dict, List, Optional, Tuple

from .models import ActionRequest, PendingConfirmation, hash_params

DEFAULT_CONFIRMATION_TTL_S = 90.0


class PermissionManager:
    """Enforces LOW / MEDIUM / HIGH / BLOCKED policies and parameter-bound confirmations."""

    def __init__(self, confirmation_ttl_s: float = DEFAULT_CONFIRMATION_TTL_S, confirm_medium: bool = True):
        self.confirmation_ttl_s = float(confirmation_ttl_s)
        self.confirm_medium = bool(confirm_medium)
        self.enabled = True
        self.emergency_stopped = False
        self._lock = threading.RLock()
        self._pending: Dict[str, PendingConfirmation] = {}

    def set_enabled(self, enabled: bool) -> None:
        with self._lock:
            self.enabled = bool(enabled)
            if not self.enabled:
                self._pending.clear()

    def set_emergency_stop(self, stopped: bool) -> None:
        with self._lock:
            self.emergency_stopped = bool(stopped)
            if self.emergency_stopped:
                self._pending.clear()

    def evaluate(self, req: ActionRequest) -> Tuple[str, str]:
        """Return (decision, reason) where decision is allow | confirm | block."""
        with self._lock:
            if self.emergency_stopped:
                return 'block', 'Computer control is paused by Emergency Stop.'
            if not self.enabled:
                return 'block', 'Windows computer control is disabled in Settings.'

        if req.risk_level == 'blocked':
            return 'block', f'Action "{req.action_name}" is blocked by security policy.'
        if req.risk_level == 'high':
            req.confirmation_required = True
            return 'confirm', f'High-risk action "{req.action_name}" requires explicit confirmation.'
        if req.risk_level == 'medium':
            if self.confirm_medium or req.action_name in ('close_window', 'rename_file', 'move_file'):
                req.confirmation_required = True
                return 'confirm', f'Action "{req.action_name}" requires confirmation.'
            return 'allow', 'Allowed by policy.'
        return 'allow', 'Low-risk action allowed.'

    def create_confirmation(
        self,
        req: ActionRequest,
        description: str,
        affected_paths: Optional[List[str]] = None,
        destination: str = '',
    ) -> PendingConfirmation:
        with self._lock:
            self._prune_expired()
            pc = PendingConfirmation(
                action_id=req.action_id,
                action_name=req.action_name,
                parameters=deepcopy(req.parameters),
                params_hash=req.params_hash(),
                risk_level=req.risk_level,
                description=description,
                affected_paths=list(affected_paths or []),
                destination=destination,
                requested_by=req.requested_by,
                expires_at_ts=time.monotonic() + self.confirmation_ttl_s,
            )
            self._pending[req.action_id] = pc
            return pc

    def _prune_expired(self) -> None:
        now = time.monotonic()
        expired = [aid for aid, pc in self._pending.items() if now > pc.expires_at_ts or pc.consumed]
        for aid in expired:
            self._pending.pop(aid, None)

    def verify_and_consume(
        self,
        action_id: str,
        expected_params: Optional[Dict[str, Any]] = None,
    ) -> Tuple[bool, Optional[PendingConfirmation], str]:
        with self._lock:
            pc = self._pending.get(action_id)
            if pc is None:
                return False, None, 'Confirmation not found or already used.'
            if pc.consumed:
                return False, None, 'Confirmation has already been consumed.'
            if time.monotonic() > pc.expires_at_ts:
                self._pending.pop(action_id, None)
                return False, None, 'Confirmation expired. Please issue the command again.'
            if expected_params is not None:
                supplied_hash = hash_params(pc.action_name, expected_params)
                if supplied_hash != pc.params_hash:
                    return False, None, 'Confirmation parameters do not match the original request.'
            pc.consumed = True
            self._pending.pop(action_id, None)
            return True, pc, ''

    def cancel_confirmation(self, action_id: str) -> bool:
        with self._lock:
            return self._pending.pop(action_id, None) is not None
