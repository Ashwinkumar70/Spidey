"""Strict action registry validating action names, parameters, and risk levels."""

from dataclasses import dataclass
from typing import Any, Callable, Dict, Optional, Tuple

from .models import ActionRequest, RiskLevel


@dataclass(frozen=True)
class ActionSpec:
    name: str
    risk_level: RiskLevel
    required_params: Tuple[str, ...]
    optional_params: Tuple[str, ...] = ()
    validator: Optional[Callable[[Dict[str, Any]], Tuple[bool, str]]] = None


def _validate_volume(params: Dict[str, Any]) -> Tuple[bool, str]:
    try:
        val = int(params.get('level'))
    except (TypeError, ValueError):
        return False, 'Volume level must be an integer between 0 and 100.'
    if not 0 <= val <= 100:
        return False, 'Volume level must be between 0 and 100.'
    params['level'] = val
    return True, ''


def _validate_nonempty_str(key: str, max_len: int = 260) -> Callable[[Dict[str, Any]], Tuple[bool, str]]:
    def _fn(params: Dict[str, Any]) -> Tuple[bool, str]:
        val = params.get(key)
        if not isinstance(val, str) or not val.strip():
            return False, f'Parameter "{key}" must be a non-empty string.'
        if len(val) > max_len:
            return False, f'Parameter "{key}" exceeds maximum length.'
        params[key] = val.strip()
        return True, ''
    return _fn


BLOCKED_KEYWORDS = (
    'disable_antivirus', 'disable_defender', 'steal_credentials',
    'extract_passwords', 'dump_cookies', 'bypass_auth', 'run_powershell',
    'execute_script', 'format_disk', 'modify_registry', 'shutdown', 'restart',
)


def _youtube(params):
    from ai.task_planner import validate_youtube
    return validate_youtube(params)


def _validate_launch(params):
    if 'playlist' in params:
        if params.get('application') != 'Apple Music':
            return False, 'Choose an Apple Music library playlist.'
        return _validate_nonempty_str('playlist', 100)(params)
    return _validate_nonempty_str('application', 120)(params)


ACTION_SPECS: Dict[str, ActionSpec] = {
    'local_media': ActionSpec('local_media', 'low', ('title',), (), _validate_nonempty_str('title', 200)),
    'youtube_home': ActionSpec('youtube_home', 'low', ()),
    'youtube_task': ActionSpec('youtube_task', 'low', ('query', 'play'), ('first',), _youtube),
    'planned_task': ActionSpec('planned_task', 'high', ('steps',)),
    'project_test': ActionSpec('project_test', 'high', ()),
    'project_status': ActionSpec('project_status', 'low', ()),
    'task_history': ActionSpec('task_history', 'low', ()),
    'list_apps': ActionSpec('list_apps', 'low', (), ('query',)),
    'inspect_ui': ActionSpec('inspect_ui', 'low', ('target',), (), _validate_nonempty_str('target', 160)),
    'read_ui': ActionSpec('read_ui', 'high', ('target',), (), _validate_nonempty_str('target', 160)),
    'navigate_ui': ActionSpec('navigate_ui', 'high', ('target', 'steps'), (), _validate_nonempty_str('target', 160)),
    'installed_launch': ActionSpec('installed_launch', 'high', ('application',), ('playlist',), _validate_launch),
    'admin_launch': ActionSpec('admin_launch', 'high', ('application',), (), _validate_nonempty_str('application', 120)),
    'sequence': ActionSpec('sequence', 'low', ('steps',)),
    'browser_search': ActionSpec('browser_search', 'low', ('site', 'query'), ('browser',), _validate_nonempty_str('query', 500)),
    'office_write': ActionSpec('office_write', 'low', ('application', 'text'), (), _validate_nonempty_str('text', 12000)),
    'open_apps': ActionSpec('open_apps', 'low', ('applications',)),
    'open_folder': ActionSpec('open_folder', 'low', ('path',), (), _validate_nonempty_str('path', 300)),
    # 2A: Applications (LOW)
    'notepad_write': ActionSpec('notepad_write', 'low', ('text',), (),
        lambda p: (True, '') if isinstance(p['text'], str) and p['text'].strip()
        and '\0' not in p['text'] and len(p['text']) <= 12000
        else (False, 'Provide valid text for Notepad.')),
    'open_application': ActionSpec('open_application', 'low', ('application',), (), _validate_nonempty_str('application', 80)),
    'open_project': ActionSpec('open_project', 'low', ('project',), (), _validate_nonempty_str('project', 80)),
    # 2B: Window management
    'list_windows': ActionSpec('list_windows', 'low', ()),
    'focus_window': ActionSpec('focus_window', 'low', ('target',), (), _validate_nonempty_str('target', 120)),
    'minimize_window': ActionSpec('minimize_window', 'low', (), ('target',)),
    'maximize_window': ActionSpec('maximize_window', 'low', (), ('target',)),
    'restore_window': ActionSpec('restore_window', 'low', (), ('target',)),
    'close_window': ActionSpec('close_window', 'medium', ('target',), (), _validate_nonempty_str('target', 120)),
    # 2C: File & Folder management
    'search_files': ActionSpec('search_files', 'low', ('query',), ('extension', 'directory', 'latest_only'), _validate_nonempty_str('query', 120)),
    'list_directory': ActionSpec('list_directory', 'low', (), ('directory',)),
    'open_file': ActionSpec('open_file', 'low', ('path',), (), _validate_nonempty_str('path', 300)),
    'create_directory': ActionSpec('create_directory', 'medium', ('name',), ('parent',), _validate_nonempty_str('name', 120)),
    'copy_file': ActionSpec('copy_file', 'medium', ('source', 'destination'), ()),
    'rename_file': ActionSpec('rename_file', 'medium', ('source', 'new_name'), ()),
    'move_file': ActionSpec('move_file', 'medium', ('source', 'destination'), ()),
    'delete_file': ActionSpec('delete_file', 'high', ('path',), (), _validate_nonempty_str('path', 300)),
    # 2D: System & Volume (LOW)
    'get_volume': ActionSpec('get_volume', 'low', ()),
    'set_volume': ActionSpec('set_volume', 'low', ('level',), (), _validate_volume),
    'mute_audio': ActionSpec('mute_audio', 'low', (), ('muted',)),
    'get_battery': ActionSpec('get_battery', 'low', ()),
    'get_system_info': ActionSpec('get_system_info', 'low', ()),
    'get_time_date': ActionSpec('get_time_date', 'low', ()),
    # 2F: Screen Understanding (HIGH, capture may be uploaded)
    'capture_screen': ActionSpec('capture_screen', 'high', (), ('full_screen', 'question')),
}


class ActionRegistry:
    """Validates every structured action against the strict allowlist."""

    def validate(self, action_name: str, parameters: Optional[Dict[str, Any]] = None, requested_by: str = 'chat') -> Tuple[bool, Optional[ActionRequest], str]:
        name = str(action_name or '').strip().lower()
        params = dict(parameters or {})

        if name in BLOCKED_KEYWORDS or any(bk in name for bk in ('antivirus', 'defender', 'password', 'cookie', 'bypass', 'registry', 'script', 'powershell')):
            req = ActionRequest(action_name=name, parameters={}, risk_level='blocked', requested_by=requested_by, execution_status='blocked')
            return False, req, f'Action "{name}" is blocked by security policy.'

        spec = ACTION_SPECS.get(name)
        if spec is None:
            return False, None, f'Unknown or unsupported action "{name}".'

        allowed_keys = set(spec.required_params) | set(spec.optional_params)
        unknown_keys = set(params.keys()) - allowed_keys
        if unknown_keys:
            return False, None, f'Unsupported parameters for "{name}": {", ".join(sorted(unknown_keys))}.'

        for req_key in spec.required_params:
            if req_key not in params or params[req_key] is None or params[req_key] == '':
                return False, None, f'Missing required parameter "{req_key}" for "{name}".'

        if spec.validator is not None:
            ok, err = spec.validator(params)
            if not ok:
                return False, None, err

        req = ActionRequest(
            action_name=spec.name,
            parameters=params,
            risk_level=spec.risk_level,
            requested_by=requested_by if requested_by in ('voice', 'chat', 'system') else 'chat',
        )
        return True, req, ''
