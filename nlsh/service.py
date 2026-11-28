"""Frontend side of level 2: one object that reaches nlshd over its socket when it
is up and otherwise runs the very same Broker in this process.

    service = connect(cfg)          # never fails because the daemon is down
    sug = service.suggest(text)     # level 1 (shell)
    res = service.act(text)         # level 2 (desktop actions)
    out = service.run(token=res["token"], confirmed=True)

With daemon = "auto" (default) the switch is invisible: same results, same
errors, same exit codes. "off" never uses the daemon, "on" requires it.
"""

import os
import socket

from . import i18n
from .actions import ActionError
from .broker import PROTOCOL, Broker
from .client import ModelError, make_client
from .i18n import _
from .protocol import Connection, DaemonUnavailable

# Safe to repeat locally if the daemon disappears mid-request ("run" is not).
_IDEMPOTENT = {"ping", "suggest", "explain", "act", "actions", "warm", "undo", "history"}
_FALLBACK_CODES = {"endpoint_mismatch", "version"}


class ServiceError(Exception):
    """User-facing (UI language). `code` is the protocol error code."""

    def __init__(self, code, message):
        super().__init__(message)
        self.code = code


class ConfirmRequired(ServiceError):
    pass


def _settings(cfg):
    return {"endpoint": cfg.endpoint, "model": cfg.model, "action_model": cfg.action_model,
            "pipeline": cfg.pipeline, "temperature": cfg.temperature, "max_tokens": cfg.max_tokens,
            "timeout": cfg.timeout, "json_mode": cfg.json_mode, "excerpt_chars": cfg.excerpt_chars,
            "max_excerpts": cfg.max_excerpts, "context_chars": cfg.context_chars,
            "keep_alive": cfg.keep_alive, "lang": i18n.language(), "chain_actions": cfg.chain_actions}


def _shell_fields(shell, ps_exe):
    """Only what differs from a bash request is sent, so bash requests stay as they were."""
    if not shell or shell == "bash":
        return {}
    fields = {"shell": shell}
    if ps_exe:
        fields["ps_exe"] = ps_exe
    return fields


class LocalTransport:
    via = "local"

    def __init__(self, cfg, broker=None):
        self.broker = broker or Broker(cfg)

    def call(self, op, **fields):
        request = {"v": PROTOCOL, "op": op}
        request.update(fields)
        return self.broker.handle(request, debug=bool(os.environ.get("NLSH_DEBUG")))

    def close(self):
        pass


class DaemonTransport:
    via = "daemon"

    def __init__(self, path, timeout):
        self.path = path
        self.conn = Connection(path, timeout=timeout)

    def call(self, op, **fields):
        return self.conn.call(op, **fields)

    def close(self):
        self.conn.close()


class Service:
    def __init__(self, cfg, transport, local_factory=None):
        self.cfg = cfg
        self.transport = transport
        self._local_factory = local_factory or (lambda: LocalTransport(cfg))

    @property
    def via(self):
        return self.transport.via

    def _to_local(self):
        self.transport.close()
        self.transport = self._local_factory()

    def call(self, op, **fields):
        fields.setdefault("settings", _settings(self.cfg))
        try:
            response = self.transport.call(op, **fields)
        except DaemonUnavailable:
            if op not in _IDEMPOTENT:
                raise ServiceError("daemon", _("Lost the connection to nlshd; it is not known whether "
                                               "the action was done.")) from None
            if self.cfg.daemon == "on":
                raise ModelError(_("Lost the connection to nlshd (daemon = \"on\").")) from None
            self._to_local()
            response = self.transport.call(op, **fields)
        except (socket.timeout, TimeoutError):
            raise ModelError(_("nlshd did not answer within {seconds} seconds.",
                               seconds=f"{self.transport.conn.timeout:g}")) from None
        if not response.get("ok"):
            err = response.get("error") or {}
            code, message = err.get("code", "internal"), err.get("message", _("unknown error"))
            if code in _FALLBACK_CODES and self.via == "daemon" and self.cfg.daemon != "on":
                self._to_local()
                return self.call(op, **fields)
            if code == "model":
                raise ModelError(message)
            if code == "confirm_required":
                raise ConfirmRequired(code, message)
            raise ServiceError(code, message)
        return response.get("result") or {}

    # -- level 1 ---------------------------------------------------------------------
    def suggest(self, text, cwd=None, shell=None, ps_exe=None):
        """shell: None/"bash" (the 0.6.0 request) or "powershell" (0.7.0, with the
        requesting PowerShell's executable)."""
        from .suggest import Suggestion
        fields = _shell_fields(shell, ps_exe)
        data = self.call("suggest", text=text, cwd=cwd or os.getcwd(),
                         path=os.environ.get("PATH", os.defpath), **fields)
        return Suggestion.from_dict(data)

    def explain(self, command, status, output, shell=None, ps_exe=None):
        return self.call("explain", command=command, status=str(status), output=output or "",
                         path=os.environ.get("PATH", os.defpath), **_shell_fields(shell, ps_exe))

    # -- level 2 ---------------------------------------------------------------------
    def act(self, text, context=None):
        """context "terminal": `ai <sentence>` in a shell (shell work is no action)."""
        if context:
            return self.call("act", text=text, context=context)
        return self.call("act", text=text)

    def run(self, token=None, action=None, params=None, confirmed=False, dry_run=False, env=None):
        fields = {"confirmed": bool(confirmed), "dry_run": bool(dry_run)}
        if token is not None:
            fields["token"] = token
        else:
            fields["action"], fields["params"] = action, params or {}
        if env is None:
            env = {k: os.environ[k] for k in ("WAYLAND_DISPLAY", "DISPLAY", "XAUTHORITY") if k in os.environ}
        fields["env"] = env
        return self.call("run", **fields)

    def actions(self):
        return self.call("actions").get("actions", [])

    def catalogue(self):
        """{"actions": [...], "errors": [problems of the user-defined actions]}"""
        return self.call("actions")

    def undo(self):
        """Plans the undo of the most recent reversible action (like act: preview + token)."""
        return self.call("undo")

    def history(self, limit=20):
        return self.call("history", limit=limit)

    def warm(self, reason=None):
        """Ask nlshd to pre-process the action prompt. Never waits for the model and
        never fails: in-process (no nlshd) it does nothing."""
        if self.via != "daemon":
            return "off"
        try:
            return self.call("warm", reason=reason or _("frontend")).get("state", "?")
        except (ServiceError, ModelError):
            return "error"

    def ping(self):
        return self.call("ping")

    def close(self):
        self.transport.close()


def _daemon_timeout(cfg):
    # Up to three model calls for a suggestion (plan, generate, retry) plus slack.
    return cfg.timeout * 3 + 15


def connect(cfg, broker_factory=None):
    """A Service; never fails just because nlshd is down (unless daemon = "on").
    Raises ModelError for an invalid endpoint, exactly like level 1 did."""
    make_client(cfg)          # same early 'endpoint' validation (and errors) as before
    local = (lambda: LocalTransport(cfg, broker_factory() if broker_factory else None))
    if not hasattr(socket, "AF_UNIX"):        # Windows: no nlshd, the broker runs in this process
        if cfg.daemon == "on":
            raise ModelError(_("nlshd is not available on this system (no Unix sockets); set daemon = \"auto\"."))
        return Service(cfg, local(), local)
    if cfg.daemon != "off":
        transport = DaemonTransport(cfg.resolved_socket(), _daemon_timeout(cfg))
        try:
            transport.conn.connect()
        except DaemonUnavailable as exc:
            if cfg.daemon == "on":
                raise ModelError(_("Cannot connect to nlshd ({socket}): {error}. "
                                   "Service: systemctl --user start nlshd.socket",
                                   socket=cfg.resolved_socket(), error=exc)) from None
        else:
            return Service(cfg, transport, local)
    return Service(cfg, local(), local)


def check_daemon(cfg, timeout=3.0):
    """(state, info) for `nlsh doctor`: state is "up", "down" or "mismatch"."""
    conn = Connection(cfg.resolved_socket(), connect_timeout=1.0, timeout=timeout)
    try:
        response = conn.call("ping", settings={"endpoint": cfg.endpoint})
    except (DaemonUnavailable, socket.timeout, TimeoutError) as exc:
        return "down", str(exc)
    finally:
        conn.close()
    if response.get("ok"):
        return "up", response["result"]
    err = response.get("error") or {}
    return ("mismatch" if err.get("code") == "endpoint_mismatch" else "down"), err.get("message", "")


__all__ = ["connect", "Service", "ServiceError", "ConfirmRequired", "ActionError", "check_daemon"]
