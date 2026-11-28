"""Windows console input (0.7.0): how a suggested command reaches the PowerShell prompt.

PowerShell's line editor (PSReadLine) has no way to start a prompt with text in it,
and nothing outside a key handler can change its buffer. So after `ai <sentence>` (or
`ai voice`) wrote the suggestion into its pending file, the helper puts one private
key chord (PREFILL_CHORD, Ctrl+Shift+F24 - no keyboard has an F24 key) into the
console's input queue with WriteConsoleInputW. The next prompt reads it first; the
profile script (shell/nlsh.ps1) binds that chord to a handler that replaces the empty
line with the pending command. Nothing runs until the user presses Enter: the chord
only fills the line, exactly like the terminal's status-report answer does in bash.

Without PSReadLine (e.g. Windows PowerShell with a screen reader on) the console's
own line editor reads the input; type_text() then puts the command's characters into
the queue, which the console shows as typed and editable.

Only processes attached to the same console can write to its input queue; this
writes to its own console (CONIN$), never to another window.
"""

import functools
import sys

PREFILL_CHORD = "Ctrl+Shift+F24"
VK_F24 = 0x87
SHIFT_PRESSED = 0x0010
LEFT_CTRL_PRESSED = 0x0008
KEY_EVENT = 0x0001


# Once per process: the records built by _records() must be of the very INPUT_RECORD
# class that WriteConsoleInputW's argtypes name (a second definition is another type).
@functools.lru_cache(maxsize=None)
def _api():
    import ctypes
    from ctypes import wintypes as w

    class KEY_EVENT_RECORD(ctypes.Structure):
        _fields_ = [("bKeyDown", w.BOOL), ("wRepeatCount", w.WORD), ("wVirtualKeyCode", w.WORD),
                    ("wVirtualScanCode", w.WORD), ("uChar", w.WCHAR), ("dwControlKeyState", w.DWORD)]

    class _Event(ctypes.Union):
        _fields_ = [("KeyEvent", KEY_EVENT_RECORD), ("_pad", ctypes.c_byte * 16)]

    class INPUT_RECORD(ctypes.Structure):
        _fields_ = [("EventType", w.WORD), ("Event", _Event)]

    k32 = ctypes.WinDLL("kernel32", use_last_error=True)
    k32.CreateFileW.restype = w.HANDLE
    k32.CreateFileW.argtypes = [w.LPCWSTR, w.DWORD, w.DWORD, ctypes.c_void_p, w.DWORD, w.DWORD, w.HANDLE]
    k32.WriteConsoleInputW.argtypes = [w.HANDLE, ctypes.POINTER(INPUT_RECORD), w.DWORD, ctypes.POINTER(w.DWORD)]
    k32.WriteConsoleInputW.restype = w.BOOL
    k32.GetConsoleMode.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
    k32.CloseHandle.argtypes = [w.HANDLE]
    return ctypes, w, k32, INPUT_RECORD


def _records(keys):
    """keys: [(virtual key, character, control key state)] -> INPUT_RECORD array (down + up each)."""
    ctypes, _w, _k32, INPUT_RECORD = _api()
    recs = (INPUT_RECORD * (2 * len(keys)))()
    i = 0
    for vk, char, state in keys:
        for down in (True, False):
            recs[i].EventType = KEY_EVENT
            ke = recs[i].Event.KeyEvent
            ke.bKeyDown = down
            ke.wRepeatCount = 1
            ke.wVirtualKeyCode = vk
            ke.wVirtualScanCode = 0
            ke.uChar = char
            ke.dwControlKeyState = state
            i += 1
    return recs


def _write(keys):
    """Writes key events into this process's console input. False when there is no console."""
    if sys.platform != "win32" or not keys:
        return False
    try:
        ctypes, w, k32, _rec = _api()
    except (ImportError, OSError, AttributeError):
        return False
    handle = k32.CreateFileW("CONIN$", 0x80000000 | 0x40000000, 0x1 | 0x2, None, 3, 0, None)
    if not handle or handle == w.HANDLE(-1).value:
        return False
    try:
        mode = w.DWORD()
        if not k32.GetConsoleMode(handle, ctypes.byref(mode)):
            return False                  # not a console (redirected, a pipe)
        recs = _records(keys)
        written = w.DWORD()
        return bool(k32.WriteConsoleInputW(handle, recs, len(recs), ctypes.byref(written))) \
            and written.value == len(recs)
    finally:
        k32.CloseHandle(handle)


def inject_prefill_key():
    """PREFILL_CHORD into the console input (PSReadLine reads it at the next prompt)."""
    return _write([(VK_F24, "\0", LEFT_CTRL_PRESSED | SHIFT_PRESSED)])


def type_text(text):
    """The characters of one line as typed keys (the console's own line editor, no PSReadLine).
    Control characters (and so a newline: nothing is ever submitted) are left out."""
    chars = [c for c in str(text) if c >= " " and c != "\x7f"]
    return _write([(0, c, 0) for c in chars])


__all__ = ["PREFILL_CHORD", "inject_prefill_key", "type_text"]
