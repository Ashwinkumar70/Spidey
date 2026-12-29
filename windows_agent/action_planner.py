"""Converts natural-language Windows instructions into validated structured actions."""

import re
from typing import Any, Dict, Optional, Tuple

from .action_registry import ActionRegistry
from .models import ActionRequest

BLOCKED_PHRASES = (
    (re.compile(r'\b(disable|turn\s+off)\s+(windows\s+)?(defender|antivirus|firewall)\b', re.I), 'disable_antivirus'),
    (re.compile(r'\b(steal|extract|dump)\s+(browser\s+)?(passwords?|cookies?|credentials?)\b', re.I), 'extract_passwords'),
    (re.compile(r'\bbypass\s+(windows\s+)?(auth|authentication|login|uac)\b', re.I), 'bypass_auth'),
    (re.compile(r'\b(run|execute)\s+(powershell|cmd|script)\b', re.I), 'run_powershell'),
)


class ActionPlanner:
    """Plans structured, allowlisted Windows actions from user instructions."""

    def __init__(self, registry: Optional[ActionRegistry] = None):
        self.registry = registry or ActionRegistry()

    def plan(self, text: str, requested_by: str = 'chat') -> Tuple[Optional[ActionRequest], str]:
        """Return (ActionRequest, error_or_empty). Returns (None, '') if not a Windows action."""
        q = str(text or '').strip()
        if not q:
            return None, ''
        q = re.sub(r'^(?:hey\s+spidey[,\s]+)?(?:(?:can|could|would)\s+you\s+)?(?:please\s+)?', '', q, flags=re.I)
        if requested_by == 'voice':
            q = re.sub(r'^openward(?=\s+and\s+(?:type|write|enter)\b)', 'Open Word', q, flags=re.I)
            q = re.sub(r'^open\s+(?:the\s+)?note\s+pad\b', 'Open Notepad', q, flags=re.I)
        ql = q.lower()
        from . import desktop
        if not any(pattern.search(q) for pattern, _ in BLOCKED_PHRASES):
            try:
                command = desktop.parse(q)
            except desktop.DesktopError as exc:
                return None, str(exc)
            if command:
                return self._build(*command, requested_by)
        if not re.search(r'''["'“”‘’]|\b(?:write|type|enter|search|google|youtube)\b''', q, re.I):
            parts = re.split(r'\s*,?\s+(?:and\s+)?then\s+', q, flags=re.I)
            if len(parts) > 1:
                if len(parts) > 5:
                    return None, 'Please give me up to five steps at a time.'
                steps = []
                for part in parts:
                    step, error = self.plan(part, requested_by)
                    if not step or step.risk_level != 'low':
                        return None, error or 'Please ask for that step separately so I can check it with you.'
                    steps.append({'name': step.action_name, 'params': step.parameters})
                return self._build('sequence', {'steps': steps}, requested_by)

        # Parse the literal before other rules can interpret its contents as commands.
        note = re.fullmatch(
            r'(?:open|launch|start)\s+(?:the\s+)?(?:(?:microsoft|ms)\s+)?(note\s*pad|word|excel|powerpoint)'
            r'(?:\s*,\s*|\s+)(?:and\s+)?(?:then\s+)?(?:type|write|enter)\s+'
            r'(?:(?:the\s+)?text(?:\s*:\s*|\s+))?(.+)', q, re.I | re.S,
        )
        if note:
            app = note[1].lower().replace(' ', '')
            value = note[2].strip()
            if not value:
                return None, 'What should I type?'
            pairs = {'"': '"', "'": "'", '“': '”', '‘': '’'}
            if value[0] in pairs:
                end = pairs[value[0]]
                if value[-1] in '.?!' and value[-2:-1] == end:
                    value = value[:-1]
                if len(value) < 2 or not value.endswith(end):
                    return None, 'Close the quotation marks around the text.'
                value = value[1:-1]
            if app != 'notepad':
                return self._build('office_write', {'application': app, 'text': value}, requested_by)
            return self._build('notepad_write', {'text': value}, requested_by)

        # 1. Explicit security-blocked intent detection
        for pat, blocked_name in BLOCKED_PHRASES:
            if pat.search(q):
                _ok, req, err = self.registry.validate(blocked_name, {}, requested_by=requested_by)
                return req, err

        # Match the full request before scanning for individual device keywords.
        search = re.fullmatch(
            r'(?:(?:open|launch|start)\s+(chrome|google chrome|edge|firefox|youtube|google|github|google maps)'
            r'\s*,?\s+(?:and\s+)?(?:then\s+)?)?(?:search(?:\s+(youtube|google maps|google|github|the web))?|google|youtube)'
            r'\s+(?:for\s+)?(.+)', q, re.I)
        if search:
            target = (search[1] or '').lower().replace('google chrome', 'chrome')
            browser = target if target in ('chrome', 'edge', 'firefox') else ''
            site = (search[2] or ('' if browser else target) or ('youtube' if ql.startswith('youtube ') else 'google')).lower()
            if not re.match(r'^search\s+(?:for\s+)?files?\b', ql):
                return self._build('browser_search', {'site': site, 'browser': browser,
                    'query': search[3].strip('"')}, requested_by)

        def path(value):
            return value.strip().strip('"').strip("'")

        pair = re.fullmatch(r'(copy|move|rename)\s+(?:the\s+)?(?:file\s+)?(.+?)\s+to\s+(.+)', q, re.I)
        if pair:
            action = pair[1].lower()
            dest = 'new_name' if action == 'rename' else 'destination'
            return self._build(action + '_file', {'source': path(pair[2]), dest: path(pair[3])}, requested_by)
        folder = re.fullmatch(r'(open|show|list)\s+(?:my\s+)?(?:folder\s+(.+)|(?:files\s+in\s+)?(desktop|documents|downloads)(?:\s+folder)?[.?!]*)', q, re.I)
        if folder:
            target = path(folder[2] or folder[3])
            if folder[1].lower() == 'open':
                return self._build('open_folder', {'path': target}, requested_by)
            return self._build('list_directory', {'directory': target}, requested_by)
        file = re.fullmatch(r'open\s+(?:the\s+)?file\s+(.+)', q, re.I)
        if file:
            return self._build('open_file', {'path': path(file[1])}, requested_by)
        restore = re.fullmatch(r'restore\s+(.+?)[.?!]*', q, re.I)
        if restore:
            return self._build('restore_window', {'target': restore[1]}, requested_by)
        multi = re.fullmatch(r'(?:open|launch|start)\s+(.+?)[.?!]*', q, re.I)
        if multi:
            apps = re.split(r'\s*(?:,\s*(?:and\s+)?|\s+and\s+)(?:then\s+)?(?:open\s+)?', multi[1], flags=re.I)
            if len(apps) > 1:
                from .application_manager import APP_ALIASES
                if len(apps) > 5 or not all(a.lower() in APP_ALIASES for a in apps):
                    return None, 'Please name up to five supported apps to open together.'
                return self._build('open_apps', {'applications': apps}, requested_by)

        # 2. Volume & system queries
        vol_m = re.search(r'\b(?:set\s+)?volume\s+(?:to\s+)?(\d{1,3})\s*%?(?:\s*percent)?\b', ql)
        if vol_m:
            return self._build('set_volume', {'level': int(vol_m.group(1))}, requested_by)
        if re.search(r'\b(?:get|current|check)\s+volume\b', ql):
            return self._build('get_volume', {}, requested_by)
        if re.search(r'\bunmute\s*(?:audio|volume|sound)?\b', ql):
            return self._build('mute_audio', {'muted': False}, requested_by)
        if re.search(r'\bmute\s*(?:audio|volume|sound)?\b', ql) and 'mic' not in ql:
            return self._build('mute_audio', {'muted': True}, requested_by)
        if re.search(r'\b(?:battery\s+status|check\s+battery|how\s+much\s+battery)\b', ql):
            return self._build('get_battery', {}, requested_by)
        if re.search(r'\b(?:system\s+info|system\s+information|ram\s+and\s+cpu)\b', ql):
            return self._build('get_system_info', {}, requested_by)

        # 3. Screen capture (explicit only)
        if re.search(r'\b(?:take\s+a?\s*screenshot|capture\s+(?:the\s+)?screen|screenshot\s+and\s+explain)\b', ql):
            full = 'full screen' in ql or 'fullscreen' in ql or 'entire screen' in ql
            return self._build('capture_screen', {'full_screen': full, 'question': q}, requested_by)

        # 4. Window controls
        if re.search(r'\b(?:list|show)\s+(?:open\s+)?windows\b', ql):
            return self._build('list_windows', {}, requested_by)
        sw_m = re.match(r'^(?:hey\s+spidey[,\s]+)?(?:switch\s+to|focus(?:\s+on)?)\s+(?:the\s+)?(.+?)[.?!]*$', q, re.I)
        if sw_m:
            return self._build('focus_window', {'target': sw_m.group(1).strip()}, requested_by)
        min_m = re.match(r'^(?:hey\s+spidey[,\s]+)?minimize(?:\s+(?:the\s+)?(?:current\s+window|window))?(?:\s+(.+?))?[.?!]*$', q, re.I)
        if min_m:
            target = (min_m.group(1) or '').strip()
            params = {'target': target} if target else {}
            return self._build('minimize_window', params, requested_by)
        max_m = re.match(r'^(?:hey\s+spidey[,\s]+)?maximize(?:\s+(?:the\s+)?(?:current\s+window|window))?(?:\s+(.+?))?[.?!]*$', q, re.I)
        if max_m:
            target = (max_m.group(1) or '').strip()
            params = {'target': target} if target else {}
            return self._build('maximize_window', params, requested_by)
        cls_m = re.match(r'^(?:hey\s+spidey[,\s]+)?close\s+(?:the\s+)?(.+?)[.?!]*$', q, re.I)
        if cls_m:
            return self._build('close_window', {'target': cls_m.group(1).strip()}, requested_by)

        # 5. File & Folder controls
        mkdir_m = re.fullmatch(r'(?:create|make)\s+(?:a\s+)?(?:new\s+)?(?:folder|directory)\s+(?:(?:called|named)\s+)?(.+?)(?:\s+(?:in|on)\s+(?:my\s+)?(desktop|documents|downloads))?[.?!]*', q, re.I)
        if mkdir_m:
            params = {'name': path(mkdir_m[1])}
            if mkdir_m[2]:
                params['parent'] = mkdir_m[2]
            return self._build('create_directory', params, requested_by)

        if re.search(r'\bfind\s+(?:my\s+)?latest\s+python\s+file\b', ql):
            return self._build('search_files', {'query': '*', 'extension': '.py', 'latest_only': True}, requested_by)

        search_m = re.match(r'^(?:hey\s+spidey[,\s]+)?(?:find|search(?:\s+for)?)\s+(?:file|files)\s+(.+?)[.?!]*$', q, re.I)
        if search_m:
            return self._build('search_files', {'query': search_m.group(1).strip()}, requested_by)

        del_m = re.match(r'^(?:hey\s+spidey[,\s]+)?delete\s+(?:file|folder)\s+(.+?)[.?!]*$', q, re.I)
        if del_m:
            return self._build('delete_file', {'path': del_m.group(1).strip()}, requested_by)

        # 6. Project & Application Launch
        proj_m = re.match(r'^(?:hey\s+spidey[,\s]+)?open\s+(?:my\s+)?([a-zA-Z0-9 _-]+?)\s+project[.?!]*$', q, re.I)
        if proj_m:
            return self._build('open_project', {'project': proj_m.group(1).strip()}, requested_by)

        open_m = re.match(r'^(?:hey\s+spidey[,\s]+)?(?:open|launch|start)\s+(?:the\s+|a\s+|an\s+|my\s+)?(.+?)[.?!]*$', q, re.I)
        if open_m:
            target = open_m.group(1).strip()
            from .application_manager import APP_ALIASES
            if target.lower() not in APP_ALIASES:
                return self._build('installed_launch', {'application': target.strip('"')}, requested_by)
            return self._build('open_application', {'application': target}, requested_by)

        return None, ''

    def _build(self, action_name: str, params: Dict[str, Any], requested_by: str) -> Tuple[Optional[ActionRequest], str]:
        ok, req, err = self.registry.validate(action_name, params, requested_by=requested_by)
        if not ok:
            return req, err
        return req, ''
