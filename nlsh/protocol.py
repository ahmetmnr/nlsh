"""nlshd wire protocol: newline-delimited JSON over a unix stream socket.

One request per line, one response per line, in order; a connection may carry
several requests. Every message carries "v": PROTOCOL. Lines are UTF-8 JSON
objects of at most MAX_LINE bytes.
"""

import json
import socket

from .broker import PROTOCOL
from .i18n import _

MAX_LINE = 1 << 20


class DaemonUnavailable(Exception):
    """Could not reach nlshd (no socket, nobody listening, connection lost).
    The message is user-facing (it may be shown, e.g. by `nlsh doctor`)."""


class ProtocolError(Exception):
    """A line that is not a protocol message (user-facing text)."""


def encode(message):
    return json.dumps(message, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + b"\n"


def decode(line):
    if len(line) > MAX_LINE:
        raise ProtocolError(_("line too long"))
    try:
        value = json.loads(line.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        raise ProtocolError(_("not JSON")) from None
    if not isinstance(value, dict):
        raise ProtocolError(_("not a JSON object"))
    return value


class Connection:
    """Client side. Raises DaemonUnavailable when nothing answers."""

    def __init__(self, path, connect_timeout=2.0, timeout=60.0):
        self.path = path
        self.connect_timeout = connect_timeout
        self.timeout = timeout
        self._sock = None
        self._file = None
        self._next_id = 0

    def connect(self):
        if self._sock is not None:
            return
        if not hasattr(socket, "AF_UNIX"):
            raise DaemonUnavailable(_("unix sockets are not available"))
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(self.connect_timeout)
        try:
            sock.connect(self.path)
        except OSError as exc:
            sock.close()
            raise DaemonUnavailable(str(exc)) from None
        self._sock = sock
        self._file = sock.makefile("rb")

    def call(self, op, timeout=None, **fields):
        """Raw response dict. DaemonUnavailable if the daemon vanished; socket.timeout
        (TimeoutError) if it did not answer within `timeout` seconds."""
        self.connect()
        self._next_id += 1
        request = {"v": PROTOCOL, "id": self._next_id, "op": op}
        request.update(fields)
        try:
            self._sock.settimeout(self.timeout if timeout is None else timeout)
            self._sock.sendall(encode(request))
            line = self._file.readline(MAX_LINE + 1)
        except (socket.timeout, TimeoutError):
            self.close()
            raise
        except OSError as exc:
            self.close()
            raise DaemonUnavailable(str(exc)) from None
        if not line:
            self.close()
            raise DaemonUnavailable(_("connection closed"))
        try:
            response = decode(line)
        except ProtocolError as exc:
            self.close()
            raise DaemonUnavailable(_("bad response: {error}", error=exc)) from None
        return response

    def close(self):
        for obj in (self._file, self._sock):
            try:
                if obj is not None:
                    obj.close()
            except OSError:
                pass
        self._file = self._sock = None
