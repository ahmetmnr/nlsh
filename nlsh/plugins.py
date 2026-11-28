"""User-defined actions (0.5.0): declarative TOML files, one action per file, in
/etc/nlsh/actions.d/*.toml (system-wide) and ~/.config/nlsh/actions.d/*.toml (the
user's own). Format: docs/ACTIONS.md; examples: examples/actions.d/.

What a file may do is deliberately small:
  * parameters are typed - bool, int (a range), enum (fixed values) or folder (a
    known XDG folder, passed as its absolute path) - so a value can never be free
    text from the model;
  * the action is argv lists only, each placeholder fills (part of) one argv element,
    and no shell, privilege tool or inline-code interpreter may be the program;
  * the risk is "confirm" unless the file says "safe".
A file is read only if it (and its directory) belongs to you or root and is not
writable by the group or others; otherwise it is skipped and `ai doctor` says why.
Built-in actions cannot be replaced, and an id defined twice keeps the first file
(/etc before ~/.config).

On Windows (0.7.0) the directories are %ProgramData%\\nlsh\\actions.d and
%APPDATA%\\nlsh\\actions.d; the owner and the access list (DACL) take the place of uid
and mode bits (acl_problem), and the program must be an .exe/.com resolved to an
absolute path (WIN_FORBIDDEN, windows_program). docs/ACTIONS.md has the rules.
"""

import os
import re
import shlex
import stat

from . import i18n
from .actions import CONFIRM, RISKS, Action, ActionError, Bool, Choice, Int, Step, render_argv
from .i18n import N_, _

try:
    import tomllib
except ImportError:  # pragma: no cover - Python < 3.11
    tomllib = None

MAX_FILE = 64 * 1024
MAX_ACTIONS = 20          # every action costs ~30-40 prompt tokens; the prompt must fit a 4096 context
MAX_PARAMS = 4
# \Z, not $: "$" also matches before a trailing newline ("my_id\n" would pass).
ID_RE = re.compile(r"^[a-z][a-z0-9_]{1,39}\Z")
PARAM_RE = re.compile(r"^[a-z][a-z0-9_]{0,23}\Z")
VALUE_RE = re.compile(r"^[A-Za-z0-9_.:@%+=,/-]{1,64}\Z")
PROGRAM_RE = re.compile(r"^(/[A-Za-z0-9_.+/-]+|[A-Za-z0-9_.+-]+)\Z")
PLACEHOLDER_RE = re.compile(r"\{(\w+)(?:\|([^|{}]*)\|([^|{}]*))?\}")
# Programs that would run a shell or other code given as text, or change who runs it.
FORBIDDEN_PROGRAMS = {
    "sh", "bash", "dash", "zsh", "ksh", "mksh", "fish", "csh", "tcsh", "busybox", "env", "sudo", "doas", "pkexec",
    "su", "runuser", "xargs", "nohup", "setsid", "script", "nice", "ionice", "timeout", "stdbuf", "flock",
    "chroot", "unshare", "nsenter", "systemd-run", "awk", "gawk", "mawk", "nawk", "expect", "watch", "parallel",
}
INLINE_CODE = {"python": ("-c",), "python3": ("-c",), "perl": ("-e", "-E"), "ruby": ("-e",), "node": ("-e", "--eval", "-p"),
               "php": ("-r",), "lua": ("-e",), "osascript": ("-e",), "gjs": ("-c",)}
TOP_KEYS = {"id", "title", "description", "prompt", "risk", "launch", "preview", "done", "argv", "param"}
PARAM_KEYS = {"name", "type", "description", "default", "min", "max", "values", "labels"}

# --- Windows (0.7.0) ---------------------------------------------------------------------------------
# The program is a plain name (searched in System32, the Windows folder and PATH, never in the current
# directory) or an absolute path, and must be an .exe or .com file: never a .bat/.cmd/.ps1/.vbs/.js/.lnk,
# which run through an interpreter or the shell. Refused as well: programs that run a shell, a script or
# code given as text, start other programs from text, install software, or change who runs a program
# (names compared without .exe/.com, case-insensitively; the "living off the land" list of Windows tools).
WINDOWS = os.name == "nt"
WIN_PROGRAM_RE = re.compile(r"^([A-Za-z]:\\[^<>:\"/|?*\x00-\x1f]+|[A-Za-z0-9_.+-]+)\Z")
WIN_EXTENSIONS = (".exe", ".com")
WIN_FORBIDDEN = {
    "cmd", "command", "powershell", "powershell_ise", "pwsh", "wscript", "cscript", "mshta", "rundll32", "regsvr32",
    "regsvcs", "regasm", "installutil", "msbuild", "msiexec", "wsl", "wslhost", "wslg", "bash", "sh", "conhost",
    "openconsole", "wt", "windowsterminal", "forfiles", "schtasks", "at", "sc", "runas", "sudo", "gsudo", "psexec",
    "psexec64", "paexec", "reg", "regedit", "regedt32", "regini", "wmic", "explorer", "pcalua", "pcwrun", "hh",
    "control", "mmc", "cmstp", "certutil", "bitsadmin", "msdt", "odbcconf", "presentationhost", "infdefaultinstall",
    "ieexec", "scriptrunner", "syncappvpublishingserver", "appvlp", "winrs", "netsh", "diskshadow", "ftp", "msxsl",
    "xwizard", "mavinject", "csi", "rcsi", "dotnet", "fsi", "dnx", "cdb", "ntsd", "kd", "windbg", "tttracer",
    "ttdinject", "wuauclt", "rasautou", "verclsid", "atbroker", "extexport", "devtoolslauncher", "tracker",
    "register-cimprovider", "bginfo", "jshell", "jrunscript", "wsf", "taskschd", "cscript64", "vbc", "csc", "jsc",
    "ie4uinit", "replace", "esentutl", "expand", "makecab", "extrac32", "cmdkey", "dism", "pnputil", "bcdedit",
    "takeown", "icacls", "cacls", "net", "net1", "wevtutil", "fsutil", "vssadmin", "wbadmin", "format", "diskpart",
}
WIN_INLINE_CODE = {"python": ("-c",), "pythonw": ("-c",), "py": ("-c",), "pyw": ("-c",), "node": ("-e", "--eval", "-p",
                   "--print"), "perl": ("-e", "-E"), "ruby": ("-e",), "php": ("-r",), "deno": ("eval",),
                   "bun": ("-e", "--eval"), "lua": ("-e",)}
# Access rights that let someone change a file or the files of a directory.
_WRITE_RIGHTS = (0x0002 | 0x0004 | 0x0040 | 0x00010000 | 0x00040000 | 0x00080000 | 0x10000000 | 0x40000000
                 | 0x02000000)   # WRITE_DATA/ADD_FILE, APPEND_DATA/ADD_SUBDIRECTORY, DELETE_CHILD, DELETE, WRITE_DAC,
#                                  WRITE_OWNER, GENERIC_ALL, GENERIC_WRITE, MAXIMUM_ALLOWED


def _check_windows_program(cmd):
    program = cmd[0]
    if not WIN_PROGRAM_RE.match(program) or ".." in re.split(r"[\\/]", program):
        raise PluginError(_("The program must be a plain name or an absolute path: {program}.",
                            program=repr(program)))
    name = re.split(r"[\\/]", program)[-1].lower()
    stem, ext = os.path.splitext(name)
    if ext and ext not in WIN_EXTENSIONS:
        raise PluginError(_("{program} is not allowed: on Windows the program must be an .exe or .com file, never "
                            "a script, a batch file or a shortcut.", program=name))
    if ext not in WIN_EXTENSIONS:
        stem = name
    family = re.sub(r"[0-9.]+$", "", stem)
    flags = WIN_INLINE_CODE.get(stem, WIN_INLINE_CODE.get(family, ()))
    if stem in WIN_FORBIDDEN or family in WIN_FORBIDDEN or any(a.lower() in flags for a in cmd[1:]):
        raise PluginError(_("{program} is not allowed: user-defined actions run one program with fixed "
                            "arguments, never a shell or code given as text.", program=name))


def windows_program(program, environ=None):
    """The absolute path of an .exe/.com program (plain names: System32, the Windows folder, then PATH;
    never the current directory, never PATHEXT's scripts). ActionError if there is none."""
    environ = os.environ if environ is None else environ
    name = re.split(r"[\\/]", program)[-1]
    candidates = [name] if os.path.splitext(name)[1].lower() in WIN_EXTENSIONS else [name + ".exe", name + ".com"]
    if re.match(r"^[A-Za-z]:\\", program):
        if os.path.splitext(program)[1].lower() in WIN_EXTENSIONS and os.path.isfile(program):
            return program
        raise ActionError(_("program not found: {program}", program=program))
    windir = environ.get("SystemRoot") or environ.get("windir") or r"C:\Windows"
    dirs = [os.path.join(windir, "System32"), windir]
    dirs += [d for d in (environ.get("PATH") or "").split(os.pathsep) if d and os.path.isabs(d)]
    for directory in dirs:
        for candidate in candidates:
            path = os.path.join(directory, candidate)
            if os.path.isfile(path):
                return path
    raise ActionError(_("program not found: {program}", program=program))


def acl_problem(path, api=None):
    """Why a Windows file or directory is not safe to read actions from, or None. Safe: owned by you,
    SYSTEM, Administrators or TrustedInstaller, and no access entry lets anyone else write, append,
    delete or change its permissions or owner (GetNamedSecurityInfoW: owner + DACL)."""
    from . import winapi
    api = api or winapi.default()
    try:
        me = api.user_sid()
        owner, aces = api.file_security(path)
    except OSError as exc:
        return _("its permissions cannot be read ({error})", error=getattr(exc, "strerror", None) or exc)
    trusted = {me, winapi.SID_SYSTEM, winapi.SID_ADMINS, winapi.SID_TRUSTED_INSTALLER}
    if owner not in trusted:
        return _("it belongs to {account}, not to you, SYSTEM, Administrators or TrustedInstaller",
                 account=api.account_name(owner))
    if aces is None:
        return _("it has no access list, so everyone may change it")
    for kind, flags, mask, sid in aces:
        if flags & 0x08 or kind == 1 or not mask & _WRITE_RIGHTS:     # inherit-only; deny entries take away
            continue
        if kind != 0 or not sid:
            return _("an access entry that nlsh cannot check allows changes")
        if sid in trusted or sid in (winapi.SID_OWNER_RIGHTS, winapi.SID_CREATOR_OWNER):
            continue
        return _("{account} may change it", account=api.account_name(sid))
    return None


class PluginError(Exception):
    pass


def default_dirs(cfg=None):
    """[(directory, kind)] in load order: system-wide first, then the user's."""
    from . import config as config_mod
    system = os.path.dirname(cfg.system_path if cfg and cfg.system_path else config_mod.default_system_path())
    user = os.path.dirname(cfg.path if cfg and cfg.path else config_mod.default_path())
    return [(os.path.join(system, "actions.d"), "system"), (os.path.join(user, "actions.d"), "user")]


def _safe_owner(st):
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return st.st_uid in (0, uid) and not st.st_mode & (stat.S_IWGRP | stat.S_IWOTH)


def _text(value, key, required=True, limit=300):
    """"text" or {en = "...", tr = "..."} -> {"en": ..., ...}."""
    if value is None:
        if required:
            raise PluginError(_("'{key}' is missing.", key=key))
        return None
    if isinstance(value, str):
        value = {"en": value}
    if not isinstance(value, dict) or "en" not in value:
        raise PluginError(_("'{key}' must be a text or a table with at least 'en'.", key=key))
    out = {}
    for lang, text in value.items():
        if not isinstance(lang, str) or not re.fullmatch(r"[a-z]{2,3}", lang) or not isinstance(text, str):
            raise PluginError(_("'{key}': bad language entry {entry}.", key=key, entry=repr(lang)))
        if not text.strip() or len(text) > limit or re.search(r"[\x00-\x1f\x7f]", text):
            raise PluginError(_("'{key}' ({lang}) must be one line of at most {limit} characters.",
                                key=key, lang=lang, limit=limit))
        out[lang] = text.strip()
    return out


def _check_argv(argv, params):
    if not isinstance(argv, list) or not 1 <= len(argv) <= 5:
        raise PluginError(_("'argv' must be a list of 1 to 5 commands, each a list of strings."))
    for cmd in argv:
        if not isinstance(cmd, list) or not 1 <= len(cmd) <= 40 or \
                not all(isinstance(a, str) and 0 < len(a) <= 300 and "\0" not in a for a in cmd):
            raise PluginError(_("'argv' must be a list of 1 to 5 commands, each a list of strings."))
        program = cmd[0]
        if WINDOWS:
            _check_windows_program(cmd)
        elif not PROGRAM_RE.match(program) or ".." in program.split("/"):
            raise PluginError(_("The program must be a plain name or an absolute path: {program}.",
                                program=repr(program)))
        base = os.path.basename(program)
        family = re.sub(r"[0-9.]+$", "", base)          # python3.12 -> python
        flags = INLINE_CODE.get(base, INLINE_CODE.get(family, ()))
        if base in FORBIDDEN_PROGRAMS or family in FORBIDDEN_PROGRAMS or any(a in flags for a in cmd[1:]):
            raise PluginError(_("{program} is not allowed: user-defined actions run one program with fixed "
                                "arguments, never a shell or code given as text.", program=base))
        for arg in cmd:
            rest = PLACEHOLDER_RE.sub("", arg)
            if "{" in rest or "}" in rest:
                raise PluginError(_("Unbalanced braces in {arg}.", arg=repr(arg)))
            for m in PLACEHOLDER_RE.finditer(arg):
                p = params.get(m.group(1))
                if p is None:
                    raise PluginError(_("{arg} uses an unknown parameter '{name}'.", arg=repr(arg),
                                        name=m.group(1)))
                if m.group(2) is not None and not isinstance(p, Bool):
                    raise PluginError(_("'{{{name}|..|..}}' is only for bool parameters.", name=m.group(1)))
        if PLACEHOLDER_RE.search(program):
            raise PluginError(_("The program itself cannot be a placeholder."))


def _check_template_names(text, params, key):
    for lang, value in (text or {}).items():
        rest = PLACEHOLDER_RE.sub("", value)
        if "{" in rest or "}" in rest:
            raise PluginError(_("Unbalanced braces in {arg}.", arg=repr(value)))
        for name, _t, _f in PLACEHOLDER_RE.findall(value):
            if name not in params:
                raise PluginError(_("'{key}' uses an unknown parameter '{name}'.", key=key, name=name))


def _param(spec, make_folder_param):
    if not isinstance(spec, dict):
        raise PluginError(_("Each [[param]] must be a table."))
    unknown = sorted(set(spec) - PARAM_KEYS)
    if unknown:
        raise PluginError(_("Unknown keys in [[param]]: {keys}.", keys=", ".join(unknown)))
    name, kind = spec.get("name"), spec.get("type")
    if not isinstance(name, str) or not PARAM_RE.match(name):
        raise PluginError(_("Bad parameter name: {name}.", name=repr(name)))
    desc = _text(spec.get("description"), f"param {name}: description", limit=200)
    default = spec.get("default")
    if kind == "bool":
        if default is not None and not isinstance(default, bool):
            raise PluginError(_("'{name}': default must be true or false.", name=name))
        return Bool(name, "", default=default, prompt=desc["en"]), desc
    if kind == "int":
        lo, hi = spec.get("min"), spec.get("max")
        if not all(isinstance(x, int) and not isinstance(x, bool) and -10**6 <= x <= 10**6 for x in (lo, hi)) \
                or lo >= hi:
            raise PluginError(_("'{name}': an int needs min < max (whole numbers, at most a million).", name=name))
        if default is not None and (isinstance(default, bool) or not isinstance(default, int) or not lo <= default <= hi):
            raise PluginError(_("'{name}': default must be a whole number between min and max.", name=name))
        return Int(name, "", lo, hi, default=default, prompt=desc["en"]), desc
    if kind == "enum":
        values = spec.get("values")
        if not isinstance(values, list) or not 1 <= len(values) <= 20 or \
                not all(isinstance(v, str) and VALUE_RE.match(v) for v in values) or len(set(values)) != len(values):
            raise PluginError(_("'{name}': 'values' must be 1 to 20 different words (letters, digits, _ . : @ % + = , / -).",
                                name=name))
        labels = spec.get("labels") or {}
        if not isinstance(labels, dict) or set(labels) - set(values):
            raise PluginError(_("'{name}': 'labels' must be a table keyed by the values.", name=name))
        texts = {v: _text(labels[v], f"param {name}: label {v}", limit=80) if v in labels else {"en": v}
                 for v in values}
        if default is not None and default not in values:
            raise PluginError(_("'{name}': default must be one of the values.", name=name))
        choice = Choice(name, "", [(v, v) for v in values], default=default, prompt=desc["en"],
                        prompt_labels={v: texts[v]["en"] for v in values},
                        labeler=lambda v, ctx, texts=texts: texts[v].get(i18n.language()) or texts[v]["en"])
        return choice, desc
    if kind == "folder":
        if default is not None:
            raise PluginError(_("'{name}': a folder parameter has no default.", name=name))
        param = make_folder_param(name, "")
        param.prompt_text = desc["en"]
        param.is_folder = True
        return param, desc
    raise PluginError(_("'{name}': type must be bool, int, enum or folder.", name=name))


def parse(data, path, make_folder_param, taken=()):
    """A loaded TOML table -> Action. Raises PluginError (UI language)."""
    if not isinstance(data, dict):
        raise PluginError(_("not a TOML table"))
    unknown = sorted(set(data) - TOP_KEYS)
    if unknown:
        raise PluginError(_("Unknown keys: {keys}.", keys=", ".join(unknown)))
    action_id = data.get("id")
    if not isinstance(action_id, str) or not ID_RE.match(action_id):
        raise PluginError(_("'id' must be 2-40 characters: a-z, 0-9 and _, starting with a letter."))
    if action_id == "none" or action_id in taken:
        raise PluginError(_("The id '{id}' is already taken (built-in or another file).", id=action_id))
    title = _text(data.get("title"), "title", limit=60)
    description = _text(data.get("description"), "description", limit=300)
    prompt = data.get("prompt")
    if prompt is not None and (not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 300
                               or re.search(r"[\x00-\x1f\x7f]", prompt)):
        raise PluginError(_("'prompt' must be one line of at most 300 characters."))
    risk = data.get("risk", CONFIRM)
    if risk not in RISKS:
        raise PluginError(_("'risk' must be \"safe\" or \"confirm\"."))
    launch = data.get("launch", False)
    if not isinstance(launch, bool):
        raise PluginError(_("'launch' must be true or false."))
    specs = data.get("param", [])
    if not isinstance(specs, list) or len(specs) > MAX_PARAMS:
        raise PluginError(_("At most {n} [[param]] tables.", n=MAX_PARAMS))
    params, descs = {}, {}
    for spec in specs:
        param, desc = _param(spec, make_folder_param)
        if param.name in params:
            raise PluginError(_("Parameter '{name}' is defined twice.", name=param.name))
        params[param.name], descs[param.name] = param, desc
    argv = data.get("argv")
    _check_argv(argv, params)
    preview = _text(data.get("preview"), "preview", required=False)
    done = _text(data.get("done"), "done", required=False)
    _check_template_names(preview, params, "preview")
    _check_template_names(done, params, "done")
    for name, param in params.items():
        param.own_description = descs[name]
    folders = [n for n, p in params.items() if getattr(p, "is_folder", False)]

    def plan(p, ctx, runner, argv=argv, launch=launch, folders=folders):
        values = dict(p)
        for name in folders:
            path = ctx.folder_path(values[name])
            if not path:
                raise ActionError(_("This system has no '{folder}' folder.", folder=ctx.folder_label(values[name])))
            values[name] = path
        steps = [Step(render_argv(t, values), launch=launch) for t in argv]
        if WINDOWS:
            for step in steps:
                step.argv[0] = windows_program(step.argv[0], getattr(ctx, "environ", None))
        return steps

    texts = {"title": title, "description": description}
    if preview:
        texts["preview"] = preview
    if done:
        texts["done"] = done
    action = Action(action_id, "", "", list(params.values()), risk,
                    preview=lambda p, ctx: _("This will run: {command}",
                                             command=" ; ".join(shlex.join(s.argv) for s in plan(p, ctx, None))),
                    plan=plan, launch=launch, mechanism=" ; ".join(shlex.join(t) for t in argv),
                    verified=N_("defined by the user; not checked by nlsh"), prompt=prompt or description["en"],
                    source=path, texts=texts)
    return action


class Loader:
    """Registry(extra=Loader(...).load): reads the directories again whenever a file
    in them changed (name, size, time, owner or mode)."""

    def __init__(self, dirs=None, make_folder_param=None):
        self.dirs = dirs
        self.make_folder_param = make_folder_param
        self._cache = None              # (signature, actions, errors)

    def _dirs(self):
        return self.dirs if self.dirs is not None else default_dirs()

    def _files(self):
        """[(path, lstat or None, error)] in load order, and the signature."""
        out, sig = [], []
        for directory, _kind in self._dirs():
            try:
                dst = os.stat(directory)
            except OSError:
                continue
            if WINDOWS:          # owner and access list instead of uid and mode bits
                problem = acl_problem(directory)
                sig.append((directory, dst.st_mtime_ns, problem))
                if problem:
                    out.append((directory, None, _("the directory is not safe ({problem}); its actions are not "
                                                   "loaded", problem=problem)))
                    continue
            else:
                sig.append((directory, dst.st_mtime_ns, dst.st_uid, dst.st_mode))
            if not WINDOWS and not _safe_owner(dst):
                out.append((directory, None, _("the directory belongs to someone else or is writable by others; "
                                               "its actions are not loaded")))
                continue
            try:
                names = sorted(n for n in os.listdir(directory) if n.endswith(".toml"))
            except OSError as exc:
                out.append((directory, None, exc.strerror or str(exc)))
                continue
            for name in names:
                path = os.path.join(directory, name)
                try:
                    st = os.stat(path)
                    lst = os.lstat(path)
                except OSError as exc:
                    out.append((path, None, exc.strerror or str(exc)))
                    continue
                if WINDOWS:
                    link = stat.S_ISLNK(lst.st_mode) or getattr(lst, "st_file_attributes", 0) & 0x400   # reparse point
                    problem = _("it is a link") if link else acl_problem(path)
                    sig.append((path, st.st_mtime_ns, st.st_size, problem))
                    out.append((path, (st, lst), "") if not problem else
                               (path, None, _("not loaded: {problem}.", problem=problem)))
                    continue
                sig.append((path, st.st_mtime_ns, st.st_size, st.st_uid, st.st_mode, lst.st_uid, lst.st_mode))
                out.append((path, (st, lst), ""))
        return out, tuple(sig)

    def load(self, builtin_ids, previous=None):
        """(signature, [Action], [error text])."""
        files, signature = self._files()
        if self._cache is not None and self._cache[0] == signature:
            return self._cache
        actions, errors, taken = [], [], set(builtin_ids)
        for path, stats, error in files:
            if error:
                errors.append(f"{path}: {error}")
                continue
            st, lst = stats
            uid = os.getuid() if hasattr(os, "getuid") else 0
            if not stat.S_ISREG(st.st_mode) or (not WINDOWS and (not _safe_owner(st) or lst.st_uid not in (0, uid))):
                errors.append(_("{path}: not loaded: the file must belong to you or root and must not be writable "
                                "by others.", path=path))
                continue
            if st.st_size > MAX_FILE:
                errors.append(_("{path}: not loaded: larger than {n} KiB.", path=path, n=MAX_FILE // 1024))
                continue
            if len(actions) >= MAX_ACTIONS:
                errors.append(_("{path}: not loaded: at most {n} user-defined actions.", path=path, n=MAX_ACTIONS))
                continue
            try:
                if tomllib is None:
                    raise PluginError(_("Python 3.11+ is needed to read it."))
                with open(path, "rb") as fh:
                    data = tomllib.load(fh)
                action = parse(data, path, self.make_folder_param, taken)
            except PluginError as exc:
                errors.append(f"{path}: {exc}")
                continue
            except (OSError, ValueError) as exc:
                errors.append(f"{path}: {exc}")
                continue
            taken.add(action.id)
            actions.append(action)
        self._cache = (signature, actions, errors)
        return self._cache
