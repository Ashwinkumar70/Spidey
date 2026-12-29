"""Windows Task Scheduler logon startup & single-instance lock for Spidey Voice."""

import os
from pathlib import Path
import subprocess
import sys
from typing import Any, Dict, Optional

try:
    import win32api
    import win32event
    import winerror
except Exception:  # pragma: no cover
    win32api = None
    win32event = None
    winerror = None

try:
    import winreg
except Exception:  # pragma: no cover
    winreg = None

TASK_NAME = 'SpideyVoiceAgent'
LISTENER_EVENT = r'Local\SpideyVoiceListening'


def listening_status():
    if win32event is None:
        return False
    try:
        handle = win32event.OpenEvent(0x00100000, False, LISTENER_EVENT)
        try:
            return win32event.WaitForSingleObject(handle, 0) == 0
        finally:
            handle.Close()
    except Exception:
        return False


def listener_event():
    if win32event is not None:
        return win32event.CreateEvent(None, True, False, LISTENER_EVENT)
RUN_KEY_PATH = r'Software\Microsoft\Windows\CurrentVersion\Run'


class SingleInstanceLock:
    """Prevents multiple simultaneous Spidey Voice Agent instances on Windows."""

    def __init__(self, name: str = 'Global\\SpideyDesktopVoiceAgentLock'):
        self.name = name
        self._handle = None

    def acquire(self) -> bool:
        if win32event is not None and winerror is not None:
            handle = win32event.CreateMutex(None, False, self.name)
            if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
                win32api.CloseHandle(handle)
                return False
            self._handle = handle
            return True
        return True

    def release(self) -> None:
        if self._handle is not None and win32api is not None:
            try:
                win32api.CloseHandle(self._handle)
            except Exception:
                pass
            self._handle = None


class WindowsStartupManager:
    """Manages post-login Windows startup (Task Scheduler with HKCU Run fallback, no UAC/admin)."""

    def __init__(self, task_name: str = TASK_NAME, runner=None):
        self.task_name = task_name
        self._run = runner or subprocess.run

    def _reg_exists(self) -> bool:
        if winreg is None:
            return False
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_READ) as key:
                winreg.QueryValueEx(key, self.task_name)
                return True
        except OSError:
            return False

    def is_enabled(self) -> bool:
        res = self._run(
            ['schtasks', '/Query', '/TN', self.task_name],
            capture_output=True,
            text=True,
            check=False,
        )
        return res.returncode == 0 or self._reg_exists()

    def enable(self, script_path: Optional[Path] = None, python_exe: Optional[str] = None) -> Dict[str, Any]:
        target = Path(script_path) if script_path else Path(__file__).resolve().parent.parent / 'spidey_voice.py'
        py = python_exe or sys.executable
        pyw = str(Path(py).with_name('pythonw.exe'))
        exe = pyw if Path(pyw).is_file() else py
        cmd = f'"{exe}" "{target}"'
        res = self._run(
            [
                'schtasks', '/Create', '/F',
                '/SC', 'ONLOGON',
                '/TN', self.task_name,
                '/TR', cmd,
                '/RL', 'LIMITED',
            ],
            capture_output=True,
            text=True,
            check=False,
        )
        if res.returncode == 0:
            return {'ok': True, 'enabled': True, 'method': 'TaskScheduler', 'error': ''}

        # Standard non-admin Windows fallback: HKCU\...\Run (runs after user sign-in, no UAC)
        if winreg is not None:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE) as key:
                    winreg.SetValueEx(key, self.task_name, 0, winreg.REG_SZ, cmd)
                return {'ok': True, 'enabled': True, 'method': 'HKCU_Run', 'error': ''}
            except OSError as exc:
                return {'ok': False, 'enabled': False, 'error': str(exc)}

        return {
            'ok': False,
            'enabled': False,
            'error': (res.stderr or res.stdout or '').strip(),
        }

    def disable(self) -> Dict[str, Any]:
        res = self._run(
            ['schtasks', '/Delete', '/F', '/TN', self.task_name],
            capture_output=True,
            text=True,
            check=False,
        )
        reg_ok = True
        if winreg is not None:
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, RUN_KEY_PATH, 0, winreg.KEY_SET_VALUE) as key:
                    winreg.DeleteValue(key, self.task_name)
            except FileNotFoundError:
                pass
            except OSError:
                reg_ok = False
        still_enabled = self.is_enabled()
        ok = reg_ok and not still_enabled
        return {
            'ok': ok,
            'enabled': still_enabled,
            'error': '' if ok else (res.stderr or res.stdout or '').strip(),
        }

    def get_status(self) -> Dict[str, Any]:
        return {'task_name': self.task_name, 'enabled': self.is_enabled()}
