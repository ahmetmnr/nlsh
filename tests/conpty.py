"""A Windows pseudo console (ConPTY) for tests: runs a console program on a private
console, sends it keys and keeps a picture of its screen (a small VT emulator over the
output ConPTY renders). Standard library only (ctypes). Windows 10 1809+.

Nothing here touches the real console of the test runner: the child gets its own
pseudo console, keys reach only that console, and closing it ends the child.

    with PseudoConsole('powershell.exe -NoLogo -NoProfile', env=env, cwd=work) as pc:
        pc.send("Get-Date\\r")
        pc.wait(lambda: "2026" in pc.text())

Keys: send() takes text (UTF-8; "\\r" is Enter, "\\x03" Ctrl+C, "\\x1b\\r" Alt+Enter) or
key() for one key with modifiers, written as a win32-input-mode sequence, so that the
console sees exactly that key event (Ctrl+Alt+Enter, Escape, F-keys...).
"""

import ctypes
import os
import re
import sys
import threading
import time
import unicodedata

AVAILABLE = sys.platform == "win32" and hasattr(ctypes, "WinDLL")

if AVAILABLE:
    from ctypes import wintypes as w

    _k32 = ctypes.WinDLL("kernel32", use_last_error=True)

    class _COORD(ctypes.Structure):
        _fields_ = [("X", w.SHORT), ("Y", w.SHORT)]

    class _STARTUPINFOW(ctypes.Structure):
        _fields_ = [("cb", w.DWORD), ("lpReserved", w.LPWSTR), ("lpDesktop", w.LPWSTR), ("lpTitle", w.LPWSTR),
                    ("dwX", w.DWORD), ("dwY", w.DWORD), ("dwXSize", w.DWORD), ("dwYSize", w.DWORD),
                    ("dwXCountChars", w.DWORD), ("dwYCountChars", w.DWORD), ("dwFillAttribute", w.DWORD),
                    ("dwFlags", w.DWORD), ("wShowWindow", w.WORD), ("cbReserved2", w.WORD),
                    ("lpReserved2", ctypes.c_void_p), ("hStdInput", w.HANDLE), ("hStdOutput", w.HANDLE),
                    ("hStdError", w.HANDLE)]

    class _STARTUPINFOEXW(ctypes.Structure):
        _fields_ = [("StartupInfo", _STARTUPINFOW), ("lpAttributeList", ctypes.c_void_p)]

    class _PROCESS_INFORMATION(ctypes.Structure):
        _fields_ = [("hProcess", w.HANDLE), ("hThread", w.HANDLE), ("dwProcessId", w.DWORD),
                    ("dwThreadId", w.DWORD)]

    _k32.CreatePipe.argtypes = [ctypes.POINTER(w.HANDLE), ctypes.POINTER(w.HANDLE), ctypes.c_void_p, w.DWORD]
    _k32.CreatePipe.restype = w.BOOL
    _HAS_CONPTY = hasattr(_k32, "CreatePseudoConsole")
    if _HAS_CONPTY:
        _k32.CreatePseudoConsole.argtypes = [_COORD, w.HANDLE, w.HANDLE, w.DWORD, ctypes.POINTER(w.HANDLE)]
        _k32.CreatePseudoConsole.restype = ctypes.c_long
        _k32.ClosePseudoConsole.argtypes = [w.HANDLE]
        _k32.ClosePseudoConsole.restype = None
        _k32.ResizePseudoConsole.argtypes = [w.HANDLE, _COORD]
    _k32.InitializeProcThreadAttributeList.argtypes = [ctypes.c_void_p, w.DWORD, w.DWORD, ctypes.POINTER(ctypes.c_size_t)]
    _k32.InitializeProcThreadAttributeList.restype = w.BOOL
    _k32.UpdateProcThreadAttribute.argtypes = [ctypes.c_void_p, w.DWORD, ctypes.c_size_t, ctypes.c_void_p,
                                               ctypes.c_size_t, ctypes.c_void_p, ctypes.c_void_p]
    _k32.UpdateProcThreadAttribute.restype = w.BOOL
    _k32.DeleteProcThreadAttributeList.argtypes = [ctypes.c_void_p]
    _k32.CreateProcessW.argtypes = [w.LPCWSTR, w.LPWSTR, ctypes.c_void_p, ctypes.c_void_p, w.BOOL, w.DWORD,
                                    ctypes.c_void_p, w.LPCWSTR, ctypes.POINTER(_STARTUPINFOEXW),
                                    ctypes.POINTER(_PROCESS_INFORMATION)]
    _k32.CreateProcessW.restype = w.BOOL
    _k32.ReadFile.argtypes = [w.HANDLE, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD), ctypes.c_void_p]
    _k32.ReadFile.restype = w.BOOL
    _k32.WriteFile.argtypes = [w.HANDLE, ctypes.c_void_p, w.DWORD, ctypes.POINTER(w.DWORD), ctypes.c_void_p]
    _k32.WriteFile.restype = w.BOOL
    _k32.CloseHandle.argtypes = [w.HANDLE]
    _k32.WaitForSingleObject.argtypes = [w.HANDLE, w.DWORD]
    _k32.WaitForSingleObject.restype = w.DWORD
    _k32.GetExitCodeProcess.argtypes = [w.HANDLE, ctypes.POINTER(w.DWORD)]
    _k32.TerminateProcess.argtypes = [w.HANDLE, w.UINT]
else:
    _HAS_CONPTY = False


def supported():
    return AVAILABLE and _HAS_CONPTY


# --- keys -----------------------------------------------------------------------------

SHIFT, ALT, CTRL = 0x0010, 0x0002, 0x0008          # SHIFT_PRESSED, LEFT_ALT_PRESSED, LEFT_CTRL_PRESSED
VK = {"enter": (0x0D, 0x1C, "\r"), "escape": (0x1B, 0x01, "\x1b"), "tab": (0x09, 0x0F, "\t"),
      "backspace": (0x08, 0x0E, "\b"), "up": (0x26, 0x48, ""), "down": (0x28, 0x50, ""),
      "left": (0x25, 0x4B, ""), "right": (0x27, 0x4D, ""), "home": (0x24, 0x47, ""), "end": (0x23, 0x4F, ""),
      "space": (0x20, 0x39, " "), "f24": (0x87, 0x00, "")}


def win32_key(name, mods=0, char=None):
    """One key press (down + up) as win32-input-mode: ESC [ Vk ; Sc ; Uc ; Kd ; Cs ; Rc _"""
    name = name.lower()
    if name in VK:
        vk, sc, uc = VK[name]
    elif len(name) == 1 and name.isalnum():
        vk, sc, uc = ord(name.upper()), 0, name
    else:
        raise ValueError(name)
    if char is not None:
        uc = char
    if mods & CTRL and len(uc) == 1 and uc.isalpha():
        uc = chr(ord(uc.upper()) - 64)
    code = ord(uc) if uc else 0
    return "".join(f"\x1b[{vk};{sc};{code};{down};{mods};1_" for down in (1, 0))


# --- screen -----------------------------------------------------------------------------

def _width(ch):
    if unicodedata.combining(ch):
        return 0
    return 2 if unicodedata.east_asian_width(ch) in ("W", "F") else 1


class Screen:
    """What a terminal would show: rows of characters, the cursor, and the lines that
    scrolled off the top. Enough VT for the output of ConPTY. Rows that continue on the
    next row (automatic wrap at the right margin) are joined into one logical line."""

    def __init__(self, cols, rows):
        self.cols, self.rows = cols, rows
        self.grid = [[" "] * cols for _ in range(rows)]
        self.wraps = [False] * rows            # row continues on the next one
        self.scrollback = []                   # (text, wraps)
        self.x = self.y = 0
        self.wrap_pending = False
        self.top, self.bottom = 0, rows - 1
        self.saved = (0, 0)
        self._state = "text"
        self._buf = ""
        self.replies = []          # answers the terminal owes the program (cursor position reports)

    # -- helpers
    def _scroll_up(self, n=1):
        for _ in range(n):
            line = self.grid.pop(self.top)
            wrapped = self.wraps.pop(self.top)
            if self.top == 0:
                self.scrollback.append(("".join(line), wrapped))
            self.grid.insert(self.bottom, [" "] * self.cols)
            self.wraps.insert(self.bottom, False)

    def _scroll_down(self, n=1):
        for _ in range(n):
            self.grid.pop(self.bottom)
            self.wraps.pop(self.bottom)
            self.grid.insert(self.top, [" "] * self.cols)
            self.wraps.insert(self.top, False)

    def _linefeed(self):
        if self.y == self.bottom:
            self._scroll_up()
        elif self.y < self.rows - 1:
            self.y += 1

    def _put(self, ch):
        wd = _width(ch)
        if wd == 0:
            return
        if self.wrap_pending:
            self.wraps[self.y] = True
            self.x = 0
            self._linefeed()
            self.wrap_pending = False
        self.grid[self.y][self.x] = ch
        if wd == 2 and self.x + 1 < self.cols:
            self.grid[self.y][self.x + 1] = ""
        if self.x + wd >= self.cols:
            self.wrap_pending = True
        else:
            self.x += wd

    def _clamp(self):
        self.x = max(0, min(self.cols - 1, self.x))
        self.y = max(0, min(self.rows - 1, self.y))
        self.wrap_pending = False

    # -- input
    def feed(self, text):
        for ch in text:
            st = self._state
            if st == "text":
                if ch == "\x1b":
                    self._state, self._buf = "esc", ""
                elif ch == "\r":
                    self.x, self.wrap_pending = 0, False
                elif ch == "\n":
                    self.wrap_pending = False
                    self._linefeed()
                elif ch == "\b":
                    self.x, self.wrap_pending = max(0, self.x - 1), False
                elif ch == "\t":
                    self.x = min(self.cols - 1, (self.x // 8 + 1) * 8)
                elif ch == "\x07" or ord(ch) < 0x20:
                    pass
                else:
                    self._put(ch)
            elif st == "esc":
                if ch == "[":
                    self._state, self._buf = "csi", ""
                elif ch == "]":
                    self._state, self._buf = "osc", ""
                elif ch in "()*+":
                    self._state = "charset"
                else:
                    self._state = "text"
                    self._esc(ch)
            elif st == "charset":
                self._state = "text"
            elif st == "osc":
                if ch == "\x07":
                    self._state = "text"
                elif ch == "\x1b":
                    self._state = "osc_esc"
                else:
                    self._buf += ch
            elif st == "osc_esc":
                self._state = "text"           # ESC \ ends it
            elif st == "csi":
                if "\x40" <= ch <= "\x7e":
                    self._state = "text"
                    self._csi(self._buf, ch)
                else:
                    self._buf += ch

    def _esc(self, ch):
        if ch == "7":
            self.saved = (self.x, self.y)
        elif ch == "8":
            self.x, self.y = self.saved
            self._clamp()
        elif ch == "M":
            if self.y == self.top:
                self._scroll_down()
            else:
                self.y = max(0, self.y - 1)
        elif ch == "D":
            self._linefeed()
        elif ch == "E":
            self.x = 0
            self._linefeed()
        elif ch == "c":
            self.__init__(self.cols, self.rows)

    def _csi(self, buf, final):
        private = buf.startswith("?") or buf.startswith(">")
        nums = [int(p) if p.isdigit() else None for p in buf.lstrip("?>=").split(";")] if buf.lstrip("?>=") else []

        def arg(i, default):
            return nums[i] if i < len(nums) and nums[i] is not None and nums[i] != 0 else default

        if private:
            return                                  # modes (cursor visibility, win32 input, focus)
        if final in "Hf":
            self.y, self.x = arg(0, 1) - 1, arg(1, 1) - 1
            self._clamp()
        elif final == "A":
            self.y = max(0, self.y - arg(0, 1))
            self.wrap_pending = False
        elif final == "B":
            self.y = min(self.rows - 1, self.y + arg(0, 1))
            self.wrap_pending = False
        elif final == "C":
            self.x = min(self.cols - 1, self.x + arg(0, 1))
            self.wrap_pending = False
        elif final == "D":
            self.x = max(0, self.x - arg(0, 1))
            self.wrap_pending = False
        elif final == "E":
            self.x, self.y = 0, min(self.rows - 1, self.y + arg(0, 1))
            self.wrap_pending = False
        elif final == "F":
            self.x, self.y = 0, max(0, self.y - arg(0, 1))
            self.wrap_pending = False
        elif final == "G":
            self.x = arg(0, 1) - 1
            self._clamp()
        elif final == "d":
            self.y = arg(0, 1) - 1
            self._clamp()
        elif final == "J":
            mode = nums[0] if nums and nums[0] is not None else 0
            if mode == 0:
                self.grid[self.y][self.x:] = [" "] * (self.cols - self.x)
                self.wraps[self.y] = False
                for r in range(self.y + 1, self.rows):
                    self.grid[r] = [" "] * self.cols
                    self.wraps[r] = False
            elif mode == 1:
                self.grid[self.y][:self.x + 1] = [" "] * (self.x + 1)
                for r in range(0, self.y):
                    self.grid[r] = [" "] * self.cols
                    self.wraps[r] = False
            elif mode == 2:
                self.grid = [[" "] * self.cols for _ in range(self.rows)]
                self.wraps = [False] * self.rows
            elif mode == 3:
                self.scrollback = []
        elif final == "K":
            mode = nums[0] if nums and nums[0] is not None else 0
            row = self.grid[self.y]
            if mode == 0:
                row[self.x:] = [" "] * (self.cols - self.x)
                self.wraps[self.y] = False
            elif mode == 1:
                row[:self.x + 1] = [" "] * (self.x + 1)
            else:
                self.grid[self.y] = [" "] * self.cols
                self.wraps[self.y] = False
        elif final == "X":
            n = arg(0, 1)
            for i in range(self.x, min(self.cols, self.x + n)):
                self.grid[self.y][i] = " "
        elif final == "P":
            n = arg(0, 1)
            row = self.grid[self.y]
            del row[self.x:self.x + n]
            row.extend([" "] * (self.cols - len(row)))
        elif final == "@":
            n = arg(0, 1)
            row = self.grid[self.y]
            row[self.x:self.x] = [" "] * n
            del row[self.cols:]
        elif final == "L":
            for _ in range(arg(0, 1)):
                self.grid.pop(self.bottom)
                self.wraps.pop(self.bottom)
                self.grid.insert(self.y, [" "] * self.cols)
                self.wraps.insert(self.y, False)
        elif final == "M":
            for _ in range(arg(0, 1)):
                self.grid.pop(self.y)
                self.wraps.pop(self.y)
                self.grid.insert(self.bottom, [" "] * self.cols)
                self.wraps.insert(self.bottom, False)
        elif final == "S":
            self._scroll_up(arg(0, 1))
        elif final == "T":
            self._scroll_down(arg(0, 1))
        elif final == "r":
            self.top = arg(0, 1) - 1
            self.bottom = arg(1, self.rows) - 1
            if not 0 <= self.top < self.bottom < self.rows:
                self.top, self.bottom = 0, self.rows - 1
            self.x = self.y = 0
        elif final == "n" and nums and nums[0] == 6:
            self.replies.append(f"\x1b[{self.y + 1};{self.x + 1}R")
        elif final == "s":
            self.saved = (self.x, self.y)
        elif final == "u":
            self.x, self.y = self.saved
            self._clamp()
        # m (colours), t, c, h/l and the rest: nothing to draw

    # -- views
    def row_text(self, y):
        return "".join(self.grid[y]).rstrip()

    def screen_lines(self):
        """The rows as they are (no joining)."""
        return [self.row_text(y) for y in range(self.rows)]

    def all_lines(self):
        """Logical lines: scrollback and screen, wrapped rows joined."""
        rows = self.scrollback + [("".join(self.grid[y]), self.wraps[y]) for y in range(self.rows)]
        lines, cur = [], ""
        for text, wrapped in rows:
            if wrapped:
                cur += text
            else:
                lines.append((cur + text).rstrip())
                cur = ""
        if cur:
            lines.append(cur.rstrip())
        while lines and not lines[-1]:
            lines.pop()
        return lines

    def cursor_row_text(self):
        """The logical line the cursor is on, up to the cursor's row."""
        y = self.y
        while y > 0 and self.wraps[y - 1]:
            y -= 1
        return "".join("".join(self.grid[r]) if r < self.y else self.row_text(r) for r in range(y, self.y + 1)).rstrip()


# --- the pseudo console ------------------------------------------------------------------

def _env_block(env):
    items = sorted(env.items(), key=lambda kv: kv[0].upper())
    block = "".join(f"{k}={v}\0" for k, v in items) + "\0"
    return ctypes.create_unicode_buffer(block, len(block))


class PseudoConsole:
    def __init__(self, command, cols=120, rows=40, env=None, cwd=None):
        if not supported():
            raise OSError("ConPTY is not available")
        self.cols, self.rows = cols, rows
        self.screen = Screen(cols, rows)
        self.raw = []
        self._lock = threading.Lock()
        self._decoder = __import__("codecs").getincrementaldecoder("utf-8")("replace")
        in_read, in_write, out_read, out_write = w.HANDLE(), w.HANDLE(), w.HANDLE(), w.HANDLE()
        if not _k32.CreatePipe(ctypes.byref(in_read), ctypes.byref(in_write), None, 0) or \
                not _k32.CreatePipe(ctypes.byref(out_read), ctypes.byref(out_write), None, 0):
            raise ctypes.WinError(ctypes.get_last_error())
        self._hpc = w.HANDLE()
        hr = _k32.CreatePseudoConsole(_COORD(cols, rows), in_read, out_write, 0, ctypes.byref(self._hpc))
        if hr != 0:
            raise OSError(f"CreatePseudoConsole failed: 0x{hr & 0xFFFFFFFF:08x}")
        size = ctypes.c_size_t()
        _k32.InitializeProcThreadAttributeList(None, 1, 0, ctypes.byref(size))
        self._attrs = ctypes.create_string_buffer(size.value)
        if not _k32.InitializeProcThreadAttributeList(self._attrs, 1, 0, ctypes.byref(size)):
            raise ctypes.WinError(ctypes.get_last_error())
        if not _k32.UpdateProcThreadAttribute(self._attrs, 0, 0x00020016, self._hpc, ctypes.sizeof(w.HANDLE),
                                              None, None):
            raise ctypes.WinError(ctypes.get_last_error())
        si = _STARTUPINFOEXW()
        si.StartupInfo.cb = ctypes.sizeof(_STARTUPINFOEXW)
        si.StartupInfo.dwFlags = 0x00000100        # STARTF_USESTDHANDLES, all NULL: the pseudo console
        si.lpAttributeList = ctypes.cast(self._attrs, ctypes.c_void_p)
        pi = _PROCESS_INFORMATION()
        flags = 0x00080000 | 0x00000400            # EXTENDED_STARTUPINFO_PRESENT | CREATE_UNICODE_ENVIRONMENT
        env_block = _env_block(env) if env is not None else None
        cmdline = ctypes.create_unicode_buffer(command)
        if not _k32.CreateProcessW(None, cmdline, None, None, False, flags,
                                   ctypes.cast(env_block, ctypes.c_void_p) if env_block is not None else None,
                                   cwd, ctypes.byref(si), ctypes.byref(pi)):
            err = ctypes.get_last_error()
            _k32.ClosePseudoConsole(self._hpc)
            raise ctypes.WinError(err)
        _k32.CloseHandle(pi.hThread)
        self._hproc = pi.hProcess
        self.pid = pi.dwProcessId
        _k32.CloseHandle(in_read)
        _k32.CloseHandle(out_write)
        self._in = in_write
        self._out = out_read
        self._closed = False
        self._reader = threading.Thread(target=self._read_loop, daemon=True)
        self._reader.start()

    def _read_loop(self):
        buf = ctypes.create_string_buffer(65536)
        n = w.DWORD()
        while True:
            if not _k32.ReadFile(self._out, buf, len(buf), ctypes.byref(n), None) or n.value == 0:
                break
            data = buf.raw[:n.value]
            text = self._decoder.decode(data)
            with self._lock:
                self.raw.append(data)
                self.screen.feed(text)
                replies, self.screen.replies = self.screen.replies, []
            for r in replies:
                self.send(r)

    # -- input
    def send(self, text):
        if self._closed:
            return
        data = text.encode("utf-8")
        written = w.DWORD()
        while data:
            if not _k32.WriteFile(self._in, data, len(data), ctypes.byref(written), None):
                raise ctypes.WinError(ctypes.get_last_error())
            data = data[written.value:]

    def type(self, text, delay=0.0):
        """Text as typed, one character at a time when delay > 0."""
        if delay <= 0:
            self.send(text)
            return
        for ch in text:
            self.send(ch)
            time.sleep(delay)

    def key(self, name, mods=0, char=None):
        self.send(win32_key(name, mods, char))

    # -- output
    def text(self):
        with self._lock:
            return "\n".join(self.screen.all_lines())

    def lines(self):
        with self._lock:
            return [ln for ln in self.screen.all_lines() if ln.strip()]

    def screen_lines(self):
        with self._lock:
            return self.screen.screen_lines()

    def cursor_line(self):
        with self._lock:
            return self.screen.cursor_row_text()

    def cursor(self):
        with self._lock:
            return self.screen.x, self.screen.y

    def raw_text(self):
        with self._lock:
            return b"".join(self.raw).decode("utf-8", "replace")

    def alive(self):
        return _k32.WaitForSingleObject(self._hproc, 0) != 0

    def exit_code(self):
        code = w.DWORD()
        _k32.GetExitCodeProcess(self._hproc, ctypes.byref(code))
        return code.value

    def wait(self, predicate, timeout=20.0, interval=0.05):
        deadline = time.monotonic() + timeout
        while True:
            if predicate():
                return True
            if time.monotonic() >= deadline:
                return False
            time.sleep(interval)

    def wait_text(self, pattern, timeout=20.0):
        rx = re.compile(pattern, re.M)
        return self.wait(lambda: rx.search(self.text()) is not None, timeout)

    # -- end
    def close(self, timeout=5.0):
        if self._closed:
            return
        self._closed = True
        _k32.CloseHandle(self._in)
        # ClosePseudoConsole waits until its output is drained: the reader keeps reading.
        _k32.ClosePseudoConsole(self._hpc)
        if _k32.WaitForSingleObject(self._hproc, int(timeout * 1000)) != 0:
            _k32.TerminateProcess(self._hproc, 1)
            _k32.WaitForSingleObject(self._hproc, 2000)
        self._reader.join(timeout)
        _k32.CloseHandle(self._out)
        _k32.CloseHandle(self._hproc)
        _k32.DeleteProcThreadAttributeList(self._attrs)

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        self.close()
        return False
