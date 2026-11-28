"""`nlsh setup`: getting the machine and the current user ready.

  nlsh setup               interactive: Ollama present and answering?
                           model present? (shows its size and asks before
                           pulling it through Ollama's /api/pull), then this
                           user's activation, then `nlsh doctor`
  nlsh setup --first-login run once per user by /etc/xdg/autostart (the .deb):
                           this user's activation plus one desktop notification;
                           a marker file makes it a no-op afterwards
  nlsh setup --undo        removes what the activation added for this user

"Activation" for one user: the marked ~/.bashrc block that loads the shell
integration (packaged install only; install.sh has its own block), the GNOME
custom shortcut for the launcher window (only if the user has none and the key
is free) and, if this session's systemd user manager does not have it yet,
nlshd.socket (the package enables it for every user; a manager that started
before the package was installed has not seen the unit).

When a per-user install (install.sh, ~/.local/share/nlsh) exists, it wins for
that user: --first-login leaves the user alone, and the package's ~/.bashrc
block skips itself.
"""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

from . import __version__
from .client import ModelError, make_client
from .i18n import _
from .shortcut import Shortcuts, ShortcutError, human_binding, run_gsettings
from .ui import BOLD, DIM, GREEN, RED, YELLOW, paint, say

# Markers, not text: existing ~/.bashrc files and install.sh look for them as they are.
PACKAGE_MARK_BEGIN = "# >>> nlsh (paket) >>>"
PACKAGE_MARK_END = "# <<< nlsh (paket) <<<"
DEV_MARK_BEGIN = "# >>> nlsh >>>"            # install.sh's block
LAUNCHER_SUBCOMMAND = "window"               # the shortcut runs `<launcher> window`

# Download sizes (bytes) as Ollama reports them (/api/tags, 27.11.2026).
KNOWN_SIZES = {"qwen3:4b-instruct-2507-q4_K_M": 2497293803, "gemma3:4b": 3338801804}
OLLAMA_PAGE = "https://ollama.com/download/linux"
OLLAMA_PAGE_WINDOWS = "https://ollama.com/download/windows"


# --- where things are --------------------------------------------------------------

def package_root():
    """The directory holding nlsh/, bin/ and shell/ (/usr/share/nlsh in the .deb)."""
    return os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def is_packaged(root=None):
    return (root or package_root()).rstrip("/").endswith("/usr/share/nlsh")


def launcher_path():
    """The command the GNOME shortcut should run (before ' window')."""
    root = package_root()
    if is_packaged(root):
        candidate = os.path.join(os.path.dirname(os.path.dirname(root)), "bin", "nlsh")   # /usr/bin/nlsh
        if os.path.exists(candidate):
            return candidate
    argv0 = os.path.realpath(sys.argv[0]) if sys.argv and sys.argv[0] else ""
    if argv0 and os.path.isfile(argv0) and not argv0.endswith(".py"):
        return argv0
    own = os.path.join(root, "bin", "nlsh")
    if os.path.isfile(own):
        return own
    return shutil.which("nlsh") or "nlsh"


def user_paths(environ=None):
    env = os.environ if environ is None else environ
    home = env.get("HOME") or os.path.expanduser("~")
    state = env.get("XDG_STATE_HOME") or os.path.join(home, ".local", "state")
    data = env.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share")
    return {"home": home, "bashrc": os.path.join(home, ".bashrc"),
            "marker": os.path.join(state, "nlsh", "first-login"),
            "dev_shell": os.path.join(data, "nlsh", "shell", "nlsh.bash")}


def _home_relative(path, home):
    """'"$HOME/.local/share/..."' when possible (the block stays right if HOME moves)."""
    home = (home or "").rstrip("/")
    rest = path[len(home):] if home and path.startswith(home + "/") else None
    if rest is not None and re.fullmatch(r"[A-Za-z0-9._/+-]+", rest):
        return f'"$HOME{rest}"'
    return shlex.quote(path)


# --- ~/.bashrc -------------------------------------------------------------------------

def package_block(shell_file, dev_shell, home):
    sf = shlex.quote(shell_file)
    return "\n".join([
        PACKAGE_MARK_BEGIN,
        "# " + _("nlsh shell integration (added by nlsh setup; to remove it: nlsh setup --undo)."),
        "# " + _("If there is a per-user install (install.sh), this block is skipped and that one is used."),
        f"if [ -f {sf} ] && [ ! -f {_home_relative(dev_shell, home)} ]; then",
        f"    . {sf}",
        "fi",
        PACKAGE_MARK_END,
    ]) + "\n"


def _read(path):
    try:
        with open(path, encoding="utf-8", errors="surrogateescape") as fh:
            return fh.read()
    except OSError:
        return None


def _write_in_place(path, text):
    # Like install.sh: keep the inode, permissions and a symlinked ~/.bashrc.
    with open(path, "w", encoding="utf-8", errors="surrogateescape") as fh:
        fh.write(text)


def add_block(paths, shell_file):
    """Returns 'added', 'present' or 'dev' (install.sh's block is there)."""
    text = _read(paths["bashrc"])
    if text is not None and PACKAGE_MARK_BEGIN in text:
        return "present"
    if text is not None and DEV_MARK_BEGIN in text:
        return "dev"
    text = text or ""
    if text and not text.endswith("\n"):
        text += "\n"
    _write_in_place(paths["bashrc"], text + package_block(shell_file, paths["dev_shell"], paths["home"]))
    return "added"


def remove_block(paths):
    text = _read(paths["bashrc"])
    if not text or PACKAGE_MARK_BEGIN not in text:
        return False
    out, skip = [], False
    for line in text.splitlines(keepends=True):
        stripped = line.rstrip("\n")
        if stripped == PACKAGE_MARK_BEGIN:
            skip = True
            continue
        if skip and stripped == PACKAGE_MARK_END:
            skip = False
            continue
        if not skip:
            out.append(line)
    _write_in_place(paths["bashrc"], "".join(out))
    return True


# --- marker ------------------------------------------------------------------------------

def write_marker(paths, done, undone=False):
    os.makedirs(os.path.dirname(paths["marker"]), exist_ok=True)
    with open(paths["marker"], "w", encoding="utf-8") as fh:
        json.dump({"version": __version__, "time": time.strftime("%Y-%m-%d %H:%M:%S"), "done": done,
                   "undone": undone}, fh, ensure_ascii=False)
        fh.write("\n")


# --- systemd user socket -------------------------------------------------------------------

def _systemctl(args, timeout=15):
    try:
        proc = subprocess.run(["systemctl", "--user", *args], stdin=subprocess.DEVNULL, capture_output=True,
                              text=True, errors="replace", timeout=timeout)
        return proc.returncode, proc.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None, ""


def ensure_socket(run=_systemctl):
    """Make nlshd.socket listen in this session if the package enabled it.
    Returns 'active', 'started', 'masked', 'disabled', 'missing', 'nosystemd' or 'failed'."""
    rc, _out = run(["show-environment"])
    if rc != 0:
        return "nosystemd"
    if run(["is-active", "nlshd.socket"])[1] == "active":
        return "active"
    state = run(["is-enabled", "nlshd.socket"])[1]
    if state not in ("enabled", "enabled-runtime", "linked", "linked-runtime", "masked", "disabled",
                     "indirect", "static", "alias"):
        run(["daemon-reload"])                      # unit installed after this manager started
        state = run(["is-enabled", "nlshd.socket"])[1]
    if state.startswith("masked"):
        return "masked"
    if state == "disabled":
        return "disabled"
    if not state or "not-found" in state or state.startswith("Failed"):
        return "missing"
    rc, _out = run(["start", "nlshd.socket"])
    return "started" if rc == 0 else "failed"


# --- notification ---------------------------------------------------------------------------

def _gv(text):
    """GVariant text form of a string (for gdbus call arguments)."""
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n") + "'"


def notify(summary, body, runner=None):
    """One desktop notification through org.freedesktop.Notifications (gdbus is in
    libglib2.0-bin, present on every GNOME desktop). Returns True if it was sent."""
    argv = ["gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications",
            "--object-path", "/org/freedesktop/Notifications",
            "--method", "org.freedesktop.Notifications.Notify",
            _gv("nlsh"), "0", _gv("system-search"), _gv(summary), _gv(body), "[]", "{}", "20000"]
    runner = runner or (lambda a: subprocess.run(a, stdin=subprocess.DEVNULL, capture_output=True,
                                                 timeout=10).returncode)
    try:
        return runner(argv) == 0
    except (OSError, subprocess.SubprocessError):
        return False


# --- model server ------------------------------------------------------------------------------

def ollama_root(cfg):
    root = cfg.endpoint.rstrip("/")
    return root[:-3] if root.endswith("/v1") else root


def _get_json(url, timeout=3.0):
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open(url, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8", "replace"))


def ollama_version(cfg):
    try:
        return _get_json(ollama_root(cfg) + "/api/version").get("version") or "?"
    except (OSError, ValueError, AttributeError):
        return None


def _gb(n):
    """Bytes -> '2.5 GB' (the decimal separator comes from the catalogue)."""
    whole, tenth = divmod(int(round(n / 1e8)), 10)
    return _("{whole}.{tenth} GB", whole=whole, tenth=tenth)


def _free_space():
    home = os.path.expanduser("~")
    for path in (os.environ.get("OLLAMA_MODELS"), "/usr/share/ollama/.ollama/models",
                 os.path.join(home, ".ollama", "models"), "/usr/share/ollama", home):
        if path and os.path.isdir(path):
            try:
                return path, shutil.disk_usage(path).free
            except OSError:
                continue
    return None, None


def pull(cfg, name, stream=None):
    """`ollama pull` through the configured server's /api/pull, with progress."""
    stream = stream or sys.stderr
    tty = getattr(stream, "isatty", lambda: False)()
    body = json.dumps({"model": name, "name": name, "stream": True}).encode("utf-8")
    req = urllib.request.Request(ollama_root(cfg) + "/api/pull", data=body,
                                 headers={"Content-Type": "application/json"})
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    last, shown = None, -1
    try:
        with opener.open(req, timeout=120) as resp:
            for raw in resp:
                raw = raw.strip()
                if not raw:
                    continue
                line = json.loads(raw.decode("utf-8", "replace"))
                if line.get("error"):
                    if tty and shown >= 0:
                        stream.write("\n")
                    say(_("Download failed: {error}", error=line["error"]), RED, stream)
                    return False
                status = line.get("status", "")
                total, done = line.get("total"), line.get("completed")
                if total and done is not None:
                    pct = int(100 * done / total) if total else 0
                    if tty:
                        stream.write("\r   " + _("downloading: {pct:3d}%  ({done} / {total})", pct=pct,
                                                 done=_gb(done), total=_gb(total)))
                        stream.flush()
                        shown = pct
                    elif pct // 25 != shown // 25:
                        say("   " + _("downloading: {pct}% ({done} / {total})", pct=pct, done=_gb(done),
                                      total=_gb(total)), DIM, stream)
                        shown = pct
                elif status and status != last:
                    if tty and shown >= 0:
                        stream.write("\n")
                        shown = -1
                    say("   " + status, DIM, stream)
                last = status
    except (urllib.error.URLError, OSError, ValueError) as exc:
        if tty and shown >= 0:
            stream.write("\n")
        say(_("Download failed: {error}", error=exc), RED, stream)
        return False
    if tty and shown >= 0:
        stream.write("\n")
    if last != "success":
        say(_("The download did not finish (Ollama did not report 'success')."), RED, stream)
        return False
    return True


def model_hint(cfg):
    """One short sentence when the model is not usable yet, else None."""
    try:
        models = make_client(cfg).list_models(timeout=2.0)
    except ModelError:
        return _("The model server (Ollama) was not found or is not running; to set it up, run in a "
                 "terminal: nlsh setup")
    if models and cfg.model not in models:
        return _("The model has not been downloaded yet ({model}); to download it, run in a terminal: "
                 "nlsh setup", model=cfg.model)
    return None


# --- per-user activation -------------------------------------------------------------------

def activate_user(cfg, environ=None, gsettings=None, systemctl=None, shell_file=None, packaged=None):
    """Returns (done, notes): phrases (in the user's language) for what was changed /
    left alone. The ~/.bashrc block is written only for the packaged install
    (packaged=None: detect it); a per-user install has install.sh's own block."""
    paths = user_paths(environ)
    done, notes = [], []
    root = package_root()
    shell_file = shell_file or os.path.join(root, "shell", "nlsh.bash")
    if is_packaged(root) if packaged is None else packaged:
        state = add_block(paths, shell_file)
        if state == "added":
            done.append(_("natural language in new terminals (a marked block in ~/.bashrc)"))
        elif state == "present":
            notes.append(_("The ~/.bashrc block is already there."))
        else:
            notes.append(_("~/.bashrc has the install.sh block; it was left alone."))
    else:
        text = _read(paths["bashrc"]) or ""
        if DEV_MARK_BEGIN not in text and PACKAGE_MARK_BEGIN not in text:
            notes.append(_("For the shell integration (per-user install): ./install.sh"))
    try:
        sc = Shortcuts(run=gsettings or run_gsettings)
        entry = sc.status()
        if entry:
            notes.append(_("A GNOME shortcut is already set ({binding}); it was not changed.",
                           binding=entry["binding"]))
        else:
            other = sc.conflict(cfg.shortcut)
            if other:
                notes.append(_("{key} is already used by the '{other}' shortcut; the nlsh shortcut was not added "
                               "(to use another key: nlsh shortcut install --binding '<Super>n').",
                               key=human_binding(cfg.shortcut), other=other))
            else:
                sc.install(f"{shlex.quote(launcher_path())} {LAUNCHER_SUBCOMMAND}", cfg.shortcut)
                done.append(_("the {key} shortcut (nlsh window)", key=human_binding(cfg.shortcut)))
    except ShortcutError as exc:
        notes.append(_("The GNOME shortcut was not added: {error}", error=exc))
    state = ensure_socket(systemctl or _systemctl)
    if state == "started":
        done.append(_("the nlshd service, started in this session"))
    elif state == "masked":
        notes.append(_("nlshd.socket is masked for this user; nlsh works without the service (directly)."))
    elif state in ("missing", "disabled", "failed"):
        notes.append(_("nlshd.socket could not be started; nlsh works without the service (directly)."))
    return done, notes


# --- entry points ----------------------------------------------------------------------------

def first_login(cfg, environ=None, gsettings=None, systemctl=None, notifier=None, shell_file=None,
                packaged=None):
    """Autostart, once per user. Quiet: never asks anything, never fails the login."""
    if not cfg.first_login_setup or (sys.platform == "win32" and environ is None):
        return 0                    # Windows: the installer and `nlsh setup` do this (no autostart)
    paths = user_paths(environ)
    if os.path.exists(paths["marker"]):
        return 0
    try:
        if os.path.isfile(paths["dev_shell"]):
            write_marker(paths, [])          # install.sh manages this user
            return 0
        done, notes = activate_user(cfg, environ, gsettings, systemctl, shell_file, packaged)
        for note in notes:
            say(note, DIM)
        hint = model_hint(cfg)
        if done or hint:
            lines = []
            if done:
                lines.append(_("Turned on for this user: {items}.", items="; ".join(done)))
                lines.append(_("To undo, run in a terminal: nlsh setup --undo"))
            if hint:
                lines.append(hint)
            notify(_("nlsh is ready") if not hint else _("nlsh is installed"), "\n".join(lines), notifier)
        write_marker(paths, done)
    except OSError as exc:
        say(_("first-login setup failed: {error}", error=exc), RED)
    return 0


def undo(cfg, environ=None, gsettings=None):
    if sys.platform == "win32" and environ is None and gsettings is None:
        return _undo_windows()
    paths = user_paths(environ)
    removed = []
    if remove_block(paths):
        removed.append(_("the ~/.bashrc block"))
    try:
        sc = Shortcuts(run=gsettings or run_gsettings)
        if sc.status():
            sc.remove()
            removed.append(_("the GNOME shortcut"))
    except ShortcutError as exc:
        say(_("Could not check the shortcut: {error}", error=exc), YELLOW)
    write_marker(paths, [], undone=True)       # the next login must not add them again
    if removed:
        say(_("Removed: {items}. Terminals opened from now on are affected.", items=", ".join(removed)), GREEN)
    else:
        say(_("There is no nlsh block or shortcut to remove for this user."))
    text = _read(paths["bashrc"]) or ""
    if DEV_MARK_BEGIN in text:
        say(_("The install.sh block in ~/.bashrc is still there; to remove it: ./install.sh --uninstall"), DIM)
    say(_("nlshd only runs when it is used; to turn it off completely: systemctl --user mask nlshd.socket"), DIM)
    say(_("To turn it back on: nlsh setup"), DIM)
    return 0


def explain_missing_ollama(cfg):
    say(_("Ollama was not found."), RED)
    if sys.platform == "win32":
        text = "\n".join([
            _("nlsh runs the model on a local Ollama server. Download Ollama's Windows installer from its\n"
              "official page and run it yourself (it needs no administrator rights):\n"
              "    {url}", url=OLLAMA_PAGE_WINDOWS),
            _("Once Ollama is installed and running, run again: nlsh setup"),
            _("If you use another server (e.g. llama.cpp's llama-server), change the 'endpoint' setting "
              "(now: {endpoint}; see nlsh config).", endpoint=cfg.endpoint)])
        for line in text.splitlines():
            say(line)
        return
    text = "\n".join([
        _("nlsh runs the model on a local Ollama server. Ollama is not in the Ubuntu archive,\n"
          "so the package cannot install it. Follow the steps on Ollama's official Linux page:\n"
          "    {url}\n"
          "Download the install script there and read it first, then run it yourself;\n"
          "nlsh never runs a remote script for you.", url=OLLAMA_PAGE),
        _("Once Ollama is installed and running, run again: nlsh setup"),
        _("If you use another server (e.g. llama.cpp's llama-server), change the 'endpoint' setting "
          "(now: {endpoint}; see nlsh config).", endpoint=cfg.endpoint)])
    for line in text.splitlines():
        say(line)


def interactive(cfg, ask=None):
    """`nlsh setup`. ask(prompt) -> bool; None = assume yes (--yes)."""
    from . import doctor
    say(paint(_("nlsh {version} setup", version=__version__), BOLD))
    say(_("1/4 Model server: {endpoint}", endpoint=cfg.endpoint))
    try:
        models = make_client(cfg).list_models(timeout=5.0)
    except ModelError as exc:
        host = (urllib.parse.urlsplit(cfg.endpoint).hostname or "").lower()
        exe = shutil.which("ollama")
        if host in ("localhost", "127.0.0.1", "::1") and not exe:
            explain_missing_ollama(cfg)
        elif exe:
            say(_("Ollama is installed ({exe}) but {endpoint} does not answer.", exe=exe, endpoint=cfg.endpoint),
                RED)
            if sys.platform == "win32":
                say(_("Start Ollama from the Start menu (or in a terminal: ollama serve)."))
            else:
                say(_("Start the service: sudo systemctl start ollama   (or in a terminal: ollama serve)"))
            say(_("Then run again: nlsh setup"))
        else:
            say(str(exc), RED)
        return 1
    version = ollama_version(cfg)
    say("    " + (_("answering (Ollama {version})", version=version) if version else _("answering")), GREEN)

    say(_("2/4 Model"))
    missing = False
    wanted = [cfg.model] + ([cfg.action_model] if cfg.action_model and cfg.action_model != cfg.model else [])
    for name in wanted:
        if name in models:
            say("    " + _("ready: {name}", name=name), GREEN)
            continue
        if not version:
            say("    " + _("{name} is not on this server and the server is not Ollama; load the model onto "
                          "the server yourself.", name=name), YELLOW)
            missing = True
            continue
        size = KNOWN_SIZES.get(name)
        say("    " + _("{name} has not been downloaded. Download size: {size}; it uses ~3.2 GB of RAM "
                      "while running.", name=name,
                      size="~" + _gb(size) if size else _("unknown (4B models are ~2.5-3.5 GB)")))
        where, free = _free_space()
        if free is not None:
            warn = size and free < size * 1.2
            say("    " + _("free disk space ({where}): {free}", where=where, free=_gb(free))
                + ("  — " + _("it may not be enough!") if warn else ""), YELLOW if warn else DIM)
        if ask is not None and not ask(_("Download {name} with Ollama now? [y/N] ", name=name)):
            say("    " + _("Not downloaded. Without the model nlsh cannot suggest commands or carry out "
                          "actions; later: nlsh setup"), YELLOW)
            missing = True
            continue
        if not pull(cfg, name):
            return 1
        say("    " + _("downloaded: {name}", name=name), GREEN)

    say(_("3/4 Activation for this user"))
    if sys.platform == "win32":
        return _interactive_windows(cfg, ask, missing)
    if hasattr(os, "geteuid") and os.geteuid() == 0 and not os.environ.get("NLSH_ALLOW_ROOT"):
        say("    " + _("You are running as root: the shortcut and ~/.bashrc steps were skipped. Each user "
                      "should run nlsh setup in their own session (without sudo)."), YELLOW)
        done, notes = [], []
    else:
        done, notes = activate_user(cfg)
    for item in done:
        say("    " + _("turned on: {item}", item=item), GREEN)
    for note in notes:
        say("    " + note, DIM)
    if done:
        say("    " + _("To undo: nlsh setup --undo"), DIM)
    write_marker(user_paths(), done)

    say(_("4/4 Check (nlsh doctor)"))
    sys.stderr.flush()
    rc = doctor.main(cfg)
    return 1 if missing else rc


# --- Windows (0.7.0) -----------------------------------------------------------------------------------

def _interactive_windows(cfg, ask, missing):
    """Steps 3 and 4 on Windows: the PowerShell profile blocks and the hotkey shortcut (nlsh/winsetup.py,
    the same code as the installer), `nlsh doctor`, then the offer of `ai voice setup`."""
    from . import doctor, stt, voicesetup, winsetup
    done = winsetup.activate_user(cfg, ask)
    for item in done:
        say("    " + _("turned on: {item}", item=item), GREEN)
    if done:
        say("    " + _("To undo: nlsh setup --undo"), DIM)
    say(_("4/4 Check (nlsh doctor)"))
    sys.stderr.flush()
    rc = doctor.main(cfg)
    sys.stdout.flush()
    exe, _kind, model = stt.status(cfg)
    if not (exe and model):
        if ask is None:
            say(_("Voice control (optional): ai voice setup"), DIM)
        else:
            say(_("Voice control (optional)"))
            voicesetup.interactive(cfg, ask=ask)          # shows the sizes and asks before downloading
    return 1 if missing else rc


def _undo_windows():
    from . import winsetup
    removed = winsetup.deactivate_user()
    if removed:
        say(_("Removed: {items}. Terminals opened from now on are affected.", items=", ".join(removed)), GREEN)
    else:
        say(_("There is no nlsh block or shortcut to remove for this user."))
    say(_("To turn it back on: nlsh setup"), DIM)
    return 0
