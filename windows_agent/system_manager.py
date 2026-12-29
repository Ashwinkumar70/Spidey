"""Safe Windows system information, battery, time/date, and audio volume controls."""

import ctypes
from datetime import datetime
import os
import platform
import subprocess
from typing import Any, Dict, Tuple


class SYSTEM_POWER_STATUS(ctypes.Structure):
    _fields_ = [
        ('ACLineStatus', ctypes.c_byte),
        ('BatteryFlag', ctypes.c_byte),
        ('BatteryLifePercent', ctypes.c_byte),
        ('SystemStatusFlag', ctypes.c_byte),
        ('BatteryLifeTime', ctypes.c_ulong),
        ('BatteryFullLifeTime', ctypes.c_ulong),
    ]


class MEMORYSTATUSEX(ctypes.Structure):
    _fields_ = [
        ('dwLength', ctypes.c_ulong),
        ('dwMemoryLoad', ctypes.c_ulong),
        ('ullTotalPhys', ctypes.c_ulonglong),
        ('ullAvailPhys', ctypes.c_ulonglong),
        ('ullTotalPageFile', ctypes.c_ulonglong),
        ('ullAvailPageFile', ctypes.c_ulonglong),
        ('ullTotalVirtual', ctypes.c_ulonglong),
        ('ullAvailVirtual', ctypes.c_ulonglong),
        ('sullAvailExtendedVirtual', ctypes.c_ulonglong),
    ]


class SystemManager:
    """Provides safe, non-administrative Windows system queries and volume control."""

    def get_time_date(self) -> Tuple[bool, str, Dict[str, Any]]:
        now = datetime.now()
        formatted = now.strftime('%I:%M %p, %A %d %B %Y')
        return True, f'It is {formatted}.', {'time': now.strftime('%I:%M %p'), 'date': now.strftime('%Y-%m-%d')}

    def get_battery(self) -> Tuple[bool, str, Dict[str, Any]]:
        if not hasattr(ctypes, 'windll'):
            return False, 'Battery status is only supported on Windows.', {}
        status = SYSTEM_POWER_STATUS()
        ok = ctypes.windll.kernel32.GetSystemPowerStatus(ctypes.byref(status))
        if not ok:
            return False, 'Could not read battery status.', {}
        pct = int(status.BatteryLifePercent)
        plugged = status.ACLineStatus == 1
        if pct == 255:
            return True, 'No battery detected (AC power).', {'percent': None, 'plugged_in': plugged}
        state = 'charging' if plugged else 'on battery'
        return True, f'Battery is at {pct}% ({state}).', {'percent': pct, 'plugged_in': plugged}

    def get_system_info(self) -> Tuple[bool, str, Dict[str, Any]]:
        total_gb = 0.0
        avail_gb = 0.0
        if hasattr(ctypes, 'windll'):
            mem = MEMORYSTATUSEX()
            mem.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(mem)):
                total_gb = round(mem.ullTotalPhys / (1024 ** 3), 1)
                avail_gb = round(mem.ullAvailPhys / (1024 ** 3), 1)
        info = {
            'os': f'{platform.system()} {platform.release()}',
            'machine': platform.machine(),
            'cpu_cores': os.cpu_count() or 0,
            'ram_total_gb': total_gb,
            'ram_available_gb': avail_gb,
        }
        msg = f'{info["os"]} ({info["machine"]}), {info["cpu_cores"]} logical CPUs, {avail_gb}/{total_gb} GB RAM available.'
        return True, msg, info

    def _run_audio_ps(self, script: str) -> Tuple[bool, str]:
        try:
            res = subprocess.run(
                ['powershell', '-NoProfile', '-Command', script],
                capture_output=True,
                text=True,
                timeout=6,
                check=False,
            )
            return res.returncode == 0, (res.stdout or res.stderr or '').strip()
        except Exception as exc:
            return False, str(exc)

    def get_volume(self) -> Tuple[bool, str, Dict[str, Any]]:
        ps = (
            'Add-Type -TypeDefinition @"using System;using System.Runtime.InteropServices;'
            '[Guid("5CDF2C82-841E-4546-9722-0CF74078229A"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]'
            'interface IAudioEndpointVolume{int f();int g();int h();int i();int SetMasterVolumeLevelScalar(float a,Guid b);'
            'int j();int GetMasterVolumeLevelScalar(out float a);int SetMute([MarshalAs(UnmanagedType.Bool)]bool a,Guid b);'
            'int GetMute(out bool a);}'
            '[Guid("D666063F-1587-4E43-81F1-B948E807363F"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]'
            'interface IMMDevice{int Activate(ref Guid a,int b,IntPtr c,[MarshalAs(UnmanagedType.IUnknown)]out object d);}'
            '[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]'
            'interface IMMDeviceEnumerator{int f();int GetDefaultAudioEndpoint(int a,int b,out IMMDevice c);}'
            '[ComImport,Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]class MMDE{}'
            'public class Vol{public static int Get(){var e=(IMMDeviceEnumerator)new MMDE();IMMDevice d;e.GetDefaultAudioEndpoint(0,1,out d);'
            'object o;var g=typeof(IAudioEndpointVolume).GUID;d.Activate(ref g,23,IntPtr.Zero,out o);'
            'float v;((IAudioEndpointVolume)o).GetMasterVolumeLevelScalar(out v);return (int)Math.Round(v*100);}}"'
            '@; [Vol]::Get()'
        )
        ok, out = self._run_audio_ps(ps)
        if ok and out.isdigit():
            lvl = int(out)
            return True, f'Current volume is {lvl}%.', {'level': lvl}
        return False, 'Could not read current volume.', {}

    def set_volume(self, level: int) -> Tuple[bool, str, Dict[str, Any]]:
        if not isinstance(level, int) or not 0 <= level <= 100:
            return False, 'Volume level must be an integer between 0 and 100.', {}
        scalar = level / 100.0
        ps = (
            'Add-Type -TypeDefinition @"using System;using System.Runtime.InteropServices;'
            '[Guid("5CDF2C82-841E-4546-9722-0CF74078229A"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]'
            'interface IAudioEndpointVolume{int f();int g();int h();int i();int SetMasterVolumeLevelScalar(float a,Guid b);'
            'int j();int GetMasterVolumeLevelScalar(out float a);int SetMute([MarshalAs(UnmanagedType.Bool)]bool a,Guid b);'
            'int GetMute(out bool a);}'
            '[Guid("D666063F-1587-4E43-81F1-B948E807363F"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]'
            'interface IMMDevice{int Activate(ref Guid a,int b,IntPtr c,[MarshalAs(UnmanagedType.IUnknown)]out object d);}'
            '[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]'
            'interface IMMDeviceEnumerator{int f();int GetDefaultAudioEndpoint(int a,int b,out IMMDevice c);}'
            '[ComImport,Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]class MMDE{}'
            'public class Vol{public static void Set(float s){var e=(IMMDeviceEnumerator)new MMDE();IMMDevice d;e.GetDefaultAudioEndpoint(0,1,out d);'
            'object o;var g=typeof(IAudioEndpointVolume).GUID;d.Activate(ref g,23,IntPtr.Zero,out o);'
            '((IAudioEndpointVolume)o).SetMasterVolumeLevelScalar(s,Guid.Empty);}}"'
            f'@; [Vol]::Set({scalar:.2f})'
        )
        ok, err = self._run_audio_ps(ps)
        if ok:
            return True, f'Volume set to {level}%.', {'level': level}
        return False, f'Could not set volume: {err}', {}

    def mute_audio(self, muted: bool = True) -> Tuple[bool, str, Dict[str, Any]]:
        flag = '$true' if muted else '$false'
        ps = (
            'Add-Type -TypeDefinition @"using System;using System.Runtime.InteropServices;'
            '[Guid("5CDF2C82-841E-4546-9722-0CF74078229A"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]'
            'interface IAudioEndpointVolume{int f();int g();int h();int i();int SetMasterVolumeLevelScalar(float a,Guid b);'
            'int j();int GetMasterVolumeLevelScalar(out float a);int SetMute([MarshalAs(UnmanagedType.Bool)]bool a,Guid b);'
            'int GetMute(out bool a);}'
            '[Guid("D666063F-1587-4E43-81F1-B948E807363F"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]'
            'interface IMMDevice{int Activate(ref Guid a,int b,IntPtr c,[MarshalAs(UnmanagedType.IUnknown)]out object d);}'
            '[Guid("A95664D2-9614-4F35-A746-DE8DB63617E6"),InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]'
            'interface IMMDeviceEnumerator{int f();int GetDefaultAudioEndpoint(int a,int b,out IMMDevice c);}'
            '[ComImport,Guid("BCDE0395-E52F-467C-8E3D-C4579291692E")]class MMDE{}'
            'public class Vol{public static void Mute(bool m){var e=(IMMDeviceEnumerator)new MMDE();IMMDevice d;e.GetDefaultAudioEndpoint(0,1,out d);'
            'object o;var g=typeof(IAudioEndpointVolume).GUID;d.Activate(ref g,23,IntPtr.Zero,out o);'
            '((IAudioEndpointVolume)o).SetMute(m,Guid.Empty);}}"'
            f'@; [Vol]::Mute({flag})'
        )
        ok, err = self._run_audio_ps(ps)
        if ok:
            return True, ('Audio muted.' if muted else 'Audio unmuted.'), {'muted': bool(muted)}
        return False, f'Could not update mute state: {err}', {}
