"""The Windows 11 action backend (0.7.0).

The same registry rules as the GNOME backend (nlsh/desktop.py): typed parameters,
no free-form commands, `confirm` for what cannot be taken back, validation again in
`run`, the undo journal, chains. Action ids are the GNOME ones where the meaning is
the same, so the selector prompt, the eval sets and the frontends stay aligned.

Steps are either argv lists of built-in Windows tools (shutdown.exe, schtasks.exe,
Windows PowerShell with a fixed script) built from validated values, or `call`
steps: functions of nlsh that make one documented API call through nlsh/winapi.py
(Core Audio, SendInput, ShellExecuteW, SHFileOperationW, powrprof, ...), each with
a label for dry runs. Text from the model never reaches a command line.

System lookups go through SystemContext, whose `api` (nlsh/winapi.WinAPI), known
folders and Start-menu application list are injectable: the plan / preview / undo
logic is tested on any OS (tests/test_windows_backend.py, tests/fixture_windows.py).

Left out, and why (docs/ACTIONS.md): Wi-Fi and Bluetooth on/off (no documented route
without administrator rights), Night Light and Do Not Disturb (only undocumented
registry blobs / WNF state; their Settings pages are settings_open values), the
clipboard (clearing it cleanly and restoring every format on undo is not possible).
"""

import json
import os
import re
import secrets
import struct
import subprocess
import sys
import threading
import time

from . import desktop, i18n, winapi
from .actions import (CONFIRM, SAFE, Action, ActionError, Bool, Choice, Dynamic, Extension, Int, Option, Registry,
                      Step, Text, Url, _move_noreplace, count_files, fold, kind_label, named_files)
from .i18n import N_, _, _n

DEFAULT_SEARCH_URL = "https://duckduckgo.com/?q={query}"
PLATFORM = "Windows 11"
MAX_FILES = desktop.MAX_FILES

# key, label (shown translated when the folder is missing)
KNOWN_FOLDERS = [
    ("desktop", N_("Desktop")),
    ("documents", N_("Documents")),
    ("downloads", N_("Downloads")),
    ("music", N_("Music")),
    ("pictures", N_("Pictures")),
    ("videos", N_("Videos")),
]
_LABELS = dict(KNOWN_FOLDERS)
HOME_LABEL = N_("Home folder")
TRASH_LABEL = N_("Recycle Bin")
RECYCLE_BIN = "shell:RecycleBinFolder"

# What the selector is told about folders (act.system_prompt uses registry.folders when a
# backend has it): Windows has no Templates / Public user folder, and its trash is the
# Recycle Bin ("Geri Dönüşüm Kutusu").
PROMPT_FOLDERS = (("desktop", "Masaüstü"), ("documents", "Belgeler"), ("downloads", "İndirilenler"),
                  ("music", "Müzik"), ("pictures", "Resimler"), ("videos", "Videolar"), ("home", "Ev klasörü"),
                  ("trash", "Çöp kutusu (Geri Dönüşüm Kutusu)"))

# Few-shot turns (act.EXAMPLES / CHAIN_EXAMPLES without the ids Windows lacks, plus these).
CHAIN_EXAMPLES = [
    ("koyu temaya geç ve ekranı kilitle",
     {"actions": [{"action": "theme_set", "params": {"mode": "dark"}}, {"action": "screen_lock", "params": {}}]}),
    ("turn the volume down a bit and then mute the microphone",
     {"actions": [{"action": "volume_down", "params": {}}, {"action": "mic_mute", "params": {"mute": True}}]}),
]


def _bad_state():
    return ActionError(_("The saved state of this action cannot be used any more."))


# --- the Start menu's applications ------------------------------------------------------------------

APPS_DISK_MAX_AGE = 7 * 86400
_PACKAGES_KEY = r"Software\Classes\Local Settings\Software\Microsoft\Windows\CurrentVersion\AppModel\Repository\Packages"

# AppIDs go into a shell:AppsFolder\<AppID> name: no control characters, no quotes or wildcards,
# no "..", no "/", no URL; a ':' only as a drive letter.
_APPID_RE = re.compile(r"^(?! )[^\x00-\x1f\x7f<>\"|?*/]{1,260}(?<! )\Z")
_APP_NAME_RE = re.compile(r"^[^\x00-\x1f\x7f]{1,80}\Z")
_PATH_APPID_RE = re.compile(r"^(?:\{[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}\}|[A-Za-z]:)"
                            r"\\(?:[^\\]+\\)*([^\\]+)\Z")
_EXE_RE = re.compile(r"^[A-Za-z0-9 _.+()&,'-]{1,64}\.exe\Z", re.I)
# Start-menu entries that are not applications (the 0.6.0 scan skipped them too). Folded words.
_SKIP_WORDS = re.compile(r"\b(uninstall\w*|kaldir\w*|readme|read me|help|yardimi|documentation|dokumentation|"
                         r"module docs|website|web site|release notes|license|manual|manuals|faq|homepage|"
                         r"samples?)\b")

# English names for people and the selector (a Turkish Windows says "Hesap Makinesi"), keyed by
# the package family prefix / AppUserModelID (lower case) or by the program of a path AppID.
ENGLISH_NAMES = {
    "microsoft.windowscalculator": "Calculator", "microsoft.windowsnotepad": "Notepad", "microsoft.paint": "Paint",
    "microsoft.windowsterminal": "Terminal", "windows.immersivecontrolpanel": "Settings",
    "microsoft.windowscamera": "Camera", "microsoft.windowsalarms": "Clock", "microsoft.screensketch": "Snipping Tool",
    "microsoft.windowsstore": "Microsoft Store",
    "microsoft.zunemusic": "Media Player", "microsoft.microsoftstickynotes": "Sticky Notes",
    "microsoft.bingweather": "Weather", "microsoft.bingnews": "News", "microsoft.windowssoundrecorder": "Sound Recorder",
    "microsoft.todos": "Microsoft To Do", "microsoft.gethelp": "Get Help", "microsoft.windowsfeedbackhub": "Feedback Hub",
    "microsoft.yourphone": "Phone Link", "microsoft.sechealthui": "Windows Security",
    "microsoft.xboxgamingoverlay": "Game Bar", "microsoft.gamingapp": "Xbox", "microsoftcorporationii.quickassist":
    "Quick Assist", "microsoft.windowsmaps": "Maps", "microsoft.bingtranslator": "Translator",
    "microsoft.outlookforwindows": "Outlook", "microsoft.windows.explorer": "File Explorer",
    "microsoft.windows.controlpanel": "Control Panel", "microsoft.windows.shell.rundialog": "Run",
    "microsoft.windows.remotedesktop": "Remote Desktop Connection",
    "microsoft.windows.administrativetools": "Windows Tools",
    "microsoft.windows.mediaplayer32": "Windows Media Player Legacy",
    "cmd.exe": "Command Prompt", "powershell.exe": "Windows PowerShell", "powershell_ise.exe": "Windows PowerShell ISE",
    "regedit.exe": "Registry Editor", "magnify.exe": "Magnifier", "osk.exe": "On-Screen Keyboard",
    "narrator.exe": "Narrator", "charmap.exe": "Character Map", "cleanmgr.exe": "Disk Cleanup",
    "msinfo32.exe": "System Information", "msconfig.exe": "System Configuration", "services.msc": "Services",
    "dfrgui.exe": "Defragment and Optimize Drives", "psr.exe": "Steps Recorder", "mdsched.exe": "Windows Memory Diagnostic",
    "recoverydrive.exe": "Recovery Drive", "livecaptions.exe": "Live captions", "voiceaccess.exe": "Voice access",
    "taskmgr.exe": "Task Manager", "mspaint.exe": "Paint", "notepad.exe": "Notepad", "calc.exe": "Calculator",
    "mstsc.exe": "Remote Desktop Connection", "control.exe": "Control Panel", "explorer.exe": "File Explorer",
}
# Windows tools whose Start-menu entry hides the program (Microsoft.AutoGenerated.{...}): their
# Turkish names (folded) -> English, so "open the task manager" resolves on a Turkish Windows.
TURKISH_TOOL_NAMES = {
    "gorev yoneticisi": "Task Manager", "olay goruntuleyicisi": "Event Viewer",
    "bilgisayar yonetimi": "Computer Management", "gorev zamanlayici": "Task Scheduler",
    "kaynak izleyicisi": "Resource Monitor", "performans izleyicisi": "Performance Monitor",
    "denetim masasi": "Control Panel", "dosya gezgini": "File Explorer", "ayarlar": "Settings",
    "aygit yoneticisi": "Device Manager", "disk yonetimi": "Disk Management",
    "yerel guvenlik ilkesi": "Local Security Policy", "calistir": "Run",
    "uzak masaustu baglantisi": "Remote Desktop Connection", "windows araclari": "Windows Tools",
}
# Shell processes nlsh never closes (their top-level windows are the taskbar and the desktop).
_NEVER_CLOSE = {"explorer.exe", "applicationframehost.exe", "shellexperiencehost.exe", "startmenuexperiencehost.exe",
                "searchhost.exe", "textinputhost.exe", "sihost.exe", "dwm.exe", "conhost.exe", "openconsole.exe"}


def valid_appid(appid):
    if not isinstance(appid, str) or not _APPID_RE.match(appid) or "://" in appid:
        return False
    if any(part == ".." for part in re.split(r"[\\]", appid)):
        return False
    colon = appid.find(":")
    if colon != -1 and (colon != 1 or not appid[0].isalpha() or appid[2:3] != "\\" or ":" in appid[2:]):
        return False
    return True


def _package_key(appid):
    """'microsoft.windowscalculator' for 'Microsoft.WindowsCalculator_8wekyb3d8bbwe!App', the lower-case
    AppUserModelID otherwise."""
    head = appid.split("!", 1)[0]
    if "!" in appid and "_" in head:
        head = head.rsplit("_", 1)[0]
    return head.lower()


def _program(appid):
    """The file name of a path AppID ('{GUID}\\...\\x.exe', 'C:\\...\\x.exe'), else ''."""
    m = _PATH_APPID_RE.match(appid)
    return m.group(1) if m else ""


def _skip_app(name, appid):
    if not _APP_NAME_RE.match(name or "") or not valid_appid(appid):
        return True
    program = _program(appid)
    if program and os.path.splitext(program)[1].lower() not in (".exe", ".msc"):
        return True          # help files, web links, text files, batch files ...
    packaged = "!" in appid
    if not packaged and (_SKIP_WORDS.search(fold(name)) or named_files(name)):
        return True
    return False


# Windows' own tools that people ask for by name; the others (Event Viewer, Services, ...) come after
# the installed applications when the prompt has no room for every Start-menu entry.
COMMON_TOOLS = {"Calculator", "Notepad", "Paint", "Terminal", "Settings", "File Explorer", "Control Panel",
                "Task Manager", "Command Prompt", "Windows PowerShell", "Snipping Tool", "Camera", "Clock",
                "Media Player", "Microsoft Store", "Sticky Notes", "Registry Editor", "Outlook", "Microsoft To Do",
                "Weather", "Xbox", "Phone Link", "Windows Security", "Sound Recorder"}
_VARIANT_RE = re.compile(r"\((32|64)-bit\)|\(x86\)|\(x64\)|\(wow\)", re.I)
# Windows lists far more Start-menu entries than a GNOME desktop has applications. Measured with
# qwen3-4b on a developer machine (194 entries after filtering): 100 shown = 2635 prompt tokens
# (chain prompt 2831); each further entry ~7 tokens.
PROMPT_APPS = 120


def _rank(opt):
    """For the selector prompt: 0 the installed applications (Store apps, programs) and the common Windows
    tools, 1 the other Windows tools and 32/64-bit variants, 2 generated entries, consoles (.msc) and
    developer kits."""
    data = opt.data or {}
    english = data.get("english")
    if _VARIANT_RE.search(data.get("system_name") or opt.label):
        return 1
    if english in COMMON_TOOLS:
        return 0
    if english:
        return 1
    appid = opt.value
    if appid.startswith("Microsoft.AutoGenerated."):
        return 2
    program = _program(appid)
    if program:
        guid = appid[1:37].upper() if appid.startswith("{") else ""
        if winapi.PROGRAM_FOLDERS.get(guid) in ("System", "SystemX86", "Windows") \
                or program.lower().endswith(".msc") or "\\windows kits\\" in appid.lower():
            return 2
    return 0


def start_app_options(entries):
    """[{"Name", "AppID"}] (Get-StartApps) -> sorted [Option(value=AppID, label=the system's name)]."""
    ui_languages = [code for code in i18n.available() if code != i18n.SOURCE]
    apps, seen = [], set()
    for entry in entries or []:
        if not isinstance(entry, dict):
            continue
        name, appid = entry.get("Name"), entry.get("AppID")
        if not isinstance(name, str) or not isinstance(appid, str):
            continue
        name = re.sub(r"\s+", " ", name).strip()
        if appid in seen or _skip_app(name, appid):
            continue
        seen.add(appid)
        program = _program(appid)
        english = ENGLISH_NAMES.get(program.lower()) if program else ENGLISH_NAMES.get(_package_key(appid))
        english = english or TURKISH_TOOL_NAMES.get(fold(name))
        names = [name]
        if english and fold(english) != fold(name):
            names.append(english)
        if program:
            names.append(os.path.splitext(program)[0])
        shown = {i18n.SOURCE: english or name}
        shown.update((code, name) for code in ui_languages)
        # "name": what act._app_label adds in parentheses for the selector - the English name of the
        # common tools only ("Hesap Makinesi (Calculator)"), to keep the prompt short.
        data = {"appid": appid, "name": english if english in COMMON_TOOLS else name, "system_name": name,
                "english": english or "",
                "exe": program.lower() if program.lower().endswith(".exe") else "", "packaged": "!" in appid}
        apps.append(Option(appid, name, names, data, labels=shown))
    # The same name twice (two "Photos" apps): add what tells them apart.
    groups = {}
    for opt in apps:
        groups.setdefault(fold(opt.label), []).append(opt)
    for group in groups.values():
        if len(group) > 1:
            for opt, hint in zip(group, _hints(group)):
                opt.label = f"{opt.label} ({hint})"
                opt.labels = {k: f"{v} ({hint})" for k, v in opt.labels.items()}
    # The selector tends to copy a name exactly as the prompt lists it ("Hesap Makinesi (Calculator)",
    # "Fotoğraflar (Microsoft.Windows.Photos)", act._app_label): those resolve too.
    from .act import _app_label
    for opt in apps:
        for name in (opt.label, _app_label(opt)):
            if name not in opt.names:
                opt.names.append(name)
    apps.sort(key=lambda o: o.label.lower())
    return apps


def _hint(appid):
    program = _program(appid)
    if program:
        parts = appid.split("\\")
        return parts[-2] if len(parts) > 2 else program
    return appid.split("!", 1)[0].rsplit("_", 1)[0] if "!" in appid else appid


def _hints(group):
    """What tells applications of the same name apart: the package or folder name, else the first part
    of their AppIDs that differs, else a number."""
    hints = [_hint(o.value) for o in group]
    if len(set(hints)) == len(hints):
        return hints
    parts = [o.value.split("\\") for o in group]
    if len({len(p) for p in parts}) == 1:
        for i in range(len(parts[0])):
            column = [p[i] for p in parts]
            if len(set(column)) == len(column):
                return column
    return [f"{h} {n}" for n, h in enumerate(hints, 1)]


def lnk_target(path):
    """The local target path of a .lnk shortcut (MS-SHLLINK LinkInfo LocalBasePath), or None."""
    try:
        with open(path, "rb") as fh:
            data = fh.read(65536)
    except OSError:
        return None
    if len(data) < 0x4C or struct.unpack_from("<I", data, 0)[0] != 0x4C:
        return None
    flags = struct.unpack_from("<I", data, 0x14)[0]
    pos = 0x4C
    if flags & 0x1:                                       # HasLinkTargetIDList
        if pos + 2 > len(data):
            return None
        pos += 2 + struct.unpack_from("<H", data, pos)[0]
    if not flags & 0x2 or pos + 28 > len(data):           # HasLinkInfo
        return None
    size, header, info_flags, _vol, base_off = struct.unpack_from("<IIIII", data, pos)
    if not info_flags & 0x1 or size > len(data) - pos:      # VolumeIDAndLocalBasePath
        return None
    if header >= 0x24 and pos + 0x24 <= len(data):
        uni_off = struct.unpack_from("<I", data, pos + 0x1C)[0]
        start = pos + uni_off
        end = data.find(b"\0\0", start)
        while end != -1 and (end - start) % 2:
            end = data.find(b"\0\0", end + 1)
        if end != -1:
            return data[start:end].decode("utf-16-le", "replace") or None
    start = pos + base_off
    end = data.find(b"\0", start)
    if end == -1:
        return None
    return data[start:end].decode("mbcs" if sys.platform == "win32" else "latin-1", "replace") or None


# --- the context ------------------------------------------------------------------------------------

class SystemContext:
    """What the Windows actions read from the system. Injectable for tests and the eval:
    `environ`, `folders` ({key: path}), `start_apps` ([{"Name", "AppID"}] instead of Get-StartApps),
    `shortcuts` ({application name: program file name} instead of reading Start-menu .lnk files)
    and `api` (nlsh/winapi.WinAPI or a fake)."""

    def __init__(self, environ=None, apps_ttl=15.0, search_url=DEFAULT_SEARCH_URL, folders=None, start_apps=None,
                 api=None, shortcuts=None, disk_cache=True, recycle_bins=None):
        self.environ = os.environ if environ is None else environ
        self.apps_ttl = apps_ttl
        self.search_url = search_url
        self._folders = folders
        self._start_apps = start_apps
        self._shortcuts = shortcuts
        self._recycle_bins = recycle_bins       # {drive ("C:"): folder} instead of <drive>:\$Recycle.Bin\<SID>
        self.api = api if api is not None else winapi.default()
        self.disk_cache = disk_cache and start_apps is None
        self._apps = None
        self._apps_at = 0.0
        self._names = {}
        self._lock = threading.Lock()

    @property
    def home(self):
        return self.environ.get("USERPROFILE") or os.path.expanduser("~")

    def local_appdata(self):
        return self.environ.get("LOCALAPPDATA") or os.path.join(self.home, "AppData", "Local")

    def state_dir(self):
        """nlsh's own per-user state (the undo journal, reminders, keep-awake): %LOCALAPPDATA%\\nlsh\\state,
        or $XDG_STATE_HOME/nlsh when that is set (as nlsh/config.py treats XDG_CONFIG_HOME on Windows;
        the tests' isolated environments rely on it)."""
        if self.environ.get("XDG_STATE_HOME"):
            return os.path.join(self.environ["XDG_STATE_HOME"], "nlsh")
        return os.path.join(self.local_appdata(), "nlsh", "state")

    def cache_path(self):
        """The Start-menu list cache: %LOCALAPPDATA%\\nlsh\\cache (NLSH_CACHE_DIR / XDG_CACHE_HOME win)."""
        base = self.environ.get("NLSH_CACHE_DIR") or (os.path.join(self.environ["XDG_CACHE_HOME"], "nlsh")
                                                      if self.environ.get("XDG_CACHE_HOME") else "")
        return os.path.join(base or os.path.join(self.local_appdata(), "nlsh", "cache"), "start-apps.json")

    # -- folders -------------------------------------------------------------------------------------
    def user_dirs(self):
        """{key: path} of the known folders that exist (SHGetKnownFolderPath: a Desktop moved into
        OneDrive is found where it is) and are not the profile folder itself."""
        if self._folders is not None:
            pairs = list(self._folders.items())
        else:
            pairs = [(key, self.api.known_folder(winapi.FOLDERID[key])) for key, _lb in KNOWN_FOLDERS]
        home = os.path.normcase(os.path.realpath(self.home))
        out = {}
        for key, path in pairs:
            if key in _LABELS and path and os.path.isdir(path) and os.path.normcase(os.path.realpath(path)) != home:
                out[key] = os.path.normpath(path)
        return out

    def folder_path(self, key):
        if key == "home":
            return self.home
        return self.user_dirs().get(key)

    def folder_label(self, key):
        """The folder's name as File Explorer shows it on this system ("İndirilenler" on a Turkish
        Windows); home, the Recycle Bin and a missing folder: a label in the user-interface language."""
        if key == "home":
            return _(HOME_LABEL)
        if key == "trash":
            return _(TRASH_LABEL)
        path = self.user_dirs().get(key)
        if path:
            if path not in self._names:
                try:
                    name = self.api.display_name(path)
                except OSError:
                    name = None
                self._names[path] = name or os.path.basename(path)
            return self._names[path]
        return _(_LABELS[key]) if key in _LABELS else key

    # -- processes, Recycle Bin ---------------------------------------------------------------------
    def pids(self, exe):
        """PIDs of this user's processes whose program file name is `exe`."""
        exe = exe.lower()
        return [pid for pid, name in self.api.user_processes() if name.lower() == exe]

    def running(self, exe):
        return bool(self.pids(exe))

    def recycle_bin_count(self):
        return self.api.recycle_bin_query()[0]

    def recycle_bin_folder(self, path, sid):
        if self._recycle_bins is not None:
            return self._recycle_bins.get(os.path.splitdrive(path)[0].upper())
        return recycle_bin_dir(path, sid)

    # -- applications ---------------------------------------------------------------------------------
    def _start_menu_dirs(self):
        dirs = []
        for var in ("APPDATA", "PROGRAMDATA"):
            base = self.environ.get(var)
            if base:
                dirs.append(os.path.join(base, "Microsoft", "Windows", "Start Menu", "Programs"))
        return dirs

    def _signature(self):
        """Changes when the Start menu changes: the folder times of both Start-menu trees and the time
        of the per-user package repository key (Store apps)."""
        sig = []
        for root in self._start_menu_dirs():
            for dirpath, dirnames, _files in os.walk(root):
                dirnames.sort()
                try:
                    sig.append([dirpath, os.stat(dirpath).st_mtime_ns])
                except OSError:
                    continue
        sig.append(["packages", self.api.reg_key_time(_PACKAGES_KEY)])
        return sig

    def _read_cache(self):
        try:
            with open(self.cache_path(), encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) and isinstance(data.get("apps"), list) else None

    def _write_cache(self, signature, apps):
        path = self.cache_path()
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = f"{path}.{os.getpid()}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump({"version": 1, "time": time.time(), "signature": signature, "apps": apps}, fh,
                          ensure_ascii=False)
            os.replace(tmp, path)
        except OSError:
            pass

    def start_apps(self):
        """[{"Name", "AppID"}]: injected, the disk cache while the Start menu is unchanged, else Get-StartApps."""
        if self._start_apps is not None:
            return self._start_apps
        signature = None
        cached = self._read_cache() if self.disk_cache else None
        try:
            signature = self._signature()
        except OSError:
            pass
        if cached and signature is not None and cached.get("signature") == signature \
                and time.time() - float(cached.get("time") or 0) < APPS_DISK_MAX_AGE:
            return cached["apps"]
        try:
            apps = [{"Name": a.get("Name"), "AppID": a.get("AppID")} for a in self.api.start_apps()
                    if isinstance(a, dict)]
        except (OSError, ValueError, subprocess.SubprocessError):
            return cached["apps"] if cached else []
        if self.disk_cache and signature is not None:
            self._write_cache(signature, apps)
        return apps

    def apps(self):
        with self._lock:
            now = time.monotonic()
            if self._apps is None or now - self._apps_at > self.apps_ttl:
                self._apps = start_app_options(self.start_apps())
                self._apps_at = now
            return self._apps

    def prompt_apps(self, limit=PROMPT_APPS):
        """The applications the selector is shown (act.system_prompt), alphabetical: all of them when
        they fit, else the first `limit` by _rank (then by name)."""
        apps = self.apps()
        if len(apps) <= limit:
            return apps
        keep = {id(o) for o in sorted(apps, key=lambda o: (_rank(o), o.label.lower()))[:limit]}
        return [o for o in apps if id(o) in keep]

    def shortcut_program(self, name):
        """The program file of the Start-menu shortcut named like the application ("Google Chrome.lnk"
        -> chrome.exe), or ''."""
        if self._shortcuts is not None:
            return self._shortcuts.get(name, "")
        wanted = name.lower() + ".lnk"
        for root in self._start_menu_dirs():
            for dirpath, _dirs, files in os.walk(root):
                for fname in files:
                    if fname.lower() == wanted:
                        target = lnk_target(os.path.join(dirpath, fname)) or ""
                        return os.path.basename(target) if target.lower().endswith(".exe") else ""
        return ""


# --- small helpers ----------------------------------------------------------------------------------

def _call(fn, label, meta=None):
    step = Step(call=fn, label=label)
    if meta:
        step.meta = dict(meta)
    return step


def _api_error(exc):
    """An OSError from the API layer as a message for people."""
    text = getattr(exc, "strerror", None) or str(exc)
    return ActionError(_("Windows refused: {error}", error=text.strip() or type(exc).__name__))


def _open_step(ctx, target, label=None):
    def run():
        try:
            ctx.api.shell_open(target)
        except OSError as exc:
            raise _api_error(exc) from None
    return _call(run, label or _('ShellExecuteW "open" {target}', target=target))


# A path written in the request ("C:\Windows klasörünü aç", "\\server\share", "%TEMP%", "/etc"):
# the folder actions work on the known folders only, so the pick (often "home") does not fit.
_PATH_RE = re.compile(r"(?<![\w])[A-Za-z]:[\\/]|\\\\[\w.$-]+|%\w+%|(?:^|\s)[/\\][\w.-]")


def _path_veto(p, text):
    if _PATH_RE.search(str(text)):
        return _("this works on the known folders only, not on a path written in the request.")
    return None


def _folder_available(value, ctx):
    if value in ("home", "trash"):
        return None
    if ctx.folder_path(value) is None:
        return _("This system has no '{folder}' folder.", folder=ctx.folder_label(value))
    return None


def _folder_param(name, description, extra=()):
    choices = list(KNOWN_FOLDERS) + list(extra)
    param = Choice(name, description, choices, available=_folder_available,
                   labeler=lambda v, ctx: ctx.folder_label(v))
    param.is_folder = True
    return param


def _on_param():
    return Bool("on", N_("true: turn on, false: turn off"), prompt="true: aç, false: kapat")


# --- theme --------------------------------------------------------------------------------------------

_PERSONALIZE = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
_THEME_KEYS = ("AppsUseLightTheme", "SystemUsesLightTheme")


def _theme_step(ctx, apps, system):
    def run():
        try:
            ctx.api.reg_set_dword(_PERSONALIZE, "AppsUseLightTheme", apps)
            ctx.api.reg_set_dword(_PERSONALIZE, "SystemUsesLightTheme", system)
            ctx.api.broadcast_setting_change("ImmersiveColorSet")
        except OSError as exc:
            raise _api_error(exc) from None
    return _call(run, _('registry HKCU\\{key}: AppsUseLightTheme={apps}, SystemUsesLightTheme={system}; then '
                        'WM_SETTINGCHANGE "ImmersiveColorSet"', key=_PERSONALIZE, apps=apps, system=system))


def _theme_plan(p, ctx, runner):
    value = 0 if p["mode"] == "dark" else 1
    return [_theme_step(ctx, value, value)]


def _theme_before(p, ctx, runner):
    values = [ctx.api.reg_get_dword(_PERSONALIZE, k) for k in _THEME_KEYS]
    if any(v not in (0, 1) for v in values):
        return None
    return {"apps": values[0], "system": values[1]}


def _theme_revert(state, ctx, runner):
    apps, system = state.get("apps"), state.get("system")
    if any(isinstance(v, bool) or v not in (0, 1) for v in (apps, system)):
        raise _bad_state()
    return [_theme_step(ctx, apps, system)], ""


# --- sound ----------------------------------------------------------------------------------------------

_DEVICES = {"render": N_("default playback device"), "capture": N_("default microphone")}


def _audio(ctx, flow, fn):
    try:
        return fn()
    except winapi.NoDevice:
        if flow == "render":
            raise ActionError(_("There is no playback device (speakers or headphones).")) from None
        raise ActionError(_("There is no microphone.")) from None
    except OSError as exc:
        raise _api_error(exc) from None


def _volume_step(ctx, how, amount, flow="render"):
    device = _(_DEVICES[flow])

    def run():
        def change():
            if how == "set":
                ctx.api.audio_set(flow, level=amount, mute=False)
            elif how == "mute":
                ctx.api.audio_set(flow, mute=amount)
            else:
                level, _muted = ctx.api.audio_get(flow)
                if how == "up":
                    ctx.api.audio_set(flow, level=min(100, level + amount), mute=False)
                else:
                    ctx.api.audio_set(flow, level=max(0, level - amount))
        _audio(ctx, flow, change)
    if how == "set":
        label = _("IAudioEndpointVolume of the {device}: SetMasterVolumeLevelScalar({level}), SetMute(FALSE)",
                  device=device, level=f"{amount / 100:.2f}")
    elif how == "up":
        label = _("IAudioEndpointVolume of the {device}: +{step} points (at most 100), SetMute(FALSE)",
                  device=device, step=amount)
    elif how == "down":
        label = _("IAudioEndpointVolume of the {device}: -{step} points (at least 0)", device=device, step=amount)
    else:
        label = _("IAudioEndpointVolume of the {device}: SetMute({value})", device=device,
                  value="TRUE" if amount else "FALSE")
    return _call(run, label)


def _audio_undo(flow):
    def before(p, ctx, runner):
        level, muted = ctx.api.audio_get(flow)
        return {"volume": int(level), "muted": bool(muted)}

    def revert(state, ctx, runner):
        volume, muted = state.get("volume"), state.get("muted")
        if isinstance(volume, bool) or not isinstance(volume, int) or not 0 <= volume <= 100 \
                or not isinstance(muted, bool):
            raise _bad_state()

        def run():
            _audio(ctx, flow, lambda: ctx.api.audio_set(flow, level=volume, mute=muted))
        return [_call(run, _("IAudioEndpointVolume of the {device}: level {level}%, mute {mute}",
                             device=_(_DEVICES[flow]), level=volume, mute="TRUE" if muted else "FALSE"))], ""
    return {"before": before, "revert": revert}


# --- media ------------------------------------------------------------------------------------------------

_MEDIA_SCRIPT = r"""$ErrorActionPreference = 'Stop'
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$as = [System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
function Await($op, [Type]$t) { $task = $as.MakeGenericMethod($t).Invoke($null, @($op)); [void]$task.Wait(5000); $task.Result }
$T = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
$s = (Await ($T::RequestAsync()) $T).GetCurrentSession()
if ($null -eq $s) { exit 3 }
if (-not (Await ($s.METHOD()) ([bool]))) { exit 4 }
exit 0
"""
_MEDIA_METHODS = {"play": "TryPlayAsync", "pause": "TryPauseAsync"}
_MEDIA_KEYS = {"toggle": "VK_MEDIA_PLAY_PAUSE", "next": "VK_MEDIA_NEXT_TRACK", "previous": "VK_MEDIA_PREV_TRACK"}


def media_session_argv(op, environ=None):
    """Windows PowerShell: the current media session (the one the media flyout shows) -> Try<Op>Async()."""
    return winapi.powershell_argv(_MEDIA_SCRIPT.replace("METHOD", _MEDIA_METHODS[op]), environ)


def _media_plan(p, ctx, runner):
    op = p["op"]
    if op in _MEDIA_METHODS:
        def run():
            try:
                rc = ctx.api.media_session(op)
            except (OSError, subprocess.SubprocessError) as exc:
                raise _api_error(exc) from None
            if rc == 3:
                raise ActionError(_("No media player is reporting to Windows' media controls (players and browsers "
                                    "that show up in the media flyout can be controlled)."))
            if rc != 0:
                raise ActionError(_("The media player did not accept the command."))
        return [_call(run, _("Windows PowerShell: GlobalSystemMediaTransportControlsSessionManager, current session "
                             "{method}()", method=_MEDIA_METHODS[op]))]

    def press():
        try:
            ctx.api.send_media_key(winapi.VK_MEDIA[op])
        except OSError as exc:
            raise _api_error(exc) from None
    return [_call(press, _("SendInput: the {key} key", key=_MEDIA_KEYS[op]))]


# --- applications -------------------------------------------------------------------------------------------

def _app_option(ctx, value):
    for opt in ctx.apps():
        if opt.value == value:
            return opt
    raise ActionError(_("The application no longer seems to be installed."))


def _app_plan(p, ctx, runner):
    opt = _app_option(ctx, p["app"])
    if not valid_appid(opt.value):
        raise ActionError(_("Invalid application name: {text}.", text=repr(opt.value)))
    return [_open_step(ctx, "shell:AppsFolder\\" + opt.value)]


def _app_program(ctx, value):
    """(program file name, name for people) of an application, or ActionError."""
    opt = _app_option(ctx, value)
    shown = opt.shown()
    exe = (opt.data or {}).get("exe") or ""
    if not exe and not (opt.data or {}).get("packaged"):
        exe = ctx.shortcut_program((opt.data or {}).get("system_name") or opt.label)
    if not exe:
        if (opt.data or {}).get("packaged"):
            raise ActionError(_("Cannot tell which program belongs to '{app}' (a Store app); close it from its "
                                "window.", app=shown))
        raise ActionError(_("Cannot tell which program belongs to '{app}'.", app=shown))
    if not _EXE_RE.match(exe):
        raise ActionError(_("Cannot tell which program belongs to '{app}'.", app=shown))
    if exe.lower() in _NEVER_CLOSE:
        raise ActionError(_("'{app}' is part of the Windows shell; nlsh does not close it.", app=shown))
    return exe, shown


def _close_preview(p, ctx):
    exe, shown = _app_program(ctx, p["app"])
    if not ctx.running(exe):
        raise ActionError(_("'{app}' does not seem to be running.", app=shown))
    return _("'{app}' will be closed; unsaved work in it may be lost.", app=shown)


def _close_plan(p, ctx, runner):
    exe, shown = _app_program(ctx, p["app"])

    def run():
        pids = ctx.pids(exe)
        if not pids:
            raise ActionError(_("'{app}' does not seem to be running.", app=shown))
        try:
            asked = ctx.api.close_windows(pids)
        except OSError as exc:
            raise _api_error(exc) from None
        if not asked:
            raise ActionError(_("'{app}' has no open window to close.", app=shown))
    return [_call(run, _("WM_CLOSE to the windows of {program} (only your own processes)", program=exe))]


# --- folders, settings, the web ------------------------------------------------------------------------------

def _folder_plan(p, ctx, runner):
    if p["folder"] == "trash":
        return [_open_step(ctx, RECYCLE_BIN)]
    return [_open_step(ctx, ctx.folder_path(p["folder"]))]


# value -> (ms-settings page, label for people, label the model is shown). Only pages listed in
# "Launch the Windows Settings app" (learn.microsoft.com) that exist on Windows 11; GNOME ids where
# the meaning is the same.
SETTINGS = {
    "wifi": ("network-wifi", N_("Wi-Fi"), "Wi-Fi"),
    "network": ("network-status", N_("Network & internet"), "Ağ ve internet"),
    "vpn": ("network-vpn", N_("VPN"), "VPN"),
    "bluetooth": ("bluetooth", N_("Bluetooth & devices"), "Bluetooth"),
    "display": ("display", N_("Display"), "Ekran"),
    "nightlight": ("nightlight", N_("Night light"), "Gece ışığı"),
    "sound": ("sound", N_("Sound"), "Ses"),
    "notifications": ("notifications", N_("Notifications"), "Bildirimler, Rahatsız Etmeyin"),
    "power": ("powersleep", N_("Power & battery"), "Güç ve pil"),
    "storage": ("storagesense", N_("Storage"), "Depolama"),
    "keyboard": ("typing", N_("Typing (keyboard)"), "Klavye"),
    "mouse": ("mousetouchpad", N_("Mouse & touchpad"), "Fare"),
    "printers": ("printers", N_("Printers & scanners"), "Yazıcılar"),
    "appearance": ("personalization", N_("Personalization"), "Kişiselleştirme, arka plan"),
    "taskbar": ("taskbar", N_("Taskbar"), "Görev çubuğu"),
    "apps": ("appsfeatures", N_("Installed apps"), "Uygulamalar"),
    "defaultapps": ("defaultapps", N_("Default apps"), "Varsayılan uygulamalar"),
    "accounts": ("emailandaccounts", N_("Email & accounts"), "Hesaplar"),
    "datetime": ("dateandtime", N_("Date & time"), "Tarih ve saat"),
    "region": ("regionlanguage", N_("Language & region"), "Dil ve bölge"),
    "accessibility": ("easeofaccess-display", N_("Accessibility"), "Erişilebilirlik"),
    "privacy": ("privacy", N_("Privacy & security"), "Gizlilik"),
    "update": ("windowsupdate", N_("Windows Update"), "Windows Update"),
    "about": ("about", N_("About"), "Hakkında"),
}


def _settings_plan(p, ctx, runner):
    return [_open_step(ctx, "ms-settings:" + SETTINGS[p["panel"]][0])]


def _search_address(p, ctx):
    from urllib.parse import quote_plus
    url = ctx.search_url.replace("{query}", quote_plus(p["query"]))
    if not re.match(r"^https?://", url, re.I):
        raise ActionError(_("Only http and https web addresses can be opened (got {value}).", value=repr(url)))
    return url


# --- Recycle Bin ---------------------------------------------------------------------------------------------

def _trash_preview(p, ctx):
    files, _none = _file_job(p, ctx, need_dest=False)
    return _("{files} in '{source}' will be moved to the Recycle Bin: {names}.",
             files=count_files(len(files), p["ext"]), source=ctx.folder_label(p["source"]),
             names=desktop._names(files))


def _recycle_step(ctx, files):
    def run():
        try:
            ctx.api.recycle(files)
        except (OSError, ValueError) as exc:
            raise _api_error(exc) from None
    return _call(run, _n("SHFileOperationW FO_DELETE with FOF_ALLOWUNDO (to the Recycle Bin): {n} file: {names}",
                         "SHFileOperationW FO_DELETE with FOF_ALLOWUNDO (to the Recycle Bin): {n} files: {names}",
                         len(files), names=desktop._names(files)), meta={"trashed": list(files)})


def _trash_plan(p, ctx, runner):
    files, _none = _file_job(p, ctx, need_dest=False)
    return [_recycle_step(ctx, files)]


def _trash_after(p, ctx, state, result, steps):
    if not result.get("ok"):
        return None
    files = [f for s in steps for f in (getattr(s, "meta", None) or {}).get("trashed", [])]
    return {"trashed": files} if files else None


def parse_recycle_info(data):
    """A $I file of the Recycle Bin -> (size, deletion FILETIME, original path) or None.
    Version 1 (Windows Vista-8): 8+8+8 bytes, then 260 UTF-16 characters; version 2 (Windows 10+):
    the same header, a 4-byte length in characters (with the final NUL), then the path."""
    if len(data) < 24:
        return None
    version, size, deleted = struct.unpack_from("<qqq", data, 0)
    if version == 1 and len(data) >= 24 + 520:
        raw = data[24:24 + 520]
    elif version == 2 and len(data) >= 28:
        n = struct.unpack_from("<I", data, 24)[0]
        if not 1 <= n <= 32768 or len(data) < 28 + 2 * n:
            return None
        raw = data[28:28 + 2 * n]
    else:
        return None
    path = raw.decode("utf-16-le", "replace").split("\0", 1)[0]
    if size < 0 or not path or "\ufffd" in path:
        return None
    return size, deleted, path


def recycle_bin_dir(path, sid):
    """<drive>:\\$Recycle.Bin\\<SID>: where Windows keeps this user's recycled files of that drive."""
    drive = os.path.splitdrive(path)[0]
    return os.path.join(drive + "\\", "$Recycle.Bin", sid) if re.fullmatch(r"[A-Za-z]:", drive or "") else None


def find_in_recycle_bin(original, folder):
    """[($R path, $I path)] of the entries in a Recycle Bin folder whose original path is `original`
    (each $I record read and checked: version, size of the $R file, an absolute path)."""
    if not folder:
        return []
    try:
        names = os.listdir(folder)
    except OSError:
        return []
    want = os.path.normcase(os.path.normpath(original))
    out = []
    for name in names:
        if not name.startswith("$I") or len(name) > 64:
            continue
        info_path = os.path.join(folder, name)
        try:
            with open(info_path, "rb") as fh:
                info = parse_recycle_info(fh.read(70000))
        except OSError:
            continue
        if info is None or os.path.normcase(os.path.normpath(info[2])) != want:
            continue
        content = os.path.join(folder, "$R" + name[2:])
        try:
            st = os.lstat(content)
        except OSError:
            continue
        if os.path.isfile(content) and not os.path.islink(content) and st.st_size == info[0]:
            out.append((content, info_path))
    return out


def _restore(content, info_path, original):
    """$R... back to its old place (never over another file), then the $I... record is removed."""
    def run():
        if os.path.lexists(original):
            raise ActionError(_("Something else is now at {path}; it is not overwritten.", path=original))
        if not os.path.isdir(os.path.dirname(original)):
            raise ActionError(_("The folder {path} is gone; the file stays in the Recycle Bin.",
                                path=os.path.dirname(original)))
        _move_noreplace(content, original)
        try:
            os.unlink(info_path)
        except OSError:
            pass
    return run


def _trash_revert(state, ctx, runner):
    files = state.get("trashed")
    if not isinstance(files, list) or not files or not all(desktop._inside_home(ctx, f) for f in files):
        raise _bad_state()
    try:
        sid = ctx.api.user_sid()
    except OSError as exc:
        raise _api_error(exc) from None
    if not isinstance(sid, str) or not re.fullmatch(r"S-1-[0-9]+(-[0-9]+){1,15}", sid):
        raise _bad_state()
    back, left = [], []
    for f in files:
        found = find_in_recycle_bin(f, ctx.recycle_bin_folder(f, sid))
        if len(found) == 1 and not os.path.lexists(f):
            content, info_path = found[0]
            back.append(_call(_restore(content, info_path, f),
                              _("restore from the Recycle Bin: {src} -> {dst}", src=content, dst=f)))
        else:
            left.append(os.path.basename(f))
    if not back:
        raise ActionError(_("Nothing can be undone: the files are no longer in the Recycle Bin, or something "
                            "else is now in their old place."))
    note = _n("{n} file will be restored from the Recycle Bin.", "{n} files will be restored from the Recycle Bin.",
              len(back))
    if left:
        note += " " + _n("{n} file is skipped: {names}.", "{n} files are skipped: {names}.", len(left),
                         names=", ".join(left[:5]))
    return back, note


def _copy_revert(state, ctx, runner):
    """GNOME's checks (only copies that are still unchanged), then the copies go to the Recycle Bin."""
    steps, _note = desktop._copy_revert(state, ctx, runner)
    gone = steps[0].argv[3:]                    # ["gio", "trash", "--", *copies]: the checked copies
    note = _n("{n} copy will be moved to the Recycle Bin: {names}.",
              "{n} copies will be moved to the Recycle Bin: {names}.", len(gone), names=desktop._names(gone))
    left = len(state["copies"]) - len(gone)
    if left > 0:
        note += " " + _n("{n} copy was changed or removed since and is left alone.",
                         "{n} copies were changed or removed since and are left alone.", left)
    return [_recycle_step(ctx, gone)], note


# The by-type file actions (desktop._file_job) plus one Windows rule: hidden and system files
# (desktop.ini in every known folder) are never moved, copied or recycled.
def _visible(path):
    try:
        attrs = getattr(os.lstat(path), "st_file_attributes", 0)
    except OSError:
        return False
    return not attrs & (0x2 | 0x4)                  # FILE_ATTRIBUTE_HIDDEN | FILE_ATTRIBUTE_SYSTEM


def _file_job(p, ctx, need_dest=True):
    src_dir = ctx.folder_path(p["source"])
    files = [f for f in desktop._matching_files(src_dir, p["ext"]) if _visible(f)]
    if not files:
        raise ActionError(_("There are no {kind} in '{folder}'; nothing to do.",
                            kind=kind_label(p["ext"]), folder=ctx.folder_label(p["source"])))
    if len(files) > MAX_FILES:
        raise ActionError(_("{n} files matched; for safety at most {max} files are handled at once.",
                            n=len(files), max=MAX_FILES))
    if not need_dest:
        return files, []
    dst_dir = ctx.folder_path(p["dest"])
    todo, conflicts = [], []
    for path in files:
        target = os.path.join(dst_dir, os.path.basename(path))
        (conflicts if os.path.lexists(target) else todo).append(path)
    if not todo:
        raise ActionError(_n("{n} matching file is already in '{folder}' and is never overwritten; "
                             "nothing to do.",
                             "All {n} matching files are already in '{folder}' and are never overwritten; "
                             "nothing to do.", len(files), folder=ctx.folder_label(p["dest"])))
    return todo, conflicts


def _transfer_preview(op):
    """desktop._transfer_preview's texts over the Windows file job."""
    def preview(p, ctx):
        todo, conflicts = _file_job(p, ctx)
        fields = dict(files=count_files(len(todo), p["ext"]), source=ctx.folder_label(p["source"]),
                      dest=ctx.folder_label(p["dest"]), names=desktop._names(todo))
        if op == "move":
            text = _("{files} in '{source}' will be moved to '{dest}': {names}.", **fields)
        else:
            text = _("{files} in '{source}' will be copied to '{dest}': {names}.", **fields)
        if conflicts:
            text += " " + _n("{n} file with the same name is already there and will be skipped "
                             "(never overwritten): {names}.",
                             "{n} files with the same name are already there and will be skipped "
                             "(never overwritten): {names}.", len(conflicts), names=desktop._names(conflicts))
        return text
    return preview


def _transfer_plan(op):
    def plan(p, ctx, runner):
        todo, _skipped = _file_job(p, ctx)
        dst_dir = ctx.folder_path(p["dest"])
        return [Step(op=op, src=path, dst=os.path.join(dst_dir, os.path.basename(path))) for path in todo]
    return plan


def _trash_empty_preview(p, ctx):
    try:
        n = ctx.recycle_bin_count()
    except OSError as exc:
        raise _api_error(exc) from None
    if not n:
        raise ActionError(_("The Recycle Bin is already empty."))
    return _n("The Recycle Bin will be emptied: {n} item will be deleted permanently.",
              "The Recycle Bin will be emptied: {n} items will be deleted permanently.", n)


def _trash_empty_plan(p, ctx, runner):
    _trash_empty_preview(p, ctx)

    def run():
        try:
            ctx.api.recycle_bin_empty()
        except OSError as exc:
            raise _api_error(exc) from None
    return [_call(run, "SHEmptyRecycleBinW(SHERB_NOCONFIRMATION | SHERB_NOPROGRESSUI | SHERB_NOSOUND)")]


# --- power ---------------------------------------------------------------------------------------------------

_MODE_GUIDS = {v: k for k, v in winapi.POWER_MODES.items()}


def _power_step(ctx, ac, dc):
    def run():
        try:
            ctx.api.power_mode_set(winapi.POWER_MODES[ac], winapi.POWER_MODES[dc])
        except OSError as exc:
            raise _api_error(exc) from None
    if ac == dc:
        label = _("PowerSetUserConfiguredACPowerMode and ...DCPowerMode: {mode}", mode=winapi.POWER_MODES[ac])
    else:
        label = _("PowerSetUserConfiguredACPowerMode: {ac}; PowerSetUserConfiguredDCPowerMode: {dc}",
                  ac=winapi.POWER_MODES[ac], dc=winapi.POWER_MODES[dc])
    return _call(run, label)


def _profile_plan(p, ctx, runner):
    return [_power_step(ctx, p["profile"], p["profile"])]


def _profile_before(p, ctx, runner):
    ac, dc = ctx.api.power_mode_get()
    if ac not in _MODE_GUIDS or dc not in _MODE_GUIDS:
        return None
    return {"ac": _MODE_GUIDS[ac], "dc": _MODE_GUIDS[dc]}


def _profile_revert(state, ctx, runner):
    ac, dc = state.get("ac"), state.get("dc")
    if ac not in winapi.POWER_MODES or dc not in winapi.POWER_MODES:
        raise _bad_state()
    return [_power_step(ctx, ac, dc)], ""


def _lock_plan(p, ctx, runner):
    def run():
        try:
            ctx.api.lock_workstation()
        except OSError as exc:
            raise _api_error(exc) from None
    return [_call(run, "LockWorkStation()")]


def _suspend_plan(p, ctx, runner):
    def run():
        try:
            ctx.api.suspend()
        except OSError as exc:
            raise _api_error(exc) from None
    return [_call(run, "SetSuspendState(FALSE, FALSE, FALSE)")]


def _shutdown(*args):
    return lambda p, ctx, runner: [Step([winapi.system_tool("shutdown.exe", ctx.environ), *args])]


# --- brightness (WMI, internal panels) -----------------------------------------------------------------------

_BRIGHTNESS_GET = ("$m = @(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightness -ErrorAction Stop); "
                   "if ($m.Count -eq 0) { exit 3 }; $m[0].CurrentBrightness")
_BRIGHTNESS_SET = ("$m = @(Get-CimInstance -Namespace root/WMI -ClassName WmiMonitorBrightnessMethods -ErrorAction Stop); "
                   "if ($m.Count -eq 0) { exit 3 }; "
                   "$m | Invoke-CimMethod -MethodName WmiSetBrightness -Arguments @{Timeout=1; Brightness=LEVEL} "
                   "-ErrorAction Stop | Out-Null")


def _ps_command(environ, script):
    return [winapi.system_tool(winapi.POWERSHELL, environ), "-NoProfile", "-NonInteractive", "-Command", script]


def brightness_get_argv(environ=None):
    return _ps_command(environ, _BRIGHTNESS_GET)


def brightness_set_argv(level, environ=None):
    return _ps_command(environ, _BRIGHTNESS_SET.replace("LEVEL", str(int(level))))


def _brightness_now(ctx, runner):
    rc, out, _err = runner.query(brightness_get_argv(ctx.environ), timeout=15.0)
    text = (out or "").strip()
    if rc == 3:
        raise ActionError(_("The brightness of this screen cannot be changed (no backlight found)."))
    if rc != 0 or not text.isdigit():
        raise ActionError(_("Cannot read the screen brightness (WMI WmiMonitorBrightness did not answer)."))
    return max(0, min(100, int(text)))


def _brightness_set_plan(p, ctx, runner):
    _brightness_now(ctx, runner)            # a clear message where there is no internal panel
    return [Step(brightness_set_argv(p["level"], ctx.environ))]


def _brightness_change(sign):
    def plan(p, ctx, runner):
        now = _brightness_now(ctx, runner)
        return [Step(brightness_set_argv(max(1, min(100, now + sign * p["step"])), ctx.environ))]
    return plan


def _brightness_before(p, ctx, runner):
    try:
        return {"level": _brightness_now(ctx, runner)}
    except ActionError:
        return None


def _brightness_revert(state, ctx, runner):
    level = state.get("level")
    if isinstance(level, bool) or not isinstance(level, int) or not 0 <= level <= 100:
        raise _bad_state()
    return [Step(brightness_set_argv(level, ctx.environ))], ""


# --- keep awake ------------------------------------------------------------------------------------------------

def _awake_plan(p, ctx, runner):
    from . import winawake
    active = winawake.status(ctx)
    if not p["on"]:
        if not active:
            raise ActionError(_("Keep-awake is not on."))
        return [winawake.stop_step(ctx)]
    return ([winawake.stop_step(ctx)] if active else []) + [winawake.start_step(ctx, p["minutes"])]


def _awake_before(p, ctx, runner):
    from . import winawake
    return {"active": bool(winawake.status(ctx))}


def _awake_revert(state, ctx, runner):
    from . import winawake
    if not isinstance(state.get("active"), bool):
        raise _bad_state()
    now = bool(winawake.status(ctx))
    if state["active"] and not now:
        return [winawake.start_step(ctx, 0)], ""
    if not state["active"] and now:
        return [winawake.stop_step(ctx)], ""
    raise ActionError(_("Nothing to undo: keep-awake is already as it was."))


# --- the registry -----------------------------------------------------------------------------------------------

def _app_options(ctx):
    return ctx.apps()


def build_actions():
    A = []
    A.append(Action(
        "theme_set", N_("Theme"), N_("Switches the desktop between the dark and the light theme (dark mode)."),
        [Choice("mode", N_("dark: dark theme, light: light theme"), [("dark", N_("dark")), ("light", N_("light"))],
                prompt="dark: koyu tema, light: açık tema", prompt_labels={"dark": "koyu", "light": "açık"})],
        SAFE,
        lambda p, c: _("The dark theme will be applied.") if p["mode"] == "dark"
        else _("The light theme will be applied."),
        lambda p, c: _("The dark theme was applied.") if p["mode"] == "dark" else _("The light theme was applied."),
        plan=_theme_plan, before=_theme_before, revert=_theme_revert,
        mechanism=N_("winreg: HKCU ... Themes\\Personalize AppsUseLightTheme and SystemUsesLightTheme (apps and "
                     "Windows), then SendMessageTimeoutW(HWND_BROADCAST, WM_SETTINGCHANGE, \"ImmersiveColorSet\")"),
        verified=N_("run here on Windows 11 25H2, writing the values that were already set"),
        prompt="Masaüstü temasını koyu veya açık yapar (karanlık mod)."))
    audio = N_("Core Audio IAudioEndpointVolume of the default playback device (ctypes COM: MMDeviceEnumerator -> "
               "GetDefaultAudioEndpoint(eRender, eMultimedia) -> Activate)")
    audio_ok = N_("run here on Windows 11 25H2, setting the level and mute state that were already set")
    A.append(Action(
        "volume_set", N_("Volume"), N_("Sets the volume to the given percentage."),
        [Int("level", N_("percent, 0-100"), 0, 100)], SAFE,
        N_("The volume will be set to {level}%."), N_("The volume was set to {level}%."),
        plan=lambda p, c, r: [_volume_step(c, "set", p["level"])], mechanism=audio, verified=audio_ok,
        **_audio_undo("render"), prompt="Ses düzeyini verilen yüzdeye ayarlar."))
    A.append(Action(
        "volume_up", N_("Volume up"), N_("Turns the volume up a little (and unmutes)."),
        [Int("step", N_("how many points, default 10"), 1, 50, default=10)], SAFE,
        N_("The volume will be turned up by {step}%."), N_("The volume was turned up by {step}%."),
        plan=lambda p, c, r: [_volume_step(c, "up", p["step"])], mechanism=audio, verified=audio_ok,
        **_audio_undo("render"), prompt="Sesi biraz yükseltir (açar)."))
    A.append(Action(
        "volume_down", N_("Volume down"), N_("Turns the volume down a little."),
        [Int("step", N_("how many points, default 10"), 1, 50, default=10)], SAFE,
        N_("The volume will be turned down by {step}%."), N_("The volume was turned down by {step}%."),
        plan=lambda p, c, r: [_volume_step(c, "down", p["step"])], mechanism=audio, verified=audio_ok,
        **_audio_undo("render"), prompt="Sesi biraz kısar."))
    A.append(Action(
        "volume_mute", N_("Mute"), N_("Mutes the sound completely, or unmutes it."),
        [Bool("mute", N_("true: mute, false: unmute"), prompt="true: sessize al, false: sesi geri aç")], SAFE,
        lambda p, c: _("The sound will be muted.") if p["mute"] else _("The sound will be unmuted."),
        lambda p, c: _("The sound was muted.") if p["mute"] else _("The sound was unmuted."),
        plan=lambda p, c, r: [_volume_step(c, "mute", p["mute"])], mechanism=audio, verified=audio_ok,
        **_audio_undo("render"), prompt="Sesi tamamen kapatır (sessiz) veya sessiz modu kaldırır."))
    A.append(Action(
        "mic_mute", N_("Microphone"), N_("Mutes or unmutes the microphone."),
        [Bool("mute", N_("true: mute, false: unmute"), prompt="true: mikrofonu kapat, false: mikrofonu aç")], SAFE,
        lambda p, c: _("The microphone will be muted.") if p["mute"] else _("The microphone will be unmuted."),
        lambda p, c: _("The microphone was muted.") if p["mute"] else _("The microphone was unmuted."),
        plan=lambda p, c, r: [_volume_step(c, "mute", p["mute"], flow="capture")],
        mechanism=N_("Core Audio IAudioEndpointVolume::SetMute of the default recording device (eCapture)"),
        verified=N_("run here on Windows 11 25H2, setting the mute state that was already set"),
        **_audio_undo("capture"), prompt="Mikrofonu sessize alır veya yeniden açar."))
    bright = N_("WMI through Windows PowerShell: WmiMonitorBrightness (read) and "
                "WmiMonitorBrightnessMethods.WmiSetBrightness (internal laptop screens only)")
    bright_ok = N_("run here on a laptop (Windows 11 25H2), setting the brightness that was already set; external "
                   "monitors are not supported")
    A.append(Action(
        "brightness_set", N_("Brightness"), N_("Sets the screen brightness to the given percentage."),
        [Int("level", N_("percent, 1-100"), 1, 100)], SAFE,
        N_("The screen brightness will be set to {level}%."), N_("The screen brightness was set to {level}%."),
        plan=_brightness_set_plan, before=_brightness_before, revert=_brightness_revert,
        mechanism=bright, verified=bright_ok, prompt="Ekran parlaklığını verilen yüzdeye ayarlar."))
    A.append(Action(
        "brightness_up", N_("Brightness up"), N_("Makes the screen a little brighter."),
        [Int("step", N_("how many points, default 10"), 1, 100, default=10)], SAFE,
        N_("The screen brightness will be raised by {step}%."), N_("The screen brightness was raised."),
        plan=_brightness_change(+1), before=_brightness_before, revert=_brightness_revert,
        mechanism=bright, verified=bright_ok, prompt="Ekranı biraz aydınlatır."))
    A.append(Action(
        "brightness_down", N_("Brightness down"), N_("Makes the screen a little darker."),
        [Int("step", N_("how many points, default 10"), 1, 100, default=10)], SAFE,
        N_("The screen brightness will be lowered by {step}%."), N_("The screen brightness was lowered."),
        plan=_brightness_change(-1), before=_brightness_before, revert=_brightness_revert,
        mechanism=bright, verified=bright_ok, prompt="Ekranı biraz karartır."))
    A.append(Action(
        "screen_lock", N_("Lock screen"), N_("Locks the screen."), [], SAFE,
        N_("The screen will be locked."), N_("The screen was locked."),
        plan=_lock_plan, mechanism=N_("LockWorkStation (user32)"),
        verified=N_("documented; not run (it would lock the screen)"),
        prompt="Ekranı kilitler."))
    A.append(Action(
        "media_control", N_("Media"),
        N_("Controls the media player that is playing: play, pause, next or previous track."),
        [Choice("op", N_("what to do"),
                [("play", N_("play")), ("pause", N_("pause")), ("toggle", N_("play/pause")),
                 ("next", N_("next track")), ("previous", N_("previous track"))],
                prompt="ne yapılacak",
                prompt_labels={"play": "çal / devam", "pause": "duraklat / durdur", "toggle": "çal-duraklat",
                               "next": "sonraki parça", "previous": "önceki parça"})],
        SAFE, lambda p, c: _(desktop._MEDIA_TEXTS[p["op"]][0]), lambda p, c: _(desktop._MEDIA_TEXTS[p["op"]][1]),
        plan=_media_plan,
        mechanism=N_("play / pause: the current media session (Windows.Media.Control "
                     "GlobalSystemMediaTransportControlsSessionManager, through Windows PowerShell) TryPlayAsync / "
                     "TryPauseAsync, so playing and pausing are told apart; play/pause, next, previous: SendInput of "
                     "the media keys (VK_MEDIA_PLAY_PAUSE, VK_MEDIA_NEXT_TRACK, VK_MEDIA_PREV_TRACK)"),
        verified=N_("the media session was read here (Windows 11 25H2); no media command or key was sent"),
        prompt="Çalan müziği/videoyu denetler: çal, duraklat, sonraki veya önceki parça."))
    A.append(Action(
        "app_open", N_("Open application"), N_("Starts an installed application (one of the listed names)."),
        [Dynamic("app", N_("installed application name, from the list"), _app_options, what="application")],
        SAFE, N_("'{app}' will be opened."), N_("'{app}' was started."),
        plan=_app_plan,
        mechanism=N_("ShellExecuteW of shell:AppsFolder\\<AppID> (the Start menu's entry, Store apps included); "
                     "the list comes from Get-StartApps (Windows PowerShell), cached until the Start menu changes"),
        verified=N_("the list and the shell:AppsFolder names were read here (Windows 11 25H2); nothing was opened"),
        prompt="Kurulu bir uygulamayı başlatır (listedeki adlardan biri)."))
    A.append(Action(
        "app_close", N_("Close application"), N_("Closes a running application (unsaved work may be lost)."),
        [Dynamic("app", N_("installed application name, from the list"), _app_options, what="application")],
        CONFIRM, _close_preview, N_("'{app}' was asked to close."),
        plan=_close_plan,
        mechanism=N_("PostMessageW(WM_CLOSE) to the visible top-level windows of the application's program (the "
                     "program of its Start-menu entry or shortcut; only your own processes): the same as its close "
                     "button. Store apps and the Windows shell are refused"),
        verified=N_("the process and window lookup was run here; no window was closed"),
        prompt="Açık bir uygulamayı kapatır (listedeki adlardan biri)."))
    A.append(Action(
        "folder_open", N_("Open folder"),
        N_("Opens a known folder (Desktop, Documents, Downloads, the home folder, the Recycle Bin...) in File "
           "Explorer."),
        [_folder_param("folder", N_("folder"), extra=[("home", HOME_LABEL), ("trash", TRASH_LABEL)])], SAFE,
        N_("The folder '{folder}' will be opened."), N_("The folder '{folder}' was opened."),
        plan=_folder_plan,
        mechanism=N_("ShellExecuteW \"open\" of the known folder (SHGetKnownFolderPath; the Recycle Bin: "
                     "shell:RecycleBinFolder)"),
        verified=N_("the folder paths were read here; nothing was opened"), veto=_path_veto,
        # "Dosya Gezgini'nde" and the Recycle Bin's name alone made the model answer "none" for
        # "çöp kutusunu aç" / "geri dönüşüm kutusunu aç" (measured; the GNOME wording picks it).
        prompt="Bilinen bir klasörü (Masaüstü, Belgeler, İndirilenler, ev klasörü, çöp kutusu / Geri Dönüşüm "
               "Kutusu...) dosya yöneticisinde açar."))
    A.append(Action(
        "settings_open", N_("Open Settings"), N_("Opens a page of the Settings application."),
        [Choice("panel", N_("which page"), [(k, v[1]) for k, v in SETTINGS.items()],
                prompt="hangi sayfa", prompt_labels={k: v[2] for k, v in SETTINGS.items()})],
        SAFE, N_("Settings will open at '{panel}'."), N_("Settings was opened at '{panel}'."),
        plan=_settings_plan,
        mechanism=N_("ShellExecuteW of an ms-settings: page (the pages Microsoft documents for Windows 11)"),
        verified=N_("page names from Microsoft's ms-settings: list; not opened here"),
        prompt="Ayarlar uygulamasında bir sayfa açar ('... ayarlarını aç', 'open the ... settings')."))
    A.append(Action(
        "url_open", N_("Open web page"), N_("Opens a web address in the default browser."),
        [Url("url", N_("web address, e.g. github.com"), prompt="web adresi")], SAFE,
        N_("{url} will be opened in the browser."), N_("{url} was opened in the browser."),
        plan=lambda p, c, r: [_open_step(c, p["url"])],
        mechanism=N_("ShellExecuteW \"open\" of the http(s) address (the default browser); only http and https, a "
                     "real host name, no user:password@ part"),
        verified=N_("address checks tested here; nothing was opened"),
        prompt="Bir web adresini varsayılan tarayıcıda açar."))
    A.append(Action(
        "web_search", N_("Web search"), N_("Searches the web in the default browser."),
        [Text("query", N_("what to search for"), max_len=200, prompt="aranacak şey")], SAFE,
        lambda p, c: _("The web will be searched for “{query}”.", query=p["query"]),
        lambda p, c: _("Searched the web for “{query}”.", query=p["query"]),
        plan=lambda p, c, r: [_open_step(c, _search_address(p, c))],
        mechanism=N_("ShellExecuteW \"open\" of the search address with the query URL-encoded (setting search_url; "
                     "default DuckDuckGo)"),
        verified=N_("address building tested here; nothing was opened"),
        prompt="Web'de arama yapar (varsayılan tarayıcıda)."))
    for action_id, title, op, desc, prompt in (
            ("files_move", N_("Move files"), "move",
             N_("Moves the files of a given type from one folder to another."),
             "Bir klasördeki belirli türdeki dosyaları başka bir klasöre taşır."),
            ("files_copy", N_("Copy files"), "copy",
             N_("Copies the files of a given type from one folder to another."),
             "Bir klasördeki belirli türdeki dosyaları başka bir klasöre kopyalar.")):
        A.append(Action(
            action_id, title, desc,
            [_folder_param("source", N_("source folder")), _folder_param("dest", N_("destination folder")),
             Extension("ext", N_("file extension (e.g. pdf, jpg) or group: images, videos, audio, documents, "
                                 "archives"))],
            CONFIRM, _transfer_preview(op), desktop._transfer_done(op),
            plan=_transfer_plan(op), check=desktop._check_transfer, by_type=True, veto=_path_veto,
            after=desktop._move_after if op == "move" else desktop._copy_after,
            revert=desktop._move_revert if op == "move" else _copy_revert,
            mechanism=N_("Python inside nlsh: link+unlink / copy with exclusive create; skipped when the target "
                         "exists, never overwritten; hidden and system files (desktop.ini) are left alone"),
            verified=N_("tested here with real files in a temporary folder tree (Windows 11 and Linux)"),
            prompt=prompt))
    A.append(Action(
        "files_trash", N_("Move to the Recycle Bin"),
        N_("Moves the files of a given type from a folder to the Recycle Bin."),
        [_folder_param("source", N_("folder")),
         Extension("ext", N_("file extension (e.g. tmp, log) or group: images, videos, audio, documents, "
                             "archives"))],
        CONFIRM, _trash_preview, lambda p, c: _("The files were moved to the Recycle Bin."),
        plan=_trash_plan, by_type=True, after=_trash_after, revert=_trash_revert, veto=_path_veto,
        mechanism=N_("SHFileOperationW(FO_DELETE, FOF_ALLOWUNDO | FOF_NOCONFIRMATION | FOF_SILENT | FOF_NOERRORUI | "
                     "FOF_WANTNUKEWARNING): restorable; Windows asks before deleting a file that cannot be recycled. "
                     "Undo moves it back from <drive>:\\$Recycle.Bin\\<your SID> ($R/$I files), never over another file"),
        verified=N_("run here on uniquely named temporary files: recycled, found in the Recycle Bin, restored"),
        prompt="Bir klasördeki belirli türdeki dosyaları Geri Dönüşüm Kutusuna (çöp kutusu) atar."))
    A.append(Action(
        "trash_empty", N_("Empty the Recycle Bin"),
        N_("Empties the Recycle Bin: the files in it are deleted permanently."), [],
        CONFIRM, _trash_empty_preview, N_("The Recycle Bin was emptied."),
        plan=_trash_empty_plan,
        mechanism=N_("SHEmptyRecycleBinW without confirmation, progress window or sound; the preview counts the "
                     "items with SHQueryRecycleBinW"),
        verified=N_("the count was read here; the Recycle Bin was never emptied"),
        prompt="Geri Dönüşüm Kutusunu (çöp kutusu) boşaltır, içindekileri kalıcı olarak siler "
               "(açmak: folder_open)."))
    A.append(Action(
        "power_profile_set", N_("Power mode"),
        N_("Switches the Windows power mode: best power efficiency, balanced or best performance."),
        [Choice("profile", N_("power mode"),
                [("power-saver", N_("best power efficiency")), ("balanced", N_("balanced")),
                 ("performance", N_("best performance"))],
                prompt="güç modu",
                prompt_labels={"power-saver": "en iyi güç verimliliği (güç tasarrufu)", "balanced": "dengeli",
                               "performance": "en iyi performans"})],
        SAFE, N_("The power mode will be set to {profile}."), N_("The power mode was set to {profile}."),
        plan=_profile_plan, before=_profile_before, revert=_profile_revert,
        mechanism=N_("PowerSetUserConfiguredACPowerMode and PowerSetUserConfiguredDCPowerMode (powrprof, documented "
                     "for Windows 11): the Settings 'Power mode' for plugged in and on battery; not power plans"),
        verified=N_("run here on Windows 11 25H2, setting the modes that were already set"),
        prompt="Windows güç modunu değiştirir: en iyi güç verimliliği (güç tasarrufu), dengeli veya en iyi performans."))
    A.append(Action(
        "keep_awake", N_("Keep awake"),
        N_("Keeps the computer awake (no screen blanking, no automatic suspend), or ends that."),
        [Bool("on", N_("true: stay awake, false: back to normal"), prompt="true: uyanık tut, false: normale dön"),
         Int("minutes", N_("for how many minutes (0: until turned off)"), 0, 1440, default=0)],
        SAFE, desktop._awake_preview,
        lambda p, c: _("Keep-awake is on.") if p["on"] else _("Keep-awake is off."),
        plan=_awake_plan, before=_awake_before, revert=_awake_revert,
        mechanism=N_("a small background process (pythonw -m nlsh.winawake) holding SetThreadExecutionState("
                     "ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED), ending after N minutes; off: its "
                     "named event is set (the process is identified by PID and start time first)"),
        verified=N_("run here for a few seconds and turned off again"),
        prompt="Bilgisayarı uyanık tutar (ekran kararmaz, uykuya geçmez) veya bunu kapatır."))
    A.append(Action(
        "suspend", N_("Suspend"), N_("Puts the computer to sleep (suspend)."), [], CONFIRM,
        N_("The computer will go to sleep."), N_("Going to sleep."),
        plan=_suspend_plan,
        mechanism=N_("SetSuspendState(FALSE, FALSE, FALSE) (powrprof) after enabling SeShutdownPrivilege; on a "
                     "Modern Standby (S0 low power idle) computer there is no S3 sleep, and what Windows does then is "
                     "not documented"),
        verified=N_("documented; not run"),
        prompt="Bilgisayarı uyku (askıya alma) moduna geçirir."))
    A.append(Action(
        "reboot", N_("Restart"), N_("Restarts the computer."), [], CONFIRM,
        N_("The computer will restart; unsaved work may be lost."), N_("Restarting."),
        plan=_shutdown("/r", "/t", "0"),
        mechanism=N_("shutdown.exe /r /t 0 (System32)"), verified=N_("documented, not run"),
        prompt="Bilgisayarı yeniden başlatır."))
    A.append(Action(
        "poweroff", N_("Power off"), N_("Shuts the computer down."), [], CONFIRM,
        N_("The computer will shut down; unsaved work may be lost."), N_("Shutting down."),
        plan=_shutdown("/s", "/t", "0"),
        mechanism=N_("shutdown.exe /s /t 0 (System32)"), verified=N_("documented, not run"),
        prompt="Bilgisayarı kapatır."))
    return A


def build_registry(plugin_dirs=None):
    """The Windows actions + reminders and system information (nlsh/winreminders.py,
    nlsh/winsysinfo.py) + the user-defined actions in `plugin_dirs` (nlsh/plugins.py, with the
    Windows rules for programs and file permissions)."""
    from . import winreminders, winsysinfo
    actions = build_actions() + winreminders.build_actions() + winsysinfo.build_actions()
    for action in actions:      # typed in a shell, these may be meant as shell work (act.TERMINAL_MODE)
        if action.id in desktop.TERMINAL_RULES:
            action.terminal_rule = desktop.TERMINAL_RULES[action.id]
    extra = None
    if plugin_dirs:
        from . import plugins as plugins_mod
        extra = plugins_mod.Loader(plugin_dirs, make_folder_param=_folder_param).load
    registry = Registry(actions, extra=extra, platform=PLATFORM)
    registry.folders = PROMPT_FOLDERS
    registry.chain_examples = CHAIN_EXAMPLES
    return registry


__all__ = ["SystemContext", "build_registry", "PLATFORM", "SETTINGS", "start_app_options", "lnk_target",
           "parse_recycle_info", "find_in_recycle_bin"]
