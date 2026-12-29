"""Windows Shell app discovery and window-scoped desktop commands."""

from contextlib import contextmanager
import re
import threading
import time


class DesktopError(Exception):
    pass


@contextmanager
def apartment():
    import pythoncom
    pythoncom.CoInitialize()
    try:
        yield
    finally:
        pythoncom.CoUninitialize()


def _apps():
    from win32com.client import Dispatch
    folder = Dispatch('Shell.Application').Namespace('shell:AppsFolder')
    if folder is None:
        raise DesktopError('Windows could not read the installed app list.')
    for item in folder.Items():
        if item.Name and item.Path:
            yield item


def installed(query=''):
    with apartment():
        return sorted({item.Name for item in _apps() if query.casefold() in item.Name.casefold()},
                      key=str.casefold)


def resolve_app(name):
    matches = [item for item in _apps() if item.Name.casefold() == name.casefold()]
    if len(matches) != 1:
        raise DesktopError('No unique installed app with that name. Try “list installed apps”.')
    return matches[0]


def _window(manager, name):
    needle = name.casefold()
    matches = [w for w in manager.list_windows() if needle in w['title'].casefold()]
    exact = [w for w in matches if needle == w['title'].casefold()]
    matches = exact or matches
    if not matches:
        raise DesktopError('No matching window. Open the app first or use “list windows”.')
    if len(matches) != 1:
        raise DesktopError('More than one window matches. Use a unique window title.')
    return matches[0]


def _key_codes(keys):
    from win32con import (VK_TAB, VK_RETURN, VK_ESCAPE, VK_CONTROL, VK_SHIFT,
                          VK_LEFT, VK_RIGHT, VK_DOWN, VK_UP, VK_HOME, VK_END,
                          VK_NEXT, VK_PRIOR, VK_SPACE)
    names = {'tab': VK_TAB, 'enter': VK_RETURN, 'escape': VK_ESCAPE, 'esc': VK_ESCAPE,
             'left': VK_LEFT, 'right': VK_RIGHT, 'up': VK_UP, 'down': VK_DOWN,
             'home': VK_HOME, 'end': VK_END, 'page down': VK_NEXT, 'page up': VK_PRIOR,
             'space': VK_SPACE}
    keys = re.sub(r'\s*\+\s*', ' ', keys.lower().replace('control ', 'ctrl '))
    if keys in names:
        return [names[keys]]
    if keys == 'shift tab':
        return [VK_SHIFT, VK_TAB]
    if re.fullmatch(r'ctrl [acfnosz]', keys):
        return [VK_CONTROL, ord(keys[-1].upper())]
    raise DesktopError('Use a navigation key or Ctrl+A, C, F, N, O, S or Z.')


def parse(command):
    """Return an action and arguments, or None for the ordinary planner."""
    q = command.strip().rstrip('.?!')
    match = re.fullmatch(r'(?:list|show|find)(?: my| all)? (?:installed |start menu )?(?:apps|applications)(?: (?:matching|named|containing) (.+))?', q, re.I)
    if match:
        return 'list_apps', {'query': match[1] or ''}
    match = re.fullmatch(r'(?:run|open|launch|start) (.+?) as (?:an )?(?:administrator|admin)', q, re.I)
    if match:
        return 'admin_launch', {'application': match[1].strip('"')}
    match = re.fullmatch(r'(?:inspect(?: window)?|(?:show|list) (?:buttons|controls) (?:in|on)) (.+)', q, re.I)
    if match:
        return 'inspect_ui', {'target': match[1].strip('"')}
    match = re.fullmatch(r'read (?:window|visible text in) (.+)', q, re.I)
    if match:
        return 'read_ui', {'target': match[1].strip('"')}
    verbs = r'(?:click|select|press|focus|type|scroll|double click|right click|move mouse to)'
    head = re.fullmatch(r'(?:in|on) (.+?)(?:,\s*|\s+)(' + verbs + r' .+)', q, re.I)
    tail = re.fullmatch(r'(' + verbs + r' .+) (?:in|on) (.+)', q, re.I)
    if head:
        target, body = head.groups()
    elif tail:
        body, target = tail.groups()
    else:
        return None
    steps = []
    # Quoted text is always one literal, never an additional instruction.
    for part in re.split(r'\s+(?:and\s+)?then\s+(?=(?:[^"]*"[^"]*")*[^"]*$)', body, flags=re.I):
        match = re.fullmatch(r'(' + verbs + r') (.+)', part.strip().rstrip(','), re.I)
        if not match or len(steps) >= 10:
            raise DesktopError('Use up to ten named actions separated by “then”.')
        op, arg = match[1].lower(), match[2].strip()
        step = {'op': op, 'arg': arg.strip('"')}
        if op == 'type':
            field = re.fullmatch(r'"([^"]+)" (?:into|in) (.+)', arg, re.I)
            if not field:
                raise DesktopError('Use: In APP type "text" into FIELD.')
            step.update(text=field[1], arg=field[2].strip('"'))
        elif op == 'press':
            _key_codes(arg)
        elif op == 'scroll' and arg.lower() not in ('up', 'down'):
            raise DesktopError('Choose scroll up or scroll down.')
        if not step['arg'] or len(step['arg']) > 160:
            raise DesktopError('Choose a shorter, nonempty control label.')
        steps.append(step)
    return 'navigate_ui', {'target': target.strip('"'), 'steps': steps}


def prepare(req, manager):
    p = req.parameters
    if req.action_name in ('navigate_ui', 'read_ui'):
        p['window'] = _window(manager, p['target'])
    elif req.action_name in ('installed_launch', 'admin_launch'):
        with apartment():
            item = resolve_app(p['application'])
            p['identity'] = item.Path
            if req.action_name == 'admin_launch':
                p['exe'] = _executable(item)


def _executable(item):
    from pathlib import Path
    import os
    path = Path(os.path.expandvars(item.ExtendedProperty('System.Link.TargetParsingPath') or ''))
    if item.Name.casefold() == 'notepad' and not path.is_absolute():
        import win32api
        path = Path(win32api.GetSystemDirectory()) / 'notepad.exe'
    if not path.is_absolute() or path.drive.startswith('\\') or path.suffix.lower() != '.exe' or not path.is_file():
        raise DesktopError('This app has no local Windows executable available for administrator launch.')
    return str(path.resolve())


def describe(req):
    p = req.parameters
    if req.action_name == 'read_ui':
        return f'Read visible labels from {p["window"]["title"]} into this conversation?'
    if req.action_name == 'navigate_ui':
        actions = [s['op'] + ' ' + (f'"{s["text"]}" into ' if 'text' in s else '') + s['arg']
                   for s in p['steps']]
        return f'In {p["window"]["title"]}, ' + ', then '.join(actions) + '?'
    if req.action_name == 'admin_launch':
        return f'Ask Windows to run {p["application"]} as administrator? Review the Windows approval prompt.'
    return f'Open the installed app “{p["application"]}”?'


_input_lock = threading.Lock()


def run(req, executor):
    p = req.parameters
    if req.action_name == 'list_apps':
        apps = installed(p['query'])
        return True, f'Found {len(apps)} registered apps.', {'items': apps}
    with apartment():
        if req.action_name in ('installed_launch', 'admin_launch'):
            item = resolve_app(p['application'])
            if item.Path != p['identity']:
                raise DesktopError('The app changed. Please request it again.')
            if req.action_name == 'admin_launch':
                import win32api
                if _executable(item) != p['exe']:
                    raise DesktopError('The executable changed. Please request it again.')
                win32api.ShellExecute(0, 'runas', p['exe'], None, None, 1)
                return True, 'Windows accepted the administrator launch request.', {}
            item.InvokeVerb()
            return True, f'Asked Windows to open {item.Name}.', {}
        from comtypes.client import GetModule, CreateObject
        api = GetModule('UIAutomationCore.dll')
        ui = CreateObject(api.CUIAutomation, interface=api.IUIAutomation)
        if req.action_name == 'inspect_ui':
            win = _window(executor.windows, p['target'])
            items = [f'{kind} — {label}' for _, kind, label in _controls(ui, api, win['hwnd'])]
            return True, f'Found {len(items)} visible controls in {win["title"]}.', {'items': items}
        if req.action_name == 'read_ui':
            win = p['window']
            if win not in executor.windows.list_windows():
                raise DesktopError('The target window changed. Please inspect it again.')
            labels = [label for _, _, label in _controls(ui, api, win['hwnd'], text_only=True)]
            return True, f'Found {len(labels)} text labels in {win["title"]}.', {'items': labels}
        if not _input_lock.acquire(blocking=False):
            raise DesktopError('Another navigation task is active.')
        try:
            for index, step in enumerate(p['steps']):
                executor.refresh_settings()
                if executor.permissions.emergency_stopped or not executor.permissions.enabled:
                    raise DesktopError('Windows control was stopped.')
                win = p['window']
                if win not in executor.windows.list_windows():
                    raise DesktopError('The target window changed. Please inspect it again.')
                try:
                    _act(ui, api, win['hwnd'], step)
                except DesktopError as exc:
                    raise DesktopError(f'Stopped at step {index+1}. {exc}') from exc
                time.sleep(.12)
            return True, f'Completed {len(p["steps"])} step(s) in {win["title"]}.', {}
        finally:
            _input_lock.release()


def _controls(ui, api, hwnd, text_only=False):
    root = ui.ElementFromHandle(hwnd)
    elements = root.FindAll(api.TreeScope_Descendants, ui.CreatePropertyCondition(api.UIA_IsControlElementPropertyId, True))
    for i in range(min(elements.Length, 1500)):
        element = elements.GetElement(i)
        try:
            if element.CurrentIsPassword or element.CurrentIsOffscreen or not element.CurrentIsEnabled:
                continue
            kind = element.CurrentLocalizedControlType or 'control'
            label = (element.CurrentName or ('' if text_only else element.CurrentAutomationId) or '').strip()
            if text_only:
                if element.CurrentControlType == api.UIA_TextControlTypeId and label:
                    yield element, kind, label[:300]
            elif label and len(label) <= 160 and element.CurrentControlType not in (
                api.UIA_TextControlTypeId, api.UIA_PaneControlTypeId, api.UIA_GroupControlTypeId
            ):
                yield element, kind, label
        except OSError:
            continue


def _belongs_to(ui, element, hwnd):
    # Packaged apps can have a frame host with a separate process ID.
    root = ui.ElementFromHandle(hwnd)
    walker = ui.RawViewWalker
    for _ in range(64):
        if not element:
            break
        if ui.CompareElements(root, element):
            return True
        element = walker.GetParentElement(element)
    return False


def _act(ui, api, hwnd, step):
    import win32api, win32gui, win32con
    op, arg = step['op'], step['arg']
    if op in ('press', 'scroll', 'double click', 'right click', 'move mouse to'):
        if win32gui.GetForegroundWindow() != hwnd:
            try:
                if win32gui.IsIconic(hwnd):
                    win32gui.ShowWindow(hwnd, win32con.SW_RESTORE)
                win32gui.SetForegroundWindow(hwnd)
            except Exception:
                pass
            time.sleep(.15)
        if win32gui.GetForegroundWindow() != hwnd:
            try:
                ui.ElementFromHandle(hwnd).SetFocus()
            except Exception:
                pass
            time.sleep(.15)
        if win32gui.GetForegroundWindow() != hwnd:
            raise DesktopError('Select the requested window and try again. No input sent.')
    if op == 'press':
        keys = _key_codes(arg)
        focused = ui.GetFocusedElement()
        if not focused or focused.CurrentIsPassword or not _belongs_to(ui, focused, hwnd):
            raise DesktopError('Cannot verify a non-password keyboard target.')
        if any(win32api.GetAsyncKeyState(k) & 0x8000 for k in (
            win32con.VK_CONTROL, win32con.VK_SHIFT, win32con.VK_MENU, win32con.VK_LWIN, win32con.VK_RWIN
        )):
            raise DesktopError('Release any held modifier keys and try again.')
        held = []
        try:
            for key in keys:
                if win32gui.GetForegroundWindow() != hwnd:
                    raise DesktopError('Focus moved.')
                win32api.keybd_event(key, 0, 0, 0)
                held.append(key)
        finally:
            for key in reversed(held):
                win32api.keybd_event(key, 0, win32con.KEYEVENTF_KEYUP, 0)
        return
    if op == 'scroll':
        root = ui.ElementFromHandle(hwnd)
        controls = root.FindAll(api.TreeScope_Subtree, ui.CreatePropertyCondition(api.UIA_IsScrollPatternAvailablePropertyId, True))
        panels = []
        for i in range(controls.Length):
            elt = controls.GetElement(i)
            if elt.CurrentIsOffscreen or elt.CurrentIsPassword:
                continue
            panel = elt.GetCurrentPattern(api.UIA_ScrollPatternId).QueryInterface(api.IUIAutomationScrollPattern)
            if panel.CurrentVerticallyScrollable:
                panels.append(panel)
        if len(panels) != 1:
            raise DesktopError('No unique scrollable panel. Try pressing Page Down or Page Up.')
        panels[0].Scroll(api.ScrollAmount_NoAmount, api.ScrollAmount_LargeIncrement if arg.lower() == 'down' else api.ScrollAmount_LargeDecrement)
        return
    matches = [e for e, kind, name in _controls(ui, api, hwnd)
               if arg.casefold() in (name.casefold(), f'{kind} {name}'.casefold())]
    if len(matches) != 1:
        raise DesktopError('No unique visible control matches. Inspect the window to check its labels.')
    element = matches[0]
    if op == 'type':
        if element.CurrentControlType != api.UIA_EditControlTypeId or element.CurrentIsPassword:
            raise DesktopError('Choose a non-password edit field.')
        value = element.GetCurrentPattern(api.UIA_ValuePatternId)
        if not value:
            raise DesktopError('This field does not support direct text entry.')
        field = value.QueryInterface(api.IUIAutomationValuePattern)
        if field.CurrentIsReadOnly or field.CurrentValue:
            raise DesktopError('Choose an empty editable field.')
        field.SetValue(step['text'])
        if field.CurrentValue != step['text']:
            raise DesktopError('The field did not retain the requested text.')
    elif op == 'focus':
        element.SetFocus()
    elif op in ('click', 'select'):
        for pattern, method in [('Invoke', 'Invoke'), ('SelectionItem', 'Select'), ('Toggle', 'Toggle'), ('ExpandCollapse', 'Expand')]:
            obj = element.GetCurrentPattern(getattr(api, 'UIA_' + pattern + 'PatternId'))
            if obj:
                interface = obj.QueryInterface(getattr(api, 'IUIAutomation' + pattern + 'Pattern'))
                getattr(interface, method)()
                return
        raise DesktopError('This control has no supported click action.')
    elif op in ('double click', 'right click', 'move mouse to'):
        box = element.CurrentBoundingRectangle
        point = ((box.left + box.right)//2, (box.top + box.bottom)//2)
        win32api.SetCursorPos(point)
        if op == 'move mouse to':
            return
        down, up = (8, 16) if op == 'right click' else (2, 4)
        for _ in range(2 if op == 'double click' else 1):
            if (win32gui.GetForegroundWindow() != hwnd or win32gui.GetCursorPos() != point
                    or win32gui.GetAncestor(win32gui.WindowFromPoint(point), 2) != hwnd):
                raise DesktopError('The target moved or is covered.')
            win32api.mouse_event(down, 0, 0)
            win32api.mouse_event(up, 0, 0)
