"""`nlsh doctor`: checks the installation and prints a report."""

import os
import re
import shutil
import subprocess
import sys
import time

from . import __version__
from .client import ModelError, make_client, parse_json_reply
from .i18n import N_, _, _n
from .ui import GREEN, RED, YELLOW, paint

OK, WARN, FAIL = "ok", "warn", "fail"
# Translated where shown; each language keeps its three labels the same width.
_LABELS = {OK: (N_("[  OK  ]"), GREEN), WARN: (N_("[ WARN ]"), YELLOW), FAIL: (N_("[ FAIL ]"), RED)}


def _run(argv, timeout=5):
    try:
        proc = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True,
                              errors="replace", timeout=timeout,
                              env=dict(os.environ, LC_ALL="C.UTF-8", MANPAGER="cat", PAGER="cat"))
        return proc.returncode, proc.stdout, proc.stderr
    except (OSError, subprocess.SubprocessError) as exc:
        return None, "", str(exc)


# Programs the desktop actions call, and the Ubuntu package that has each (all are on a
# stock Ubuntu 24.04 desktop; a minimal or server install may lack some).
ACTION_TOOLS = [("gsettings", "libglib2.0-bin"), ("gdbus", "libglib2.0-bin"), ("gio", "libglib2.0-bin"),
                ("wpctl", "wireplumber"), ("nmcli", "network-manager"), ("powerprofilesctl", "power-profiles-daemon"),
                ("gnome-session-inhibit", "gnome-session-bin"), ("gnome-control-center", "gnome-control-center"),
                ("systemd-run", "systemd"), ("pkill", "procps"), ("ip", "iproute2")]


WINDOWS = sys.platform == "win32"


def _check_actions(cfg, add):
    from . import backend
    from . import plugins as plugins_mod
    be = backend.load()
    dirs = plugins_mod.default_dirs(cfg)
    try:
        registry = be.build_registry(plugin_dirs=dirs)
    except Exception as exc:  # a broken plugin directory must not break the report
        add(WARN, _("Could not read the user-defined actions: {error}", error=exc))
        return
    own = [a for a in registry if a.source != "built-in"]
    if own:
        add(OK, _n("{n} user-defined action loaded ({ids})", "{n} user-defined actions loaded ({ids})", len(own),
                   ids=", ".join(a.id for a in own)))
    for error in registry.errors:
        add(WARN, _("User-defined action not loaded: {error}", error=error))
    if WINDOWS:
        _check_actions_windows(be, registry, add)
        return
    try:
        from . import act
        ctx = be.SystemContext()
        chars = sum(len(m["content"]) for m in act.prefix_messages(registry, ctx))
        apps = len(ctx.apps())
    except Exception:  # an unreadable .desktop file must not break the report
        chars, apps = 0, 0
    tokens = int(chars / 2.6)          # measured: ~2.6 characters per token for this prompt (qwen3)
    if tokens > 3300:
        add(WARN, _("The action prompt is about {n} tokens ({apps} applications): close to a 4096-token "
                    "context; Ollama: set OLLAMA_CONTEXT_LENGTH=8192, or remove user-defined actions",
                    n=tokens, apps=apps))
    elif tokens:
        add(OK, _("Action prompt: about {n} tokens ({actions} actions, {apps} applications)", n=tokens,
                  actions=len(list(registry)), apps=apps))
    missing = [f"{tool} ({package})" for tool, package in ACTION_TOOLS if not shutil.which(tool)]
    if missing:
        add(WARN, _("Some desktop actions will not work; missing programs (package): {list}",
                    list=", ".join(missing)))
    else:
        add(OK, _("The programs the desktop actions use are installed"))


def _check_voice(cfg, add):
    """Voice control is optional: missing parts are warnings, never errors."""
    from . import capture, stt
    exe, kind, model = stt.status(cfg)
    if exe:
        ok, info = stt.ENGINES[stt.kind_of(exe) or stt.SHERPA](exe, model or "").version()
        if ok:
            add(OK, _("Speech engine: {path}", path=exe))
        else:
            add(WARN, info)
    elif cfg.voice_engine:
        add(WARN, _("The speech engine in the voice_engine setting was not found: {path}", path=cfg.voice_engine))
    if model:
        add(OK, _("Speech model: {path}", path=model))
    if not exe or not model:
        add(WARN, _("Voice control (optional) is not set up; to set it up: ai voice setup"))
    recorder = capture.recorder_name()
    if recorder:
        add(OK, _("Recorder: {name}", name=recorder))
    else:
        add(WARN, _("No recorder program found (pw-record from pipewire-bin, or arecord from alsa-utils; both "
                    "come with the Ubuntu desktop)."))
    try:
        state, device = capture.input_device()
    except (OSError, AttributeError, ValueError) as exc:
        state, device = "unknown", str(exc)
    if state == "ok":
        add(OK, _("Default input device: {device}", device=device))
    else:
        add(WARN, _("Input device: {device}", device=device))


def run_checks(cfg):
    results = []

    def add(state, text):
        results.append((state, text))

    v = sys.version_info
    version = f"{v.major}.{v.minor}.{v.micro}"
    if v >= (3, 11):
        add(OK, f"Python {version}")
    else:
        add(FAIL, _("Python {version} (3.11+ required)", version=version))
    if WINDOWS:
        return _run_windows_checks(cfg, add, results)

    rc, out, _err = _run(["bash", "-c", 'echo "$BASH_VERSION"'])
    if rc == 0 and out.strip():
        ver = out.strip()
        try:
            major, minor = (int(x) for x in ver.split(".")[:2])
        except ValueError:
            major, minor = 0, 0
        if (major, minor) >= (5, 1):
            add(OK, f"bash {ver}")
        elif (major, minor) >= (4, 4):
            add(WARN, _("bash {version}: works, but 5.1+ is recommended", version=ver))
        else:
            add(FAIL, _("bash {version}: at least 4.4 is required", version=ver))
    else:
        add(FAIL, _("bash not found"))

    from .usersetup import is_packaged, package_root, user_paths
    packaged = is_packaged()
    dev_shell = user_paths()["dev_shell"]
    if packaged:
        add(OK, _("Installation: system package ({root})", root=package_root()))
        if os.path.isfile(dev_shell):
            add(WARN, _("This user also has an install.sh installation (~/.local/share/nlsh); the terminal and "
                        "nlshd use that one, not the package"))
    else:
        add(OK, _("Installation: per-user / source tree ({root})", root=package_root()))
        if os.path.isdir("/usr/share/nlsh/nlsh"):
            add(OK, _("The system package is installed too; for this user this installation takes precedence"))

    _check_config(cfg, add)
    _check_actions(cfg, add)
    _check_model(cfg, add)

    if cfg.daemon != "off":
        from .service import check_daemon
        state, info = check_daemon(cfg)
        if state == "up":
            if info.get("activated"):
                add(OK, _("nlshd is running (version {version}, socket {socket}, systemd socket activation)",
                          version=info.get("version"), socket=cfg.resolved_socket()))
            else:
                add(OK, _("nlshd is running (version {version}, socket {socket})",
                          version=info.get("version"), socket=cfg.resolved_socket()))
        elif state == "mismatch":
            add(WARN, _("nlshd uses another model server ({info}); connecting directly with these settings",
                        info=info))
        elif cfg.daemon == "on":
            add(FAIL, _('Cannot connect to nlshd ({socket}): {error} (daemon = "on")',
                        socket=cfg.resolved_socket(), error=info))
        else:
            how = ("systemctl --user start nlshd.socket" if packaged
                   else _("./install.sh or nlsh daemon --foreground"))
            add(WARN, _("nlshd is not running ({socket}); connecting to the model server directly "
                        "(for the service: {how})", socket=cfg.resolved_socket(), how=how))

    if shutil.which("man"):
        rc, out, _err = _run(["man", "-w", "ls"])
        if rc == 0 and out.strip():
            add(OK, _("man pages available"))
        else:
            add(FAIL, _("man pages not found (e.g. 'man ls' does not work)"))
        if os.path.exists("/etc/dpkg/dpkg.cfg.d/excludes"):
            add(WARN, _("This system was installed 'minimized'; man pages may be missing (fix: sudo unminimize)"))
    else:
        add(FAIL, _("No man command; suggestions cannot be checked against man pages (sudo apt install man-db)"))

    if shutil.which("apropos"):
        rc, out, _err = _run(["apropos", "-l", "copy"])
        if rc == 0 and out.strip():
            add(OK, _("apropos index works"))
        else:
            add(WARN, _("apropos returns nothing; the man index may be missing (fix: sudo mandb)"))
    else:
        add(WARN, _("No apropos (man-db package)"))

    _check_cache(cfg, add)

    bashrc = os.path.expanduser("~/.bashrc")
    try:
        with open(bashrc, encoding="utf-8", errors="replace") as fh:
            hooked = "nlsh.bash" in fh.read()
    except OSError:
        hooked = False
    if hooked:
        add(OK, _("~/.bashrc loads the shell integration"))
    else:
        add(WARN, _("nlsh is not in ~/.bashrc; to set it up: {how}",
                    how="nlsh setup" if packaged else "./install.sh"))

    if os.path.exists("/usr/lib/command-not-found"):
        add(OK, _("Ubuntu's command-not-found is available (used for one-word typos)"))
    else:
        add(WARN, _("No command-not-found package; one-word mistakes get no package suggestion"))

    if shutil.which("tmux"):
        add(OK, _("tmux available (inside tmux, explaining a failed command can read its output from the screen)"))
    _check_voice(cfg, add)
    return results


def _check_config(cfg, add):
    configs = [p for p in (cfg.system_path, cfg.path) if p and os.path.isfile(p)]
    if configs:
        add(OK, _("Configuration: {files}", files=" + ".join(configs)))
    else:
        add(WARN, _("No configuration file ({path}); using the defaults", path=cfg.path))
    for problem in cfg.problems:
        add(WARN, problem)


def _check_model(cfg, add):
    endpoint_ok = False
    try:
        client = make_client(cfg)
        models = client.list_models(timeout=min(cfg.timeout, 5.0))
        endpoint_ok = True
        add(OK, _("Model server is answering: {endpoint}", endpoint=cfg.endpoint))
        if models and cfg.model not in models:
            add(FAIL, _("Model not installed: {model}  (to download it: nlsh setup)", model=cfg.model))
            endpoint_ok = False
        elif models:
            add(OK, _("Model available: {model}", model=cfg.model))
    except ModelError as exc:
        add(FAIL, str(exc))

    if endpoint_ok:
        try:
            start = time.monotonic()
            reply = client.chat([{"role": "user", "content": 'Reply with this JSON only: {"ok": true}'}],
                                max_tokens=20)
            seconds = time.monotonic() - start
            data = parse_json_reply(reply.text)
            if data and data.get("ok") is True:
                add(OK, _("Test request succeeded ({seconds:.1f} s; the first request loads the model into memory)",
                          seconds=seconds))
            else:
                add(WARN, _("The model answered, but not with the expected JSON ({seconds:.1f} s): {reply}",
                            seconds=seconds, reply=repr(reply.text[:80])))
        except ModelError as exc:
            add(FAIL, _("Test request failed: {error}", error=exc))


def _check_cache(cfg, add):
    cache = cfg.resolved_cache_dir()
    try:
        os.makedirs(cache, mode=0o700, exist_ok=True)
        probe = os.path.join(cache, ".doctor")
        with open(probe, "w") as fh:
            fh.write("ok")
        os.remove(probe)
        add(OK, _("Cache directory is writable: {path}", path=cache))
    except OSError as exc:
        add(WARN, _("Cannot write to the cache directory ({path}): {error}", path=cache, error=exc))


# --- Windows (0.7.0) ----------------------------------------------------------------------------------------

WINDOWS_CHARS_PER_TOKEN = 3.0       # the Windows action prompt (qwen3): more English names and paths
CONTEXT_WARN_TOKENS = 3300


def _check_actions_windows(be, registry, add):
    """The action prompt (and the chain prompt) against a 4096-token context, the Start-menu list, and the
    built-in programs the Windows actions run."""
    from . import act, winapi
    try:
        ctx = be.SystemContext()
        prompt = sum(len(m["content"]) for m in act.prefix_messages(registry, ctx))
        chain = sum(len(m["content"]) for m in act.prefix_messages(registry, ctx, chain=True))
        apps = len(ctx.apps())
        shown = len(ctx.prompt_apps()) if hasattr(ctx, "prompt_apps") else apps
    except Exception:  # an unreadable Start-menu entry must not break the report
        prompt = chain = apps = shown = 0
    tokens, chain_tokens = int(prompt / WINDOWS_CHARS_PER_TOKEN), int(chain / WINDOWS_CHARS_PER_TOKEN)
    if max(tokens, chain_tokens) > CONTEXT_WARN_TOKENS:
        add(WARN, _("The action prompt is about {n} tokens ({chain} for a compound request; {shown} of {apps} "
                    "applications): close to a 4096-token context; Ollama: set OLLAMA_CONTEXT_LENGTH=8192, or "
                    "remove user-defined actions", n=tokens, chain=chain_tokens, shown=shown, apps=apps))
    elif tokens:
        add(OK, _("Action prompt: about {n} tokens, {chain} for a compound request ({actions} actions, {shown} of "
                  "{apps} applications)", n=tokens, chain=chain_tokens, actions=len(list(registry)), shown=shown,
                  apps=apps))
    if not apps:
        add(WARN, _("The Start menu's application list is empty (Get-StartApps did not answer); opening and "
                    "closing applications by name will not work"))
    missing = [path for path in (winapi.system_tool(winapi.POWERSHELL), winapi.system_tool("schtasks.exe"))
               if not os.path.isfile(path)]
    from .winawake import pythonw
    if not pythonw().lower().endswith("pythonw.exe"):
        missing.append(os.path.join(os.path.dirname(sys.executable), "pythonw.exe"))
    if missing:
        add(WARN, _("Some Windows actions will not work; missing: {list}", list=", ".join(missing)))
    else:
        add(OK, _("The programs the Windows actions use are there (Windows PowerShell 5.1, schtasks.exe, "
                  "pythonw.exe)"))


def _check_launchers_windows(add, loc):
    from . import winsetup
    store = winsetup.user_env()
    found = shutil.which("nlsh")
    on_user_path = any(winsetup._norm(winsetup._expand(p, os.environ)) == winsetup._norm(loc.bin)
                       for p in (store.get("Path")[0] or "").split(";"))
    names = [n for n in ("nlsh.cmd", "ai.cmd") if os.path.isfile(os.path.join(loc.bin, n))]
    if found and winsetup._norm(os.path.dirname(found)) == winsetup._norm(loc.bin):
        add(OK, _("Commands on PATH: {list} ({path})", list=", ".join(names), path=loc.bin))
    elif names and on_user_path:
        add(WARN, _("{path} is on your PATH, but not in this terminal yet; open a new terminal", path=loc.bin))
    elif names:
        add(WARN, _("{path} is not on your PATH; run windows\\install.ps1 again (or call {path}\\nlsh.cmd)",
                    path=loc.bin))
    else:
        add(WARN, _("nlsh is not installed for this user (no nlsh command on PATH); to install it: "
                    "powershell -ExecutionPolicy Bypass -File .\\windows\\install.ps1"))
    other = winsetup.other_program("ai", os.environ, skip=[loc.bin]) if names else None
    if other:
        add(WARN, _("Another program called 'ai' comes first on PATH ({path}); use: nlsh", path=other))


def _check_powershell(cfg, add, loc):
    """The profile block of each installed PowerShell, the execution policy that would keep it from loading,
    PSReadLine, and the cache of the PowerShell suggestions. One Windows PowerShell child (~0.3 s), plus one
    for PowerShell 7 when it is installed."""
    from . import winsetup
    hosts = winsetup.find_hosts(readline=True)
    if not hosts:
        add(WARN, _("No PowerShell was found"))
    for host in hosts:
        if not host.profile:
            add(WARN, _("{host}: could not ask it for its profile path", host=host.label))
            continue
        if winsetup.profile_has_block(host.profile):
            target = winsetup.block_target(host.profile)
            if target and not os.path.isfile(target):
                add(WARN, _("{host}: the profile block points to a missing file ({path}); to fix it: nlsh setup",
                            host=host.label, path=target))
            else:
                add(OK, _("{host}: the profile loads nlsh ({path})", host=host.label, path=host.profile))
            state, policy, scope = winsetup.policy_verdict(host)
            if state == "gpo":
                add(FAIL, _("{host}: Group Policy sets the execution policy to {policy} ({scope}); the profile and "
                            "nlsh are not loaded", host=host.label, policy=policy, scope=scope))
            elif state == "blocked":
                add(FAIL, _("{host}: the execution policy is {policy}, so the profile is not loaded; to allow it "
                            "for your account: {command}", host=host.label, policy=policy,
                            command=winsetup.POLICY_COMMAND))
            elif policy == "RemoteSigned" and target and winsetup.has_motw(target):
                add(FAIL, _("{host}: {path} carries a Mark of the Web, so RemoteSigned refuses to load it; "
                            "install with windows\\install.ps1, or: Unblock-File", host=host.label, path=target))
        else:
            add(WARN, _("{host}: the profile does not load nlsh; to add it: nlsh setup", host=host.label))
        if host.psreadline:
            add(OK, _("{host}: PSReadLine {version}", host=host.label, version=host.psreadline))
        elif host.edition == winsetup.DESKTOP and host.exe:
            add(WARN, _("{host}: PSReadLine was not found (the in-place rewrite hotkey needs it)", host=host.label))
    try:
        import time
        from . import pwsh
        ps = pwsh.PowerShell(None, cache_dir=os.path.join(cfg.resolved_cache_dir(), "powershell"))
        if ps.available:
            data = ps._read_json(ps._path(f"inventory-{ps._exe_key()}.json"))
            name = pwsh.host_name(ps.describe(wait=False))
            if data and data.get("commands"):
                hours = max(0.0, (time.time() - float(data.get("created") or 0)) / 3600)
                add(OK, _("PowerShell suggestions: {host}; command inventory cached ({n} commands, {hours} h old)",
                          host=name, n=len(data["commands"]), hours=f"{hours:.0f}"))
            else:
                add(OK, _("PowerShell suggestions: {host}; the command inventory is made with the first suggestion "
                          "(a few seconds once)", host=name))
    except Exception:  # the cache is an optimisation: never a reason for a broken report
        pass


def _check_shortcut_windows(add):
    from . import winshortcut
    try:
        info = winshortcut.status()
    except OSError as exc:
        add(WARN, _("Could not read the Start-menu shortcut: {error}", error=exc))
        return
    if not info:
        add(WARN, _("No key for the window; to add the Start-menu shortcut: ai shortcut install"))
        return
    script = re.search(r'(?:"([^"]+)"|(\S+))\s+window\s*$', info.get("arguments") or "")
    script = (script.group(1) or script.group(2)) if script else None
    missing = [p for p in (info.get("program"), script) if p and not os.path.isfile(p)]
    if missing:
        add(WARN, _("The Start-menu shortcut runs a missing file ({path}); to renew it: ai shortcut install",
                    path=missing[0]))
    else:
        add(OK, _("Start-menu shortcut: {binding} opens the window", binding=winshortcut.human(info.get("hotkey") or 0)))


def _run_windows_checks(cfg, add, results):
    """Windows (0.7.0): the installation, the PowerShell integration, the window's key, the actions, the
    model and voice; no nlshd, no man pages."""
    from . import winsetup
    from .usersetup import package_root
    loc = winsetup.Locations()
    root = package_root()
    if winsetup.installed_here(root):
        add(OK, _("Installation: per-user ({root})", root=root))
    else:
        add(OK, _("Installation: source tree ({root})", root=root))
        if os.path.isfile(loc.shell_file()):
            add(OK, _("A per-user installation exists too ({path}); the commands on PATH use that one",
                      path=loc.app))
    _check_launchers_windows(add, loc)
    _check_config(cfg, add)
    _check_powershell(cfg, add, loc)
    _check_shortcut_windows(add)
    _check_actions(cfg, add)
    _check_model(cfg, add)
    add(OK, _("nlshd is not used on Windows: every request runs in this process"))
    _check_cache(cfg, add)
    _check_voice(cfg, add)
    return results


def main(cfg, stream=None):
    stream = stream or sys.stdout
    stream.write(_("nlsh {version} - health check", version=__version__) + "\n")
    stream.write("  " + _("endpoint: {endpoint}   model: {model}   pipeline: {pipeline}",
                          endpoint=cfg.endpoint, model=cfg.model, pipeline=cfg.pipeline) + "\n")
    results = run_checks(cfg)
    for state, text in results:
        label, style = _LABELS[state]
        stream.write(f"  {paint(_(label), style, stream)} {text}\n")
    fails = sum(1 for s, _text in results if s == FAIL)
    warns = sum(1 for s, _text in results if s == WARN)
    warnings = _n("{n} warning", "{n} warnings", warns)
    if fails:
        stream.write("\n" + _("{errors}, {warnings}.", errors=_n("{n} error", "{n} errors", fails),
                              warnings=warnings) + "\n")
    else:
        stream.write("\n" + _("Everything is ready ({warnings}).", warnings=warnings) + "\n")
    stream.flush()
    return 1 if fails else 0
