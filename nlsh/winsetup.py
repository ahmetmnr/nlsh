"""Per-user installation on Windows (0.7.0), without administrator rights.

windows\\install.ps1 and windows\\uninstall.ps1 only find a Python >= 3.11 and run

    python -X utf8 -P -m nlsh.winsetup install   [--yes] [--no-profile] [--no-path] [--no-setup]
                                                 [--install-dir DIR] [--bin-dir DIR]
    python -X utf8 -P -m nlsh.winsetup uninstall [--yes] [--purge] [--install-dir DIR] [--bin-dir DIR]

with PYTHONPATH set (for that process only) to the source tree, so every message comes from the
catalogue. What is written where (DIR = %LOCALAPPDATA%\\Programs\\nlsh by default):

  DIR\\app\\               the program (nlsh, bin, shell, windows, examples, docs, config.example.toml,
                           README*.md), copied by Python (no __pycache__, no Mark of the Web) into a
                           staging folder that replaces the old one (in place when a running nlsh
                           process holds the folder)
  DIR\\app\\nlsh-python.txt  first line: the python.exe nlsh runs with (UTF-8 with BOM; pythonw.exe is
                           next to it). shell\\nlsh.ps1 reads it.
  DIR\\bin\\nlsh.cmd, ai.cmd the launchers ("rem nlsh launcher"); ai.cmd only when no other program
                           called `ai` is on PATH. DIR\\bin goes on the user PATH (HKCU\\Environment
                           Path, the value's type kept, no duplicates; WM_SETTINGCHANGE "Environment")
  DIR\\install.json         what was done (paths, profiles), for uninstall
  %APPDATA%\\nlsh\\config.toml  from config.example.toml, only when missing
  PowerShell profiles      after a question per installed PowerShell (5.1, 7): a marked block in its
                           $PROFILE.CurrentUserCurrentHost that dot-sources app\\shell\\nlsh.ps1; the
                           execution policy is checked (a change only after a question)
  %LOCALAPPDATA%\\nlsh\\state\\profile-blocks.json  the profiles whose last line got a line break
                           from us, so that removing the block gives the file back byte for byte

The PATH entry is the absolute folder (no %LOCALAPPDATA%: the user environment is expanded in an
order that does not guarantee it). Uninstall removes all of that (the profile blocks exactly; the
rest of each file byte for byte), the Start-menu shortcut, the pending reminder tasks (after a
question), a running keep-awake helper, the cache and shell\\nlsh.ps1's runtime files
(%LOCALAPPDATA%\\nlsh\\run); the configuration and the state stay unless --purge, and the voice
engine (%LOCALAPPDATA%\\nlsh-voice) only goes with --purge after its own question.

Test redirections (environment): LOCALAPPDATA / APPDATA (every default location), NLSH_USER_ENV_FILE
(a JSON file instead of HKCU\\Environment; no broadcast), NLSH_PROFILE_DESKTOP / NLSH_PROFILE_CORE
(the PowerShells that exist and their profile files; no PowerShell is started), NLSH_EXECUTION_POLICY
("Scope=Policy,..."; read from there, never changed for real), NLSH_SCHTASKS_FAKE (a JSON list of
task names instead of the Task Scheduler), NLSH_START_MENU_DIR (nlsh/winshortcut.py).
"""

import base64
import json
import os
import re
import secrets
import shutil
import subprocess
import sys
import time

from . import __version__, i18n
from .i18n import _, _n
from .ui import BOLD, DIM, GREEN, RED, YELLOW, paint, say

MARK_BEGIN = "# >>> nlsh >>>"            # markers, not text: uninstall and `nlsh setup` look for them
MARK_END = "# <<< nlsh <<<"
# Kept ASCII and untranslated (like the markers): a profile may be read in any code page.
BLOCK_COMMENT = ("# nlsh PowerShell integration (added by nlsh; to remove it: nlsh setup --undo, "
                 "or windows\\uninstall.ps1).")
PYTHON_FILE = "nlsh-python.txt"
MANIFEST = "install.json"
LAUNCHER_MARK = "nlsh launcher"
COPY_DIRS = ("nlsh", "bin", "shell", "windows", "examples", "docs")
COPY_FILES = ("config.example.toml", "README.md", "README.tr.md")
DESKTOP, CORE = "Desktop", "Core"
GPO_SCOPES = ("MachinePolicy", "UserPolicy")
SCOPES = ("MachinePolicy", "UserPolicy", "Process", "CurrentUser", "LocalMachine")
BLOCKING = ("Restricted", "AllSigned")
REG_SZ, REG_EXPAND_SZ = 1, 2
CREATE_NO_WINDOW = 0x08000000 if sys.platform == "win32" else 0
BOM_UTF8, BOM_UTF16_LE, BOM_UTF16_BE = b"\xef\xbb\xbf", b"\xff\xfe", b"\xfe\xff"
TASK_RE = re.compile(r"^\\?nlsh-reminder-([0-9a-f]{12})\Z")
PYTHON_DOWNLOAD = "https://www.python.org/downloads/windows/"


class SetupError(Exception):
    """User-facing (in the user's language)."""


def package_root():
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _same(a, b):
    return os.path.normcase(os.path.normpath(os.path.abspath(a))) == os.path.normcase(os.path.normpath(
        os.path.abspath(b)))


def _norm(path):
    """A PATH element for comparing (Windows rules on any OS: case and / do not matter)."""
    import ntpath
    return ntpath.normcase(ntpath.normpath(path.strip().strip('"'))).rstrip("\\/") if path and path.strip() else ""


def _expand(text, environ):
    """%NAME% -> its value (case-insensitive; unknown names stay as they are)."""
    upper = {k.upper(): v for k, v in environ.items()}
    return re.sub(r"%([^%]+)%", lambda m: upper.get(m.group(1).upper(), m.group(0)), text or "")


# --- where -------------------------------------------------------------------------------------------

class Locations:
    def __init__(self, environ=None, install_dir=None, bin_dir=None):
        env = os.environ if environ is None else environ
        self.env = env
        self.home = env.get("USERPROFILE") or os.path.expanduser("~")
        self.local = env.get("LOCALAPPDATA") or os.path.join(self.home, "AppData", "Local")
        self.roaming = env.get("APPDATA") or os.path.join(self.home, "AppData", "Roaming")
        self.base = os.path.abspath(install_dir) if install_dir else os.path.join(self.local, "Programs", "nlsh")
        self.app = os.path.join(self.base, "app")
        self.bin = os.path.abspath(bin_dir) if bin_dir else os.path.join(self.base, "bin")
        self.manifest = os.path.join(self.base, MANIFEST)
        self.data = os.path.join(self.local, "nlsh")                  # state and cache
        self.cache = os.path.join(self.data, "cache")
        self.config_dir = os.path.join(self.roaming, "nlsh")

    def shell_file(self):
        return os.path.join(self.app, "shell", "nlsh.ps1")


def installed_here(root=None, environ=None):
    """Is this nlsh (package_root) the per-user installation's app folder?"""
    return _same(root or package_root(), Locations(environ).app)


def read_manifest(loc):
    try:
        with open(loc.manifest, encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def recorded_python(root):
    """The python.exe recorded in <root>\\nlsh-python.txt, or None."""
    try:
        with open(os.path.join(root, PYTHON_FILE), encoding="utf-8-sig") as fh:
            line = fh.readline().strip()
    except OSError:
        return None
    return line or None


# --- the user environment (HKCU\Environment) ----------------------------------------------------------

class RegistryEnv:
    """HKCU\\Environment through winreg; broadcast() tells running programs (Explorer) about a change."""
    fake = False

    def get(self, name):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment") as key:
                value, kind = winreg.QueryValueEx(key, name)
        except OSError:
            return None, None
        return (value if isinstance(value, str) else None), kind

    def set(self, name, value, kind):
        import winreg
        with winreg.CreateKeyEx(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
            winreg.SetValueEx(key, name, 0, kind, value)

    def delete(self, name):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, "Environment", 0, winreg.KEY_SET_VALUE) as key:
                winreg.DeleteValue(key, name)
        except OSError:
            pass

    def machine_path(self):
        import winreg
        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                                r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment") as key:
                return winreg.QueryValueEx(key, "Path")[0] or ""
        except OSError:
            return ""

    def broadcast(self):
        from .winapi import WinAPI
        try:
            return WinAPI().broadcast_setting_change("Environment")
        except OSError:
            return False


class FileEnv:
    """A JSON file standing in for HKCU\\Environment: {"Path": {"value": "...", "type": 2}, ...};
    "_machine_path" is the system PATH. Nothing is broadcast."""
    fake = True

    def __init__(self, path):
        self.path = path

    def _load(self):
        try:
            with open(self.path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return {}
        return data if isinstance(data, dict) else {}

    def _save(self, data):
        with open(self.path, "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False, indent=1)

    def get(self, name):
        entry = self._load().get(name)
        if not isinstance(entry, dict):
            return None, None
        return entry.get("value"), entry.get("type", REG_EXPAND_SZ)

    def set(self, name, value, kind):
        data = self._load()
        data[name] = {"value": value, "type": kind}
        self._save(data)

    def delete(self, name):
        data = self._load()
        data.pop(name, None)
        self._save(data)

    def machine_path(self):
        return str(self._load().get("_machine_path") or "")

    def broadcast(self):
        return True


def user_env(environ=None):
    env = os.environ if environ is None else environ
    return FileEnv(env["NLSH_USER_ENV_FILE"]) if env.get("NLSH_USER_ENV_FILE") else RegistryEnv()


def path_add(value, entry, environ):
    """(new value, changed): `entry` appended to a PATH value unless it is already there."""
    wanted = _norm(entry)
    for part in (value or "").split(";"):
        if _norm(_expand(part, environ)) == wanted:
            return value, False
    if not value:
        return entry, True
    # "A;B;" becomes "A;B;entry;", so that taking the entry out again gives back "A;B;" exactly
    return (value + entry + ";" if value.endswith(";") else value + ";" + entry), True


def path_remove(value, entry, environ):
    """(new value, changed): every element that is `entry` removed, the others kept as they were."""
    wanted = _norm(entry)
    parts = (value or "").split(";")
    keep = [p for p in parts if not (p.strip() and _norm(_expand(p, environ)) == wanted)]
    if len(keep) == len(parts):
        return value, False
    return ";".join(keep), True


def path_dirs(environ, store=None):
    """The directories a new program finds programs in: this process's PATH, then the user and
    system PATH values (expanded), without duplicates."""
    dirs, seen = [], set()
    raw = [environ.get("PATH") or ""]
    if store is not None:
        raw.append(_expand(store.get("Path")[0] or "", environ))
        raw.append(_expand(store.machine_path(), environ))
    for value in raw:
        for part in value.split(";"):
            key = _norm(part)
            if key and key not in seen:
                seen.add(key)
                dirs.append(part.strip().strip('"'))
    return dirs


def is_nlsh_launcher(path):
    try:
        with open(path, "rb") as fh:
            return LAUNCHER_MARK.encode("ascii") in fh.read(1024)
    except OSError:
        return False


def other_program(name, environ, store=None, skip=()):
    """The first `name` (ai.exe, ai.cmd, ai.ps1 ...) on PATH that is not an nlsh launcher, or None."""
    exts = [e for e in (environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD").split(";") if e] + [".PS1"]
    skipped = {_norm(s) for s in skip}
    for folder in path_dirs(environ, store):
        if _norm(folder) in skipped:
            continue
        for ext in exts:
            path = os.path.join(folder, name + ext.lower())
            if os.path.isfile(path) and not is_nlsh_launcher(path):
                return path
    return None


# --- copying the program --------------------------------------------------------------------------------

def has_motw(path):
    """Does the file carry a Mark of the Web (an NTFS Zone.Identifier stream)?"""
    if sys.platform != "win32":
        return False
    return os.path.exists(path + ":Zone.Identifier")


def _copy_file(src, dst):
    """The data only (no alternate data streams, so no Zone.Identifier): shutil.copy2 uses CopyFile2 on
    Python 3.12+, which copies them."""
    with open(src, "rb") as fin, open(dst, "wb") as fout:
        shutil.copyfileobj(fin, fout, 1 << 20)
    st = os.stat(src)
    os.utime(dst, ns=(st.st_atime_ns, st.st_mtime_ns))
    if has_motw(dst):                    # never expected; belt and braces
        try:
            os.remove(dst + ":Zone.Identifier")
        except OSError:
            pass


def program_files(src):
    """[(relative path, absolute source path)] of what goes into the app folder."""
    out = []
    for name in COPY_DIRS:
        top = os.path.join(src, name)
        for dirpath, dirnames, filenames in os.walk(top):
            dirnames[:] = sorted(d for d in dirnames if d != "__pycache__" and not d.startswith("."))
            for fname in sorted(filenames):
                if fname.endswith((".pyc", ".pyo")):
                    continue
                path = os.path.join(dirpath, fname)
                out.append((os.path.relpath(path, src), path))
    for name in COPY_FILES:
        path = os.path.join(src, name)
        if os.path.isfile(path):
            out.append((name, path))
    return out


def copy_program(src, dest):
    """Copies the program into `dest` (a new folder). Returns (files, files with a Mark of the Web)."""
    files, marked = 0, 0
    for rel, path in program_files(src):
        target = os.path.join(dest, rel)
        os.makedirs(os.path.dirname(target), exist_ok=True)
        if has_motw(path):
            marked += 1
        _copy_file(path, target)
        files += 1
    return files, marked


def _rmtree(path, failures=None):
    def onerror(func, p, exc_info):
        try:
            os.chmod(p, 0o700)
            func(p)
        except OSError as exc:
            if failures is not None:
                failures.append((p, exc))
    if os.path.isdir(path):
        shutil.rmtree(path, onerror=onerror)
    return not os.path.exists(path)


def _sync_in_place(staging, app):
    """Makes `app` hold exactly what `staging` holds, file by file (a running process keeps the folder
    itself from being renamed, not the files in it)."""
    wanted = set()
    for dirpath, _dirs, files in os.walk(staging):
        for fname in files:
            wanted.add(os.path.normcase(os.path.relpath(os.path.join(dirpath, fname), staging)))
    for dirpath, dirnames, files in os.walk(app, topdown=False):
        for fname in files:
            rel = os.path.normcase(os.path.relpath(os.path.join(dirpath, fname), app))
            if rel not in wanted:
                try:
                    os.remove(os.path.join(dirpath, fname))
                except OSError:
                    pass
        for d in dirnames:
            try:
                os.rmdir(os.path.join(dirpath, d))          # only empty ones
            except OSError:
                pass
    for dirpath, _dirs, files in os.walk(staging):
        for fname in files:
            src = os.path.join(dirpath, fname)
            dst = os.path.join(app, os.path.relpath(src, staging))
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            os.replace(src, dst)


def install_program(src, loc):
    """Copies the program into loc.app through a staging folder. Returns (files, marked, in_place)."""
    os.makedirs(loc.base, exist_ok=True)
    for name in os.listdir(loc.base):             # leftovers of an interrupted run
        if name.startswith((".app-new-", ".app-old-")):
            _rmtree(os.path.join(loc.base, name))
    token = secrets.token_hex(4)
    staging = os.path.join(loc.base, ".app-new-" + token)
    os.makedirs(staging)
    try:
        files, marked = copy_program(src, staging)
        in_place = False
        if os.path.isdir(loc.app):
            old = os.path.join(loc.base, ".app-old-" + token)
            try:
                os.rename(loc.app, old)
            except OSError:
                _sync_in_place(staging, loc.app)
                in_place = True
            else:
                os.rename(staging, loc.app)
                _rmtree(old)
        else:
            os.rename(staging, loc.app)
    finally:
        _rmtree(staging)
    return files, marked, in_place


# --- launchers ---------------------------------------------------------------------------------------------

def _cmd_path(path, environ):
    """A path for a .cmd file: %LOCALAPPDATA% and friends where they fit (keeps the file ASCII), % doubled."""
    for var in ("LOCALAPPDATA", "APPDATA", "USERPROFILE", "ProgramFiles", "SystemRoot"):
        base = environ.get(var) or environ.get(var.upper())
        if base and path.lower().startswith(base.rstrip("\\").lower() + "\\"):
            return f"%{var}%" + path[len(base.rstrip("\\")):].replace("%", "%%")
    return path.replace("%", "%%")


def launcher_text(python, script, environ):
    return "\r\n".join([
        "@echo off",
        f"rem {LAUNCHER_MARK} (written by the nlsh {__version__} installer; windows\\uninstall.ps1 removes it)",
        f'"{_cmd_path(python, environ)}" -X utf8 "{_cmd_path(script, environ)}" %*',
        "exit /b %ERRORLEVEL%",
        ""])


def _write_launcher(path, text):
    try:
        data = text.encode("ascii")
    except UnicodeEncodeError:
        import locale
        data = text.encode("oem" if sys.platform == "win32" else locale.getpreferredencoding(False), "strict")
    with open(path, "wb") as fh:
        fh.write(data)


# --- PowerShell hosts and profiles -------------------------------------------------------------------------

class Host:
    """One installed PowerShell: Windows PowerShell 5.1 ("Desktop") or PowerShell 7 ("Core")."""

    def __init__(self, edition, exe=None, profile=None, policies=None, effective=None, psreadline=None,
                 version=None, fake=False):
        self.edition, self.exe, self.profile = edition, exe, profile
        self.policies = policies or {}
        self.effective = effective
        self.psreadline = psreadline
        self.version = version
        self.fake = fake

    @property
    def label(self):
        return "Windows PowerShell 5.1" if self.edition == DESKTOP else "PowerShell 7"

    def __repr__(self):
        return f"Host({self.edition}, {self.profile!r}, {self.effective})"


def windows_powershell(environ):
    from .winapi import POWERSHELL, system_tool
    path = system_tool(POWERSHELL, environ)
    return path if os.path.isfile(path) else None


def powershell_7(environ):
    found = shutil.which("pwsh.exe", path=environ.get("PATH") or None)
    if found:
        return found
    for var in ("ProgramFiles", "ProgramW6432"):
        base = environ.get(var)
        for sub in ("7", "7-preview"):
            path = os.path.join(base or "", "PowerShell", sub, "pwsh.exe")
            if base and os.path.isfile(path):
                return path
    return None


_PROBE = r"""$ErrorActionPreference = 'SilentlyContinue'
$o = [ordered]@{}
$o.profile = [string]$PROFILE.CurrentUserCurrentHost
$o.edition = [string]$PSVersionTable.PSEdition
$o.version = [string]$PSVersionTable.PSVersion
$p = [ordered]@{}
foreach ($e in @(Get-ExecutionPolicy -List)) { $p[[string]$e.Scope] = [string]$e.ExecutionPolicy }
$o.policies = $p
$o.effective = [string](Get-ExecutionPolicy)
if (READLINE) {
    $m = Get-Module -ListAvailable -Name PSReadLine | Sort-Object Version -Descending | Select-Object -First 1
    if ($m) { $o.psreadline = [string]$m.Version }
}
[Console]::Out.Write([Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes((ConvertTo-Json -Compress -InputObject $o))))
"""


def _child_env(environ):
    """No inherited `-ExecutionPolicy Bypass` (PSExecutionPolicyPreference): a new terminal does not have it."""
    return {k: v for k, v in environ.items() if k.upper() != "PSEXECUTIONPOLICYPREFERENCE"}


def _encoded(script):
    return base64.b64encode(script.encode("utf-16-le")).decode("ascii")


def probe_host(host, environ, readline=False, timeout=30):
    """Fills in host.profile, .policies, .effective (and .psreadline) by asking that PowerShell. False when
    it could not be asked."""
    if host.fake or not host.exe:
        return bool(host.fake)
    script = _PROBE.replace("READLINE", "$true" if readline else "$false")
    try:
        proc = subprocess.run([host.exe, "-NoLogo", "-NoProfile", "-NonInteractive", "-EncodedCommand",
                               _encoded(script)], stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                              env=_child_env(environ), creationflags=CREATE_NO_WINDOW)
        data = json.loads(base64.b64decode(proc.stdout.strip() or b"e30=").decode("utf-8"))
    except (OSError, ValueError, subprocess.SubprocessError):
        return False
    if not isinstance(data, dict):
        return False
    host.profile = data.get("profile") or host.profile
    policies = data.get("policies") if isinstance(data.get("policies"), dict) else {}
    host.policies = {str(k): str(v) for k, v in policies.items()}
    host.effective = str(data.get("effective") or "") or None
    host.version = str(data.get("version") or "") or None
    if data.get("psreadline"):
        host.psreadline = str(data["psreadline"])
    return bool(host.profile)


def _fake_policies(text):
    pol = {scope: "Undefined" for scope in SCOPES}
    for item in re.split(r"[,;]", text or ""):
        if "=" in item:
            scope, value = (x.strip() for x in item.split("=", 1))
            pol[scope] = value
    return pol


def _effective(policies, edition):
    for scope in ("MachinePolicy", "UserPolicy", "CurrentUser", "LocalMachine"):
        value = policies.get(scope) or "Undefined"
        if value != "Undefined":
            return value
    return "Restricted" if edition == DESKTOP else "RemoteSigned"     # the defaults on Windows 10/11 clients


def find_hosts(environ=None, probe=True, readline=False):
    """The installed PowerShells, Windows PowerShell 5.1 first. probe: ask each one for its profile path
    and execution policy (one short child process each)."""
    env = os.environ if environ is None else environ
    if env.get("NLSH_PROFILE_DESKTOP") or env.get("NLSH_PROFILE_CORE"):
        hosts = []
        for edition, var in ((DESKTOP, "NLSH_PROFILE_DESKTOP"), (CORE, "NLSH_PROFILE_CORE")):
            if env.get(var):
                pol = _fake_policies(env.get("NLSH_EXECUTION_POLICY", "CurrentUser=RemoteSigned"))
                hosts.append(Host(edition, None, env[var], pol, _effective(pol, edition), fake=True))
        return hosts
    hosts = []
    for edition, exe in ((DESKTOP, windows_powershell(env)), (CORE, powershell_7(env))):
        if exe:
            host = Host(edition, exe)
            if probe:
                probe_host(host, env, readline=readline)
            hosts.append(host)
    return hosts


def policy_verdict(host):
    """("ok" | "blocked" | "gpo" | "unknown", the policy, the scope that sets it or None)."""
    for scope in GPO_SCOPES:
        value = host.policies.get(scope) or "Undefined"
        if value != "Undefined":
            return ("gpo" if value in BLOCKING else "ok"), value, scope
    effective = host.effective
    if not effective:
        return "unknown", None, None
    if effective == "Undefined":
        effective = _effective(host.policies, host.edition)
    return ("blocked" if effective in BLOCKING else "ok"), effective, None


def set_policy(host, environ):
    """Set-ExecutionPolicy -Scope CurrentUser RemoteSigned in that PowerShell (no administrator rights).
    Returns None on success, else an error text."""
    if host.fake:
        if environ.get("NLSH_EXECUTION_POLICY_LOG"):
            with open(environ["NLSH_EXECUTION_POLICY_LOG"], "a", encoding="utf-8") as fh:
                fh.write(f"{host.edition} CurrentUser RemoteSigned\n")
        host.policies["CurrentUser"] = "RemoteSigned"
        host.effective = _effective(host.policies, host.edition)
        return None
    try:
        proc = subprocess.run([host.exe, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command",
                               "Set-ExecutionPolicy -Scope CurrentUser -ExecutionPolicy RemoteSigned -Force"],
                              stdin=subprocess.DEVNULL, capture_output=True, timeout=60, env=_child_env(environ),
                              creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError) as exc:
        return str(exc)
    probe_host(host, environ)
    if policy_verdict(host)[0] == "ok":
        return None
    detail = proc.stderr.decode("utf-8", "replace").strip().splitlines()
    return detail[-1] if detail else _("exit code {rc}", rc=proc.returncode)


# --- the profile block ------------------------------------------------------------------------------------

def _under(path, base):
    """The rest of `path` after `base` ("\\Programs\\..."), case-insensitive, or None."""
    if not path or not base:
        return None
    p, b = path.replace("/", "\\"), base.replace("/", "\\").rstrip("\\")
    if p.lower().startswith(b.lower() + "\\"):
        return p[len(b):]
    return None


def _ps_literal(path, environ):
    rest = _under(path, environ.get("LOCALAPPDATA"))
    if rest is not None and re.fullmatch(r"[A-Za-z0-9 ._\\()+,=@#~&{}\[\]-]+", rest):
        return f'"$env:LOCALAPPDATA{rest}"'
    return "'" + re.sub(r"(['‘’‚‛])", r"\1\1", path) + "'"


def block_lines(shell_file, environ=None):
    env = os.environ if environ is None else environ
    p = _ps_literal(shell_file, env)
    return [MARK_BEGIN, BLOCK_COMMENT, f"if (Test-Path -LiteralPath {p}) {{ . {p} }}", MARK_END]


class ProfileError(Exception):
    pass


class _Profile:
    """A profile file as lines, so that everything but our block keeps its bytes: ASCII-compatible
    encodings (UTF-8 with or without BOM, ANSI) are handled as bytes, UTF-16 as text."""

    def __init__(self, data):
        self.bom, self.wide = b"", None
        if data.startswith(BOM_UTF16_LE) or data.startswith(BOM_UTF16_BE):
            self.bom = data[:2]
            self.wide = "utf-16-le" if self.bom == BOM_UTF16_LE else "utf-16-be"
            self.lines = data[2:].decode(self.wide, "surrogatepass").splitlines(keepends=True)
        else:
            if data.startswith(BOM_UTF8):
                self.bom, data = BOM_UTF8, data[3:]
            self.lines = data.splitlines(keepends=True)
        joined = "".join(self.lines) if self.wide else b"".join(self.lines)
        crlf, lf = ("\r\n", "\n") if self.wide else (b"\r\n", b"\n")
        self.newline = "\r\n" if crlf in joined or lf not in joined else "\n"

    def _text(self, line):
        return line if self.wide else line.decode("latin-1")

    def find(self):
        """(begin, end) line indexes of our block (end inclusive), (begin, None) if it is not closed,
        or None."""
        begin = None
        for i, line in enumerate(self.lines):
            stripped = self._text(line).strip()
            if begin is None and stripped == MARK_BEGIN:
                begin = i
            elif begin is not None and stripped == MARK_END:
                return begin, i
        return (begin, None) if begin is not None else None

    def encode_lines(self, lines):
        text = "".join(line + self.newline for line in lines)
        if self.wide:
            return [line + self.newline for line in lines]
        body = b"".join(self.lines)
        try:
            text.encode("ascii")
            charset = "ascii"
        except UnicodeEncodeError:
            if self.bom == BOM_UTF8:
                charset = "utf-8"
            else:
                try:
                    body.decode("ascii")
                    self.bom, charset = BOM_UTF8, "utf-8"         # an ASCII file can become UTF-8 with a BOM
                except UnicodeDecodeError:
                    try:
                        body.decode("utf-8")
                        charset = "utf-8"
                    except UnicodeDecodeError:
                        charset = "mbcs" if sys.platform == "win32" else "cp1252"
        try:
            return [(line + self.newline).encode(charset) for line in lines]
        except UnicodeEncodeError:
            raise ProfileError(_("The path cannot be written in this profile's encoding.")) from None

    def data(self):
        if self.wide:
            return self.bom + "".join(self.lines).encode(self.wide, "surrogatepass")
        return self.bom + b"".join(self.lines)


def _read_bytes(path):
    try:
        with open(path, "rb") as fh:
            return fh.read()
    except FileNotFoundError:
        return None


def _write_bytes(path, data):
    with open(path, "wb") as fh:            # in place: keeps the file's identity and permissions
        fh.write(data)


def block_target(path, environ=None):
    """The nlsh.ps1 our block in the profile `path` dot-sources, or None."""
    env = os.environ if environ is None else environ
    data = _read_bytes(path) if path else None
    if data is None:
        return None
    doc = _Profile(data)
    found = doc.find()
    if not found or found[1] is None:
        return None
    for line in doc.lines[found[0]:found[1] + 1]:
        text = line if doc.wide else line.decode("utf-8", "replace")
        m = re.search(r"Test-Path -LiteralPath (\"\$env:LOCALAPPDATA([^\"]*)\"|'((?:[^']|'')*)')", text)
        if m and m.group(2) is not None:
            return (env.get("LOCALAPPDATA") or "") + m.group(2)
        if m:
            return m.group(3).replace("''", "'")
    return None


def profile_has_block(path):
    data = _read_bytes(path) if path else None
    if data is None:
        return False
    found = _Profile(data).find()
    return bool(found and found[1] is not None)


def _state_file(environ):
    """Which profiles got a line break from us (their last line had none): removing the block takes it
    away again, so the rest of the file is what it was, byte for byte."""
    env = os.environ if environ is None else environ
    base = os.path.join(env["XDG_STATE_HOME"], "nlsh") if env.get("XDG_STATE_HOME") else \
        os.path.join(Locations(env).data, "state")
    return os.path.join(base, "profile-blocks.json")


def _load_state(environ):
    try:
        with open(_state_file(environ), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _remember_newline(path, added, environ):
    state = _load_state(environ)
    key = os.path.normcase(os.path.abspath(path))
    if added:
        state[key] = {"newline_added": True}
    elif key not in state:
        return
    else:
        state.pop(key)
    target = _state_file(environ)
    try:
        os.makedirs(os.path.dirname(target), exist_ok=True)
        with open(target, "w", encoding="utf-8") as fh:
            json.dump(state, fh, ensure_ascii=False)
    except OSError:
        pass


def add_profile_block(path, lines, environ=None):
    """Returns "added", "present" or "updated". New files are UTF-8 with a BOM (Windows PowerShell 5.1
    reads a file without one in the ANSI code page); an existing file keeps its encoding."""
    data = _read_bytes(path)
    if data is None:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        _write_bytes(path, BOM_UTF8 + "".join(line + "\r\n" for line in lines).encode("utf-8"))
        return "added"
    doc = _Profile(data)
    found = doc.find()
    new = doc.encode_lines(lines)
    if found and found[1] is None:
        raise ProfileError(_("{path} has the line '{begin}' without '{end}'; it was left alone.", path=path,
                             begin=MARK_BEGIN, end=MARK_END))
    if found:
        begin, end = found
        old = doc.lines[begin:end + 1]
        if [doc._text(x).rstrip("\r\n") for x in old] == lines:
            return "present"
        doc.lines[begin:end + 1] = new
        _write_bytes(path, doc.data())
        return "updated"
    newline = bool(doc.lines) and not doc._text(doc.lines[-1]).endswith(("\n", "\r"))
    if newline:
        doc.lines[-1] = doc.lines[-1] + (doc.newline if doc.wide else doc.newline.encode("ascii"))
    doc.lines.extend(new)
    _write_bytes(path, doc.data())
    _remember_newline(path, newline, environ)
    return "added"


def remove_profile_block(path, environ=None):
    """Removes our block (and nothing else). Returns True if there was one. A file that held nothing but
    the block is deleted."""
    data = _read_bytes(path) if path else None
    if data is None:
        return False
    doc = _Profile(data)
    found = doc.find()
    if not found or found[1] is None:
        return False
    begin, end = found
    last = end == len(doc.lines) - 1
    del doc.lines[begin:end + 1]
    key = os.path.normcase(os.path.abspath(path))
    if last and begin > 0 and _load_state(environ).get(key, {}).get("newline_added"):
        prev = doc.lines[begin - 1]
        for ending in (("\r\n", "\n", "\r") if doc.wide else (b"\r\n", b"\n", b"\r")):
            if prev.endswith(ending):
                doc.lines[begin - 1] = prev[:-len(ending)]
                break
    _remember_newline(path, False, environ)
    if not doc.lines:
        try:
            os.remove(path)
            return True
        except OSError:
            pass
    _write_bytes(path, doc.data())
    return True


# --- questions -----------------------------------------------------------------------------------------------

def _yes(ask, prompt):
    """ask(prompt) -> bool; None means --yes."""
    return True if ask is None else bool(ask(prompt))


def offer_profiles(hosts, shell_file, ask, environ, indent=""):
    """Asks, per PowerShell, to add the block; reports each answer's result at once. Returns
    (what was turned on, the hosts that have the block now)."""
    lines = block_lines(shell_file, environ)
    done, active = [], []

    def note(text, style=DIM):
        say(indent + text, style)

    for host in hosts:
        if not host.profile:
            note(_("{host}: could not ask it for its profile path; skipped.", host=host.label), YELLOW)
            continue
        present = profile_has_block(host.profile)
        if not present and not _yes(ask, indent + _("Load nlsh in {host}? (adds a marked block to {path}) [y/N] ",
                                                    host=host.label, path=host.profile)):
            note(_("{host}: profile left alone.", host=host.label))
            continue
        try:
            state = add_profile_block(host.profile, lines, environ)     # present: the same block, or an update
        except (OSError, ProfileError) as exc:
            note(_("{host}: {error}", host=host.label, error=exc), RED)
            continue
        active.append(host)
        if state == "present":
            note(_("{host}: the nlsh block is already in {path}", host=host.label, path=host.profile))
            continue
        message = (_("{host}: updated the nlsh block in {path}", host=host.label, path=host.profile)
                   if state == "updated" else
                   _("{host}: added the nlsh block to {path}", host=host.label, path=host.profile))
        note(message, GREEN)
        done.append(message)
    return done, active


POLICY_COMMAND = "Set-ExecutionPolicy -Scope CurrentUser RemoteSigned"


def check_policies(hosts, ask, environ, indent=""):
    """For the PowerShells that load the block: a policy that keeps profiles from loading is explained;
    it is changed (CurrentUser RemoteSigned) only after a typed yes - never with --yes (ask None)."""
    for host in hosts:
        state, policy, scope = policy_verdict(host)
        if state in ("ok", "unknown"):
            continue
        say(indent + _("{host}: the execution policy is {policy}, so PowerShell does not run profile scripts "
                       "(the nlsh block would do nothing).", host=host.label, policy=policy), YELLOW)
        if state == "gpo":
            say(indent + _("It is set by Group Policy ({scope}) and cannot be changed here; ask the administrator "
                           "of this computer.", scope=scope), YELLOW)
            continue
        if ask is None or not ask(indent + _("Allow local scripts for your account only ({command}; no "
                                             "administrator rights needed)? [y/N] ", command=POLICY_COMMAND)):
            say(indent + _("Not changed. To do it later, in {host}: {command}", host=host.label,
                           command=POLICY_COMMAND), DIM)
            continue
        error = set_policy(host, environ)
        if error:
            say(indent + _("Could not change the execution policy: {error}", error=error), RED)
        else:
            say(indent + _("{host}: execution policy for your account: RemoteSigned.", host=host.label), GREEN)


# --- install ---------------------------------------------------------------------------------------------------

def _config_path(environ):
    from . import config
    return config.default_path(environ)


def install(opts, ask, environ=None, src=None, python=None):
    env = os.environ if environ is None else environ
    loc = Locations(env, opts.get("--install-dir"), opts.get("--bin-dir"))
    src = src or package_root()
    python = python or sys.executable
    store = user_env(env)
    say(paint(_("nlsh {version}: installing for this user in {path} (no administrator rights needed)",
                version=__version__, path=loc.base), BOLD))
    v = sys.version_info
    say(_("Python: {path} ({version})", path=python, version=f"{v.major}.{v.minor}.{v.micro}"), DIM)
    if sys.prefix != getattr(sys, "base_prefix", sys.prefix):
        say(_("note: this Python belongs to a virtual environment; nlsh stops working if it is deleted."), YELLOW)
    inside = os.path.normcase(os.path.abspath(loc.base)).startswith(os.path.normcase(os.path.abspath(src)) + os.sep)
    if _same(src, loc.app):
        say(_("Running from the installed copy: the files stay as they are."), DIM)
    elif inside:
        raise SetupError(_("The installation folder {path} is inside the source tree; choose another one.",
                           path=loc.base))
    else:
        files, marked, in_place = install_program(src, loc)
        if in_place:
            say(_("Files updated in place: {path} (a running nlsh process was using the folder)", path=loc.app))
        else:
            say(_("Files installed: {path} ({n} files)", path=loc.app, n=files))
        if marked:
            say(_n("{n} source file carried a Mark of the Web (it was downloaded); the installed copies do not.",
                   "{n} source files carried a Mark of the Web (they were downloaded); the installed copies do not.",
                   marked), DIM)
    with open(os.path.join(loc.app, PYTHON_FILE), "w", encoding="utf-8-sig", newline="\r\n") as fh:
        fh.write(python + "\n")

    # launchers
    os.makedirs(loc.bin, exist_ok=True)
    script = os.path.join(loc.app, "bin", "nlsh")
    _write_launcher(os.path.join(loc.bin, "nlsh.cmd"), launcher_text(python, script, env))
    made = ["nlsh.cmd"]
    other = other_program("ai", env, store, skip=[loc.bin])
    ai_cmd = os.path.join(loc.bin, "ai.cmd")
    if other:
        if os.path.isfile(ai_cmd) and is_nlsh_launcher(ai_cmd):
            os.remove(ai_cmd)
        say(_("note: another program called 'ai' exists ({path}), so the short command 'ai' was not added; "
              "use: nlsh", path=other), YELLOW)
    else:
        _write_launcher(ai_cmd, launcher_text(python, script, env))
        made.append("ai.cmd")
    say(_("Commands: {list} (in {path})", list=", ".join(made), path=loc.bin))
    if sys.platform == "win32":
        from . import winshortcut
        try:
            if winshortcut.refresh(env, root=loc.app, executable=python):
                say(_("The Start-menu shortcut now runs this installation."), DIM)
        except OSError as exc:
            say(_("The shortcut was not updated: {error}", error=exc), YELLOW)

    # PATH
    path_info = {"entry": loc.bin, "created": False}
    if opts.get("--no-path"):
        say(_("The user PATH was left alone (--no-path); the commands are in {path}", path=loc.bin), DIM)
    else:
        value, kind = store.get("Path")
        new, changed = path_add(value or "", loc.bin, env)
        if changed:
            store.set("Path", new, kind if kind in (REG_SZ, REG_EXPAND_SZ) else REG_EXPAND_SZ)
            store.broadcast()
            path_info["created"] = value is None
            say(_("Added {path} to your PATH (terminals opened from now on find nlsh).", path=loc.bin))
        else:
            say(_("{path} is already on your PATH.", path=loc.bin), DIM)

    # config
    cfg_path = _config_path(env)
    if os.path.isfile(cfg_path):
        say(_("Existing config file kept: {path}", path=cfg_path), DIM)
    else:
        os.makedirs(os.path.dirname(cfg_path), exist_ok=True)
        _copy_file(os.path.join(loc.app, "config.example.toml"), cfg_path)
        say(_("Config file created: {path}", path=cfg_path))

    # PowerShell profiles
    profiles = []
    if opts.get("--no-profile"):
        say(_("PowerShell profiles left alone (--no-profile)."), DIM)
    else:
        hosts = find_hosts(env)
        if not any(h.edition == CORE for h in hosts):
            say(_("PowerShell 7 is not installed (only Windows PowerShell 5.1 is set up)."), DIM)
        _done, active = offer_profiles(hosts, loc.shell_file(), ask, env)
        profiles = [h.profile for h in active]
        check_policies(active, ask, env)
    old = read_manifest(loc)
    if isinstance(old.get("path"), dict) and old["path"].get("entry") and _same(old["path"]["entry"], loc.bin):
        path_info["created"] = bool(old["path"].get("created"))      # the first install created the value
    manifest = {"version": __version__, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "python": python,
                "app": loc.app, "bin": loc.bin, "path": path_info,
                "profiles": sorted(set(profiles) | set(old.get("profiles") or [])), "source": src}
    with open(loc.manifest, "w", encoding="utf-8") as fh:
        json.dump(manifest, fh, ensure_ascii=False, indent=1)

    say(paint(_("Installation complete."), GREEN))
    nlsh_cmd = os.path.join(loc.bin, "nlsh.cmd")
    try:
        from . import config, winshortcut
        key = winshortcut.human(winshortcut.parse_binding(config.load(environ=env).shortcut))
    except Exception:  # an invalid `shortcut` setting: setup itself says so
        key = "Ctrl+Alt+Space"
    if not opts.get("--no-setup") and _yes(ask, _("Run nlsh setup now (checks Ollama and the model, offers "
                                                  "the {key} shortcut)? [y/N] ", key=key)):
        sys.stderr.flush()
        child = {k: v for k, v in env.items() if k.upper() not in ("PYTHONPATH", "PYTHONSAFEPATH")}
        argv = [python, "-X", "utf8", script, "setup"] + (["--yes"] if ask is None else [])
        try:
            subprocess.run(argv, env=child)
        except OSError as exc:
            say(_("Could not run nlsh setup: {error}", error=exc), RED)
    else:
        say(_("Next: open a new terminal, then: nlsh setup   (or now: {command} setup)", command=nlsh_cmd))
    return 0


# --- uninstall --------------------------------------------------------------------------------------------------

class Tasks:
    """The reminders' scheduled tasks (\\nlsh-reminder-<12 hex digits>): schtasks.exe, or the JSON list in
    NLSH_SCHTASKS_FAKE."""

    def __init__(self, environ):
        from .winreminders import schtasks
        self.fake = environ.get("NLSH_SCHTASKS_FAKE")
        self.exe = schtasks(environ)

    def names(self):
        if self.fake:
            try:
                with open(self.fake, encoding="utf-8") as fh:
                    rows = json.load(fh)
            except (OSError, ValueError):
                rows = []
        else:
            try:
                proc = subprocess.run([self.exe, "/Query", "/FO", "CSV", "/NH"], stdin=subprocess.DEVNULL,
                                      capture_output=True, timeout=60, creationflags=CREATE_NO_WINDOW)
            except (OSError, subprocess.SubprocessError):
                return []
            import csv
            text = proc.stdout.decode("mbcs" if sys.platform == "win32" else "utf-8", "replace")
            rows = [r[0] for r in csv.reader(text.splitlines()) if r]
        return sorted({r for r in rows if isinstance(r, str) and TASK_RE.match(r)})

    def delete(self, name):
        if self.fake:
            try:
                with open(self.fake, encoding="utf-8") as fh:
                    rows = json.load(fh)
            except (OSError, ValueError):
                rows = []
            with open(self.fake, "w", encoding="utf-8") as fh:
                json.dump([r for r in rows if r != name], fh)
            return True
        try:
            proc = subprocess.run([self.exe, "/Delete", "/TN", name, "/F"], stdin=subprocess.DEVNULL,
                                  capture_output=True, timeout=30, creationflags=CREATE_NO_WINDOW)
        except (OSError, subprocess.SubprocessError):
            return False
        return proc.returncode == 0


def _reminders(ctx, tasks, ask):
    from . import reminders
    from .winreminders import _xml_path
    names = tasks.names()
    now = time.time()
    pending, stale = [], []
    for name in names:
        rid = TASK_RE.match(name).group(1)
        data = reminders.load(ctx, rid)
        if data and isinstance(data.get("due"), (int, float)) and data["due"] > now:
            pending.append((name, rid, data))
        else:
            stale.append((name, rid))
    for name, rid in stale:
        tasks.delete(name)
    if stale:
        say(_n("Deleted {n} leftover reminder task.", "Deleted {n} leftover reminder tasks.", len(stale)), DIM)
    if not pending:
        return
    listing = "; ".join(f"{reminders._when(d['due'])}: {d.get('text') or _('timer')}" for _n_, _r, d in pending[:10])
    say(_n("{n} reminder is still pending: {list}", "{n} reminders are still pending: {list}", len(pending),
           list=listing))
    if _yes(ask, _n("Cancel it? It cannot go off once nlsh is removed. [y/N] ",
                    "Cancel them? They cannot go off once nlsh is removed. [y/N] ", len(pending))):
        for name, rid, _data in pending:
            tasks.delete(name)
            reminders._remove(os.path.join(reminders._dir(ctx), rid + ".json"))
            reminders._remove(_xml_path(ctx, rid))
        say(_n("Cancelled {n} reminder.", "Cancelled {n} reminders.", len(pending)), GREEN)
    else:
        say(_n("Kept {n} reminder; its scheduled task will fail to start once nlsh is gone.",
               "Kept {n} reminders; their scheduled tasks will fail to start once nlsh is gone.", len(pending)),
            YELLOW)


def _size(path):
    total = 0
    for dirpath, _dirs, files in os.walk(path):
        for fname in files:
            try:
                total += os.path.getsize(os.path.join(dirpath, fname))
            except OSError:
                pass
    return total


def uninstall(opts, ask, environ=None):
    env = os.environ if environ is None else environ
    loc = Locations(env, opts.get("--install-dir"), opts.get("--bin-dir"))
    # Everything that is needed is imported now: the program folder may be the one being removed.
    from . import reminders, stt, winawake, winreminders, winshortcut  # noqa: F401
    from .voicesetup import _mb
    from .windows import SystemContext
    i18n.catalogue(i18n.language())
    manifest = read_manifest(loc)
    if manifest.get("bin") and not opts.get("--bin-dir"):
        loc.bin = manifest["bin"]
    store = user_env(env)
    say(paint(_("nlsh {version}: removing the per-user installation ({path})", version=__version__,
                path=loc.base), BOLD))
    found = os.path.isdir(loc.app) or os.path.isdir(loc.bin) or bool(manifest)
    ctx = SystemContext(environ=env)

    # a running keep-awake helper
    try:
        if winawake.status(ctx) is not None:
            winawake.stop(ctx)
            say(_("Stopped the keep-awake helper."))
    except Exception as exc:  # an unexpected state file must not stop the uninstall
        say(_("Could not stop the keep-awake helper: {error}", error=exc), YELLOW)

    # reminders
    _reminders(ctx, Tasks(env), ask)

    # profile blocks
    hosts = find_hosts(env)
    paths = [(h.label, h.profile) for h in hosts if h.profile]
    known = {os.path.normcase(p) for _l, p in paths}
    paths += [("PowerShell", p) for p in manifest.get("profiles") or [] if os.path.normcase(p) not in known]
    for label, path in paths:
        try:
            if remove_profile_block(path, env):
                say(_("{host}: removed the nlsh block from {path}", host=label, path=path))
        except OSError as exc:
            say(_("Could not change {path}: {error}", path=path, error=exc), RED)

    # the Start-menu shortcut
    try:
        if winshortcut.status(env) is not None:
            winshortcut.remove(env)
            say(_("Removed the Start-menu shortcut."))
    except Exception as exc:  # ShortcutError, COM errors
        say(str(exc), YELLOW)

    # PATH
    value, kind = store.get("Path")
    if value is not None:
        new, changed = path_remove(value, loc.bin, env)
        if changed:
            if not new and (manifest.get("path") or {}).get("created"):
                store.delete("Path")
            else:
                store.set("Path", new, kind)
            store.broadcast()
            say(_("Removed {path} from your PATH.", path=loc.bin))

    # files
    failures = []
    for name in ("nlsh.cmd", "ai.cmd"):
        path = os.path.join(loc.bin, name)
        if os.path.isfile(path) and is_nlsh_launcher(path):
            try:
                os.remove(path)
            except OSError as exc:
                failures.append((path, exc))
    try:
        os.rmdir(loc.bin)
    except OSError:
        pass
    if os.path.isdir(loc.app):
        if _rmtree(loc.app, failures):
            say(_("Removed the program files: {path}", path=loc.app))
    for name in os.listdir(loc.base) if os.path.isdir(loc.base) else []:
        if name.startswith((".app-new-", ".app-old-")):
            _rmtree(os.path.join(loc.base, name), failures)
    if os.path.isfile(loc.manifest):
        os.remove(loc.manifest)
    try:
        os.rmdir(loc.base)
    except OSError:
        pass
    for path, exc in failures[:5]:
        say(_("Could not delete {path}: {error} (close the nlsh windows and terminals that use it, then delete "
              "the folder).", path=path, error=getattr(exc, "strerror", None) or exc), YELLOW)

    # cache, configuration, state, voice
    if os.path.isdir(loc.cache) and _rmtree(loc.cache):
        say(_("Deleted the cache: {path}", path=loc.cache), DIM)
    _rmtree(os.path.join(loc.data, "run"))         # shell\nlsh.ps1's runtime files (a pending command)
    if opts.get("--purge"):
        gone = []
        for path in (loc.config_dir, ctx.state_dir(), loc.data):
            if os.path.isdir(path) and _rmtree(path):
                gone.append(path)
        if gone:
            say(_("Deleted the configuration and the state: {list}", list=", ".join(gone)))
        voice = stt.voice_home(env)
        if os.path.isdir(voice):
            if ask is not None and ask(_("The voice engine and models ({size}) are in {path}. Delete them too? "
                                         "[y/N] ", size=_mb(_size(voice)), path=voice)):
                if _rmtree(voice):
                    say(_("Deleted {path}.", path=voice))
            else:
                say(_("Kept {path} (the voice engine and models; to remove them, delete that folder).", path=voice),
                    DIM)
    elif os.path.isdir(loc.config_dir):
        say(_("Config file kept: {path} (to delete it and the state too: uninstall.ps1 -Purge)",
              path=os.path.join(loc.config_dir, "config.toml")), DIM)
    if not found:
        say(_("There was no per-user installation in {path}.", path=loc.base), DIM)
    say(paint(_("nlsh removed. PowerShell windows that are already open still have it loaded; open a new one."),
              GREEN))
    return 1 if failures else 0


# --- `nlsh setup` on Windows ---------------------------------------------------------------------------------

def activation_root(environ=None):
    """The nlsh the profile block and the shortcut should use: the per-user installation when there is one
    (like install.sh's copy on Linux, it wins over a source tree), else this one."""
    loc = Locations(environ)
    return loc.app if os.path.isfile(loc.shell_file()) else package_root()


def activate_user(cfg, ask, environ=None, root=None, indent="    "):
    """`nlsh setup` step 3: a profile block per PowerShell (asks), the execution policy (explains; changes
    it only after a typed yes) and the hotkey shortcut (asks). ask None = --yes. Returns what was turned on."""
    from . import winshortcut
    from .shortcut import ShortcutError
    env = os.environ if environ is None else environ
    root = root or activation_root(env)
    if not _same(root, package_root()):
        say(indent + _("Using the per-user installation: {path}", path=root), DIM)
    shell_file = os.path.join(root, "shell", "nlsh.ps1")
    if not os.path.isfile(shell_file):
        say(indent + _("{path} is missing; a profile block does nothing until it is there.", path=shell_file), YELLOW)
    elif has_motw(shell_file):
        say(indent + _("{path} carries a Mark of the Web (it was downloaded): PowerShell refuses to load it under "
                       "the RemoteSigned policy. Install with windows\\install.ps1 (its copy has no mark), or run "
                       "Unblock-File on the folder's files.", path=shell_file), YELLOW)
    hosts = find_hosts(env)
    if not hosts:
        say(indent + _("No PowerShell was found."), YELLOW)
    done, active = offer_profiles(hosts, shell_file, ask, env, indent)
    check_policies(active, ask, env, indent)
    try:
        info = winshortcut.status(env)
        if info:
            say(indent + _("The Start-menu shortcut is already there ({binding}); it was not changed.",
                           binding=winshortcut.human(info.get("hotkey") or 0)), DIM)
        else:
            key = winshortcut.human(winshortcut.parse_binding(cfg.shortcut))
            if _yes(ask, indent + _("Add the {key} shortcut (a Start-menu entry that opens the nlsh window)? [y/N] ",
                                    key=key)):
                for note in winshortcut.install(cfg.shortcut, env, root=root):
                    say(indent + note, YELLOW if winshortcut.is_warning(note) else DIM)
                done.append(_("the {key} shortcut (nlsh window)", key=key))
            else:
                say(indent + _("No shortcut; to add it later: ai shortcut install"), DIM)
    except (ShortcutError, OSError) as exc:
        say(indent + _("The shortcut was not added: {error}", error=exc), YELLOW)
    return done


def deactivate_user(environ=None):
    """`nlsh setup --undo`: removes the profile blocks and the shortcut. Returns what was removed."""
    from . import winshortcut
    from .shortcut import ShortcutError
    env = os.environ if environ is None else environ
    removed = []
    paths = [(h.label, h.profile) for h in find_hosts(env) if h.profile]
    known = {os.path.normcase(p) for _l, p in paths}
    paths += [("PowerShell", p) for p in read_manifest(Locations(env)).get("profiles") or []
              if os.path.normcase(p) not in known]
    for label, path in paths:
        try:
            if remove_profile_block(path, env):
                removed.append(_("the nlsh block in the {host} profile", host=label))
        except OSError as exc:
            say(_("Could not change {path}: {error}", path=path, error=exc), RED)
    try:
        if winshortcut.status(env) is not None:
            winshortcut.remove(env)
            removed.append(_("the Start-menu shortcut"))
    except (ShortcutError, OSError) as exc:
        say(_("Could not check the shortcut: {error}", error=exc), YELLOW)
    return removed


# --- entry point -------------------------------------------------------------------------------------------

def main(argv=None):
    from .cli import UsageError, _ask_yes, _init_language, _parse
    argv = list(sys.argv[1:] if argv is None else argv)
    _init_language()
    try:
        if not argv or argv[0] not in ("install", "uninstall"):
            raise UsageError(_("expected install or uninstall"))
        op = argv[0]
        flags = {"--yes"} | ({"--no-profile", "--no-path", "--no-setup"} if op == "install" else {"--purge"})
        opts, rest = _parse(argv[1:], flags, {"--install-dir", "--bin-dir"})
        if rest:
            raise UsageError(_("unexpected argument: {arg}", arg=rest[0]))
        if sys.platform != "win32" and not os.environ.get("NLSH_USER_ENV_FILE"):
            raise SetupError(_("This installer is for Windows; on Linux use ./install.sh"))
        ask = None if opts.get("--yes") else _ask_yes
        if op == "install":
            return install(opts, ask)
        return uninstall(opts, ask)
    except UsageError as exc:
        say(_("usage error: {error}", error=exc), RED)
        return 2
    except (SetupError, OSError) as exc:
        say(str(exc), RED)
        return 1
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":
    sys.exit(main())
