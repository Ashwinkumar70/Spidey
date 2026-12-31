"""Central Windows action executor coordinating permissions, confirmations, and audit logging."""

import os
import sys
import subprocess
from contextlib import contextmanager
import json
import tempfile
from pathlib import Path
import threading
from typing import Any, Dict, List, Optional

from .action_registry import ActionRegistry
from .application_manager import ApplicationManager
from .audit_logger import AuditLogger
from .file_manager import FileManager
from .models import ActionRequest, ActionResult
from .permission_manager import PermissionManager
from .screen_manager import ScreenManager
from .system_manager import SystemManager
from .window_manager import WindowManager
from . import desktop

PROJECT_DIR = Path(__file__).resolve().parent.parent
SETTINGS_PATH = PROJECT_DIR / "windows_agent" / "control_settings.json"
DEFAULT_PROJECTS = {
    'spidey': str(PROJECT_DIR),
    **{name.lower(): str(PROJECT_DIR.parent / name) for name in ('ReadSphere', 'CropGuard', 'FirmSync')},
}


class ActionExecutor:
    """Executes only validated, permitted, and confirmed Windows actions."""

    def __init__(
        self,
        registry: Optional[ActionRegistry] = None,
        permissions: Optional[PermissionManager] = None,
        apps: Optional[ApplicationManager] = None,
        windows: Optional[WindowManager] = None,
        files: Optional[FileManager] = None,
        system: Optional[SystemManager] = None,
        screen: Optional[ScreenManager] = None,
        audit: Optional[AuditLogger] = None,
        project_paths: Optional[Dict[str, str]] = None,
        gemini_provider: Optional[Any] = None,
        settings_path: Optional[Path] = None,
        nvidia_provider: Optional[Any] = None,
    ):
        self.registry = registry or ActionRegistry()
        self.permissions = permissions or PermissionManager()
        self.apps = apps or ApplicationManager()
        self.windows = windows or WindowManager()
        self.files = files or FileManager()
        self.system = system or SystemManager()
        self.screen = screen or ScreenManager()
        self.audit = audit or AuditLogger()
        self.project_paths = dict(project_paths or DEFAULT_PROJECTS)
        self.gemini_provider = gemini_provider
        self.nvidia_provider = nvidia_provider
        self._scope = threading.local()
        self._exec_lock = threading.Lock()
        self._completed_ids: set = set()
        self.settings_path = settings_path
        self._settings_lock = threading.RLock()
        self.refresh_settings()

    def refresh_settings(self):
        """Read the dashboard policy before acting, including in the voice process."""
        if self.settings_path is None:
            return
        with self._settings_lock:
            try:
                cfg = json.loads(self.settings_path.read_text(encoding='utf8'))
                for key in ('enabled', 'emergency_stop', 'confirm_medium'):
                    if not isinstance(cfg[key], bool):
                        raise ValueError
                roots = cfg.get('allowed_roots')
                if roots is not None:
                    if not isinstance(roots, list) or not all(isinstance(p, str) for p in roots):
                        raise ValueError
                    candidate = FileManager()
                    candidate.allowed_roots = []
                    candidate.set_allowed_roots(roots)
                    if not candidate.allowed_roots:
                        raise ValueError
                    self.files.allowed_roots = candidate.allowed_roots
                self.permissions.set_enabled(cfg['enabled'])
                self.permissions.set_emergency_stop(cfg['emergency_stop'])
                self.permissions.confirm_medium = cfg['confirm_medium']
            except FileNotFoundError:
                return
            except (OSError, ValueError, TypeError, KeyError, AttributeError, RuntimeError):
                self.permissions.set_emergency_stop(True)

    def update_settings(self, patch):
        with self._settings_lock:
            self.refresh_settings()
            cfg = {
                'enabled': self.permissions.enabled,
                'emergency_stop': self.permissions.emergency_stopped,
                'confirm_medium': self.permissions.confirm_medium,
            }
            for key in cfg:
                if isinstance(patch.get(key), bool):
                    cfg[key] = patch[key]
            if 'allowed_roots' in patch:
                roots = patch['allowed_roots']
                if not isinstance(roots, list) or not roots or not all(isinstance(p, str) and p.strip() for p in roots):
                    raise ValueError('Choose at least one folder.')
                candidate = FileManager()
                candidate.allowed_roots = []
                candidate.set_allowed_roots(roots)
                if len(candidate.allowed_roots) != len(roots):
                    raise ValueError('Choose existing, unprotected folders.')
                cfg['allowed_roots'] = list(map(str, candidate.allowed_roots))
            else:
                cfg['allowed_roots'] = list(map(str, self.files.allowed_roots))
            if self.settings_path is None:
                raise ValueError('No settings path configured.')
            with tempfile.NamedTemporaryFile(mode='w', dir=self.settings_path.parent, delete=False, suffix='.tmp', encoding='utf8') as f:
                json.dump(cfg, f)
            try:
                os.replace(f.name, self.settings_path)
            finally:
                Path(f.name).unlink(missing_ok=True)
            self.refresh_settings()

    def execute_request(self, req: ActionRequest, active_provider_id: str = 'gemini') -> ActionResult:
        self.refresh_settings()
        decision, reason = self.permissions.evaluate(req)
        if decision == 'block':
            self.audit.log(req.action_id, req.action_name, req.parameters, req.requested_by, 'block', 'not_applicable', 'blocked', error=reason)
            return ActionResult(ok=False, action_id=req.action_id, action_name=req.action_name, status='blocked', message=reason, error=reason)

        if decision == 'confirm':
            if req.action_name == 'capture_screen':
                req.parameters['vision_provider'] = self._vision_provider(active_provider_id)
            if req.action_name in ('navigate_ui', 'read_ui', 'installed_launch', 'admin_launch'):
                try:
                    if req.action_name in ('installed_launch', 'admin_launch') and self.apps.allowed_apps is not None:
                        alias = self.apps.resolve_alias(req.parameters['application'])
                        if (alias or req.parameters['application'].lower()) not in self.apps.allowed_apps:
                            raise desktop.DesktopError('That application is disabled in settings.')
                    desktop.prepare(req, self.windows)
                except Exception as exc:
                    reason = str(exc) if isinstance(exc, desktop.DesktopError) else 'Windows could not identify the requested target.'
                    return ActionResult(ok=False, action_id=req.action_id, action_name=req.action_name,
                                        status='failed', message=reason, error=reason)
            desc, affected, dest = self._describe_confirmation(req)
            pc = self.permissions.create_confirmation(req, description=desc, affected_paths=affected, destination=dest)
            self.audit.log(req.action_id, req.action_name, req.parameters, req.requested_by, 'confirm', 'pending', 'awaiting_confirmation', message=desc)
            return ActionResult(
                ok=True,
                action_id=req.action_id,
                action_name=req.action_name,
                status='awaiting_confirmation',
                message=desc,
                confirmation=pc.to_public_dict(),
            )

        return self._run_verified(req, permission_decision='allow', confirmation_status='not_required', active_provider_id=active_provider_id)

    def confirm_and_execute(
        self,
        action_id: str,
        supplied_parameters: Optional[Dict[str, Any]] = None,
        active_provider_id: str = 'gemini',
    ) -> ActionResult:
        self.refresh_settings()
        ok, pc, err = self.permissions.verify_and_consume(action_id, expected_params=supplied_parameters)
        if not ok or pc is None:
            self.audit.log(action_id, 'unknown', supplied_parameters or {}, 'chat', 'confirm', 'rejected', 'failed', error=err)
            return ActionResult(ok=False, action_id=action_id, action_name='unknown', status='failed', message=err, error=err)

        req = ActionRequest(
            action_id=pc.action_id,
            action_name=pc.action_name,
            parameters=pc.parameters,
            risk_level=pc.risk_level,
            requested_by=pc.requested_by if pc.requested_by in ('voice', 'chat', 'system') else 'chat',
            confirmation_required=True,
            execution_status='approved',
        )
        return self._run_verified(req, permission_decision='confirm', confirmation_status='approved', active_provider_id=active_provider_id)

    def cancel_action(self, action_id: str) -> ActionResult:
        cancelled = self.permissions.cancel_confirmation(action_id)
        self.audit.log(action_id, 'pending', {}, 'chat', 'confirm', 'cancelled', 'cancelled', message='Action cancelled by user.')
        return ActionResult(
            ok=cancelled,
            action_id=action_id,
            action_name='pending',
            status='cancelled',
            message='Action cancelled.' if cancelled else 'No pending action found with that ID.',
        )

    @contextmanager
    def task_scope(self, stopped, progress):
        previous = getattr(self._scope, 'callbacks', None)
        self._scope.callbacks = (stopped, progress)
        try:
            yield
        finally:
            self._scope.callbacks = previous

    def _vision_provider(self, pid):
        if pid == 'auto':
            if self.nvidia_provider and self.nvidia_provider.is_configured():
                return 'nvidia'
            return 'gemini'
        return pid

    def _describe_confirmation(self, req: ActionRequest) -> tuple[str, List[str], str]:
        p = req.parameters
        if req.action_name == 'planned_task':
            steps = [f"{i}. {step['name']} {json.dumps(step['params'], ensure_ascii=False)}"
                     for i, step in enumerate(p['steps'], 1)]
            return 'Run this plan?\n' + '\n'.join(steps), [], ''
        if req.action_name == 'project_test':
            return 'Run the local Spidey test suite?', [], ''
        if req.action_name in ('navigate_ui', 'read_ui', 'installed_launch', 'admin_launch'):
            return desktop.describe(req), [], p.get('exe', '')
        if req.action_name == 'capture_screen':
            target = 'entire screen' if p.get('full_screen') else 'active window'
            name = {'gemini':'Gemini', 'nvidia':'NVIDIA'}.get(p.get('vision_provider'))
            detail = f'Send the image and question to {name} for analysis?' if name else 'Keep the capture local?'
            return f'Capture the {target}? {detail}', [], ''
        if req.action_name == 'create_directory':
            return f'Create folder "{p.get("name")}"?', [str(p.get('name'))], str(p.get('parent') or self.files.allowed_roots[0])
        if req.action_name == 'delete_file':
            return f'Move "{p.get("path")}" to the Recycle Bin?', [str(p.get('path'))], 'Recycle Bin'
        if req.action_name in ('move_file', 'copy_file', 'rename_file'):
            dst = str(p.get('destination') or p.get('new_name') or '')
            return f'{req.action_name.replace("_", " ").title()} "{p.get("source")}" -> "{dst}"?', [str(p.get('source'))], dst
        if req.action_name == 'close_window':
            return f'Close window matching "{p.get("target")}"? Unsaved work could be lost.', [str(p.get('target'))], ''
        return f'Confirm {req.action_name}?', [], ''

    def _run_verified(
        self,
        req: ActionRequest,
        permission_decision: str,
        confirmation_status: str,
        active_provider_id: str = 'gemini',
    ) -> ActionResult:
        with self._exec_lock:
            if req.action_id in self._completed_ids:
                return ActionResult(ok=False, action_id=req.action_id, action_name=req.action_name, status='failed', message='Duplicate execution prevented.', error='Duplicate action_id.')
            self._completed_ids.add(req.action_id)

        try:
            ok, msg, data = self._dispatch(req, active_provider_id=active_provider_id)
        except (OSError, ValueError, RuntimeError):
            ok, msg, data = False, 'Windows could not complete that action. Check the app or file permissions.', {}
        status = 'completed' if ok else 'failed'
        self.audit.log(
            req.action_id,
            req.action_name,
            req.parameters,
            req.requested_by,
            permission_decision,
            confirmation_status,
            status,
            message=msg if ok else '',
            error='' if ok else msg,
        )
        return ActionResult(ok=ok, action_id=req.action_id, action_name=req.action_name, status=status, message=msg, data=data, error='' if ok else msg)

    def _dispatch(self, req: ActionRequest, active_provider_id: str) -> tuple[bool, str, Dict[str, Any]]:
        name = req.action_name
        p = req.parameters
        stopped, progress = getattr(self._scope, 'callbacks', None) or (lambda: False, lambda _: None)
        if name in ('youtube_task', 'youtube_home'):
            from agents.browser_agent import browser
            if self.apps.allowed_apps is not None and 'chrome' not in self.apps.allowed_apps:
                return False, 'Chrome is disabled in settings.', {}
            def cancelled():
                self.refresh_settings()
                return stopped() or not self.permissions.enabled or self.permissions.emergency_stopped
            return browser.run({'home': True} if name == 'youtube_home' else p, cancelled, progress)
        if name in ('project_status', 'project_test'):
            testing = name == 'project_test'
            argv = [sys.executable, '-B', '-m', 'unittest', 'discover', '-s', 'tests'] if testing else ['git', 'status', '--short']
            try:
                run = subprocess.run(argv, cwd=PROJECT_DIR, timeout=90,
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                                     text=True, errors='replace', stdin=subprocess.DEVNULL)
            except subprocess.TimeoutExpired:
                return False, 'The project command timed out.', {}
            if run.returncode:
                return False, 'Project command failed. Check the local project.', {}
            lines = run.stdout.splitlines()
            if testing:
                return True, 'Spidey tests passed.', {'items': lines[-4:]}
            return True, f'Git reports {len(lines)} changes.', {'items': lines[:25]}
        if name in ('list_apps', 'inspect_ui', 'read_ui', 'navigate_ui', 'installed_launch', 'admin_launch'):
            try:
                return desktop.run(req, self)
            except desktop.DesktopError as exc:
                return False, str(exc), {}
            except Exception:
                return False, 'Windows could not complete this action. Check the app, its permissions and visible controls.', {}
        if name in ('sequence', 'planned_task'):
            steps = p.get('steps')
            if not isinstance(steps, list) or not 1 <= len(steps) <= 5:
                return False, 'Invalid task sequence.', {}
            requests = []
            for item in steps:
                if not isinstance(item, dict) or not isinstance(item.get('params'), dict):
                    return False, 'Invalid task step.', {}
                valid, action, _ = self.registry.validate(item.get('name'), item['params'], req.requested_by)
                if not valid or action.risk_level != 'low' or action.action_name == 'sequence':
                    return False, 'Please request sensitive actions separately.', {}
                requests.append(action)
            replies, items = [], []
            for i, action in enumerate(requests, 1):
                if stopped():
                    return False, 'Stopped before the next step.', {}
                progress(f'Step {i}/{len(requests)} - {action.action_name}')
                result = self.execute_request(action, active_provider_id)
                replies.append(result.message)
                items.extend(result.data.get('items', [])[:10])
                items.extend(result.data.get('files', [])[:10])
                items.extend(w['title'] for w in result.data.get('windows', [])[:10])
                if not result.ok:
                    return False, ' '.join(replies), {'items': items}
            return True, ' '.join(replies), {'items': items}
        if name == 'office_write':
            from .office import write_document
            return write_document(self.apps, p['application'], p['text'])
        if name == 'open_apps':
            results = [self.apps.launch(app) for app in p['applications']]
            return all(r[0] for r in results), ' '.join(r[1] for r in results), {}
        if name == 'browser_search':
            import webbrowser
            from urllib.parse import quote_plus
            urls = {'youtube': 'https://www.youtube.com/results?search_query=',
                    'google': 'https://www.google.com/search?q=',
                    'the web': 'https://www.google.com/search?q=',
                    'github': 'https://github.com/search?q=',
                    'google maps': 'https://www.google.com/maps/search/?api=1&query='}
            if p['site'] not in urls or p.get('browser') not in (None, '', 'chrome', 'edge', 'firefox'):
                return False, 'Unsupported search destination.', {}
            url = urls[p['site']] + quote_plus(p['query'])
            if p.get('browser'):
                ok, message, _ = self.apps.launch(p['browser'], args=[url])
                if not ok:
                    return False, message, {}
            elif not webbrowser.open(url):
                return False, 'I could not open your browser.', {}
            return True, 'I opened the search in your browser.', {}
        if name == 'open_folder':
            return self.files.open_file(p['path'], folder_only=True)
        if name == 'notepad_write':
            from .notepad import open_and_write
            return open_and_write(self.apps, p['text'])
        if name == 'open_application':
            return self.apps.launch(p['application'])
        if name == 'open_project':
            proj_key = p['project'].lower()
            proj_path = self.project_paths.get(proj_key)
            if not proj_path or not Path(proj_path).exists():
                ok, msg, data = self.files.search_files(proj_key, latest_only=False, limit=3)
                if ok and data.get('files'):
                    return True, f'Found files for project "{p["project"]}".', data
                return False, f'Project folder for "{p["project"]}" was not found.', {}
            return self.apps.launch('vscode', args=[proj_path])
        if name == 'list_windows':
            wins = self.windows.list_windows()
            return True, f'Found {len(wins)} visible window(s).', {'windows': wins[:20]}
        if name == 'focus_window':
            return self.windows.focus_window(p['target'])
        if name == 'minimize_window':
            return self.windows.minimize_window(p.get('target'))
        if name == 'maximize_window':
            return self.windows.maximize_window(p.get('target'))
        if name == 'restore_window':
            return self.windows.restore_window(p.get('target'))
        if name == 'close_window':
            return self.windows.close_window(p['target'])
        if name == 'search_files':
            return self.files.search_files(p['query'], extension=p.get('extension'), directory=p.get('directory'), latest_only=bool(p.get('latest_only')))
        if name == 'list_directory':
            return self.files.list_directory(p.get('directory'))
        if name == 'local_media':
            return self.files.open_local_media(p['title'])
        if name == 'open_file':
            return self.files.open_file(p['path'])
        if name == 'create_directory':
            return self.files.create_directory(p['name'], parent=p.get('parent'))
        if name == 'copy_file':
            return self.files.copy_file(p['source'], p['destination'])
        if name == 'rename_file':
            return self.files.rename_file(p['source'], p['new_name'])
        if name == 'move_file':
            return self.files.move_file(p['source'], p['destination'])
        if name == 'delete_file':
            return self.files.delete_file(p['path'])
        if name == 'get_volume':
            return self.system.get_volume()
        if name == 'set_volume':
            return self.system.set_volume(int(p['level']))
        if name == 'mute_audio':
            return self.system.mute_audio(bool(p.get('muted', True)))
        if name == 'get_battery':
            return self.system.get_battery()
        if name == 'get_system_info':
            return self.system.get_system_info()
        if name == 'get_time_date':
            return self.system.get_time_date()
        if name == 'capture_screen':
            if p.get('vision_provider') != self._vision_provider(active_provider_id):
                return False, 'The vision provider changed. Request the capture again.', {}
            return self.screen.capture_and_analyze(
                full_screen=bool(p.get('full_screen', False)),
                question=str(p.get('question') or ''),
                gemini_provider=self.gemini_provider,
                active_provider_id=p['vision_provider'],
                nvidia_provider=self.nvidia_provider,
            )
        return False, f'Unsupported action "{name}".', {}
