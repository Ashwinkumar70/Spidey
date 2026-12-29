"""Data models and enums for structured Windows actions and confirmations."""

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import json
from typing import Any, Dict, List, Literal, Optional
import uuid

RiskLevel = Literal['low', 'medium', 'high', 'blocked']
ExecutionStatus = Literal[
    'planned',
    'awaiting_confirmation',
    'approved',
    'executing',
    'completed',
    'failed',
    'cancelled',
    'blocked',
]


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def hash_params(action_name: str, parameters: Dict[str, Any]) -> str:
    canonical = json.dumps({'action': action_name, 'params': parameters}, sort_keys=True, ensure_ascii=False)
    return hashlib.sha256(canonical.encode('utf8')).hexdigest()


@dataclass
class ActionRequest:
    action_name: str
    parameters: Dict[str, Any] = field(default_factory=dict)
    risk_level: RiskLevel = 'low'
    requested_by: Literal['voice', 'chat', 'system'] = 'chat'
    confirmation_required: bool = False
    execution_status: ExecutionStatus = 'planned'
    action_id: str = field(default_factory=lambda: uuid.uuid4().hex[:12])
    created_at: str = field(default_factory=utc_now_iso)
    summary: str = ''

    def params_hash(self) -> str:
        return hash_params(self.action_name, self.parameters)

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


@dataclass
class PendingConfirmation:
    action_id: str
    action_name: str
    parameters: Dict[str, Any]
    params_hash: str
    risk_level: RiskLevel
    description: str
    affected_paths: List[str]
    destination: str
    requested_by: str
    expires_at_ts: float
    consumed: bool = False

    def to_public_dict(self) -> Dict[str, Any]:
        return {
            'action_id': self.action_id,
            'action_name': self.action_name,
            'parameters': self.parameters,
            'risk_level': self.risk_level,
            'description': self.description,
            'affected_paths': self.affected_paths,
            'destination': self.destination,
            'requested_by': self.requested_by,
            'expires_at_ts': self.expires_at_ts,
        }


@dataclass
class ActionResult:
    ok: bool
    action_id: str
    action_name: str
    status: ExecutionStatus
    message: str
    data: Dict[str, Any] = field(default_factory=dict)
    confirmation: Optional[Dict[str, Any]] = None
    error: str = ''

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)
