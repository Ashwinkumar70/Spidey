"""Insert literal text into a newly opened Notepad editor only."""

import ctypes
import threading
import time

_launch_lock = threading.Lock()


def _editors():
    import win32gui
    import win32process
    import win32api
    from pathlib import Path

    found = {}

    def visit(window, _):
        if win32gui.GetClassName(window).lower() != 'notepad':
            return
        pid = win32process.GetWindowThreadProcessId(window)[1]
        process = win32api.OpenProcess(0x1000, False, pid)
        try:
            path = ctypes.create_unicode_buffer(32768)
            size = ctypes.c_uint(len(path))
            if not ctypes.windll.kernel32.QueryFullProcessImageNameW(
                ctypes.c_void_p(int(process)), 0, path, ctypes.byref(size)
            ) or Path(path.value).name.lower() != 'notepad.exe':
                return
        finally:
            process.Close()

        def child(hwnd, _):
            if win32gui.GetClassName(hwnd).lower() in ('edit', 'richeditd2dpt', 'richedit50w'):
                found[hwnd] = window

        win32gui.EnumChildWindows(window, child, None)

    win32gui.EnumWindows(visit, None)
    return found


def _message(hwnd, msg, count=0, buffer=None):
    result = ctypes.c_size_t()
    if not ctypes.windll.user32.SendMessageTimeoutW(
        ctypes.c_void_p(hwnd), msg, count, buffer, 2, 1500, ctypes.byref(result)
    ):
        raise OSError('Notepad did not respond.')
    return result.value


def _write(hwnd, text):
    # EM_REPLACESEL is undoable. No global keystrokes, clipboard or saved file.
    if _message(hwnd, 0x000E):  # WM_GETTEXTLENGTH
        return False
    text = text.replace('\r\n', '\n').replace('\r', '\n')
    payload = ctypes.create_unicode_buffer(text.replace('\n', '\r\n'))
    _message(hwnd, 0x00C2, 1, payload)
    check = ctypes.create_unicode_buffer(len(payload) + 1)
    _message(hwnd, 0x000D, len(check), check)  # WM_GETTEXT
    return check.value.replace('\r\n', '\n').replace('\r', '\n') == text


def open_and_write(apps, text):
    try:
        import win32gui
        with _launch_lock:
            previous = _editors()
            ok, message, data = apps.launch('notepad')
            if not ok:
                return False, message, data
            deadline = time.monotonic() + 8
            candidate = None
            while time.monotonic() < deadline:
                time.sleep(0.1)
                windows = _editors()
                fresh = [h for h in windows if h not in previous and win32gui.IsWindowVisible(h)]
                if len(fresh) != 1:
                    candidate = None
                    continue
                editor = fresh[0]
                window = windows[editor]
                # Browser focus may remain on chat. A new top-level window
                # can receive a direct editor message without taking focus.
                if window in previous.values() and window != win32gui.GetForegroundWindow():
                    candidate = None
                    continue
                if candidate != (editor, window):
                    candidate = (editor, window)
                    continue
                if not win32gui.IsWindowEnabled(editor):
                    continue
                if _write(editor, text):
                    return True, 'Typed the text in a new, unsaved Notepad document.', data
                return False, 'Could not verify the text. Please check Notepad.', data
            return False, 'No new Notepad editor was available. Nothing was typed.', data
    except ImportError:
        return False, 'Notepad typing requires Windows and pywin32.', {}
    except Exception:
        return False, 'Could not verify the new Notepad editor. Please check Notepad.', {}
