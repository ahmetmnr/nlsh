"""`nlsh shortcut install|remove|status` on Windows (0.7.0): a Start-menu shortcut with a hotkey.

The shortcut is <Start menu>\\Programs\\nlsh.lnk (%APPDATA%\\Microsoft\\Windows\\Start Menu\\Programs;
NLSH_START_MENU_DIR names another folder, e.g. in tests). It is written with the shell's own COM
objects through ctypes (CLSID_ShellLink: IShellLinkW + IPersistFile): target pythonw.exe next to
the Python that runs nlsh (no console window), arguments `-X utf8 "<nlsh>\\bin\\nlsh" window`,
working directory the profile folder (never the program folder, so an open window does not keep
an upgrade from replacing it), a description and the hotkey (IShellLinkW::SetHotkey).

Explorer registers the hotkeys of the shortcuts in the Start menu and on the desktop and starts
the target when the keys are pressed, so there is no resident nlsh process, no login item and no
administrator right involved; removing the file removes the key. The alternative - a small
pythonw process started at login that calls RegisterHotKey - only helps if it also keeps Tk and
the window prepared. Measured on the development machine (Python 3.13, Windows 11 25H2): the
shortcut's target needs 0.25 s from its start to the visible window (0.5 s with a cold file
cache); a resident RegisterHotKey loop holds 15 MB working set (7 MB private) and still has to
start that same process; with Tk and a withdrawn window it holds 33 MB (16 MB private), with
nlsh's modules loaded too 46 MB (26 MB private), to show the window in 13 ms instead.

The default key is the `shortcut` setting, "<Control><Alt>space" (GNOME syntax; "Ctrl+Alt+Space"
is accepted too): Windows 11, Windows Terminal and PowerToys do not use Ctrl+Alt+Space by default
(PowerToys Run is Alt+Space, Command Palette Win+Alt+Space, Peek Ctrl+Space; Windows Terminal
Ctrl+Shift+Space). Shortcut keys of .lnk files cannot contain the Windows key.
"""

import ctypes
import os
import re
import subprocess
import sys

from .i18n import N_, _
from .shortcut import DEFAULT_BINDING, ShortcutError

LINK_NAME = "nlsh.lnk"
WINDOW_ARGS = ("window",)
# IShellLinkW hotkey word: low byte the virtual key, high byte HOTKEYF_* modifiers.
HOTKEYF_SHIFT, HOTKEYF_CONTROL, HOTKEYF_ALT = 0x01, 0x02, 0x04
# RegisterHotKey modifiers (a different order).
MOD_ALT, MOD_CONTROL, MOD_SHIFT, MOD_NOREPEAT = 0x1, 0x2, 0x4, 0x4000
ERROR_HOTKEY_ALREADY_REGISTERED = 1409
_MODIFIERS = {"ctrl": HOTKEYF_CONTROL, "control": HOTKEYF_CONTROL, "primary": HOTKEYF_CONTROL, "strg": HOTKEYF_CONTROL,
              "alt": HOTKEYF_ALT, "shift": HOTKEYF_SHIFT}
_WINDOWS_KEY = {"super", "win", "windows", "meta", "hyper", "cmd"}
_NAMED_KEYS = {"space": 0x20, "spacebar": 0x20, "return": 0x0D, "enter": 0x0D, "insert": 0x2D, "home": 0x24,
               "end": 0x23, "pageup": 0x21, "page_up": 0x21, "prior": 0x21, "pagedown": 0x22, "page_down": 0x22,
               "next": 0x22}
_KEY_NAMES = {0x20: N_("Space"), 0x0D: "Enter", 0x2D: "Insert", 0x24: "Home", 0x23: "End", 0x21: "PageUp",
              0x22: "PageDown"}
_CONFLICT = N_("Warning: {binding} is already used by another program; Windows gives it to the one that "
               "registered it first (another key: ai shortcut install --binding Ctrl+Alt+N).")

CLSID_ShellLink = "00021401-0000-0000-C000-000000000046"
IID_IShellLinkW = "000214F9-0000-0000-C000-000000000046"
IID_IPersistFile = "0000010B-0000-0000-C000-000000000046"
CLSCTX_INPROC_SERVER = 0x1
SHCNE_CREATE, SHCNE_DELETE, SHCNE_UPDATEITEM, SHCNF_PATHW = 0x2, 0x4, 0x2000, 0x5


# --- the key ---------------------------------------------------------------------------------------

def parse_binding(text):
    """'<Control><Alt>space' or 'Ctrl+Alt+Space' -> the .lnk hotkey word (int). ShortcutError if invalid."""
    raw = (text or "").strip()
    bad = ShortcutError(_("Invalid key combination: {binding} (e.g. Ctrl+Alt+Space, Ctrl+Alt+N).", binding=repr(text)))
    if re.fullmatch(r"(<[A-Za-z0-9]+>)+[A-Za-z0-9_]+", raw):
        mods = [m.lower() for m in re.findall(r"<([^>]+)>", raw)]
        key = re.sub(r"<[^>]+>", "", raw)
    elif re.fullmatch(r"[A-Za-z0-9_]+(\s*\+\s*[A-Za-z0-9_]+)+", raw):
        parts = [p.strip() for p in raw.split("+")]
        mods, key = [m.lower() for m in parts[:-1]], parts[-1]
    else:
        raise bad
    if any(m in _WINDOWS_KEY for m in mods):
        raise ShortcutError(_("Shortcut keys of the Start menu cannot use the Windows key; use Ctrl, Alt and Shift "
                              "(e.g. Ctrl+Alt+Space)."))
    flags = 0
    for m in mods:
        if m not in _MODIFIERS:
            raise bad
        flags |= _MODIFIERS[m]
    if not flags & (HOTKEYF_CONTROL | HOTKEYF_ALT):
        raise bad                       # a key with Shift alone would fire while typing
    low = key.lower()
    if low in _NAMED_KEYS:
        vk = _NAMED_KEYS[low]
    elif re.fullmatch(r"[a-z0-9]", low):
        vk = ord(low.upper())
    elif re.fullmatch(r"f([1-9]|1[0-9]|2[0-4])", low):
        vk = 0x6F + int(low[1:])
    else:
        raise bad
    return (flags << 8) | vk


def human(word):
    """Hotkey word -> 'Ctrl+Alt+Space' ('Space' in the user-interface language)."""
    flags, vk = (word >> 8) & 0xFF, word & 0xFF
    parts = [name for bit, name in ((HOTKEYF_CONTROL, "Ctrl"), (HOTKEYF_ALT, "Alt"), (HOTKEYF_SHIFT, "Shift"))
             if flags & bit]
    if vk in _KEY_NAMES:
        key = _(_KEY_NAMES[vk])
    elif 0x70 <= vk <= 0x87:
        key = f"F{vk - 0x6F}"
    elif 0x20 < vk < 0x7F:
        key = chr(vk)
    else:
        key = f"0x{vk:02X}"
    return "+".join(parts + [key])


def register_flags(word):
    """The RegisterHotKey modifiers for a hotkey word."""
    flags = (word >> 8) & 0xFF
    mods = MOD_NOREPEAT
    if flags & HOTKEYF_CONTROL:
        mods |= MOD_CONTROL
    if flags & HOTKEYF_ALT:
        mods |= MOD_ALT
    if flags & HOTKEYF_SHIFT:
        mods |= MOD_SHIFT
    return mods, word & 0xFF


def key_free(word):
    """True when no program has registered this key (RegisterHotKey succeeds; it is released at once),
    False when one has, None when it cannot be told (not Windows)."""
    if sys.platform != "win32":
        return None
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32", use_last_error=True)
    user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
    user32.UnregisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int]
    mods, vk = register_flags(word)
    if user32.RegisterHotKey(None, 0x4E4C, mods, vk):
        user32.UnregisterHotKey(None, 0x4E4C)
        return True
    return False if ctypes.get_last_error() == ERROR_HOTKEY_ALREADY_REGISTERED else None


# --- where -------------------------------------------------------------------------------------------

def start_menu_dir(environ=None):
    """The user's Start-menu Programs folder (NLSH_START_MENU_DIR overrides it)."""
    env = os.environ if environ is None else environ
    if env.get("NLSH_START_MENU_DIR"):
        return env["NLSH_START_MENU_DIR"]
    appdata = env.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
    return os.path.join(appdata, "Microsoft", "Windows", "Start Menu", "Programs")


def link_path(environ=None):
    return os.path.join(start_menu_dir(environ), LINK_NAME)


def target(root=None, executable=None, environ=None):
    """(program, arguments, working directory) of the window shortcut."""
    from .usersetup import package_root
    from .winawake import pythonw
    env = os.environ if environ is None else environ
    script = os.path.join(root or package_root(), "bin", "nlsh")
    args = subprocess.list2cmdline(["-X", "utf8", script, *WINDOW_ARGS])
    workdir = env.get("USERPROFILE") or os.path.expanduser("~")
    return pythonw(executable), args, workdir


def is_ours(info):
    """A shortcut nlsh made: it runs `<...>\\bin\\nlsh window` (whatever Python and folder)."""
    args = (info or {}).get("arguments") or ""
    return bool(re.search(r"[\\/]bin[\\/]nlsh\"?\s+window\s*$", args))


# --- the .lnk file (ctypes COM) -----------------------------------------------------------------------

def _com():
    from . import winapi
    return winapi


def _shell_link():
    w = _com()
    link = ctypes.c_void_p()
    clsid, iid = w._guid(CLSID_ShellLink), w._guid(IID_IShellLinkW)
    w._check_hr(w._dll("ole32").CoCreateInstance(ctypes.byref(clsid), None, CLSCTX_INPROC_SERVER, ctypes.byref(iid),
                                                 ctypes.byref(link)), "CoCreateInstance(ShellLink)")
    return link


def _persist_file(link):
    w = _com()
    iid = w._guid(IID_IPersistFile)
    pf = ctypes.c_void_p()
    w._check_hr(w._vtcall(link, 0, [ctypes.c_void_p, ctypes.POINTER(ctypes.c_void_p)], ctypes.byref(iid),
                          ctypes.byref(pf)), "QueryInterface(IPersistFile)")
    return pf


def _notify(event, path):
    try:
        shell32 = ctypes.WinDLL("shell32")
        shell32.SHChangeNotify.argtypes = [ctypes.c_long, ctypes.c_uint, ctypes.c_wchar_p, ctypes.c_void_p]
        shell32.SHChangeNotify(event, SHCNF_PATHW, path, None)
    except (OSError, AttributeError):
        pass


def write_link(path, program, arguments, workdir, description, hotkey, icon=None):
    """Creates or replaces the .lnk file `path`."""
    from ctypes import wintypes
    w = _com()
    existed = os.path.exists(path)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    wstr = ctypes.c_wchar_p
    with w._COM():
        link = _shell_link()
        pf = None
        try:
            w._check_hr(w._vtcall(link, 20, [wstr], program), "IShellLinkW::SetPath")
            w._check_hr(w._vtcall(link, 11, [wstr], arguments), "IShellLinkW::SetArguments")
            w._check_hr(w._vtcall(link, 9, [wstr], workdir), "IShellLinkW::SetWorkingDirectory")
            w._check_hr(w._vtcall(link, 7, [wstr], description[:1000]), "IShellLinkW::SetDescription")
            w._check_hr(w._vtcall(link, 13, [wintypes.WORD], hotkey), "IShellLinkW::SetHotkey")
            w._check_hr(w._vtcall(link, 15, [ctypes.c_int], 1), "IShellLinkW::SetShowCmd")      # SW_SHOWNORMAL
            if icon:
                w._check_hr(w._vtcall(link, 17, [wstr, ctypes.c_int], icon, 0), "IShellLinkW::SetIconLocation")
            pf = _persist_file(link)
            w._check_hr(w._vtcall(pf, 6, [wstr, wintypes.BOOL], path, True), "IPersistFile::Save")
        finally:
            w._release(pf)
            w._release(link)
    _notify(SHCNE_UPDATEITEM if existed else SHCNE_CREATE, path)


def read_link(path):
    """{"program", "arguments", "workdir", "description", "hotkey"} of a .lnk file, or None."""
    from ctypes import wintypes
    if not os.path.isfile(path):
        return None
    w = _com()
    info = {}
    with w._COM():
        link = _shell_link()
        pf = None
        try:
            pf = _persist_file(link)
            w._check_hr(w._vtcall(pf, 5, [ctypes.c_wchar_p, wintypes.DWORD], path, 0), "IPersistFile::Load")
            for key, index, size in (("program", 3, 1024), ("description", 6, 1024), ("workdir", 8, 1024),
                                     ("arguments", 10, 32768)):
                buf = ctypes.create_unicode_buffer(size)
                if index == 3:          # GetPath(pszFile, cch, pfd, fFlags=SLGP_RAWPATH)
                    hr = w._vtcall(link, 3, [ctypes.c_wchar_p, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD],
                                   buf, size, None, 0x4)
                else:
                    hr = w._vtcall(link, index, [ctypes.c_wchar_p, ctypes.c_int], buf, size)
                info[key] = buf.value if hr >= 0 else ""
            word = wintypes.WORD()
            w._check_hr(w._vtcall(link, 12, [ctypes.POINTER(wintypes.WORD)], ctypes.byref(word)),
                        "IShellLinkW::GetHotkey")
            info["hotkey"] = word.value
        finally:
            w._release(pf)
            w._release(link)
    return info


# --- the operations ------------------------------------------------------------------------------------

def is_warning(note):
    return note.startswith(_(_CONFLICT).split("{", 1)[0])


def status(environ=None):
    """Our shortcut's info dict, or None."""
    info = read_link(link_path(environ))
    return info if info and is_ours(info) else None


def install(binding=None, environ=None, root=None, executable=None, probe=key_free):
    """Creates or updates the Start-menu shortcut. Returns messages (a conflict warning first)."""
    word = parse_binding(binding or DEFAULT_BINDING)
    path = link_path(environ)
    old = read_link(path)
    if old is not None and not is_ours(old):
        raise ShortcutError(_("{path} exists and is not nlsh's shortcut; it was left alone.", path=path))
    notes = []
    if not (old and old.get("hotkey") == word) and probe(word) is False:
        notes.append(_(_CONFLICT, binding=human(word)))
    program, arguments, workdir = target(root, executable, environ)
    description = _("nlsh: natural language for the shell and the desktop ({binding} opens this window)",
                    binding=human(word))
    try:
        write_link(path, program, arguments, workdir, description, word)
    except OSError as exc:
        raise ShortcutError(_("Could not write the shortcut {path}: {error}", path=path, error=exc)) from None
    message = N_("Shortcut updated: {binding} -> {command}") if old else N_("Shortcut added: {binding} -> {command}")
    notes.append(_(message, binding=human(word),
                   command=subprocess.list2cmdline([program]) + " " + arguments))
    notes.append(_("Start menu entry: {path} (Explorer registers its key; if the key does not work at once, sign "
                   "out and in again)", path=path))
    return notes


def refresh(environ=None, root=None, executable=None):
    """The installer, after copying the program: our shortcut (if there is one) gets the current Python and
    folder, with its key unchanged. Returns True when it was rewritten."""
    path = link_path(environ)
    info = status(environ)
    if info is None:
        return False
    program, arguments, workdir = target(root, executable, environ)
    if (info.get("program"), info.get("arguments")) == (program, arguments):
        return False
    write_link(path, program, arguments, workdir, info.get("description") or "", info.get("hotkey") or 0)
    return True


def cli(action, word, opts, cfg):
    """`ai shortcut install [--binding KEY] | remove | status` on Windows; returns the exit code."""
    from .cli import EXIT_ERROR, EXIT_OK, UsageError
    from .ui import RED, YELLOW, say
    if opts.get("--command"):
        raise UsageError(_("--command is not available on Windows: the shortcut always opens the nlsh window."))
    try:
        if action == "install":
            notes = install(opts.get("--binding") or cfg.shortcut)
        elif action == "remove":
            notes = remove()
        elif action == "status":
            info = status()
            notes = ([_("nlsh shortcut: {binding} -> {command}", binding=human(info.get("hotkey") or 0),
                        command=subprocess.list2cmdline([info.get("program") or ""]) + " " + info.get("arguments", "")),
                      _("Start menu entry: {path}", path=link_path())]
                     if info else [_("The nlsh shortcut is not installed (to install it: ai shortcut install).")])
        else:
            raise UsageError(_("unknown shortcut operation: {op} (install | remove | status)", op=word))
    except (ShortcutError, OSError) as exc:
        say(str(exc), RED)
        return EXIT_ERROR
    for note in notes:
        say(note, YELLOW if is_warning(note) else None)
    return EXIT_OK


def remove(environ=None):
    path = link_path(environ)
    info = read_link(path)
    if info is None:
        return [_("There is no nlsh shortcut (nothing to remove).")]
    if not is_ours(info):
        return [_("{path} exists and is not nlsh's shortcut; it was left alone.", path=path)]
    try:
        os.remove(path)
    except OSError as exc:
        raise ShortcutError(_("Could not delete {path}: {error}", path=path, error=exc)) from None
    _notify(SHCNE_DELETE, path)
    return [_("nlsh shortcut removed (other shortcuts were left alone).")]
