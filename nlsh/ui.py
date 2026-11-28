"""Terminal output helpers. All messages go to stderr with an "nlsh:" prefix."""

import os
import sys

from .i18n import _

RESET = "\033[0m"
DIM = "\033[2m"
BOLD = "\033[1m"
RED = "\033[1;31m"
YELLOW = "\033[1;33m"
GREEN = "\033[32m"
CYAN = "\033[36m"


_VT = {}


def _windows_vt(stream):
    """Windows console: turn on escape-sequence processing (Windows 10+) once per
    stream; False where that is not possible (then no colours, no meter)."""
    try:
        fd = stream.fileno()
    except (AttributeError, OSError, ValueError):
        return False
    if fd not in _VT:
        try:
            import ctypes
            import msvcrt
            from ctypes import wintypes
            k32 = ctypes.WinDLL("kernel32")
            handle = msvcrt.get_osfhandle(fd)
            mode = wintypes.DWORD()
            ok = bool(k32.GetConsoleMode(wintypes.HANDLE(handle), ctypes.byref(mode)))
            # ENABLE_PROCESSED_OUTPUT | ENABLE_VIRTUAL_TERMINAL_PROCESSING
            ok = ok and bool(k32.SetConsoleMode(wintypes.HANDLE(handle), mode.value | 0x0001 | 0x0004))
        except (ImportError, OSError, ValueError, AttributeError):
            ok = False
        _VT[fd] = ok
    return _VT[fd]


def color_enabled(stream=None):
    stream = stream or sys.stderr
    if os.environ.get("NO_COLOR") or os.environ.get("TERM") == "dumb":
        return False
    try:
        if not stream.isatty():
            return False
    except (AttributeError, ValueError):
        return False
    return _windows_vt(stream) if sys.platform == "win32" else True


def paint(text, style, stream=None):
    if style and color_enabled(stream):
        return f"{style}{text}{RESET}"
    return text


def say(message, style=None, stream=None):
    stream = stream or sys.stderr
    try:
        stream.write(paint("nlsh: ", DIM, stream) + paint(message, style, stream) + "\n")
        stream.flush()
    except (OSError, ValueError):
        pass


class Thinking:
    """Shows a transient 'thinking' line on a terminal and erases it afterwards."""

    def __init__(self, text=None, enabled=True, stream=None):
        self.stream = stream or sys.stderr
        self.text = text or _("thinking…")
        self.active = enabled and color_enabled(self.stream)

    def __enter__(self):
        if self.active:
            try:
                self.stream.write(paint("nlsh: " + self.text, DIM, self.stream))
                self.stream.flush()
            except (OSError, ValueError):
                self.active = False
        return self

    def __exit__(self, *exc):
        if self.active:
            try:
                self.stream.write("\r\033[K")
                self.stream.flush()
            except (OSError, ValueError):
                pass
        return False
