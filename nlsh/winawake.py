"""keep_awake on Windows (0.7.0): a small detached background process.

    pythonw.exe -X utf8 -m nlsh.winawake --minutes <N> --event <token>

The process calls SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED |
ES_DISPLAY_REQUIRED) - no display sleep, no idle sleep, while it runs - and waits on
its own named event Local\\nlsh-keep-awake-<token> for N minutes (0: until it is
set). It is started with DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP (and outside the
caller's job where Windows allows that), so closing the terminal does not end it;
logging off does.

%LOCALAPPDATA%\\nlsh\\state\\keep-awake.json records its PID, its start time
(GetProcessTimes) and the token. "Off" first checks that the PID still belongs to
that process (same start time), then sets the event; the process ends by itself
(TerminateProcess only if it did not, after the same identity check).
"""

import json
import os
import re
import secrets
import sys
import time

from .actions import ActionError, Step
from .i18n import _

ES_CONTINUOUS, ES_SYSTEM_REQUIRED, ES_DISPLAY_REQUIRED = 0x80000000, 0x00000001, 0x00000002
DETACHED_PROCESS, CREATE_NEW_PROCESS_GROUP, CREATE_BREAKAWAY_FROM_JOB = 0x8, 0x200, 0x01000000
_TOKEN_RE = re.compile(r"^[0-9a-f]{16}\Z")
STARTUP_CHECK = 0.3      # seconds


def state_path(ctx):
    return os.path.join(ctx.state_dir(), "keep-awake.json")


def event_name(token):
    return "Local\\nlsh-keep-awake-" + token


def pythonw(executable=None):
    """pythonw.exe next to this Python (no console window), else this Python."""
    exe = executable or sys.executable
    candidate = os.path.join(os.path.dirname(exe), "pythonw.exe")
    return candidate if os.path.isfile(candidate) else exe


def launch_argv(minutes, token, executable=None):
    return [pythonw(executable), "-X", "utf8", "-m", "nlsh.winawake", "--minutes", str(int(minutes)),
            "--event", token]


def _remove(ctx):
    try:
        os.unlink(state_path(ctx))
    except OSError:
        pass


def _read(ctx):
    try:
        with open(state_path(ctx), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    pid, created, token = data.get("pid"), data.get("created"), data.get("token")
    if isinstance(pid, bool) or not isinstance(pid, int) or not 0 < pid < 2**32 \
            or isinstance(created, bool) or not isinstance(created, int) or created <= 0 \
            or not isinstance(token, str) or not _TOKEN_RE.match(token):
        return None
    return data


def status(ctx):
    """The state of the running keep-awake process, or None (a stale file is removed)."""
    data = _read(ctx)
    if data is None:
        if os.path.exists(state_path(ctx)):
            _remove(ctx)
        return None
    try:
        ident = ctx.api.process_identity(data["pid"])
    except OSError:
        ident = None
    if ident is None or ident[0] != data["created"]:
        _remove(ctx)
        return None
    return data


def start(ctx, minutes):
    token = secrets.token_hex(8)
    from .usersetup import package_root
    root = package_root()
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONSAFEPATH", "PYTHONSTARTUP", "PYTHONINSPECT")}
    env["PYTHONPATH"] = root
    flags = DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    try:
        pid = ctx.api.spawn_detached(launch_argv(minutes, token), env, root, flags | CREATE_BREAKAWAY_FROM_JOB)
    except PermissionError:        # the caller's job does not allow breaking away: stay in it
        pid = ctx.api.spawn_detached(launch_argv(minutes, token), env, root, flags)
    time.sleep(STARTUP_CHECK)           # a process that could not hold the state has exited by then
    ident = ctx.api.process_identity(pid)
    if ident is None:
        raise ActionError(_("The keep-awake process did not start."))
    os.makedirs(ctx.state_dir(), exist_ok=True)
    tmp = state_path(ctx) + ".tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        json.dump({"pid": pid, "created": ident[0], "token": token, "minutes": int(minutes), "started": time.time()},
                  fh)
    os.replace(tmp, state_path(ctx))
    return pid


def stop(ctx):
    data = status(ctx)
    if data is None:
        raise ActionError(_("Keep-awake is not on."))
    ctx.api.set_event(event_name(data["token"]))
    for _attempt in range(40):
        ident = ctx.api.process_identity(data["pid"])
        if ident is None or ident[0] != data["created"]:
            break
        time.sleep(0.05)
    else:
        ident = ctx.api.process_identity(data["pid"])
        if ident is not None and ident[0] == data["created"]:
            ctx.api.terminate(data["pid"])
    _remove(ctx)


def start_step(ctx, minutes):
    step = Step(call=lambda: start(ctx, minutes),
                label=_("start the keep-awake process: pythonw -m nlsh.winawake --minutes {n} "
                        "(SetThreadExecutionState ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED)",
                        n=int(minutes)))
    return step


def stop_step(ctx):
    return Step(call=lambda: stop(ctx),
                label=_("stop the keep-awake process (its PID and start time are checked, then its event is set)"))


# --- the background process itself -------------------------------------------------------------------

def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    try:
        minutes = int(argv[argv.index("--minutes") + 1])
        token = argv[argv.index("--event") + 1]
    except (ValueError, IndexError):
        return 2
    if not 0 <= minutes <= 1440 or not _TOKEN_RE.match(token):
        return 2
    import ctypes
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
    kernel32.CreateEventW.restype = wintypes.HANDLE
    kernel32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel32.SetThreadExecutionState.argtypes = [wintypes.DWORD]
    kernel32.SetThreadExecutionState.restype = wintypes.DWORD
    event = kernel32.CreateEventW(None, True, False, event_name(token))
    if not event:
        return 3
    if not kernel32.SetThreadExecutionState(ES_CONTINUOUS | ES_SYSTEM_REQUIRED | ES_DISPLAY_REQUIRED):
        return 4
    try:
        kernel32.WaitForSingleObject(event, minutes * 60_000 if minutes else 0xFFFFFFFF)
    finally:
        kernel32.SetThreadExecutionState(ES_CONTINUOUS)
    return 0


if __name__ == "__main__":
    sys.exit(main())
