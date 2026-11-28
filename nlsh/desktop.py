"""The initial desktop actions for Ubuntu 24.04 LTS (GNOME 46, Wayland) and the
system lookups they need (XDG user directories, installed applications).

Each action records its mechanism and how sure we are that it is right on stock
Ubuntu 24.04 ("verified" field). Sources: gsettings-desktop-schemas 46.1 (as
installed here), gnome-settings-daemon / gnome-shell / gnome-session 46.0 and
wireplumber 0.4.17 sources (the versions noble ships).

Texts for people are English (N_() here, translated when shown); each `prompt=`
is the fixed text the action selector model is told (see nlsh/act.py), which
stays as it was tuned whatever the user-interface language.
"""

import os
import re
import shlex
import shutil
import threading
import time

from . import i18n
from .actions import (CONFIRM, SAFE, Action, ActionError, Bool, Choice, Dynamic, Extension, Int,
                      Option, Registry, Step, Text, Url, count_files, extensions_of, kind_label, named_files,
                      shell_words)
from .i18n import N_, _, _n

# --- XDG user directories -------------------------------------------------------------

# key, XDG_<NAME>_DIR, generic label (shown translated: Ubuntu's Turkish folder names
# in Turkish) for when the folder is missing, default English folder name
USER_DIRS = [
    ("desktop", "DESKTOP", N_("Desktop"), "Desktop"),
    ("documents", "DOCUMENTS", N_("Documents"), "Documents"),
    ("downloads", "DOWNLOAD", N_("Downloads"), "Downloads"),
    ("music", "MUSIC", N_("Music"), "Music"),
    ("pictures", "PICTURES", N_("Pictures"), "Pictures"),
    ("videos", "VIDEOS", N_("Videos"), "Videos"),
    ("templates", "TEMPLATES", N_("Templates"), "Templates"),
    ("public", "PUBLICSHARE", N_("Public"), "Public"),
]
_DIR_LABELS = {k: lb for k, _xdg, lb, _default in USER_DIRS}
HOME_LABEL = N_("Home folder")
TRASH_LABEL = N_("Trash")
_LINE_RE = re.compile(r'^\s*XDG_([A-Z]+)_DIR\s*=\s*"(.*)"\s*$')

MAX_FILES = 500


DEFAULT_SEARCH_URL = "https://duckduckgo.com/?q={query}"


class SystemContext:
    """Reads the parts of the system that actions depend on. `environ` is
    injectable so tests use a throw-away HOME and data directories; `root` is where
    /proc, /sys and /etc are read from (a fixture directory in tests)."""

    def __init__(self, environ=None, apps_ttl=15.0, root="/", search_url=DEFAULT_SEARCH_URL):
        self.environ = os.environ if environ is None else environ
        self.apps_ttl = apps_ttl
        self.root = root
        self.search_url = search_url
        self._apps = None
        self._apps_at = 0.0
        self._lock = threading.Lock()

    @property
    def home(self):
        return self.environ.get("HOME") or os.path.expanduser("~")

    @property
    def uid(self):
        return os.getuid() if hasattr(os, "getuid") else 0

    def sys_path(self, path):
        """/proc/..., /sys/..., /etc/... under `root`."""
        return os.path.join(self.root, path.lstrip("/"))

    def data_home(self):
        return self.environ.get("XDG_DATA_HOME") or os.path.join(self.home, ".local", "share")

    def state_dir(self):
        """nlsh's own per-user state (the undo journal, reminders)."""
        base = self.environ.get("XDG_STATE_HOME") or os.path.join(self.home, ".local", "state")
        return os.path.join(base, "nlsh")

    def trash_files(self):
        """Entries in the user's trash (the home trash; other disks have their own)."""
        try:
            return sorted(os.listdir(os.path.join(self.data_home(), "Trash", "files")))
        except OSError:
            return []

    def running(self, name):
        """Does this user run a process whose name (comm, at most 15 characters) is `name`?"""
        proc = self.sys_path("/proc")
        try:
            pids = [p for p in os.listdir(proc) if p.isdigit()]
        except OSError:
            return False
        for pid in pids:
            try:
                with open(os.path.join(proc, pid, "comm"), encoding="utf-8", errors="replace") as fh:
                    if fh.read().strip() != name:
                        continue
                with open(os.path.join(proc, pid, "status"), encoding="utf-8", errors="replace") as fh:
                    for line in fh:
                        if line.startswith("Uid:"):
                            if line.split()[1] == str(self.uid):
                                return True
                            break
            except (OSError, IndexError):
                continue
        return False

    def _config_home(self):
        return self.environ.get("XDG_CONFIG_HOME") or os.path.join(self.home, ".config")

    def user_dirs(self):
        """{key: absolute path} of XDG user directories that exist (and are not $HOME,
        which is how a disabled directory is written)."""
        configured = {}
        try:
            with open(os.path.join(self._config_home(), "user-dirs.dirs"), encoding="utf-8") as fh:
                for line in fh:
                    m = _LINE_RE.match(line)
                    if not m:
                        continue
                    value = m.group(2).replace('\\"', '"').replace("\\\\", "\\")
                    if value == "$HOME" or value == "$HOME/":
                        configured[m.group(1)] = None
                    elif value.startswith("$HOME/"):
                        configured[m.group(1)] = os.path.join(self.home, value[6:])
                    elif value.startswith("/"):
                        configured[m.group(1)] = value
        except OSError:
            pass
        result = {}
        home = os.path.realpath(self.home)
        for key, xdg, _label, default in USER_DIRS:
            # Not in user-dirs.dirs: xdg-user-dirs' English default. None: disabled.
            path = configured[xdg] if xdg in configured else os.path.join(self.home, default)
            if path and os.path.isdir(path) and os.path.realpath(path) != home:
                result[key] = os.path.normpath(path)
        return result

    def folder_path(self, key):
        if key == "home":
            return self.home
        return self.user_dirs().get(key)

    def folder_label(self, key):
        """A user directory's real name on this system; otherwise (home, trash, a
        missing directory) a generic label in the user-interface language."""
        if key == "home":
            return _(HOME_LABEL)
        if key == "trash":
            return _(TRASH_LABEL)
        path = self.user_dirs().get(key)
        if path:
            return os.path.basename(path)
        return _(_DIR_LABELS[key]) if key in _DIR_LABELS else key

    # -- applications ------------------------------------------------------------------
    def data_dirs(self):
        data_home = self.environ.get("XDG_DATA_HOME") or os.path.join(self.home, ".local", "share")
        dirs = [data_home]
        configured = self.environ.get("XDG_DATA_DIRS")
        if configured:
            dirs += [d for d in configured.split(":") if d]
        else:
            # The GNOME session normally sets XDG_DATA_DIRS (snapd and flatpak add
            # their export directories through systemd environment generators).
            dirs += ["/usr/local/share", "/usr/share", "/var/lib/snapd/desktop",
                     "/var/lib/flatpak/exports/share",
                     os.path.join(data_home, "flatpak", "exports", "share")]
        seen, out = set(), []
        for d in dirs:
            if d not in seen:
                seen.add(d)
                out.append(d)
        return out

    def apps(self):
        with self._lock:
            now = time.monotonic()
            if self._apps is None or now - self._apps_at > self.apps_ttl:
                self._apps = scan_applications(self.data_dirs(), self.environ)
                self._apps_at = now
            return self._apps


def _unescape(value):
    return (value.replace("\\s", " ").replace("\\n", " ").replace("\\t", " ")
            .replace("\\r", "").replace("\\\\", "\\"))


def read_desktop_entry(path):
    """Key -> value of the [Desktop Entry] group (first occurrence wins)."""
    data = {}
    group = None
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            for raw in fh:
                line = raw.strip()
                if not line or line.startswith("#"):
                    continue
                if line.startswith("[") and line.endswith("]"):
                    group = line[1:-1]
                    continue
                if group != "Desktop Entry" or "=" not in line:
                    continue
                key, value = line.split("=", 1)
                data.setdefault(key.strip(), _unescape(value.strip()))
    except OSError:
        return {}
    return data


def _list(value):
    return [x.strip() for x in (value or "").split(";") if x.strip()]


def _exec_name(exec_line):
    try:
        parts = shlex.split(exec_line)
    except ValueError:
        parts = exec_line.split()
    while parts and (parts[0] == "env" or re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", parts[0])):
        parts.pop(0)
    if not parts:
        return ""
    name = os.path.basename(parts[0])
    return "" if name in ("flatpak", "sh", "bash", "env", "python3", "snap") else name


def scan_applications(data_dirs, environ):
    """Visible applications as Options (value = desktop-file id), following the
    desktop entry spec's precedence: the first directory that has an id wins,
    including a Hidden=true override that removes an application."""
    desktops = {d.lower() for d in (environ.get("XDG_CURRENT_DESKTOP") or "ubuntu:GNOME").split(":") if d}
    search_path = environ.get("PATH") or os.defpath
    # Names for people in each user-interface language (Option.shown()); the label
    # the model is shown stays the Turkish name, as the action prompt was tuned.
    ui_languages = [code for code in i18n.available() if code != i18n.SOURCE]
    seen = set()
    apps = []
    for base in data_dirs:
        root = os.path.join(base, "applications")
        if not os.path.isdir(root):
            continue
        for dirpath, dirnames, filenames in os.walk(root):
            dirnames.sort()
            for fname in sorted(filenames):
                if not fname.endswith(".desktop"):
                    continue
                path = os.path.join(dirpath, fname)
                app_id = os.path.relpath(path, root)[:-len(".desktop")].replace(os.sep, "-")
                if app_id in seen:
                    continue
                seen.add(app_id)
                entry = read_desktop_entry(path)
                if entry.get("Type") != "Application":
                    continue
                if entry.get("NoDisplay", "").lower() == "true" or entry.get("Hidden", "").lower() == "true":
                    continue
                only = {d.lower() for d in _list(entry.get("OnlyShowIn"))}
                if only and not only & desktops:
                    continue
                if {d.lower() for d in _list(entry.get("NotShowIn"))} & desktops:
                    continue
                try_exec = entry.get("TryExec")
                if try_exec and not (os.path.isabs(try_exec) and os.access(try_exec, os.X_OK)) \
                        and not shutil.which(try_exec, path=search_path):
                    continue
                if not entry.get("Exec") and entry.get("DBusActivatable", "").lower() != "true":
                    continue
                name = entry.get("Name") or app_id
                name_tr = entry.get("Name[tr]") or ""
                names = [n for n in (name, name_tr, entry.get("GenericName"), entry.get("GenericName[tr]"),
                                     entry.get("X-GNOME-FullName"), entry.get("X-GNOME-FullName[tr]"),
                                     app_id, _exec_name(entry.get("Exec", ""))) if n]
                keywords = _list(entry.get("Keywords")) + _list(entry.get("Keywords[tr]"))
                if keywords:
                    names.append(" ".join(keywords))
                shown = {i18n.SOURCE: name}
                shown.update((code, entry.get(f"Name[{code}]") or name) for code in ui_languages)
                apps.append(Option(app_id, name_tr or name, names,
                                   {"path": path, "id": app_id, "name": name,
                                    "exec": _exec_name(entry.get("Exec", ""))},
                                   labels=shown))
    labels = {}
    for opt in apps:
        labels.setdefault(opt.label, []).append(opt)
    for label, group in labels.items():
        if len(group) > 1:
            for opt in group:
                opt.label = f"{label} ({opt.value})"
    for code in [i18n.SOURCE] + ui_languages:      # the same for the names people see
        same = {}
        for opt in apps:
            same.setdefault(opt.labels[code], []).append(opt)
        for label, group in same.items():
            if len(group) > 1:
                for opt in group:
                    opt.labels[code] = f"{label} ({opt.value})"
    apps.sort(key=lambda o: o.label.lower())
    return apps


# --- small builders ----------------------------------------------------------------------

def _onoff(will_on, will_off, was_on, was_off):
    """Preview and done message of an action with an "on" Bool (N_() messages)."""
    preview = lambda p, c: _(will_on if p["on"] else will_off)
    done = lambda p, c: _(was_on if p["on"] else was_off)
    return preview, done


def _gdbus(dest, path, method, *args):
    return ["gdbus", "call", "--session", "--dest", dest, "--object-path", path, "--method", method, *args]


_POWER = ("org.gnome.SettingsDaemon.Power", "/org/gnome/SettingsDaemon/Power")
_SCREEN_IFACE = "org.gnome.SettingsDaemon.Power.Screen"


def _yaru_variant(theme, dark):
    """Ubuntu's own Dark Style toggle keeps gtk-theme in step with color-scheme:
    Yaru[-accent][-dark]. Other themes are left alone."""
    m = re.fullmatch(r"Yaru((?:-(?!dark$)[a-z]+)?)(-dark)?", theme or "")
    if not m:
        return None
    return "Yaru" + m.group(1) + ("-dark" if dark else "")


def _theme_plan(p, ctx, runner):
    dark = p["mode"] == "dark"
    steps = [Step(["gsettings", "set", "org.gnome.desktop.interface", "color-scheme",
                   "prefer-dark" if dark else "default"])]
    rc, out, _err = runner.query(["gsettings", "get", "org.gnome.desktop.interface", "gtk-theme"])
    current = out.strip().strip("'\"") if rc == 0 else ""
    new = _yaru_variant(current, dark)
    if new and new != current:
        steps.append(Step(["gsettings", "set", "org.gnome.desktop.interface", "gtk-theme", new]))
    return steps


def _brightness_now(runner):
    rc, out, err = runner.query(_gdbus(*_POWER, "org.freedesktop.DBus.Properties.Get", _SCREEN_IFACE, "Brightness"))
    m = re.search(r"<(?:int32\s+)?(-?\d+)>", out or "")
    if rc != 0 or not m:
        raise ActionError(_("Cannot read the screen brightness (the GNOME power service did not answer)."))
    value = int(m.group(1))
    if value < 0:
        raise ActionError(_("The brightness of this screen cannot be changed (no backlight found)."))
    return value


def _brightness_set_step(level):
    return Step(_gdbus(*_POWER, "org.freedesktop.DBus.Properties.Set", _SCREEN_IFACE, "Brightness",
                       f"<int32 {int(level)}>"))


def _brightness_change(sign):
    def plan(p, ctx, runner):
        now = _brightness_now(runner)
        return [_brightness_set_step(max(1, min(100, now + sign * p["step"])))]
    return plan


def _launch_steps(argv):
    return [Step(argv, launch=True)]


def _app_plan(p, ctx, runner):
    for opt in ctx.apps():
        if opt.value == p["app"]:
            return _launch_steps(["gio", "launch", opt.data["path"]])
    raise ActionError(_("The application no longer seems to be installed."))


def _folder_plan(p, ctx, runner):
    if p["folder"] == "trash":
        return _launch_steps(["gio", "open", "trash:///"])
    return _launch_steps(["gio", "open", ctx.folder_path(p["folder"])])


def _folder_available(value, ctx):
    if value in ("home", "trash"):
        return None
    if ctx.folder_path(value) is None:
        return _("This system has no '{folder}' folder.", folder=ctx.folder_label(value))
    return None


def _matching_files(directory, ext):
    wanted = {"." + e for e in extensions_of(ext)}
    out = []
    try:
        with os.scandir(directory) as it:
            for entry in it:
                if entry.name.startswith("."):
                    continue
                if not entry.is_file(follow_symlinks=False):
                    continue      # no directories, no symlinks
                if os.path.splitext(entry.name)[1].lower() in wanted:
                    out.append(entry.path)
    except OSError as exc:
        raise ActionError(_("Cannot read the folder {path} ({error}).",
                            path=directory, error=exc.strerror or exc)) from None
    return sorted(out, key=lambda s: s.lower())


def _names(paths, limit=5):
    names = ", ".join(os.path.basename(x) for x in paths[:limit])
    more = len(paths) - limit
    if more > 0:
        return _n("{names} and {n} more file", "{names} and {n} more files", more, names=names)
    return names


def _file_job(p, ctx, need_dest=True):
    """(files to handle, files skipped because the target exists) or ActionError."""
    src_dir = ctx.folder_path(p["source"])
    files = _matching_files(src_dir, p["ext"])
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


def _check_transfer(p, ctx):
    if p["source"] == p["dest"]:
        raise ActionError(_("The source and destination folders are the same."))


def _transfer_preview(op):
    def preview(p, ctx):
        todo, conflicts = _file_job(p, ctx)
        fields = dict(files=count_files(len(todo), p["ext"]), source=ctx.folder_label(p["source"]),
                      dest=ctx.folder_label(p["dest"]), names=_names(todo))
        if op == "move":
            text = _("{files} in '{source}' will be moved to '{dest}': {names}.", **fields)
        else:
            text = _("{files} in '{source}' will be copied to '{dest}': {names}.", **fields)
        if conflicts:
            text += " " + _n("{n} file with the same name is already there and will be skipped "
                             "(never overwritten): {names}.",
                             "{n} files with the same name are already there and will be skipped "
                             "(never overwritten): {names}.", len(conflicts), names=_names(conflicts))
        return text
    return preview


def _transfer_plan(op):
    def plan(p, ctx, runner):
        todo, _skipped = _file_job(p, ctx)
        dst_dir = ctx.folder_path(p["dest"])
        return [Step(op=op, src=path, dst=os.path.join(dst_dir, os.path.basename(path))) for path in todo]
    return plan


def _transfer_done(op):
    def done(p, ctx):
        if op == "move":
            return _("The files were moved to '{dest}'.", dest=ctx.folder_label(p["dest"]))
        return _("The files were copied to '{dest}'.", dest=ctx.folder_label(p["dest"]))
    return done


def _trash_preview(p, ctx):
    files, _none = _file_job(p, ctx, need_dest=False)
    return _("{files} in '{source}' will be moved to the trash: {names}.",
             files=count_files(len(files), p["ext"]), source=ctx.folder_label(p["source"]), names=_names(files))


def _trash_plan(p, ctx, runner):
    files, _none = _file_job(p, ctx, need_dest=False)
    return [Step(["gio", "trash", "--", *files])]


def _folder_param(name, description, extra=()):
    # The model is told about folders in nlsh/act.py ("Folders: ..."), not with labels from here.
    choices = [(k, lb) for k, _xdg, lb, _default in USER_DIRS] + list(extra)
    param = Choice(name, description, choices, available=_folder_available,
                   labeler=lambda v, ctx: ctx.folder_label(v))
    param.is_folder = True
    return param


def _app_options(ctx):
    return ctx.apps()


# --- undo: read what an action is about to change, put it back later ---------------------------
# State comes back from the per-user journal (nlsh/journal.py); every value is checked again
# before it goes into an argv.

_IFACE = "org.gnome.desktop.interface"
_SAFE_VALUE = re.compile(r"^[A-Za-z0-9_.+-]{1,64}\Z")      # \Z: "$" would also accept a trailing newline


def _bad_state():
    return ActionError(_("The saved state of this action cannot be used any more."))


def _gsettings_get(runner, schema, key):
    rc, out, _err = runner.query(["gsettings", "get", schema, key])
    return out.strip() if rc == 0 else ""


def _gs_bool(text):
    return {"true": True, "false": False}.get((text or "").strip())


def _gs_str(text):
    m = re.fullmatch(r"'([^'\\]*)'", (text or "").strip())
    return m.group(1) if m else None


def _bool_setting(schema, key):
    """before/revert for one boolean gsettings key."""
    def before(p, ctx, runner):
        value = _gs_bool(_gsettings_get(runner, schema, key))
        return None if value is None else {"value": value}

    def revert(state, ctx, runner):
        value = state.get("value")
        if not isinstance(value, bool):
            raise _bad_state()
        return [Step(["gsettings", "set", schema, key, "true" if value else "false"])], ""
    return {"before": before, "revert": revert}


def _theme_before(p, ctx, runner):
    scheme = _gs_str(_gsettings_get(runner, _IFACE, "color-scheme"))
    if scheme is None:
        return None
    return {"color_scheme": scheme, "gtk_theme": _gs_str(_gsettings_get(runner, _IFACE, "gtk-theme"))}


def _theme_revert(state, ctx, runner):
    scheme, theme = state.get("color_scheme"), state.get("gtk_theme")
    if scheme not in ("default", "prefer-dark", "prefer-light"):
        raise _bad_state()
    steps = [Step(["gsettings", "set", _IFACE, "color-scheme", scheme])]
    if theme is not None:
        if not isinstance(theme, str) or not _SAFE_VALUE.match(theme):
            raise _bad_state()
        steps.append(Step(["gsettings", "set", _IFACE, "gtk-theme", theme]))
    return steps, ""


def _wpctl_state(runner, target):
    rc, out, _err = runner.query(["wpctl", "get-volume", target])
    m = re.search(r"Volume:\s*([0-9]+(?:\.[0-9]+)?)(\s*\[MUTED\])?", out or "")
    if rc != 0 or not m:
        return None
    return {"volume": int(round(float(m.group(1)) * 100)), "muted": bool(m.group(2))}


def _audio_undo(target):
    def before(p, ctx, runner):
        return _wpctl_state(runner, target)

    def revert(state, ctx, runner):
        volume, muted = state.get("volume"), state.get("muted")
        if isinstance(volume, bool) or not isinstance(volume, int) or not 0 <= volume <= 150 \
                or not isinstance(muted, bool):
            raise _bad_state()
        return [Step(["wpctl", "set-volume", target, f"{volume}%"]),
                Step(["wpctl", "set-mute", target, "1" if muted else "0"])], ""
    return {"before": before, "revert": revert}


def _wifi_before(p, ctx, runner):
    rc, out, _err = runner.query(["nmcli", "radio", "wifi"])
    value = {"enabled": True, "disabled": False}.get(out.strip()) if rc == 0 else None
    return None if value is None else {"on": value}


def _wifi_revert(state, ctx, runner):
    if not isinstance(state.get("on"), bool):
        raise _bad_state()
    return [Step(["nmcli", "radio", "wifi", "on" if state["on"] else "off"])], ""


_RFKILL = ("org.gnome.SettingsDaemon.Rfkill", "/org/gnome/SettingsDaemon/Rfkill")


def _bt_before(p, ctx, runner):
    rc, out, _err = runner.query(_gdbus(*_RFKILL, "org.freedesktop.DBus.Properties.Get",
                                        "org.gnome.SettingsDaemon.Rfkill", "BluetoothAirplaneMode"))
    m = re.search(r"<(true|false)>", out or "")
    return {"airplane": m.group(1) == "true"} if rc == 0 and m else None


def _bt_revert(state, ctx, runner):
    if not isinstance(state.get("airplane"), bool):
        raise _bad_state()
    return [Step(_gdbus(*_RFKILL, "org.freedesktop.DBus.Properties.Set", "org.gnome.SettingsDaemon.Rfkill",
                        "BluetoothAirplaneMode", "<true>" if state["airplane"] else "<false>"))], ""


def _brightness_before(p, ctx, runner):
    try:
        return {"level": _brightness_now(runner)}
    except ActionError:
        return None


def _brightness_revert(state, ctx, runner):
    level = state.get("level")
    if isinstance(level, bool) or not isinstance(level, int) or not 1 <= level <= 100:
        raise _bad_state()
    return [_brightness_set_step(level)], ""


def _inside_home(ctx, path):
    if not isinstance(path, str) or not os.path.isabs(path) or "\0" in path:
        return False
    home = os.path.realpath(ctx.home)
    return os.path.realpath(os.path.dirname(path)).startswith(home + os.sep)


def _moved_pairs(result):
    return [(s["src"], s["dst"]) for s in result.get("steps", []) if s.get("op") in ("move", "copy")
            and s.get("rc") == 0]


def _move_after(p, ctx, state, result, steps):
    pairs = _moved_pairs(result)
    return {"moved": [[a, b] for a, b in pairs]} if pairs else None


def _move_revert(state, ctx, runner):
    pairs = state.get("moved")
    if not isinstance(pairs, list):
        raise _bad_state()
    back, left = [], []
    for pair in pairs:
        if not (isinstance(pair, list) and len(pair) == 2 and all(_inside_home(ctx, x) for x in pair)):
            raise _bad_state()
        src, dst = pair
        if os.path.isfile(dst) and not os.path.islink(dst) and not os.path.lexists(src):
            back.append(Step(op="move", src=dst, dst=src))
        else:
            left.append(os.path.basename(dst))
    if not back:
        raise ActionError(_("Nothing can be undone: the files are no longer where they were put, or "
                            "something else is now in their old place."))
    note = _n("{n} file will be moved back: {names}.", "{n} files will be moved back: {names}.", len(back),
              names=_names([s.dst for s in back]))
    if left:
        note += " " + _n("{n} file is skipped (moved again, or its old place is taken): {names}.",
                         "{n} files are skipped (moved again, or their old place is taken): {names}.",
                         len(left), names=", ".join(left[:5]))
    return back, note


def _copy_after(p, ctx, state, result, steps):
    copies = []
    for _src, dst in _moved_pairs(result):
        try:
            st = os.stat(dst)
        except OSError:
            continue
        copies.append({"path": dst, "size": st.st_size, "mtime_ns": st.st_mtime_ns})
    return {"copies": copies} if copies else None


def _copy_revert(state, ctx, runner):
    copies = state.get("copies")
    if not isinstance(copies, list):
        raise _bad_state()
    gone, left = [], []
    for c in copies:
        if not (isinstance(c, dict) and _inside_home(ctx, c.get("path"))):
            raise _bad_state()
        try:
            st = os.lstat(c["path"])
            same = st.st_size == c.get("size") and st.st_mtime_ns == c.get("mtime_ns") and os.path.isfile(c["path"])
        except OSError:
            same = False
        (gone if same else left).append(c["path"])
    if not gone:
        raise ActionError(_("Nothing can be undone: the copies are gone or were changed since."))
    note = _n("{n} copy will be moved to the trash: {names}.", "{n} copies will be moved to the trash: {names}.",
              len(gone), names=_names(gone))
    if left:
        note += " " + _n("{n} copy was changed or removed since and is left alone.",
                         "{n} copies were changed or removed since and are left alone.", len(left))
    return [Step(["gio", "trash", "--", *gone])], note


def _trash_after(p, ctx, state, result, steps):
    files = []
    for s in result.get("steps", []):
        argv = s.get("argv") or []
        if s.get("rc") == 0 and "--" in argv:
            files += argv[argv.index("--") + 1:]
    return {"trashed": files} if files else None


def _trash_revert(state, ctx, runner):
    files = state.get("trashed")
    if not isinstance(files, list) or not all(_inside_home(ctx, f) for f in files):
        raise _bad_state()
    rc, out, _err = runner.query(["gio", "trash", "--list"], timeout=10.0)
    if rc != 0:
        raise ActionError(_("Cannot read the trash (gio trash --list)."))
    where = {}
    for line in out.splitlines():
        uri, _tab, orig = line.partition("\t")
        if uri.startswith("trash:///") and not _CONTROL.search(uri):
            where.setdefault(orig, []).append(uri)
    back, left = [], []
    for f in files:
        uris = where.get(f, [])
        if len(uris) == 1 and not os.path.lexists(f):
            back.append(Step(["gio", "trash", "--restore", uris[0]]))
        else:
            left.append(os.path.basename(f))
    if not back:
        raise ActionError(_("Nothing can be undone: the files are no longer in the trash, or something "
                            "else is now in their old place."))
    note = _n("{n} file will be restored from the trash.", "{n} files will be restored from the trash.", len(back))
    if left:
        note += " " + _n("{n} file is skipped: {names}.", "{n} files are skipped: {names}.", len(left),
                         names=", ".join(left[:5]))
    return back, note


_CONTROL = re.compile(r"[\x00-\x1f\x7f]")


# --- media (MPRIS over D-Bus: no playerctl on a stock Ubuntu desktop) -------------------------

_MPRIS = "org.mpris.MediaPlayer2."
_MPRIS_RE = re.compile(r"'(org\.mpris\.MediaPlayer2\.[A-Za-z0-9_.\-]{1,200})'")
_MEDIA_METHODS = {"play": "Play", "pause": "Pause", "toggle": "PlayPause", "next": "Next", "previous": "Previous"}


def _players(runner):
    """[(bus name, playback status)] of the running MPRIS players."""
    rc, out, _err = runner.query(_gdbus("org.freedesktop.DBus", "/org/freedesktop/DBus",
                                        "org.freedesktop.DBus.ListNames"))
    if rc != 0:
        raise ActionError(_("Cannot reach the session bus (D-Bus)."))
    players = []
    for name in dict.fromkeys(_MPRIS_RE.findall(out)):
        rc, st, _err = runner.query(_gdbus(name, "/org/mpris/MediaPlayer2", "org.freedesktop.DBus.Properties.Get",
                                           "org.mpris.MediaPlayer2.Player", "PlaybackStatus"))
        m = re.search(r"'(Playing|Paused|Stopped)'", st or "")
        players.append((name, m.group(1) if rc == 0 and m else "Stopped"))
    return players


def _media_plan(p, ctx, runner):
    players = _players(runner)
    if not players:
        raise ActionError(_("No media player is running (players and browsers that play media show up here "
                            "through MPRIS)."))
    order = ("Paused", "Playing", "Stopped") if p["op"] == "play" else ("Playing", "Paused", "Stopped")
    name = min(players, key=lambda x: order.index(x[1]))[0]
    return [Step(_gdbus(name, "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player." + _MEDIA_METHODS[p["op"]]))]


_MEDIA_TEXTS = {
    "play": (N_("Playback will start (or resume)."), N_("Playback started.")),
    "pause": (N_("Playback will be paused."), N_("Playback paused.")),
    "toggle": (N_("Playback will be paused or resumed."), N_("Playback paused or resumed.")),
    "next": (N_("The player will skip to the next track."), N_("Skipped to the next track.")),
    "previous": (N_("The player will go back to the previous track."), N_("Went back to the previous track.")),
}


# --- power profile, settings panels, web, trash, applications, keep-awake ---------------------

_PROFILES = ("power-saver", "balanced", "performance")


def _need(runner, program, package):
    if not runner.which(program):
        raise ActionError(_("This needs {program}, which is not installed (package {package}).",
                            program=program, package=package))


def _profile_plan(p, ctx, runner):
    _need(runner, "powerprofilesctl", "power-profiles-daemon")
    return [Step(["powerprofilesctl", "set", p["profile"]])]


def _profile_before(p, ctx, runner):
    rc, out, _err = runner.query(["powerprofilesctl", "get"])
    return {"profile": out.strip()} if rc == 0 and out.strip() in _PROFILES else None


def _profile_revert(state, ctx, runner):
    if state.get("profile") not in _PROFILES:
        raise _bad_state()
    return [Step(["powerprofilesctl", "set", state["profile"]])], ""


# value -> (gnome-control-center arguments, label for people, label the model is shown)
_PANELS = {
    "wifi": (["wifi"], N_("Wi-Fi"), "Wi-Fi"),
    "network": (["network"], N_("Network"), "Ağ (kablolu, VPN, vekil)"),
    "bluetooth": (["bluetooth"], N_("Bluetooth"), "Bluetooth"),
    "display": (["display"], N_("Displays"), "Ekranlar (çözünürlük, ölçek)"),
    "sound": (["sound"], N_("Sound"), "Ses"),
    "power": (["power"], N_("Power"), "Güç"),
    "keyboard": (["keyboard"], N_("Keyboard"), "Klavye ve kısayollar"),
    "mouse": (["mouse"], N_("Mouse & Touchpad"), "Fare ve dokunmatik yüzey"),
    "appearance": (["background"], N_("Appearance"), "Görünüm ve arka plan"),
    "notifications": (["notifications"], N_("Notifications"), "Bildirimler"),
    "privacy": (["privacy"], N_("Privacy & Security"), "Gizlilik ve güvenlik"),
    "printers": (["printers"], N_("Printers"), "Yazıcılar"),
    "apps": (["applications"], N_("Apps"), "Uygulamalar (izinler, varsayılanlar)"),
    "accounts": (["online-accounts"], N_("Online Accounts"), "Çevrimiçi hesaplar"),
    "sharing": (["sharing"], N_("Sharing"), "Paylaşım"),
    "accessibility": (["universal-access"], N_("Accessibility"), "Erişilebilirlik"),
    "dock": (["ubuntu"], N_("Ubuntu Desktop"), "Ubuntu masaüstü (rıhtım)"),
    "about": (["system", "about"], N_("About"), "Hakkında (sistem bilgisi)"),
    "datetime": (["system", "datetime"], N_("Date & Time"), "Tarih ve saat"),
    "region": (["system", "region"], N_("Region & Language"), "Bölge ve dil"),
    "users": (["system", "users"], N_("Users"), "Kullanıcılar"),
}


def _settings_plan(p, ctx, runner):
    return _launch_steps(["gnome-control-center", *_PANELS[p["panel"]][0]])


def _search_url(p, ctx):
    from urllib.parse import quote_plus
    return ctx.search_url.replace("{query}", quote_plus(p["query"]))


def _trash_empty_preview(p, ctx):
    n = len(ctx.trash_files())
    if not n:
        raise ActionError(_("The trash is already empty."))
    return _n("The trash will be emptied: {n} item will be deleted permanently.",
              "The trash will be emptied: {n} items will be deleted permanently.", n)


def _trash_empty_plan(p, ctx, runner):
    _trash_empty_preview(p, ctx)
    return [Step(["gio", "trash", "--empty"])]


def _process_name(ctx, app_id):
    for opt in ctx.apps():
        if opt.value == app_id:
            name = (opt.data or {}).get("exec") or ""
            if not re.fullmatch(r"[A-Za-z0-9_.+-]{1,64}", name):
                raise ActionError(_("Cannot tell which program belongs to '{app}'.", app=opt.shown()))
            return name[:15], opt.shown()        # the kernel keeps 15 characters of a process name
    raise ActionError(_("The application no longer seems to be installed."))


def _close_preview(p, ctx):
    name, shown = _process_name(ctx, p["app"])
    if not ctx.running(name):
        raise ActionError(_("'{app}' does not seem to be running.", app=shown))
    return _("'{app}' will be closed; unsaved work in it may be lost.", app=shown)


def _close_plan(p, ctx, runner):
    name, _shown = _process_name(ctx, p["app"])
    return [Step(["pkill", "-TERM", "-u", str(ctx.uid), "-x", name])]


_AWAKE_UNIT = "nlsh-keep-awake.service"


def _awake_active(runner):
    rc, out, _err = runner.query(["systemctl", "--user", "is-active", _AWAKE_UNIT])
    return out.strip() in ("active", "activating")


def _awake_start(minutes):
    argv = ["systemd-run", "--user", "--unit=" + _AWAKE_UNIT, "--collect", "--quiet",
            "--description=nlsh: keep the computer awake"]
    if minutes:
        argv.append(f"--property=RuntimeMaxSec={minutes * 60}")
    return Step(argv + ["--", "gnome-session-inhibit", "--app-id", "nlsh", "--reason", "nlsh: keep awake",
                        "--inhibit", "idle:suspend", "--inhibit-only"])


def _awake_plan(p, ctx, runner):
    active = _awake_active(runner)
    if not p["on"]:
        if not active:
            raise ActionError(_("Keep-awake is not on."))
        return [Step(["systemctl", "--user", "stop", _AWAKE_UNIT])]
    _need(runner, "gnome-session-inhibit", "gnome-session-bin")
    steps = [Step(["systemctl", "--user", "stop", _AWAKE_UNIT])] if active else []
    return steps + [_awake_start(p["minutes"])]


def _awake_preview(p, ctx):
    if not p["on"]:
        return _("The computer may go to sleep and dim the screen again.")
    if p["minutes"]:
        return _n("The computer will stay awake (no screen blanking, no automatic suspend) for {n} minute.",
                  "The computer will stay awake (no screen blanking, no automatic suspend) for {n} minutes.",
                  p["minutes"])
    return _("The computer will stay awake (no screen blanking, no automatic suspend) until you turn it off "
             "or log out.")


def _awake_before(p, ctx, runner):
    return {"active": _awake_active(runner)}


def _awake_revert(state, ctx, runner):
    if not isinstance(state.get("active"), bool):
        raise _bad_state()
    now = _awake_active(runner)
    if state["active"] and not now:
        return [_awake_start(0)], ""
    if not state["active"] and now:
        return [Step(["systemctl", "--user", "stop", _AWAKE_UNIT])], ""
    raise ActionError(_("Nothing to undo: keep-awake is already as it was."))


# --- the registry ----------------------------------------------------------------------------

def _on_param():
    return Bool("on", N_("true: turn on, false: turn off"), prompt="true: aç, false: kapat")


def build_actions():
    # Each action: English texts for people (N_(), translated when shown) and, as
    # prompt=, the exact text the model was tuned with (nlsh/act.py).
    A = []
    A.append(Action(
        "wifi_set", N_("Wi-Fi"), N_("Turns Wi-Fi (the wireless network) on or off."),
        [_on_param()], SAFE,
        *_onoff(N_("Wi-Fi will be turned on."), N_("Wi-Fi will be turned off."),
                N_("Wi-Fi was turned on."), N_("Wi-Fi was turned off.")),
        argv=[["nmcli", "radio", "wifi", "{on|on|off}"]],
        mechanism=N_("nmcli radio wifi on|off (NetworkManager; polkit allows it for the active local session)"),
        verified=N_("documented, not run"), before=_wifi_before, revert=_wifi_revert,
        prompt="Wi-Fi'ı (kablosuz ağı) açar veya kapatır."))
    A.append(Action(
        "bluetooth_set", N_("Bluetooth"), N_("Turns Bluetooth on or off."),
        [_on_param()], SAFE,
        *_onoff(N_("Bluetooth will be turned on."), N_("Bluetooth will be turned off."),
                N_("Bluetooth was turned on."), N_("Bluetooth was turned off.")),
        argv=[_gdbus("org.gnome.SettingsDaemon.Rfkill", "/org/gnome/SettingsDaemon/Rfkill",
                     "org.freedesktop.DBus.Properties.Set", "org.gnome.SettingsDaemon.Rfkill",
                     "BluetoothAirplaneMode", "<{on|false|true}>")],
        mechanism=N_("gdbus: gsd-rfkill BluetoothAirplaneMode (the same property as the GNOME 46 "
                     "quick settings toggle)"),
        verified=N_("checked in the source (gsd 46.0, gnome-shell 46.0), not run"),
        before=_bt_before, revert=_bt_revert,
        prompt="Bluetooth'u açar veya kapatır."))
    A.append(Action(
        "theme_set", N_("Theme"), N_("Switches the desktop between the dark and the light theme (dark mode)."),
        [Choice("mode", N_("dark: dark theme, light: light theme"), [("dark", N_("dark")), ("light", N_("light"))],
                prompt="dark: koyu tema, light: açık tema", prompt_labels={"dark": "koyu", "light": "açık"})],
        SAFE,
        lambda p, c: _("The dark theme will be applied.") if p["mode"] == "dark"
        else _("The light theme will be applied."),
        lambda p, c: _("The dark theme was applied.") if p["mode"] == "dark" else _("The light theme was applied."),
        plan=_theme_plan, before=_theme_before, revert=_theme_revert,
        mechanism=N_("gsettings org.gnome.desktop.interface color-scheme (+ the Yaru gtk-theme -dark suffix, "
                     "like Ubuntu's own toggle)"),
        verified=N_("key checked in the schema (gsettings-desktop-schemas 46.1); Yaru mapping from Ubuntu's "
                    "patch, not run"),
        prompt="Masaüstü temasını koyu veya açık yapar (karanlık mod)."))
    A.append(Action(
        "volume_set", N_("Volume"), N_("Sets the volume to the given percentage."),
        [Int("level", N_("percent, 0-100"), 0, 100)], SAFE,
        N_("The volume will be set to {level}%."), N_("The volume was set to {level}%."),
        argv=[["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "{level}%"],
              ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"]],
        mechanism="wpctl set-volume @DEFAULT_AUDIO_SINK@ N% + set-mute 0 (PipeWire/WirePlumber)",
        verified=N_("checked in the source (wireplumber 0.4.17 wpctl), not run"),
        **_audio_undo("@DEFAULT_AUDIO_SINK@"),
        prompt="Ses düzeyini verilen yüzdeye ayarlar."))
    A.append(Action(
        "volume_up", N_("Volume up"), N_("Turns the volume up a little (and unmutes)."),
        [Int("step", N_("how many points, default 10"), 1, 50, default=10)], SAFE,
        N_("The volume will be turned up by {step}%."), N_("The volume was turned up by {step}%."),
        argv=[["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "{step}%+"],
              ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"]],
        mechanism=N_("wpctl set-volume -l 1.0 @DEFAULT_AUDIO_SINK@ N%+ (at most 100%)"),
        verified=N_("checked in the source (wireplumber 0.4.17 wpctl), not run"),
        **_audio_undo("@DEFAULT_AUDIO_SINK@"),
        prompt="Sesi biraz yükseltir (açar)."))
    A.append(Action(
        "volume_down", N_("Volume down"), N_("Turns the volume down a little."),
        [Int("step", N_("how many points, default 10"), 1, 50, default=10)], SAFE,
        N_("The volume will be turned down by {step}%."), N_("The volume was turned down by {step}%."),
        argv=[["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "{step}%-"]],
        mechanism="wpctl set-volume @DEFAULT_AUDIO_SINK@ N%-",
        verified=N_("checked in the source (wireplumber 0.4.17 wpctl), not run"),
        **_audio_undo("@DEFAULT_AUDIO_SINK@"),
        prompt="Sesi biraz kısar."))
    A.append(Action(
        "volume_mute", N_("Mute"), N_("Mutes the sound completely, or unmutes it."),
        [Bool("mute", N_("true: mute, false: unmute"), prompt="true: sessize al, false: sesi geri aç")], SAFE,
        lambda p, c: _("The sound will be muted.") if p["mute"] else _("The sound will be unmuted."),
        lambda p, c: _("The sound was muted.") if p["mute"] else _("The sound was unmuted."),
        argv=[["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "{mute|1|0}"]],
        mechanism="wpctl set-mute @DEFAULT_AUDIO_SINK@ 1|0",
        verified=N_("checked in the source (wireplumber 0.4.17 wpctl), not run"),
        **_audio_undo("@DEFAULT_AUDIO_SINK@"),
        prompt="Sesi tamamen kapatır (sessiz) veya sessiz modu kaldırır."))
    A.append(Action(
        "brightness_set", N_("Brightness"), N_("Sets the screen brightness to the given percentage."),
        [Int("level", N_("percent, 1-100"), 1, 100)], SAFE,
        N_("The screen brightness will be set to {level}%."), N_("The screen brightness was set to {level}%."),
        argv=[_gdbus(*_POWER, "org.freedesktop.DBus.Properties.Set", _SCREEN_IFACE, "Brightness",
                     "<int32 {level}>")],
        mechanism=N_("gdbus: gsd-power org.gnome.SettingsDaemon.Power.Screen Brightness (the same as the "
                     "GNOME 46 slider)"),
        verified=N_("checked in the source (gsd 46.0; removed in GNOME 49), not run; does not work on "
                    "external monitors"),
        before=_brightness_before, revert=_brightness_revert,
        prompt="Ekran parlaklığını verilen yüzdeye ayarlar."))
    A.append(Action(
        "brightness_up", N_("Brightness up"), N_("Makes the screen a little brighter."),
        [Int("step", N_("how many points, default 10"), 1, 100, default=10)], SAFE,
        N_("The screen brightness will be raised by {step}%."), N_("The screen brightness was raised."),
        plan=_brightness_change(+1),
        mechanism=N_("gdbus: read Brightness, add N, write it (gsd-power)"),
        verified=N_("checked in the source (gsd 46.0), not run"),
        before=_brightness_before, revert=_brightness_revert,
        prompt="Ekranı biraz aydınlatır."))
    A.append(Action(
        "brightness_down", N_("Brightness down"), N_("Makes the screen a little darker."),
        [Int("step", N_("how many points, default 10"), 1, 100, default=10)], SAFE,
        N_("The screen brightness will be lowered by {step}%."), N_("The screen brightness was lowered."),
        plan=_brightness_change(-1),
        mechanism=N_("gdbus: read Brightness, subtract N, write it (at least 1%)"),
        verified=N_("checked in the source (gsd 46.0), not run"),
        before=_brightness_before, revert=_brightness_revert,
        prompt="Ekranı biraz karartır."))
    A.append(Action(
        "dnd_set", N_("Do Not Disturb"),
        N_("Do Not Disturb mode: when on, notifications are silenced; when off, they are shown again."),
        [Bool("on", N_("true: silence notifications, false: show notifications again"),
              prompt="true: bildirimleri sustur, false: bildirimleri yeniden göster")], SAFE,
        *_onoff(N_("Do Not Disturb will be turned on."), N_("Do Not Disturb will be turned off."),
                N_("Do Not Disturb was turned on."), N_("Do Not Disturb was turned off.")),
        argv=[["gsettings", "set", "org.gnome.desktop.notifications", "show-banners", "{on|false|true}"]],
        mechanism=N_("gsettings org.gnome.desktop.notifications show-banners (inverted: on = false)"),
        verified=N_("key checked in the schema (gsettings-desktop-schemas 46.1), not run"),
        **_bool_setting("org.gnome.desktop.notifications", "show-banners"),
        prompt="Rahatsız Etmeyin kipi: açınca bildirimler susturulur, kapatınca bildirimler yeniden gösterilir."))
    A.append(Action(
        "night_light_set", N_("Night Light"), N_("Turns Night Light (the blue light filter) on or off."),
        [_on_param()], SAFE,
        *_onoff(N_("Night Light will be turned on."), N_("Night Light will be turned off."),
                N_("Night Light was turned on."), N_("Night Light was turned off.")),
        argv=[["gsettings", "set", "org.gnome.settings-daemon.plugins.color", "night-light-enabled", "{on}"]],
        mechanism=N_("gsettings org.gnome.settings-daemon.plugins.color night-light-enabled (follows the schedule)"),
        verified=N_("schema checked in the source (gsd 46.0), not run"),
        **_bool_setting("org.gnome.settings-daemon.plugins.color", "night-light-enabled"),
        prompt="Gece ışığını (mavi ışık filtresi) açar veya kapatır."))
    A.append(Action(
        "screen_lock", N_("Lock screen"), N_("Locks the screen."), [], SAFE,
        N_("The screen will be locked."), N_("The screen was locked."),
        argv=[_gdbus("org.gnome.ScreenSaver", "/org/gnome/ScreenSaver", "org.gnome.ScreenSaver.Lock")],
        mechanism=N_("gdbus: org.gnome.ScreenSaver.Lock (gnome-shell; also works from outside the session)"),
        verified=N_("checked in the source (gnome-shell 46.0), not run"),
        prompt="Ekranı kilitler."))
    A.append(Action(
        "app_open", N_("Open application"), N_("Starts an installed application (one of the listed names)."),
        [Dynamic("app", N_("installed application name, from the list"), _app_options, what="application")],
        SAFE,
        N_("'{app}' will be opened."), N_("'{app}' was started."),
        plan=_app_plan, launch=True,
        mechanism=N_("gio launch <.desktop file> (through systemd-run --user --scope under systemd)"),
        verified=N_("gio launch run here (GLib 2.80); not run in a GNOME session"),
        prompt="Kurulu bir uygulamayı başlatır (listedeki adlardan biri)."))
    A.append(Action(
        "folder_open", N_("Open folder"),
        N_("Opens a known folder (Desktop, Documents, Downloads, the home folder, the trash...) "
           "in the file manager."),
        [_folder_param("folder", N_("folder"), extra=[("home", HOME_LABEL), ("trash", TRASH_LABEL)])], SAFE,
        N_("The folder '{folder}' will be opened."), N_("The folder '{folder}' was opened."),
        plan=_folder_plan, launch=True,
        mechanism=N_("gio open <folder> (the default file manager; trash: trash:///)"),
        verified=N_("documented, not run"),
        prompt="Bilinen bir klasörü (Masaüstü, Belgeler, İndirilenler, ev klasörü, çöp kutusu...) "
               "dosya yöneticisinde açar."))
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
            CONFIRM, _transfer_preview(op), _transfer_done(op),
            plan=_transfer_plan(op), check=_check_transfer, by_type=True,
            after=_move_after if op == "move" else _copy_after,
            revert=_move_revert if op == "move" else _copy_revert,
            mechanism=N_("Python inside nlsh: link+unlink / copy with exclusive create; skipped when the target "
                         "exists, never overwritten"),
            verified=N_("tested here with real files (temporary HOME)"),
            prompt=prompt))
    A.append(Action(
        "files_trash", N_("Move to trash"), N_("Moves the files of a given type from a folder to the trash."),
        [_folder_param("source", N_("folder")),
         Extension("ext", N_("file extension (e.g. tmp, log) or group: images, videos, audio, documents, "
                             "archives"))],
        CONFIRM, _trash_preview, lambda p, c: _("The files were moved to the trash."),
        plan=_trash_plan, by_type=True, after=_trash_after, revert=_trash_revert,
        mechanism=N_("gio trash -- <files> (can be undone)"),
        verified=N_("gio trash run here (GLib 2.80) on temporary files"),
        prompt="Bir klasördeki belirli türdeki dosyaları çöp kutusuna atar."))
    A.append(Action(
        "suspend", N_("Suspend"), N_("Puts the computer to sleep (suspend)."), [], CONFIRM,
        N_("The computer will go to sleep."), N_("Going to sleep."),
        argv=[["systemctl", "suspend"]],
        mechanism=N_("systemctl suspend (logind; polkit: the active session)"),
        verified=N_("documented, not run (polkit 124 ties services to the user's graphical session)"),
        prompt="Bilgisayarı uyku (askıya alma) moduna geçirir."))
    A.append(Action(
        "reboot", N_("Restart"), N_("Restarts the computer."), [], CONFIRM,
        N_("The computer will restart; unsaved work may be lost."), N_("Restarting."),
        argv=[["systemctl", "reboot"]],
        mechanism=N_("systemctl reboot (logind; asks for a password when another user is logged in)"),
        verified=N_("documented, not run"),
        prompt="Bilgisayarı yeniden başlatır."))
    A.append(Action(
        "poweroff", N_("Power off"), N_("Shuts the computer down."), [], CONFIRM,
        N_("The computer will shut down; unsaved work may be lost."), N_("Shutting down."),
        argv=[["systemctl", "poweroff"]],
        mechanism=N_("systemctl poweroff (logind; asks for a password when another user is logged in)"),
        verified=N_("documented, not run"),
        prompt="Bilgisayarı kapatır."))
    A += build_more_actions()
    return A


def build_more_actions():
    """0.5.0. The `prompt=` texts are in the style of the 0.3.0 ones (Turkish, short)."""
    A = []
    A.append(Action(
        "media_control", N_("Media"),
        N_("Controls the media player that is playing: play, pause, next or previous track."),
        [Choice("op", N_("what to do"),
                [("play", N_("play")), ("pause", N_("pause")), ("toggle", N_("play/pause")),
                 ("next", N_("next track")), ("previous", N_("previous track"))],
                prompt="ne yapılacak",
                prompt_labels={"play": "çal / devam", "pause": "duraklat / durdur", "toggle": "çal-duraklat",
                               "next": "sonraki parça", "previous": "önceki parça"})],
        SAFE, lambda p, c: _(_MEDIA_TEXTS[p["op"]][0]), lambda p, c: _(_MEDIA_TEXTS[p["op"]][1]),
        plan=_media_plan,
        mechanism=N_("gdbus: org.freedesktop.DBus.ListNames -> the org.mpris.MediaPlayer2.* player that is "
                     "playing (else paused) -> org.mpris.MediaPlayer2.Player.Play/Pause/PlayPause/Next/Previous"),
        verified=N_("MPRIS 2.2 specification; argv tested here, not run against a player"),
        prompt="Çalan müziği/videoyu denetler: çal, duraklat, sonraki veya önceki parça."))
    A.append(Action(
        "mic_mute", N_("Microphone"), N_("Mutes or unmutes the microphone."),
        [Bool("mute", N_("true: mute, false: unmute"), prompt="true: mikrofonu kapat, false: mikrofonu aç")], SAFE,
        lambda p, c: _("The microphone will be muted.") if p["mute"] else _("The microphone will be unmuted."),
        lambda p, c: _("The microphone was muted.") if p["mute"] else _("The microphone was unmuted."),
        argv=[["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "{mute|1|0}"]],
        mechanism="wpctl set-mute @DEFAULT_AUDIO_SOURCE@ 1|0",
        verified=N_("checked in the source (wireplumber 0.4.17 wpctl), not run"),
        **_audio_undo("@DEFAULT_AUDIO_SOURCE@"),
        prompt="Mikrofonu sessize alır veya yeniden açar."))
    A.append(Action(
        "power_profile_set", N_("Power mode"), N_("Switches the power mode: power saver, balanced or performance."),
        [Choice("profile", N_("power mode"),
                [("power-saver", N_("power saver")), ("balanced", N_("balanced")), ("performance", N_("performance"))],
                prompt="güç kipi",
                prompt_labels={"power-saver": "güç tasarrufu", "balanced": "dengeli", "performance": "performans"})],
        SAFE, N_("The power mode will be set to {profile}."), N_("The power mode was set to {profile}."),
        plan=_profile_plan, before=_profile_before, revert=_profile_revert,
        mechanism=N_("powerprofilesctl set power-saver|balanced|performance (power-profiles-daemon; polkit allows "
                     "it for the active session; 'performance' only where the hardware supports it)"),
        verified=N_("power-profiles-daemon 0.21 source and polkit policy checked, not run"),
        prompt="Güç kipini değiştirir: güç tasarrufu, dengeli veya performans."))
    A.append(Action(
        "settings_open", N_("Open Settings"), N_("Opens a page of the Settings application."),
        [Choice("panel", N_("which page"), [(k, v[1]) for k, v in _PANELS.items()],
                prompt="hangi sayfa", prompt_labels={k: v[2] for k, v in _PANELS.items()})],
        SAFE, N_("Settings will open at '{panel}'."), N_("Settings was opened at '{panel}'."),
        plan=_settings_plan, launch=True,
        mechanism=N_("gnome-control-center <panel> (GNOME 46 panel names; About, Date & Time, Region and Users "
                     "are pages of 'system')"),
        verified=N_("panel names checked in the gnome-control-center 46.7 source, not run"),
        prompt="Ayarlar uygulamasında bir sayfa açar ('... ayarlarını aç', 'open the ... settings')."))
    A.append(Action(
        "url_open", N_("Open web page"), N_("Opens a web address in the default browser."),
        [Url("url", N_("web address, e.g. github.com"), prompt="web adresi")], SAFE,
        N_("{url} will be opened in the browser."), N_("{url} was opened in the browser."),
        argv=[["gio", "open", "{url}"]], launch=True,
        mechanism=N_("gio open <http(s) address> (the default browser); only http and https, a real host name, "
                     "no user:password@ part"),
        verified=N_("address checks tested here; gio open not run in a GNOME session"),
        prompt="Bir web adresini varsayılan tarayıcıda açar."))
    A.append(Action(
        "web_search", N_("Web search"), N_("Searches the web in the default browser."),
        [Text("query", N_("what to search for"), max_len=200, prompt="aranacak şey")], SAFE,
        lambda p, c: _("The web will be searched for “{query}”.", query=p["query"]),
        lambda p, c: _("Searched the web for “{query}”.", query=p["query"]),
        plan=lambda p, c, r: _launch_steps(["gio", "open", _search_url(p, c)]),
        mechanism=N_("gio open <search address> with the query URL-encoded (setting search_url; default "
                     "DuckDuckGo)"),
        verified=N_("address building tested here; gio open not run in a GNOME session"),
        prompt="Web'de arama yapar (varsayılan tarayıcıda)."))
    A.append(Action(
        "trash_empty", N_("Empty trash"), N_("Empties the trash: the files in it are deleted permanently."), [],
        CONFIRM, _trash_empty_preview, N_("The trash was emptied."),
        plan=_trash_empty_plan,
        mechanism=N_("gio trash --empty (GLib 2.80); the preview counts the items of the home trash"),
        verified=N_("checked in the GLib 2.80 source; run here on a temporary HOME"),
        prompt="Çöp kutusunu boşaltır, içindekileri kalıcı olarak siler (çöp kutusunu açmak: folder_open)."))
    A.append(Action(
        "app_close", N_("Close application"), N_("Closes a running application (unsaved work may be lost)."),
        [Dynamic("app", N_("installed application name, from the list"), _app_options, what="application")],
        CONFIRM, _close_preview, N_("'{app}' was asked to close."),
        plan=_close_plan,
        mechanism=N_("pkill -TERM -u <you> -x <program of the .desktop file> (the program is asked to quit; "
                     "only your own processes)"),
        verified=N_("argv and the process check tested here, not run in a GNOME session"),
        prompt="Açık bir uygulamayı kapatır (listedeki adlardan biri)."))
    A.append(Action(
        "keep_awake", N_("Keep awake"),
        N_("Keeps the computer awake (no screen blanking, no automatic suspend), or ends that."),
        [Bool("on", N_("true: stay awake, false: back to normal"), prompt="true: uyanık tut, false: normale dön"),
         Int("minutes", N_("for how many minutes (0: until turned off)"), 0, 1440, default=0)],
        SAFE, _awake_preview,
        lambda p, c: _("Keep-awake is on.") if p["on"] else _("Keep-awake is off."),
        plan=_awake_plan, before=_awake_before, revert=_awake_revert,
        mechanism=N_("systemd-run --user --unit=nlsh-keep-awake gnome-session-inhibit --inhibit idle:suspend "
                     "--inhibit-only (a GNOME session inhibitor; logind 'idle' locks are ignored by GNOME); off: "
                     "systemctl --user stop nlsh-keep-awake"),
        verified=N_("gnome-session 46 and gsd-power 46 sources checked, not run"),
        prompt="Bilgisayarı uyanık tutar (ekran kararmaz, uykuya geçmez) veya bunu kapatır."))
    return A


# Typed in a terminal, a request with these words is shell work, not the action the selector
# picked (`ai go to the downloads folder` -> cd, not a Files window). The by-type file actions
# also refuse a named file or "this folder" (nlsh/broker.py). Word lists: actions.SHELL_WORDS.
TERMINAL_RULES = {     # rule(params, request text) -> True: shell work
    "folder_open": lambda p, text: bool(shell_words(text, ("navigate", "create", "list", "measure"))),
    "app_open": lambda p, text: bool(named_files(text)),          # "open notes.md in nano": an editor
    "app_close": lambda p, text: bool(shell_words(text, ("process",))),   # "kill the firefox process"
    "files_move": lambda p, text: bool(shell_words(text, ("create",))),    # "... into a new folder": mkdir
    "files_copy": lambda p, text: bool(shell_words(text, ("create",))),
    # In a shell "find the IP address of example.com" is `host`, not a browser: only with a web word.
    "web_search": lambda p, text: not shell_words(text, ("web",)),
}


def build_registry(plugin_dirs=None):
    """The GNOME backend's actions + reminders and system information (Linux) +
    the user-defined actions in `plugin_dirs` ([(directory, kind)], nlsh/plugins.py;
    None: none, as in the tests)."""
    from . import reminders, sysinfo
    actions = build_actions() + reminders.build_actions() + sysinfo.build_actions()
    for action in actions:      # typed in a shell, these may be meant as shell work (act.TERMINAL_MODE)
        if action.id in TERMINAL_RULES:
            action.terminal_rule = TERMINAL_RULES[action.id]
    extra = None
    if plugin_dirs:
        from . import plugins as plugins_mod
        extra = plugins_mod.Loader(plugin_dirs, make_folder_param=_folder_param).load
    return Registry(actions, extra=extra, platform="Ubuntu (GNOME)")
