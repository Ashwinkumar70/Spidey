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
             'space': VK_SPACE, 'space bar': VK_SPACE, 'backspace': 8, 'delete': 46}
    keys = re.sub(r'\s*(?:\+|\bplus\b)\s*', ' ', keys.lower().replace('control', 'ctrl'))
    keys = re.sub(r'^(?:the )?(\w+) arrow(?: key)?$', r'\1', keys)
    keys = re.sub(r'^the | key$', '', keys)
    if re.fullmatch('[a-z0-9]', keys):
        return [ord(keys.upper())]
    if keys in names:
        return [names[keys]]
    if keys == 'shift tab':
        return [VK_SHIFT, VK_TAB]
    if re.fullmatch(r'ctrl [acfnoszy]', keys):
        return [VK_CONTROL, ord(keys[-1].upper())]
    raise DesktopError('Use a navigation key, letter, digit, Backspace, Delete or Ctrl+A/C/F/N/O/S/Y/Z.')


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
    verbs = r'(?:click|select|press|focus|type|scroll|double[ -]click|right[ -]click|left[ -]click|move (?:the )?(?:mouse|cursor) to)'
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
        match = re.fullmatch(r'(' + verbs + r') (.+)', part.strip().rstrip(',.!'), re.I)
        if not match or len(steps) >= 10:
            raise DesktopError('Use up to ten named actions separated by “then”.')
        op, arg = match[1].lower(), match[2].strip()
        op = 'move mouse to' if op.startswith('move ') else op.replace('-', ' ')
        step = {'op': op, 'arg': arg.strip('"')}
        if op in ('click', 'left click', 'double click', 'right click', 'move mouse to'):
            point = re.fullmatch(r'(?:at )?(\d{1,5})(?:,\s*|\s+)(\d{1,5})', arg, re.I)
            if point and (op == 'move mouse to' or arg.lower().startswith('at ')):
                step['point'] = [int(value) for value in point.groups()]
                step['arg'] = 'at window position %d, %d' % tuple(step['point'])
            elif not arg.startswith('"'):
                step['arg'] = re.sub(r'^(?:on )?(?:the )?', '', arg, flags=re.I)
        if op == 'type':
            field = re.fullmatch(r'(?:"([^"]+)"|([^"]+?)) (?:into|in) (.+)', arg, re.I)
            if not field:
                raise DesktopError('Use: In APP type "text" into FIELD.')
            value = field[1] or field[2]
            if not value.isprintable() or len(value) > 500:
                raise DesktopError('Use up to 500 printable characters.')
            step.update(text=value, arg=field[3].strip('"'))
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
        if any('point' in s for s in p.get('steps', [])):
            import win32gui
            hwnd = p['window']['hwnd']
            if win32gui.IsIconic(hwnd):
                raise DesktopError('Restore the window before choosing a position.')
            p['bounds'] = list(win32gui.GetClientRect(hwnd))
            for step in p['steps']:
                if 'point' in step:
                    _check_point(step['point'], p['bounds'])
    elif req.action_name in ('installed_launch', 'admin_launch'):
        with apartment():
            item = resolve_app(p['application'])
            p['identity'] = item.Path
            if req.action_name == 'admin_launch':
                p['exe'] = _executable(item)


def _check_point(point, bounds):
    x, y = point
    if not (0 <= x < bounds[2] and 0 <= y < bounds[3]):
        raise DesktopError('That position is outside the window. Use coordinates from the top left of its content.')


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
    if 'playlist' in p:
        return f'Open Apple Music and play “{p["playlist"]}” from your library?'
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
            if 'playlist' in p and item.Path != 'AppleInc.AppleMusicWin_nzyj5cx40ttqa!App':
                raise DesktopError('I could not verify the Apple Music app.')
            item.InvokeVerb()
            if 'playlist' in p:
                return _library_playlist(executor, p['playlist'])
            return True, f'Asked Windows to open {item.Name}.', {}
        from comtypes.client import GetModule, CreateObject
        api = GetModule('UIAutomationCore.dll')
        ui = CreateObject(api.CUIAutomation, interface=api.IUIAutomation)
        if req.action_name == 'inspect_ui':
            win = _window(executor.windows, p['target'])
            items = [f'{kind} — {label}' for _, kind, label in _controls(ui, api, win['hwnd'])]
            import win32gui
            _, _, width, height = win32gui.GetClientRect(win['hwnd'])
            return True, f'Found {len(items)} visible controls in {win["title"]}. Content size is {width} by {height}.', {'items': items}
        if req.action_name == 'read_ui':
            win = p['window']
            if win not in executor.windows.list_windows():
                raise DesktopError('The target window changed. Please inspect it again.')
            labels = [label for _, _, label in _controls(ui, api, win['hwnd'], text_only=True)]
            return True, f'Found {len(labels)} text labels in {win["title"]}.', {'items': labels}
        if not _input_lock.acquire(blocking=False):
            raise DesktopError('Another navigation task is active.')
        try:
            stopped, progress = getattr(executor._scope, 'callbacks', None) or (lambda: False, lambda _: None)
            for index, step in enumerate(p['steps']):
                executor.refresh_settings()
                if stopped() or executor.permissions.emergency_stopped or not executor.permissions.enabled:
                    raise DesktopError('Windows control was stopped.')
                progress(f'Step {index+1}: {step["op"]}')
                win = p['window']
                if win not in executor.windows.list_windows():
                    raise DesktopError('The target window changed. Please inspect it again.')
                try:
                    _act(ui, api, win['hwnd'], step, p.get('bounds'))
                except DesktopError as exc:
                    raise DesktopError(f'Stopped at step {index+1}. {exc}') from exc
                time.sleep(.12)
            return True, f'Completed {len(p["steps"])} step(s) in {win["title"]}.', {}
        finally:
            _input_lock.release()


def _library_playlist(executor, title):
    """Only select an exact library entry. Never search the public catalog."""
    from comtypes.client import CreateObject, GetModule
    import win32process
    import win32api
    import win32con
    from pathlib import Path
    api = GetModule('UIAutomationCore.dll')
    ui = CreateObject(api.CUIAutomation, interface=api.IUIAutomation)
    deadline = time.monotonic() + 8
    stopped, _ = getattr(executor._scope, 'callbacks', None) or (lambda: False, None)
    while time.monotonic() < deadline and not stopped():
        matches = [w for w in executor.windows.list_windows() if w['title'] == 'Apple Music']
        if len(matches) == 1:
            hwnd = matches[0]['hwnd']
            pid = win32process.GetWindowThreadProcessId(hwnd)[1]
            proc = win32api.OpenProcess(win32con.PROCESS_QUERY_INFORMATION | win32con.PROCESS_VM_READ, False, pid)
            try:
                path = Path(win32process.GetModuleFileNameEx(proc, 0))
            finally:
                proc.Close()
            if path.name.lower() != 'applemusic.exe' or 'appleinc.applemusicwin_' not in str(path).lower():
                raise DesktopError('I could not verify the Apple Music window.')
            controls = list(_controls(ui, api, hwnd))
            if any(e.CurrentAutomationId == 'Sidebar_AllPlaylists' for e, _, _ in controls):
                break
        time.sleep(.2)
    else:
        raise DesktopError('I could not see the Apple Music library.')
    entries = [e for e, _, name in controls if name.casefold() == title.casefold()
               and e.CurrentAutomationId.startswith('Sidebar_Playlist')
               and e.CurrentControlType == api.UIA_ListItemControlTypeId]
    if len(entries) != 1:
        if any(label == 'Sign in' for _, _, label in controls):
            raise DesktopError('Apple Music is open. Sign in to see your library playlists.')
        raise DesktopError(f'I couldn’t find a unique visible playlist named “{title}” in your library.')
    if stopped():
        raise DesktopError('Cancelled.')
    entry = entries[0]
    selection = entry.GetCurrentPattern(api.UIA_SelectionItemPatternId)
    if not selection:
        raise DesktopError('Select the playlist in the Apple Music sidebar.')
    selection = selection.QueryInterface(api.IUIAutomationSelectionItemPattern)
    selection.Select()
    # Require a playlist-specific play button, never the global transport.
    for _ in range(16):
        time.sleep(.2)
        if stopped() or not selection.CurrentIsSelected:
            raise DesktopError('The selection changed. Playback cancelled.')
        buttons = [e for e, _, name in _controls(ui, api, hwnd)
                   if e.CurrentControlType == api.UIA_ButtonControlTypeId
                   and name.casefold() in ('play ' + title.casefold(), 'play playlist ' + title.casefold())]
        if len(buttons) == 1 and _belongs_to(ui, buttons[0], hwnd):
            invoke = buttons[0].GetCurrentPattern(api.UIA_InvokePatternId)
            if invoke and not stopped():
                invoke.QueryInterface(api.IUIAutomationInvokePattern).Invoke()
                return True, f'I asked Apple Music to play “{title}”.', {}
    raise DesktopError('I selected your playlist. I couldn’t verify its Play button.')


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


def _act(ui, api, hwnd, step, bounds=None):
    import win32api, win32gui, win32con
    op, arg = step['op'], step['arg']
    if 'point' in step or op in ('press', 'scroll', 'left click', 'double click', 'right click', 'move mouse to') or (op == 'type' and arg.lower() == 'focused field'):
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
    if 'point' in step:
        if list(win32gui.GetClientRect(hwnd)) != bounds:
            raise DesktopError('The window was resized. Please choose a new position.')
        _check_point(step['point'], bounds)
        point = win32gui.ClientToScreen(hwnd, tuple(step['point']))
        return _pointer(hwnd, point, op)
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
    if op == 'type' and arg.lower() == 'focused field':
        focused = ui.GetFocusedElement()
        if not focused or not _belongs_to(ui, focused, hwnd):
            raise DesktopError('Cannot verify the focused field.')
        matches = [focused]
    else:
        matches = [e for e, kind, name in _controls(ui, api, hwnd)
                   if arg.casefold() in (name.casefold(), f'{kind} {name}'.casefold(), f'{name} {kind}'.casefold())]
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
    elif op in ('left click', 'double click', 'right click', 'move mouse to'):
        box = element.CurrentBoundingRectangle
        point = ((box.left + box.right)//2, (box.top + box.bottom)//2)
        _pointer(hwnd, point, op)


def _pointer(hwnd, point, op):
    import win32api, win32gui, win32con
    def check_target():
        if (win32gui.GetForegroundWindow() != hwnd
                or win32gui.GetAncestor(win32gui.WindowFromPoint(point), 2) != hwnd):
            raise DesktopError('The target moved or is covered.')
        if any(win32api.GetAsyncKeyState(k) & 0x8000 for k in (
                win32con.VK_LBUTTON, win32con.VK_RBUTTON, win32con.VK_CONTROL,
                win32con.VK_SHIFT, win32con.VK_MENU, win32con.VK_LWIN, win32con.VK_RWIN)):
            raise DesktopError('Release held mouse buttons and modifier keys first.')
    check_target()
    win32api.SetCursorPos(point)
    if op == 'move mouse to':
        return
    down, up = (8, 16) if op == 'right click' else (2, 4)
    for _ in range(2 if op == 'double click' else 1):
        check_target()
        if win32gui.GetCursorPos() != point:
            raise DesktopError('The cursor moved.')
        win32api.mouse_event(down, 0, 0)
        win32api.mouse_event(up, 0, 0)
