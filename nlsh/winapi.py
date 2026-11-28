"""The raw Windows API calls of the Windows backend (0.7.0), behind one object.

Everything here is ctypes against documented Win32 / COM interfaces of Windows 11
(user32, shell32, ole32 + Core Audio, powrprof, advapi32, kernel32, iphlpapi,
wlanapi) or a fixed call of a built-in tool; no third-party module. The backend
(nlsh/windows.py, winsysinfo.py, winreminders.py, winawake.py) only talks to an
instance of WinAPI, so tests replace it with a fake (tests/test_windows_backend.py)
and the plan / preview / undo logic runs on any OS. Importing this module never
touches the system: the DLLs are loaded on first use.

Errors are raised as OSError (with the Windows error text) or WinError subclasses
of it; callers turn them into messages for people.
"""

import ctypes
import json
import os
import subprocess
import sys
import uuid

if sys.platform == "win32":
    from ctypes import wintypes
else:  # pragma: no cover - the types are only used on Windows
    wintypes = None

HRESULT = ctypes.c_long

_DLLS = {}


def _dll(name):
    """Our own WinDLL objects (never ctypes.windll's shared ones, whose argtypes other code may set)."""
    lib = _DLLS.get(name)
    if lib is None:
        lib = _DLLS[name] = ctypes.WinDLL(name, use_last_error=True)
        if name == "kernel32":
            H, D = wintypes.HANDLE, wintypes.DWORD
            lib.GetCurrentProcess.restype = H
            lib.OpenProcess.argtypes = [D, wintypes.BOOL, D]
            lib.OpenProcess.restype = H
            lib.CloseHandle.argtypes = [H]
            lib.CreateToolhelp32Snapshot.argtypes = [D, D]
            lib.CreateToolhelp32Snapshot.restype = H
            lib.Process32FirstW.argtypes = [H, ctypes.c_void_p]
            lib.Process32NextW.argtypes = [H, ctypes.c_void_p]
            lib.GetExitCodeProcess.argtypes = [H, ctypes.POINTER(D)]
            lib.GetProcessTimes.argtypes = [H] + [ctypes.c_void_p] * 4
            lib.QueryFullProcessImageNameW.argtypes = [H, D, wintypes.LPWSTR, ctypes.POINTER(D)]
            lib.OpenEventW.argtypes = [D, wintypes.BOOL, wintypes.LPCWSTR]
            lib.OpenEventW.restype = H
            lib.SetEvent.argtypes = [H]
            lib.TerminateProcess.argtypes = [H, wintypes.UINT]
            lib.LocalFree.argtypes = [ctypes.c_void_p]
            lib.LocalFree.restype = ctypes.c_void_p
        elif name == "advapi32":
            H, D = wintypes.HANDLE, wintypes.DWORD
            lib.OpenProcessToken.argtypes = [H, D, ctypes.POINTER(H)]
            lib.GetTokenInformation.argtypes = [H, ctypes.c_int, ctypes.c_void_p, D, ctypes.POINTER(D)]
            lib.LookupPrivilegeValueW.argtypes = [wintypes.LPCWSTR, wintypes.LPCWSTR, ctypes.c_void_p]
            lib.AdjustTokenPrivileges.argtypes = [H, wintypes.BOOL, ctypes.c_void_p, D, ctypes.c_void_p,
                                                  ctypes.c_void_p]
        elif name == "user32":
            lib.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
            lib.IsWindowVisible.argtypes = [wintypes.HWND]
            lib.GetWindow.argtypes = [wintypes.HWND, wintypes.UINT]
            lib.GetWindow.restype = wintypes.HWND
            lib.PostMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
        elif name == "wlanapi":
            lib.WlanOpenHandle.argtypes = [wintypes.DWORD, ctypes.c_void_p, ctypes.POINTER(wintypes.DWORD),
                                           ctypes.POINTER(wintypes.HANDLE)]
            lib.WlanEnumInterfaces.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)]
            lib.WlanQueryInterface.argtypes = [wintypes.HANDLE, ctypes.c_void_p, ctypes.c_int, ctypes.c_void_p,
                                               ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(ctypes.c_void_p),
                                               ctypes.POINTER(ctypes.c_int)]
            lib.WlanFreeMemory.argtypes = [ctypes.c_void_p]
            lib.WlanCloseHandle.argtypes = [wintypes.HANDLE, ctypes.c_void_p]
        elif name == "ole32":
            lib.CoInitializeEx.argtypes = [ctypes.c_void_p, wintypes.DWORD]
            lib.CoInitializeEx.restype = HRESULT
            lib.CoCreateInstance.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                             ctypes.POINTER(ctypes.c_void_p)]
            lib.CoCreateInstance.restype = HRESULT
            lib.CoTaskMemFree.argtypes = [ctypes.c_void_p]
        elif name == "iphlpapi":
            lib.GetAdaptersAddresses.argtypes = [wintypes.ULONG, wintypes.ULONG, ctypes.c_void_p, ctypes.c_void_p,
                                                 ctypes.POINTER(wintypes.ULONG)]
            lib.GetAdaptersAddresses.restype = wintypes.ULONG
    return lib


def _last_error():
    return ctypes.WinError(ctypes.get_last_error())

# Known folders (KNOWNFOLDERID)
FOLDERID = {
    "desktop": "B4BFCC3A-DB2C-424C-B029-7FE99A87C641",
    "documents": "FDD39AD0-238F-46AF-ADB4-6C85480369C7",
    "downloads": "374DE290-123F-4565-9164-39C4925E467B",
    "music": "4BD8D571-6D19-48D3-BE97-422220080E43",
    "pictures": "33E28130-4E1E-4676-835A-98395C3BC3BB",
    "videos": "18989B1D-99B5-455B-841C-AB7C74E4DDFC",
    "profile": "5E6C858F-0E22-4760-9AFE-EA3317B67173",
}
# The known-folder prefixes Get-StartApps writes in front of program paths.
PROGRAM_FOLDERS = {
    "6D809377-6AF0-444B-8957-A3773F02200E": "ProgramFiles",       # FOLDERID_ProgramFilesX64
    "7C5A40EF-A0FB-4BFC-874A-C0F2E0B9FA8E": "ProgramFiles(x86)",  # FOLDERID_ProgramFilesX86
    "1AC14E77-02E7-4E5D-B744-2EB1AE5198B7": "System",             # FOLDERID_System
    "D65231B0-B2F1-4857-A4CE-A8E7C6EA7D27": "SystemX86",          # FOLDERID_SystemX86
    "F38BF404-1D43-42F2-9305-67DE0B28FC23": "Windows",            # FOLDERID_Windows
    "F1B32785-6FBA-4FCF-9D55-7B8E7F157091": "LocalAppData",       # FOLDERID_LocalAppData
    "3EB685DB-65F9-4CF6-A03A-E3EF65729F3D": "RoamingAppData",     # FOLDERID_RoamingAppData
    "5E6C858F-0E22-4760-9AFE-EA3317B67173": "Profile",            # FOLDERID_Profile
    "62AB5D82-FDC1-4DC3-A9DD-070D1D495D97": "ProgramData",        # FOLDERID_ProgramData
    "905E63B6-C1BF-494E-B29C-65B732D3D21A": "ProgramFilesNative",  # FOLDERID_ProgramFiles
}

# Windows 11 power modes (powrprof.h, PowerSetUserConfiguredACPowerMode)
POWER_MODES = {
    "power-saver": "961cc777-2547-4f9d-8174-7d86181b8a7a",    # GUID_POWER_MODE_BEST_EFFICIENCY
    "balanced": "00000000-0000-0000-0000-000000000000",       # GUID_POWER_MODE_NONE
    "performance": "ded574b5-45a0-4f42-8737-46345c09c238",    # GUID_POWER_MODE_BEST_PERFORMANCE
}

# SIDs that may own / write a user-defined action file (nlsh/plugins.py)
SID_SYSTEM = "S-1-5-18"
SID_ADMINS = "S-1-5-32-544"
SID_TRUSTED_INSTALLER = "S-1-5-80-956008885-3418522649-1831038044-1853292631-2271478464"
SID_OWNER_RIGHTS = "S-1-3-4"
SID_CREATOR_OWNER = "S-1-3-0"

# Media keys (winuser.h)
VK_MEDIA = {"next": 0xB0, "previous": 0xB1, "stop": 0xB2, "toggle": 0xB3}

POWERSHELL = "powershell.exe"     # Windows PowerShell 5.1: it is on every Windows 11 and has WinRT


def windows_dir(environ=None):
    environ = os.environ if environ is None else environ
    return environ.get("SystemRoot") or environ.get("windir") or r"C:\Windows"


def system_tool(name, environ=None):
    """Absolute path of a built-in tool in System32 (never a PATH lookup). A Windows path on any OS."""
    import ntpath
    if name == POWERSHELL:
        return ntpath.join(windows_dir(environ), "System32", "WindowsPowerShell", "v1.0", "powershell.exe")
    return ntpath.join(windows_dir(environ), "System32", name)


def powershell_argv(script, environ=None):
    """A fixed script for Windows PowerShell: -EncodedCommand (UTF-16LE base64), so no
    quoting of the command line is involved, no profile, no prompt."""
    import base64
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    return [system_tool(POWERSHELL, environ), "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
            "-EncodedCommand", encoded]


def _guid(text):
    class GUID(ctypes.Structure):
        _fields_ = [("bytes", ctypes.c_ubyte * 16)]
    return GUID.from_buffer_copy(uuid.UUID(text).bytes_le)


def _guid_text(raw):
    return str(uuid.UUID(bytes_le=bytes(raw)))


class WinError(OSError):
    pass


def _check_hr(hr, what):
    if hr < 0:
        code = hr & 0xFFFFFFFF
        raise WinError(f"{what}: HRESULT 0x{code:08X} ({ctypes.FormatError(code & 0xFFFF).strip()})")
    return hr


def _vtcall(obj, index, argtypes, *args, restype=HRESULT):
    """Call method `index` of a COM interface pointer (c_void_p)."""
    vtbl = ctypes.cast(obj, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p))).contents
    proto = ctypes.WINFUNCTYPE(restype, ctypes.c_void_p, *argtypes)
    return proto(vtbl[index])(obj, *args)


def _release(obj):
    if obj:
        _vtcall(obj, 2, [], restype=ctypes.c_ulong)


class _COM:
    """CoInitializeEx for the duration of a `with` block (any apartment that is already there is fine)."""

    def __enter__(self):
        hr = _dll("ole32").CoInitializeEx(None, 0x2)      # COINIT_APARTMENTTHREADED
        self.uninit = hr in (0, 1)                               # S_OK, S_FALSE (RPC_E_CHANGED_MODE: keep)
        return self

    def __exit__(self, *exc):
        if self.uninit:
            _dll("ole32").CoUninitialize()
        return False


CLSID_MMDeviceEnumerator = "BCDE0395-E52F-467C-8E3D-C4579291692E"
IID_IMMDeviceEnumerator = "A95664D2-9614-4F35-A746-DE8DB63617E6"
IID_IAudioEndpointVolume = "5CDF2C82-841E-4546-9722-0CF74078229A"
CLSCTX_ALL = 0x17
E_NOTFOUND = 0x80070490


class NoDevice(WinError):
    pass


class WinAPI:
    """The real system. Every method is one documented call (or a short sequence of them)."""

    # -- registry ----------------------------------------------------------------------------
    def reg_get_dword(self, path, name, hive="HKCU"):
        import winreg
        root = winreg.HKEY_CURRENT_USER if hive == "HKCU" else winreg.HKEY_LOCAL_MACHINE
        try:
            with winreg.OpenKey(root, path) as key:
                value, kind = winreg.QueryValueEx(key, name)
        except FileNotFoundError:
            return None
        return value if kind == winreg.REG_DWORD else None

    def reg_set_dword(self, path, name, value):
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, path, 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, int(value))

    def reg_get(self, path, name, hive="HKLM"):
        import winreg
        root = winreg.HKEY_CURRENT_USER if hive == "HKCU" else winreg.HKEY_LOCAL_MACHINE
        try:
            with winreg.OpenKey(root, path) as key:
                return winreg.QueryValueEx(key, name)[0]
        except OSError:
            return None

    def reg_key_time(self, path, hive="HKCU"):
        """Last write time of a registry key (100 ns units), or None."""
        import winreg
        root = winreg.HKEY_CURRENT_USER if hive == "HKCU" else winreg.HKEY_LOCAL_MACHINE
        try:
            with winreg.OpenKey(root, path) as key:
                return winreg.QueryInfoKey(key)[2]
        except OSError:
            return None

    def broadcast_setting_change(self, area):
        """SendMessageTimeoutW(HWND_BROADCAST, WM_SETTINGCHANGE, 0, area, SMTO_ABORTIFHUNG, 1000 ms)."""
        user32 = _dll("user32")
        user32.SendMessageTimeoutW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPCWSTR,
                                               wintypes.UINT, wintypes.UINT, ctypes.POINTER(ctypes.c_size_t)]
        user32.SendMessageTimeoutW.restype = ctypes.c_size_t
        result = ctypes.c_size_t()
        return bool(user32.SendMessageTimeoutW(0xFFFF, 0x001A, 0, area, 0x0002, 1000, ctypes.byref(result)))

    # -- Core Audio ----------------------------------------------------------------------------
    def _with_endpoint(self, flow, fn):
        """fn(IAudioEndpointVolume pointer) on the default endpoint: flow "render" (playback) or
        "capture" (microphone), role eMultimedia."""
        ole32 = _dll("ole32")
        with _COM():
            enum, dev, vol = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
            try:
                clsid, iid = _guid(CLSID_MMDeviceEnumerator), _guid(IID_IMMDeviceEnumerator)
                _check_hr(ole32.CoCreateInstance(ctypes.byref(clsid), None, CLSCTX_ALL, ctypes.byref(iid),
                                                 ctypes.byref(enum)), "CoCreateInstance(MMDeviceEnumerator)")
                hr = _vtcall(enum, 4, [ctypes.c_int, ctypes.c_int, ctypes.POINTER(ctypes.c_void_p)],
                             0 if flow == "render" else 1, 1, ctypes.byref(dev))   # GetDefaultAudioEndpoint
                if (hr & 0xFFFFFFFF) == E_NOTFOUND:
                    raise NoDevice(flow)
                _check_hr(hr, "IMMDeviceEnumerator::GetDefaultAudioEndpoint")
                iid_vol = _guid(IID_IAudioEndpointVolume)
                _check_hr(_vtcall(dev, 3, [ctypes.c_void_p, wintypes.DWORD, ctypes.c_void_p,
                                           ctypes.POINTER(ctypes.c_void_p)],
                                  ctypes.byref(iid_vol), CLSCTX_ALL, None, ctypes.byref(vol)),
                          "IMMDevice::Activate(IAudioEndpointVolume)")
                return fn(vol)
            finally:
                for obj in (vol, dev, enum):
                    _release(obj)

    def audio_get(self, flow):
        """(level 0-100, muted) of the default playback ("render") or recording ("capture") device."""
        def read(vol):
            level, muted = ctypes.c_float(), wintypes.BOOL()
            _check_hr(_vtcall(vol, 9, [ctypes.POINTER(ctypes.c_float)], ctypes.byref(level)),
                      "GetMasterVolumeLevelScalar")
            _check_hr(_vtcall(vol, 15, [ctypes.POINTER(wintypes.BOOL)], ctypes.byref(muted)), "GetMute")
            return int(round(level.value * 100)), bool(muted.value)
        return self._with_endpoint(flow, read)

    def audio_set(self, flow, level=None, mute=None):
        def write(vol):
            if level is not None:
                _check_hr(_vtcall(vol, 7, [ctypes.c_float, ctypes.c_void_p], max(0, min(100, int(level))) / 100.0,
                                  None), "SetMasterVolumeLevelScalar")
            if mute is not None:
                _check_hr(_vtcall(vol, 14, [wintypes.BOOL, ctypes.c_void_p], bool(mute), None), "SetMute")
        return self._with_endpoint(flow, write)

    # -- input, session ----------------------------------------------------------------------------
    def send_media_key(self, vk):
        """SendInput: key down + key up of one media virtual key (extended key)."""
        ULONG_PTR = ctypes.c_size_t

        class KEYBDINPUT(ctypes.Structure):
            _fields_ = [("wVk", wintypes.WORD), ("wScan", wintypes.WORD), ("dwFlags", wintypes.DWORD),
                        ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

        class MOUSEINPUT(ctypes.Structure):
            _fields_ = [("dx", wintypes.LONG), ("dy", wintypes.LONG), ("mouseData", wintypes.DWORD),
                        ("dwFlags", wintypes.DWORD), ("time", wintypes.DWORD), ("dwExtraInfo", ULONG_PTR)]

        class _U(ctypes.Union):
            _fields_ = [("ki", KEYBDINPUT), ("mi", MOUSEINPUT)]

        class INPUT(ctypes.Structure):
            _fields_ = [("type", wintypes.DWORD), ("u", _U)]

        events = (INPUT * 2)()
        for i, flags in enumerate((0x0001, 0x0001 | 0x0002)):     # KEYEVENTF_EXTENDEDKEY, | KEYEVENTF_KEYUP
            events[i].type = 1                                      # INPUT_KEYBOARD
            events[i].u.ki = KEYBDINPUT(vk, 0, flags, 0, 0)
        user32 = _dll("user32")
        user32.SendInput.argtypes = [wintypes.UINT, ctypes.c_void_p, ctypes.c_int]
        sent = user32.SendInput(2, events, ctypes.sizeof(INPUT))
        if sent != 2:
            raise _last_error()

    def media_session(self, op, timeout=20.0):
        """Windows PowerShell: the current media session's TryPlayAsync / TryPauseAsync (nlsh/windows.py
        media_session_argv). Exit status: 0 done, 3 no media session, 4 refused by the player."""
        from .windows import media_session_argv
        proc = subprocess.run(media_session_argv(op), stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=timeout, creationflags=0x08000000)
        return proc.returncode

    def media_session_status(self, timeout=20.0):
        """Read-only: (app id, playback status) of the current media session, or None."""
        script = (r"$ErrorActionPreference = 'Stop'" "\n"
                  r"Add-Type -AssemblyName System.Runtime.WindowsRuntime" "\n"
                  r"$as = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' "
                  r"-and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq "
                  r"'IAsyncOperation`1' } | Select-Object -First 1" "\n"
                  r"$T = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, "
                  r"ContentType = WindowsRuntime]" "\n"
                  r"$task = $as.MakeGenericMethod($T).Invoke($null, @($T::RequestAsync())); [void]$task.Wait(5000)" "\n"
                  r"$s = $task.Result.GetCurrentSession()" "\n"
                  r"if ($null -eq $s) { exit 3 }" "\n"
                  r"[Console]::Out.Write($s.SourceAppUserModelId + [char]9 + $s.GetPlaybackInfo().PlaybackStatus)" "\n")
        proc = subprocess.run(powershell_argv(script), stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                              creationflags=0x08000000)
        if proc.returncode == 3:
            return None
        if proc.returncode != 0:
            raise WinError(proc.stderr.decode("utf-8", "replace").strip()[-300:] or f"exit {proc.returncode}")
        app, _tab, status = proc.stdout.decode("utf-8", "replace").partition("\t")
        return app, status

    def lock_workstation(self):
        if not _dll("user32").LockWorkStation():
            raise _last_error()

    def _enable_privilege(self, name):
        advapi32, kernel32 = _dll("advapi32"), _dll("kernel32")

        class LUID(ctypes.Structure):
            _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

        class TOKEN_PRIVILEGES(ctypes.Structure):
            _fields_ = [("PrivilegeCount", wintypes.DWORD), ("Luid", LUID), ("Attributes", wintypes.DWORD)]

        token = wintypes.HANDLE()
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        if not advapi32.OpenProcessToken(kernel32.GetCurrentProcess(), 0x0020 | 0x0008, ctypes.byref(token)):
            raise _last_error()
        try:
            luid = LUID()
            if not advapi32.LookupPrivilegeValueW(None, name, ctypes.byref(luid)):
                raise _last_error()
            tp = TOKEN_PRIVILEGES(1, luid, 0x00000002)                  # SE_PRIVILEGE_ENABLED
            advapi32.AdjustTokenPrivileges(token, False, ctypes.byref(tp), 0, None, None)
            if ctypes.get_last_error() != 0:
                raise _last_error()
        finally:
            kernel32.CloseHandle(token)

    def suspend(self):
        """SetSuspendState(FALSE, FALSE, FALSE) after enabling SeShutdownPrivilege (powrprof)."""
        self._enable_privilege("SeShutdownPrivilege")
        powrprof = _dll("powrprof")
        powrprof.SetSuspendState.argtypes = [wintypes.BOOLEAN, wintypes.BOOLEAN, wintypes.BOOLEAN]
        powrprof.SetSuspendState.restype = wintypes.BOOLEAN
        if not powrprof.SetSuspendState(False, False, False):
            raise _last_error()

    # -- shell -------------------------------------------------------------------------------------
    def shell_open(self, target):
        """ShellExecuteW(NULL, "open", target, NULL, NULL, SW_SHOWNORMAL): a folder, a shell: name, an
        http(s) address, an ms-settings: page. Returns at once (the program is started by the shell)."""
        shell32 = _dll("shell32")
        shell32.ShellExecuteW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.LPCWSTR,
                                          wintypes.LPCWSTR, ctypes.c_int]
        shell32.ShellExecuteW.restype = ctypes.c_void_p
        with _COM():                         # shell extensions behind ShellExecute expect COM (STA)
            rc = shell32.ShellExecuteW(None, "open", target, None, None, 1) or 0
        if rc <= 32:
            raise ctypes.WinError(rc if rc in (2, 3, 5, 8, 31, 32) else 0)

    def shell_resolves(self, name):
        """Read-only check that the shell knows a parsing name (SHParseDisplayName, nothing is opened):
        "shell:AppsFolder\\<AppID>", "shell:RecycleBinFolder", a folder path."""
        shell32 = _dll("shell32")
        shell32.SHParseDisplayName.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p),
                                               wintypes.ULONG, ctypes.POINTER(wintypes.ULONG)]
        shell32.SHParseDisplayName.restype = HRESULT
        with _COM():
            pidl, attrs = ctypes.c_void_p(), wintypes.ULONG()
            hr = shell32.SHParseDisplayName(name, None, ctypes.byref(pidl), 0, ctypes.byref(attrs))
            if pidl:
                _dll("ole32").CoTaskMemFree(pidl)
            return hr == 0

    def known_folder(self, guid):
        """SHGetKnownFolderPath, or None."""
        shell32 = _dll("shell32")
        g = _guid(guid)
        path = ctypes.c_wchar_p()
        shell32.SHGetKnownFolderPath.argtypes = [ctypes.c_void_p, wintypes.DWORD, wintypes.HANDLE,
                                                 ctypes.POINTER(ctypes.c_wchar_p)]
        if shell32.SHGetKnownFolderPath(ctypes.byref(g), 0, None, ctypes.byref(path)) != 0:
            return None
        try:
            return path.value
        finally:
            _dll("ole32").CoTaskMemFree(path)

    def display_name(self, path):
        """The name File Explorer shows for a folder (SHGetFileInfoW SHGFI_DISPLAYNAME): "İndirilenler"
        on a Turkish Windows for ...\\Downloads."""
        class SHFILEINFOW(ctypes.Structure):
            _fields_ = [("hIcon", wintypes.HICON), ("iIcon", ctypes.c_int), ("dwAttributes", wintypes.DWORD),
                        ("szDisplayName", wintypes.WCHAR * 260), ("szTypeName", wintypes.WCHAR * 80)]
        info = SHFILEINFOW()
        shell32 = _dll("shell32")
        shell32.SHGetFileInfoW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, ctypes.c_void_p, wintypes.UINT,
                                           wintypes.UINT]
        shell32.SHGetFileInfoW.restype = ctypes.c_size_t
        with _COM():
            if not shell32.SHGetFileInfoW(path, 0, ctypes.byref(info), ctypes.sizeof(info), 0x200):
                return None
        return info.szDisplayName or None

    def start_apps(self, timeout=20.0):
        """Get-StartApps (Windows PowerShell): [{"Name", "AppID"}], the Start menu's "All apps" list,
        Store apps included. One subprocess (~1 s)."""
        script = ("[Console]::OutputEncoding = [Text.Encoding]::UTF8\n"
                  "Get-StartApps | Select-Object Name, AppID | ConvertTo-Json -Compress\n")
        proc = subprocess.run(powershell_argv(script), stdin=subprocess.DEVNULL, capture_output=True,
                              timeout=timeout, creationflags=0x08000000)       # CREATE_NO_WINDOW
        if proc.returncode != 0:
            raise WinError(proc.stderr.decode("utf-8", "replace").strip()[-300:] or f"exit {proc.returncode}")
        data = json.loads(proc.stdout.decode("utf-8-sig") or "[]")
        return [data] if isinstance(data, dict) else list(data or [])

    # -- processes and windows ---------------------------------------------------------------------
    def _token_sid(self, process_handle):
        advapi32, kernel32 = _dll("advapi32"), _dll("kernel32")
        token = wintypes.HANDLE()
        if not advapi32.OpenProcessToken(process_handle, 0x0008, ctypes.byref(token)):     # TOKEN_QUERY
            return None
        try:
            size = wintypes.DWORD()
            advapi32.GetTokenInformation(token, 1, None, 0, ctypes.byref(size))              # TokenUser
            buf = ctypes.create_string_buffer(size.value or 64)
            if not advapi32.GetTokenInformation(token, 1, buf, size, ctypes.byref(size)):
                return None
            psid = ctypes.cast(buf, ctypes.POINTER(ctypes.c_void_p))[0]
            return self._sid_text(psid)
        finally:
            kernel32.CloseHandle(token)

    @staticmethod
    def _sid_text(psid):
        advapi32 = _dll("advapi32")
        text = ctypes.c_wchar_p()
        advapi32.ConvertSidToStringSidW.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_wchar_p)]
        if not advapi32.ConvertSidToStringSidW(psid, ctypes.byref(text)):
            return None
        try:
            return text.value
        finally:
            _dll("kernel32").LocalFree(text)

    def user_sid(self):
        kernel32 = _dll("kernel32")
        kernel32.GetCurrentProcess.restype = wintypes.HANDLE
        sid = self._token_sid(kernel32.GetCurrentProcess())
        if not sid:
            raise _last_error()
        return sid

    def user_processes(self):
        """[(pid, exe name)] of the processes that run as the current user (Toolhelp snapshot +
        the token owner of each process; others' processes cannot be opened or have another SID)."""
        kernel32 = _dll("kernel32")

        class PROCESSENTRY32W(ctypes.Structure):
            _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                        ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                        ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                        ("pcPriClassBase", wintypes.LONG), ("dwFlags", wintypes.DWORD),
                        ("szExeFile", wintypes.WCHAR * 260)]
        kernel32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
        kernel32.OpenProcess.restype = wintypes.HANDLE
        snap = kernel32.CreateToolhelp32Snapshot(0x2, 0)
        if snap in (None, wintypes.HANDLE(-1).value):
            raise _last_error()
        me = self.user_sid()
        out = []
        try:
            entry = PROCESSENTRY32W()
            entry.dwSize = ctypes.sizeof(entry)
            ok = kernel32.Process32FirstW(snap, ctypes.byref(entry))
            while ok:
                pid = entry.th32ProcessID
                handle = kernel32.OpenProcess(0x1000, False, pid) if pid else None   # QUERY_LIMITED_INFORMATION
                if handle:
                    try:
                        if self._token_sid(handle) == me:
                            out.append((pid, entry.szExeFile))
                    finally:
                        kernel32.CloseHandle(handle)
                ok = kernel32.Process32NextW(snap, ctypes.byref(entry))
        finally:
            kernel32.CloseHandle(snap)
        return out

    def close_windows(self, pids):
        """PostMessageW(WM_CLOSE) to every visible, unowned top-level window of these processes: the
        same request as the window's close button. Returns how many windows were asked."""
        user32 = _dll("user32")
        wanted, hits = set(pids), []
        proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
        shell_classes = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "Progman", "WorkerW"}
        user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]

        def each(hwnd, _lparam):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in wanted and user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, 4):  # GW_OWNER
                name = ctypes.create_unicode_buffer(256)
                user32.GetClassNameW(hwnd, name, 256)
                if name.value not in shell_classes:
                    hits.append(hwnd)
            return True
        user32.EnumWindows(proto(each), 0)
        for hwnd in hits:
            user32.PostMessageW(hwnd, 0x0010, 0, 0)                     # WM_CLOSE
        return len(hits)

    def process_identity(self, pid):
        """(creation time as an int FILETIME, image path) of a running process, or None."""
        kernel32 = _dll("kernel32")
        kernel32.OpenProcess.restype = wintypes.HANDLE
        handle = kernel32.OpenProcess(0x1000, False, int(pid))
        if not handle:
            return None
        try:
            code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(code)) or code.value != 259:   # STILL_ACTIVE
                return None
            times = [wintypes.FILETIME() for _ in range(4)]
            if not kernel32.GetProcessTimes(handle, *[ctypes.byref(t) for t in times]):
                return None
            created = (times[0].dwHighDateTime << 32) | times[0].dwLowDateTime
            size = wintypes.DWORD(1024)
            buf = ctypes.create_unicode_buffer(1024)
            image = buf.value if kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size)) else ""
            return created, image
        finally:
            kernel32.CloseHandle(handle)

    def windows_of(self, pids):
        """Read-only: how many windows close_windows() would ask (the same selection)."""
        user32 = _dll("user32")
        wanted, count = set(pids), [0]
        proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

        def each(hwnd, _lparam):
            pid = wintypes.DWORD()
            user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
            if pid.value in wanted and user32.IsWindowVisible(hwnd) and not user32.GetWindow(hwnd, 4):
                count[0] += 1
            return True
        user32.EnumWindows(proto(each), 0)
        return count[0]

    def spawn_detached(self, argv, env, cwd, flags):
        """CreateProcess (subprocess.Popen) with these creation flags, no inherited handles; the PID.
        PermissionError when the flags are not allowed (CREATE_BREAKAWAY_FROM_JOB in a closed job)."""
        try:
            proc = subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, cwd=cwd, env=env, creationflags=flags, close_fds=True)
        except OSError as exc:
            if getattr(exc, "winerror", None) == 5:
                raise PermissionError(str(exc)) from None
            raise
        proc.returncode = 0         # detached on purpose: never waited for (and no "still running" warning)
        return proc.pid

    def set_event(self, name):
        """SetEvent on a named event (Local\\...) another process created. False: no such event."""
        kernel32 = _dll("kernel32")
        kernel32.OpenEventW.restype = wintypes.HANDLE
        handle = kernel32.OpenEventW(0x0002, False, name)               # EVENT_MODIFY_STATE
        if not handle:
            return False
        try:
            return bool(kernel32.SetEvent(handle))
        finally:
            kernel32.CloseHandle(handle)

    def terminate(self, pid):
        kernel32 = _dll("kernel32")
        kernel32.OpenProcess.restype = wintypes.HANDLE
        handle = kernel32.OpenProcess(0x0001, False, int(pid))         # PROCESS_TERMINATE
        if not handle:
            raise _last_error()
        try:
            if not kernel32.TerminateProcess(handle, 1):
                raise _last_error()
        finally:
            kernel32.CloseHandle(handle)

    # -- Recycle Bin -----------------------------------------------------------------------------
    def recycle_bin_query(self):
        """(items, bytes) in the Recycle Bins of all drives (SHQueryRecycleBinW; read-only)."""
        class SHQUERYRBINFO(ctypes.Structure):
            _fields_ = [("cbSize", wintypes.DWORD), ("i64Size", ctypes.c_longlong), ("i64NumItems", ctypes.c_longlong)]
        info = SHQUERYRBINFO()
        info.cbSize = ctypes.sizeof(info)
        shell32 = _dll("shell32")
        shell32.SHQueryRecycleBinW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p]
        _check_hr(shell32.SHQueryRecycleBinW(None, ctypes.byref(info)), "SHQueryRecycleBinW")
        return int(info.i64NumItems), int(info.i64Size)

    def recycle_bin_empty(self):
        """SHEmptyRecycleBinW(NULL, NULL, SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND)."""
        shell32 = _dll("shell32")
        shell32.SHEmptyRecycleBinW.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.DWORD]
        hr = shell32.SHEmptyRecycleBinW(None, None, 0x1 | 0x2 | 0x4)
        if hr < 0 and (hr & 0xFFFFFFFF) != 0x8000FFFF:     # E_UNEXPECTED: it was empty already
            _check_hr(hr, "SHEmptyRecycleBinW")

    def recycle(self, paths):
        """SHFileOperationW(FO_DELETE, FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI |
        FOF_WANTNUKEWARNING): to the Recycle Bin. A file that cannot be recycled (too large for the bin,
        a drive without one) is never deleted silently: Windows asks first (FOF_WANTNUKEWARNING)."""
        class SHFILEOPSTRUCTW(ctypes.Structure):
            _fields_ = [("hwnd", wintypes.HWND), ("wFunc", wintypes.UINT), ("pFrom", ctypes.c_void_p),
                        ("pTo", ctypes.c_void_p), ("fFlags", wintypes.WORD), ("fAnyOperationsAborted", wintypes.BOOL),
                        ("hNameMappings", ctypes.c_void_p), ("lpszProgressTitle", wintypes.LPCWSTR)]
        if not paths or any("\0" in p or not os.path.isabs(p) for p in paths):
            raise ValueError("absolute paths only")
        buf = ctypes.create_unicode_buffer("\0".join(paths) + "\0\0")
        op = SHFILEOPSTRUCTW()
        op.wFunc = 3                                                      # FO_DELETE
        op.pFrom = ctypes.cast(buf, ctypes.c_void_p)
        op.fFlags = 0x0040 | 0x0010 | 0x0004 | 0x0400 | 0x4000
        shell32 = _dll("shell32")
        shell32.SHFileOperationW.argtypes = [ctypes.c_void_p]
        with _COM():
            rc = shell32.SHFileOperationW(ctypes.byref(op))
        if rc != 0:
            raise WinError(f"SHFileOperationW: error 0x{rc & 0xFFFFFFFF:X}")
        if op.fAnyOperationsAborted:
            raise WinError("SHFileOperationW: cancelled")

    # -- power ---------------------------------------------------------------------------------------
    def power_mode_get(self):
        """(AC mode GUID, DC mode GUID): PowerGetUserConfiguredACPowerMode / ...DCPowerMode (Windows 11)."""
        powrprof = _dll("powrprof")
        out = []
        for name in ("PowerGetUserConfiguredACPowerMode", "PowerGetUserConfiguredDCPowerMode"):
            fn = getattr(powrprof, name)
            fn.restype = wintypes.DWORD
            g = _guid(POWER_MODES["balanced"])
            rc = fn(ctypes.byref(g))
            if rc != 0:
                raise ctypes.WinError(rc)
            out.append(_guid_text(g.bytes))
        return tuple(out)

    def power_mode_set(self, ac, dc):
        powrprof = _dll("powrprof")
        for name, value in (("PowerSetUserConfiguredACPowerMode", ac), ("PowerSetUserConfiguredDCPowerMode", dc)):
            if value is None:
                continue
            fn = getattr(powrprof, name)
            fn.restype = wintypes.DWORD
            g = _guid(value)
            rc = fn(ctypes.byref(g))
            if rc != 0:
                raise ctypes.WinError(rc)

    def set_execution_state(self, flags):
        kernel32 = _dll("kernel32")
        kernel32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
        kernel32.SetThreadExecutionState.restype = wintypes.DWORD
        return kernel32.SetThreadExecutionState(flags)

    # -- system information (read-only) -------------------------------------------------------------
    def memory_status(self):
        """GlobalMemoryStatusEx: {"load", "total", "avail"} (bytes)."""
        class MEMORYSTATUSEX(ctypes.Structure):
            _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD),
                        ("ullTotalPhys", ctypes.c_ulonglong), ("ullAvailPhys", ctypes.c_ulonglong),
                        ("ullTotalPageFile", ctypes.c_ulonglong), ("ullAvailPageFile", ctypes.c_ulonglong),
                        ("ullTotalVirtual", ctypes.c_ulonglong), ("ullAvailVirtual", ctypes.c_ulonglong),
                        ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
        m = MEMORYSTATUSEX()
        m.dwLength = ctypes.sizeof(m)
        if not _dll("kernel32").GlobalMemoryStatusEx(ctypes.byref(m)):
            raise _last_error()
        return {"load": m.dwMemoryLoad, "total": m.ullTotalPhys, "avail": m.ullAvailPhys}

    def power_status(self):
        """GetSystemPowerStatus: {"ac": 0/1/255, "flag", "percent" (255 unknown), "seconds" (-1 unknown),
        "saver": bool}."""
        class SYSTEM_POWER_STATUS(ctypes.Structure):
            _fields_ = [("ACLineStatus", ctypes.c_ubyte), ("BatteryFlag", ctypes.c_ubyte),
                        ("BatteryLifePercent", ctypes.c_ubyte), ("SystemStatusFlag", ctypes.c_ubyte),
                        ("BatteryLifeTime", wintypes.DWORD), ("BatteryFullLifeTime", wintypes.DWORD)]
        s = SYSTEM_POWER_STATUS()
        if not _dll("kernel32").GetSystemPowerStatus(ctypes.byref(s)):
            raise _last_error()
        seconds = -1 if s.BatteryLifeTime == 0xFFFFFFFF else s.BatteryLifeTime
        return {"ac": s.ACLineStatus, "flag": s.BatteryFlag, "percent": s.BatteryLifePercent, "seconds": seconds,
                "saver": bool(s.SystemStatusFlag & 1)}

    def tick_count(self):
        """GetTickCount64: milliseconds since Windows started."""
        fn = _dll("kernel32").GetTickCount64
        fn.restype = ctypes.c_ulonglong
        return fn()

    def system_times(self):
        """GetSystemTimes: (idle, kernel, user) in 100 ns units (kernel includes idle)."""
        ft = [wintypes.FILETIME() for _ in range(3)]
        if not _dll("kernel32").GetSystemTimes(*[ctypes.byref(t) for t in ft]):
            raise _last_error()
        return tuple((t.dwHighDateTime << 32) | t.dwLowDateTime for t in ft)

    def adapters(self):
        """GetAdaptersAddresses: [{"name", "type", "up", "gateway", "addresses": [ip text]}]."""
        import ipaddress

        class SOCKET_ADDRESS(ctypes.Structure):
            _fields_ = [("lpSockaddr", ctypes.c_void_p), ("iSockaddrLength", ctypes.c_int)]

        class UNICAST(ctypes.Structure):
            pass
        UNICAST._fields_ = [("Length", wintypes.ULONG), ("Flags", wintypes.DWORD), ("Next", ctypes.POINTER(UNICAST)),
                            ("Address", SOCKET_ADDRESS)]

        class GATEWAY(ctypes.Structure):
            pass
        GATEWAY._fields_ = [("Length", wintypes.ULONG), ("Reserved", wintypes.DWORD),
                            ("Next", ctypes.POINTER(GATEWAY)), ("Address", SOCKET_ADDRESS)]

        class ADAPTER(ctypes.Structure):
            pass
        ADAPTER._fields_ = [
            ("Length", wintypes.ULONG), ("IfIndex", wintypes.DWORD), ("Next", ctypes.POINTER(ADAPTER)),
            ("AdapterName", ctypes.c_char_p), ("FirstUnicastAddress", ctypes.POINTER(UNICAST)),
            ("FirstAnycastAddress", ctypes.c_void_p), ("FirstMulticastAddress", ctypes.c_void_p),
            ("FirstDnsServerAddress", ctypes.c_void_p), ("DnsSuffix", ctypes.c_wchar_p),
            ("Description", ctypes.c_wchar_p), ("FriendlyName", ctypes.c_wchar_p),
            ("PhysicalAddress", ctypes.c_ubyte * 8), ("PhysicalAddressLength", wintypes.ULONG),
            ("Flags", wintypes.ULONG), ("Mtu", wintypes.ULONG), ("IfType", wintypes.DWORD),
            ("OperStatus", ctypes.c_int), ("Ipv6IfIndex", wintypes.DWORD), ("ZoneIndices", wintypes.ULONG * 16),
            ("FirstPrefix", ctypes.c_void_p), ("TransmitLinkSpeed", ctypes.c_ulonglong),
            ("ReceiveLinkSpeed", ctypes.c_ulonglong), ("FirstWinsServerAddress", ctypes.c_void_p),
            ("FirstGatewayAddress", ctypes.POINTER(GATEWAY))]

        def ip(sa):
            if not sa.lpSockaddr:
                return None
            family = ctypes.c_ushort.from_address(sa.lpSockaddr).value
            if family == 2:
                return ipaddress.ip_address(ctypes.string_at(sa.lpSockaddr + 4, 4))
            if family == 23:
                return ipaddress.ip_address(ctypes.string_at(sa.lpSockaddr + 8, 16))
            return None

        iphlpapi = _dll("iphlpapi")
        size = wintypes.ULONG(32768)
        for _attempt in range(4):
            buf = ctypes.create_string_buffer(size.value)
            rc = iphlpapi.GetAdaptersAddresses(0, 0x0002 | 0x0004 | 0x0008 | 0x0080, None, buf, ctypes.byref(size))
            if rc != 111:                                       # ERROR_BUFFER_OVERFLOW
                break
        if rc == 232:                                           # ERROR_NO_DATA
            return []
        if rc != 0:
            raise ctypes.WinError(rc)
        out = []
        node = ctypes.cast(buf, ctypes.POINTER(ADAPTER))
        while node:
            a = node.contents
            addrs, u = [], a.FirstUnicastAddress
            while u:
                value = ip(u.contents.Address)
                if value is not None:
                    addrs.append(value)
                u = u.contents.Next
            out.append({"name": a.FriendlyName or "", "type": a.IfType, "up": a.OperStatus == 1,
                        "gateway": bool(a.FirstGatewayAddress), "addresses": addrs})
            node = a.Next
        return out

    def wifi(self):
        """WLAN API: [{"name": interface, "connected": bool, "ssid": text or None, "signal": 0-100, "radio_on":
        bool, "denied": bool}] - "denied": Windows refused the network name (location permission)."""
        wlan = _dll("wlanapi")

        class INFO(ctypes.Structure):
            _fields_ = [("guid", ctypes.c_ubyte * 16), ("desc", wintypes.WCHAR * 256), ("state", ctypes.c_int)]

        class LIST(ctypes.Structure):
            _fields_ = [("n", wintypes.DWORD), ("index", wintypes.DWORD), ("items", INFO * 1)]

        class SSID(ctypes.Structure):
            _fields_ = [("len", wintypes.ULONG), ("ssid", ctypes.c_ubyte * 32)]

        class ASSOC(ctypes.Structure):
            _fields_ = [("ssid", SSID), ("bss_type", ctypes.c_int), ("bssid", ctypes.c_ubyte * 6),
                        ("phy_type", ctypes.c_int), ("phy_index", wintypes.ULONG), ("signal", wintypes.ULONG),
                        ("rx", wintypes.ULONG), ("tx", wintypes.ULONG)]

        class CONN(ctypes.Structure):
            _fields_ = [("state", ctypes.c_int), ("mode", ctypes.c_int), ("profile", wintypes.WCHAR * 256),
                        ("assoc", ASSOC)]

        class PHY(ctypes.Structure):
            _fields_ = [("index", wintypes.DWORD), ("soft", ctypes.c_int), ("hard", ctypes.c_int)]

        class RADIO(ctypes.Structure):
            _fields_ = [("n", wintypes.DWORD), ("phys", PHY * 64)]

        handle, negotiated = wintypes.HANDLE(), wintypes.DWORD()
        rc = wlan.WlanOpenHandle(2, None, ctypes.byref(negotiated), ctypes.byref(handle))
        if rc == 1062:                                          # ERROR_SERVICE_NOT_ACTIVE: no WLAN service
            return []
        if rc != 0:
            raise ctypes.WinError(rc)
        out = []
        try:
            plist = ctypes.c_void_p()
            rc = wlan.WlanEnumInterfaces(handle, None, ctypes.byref(plist))
            if rc != 0:
                raise ctypes.WinError(rc)
            try:
                count = ctypes.cast(plist, ctypes.POINTER(wintypes.DWORD))[0]
                items = ctypes.cast(plist.value + 8, ctypes.POINTER(INFO * count)).contents if count else []
                for item in items:
                    entry = {"name": item.desc, "connected": item.state == 1, "ssid": None, "signal": None,
                             "radio_on": True, "denied": False}
                    guid = (ctypes.c_ubyte * 16).from_buffer_copy(bytes(item.guid))
                    for opcode in (4, 7):                       # radio state, current connection
                        size, data, kind = wintypes.DWORD(), ctypes.c_void_p(), ctypes.c_int()
                        rc = wlan.WlanQueryInterface(handle, ctypes.byref(guid), opcode, None, ctypes.byref(size),
                                                     ctypes.byref(data), ctypes.byref(kind))
                        if rc == 5 and opcode == 7:                 # ERROR_ACCESS_DENIED (location permission)
                            entry["denied"] = entry["connected"]
                            continue
                        if rc != 0:
                            continue
                        try:
                            if opcode == 4:
                                radio = ctypes.cast(data, ctypes.POINTER(RADIO)).contents
                                phys = list(radio.phys)[:max(0, min(64, radio.n))]
                                if phys and all(p.soft == 2 or p.hard == 2 for p in phys):      # dot11_radio_state_off
                                    entry["radio_on"] = False
                            elif entry["connected"]:
                                conn = ctypes.cast(data, ctypes.POINTER(CONN)).contents
                                raw = bytes(conn.assoc.ssid.ssid)[:max(0, min(32, conn.assoc.ssid.len))]
                                entry["ssid"] = raw.decode("utf-8", "replace") if raw else None
                                entry["signal"] = int(conn.assoc.signal)
                                if not raw:
                                    entry["denied"] = True
                        finally:
                            wlan.WlanFreeMemory(data)
                    out.append(entry)
            finally:
                wlan.WlanFreeMemory(plist)
        finally:
            wlan.WlanCloseHandle(handle, None)
        return out

    def account_name(self, sid):
        """'DOMAIN\\name' of a SID (LookupAccountSidW), else the SID itself."""
        advapi32 = _dll("advapi32")
        psid = ctypes.c_void_p()
        advapi32.ConvertStringSidToSidW.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(ctypes.c_void_p)]
        if not sid or not advapi32.ConvertStringSidToSidW(sid, ctypes.byref(psid)):
            return sid or "?"
        try:
            name, domain = ctypes.create_unicode_buffer(256), ctypes.create_unicode_buffer(256)
            n, d, use = wintypes.DWORD(256), wintypes.DWORD(256), ctypes.c_int()
            advapi32.LookupAccountSidW.argtypes = [wintypes.LPCWSTR, ctypes.c_void_p, wintypes.LPWSTR,
                                                   ctypes.POINTER(wintypes.DWORD), wintypes.LPWSTR,
                                                   ctypes.POINTER(wintypes.DWORD), ctypes.POINTER(ctypes.c_int)]
            if not advapi32.LookupAccountSidW(None, psid, name, ctypes.byref(n), domain, ctypes.byref(d),
                                              ctypes.byref(use)):
                return sid
            return f"{domain.value}\\{name.value}" if domain.value else name.value
        finally:
            _dll("kernel32").LocalFree(psid)

    # -- file security (user-defined actions) ----------------------------------------------------------
    def file_security(self, path):
        """(owner SID, [(ace type, ace flags, access mask, SID)]) or (owner, None) for a NULL DACL
        (everyone may do anything). GetNamedSecurityInfoW(SE_FILE_OBJECT, OWNER | DACL)."""
        advapi32, kernel32 = _dll("advapi32"), _dll("kernel32")

        class ACE_HEADER(ctypes.Structure):
            _fields_ = [("AceType", ctypes.c_ubyte), ("AceFlags", ctypes.c_ubyte), ("AceSize", wintypes.WORD)]

        class ACL_SIZE(ctypes.Structure):
            _fields_ = [("AceCount", wintypes.DWORD), ("AclBytesInUse", wintypes.DWORD), ("AclBytesFree", wintypes.DWORD)]

        owner, dacl, sd = ctypes.c_void_p(), ctypes.c_void_p(), ctypes.c_void_p()
        advapi32.GetNamedSecurityInfoW.argtypes = [wintypes.LPCWSTR, ctypes.c_int, wintypes.DWORD,
                                                   ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
                                                   ctypes.POINTER(ctypes.c_void_p), ctypes.POINTER(ctypes.c_void_p),
                                                   ctypes.POINTER(ctypes.c_void_p)]
        advapi32.GetNamedSecurityInfoW.restype = wintypes.DWORD
        rc = advapi32.GetNamedSecurityInfoW(path, 1, 0x1 | 0x4, ctypes.byref(owner), None, ctypes.byref(dacl), None,
                                            ctypes.byref(sd))
        if rc != 0:
            raise ctypes.WinError(rc)
        try:
            owner_sid = self._sid_text(owner) if owner else None
            if not dacl:
                return owner_sid, None
            size = ACL_SIZE()
            advapi32.GetAclInformation.argtypes = [ctypes.c_void_p, ctypes.c_void_p, wintypes.DWORD, ctypes.c_int]
            if not advapi32.GetAclInformation(dacl, ctypes.byref(size), ctypes.sizeof(size), 2):   # AclSizeInformation
                raise _last_error()
            aces = []
            advapi32.GetAce.argtypes = [ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(ctypes.c_void_p)]
            for i in range(size.AceCount):
                ace = ctypes.c_void_p()
                if not advapi32.GetAce(dacl, i, ctypes.byref(ace)):
                    raise _last_error()
                head = ACE_HEADER.from_address(ace.value)
                mask = wintypes.DWORD.from_address(ace.value + 4).value
                sid = self._sid_text(ace.value + 8) if head.AceType in (0, 1) else None
                aces.append((head.AceType, head.AceFlags, mask, sid))
            return owner_sid, aces
        finally:
            kernel32.LocalFree(sd)


_DEFAULT = None


def default():
    """The process-wide WinAPI (created on first use)."""
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = WinAPI()
    return _DEFAULT
