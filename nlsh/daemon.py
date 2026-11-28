"""nlshd - the level-2 service. Frontends (the shell's `nlsh`, `nlsh yap`, the
desktop launcher) talk to it over a unix socket; the model itself stays in
Ollama / llama-server and nlshd is the broker in front of it.

Under systemd it is socket-activated (nlshd.socket, ListenStream=%t/nlsh/nlshd.sock,
SocketMode=0600). Without systemd, `nlsh daemon --foreground` binds the socket
itself. Either way it only answers connections from its own user (SO_PEERCRED).
"""

import os
import signal
import socket
import stat
import struct
import sys
import threading
import time

from . import __version__
from .broker import PROTOCOL, Broker
from .i18n import _
from .protocol import MAX_LINE, ProtocolError, decode, encode

SD_LISTEN_FDS_START = 3


class DaemonStartError(Exception):
    """User-facing (in the user's language)."""


def supported():
    """nlshd needs unix sockets with peer credentials (Linux). Elsewhere (Windows) the
    frontends run the broker in their own process (nlsh/service.py)."""
    return hasattr(socket, "AF_UNIX") and hasattr(socket, "SO_PEERCRED") and hasattr(os, "getuid")


def log(message):
    try:
        sys.stderr.write(f"nlshd: {message}\n")
        sys.stderr.flush()
    except (OSError, ValueError):
        pass


def systemd_socket(environ=None):
    """The listening socket passed by systemd socket activation, or None."""
    environ = os.environ if environ is None else environ
    if environ.get("LISTEN_PID") != str(os.getpid()):
        return None
    try:
        count = int(environ.get("LISTEN_FDS", "0"))
    except ValueError:
        return None
    for key in ("LISTEN_PID", "LISTEN_FDS", "LISTEN_FDNAMES"):
        environ.pop(key, None)
    if count < 1:
        return None
    os.set_inheritable(SD_LISTEN_FDS_START, False)
    return socket.socket(fileno=SD_LISTEN_FDS_START)


def bind_socket(path):
    """Bind `path` ourselves (no systemd): private directory, mode 0600, and never
    steal the socket of a daemon that is still running."""
    directory = os.path.dirname(os.path.abspath(path))
    try:
        os.makedirs(directory, mode=0o700, exist_ok=True)
        st = os.lstat(directory)
    except OSError as exc:
        raise DaemonStartError(_("Could not create the socket directory ({directory}): {error}",
                                 directory=directory, error=exc)) from None
    if not stat.S_ISDIR(st.st_mode) or st.st_uid != os.getuid():
        raise DaemonStartError(_("The socket directory is not safe (you do not own it, or it is a symlink): "
                                 "{directory}", directory=directory))
    if st.st_mode & 0o077:
        os.chmod(directory, 0o700)
    if os.path.lexists(path):
        if not stat.S_ISSOCK(os.lstat(path).st_mode):
            raise DaemonStartError(_("{path} is not a socket; not deleting it.", path=path))
        probe = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        probe.settimeout(1.0)
        try:
            probe.connect(path)
        except OSError:
            os.unlink(path)          # stale socket left by a crashed daemon
        else:
            raise DaemonStartError(_("nlshd is already running ({path}).", path=path))
        finally:
            probe.close()
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    old = os.umask(0o177)
    try:
        sock.bind(path)
    except OSError as exc:
        sock.close()
        raise DaemonStartError(_("Could not bind the socket ({path}): {error}", path=path, error=exc)) from None
    finally:
        os.umask(old)
    os.chmod(path, 0o600)
    sock.listen(16)
    return sock


def peer_uid(conn):
    try:
        creds = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
        return struct.unpack("3i", creds)[1]
    except (OSError, AttributeError):
        return None


class Server:
    def __init__(self, broker, sock, remove_path=None, idle_exit=0.0, conn_timeout=600.0, quiet=False):
        self.broker = broker
        self.sock = sock
        self.remove_path = remove_path
        self.idle_exit = idle_exit
        self.conn_timeout = conn_timeout
        self.quiet = quiet
        self._stop = threading.Event()
        self._active = 0
        self._last = time.monotonic()
        self._lock = threading.Lock()

    def log(self, message):
        if not self.quiet:
            log(message)

    def stop(self):
        self._stop.set()

    def serve_forever(self):
        self.sock.settimeout(0.5)
        try:
            while not self._stop.is_set():
                try:
                    conn, _addr = self.sock.accept()
                except socket.timeout:
                    if self.idle_exit and self._idle_for() > self.idle_exit:
                        self.log(_("idle for {seconds:g} s, exiting (socket activation starts it again)",
                                   seconds=self.idle_exit))
                        break
                    continue
                except OSError:
                    if self._stop.is_set():
                        break
                    raise
                threading.Thread(target=self._serve_conn, args=(conn,), daemon=True).start()
        finally:
            try:
                self.sock.close()
            except OSError:
                pass
            if self.remove_path:
                try:
                    os.unlink(self.remove_path)
                except OSError:
                    pass

    def _idle_for(self):
        with self._lock:
            return 0.0 if self._active else time.monotonic() - self._last

    def _serve_conn(self, conn):
        with self._lock:
            self._active += 1
        try:
            uid = peer_uid(conn)
            if uid is not None and uid != os.getuid():
                self.log(_("refused a connection from another user (uid {uid})", uid=uid))
                return
            conn.settimeout(self.conn_timeout)
            reader = conn.makefile("rb")
            while not self._stop.is_set():
                try:
                    line = reader.readline(MAX_LINE + 1)
                except (OSError, ValueError):
                    break
                if not line:
                    break
                started = time.monotonic()
                if len(line) > MAX_LINE:
                    response = {"v": PROTOCOL, "ok": False,
                                "error": {"code": "bad_request", "message": _("Request too large.")}}
                    request = None
                else:
                    try:
                        request = decode(line)
                    except ProtocolError as exc:
                        request = None
                        response = {"v": PROTOCOL, "ok": False,
                                    "error": {"code": "bad_request",
                                              "message": _("Invalid request: {error}", error=exc)}}
                    else:
                        response = self.broker.handle(request)
                op = request.get("op") if isinstance(request, dict) else "?"
                outcome = "ok" if response.get("ok") else response["error"]["code"]
                extra = ""
                if op == "act" and response.get("ok"):
                    res = response["result"]
                    extra = f" -> {res.get('action') or res.get('status')}"
                elif op == "run" and response.get("ok"):
                    res = response["result"]
                    extra = f" {res.get('action')} {res.get('status')}"
                self.log(_("{op} {outcome}{extra} ({seconds:.2f} s)", op=op, outcome=outcome, extra=extra,
                           seconds=time.monotonic() - started))
                try:
                    conn.sendall(encode(response))
                except OSError:
                    break
                if len(line) > MAX_LINE:
                    break
        finally:
            with self._lock:
                self._active -= 1
                self._last = time.monotonic()
            try:
                conn.close()
            except OSError:
                pass


def run(cfg, socket_path=None, idle_exit=0.0, broker=None):
    """Entry point of `nlsh daemon`. Returns an exit status."""
    sock = systemd_socket()
    activated = sock is not None
    remove = None
    path = socket_path or cfg.resolved_socket()
    if sock is None:
        sock = bind_socket(path)
        remove = path
    broker = broker or Broker(cfg, activated=activated)
    server = Server(broker, sock, remove_path=remove, idle_exit=idle_exit if activated else 0.0)

    def on_signal(signum, frame):
        server.stop()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    where = _("systemd socket") if activated else path
    log(_("nlsh {version} started (pid {pid}, {where}; model server {endpoint}, model {model}, "
          "action model {action_model}, keep_alive {keep_alive}, {warmup})",
          version=__version__, pid=os.getpid(), where=where, endpoint=cfg.endpoint, model=cfg.model,
          action_model=cfg.action_model or cfg.model, keep_alive=cfg.keep_alive or _("server default"),
          warmup=_("warm-up on") if cfg.warmup else _("warm-up off")))
    warmer = None
    if cfg.warmup and broker.warmer is None:
        from .warmup import Warmer, prompt_contexts
        # The action prompt(s): with the terminal rules (default) the window and `ai <sentence>`
        # share one prompt; with the terminal note there are two (terminal last).
        warmer = Warmer(cfg, broker.registry, broker.ctx, client_factory=broker.client_factory, log=log,
                        contexts=prompt_contexts())
        broker.warmer = warmer
        warmer.start()
        warmer.trigger(_("nlshd started"))         # the reason shows in the warm-up's log line
    try:
        server.serve_forever()
    finally:
        if warmer is not None:
            warmer.stop()
    log(_("stopped"))
    return 0
