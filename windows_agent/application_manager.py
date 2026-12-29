"""Approved Windows application discovery, alias resolution, and safe launching."""

import os
from pathlib import Path
import shutil
import subprocess
from typing import Any, Dict, List, Optional, Tuple
import webbrowser

try:
    import winreg
except Exception:  # pragma: no cover
    winreg = None

APP_ALIASES: Dict[str, str] = {
    'chrome': 'chrome',
    'google chrome': 'chrome',
    'browser': 'chrome',
    'edge': 'edge',
    'microsoft edge': 'edge',
    'msedge': 'edge',
    'vscode': 'vscode',
    'vs code': 'vscode',
    'visual studio code': 'vscode',
    'code': 'vscode',
    'notepad': 'notepad',
    'calculator': 'calculator',
    'calc': 'calculator',
    'explorer': 'explorer',
    'file explorer': 'explorer',
    'files': 'explorer',
    'antigravity': 'antigravity',
    'chatgpt': 'chatgpt',
}

APP_CATALOG: Dict[str, Dict[str, Any]] = {
    'chrome': {
        'display': 'Google Chrome',
        'executables': ('chrome.exe', 'chrome'),
        'process_names': ('chrome.exe',),
        'common_paths': (
            r'C:\Program Files\Google\Chrome\Application\chrome.exe',
            r'C:\Program Files (x86)\Google\Chrome\Application\chrome.exe',
            r'%LOCALAPPDATA%\Google\Chrome\Application\chrome.exe',
        ),
    },
    'edge': {
        'display': 'Microsoft Edge',
        'executables': ('msedge.exe', 'msedge'),
        'process_names': ('msedge.exe',),
        'common_paths': (
            r'C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe',
            r'C:\Program Files\Microsoft\Edge\Application\msedge.exe',
        ),
    },
    'vscode': {
        'display': 'Visual Studio Code',
        'executables': ('Code.exe', 'code.cmd', 'code'),
        'process_names': ('Code.exe',),
        'common_paths': (
            r'%LOCALAPPDATA%\Programs\Microsoft VS Code\Code.exe',
            r'C:\Program Files\Microsoft VS Code\Code.exe',
        ),
    },
    'notepad': {
        'display': 'Notepad',
        'executables': ('notepad.exe', 'notepad'),
        'process_names': ('notepad.exe', 'Notepad.exe'),
        'common_paths': (r'C:\Windows\System32\notepad.exe',),
    },
    'calculator': {
        'display': 'Windows Calculator',
        'executables': ('calc.exe', 'calc'),
        'process_names': ('CalculatorApp.exe', 'calc.exe'),
        'common_paths': (r'C:\Windows\System32\calc.exe',),
    },
    'explorer': {
        'display': 'File Explorer',
        'executables': ('explorer.exe', 'explorer'),
        'process_names': ('explorer.exe',),
        'common_paths': (r'C:\Windows\explorer.exe',),
    },
    'antigravity': {
        'display': 'Antigravity',
        'executables': ('Antigravity.exe', 'antigravity.exe'),
        'process_names': ('Antigravity.exe', 'antigravity.exe'),
        'common_paths': (
            r'%LOCALAPPDATA%\Programs\Antigravity\Antigravity.exe',
            r'C:\Program Files\Antigravity\Antigravity.exe',
        ),
    },
    'chatgpt': {
        'display': 'ChatGPT',
        'url': 'https://chatgpt.com',
        'executables': (),
        'process_names': (),
        'common_paths': (),
    },
}


for _name, _exe, _aliases in (
    ('Word', 'WINWORD', ['microsoft word', 'ms word']),
    ('Excel', 'EXCEL', ['microsoft excel', 'ms excel']),
    ('PowerPoint', 'POWERPNT', ['power point', 'microsoft powerpoint']),
    ('Outlook', 'OUTLOOK', ['microsoft outlook']),
    ('Paint', 'mspaint', ['ms paint']),
    ('Firefox', 'firefox', ['mozilla firefox']),
    ('Spotify', 'Spotify', []),
    ('VLC', 'vlc', ['vlc media player']),
    ('Snipping Tool', 'SnippingTool', ['snip']),
    ('Task Manager', 'taskmgr', []),
):
    _key = _name.lower()
    APP_ALIASES.update({alias: _key for alias in [_key, *_aliases]})
    APP_CATALOG[_key] = dict(display=_name, executables=(_exe + '.exe',),
                             process_names=(_exe + '.exe',), common_paths=())

for _site, _url in {
    'google': 'https://www.google.com/', 'youtube': 'https://www.youtube.com/',
    'gmail': 'https://mail.google.com/', 'github': 'https://github.com/',
    'whatsapp': 'https://web.whatsapp.com/', 'google drive': 'https://drive.google.com/',
    'google docs': 'https://docs.google.com/', 'google maps': 'https://maps.google.com/',
    'linkedin': 'https://www.linkedin.com/', 'google sheets': 'https://sheets.google.com/',
}.items():
    APP_ALIASES[_site] = _site
    APP_CATALOG[_site] = dict(display=_site.title(), url=_url, executables=(), process_names=(), common_paths=())


class ApplicationManager:
    """Discovers and launches only explicitly approved Windows applications."""

    def __init__(self, custom_paths: Optional[Dict[str, str]] = None, allowed_apps: Optional[List[str]] = None):
        self.custom_paths: Dict[str, str] = dict(custom_paths or {})
        self.allowed_apps: Optional[set] = set(allowed_apps) if allowed_apps is not None else None

    def resolve_alias(self, name: str) -> Optional[str]:
        norm = str(name or '').strip().lower()
        return APP_ALIASES.get(norm)

    def _lookup_app_paths_registry(self, exe_name: str) -> Optional[str]:
        if winreg is None:
            return None
        for root in (winreg.HKEY_CURRENT_USER, winreg.HKEY_LOCAL_MACHINE):
            try:
                key_path = rf'SOFTWARE\Microsoft\Windows\CurrentVersion\App Paths\{exe_name}'
                with winreg.OpenKey(root, key_path) as key:
                    val, _ = winreg.QueryValueEx(key, '')
                    if val and Path(val.strip('"')).is_file():
                        return val.strip('"')
            except OSError:
                continue
        return None

    def discover_application(self, app_id: str) -> Optional[str]:
        spec = APP_CATALOG.get(app_id)
        if not spec:
            return None
        if app_id in self.custom_paths:
            p = Path(os.path.expandvars(self.custom_paths[app_id]))
            if p.is_file():
                return str(p)
        for exe in spec['executables']:
            found = shutil.which(exe)
            if found:
                return found
            reg_found = self._lookup_app_paths_registry(exe)
            if reg_found:
                return reg_found
        for raw_path in spec['common_paths']:
            expanded = Path(os.path.expandvars(raw_path))
            if expanded.is_file():
                return str(expanded)
        return None

    def _running_process_blob(self) -> str:
        try:
            res = subprocess.run(['tasklist', '/NH'], capture_output=True, text=True, check=False, timeout=4)
            return (res.stdout or '').lower()
        except Exception:
            return ''

    def is_running(self, app_id: str) -> bool:
        spec = APP_CATALOG.get(app_id)
        if not spec or not spec['process_names']:
            return False
        out = self._running_process_blob()
        return any(proc.lower() in out for proc in spec['process_names'])

    def list_discovered(self) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        proc_blob = self._running_process_blob()
        for app_id, spec in APP_CATALOG.items():
            path = self.discover_application(app_id)
            running = any(proc.lower() in proc_blob for proc in spec['process_names']) if spec['process_names'] else False
            out.append({
                'id': app_id,
                'display': spec['display'],
                'installed': bool(path or spec.get('url')),
                'path': path or spec.get('url', ''),
                'running': running,
            })
        return out

    def launch(self, application: str, args: Optional[List[str]] = None) -> Tuple[bool, str, Dict[str, Any]]:
        app_id = self.resolve_alias(application)
        if not app_id or app_id not in APP_CATALOG:
            return False, f'Application "{application}" is not in the approved application list.', {}
        if self.allowed_apps is not None and app_id not in self.allowed_apps:
            return False, f'Application "{app_id}" is disabled in settings.', {}

        spec = APP_CATALOG[app_id]
        if 'url' in spec:
            if not webbrowser.open(spec['url']):
                return False, 'I could not open the browser.', {}
            return True, f'Opened {spec["display"]}.', {'app_id': app_id, 'url': spec['url']}

        exe_path = self.discover_application(app_id)
        if not exe_path:
            return False, f'{spec["display"]} was not found on this PC.', {'app_id': app_id, 'installed': False}

        # Launch immediately. Running-state discovery belongs to the settings view.
        cmd = [exe_path] + (list(args) if args else [])
        try:
            subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return True, f'{spec["display"]} is open.', {
                'app_id': app_id,
                'path': exe_path,
            }
        except Exception as exc:
            return False, f'Failed to launch {spec["display"]}: {exc}', {'app_id': app_id}
