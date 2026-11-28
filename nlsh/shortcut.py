"""`nlsh shortcut install|remove|status`: a GNOME custom keyboard shortcut that
opens the launcher window.

Wayland programs cannot grab global keys, so the shortcut is registered with
gnome-settings-daemon the same way GNOME Settings does it:
  org.gnome.settings-daemon.plugins.media-keys custom-keybindings  (as: list of paths)
  org.gnome.settings-daemon.plugins.media-keys.custom-keybinding:<path>  name/command/binding
Our entry has its own path (.../custom-keybindings/nlsh/), is appended to the
list and removed from it without touching any other entry.
"""

import re
import subprocess

from .i18n import N_, _

SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
LIST_KEY = "custom-keybindings"
ENTRY_SCHEMA = SCHEMA + ".custom-keybinding"
BASE_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/"
NLSH_PATH = BASE_PATH + "nlsh/"
NAME = "nlsh"
DEFAULT_BINDING = "<Control><Alt>space"
_BINDING_RE = re.compile(r"^(<(Control|Primary|Ctrl|Alt|Shift|Super|Meta|Hyper|Mod[1-5])>)*[A-Za-z0-9_]+$")
_CONFLICT = N_("Warning: {binding} is already used by the '{other}' shortcut; GNOME runs only one of them.")


class ShortcutError(Exception):
    """User-facing (in the user's language)."""


def run_gsettings(args, timeout=10):
    try:
        proc = subprocess.run(["gsettings"] + list(args), stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, errors="replace", timeout=timeout)
    except FileNotFoundError:
        raise ShortcutError(_("gsettings not found (libglib2.0-bin); is this a GNOME desktop?")) from None
    except (OSError, subprocess.SubprocessError) as exc:
        raise ShortcutError(_("Could not run gsettings: {error}", error=exc)) from None
    return proc.returncode, proc.stdout, proc.stderr


def gvariant_string(text):
    """GVariant text form of a string ('...' with \\ and ' escaped)."""
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'") + "'"


def parse_strv(text):
    """gsettings' printed `as` value -> list of str ("@as []" and "[]" are empty)."""
    text = (text or "").strip()
    if text.startswith("@as"):
        text = text[3:].strip()
    if not (text.startswith("[") and text.endswith("]")):
        raise ShortcutError(_("Unexpected gsettings output: {output}", output=repr(text[:80])))
    items = []
    for m in re.finditer(r"'((?:[^'\\]|\\.)*)'|\"((?:[^\"\\]|\\.)*)\"", text[1:-1]):
        raw = m.group(1) if m.group(1) is not None else m.group(2)
        items.append(re.sub(r"\\(.)", r"\1", raw))
    return items


def format_strv(items):
    if not items:
        return "@as []"
    return "[" + ", ".join(gvariant_string(x) for x in items) + "]"


def parse_string(text):
    text = (text or "").strip()
    if len(text) >= 2 and text[0] == text[-1] and text[0] in "'\"":
        return re.sub(r"\\(.)", r"\1", text[1:-1])
    return text


class Shortcuts:
    def __init__(self, run=run_gsettings):
        self.run = run

    def _ok(self, args, what):
        """what: an N_() phrase naming the step ("Reading the shortcut list")."""
        rc, out, err = self.run(args)
        if rc != 0:
            detail = (err or out).strip().splitlines()
            raise ShortcutError(_("{what} failed: {detail}", what=_(what),
                                  detail=detail[-1] if detail else _("exit code {rc}", rc=rc)))
        return out

    def _require_schema(self):
        rc, _out, _err = self.run(["list-keys", SCHEMA])
        if rc != 0:
            raise ShortcutError(_("GNOME shortcut schema not found ({schema}); this is not a GNOME desktop "
                                  "or gnome-settings-daemon is not installed.", schema=SCHEMA))

    def paths(self):
        return parse_strv(self._ok(["get", SCHEMA, LIST_KEY], N_("Reading the shortcut list")))

    def entry(self, path):
        info = {}
        for key in ("name", "command", "binding"):
            rc, out, _err = self.run(["get", f"{ENTRY_SCHEMA}:{path}", key])
            info[key] = parse_string(out) if rc == 0 else ""
        return info

    def status(self):
        self._require_schema()
        paths = self.paths()
        if NLSH_PATH not in paths:
            return None
        return self.entry(NLSH_PATH)

    def conflict(self, binding, paths=None):
        """Name of another custom shortcut that already uses `binding`, or None."""
        for path in self.paths() if paths is None else paths:
            if path == NLSH_PATH:
                continue
            other = self.entry(path)
            if other["binding"] and other["binding"].lower() == binding.lower():
                return other["name"] or path
        return None

    def install(self, command, binding=DEFAULT_BINDING):
        """Returns a list of messages (the conflict warning, if any, first; see is_warning())."""
        if not _BINDING_RE.match(binding or ""):
            raise ShortcutError(_("Invalid key combination: {binding} (e.g. <Control><Alt>space, <Super>n).",
                                  binding=repr(binding)))
        self._require_schema()
        paths = self.paths()
        notes = []
        other = self.conflict(binding, paths)
        if other:
            notes.append(_(_CONFLICT, binding=binding, other=other))
        target = f"{ENTRY_SCHEMA}:{NLSH_PATH}"
        # Fill the entry first, then publish it in the list (gsd reacts to the list).
        self._ok(["set", target, "name", gvariant_string(NAME)], N_("Writing the shortcut name"))
        self._ok(["set", target, "command", gvariant_string(command)], N_("Writing the shortcut command"))
        self._ok(["set", target, "binding", gvariant_string(binding)], N_("Writing the shortcut key"))
        if NLSH_PATH not in paths:
            self._ok(["set", SCHEMA, LIST_KEY, format_strv(paths + [NLSH_PATH])], N_("Writing the shortcut list"))
            notes.append(_("Shortcut added: {binding} -> {command}", binding=binding, command=command))
        else:
            notes.append(_("Shortcut updated: {binding} -> {command}", binding=binding, command=command))
        return notes

    def remove(self):
        self._require_schema()
        paths = self.paths()
        if NLSH_PATH not in paths:
            return [_("There is no nlsh shortcut (nothing to remove).")]
        self._ok(["set", SCHEMA, LIST_KEY, format_strv([p for p in paths if p != NLSH_PATH])],
                 N_("Writing the shortcut list"))
        target = f"{ENTRY_SCHEMA}:{NLSH_PATH}"
        for key in ("name", "command", "binding"):
            self.run(["reset", target, key])
        return [_("nlsh shortcut removed (other shortcuts were left alone).")]


def is_warning(note):
    """Is this message from install() the conflict warning (in the current language)?"""
    return note.startswith(_(_CONFLICT).split("{", 1)[0])


def human_binding(binding):
    """'<Control><Alt>space' -> 'Ctrl+Alt+Space' (for messages; 'Space' is translated)."""
    names = {"control": "Ctrl", "primary": "Ctrl", "ctrl": "Ctrl", "alt": "Alt", "shift": "Shift",
             "super": "Super", "meta": "Meta", "hyper": "Hyper"}
    mods = [names.get(m.lower(), m) for m in re.findall(r"<([^>]+)>", binding or "")]
    key = re.sub(r"<[^>]+>", "", binding or "")
    key = {"space": _("Space"), "Return": "Enter"}.get(key, key.upper() if len(key) == 1 else key)
    return "+".join(mods + [key])
