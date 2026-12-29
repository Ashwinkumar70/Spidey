"""Safe Windows window enumeration, focus, minimize, maximize, restore, and close."""

import ctypes
from ctypes import wintypes
from typing import Any, Dict, List, Optional, Tuple

user32 = ctypes.windll.user32 if hasattr(ctypes, 'windll') else None

SW_RESTORE = 9
SW_MINIMIZE = 6
SW_MAXIMIZE = 3
WM_CLOSE = 0x0010


class WindowManager:
    """Manages visible Windows application windows via Win32 user32 APIs."""

    def list_windows(self) -> List[Dict[str, Any]]:
        if user32 is None:
            return []
        windows: List[Dict[str, Any]] = []
        enum_proc = ctypes.WINFUNCTYPE(ctypes.c_bool, wintypes.HWND, wintypes.LPARAM)

        def _callback(hwnd, _lparam):
            if not user32.IsWindowVisible(hwnd):
                return True
            length = user32.GetWindowTextLengthW(hwnd)
            if length <= 0:
                return True
            buf = ctypes.create_unicode_buffer(length + 1)
            user32.GetWindowTextW(hwnd, buf, length + 1)
            title = buf.value.strip()
            if not title or title in ('Program Manager', 'Windows Input Experience'):
                return True
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            windows.append({'hwnd': int(hwnd), 'title': title, 'pid': int(pid.value)})
            return True

        user32.EnumWindows(enum_proc(_callback), 0)
        return windows

    def find_window(self, target: Optional[str] = None) -> Optional[Dict[str, Any]]:
        if user32 is None:
            return None
        if not target:
            hwnd = int(user32.GetForegroundWindow())
            if hwnd:
                length = user32.GetWindowTextLengthW(hwnd)
                buf = ctypes.create_unicode_buffer(length + 1)
                user32.GetWindowTextW(hwnd, buf, length + 1)
                return {'hwnd': hwnd, 'title': buf.value.strip(), 'pid': 0}
            return None

        needle = target.strip().lower()
        for win in self.list_windows():
            if needle in win['title'].lower():
                return win
        return None

    def focus_window(self, target: str) -> Tuple[bool, str, Dict[str, Any]]:
        win = self.find_window(target)
        if not win:
            return False, f'No visible window matching "{target}" was found.', {}
        try:
            user32.ShowWindow(win['hwnd'], SW_RESTORE)
            user32.SetForegroundWindow(win['hwnd'])
            return True, f'Switched to "{win["title"]}".', win
        except Exception as exc:
            return False, f'Could not focus window: {exc}', win

    def minimize_window(self, target: Optional[str] = None) -> Tuple[bool, str, Dict[str, Any]]:
        win = self.find_window(target)
        if not win:
            return False, 'No matching window found to minimize.', {}
        try:
            user32.ShowWindow(win['hwnd'], SW_MINIMIZE)
            return True, f'Minimized "{win["title"]}".', win
        except Exception as exc:
            return False, f'Could not minimize window: {exc}', win

    def maximize_window(self, target: Optional[str] = None) -> Tuple[bool, str, Dict[str, Any]]:
        win = self.find_window(target)
        if not win:
            return False, 'No matching window found to maximize.', {}
        try:
            user32.ShowWindow(win['hwnd'], SW_MAXIMIZE)
            return True, f'Maximized "{win["title"]}".', win
        except Exception as exc:
            return False, f'Could not maximize window: {exc}', win

    def restore_window(self, target: Optional[str] = None) -> Tuple[bool, str, Dict[str, Any]]:
        win = self.find_window(target)
        if not win:
            return False, 'No matching window found to restore.', {}
        try:
            user32.ShowWindow(win['hwnd'], SW_RESTORE)
            return True, f'Restored "{win["title"]}".', win
        except Exception as exc:
            return False, f'Could not restore window: {exc}', win

    def close_window(self, target: str) -> Tuple[bool, str, Dict[str, Any]]:
        win = self.find_window(target)
        if not win:
            return False, f'No visible window matching "{target}" was found.', {}
        try:
            user32.PostMessageW(win['hwnd'], WM_CLOSE, 0, 0)
            return True, f'Sent close request to "{win["title"]}".', win
        except Exception as exc:
            return False, f'Could not close window: {exc}', win
