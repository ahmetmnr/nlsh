"""`nlsh window` on Windows (0.7.0): the one-line launcher window in Tk.

The same window as the GTK one (nlsh/gui.py), with the same state machine
(gui.LauncherController): a one-line entry, a microphone button (nlsh.voice.VoiceInput)
and the result below it. Enter sends (and confirms a `confirm` action), Esc closes,
Ctrl+M starts or stops listening. tkinter comes with the Python installer from
python.org, so nothing has to be installed.

  * Worker threads never touch a widget: LauncherController's view.post() puts the
    callable into a queue that the Tk thread empties every 40 ms (after()).
  * One window: a named mutex (Local\\nlsh-window); a second start finds the first
    window (class TkTopLevel, title "nlsh", a Python process) and brings it to the
    front instead (the process Explorer starts for the hotkey may set the foreground).
  * Per-monitor DPI aware (SetProcessDpiAwarenessContext before Tk exists), so the
    text is sharp; Segoe UI; light or dark after the apps' theme (AppsUseLightTheme,
    only read), with a dark title bar when dark (DwmSetWindowAttribute 20).
  * Centered on the monitor under the mouse pointer, a fifth of the way down, topmost
    while open. The Start-menu shortcut starts it with pythonw.exe (no console window).
  * Requests run in this process (no nlshd on Windows); with `warmup` on, the action
    prompt is sent to the model server while the user types (nlsh/warmup.py), as nlshd
    does on Linux when the window opens.
"""

import ctypes
import queue
import sys

from .client import ModelError
from .gui import LauncherController
from .i18n import _

TITLE = "nlsh"
MUTEX_NAME = "Local\\nlsh-window"
TK_CLASS = "TkTopLevel"
ERROR_ALREADY_EXISTS = 183
POLL_MS = 40
WIDTH = 640                 # logical pixels (96 dpi)
MAX_LINES = 12
MIC_GLYPH = ""        # Segoe Fluent Icons / Segoe MDL2 Assets: Microphone

PALETTES = {
    # Windows 11 (Fluent) colours
    "light": {"bg": "#f3f3f3", "fg": "#1b1b1b", "entry": "#ffffff", "border": "#c8c8c8", "focus": "#005fb8",
              "dim": "#616161", "error": "#c42b1c", "warning": "#9d5d00", "ok": "#0f7b0f", "button": "#fbfbfb",
              "button_active": "#e0e0e0", "listening": "#c42b1c", "listening_fg": "#ffffff", "select": "#0078d4",
              "select_fg": "#ffffff", "tip": "#ffffff"},
    "dark": {"bg": "#202020", "fg": "#ffffff", "entry": "#2d2d2d", "border": "#454545", "focus": "#60cdff",
             "dim": "#a0a0a0", "error": "#ff99a4", "warning": "#fce100", "ok": "#6ccb5f", "button": "#2d2d2d",
             "button_active": "#3d3d3d", "listening": "#c42b1c", "listening_fg": "#ffffff", "select": "#0078d4",
             "select_fg": "#ffffff", "tip": "#2b2b2b"},
}
KIND_COLOURS = {"error": "error", "warning": "warning", "ok": "ok", "busy": "dim"}


# --- Windows bits (ctypes; read-only except for our own window) -------------------------------------------

def set_dpi_awareness():
    """Per-monitor DPI awareness v2 (Windows 10 1703+), else per-monitor, else system. Before Tk starts."""
    if sys.platform != "win32":
        return None
    try:
        user32 = ctypes.WinDLL("user32")
        user32.SetProcessDpiAwarenessContext.argtypes = [ctypes.c_void_p]
        if user32.SetProcessDpiAwarenessContext(ctypes.c_void_p(-4)):       # PER_MONITOR_AWARE_V2
            return "per-monitor-v2"
    except (OSError, AttributeError):
        pass
    try:
        if ctypes.WinDLL("shcore").SetProcessDpiAwareness(2) == 0:            # PROCESS_PER_MONITOR_DPI_AWARE
            return "per-monitor"
    except (OSError, AttributeError):
        pass
    try:
        return "system" if ctypes.WinDLL("user32").SetProcessDPIAware() else None
    except (OSError, AttributeError):
        return None


def light_theme(read=None):
    """True unless the apps' theme is dark (HKCU ... Themes\\Personalize AppsUseLightTheme = 0)."""
    if read is None:
        def read():
            import winreg
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER,
                                r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize") as key:
                return winreg.QueryValueEx(key, "AppsUseLightTheme")[0]
    try:
        return read() != 0
    except (OSError, ImportError, TypeError):
        return True


class SingleInstance:
    """A named mutex held while the window is open."""

    def __init__(self, name=MUTEX_NAME):
        self.name = name
        self.handle = None

    def acquire(self):
        """True for the first instance; False when another one holds the mutex."""
        if sys.platform != "win32":
            return True
        from ctypes import wintypes
        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.CreateMutexW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.LPCWSTR]
        kernel32.CreateMutexW.restype = wintypes.HANDLE
        handle = kernel32.CreateMutexW(None, False, self.name)
        already = ctypes.get_last_error() == ERROR_ALREADY_EXISTS
        if not handle:
            return True                 # cannot tell: better two windows than none
        if already:
            kernel32.CloseHandle(wintypes.HANDLE(handle))
            return False
        self.handle = handle
        return True

    def release(self):
        if self.handle:
            from ctypes import wintypes
            ctypes.WinDLL("kernel32").CloseHandle(wintypes.HANDLE(self.handle))
            self.handle = None


def _process_image(pid):
    from ctypes import wintypes
    kernel32 = ctypes.WinDLL("kernel32")
    kernel32.OpenProcess.restype = wintypes.HANDLE
    kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    handle = kernel32.OpenProcess(0x1000, False, pid)            # PROCESS_QUERY_LIMITED_INFORMATION
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(1024)
        buf = ctypes.create_unicode_buffer(1024)
        kernel32.QueryFullProcessImageNameW.argtypes = [wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR,
                                                        ctypes.POINTER(wintypes.DWORD)]
        ok = kernel32.QueryFullProcessImageNameW(handle, 0, buf, ctypes.byref(size))
        return buf.value if ok else ""
    finally:
        kernel32.CloseHandle(wintypes.HANDLE(handle))


def find_window(title=TITLE, own_pid=None):
    """The HWND of a running nlsh window (a TkTopLevel titled `title` in a python/pythonw process), or None."""
    if sys.platform != "win32":
        return None
    import os
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32")
    own_pid = os.getpid() if own_pid is None else own_pid
    found = []
    proto = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

    def each(hwnd, _lparam):
        name = ctypes.create_unicode_buffer(64)
        user32.GetClassNameW(hwnd, name, 64)
        if name.value != TK_CLASS:
            return True
        text = ctypes.create_unicode_buffer(64)
        user32.GetWindowTextW(hwnd, text, 64)
        if text.value != title:
            return True
        pid = wintypes.DWORD()
        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(pid))
        image = os.path.basename(_process_image(pid.value)).lower()
        if pid.value != own_pid and image.startswith("python"):
            found.append(hwnd)
            return False
        return True
    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
    user32.EnumWindows(proto(each), 0)
    return found[0] if found else None


def bring_to_front(hwnd):
    from ctypes import wintypes
    user32 = ctypes.WinDLL("user32")
    user32.IsIconic.argtypes = [wintypes.HWND]
    user32.ShowWindow.argtypes = [wintypes.HWND, ctypes.c_int]
    user32.SetForegroundWindow.argtypes = [wintypes.HWND]
    if user32.IsIconic(hwnd):
        user32.ShowWindow(hwnd, 9)                                 # SW_RESTORE
    return bool(user32.SetForegroundWindow(hwnd))


def _work_area(x=None, y=None):
    """(left, top, right, bottom) of the work area of the monitor under the mouse pointer, or None."""
    if sys.platform != "win32":
        return None
    from ctypes import wintypes

    class MONITORINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("rcMonitor", wintypes.RECT), ("rcWork", wintypes.RECT),
                    ("dwFlags", wintypes.DWORD)]
    user32 = ctypes.WinDLL("user32")
    point = wintypes.POINT()
    user32.GetCursorPos(ctypes.byref(point))
    user32.MonitorFromPoint.argtypes = [wintypes.POINT, wintypes.DWORD]
    user32.MonitorFromPoint.restype = wintypes.HMONITOR
    monitor = user32.MonitorFromPoint(point, 2)                        # MONITOR_DEFAULTTONEAREST
    info = MONITORINFO()
    info.cbSize = ctypes.sizeof(info)
    user32.GetMonitorInfoW.argtypes = [wintypes.HMONITOR, ctypes.POINTER(MONITORINFO)]
    if not monitor or not user32.GetMonitorInfoW(monitor, ctypes.byref(info)):
        return None
    r = info.rcWork
    return r.left, r.top, r.right, r.bottom


def _dark_title_bar(hwnd):
    try:
        dwm = ctypes.WinDLL("dwmapi")
        value = ctypes.c_int(1)
        dwm.DwmSetWindowAttribute(ctypes.c_void_p(hwnd), 20, ctypes.byref(value), ctypes.sizeof(value))
    except (OSError, AttributeError):
        pass


def _app_id():
    try:
        ctypes.WinDLL("shell32").SetCurrentProcessExplicitAppUserModelID(ctypes.c_wchar_p("nlsh.Launcher"))
    except (OSError, AttributeError):
        pass


# --- the view ----------------------------------------------------------------------------------------------

def icon_font(families):
    for name in ("Segoe Fluent Icons", "Segoe MDL2 Assets"):
        if name in families:
            return name
    return None


class TkView:
    """What LauncherController talks to (show, close_later, post, set_entry, set_listening), built on `root`."""

    def __init__(self, root, palette, scale=1.0):
        import tkinter as tk
        from tkinter import font as tkfont
        self.tk, self.root, self.p, self.scale = tk, root, palette, scale
        self.queue = queue.Queue()
        self.closed = False
        self.controller = None
        px = lambda n: max(1, int(round(n * scale)))         # noqa: E731
        self.px = px
        families = set(tkfont.families(root))
        ui = "Segoe UI" if "Segoe UI" in families else "TkDefaultFont"
        self.entry_font = tkfont.Font(root, family=ui, size=12)
        self.text_font = tkfont.Font(root, family=ui, size=10)
        root.title(TITLE)
        root.configure(bg=palette["bg"])
        root.resizable(False, False)
        outer = tk.Frame(root, bg=palette["bg"], padx=px(14), pady=px(12))
        outer.pack(fill="both", expand=True)
        row = tk.Frame(outer, bg=palette["bg"])
        row.pack(fill="x")
        self.var = tk.StringVar(root)
        mic_font = icon_font(families)
        self.mic = tk.Button(row, text=MIC_GLYPH if mic_font else "Mic",
                             font=(mic_font, 13) if mic_font else self.text_font, relief="flat", bd=0,
                             bg=palette["button"], fg=palette["fg"], activebackground=palette["button_active"],
                             activeforeground=palette["fg"], highlightthickness=1,
                             highlightbackground=palette["border"], highlightcolor=palette["focus"],
                             padx=px(10), pady=px(4), cursor="hand2", takefocus=0)
        self.mic.pack(side="right", fill="y", padx=(px(8), 0))
        inner = WIDTH - 28 - 8 - 46                       # window - padding - gap - button (logical px)
        chars = max(20, int(px(inner) / max(1, self.entry_font.measure("0"))))
        # A flat border in the entry's own colour is the padding around the text; the highlight is the outline.
        self.entry = tk.Entry(row, textvariable=self.var, font=self.entry_font, width=chars, relief="flat",
                              bd=px(6), bg=palette["entry"], fg=palette["fg"], insertbackground=palette["fg"],
                              selectbackground=palette["select"], selectforeground=palette["select_fg"],
                              highlightthickness=px(1), highlightbackground=palette["border"],
                              highlightcolor=palette["focus"])
        self.entry.pack(side="left", fill="x", expand=True, ipady=px(2))
        self.hint = tk.Label(row, text=_("What should I do? e.g. turn on dark mode, set the volume to 30%, move the "
                                         "PDFs in Downloads to the desktop"),
                             font=self.entry_font, fg=palette["dim"], bg=palette["entry"], anchor="w", cursor="xterm")
        self.hint.bind("<Button-1>", lambda e: self.entry.focus_set())
        self.var.trace_add("write", lambda *a: self._changed())
        text_chars = max(30, int(px(WIDTH - 28) / max(1, self.text_font.measure("0"))))
        self.text = tk.Text(outer, height=1, width=text_chars, wrap="word", font=self.text_font, relief="flat", bd=0,
                            highlightthickness=0, bg=palette["bg"], fg=palette["fg"], padx=0, pady=px(2),
                            cursor="arrow", takefocus=0, selectbackground=palette["select"],
                            selectforeground=palette["select_fg"], insertwidth=0)
        for kind, colour in KIND_COLOURS.items():
            self.text.tag_configure(kind, foreground=palette[colour])
        self.text.configure(state="disabled")
        self.text.pack(fill="x", pady=(px(8), 0))
        self.text.pack_forget()                               # shown with the first message
        self._tip = None
        self.tip_text = _("Speak the request (Ctrl+M)")
        self.mic.bind("<Enter>", lambda e: self._show_tip())
        self.mic.bind("<Leave>", lambda e: self._hide_tip())
        self._timers = {"drain": root.after(POLL_MS, self._drain), "hint": root.after_idle(self._place_hint)}

    # -- LauncherController's view interface ---------------------------------------------------------------
    def show(self, text, kind):
        if self.closed:
            return
        self.text.configure(state="normal")
        self.text.delete("1.0", "end")
        self.text.insert("1.0", text or "", (kind,) if kind in KIND_COLOURS else ())
        self.text.configure(state="disabled")
        if not self.text.winfo_manager():
            self.text.pack(fill="x", pady=(self.px(8), 0))
        self.root.update_idletasks()
        lines = None
        if self.text.winfo_width() > 1:             # laid out: Tk counts the wrapped lines
            try:
                lines = self.text.count("1.0", "end", "displaylines")
                lines = lines[0] if isinstance(lines, tuple) else lines
            except self.tk.TclError:
                lines = None
        if not lines:                               # not on the screen (yet): estimate from the width in characters
            width = max(1, int(self.text.cget("width")))
            lines = sum(max(1, -(-len(part) // width)) for part in (text or "").split("\n"))
        self.text.configure(height=max(1, min(MAX_LINES, int(lines))))

    def close_later(self, ms):
        self._timers["close"] = self.root.after(ms, self.close)

    def post(self, fn):
        self.queue.put(fn)                    # any thread; run by _drain on the Tk thread

    def set_entry(self, text):
        self.entry.delete(0, "end")
        self.entry.insert(0, text)
        self.entry.icursor("end")
        self.entry.focus_set()

    def set_listening(self, on):
        p = self.p
        if on:
            self.mic.configure(bg=p["listening"], fg=p["listening_fg"], activebackground=p["listening"],
                               activeforeground=p["listening_fg"])
            self.tip_text = _("Stop listening (Ctrl+M)")
        else:
            self.mic.configure(bg=p["button"], fg=p["fg"], activebackground=p["button_active"],
                               activeforeground=p["fg"])
            self.tip_text = _("Speak the request (Ctrl+M)")

    # -- plumbing ------------------------------------------------------------------------------------------------
    def attach(self, controller):
        self.controller = controller
        self.entry.bind("<Return>", lambda e: (controller.submit(self.var.get()), "break")[1])
        self.entry.bind("<KP_Enter>", lambda e: (controller.submit(self.var.get()), "break")[1])
        self.mic.configure(command=controller.voice_toggle)
        for seq in ("<Control-m>", "<Control-M>"):
            self.root.bind_all(seq, lambda e: (controller.voice_toggle(), "break")[1])
        self.root.bind_all("<Escape>", lambda e: self.close())
        self.root.protocol("WM_DELETE_WINDOW", self.close)

    def _changed(self):
        self._place_hint()
        if self.controller is not None:
            self.controller.text_changed(self.var.get())

    def _place_hint(self):
        if self.closed:
            return
        if self.var.get():
            self.hint.place_forget()
        else:
            pad = self.px(7)                       # highlight (1) + flat border (6): where the text starts
            self.hint.place(in_=self.entry, x=pad, rely=0.5, anchor="w", relwidth=1.0, width=-2 * pad)

    def _drain(self):
        if self.closed:
            return
        while True:
            try:
                fn = self.queue.get_nowait()
            except queue.Empty:
                break
            try:
                fn()
            except Exception as exc:  # a bug in a callback must not take the window down
                self.show(str(exc) or type(exc).__name__, "error")
            if self.closed:
                return
        self._timers["drain"] = self.root.after(POLL_MS, self._drain)

    def _show_tip(self):
        self._hide_tip()
        tk = self.tk
        tip = tk.Toplevel(self.root)
        tip.wm_overrideredirect(True)
        tip.attributes("-topmost", True)
        tk.Label(tip, text=self.tip_text, font=self.text_font, bg=self.p["tip"], fg=self.p["fg"], padx=self.px(6),
                 pady=self.px(3), relief="solid", bd=1).pack()
        x = self.mic.winfo_rootx()
        y = self.mic.winfo_rooty() + self.mic.winfo_height() + self.px(4)
        tip.wm_geometry(f"+{x}+{y}")
        self._tip = tip

    def _hide_tip(self):
        if self._tip is not None:
            try:
                self._tip.destroy()
            except self.tk.TclError:
                pass
            self._tip = None

    def close(self):
        if self.closed:
            return
        self.closed = True
        for timer in self._timers.values():
            try:
                self.root.after_cancel(timer)
            except self.tk.TclError:
                pass
        self._hide_tip()
        try:
            self.root.destroy()
        except self.tk.TclError:
            pass


def place(root, scale, area=None):
    """Centered horizontally on the work area, a fifth of the way down."""
    root.update_idletasks()
    width, height = root.winfo_reqwidth(), root.winfo_reqheight()
    left, top, right, bottom = area or _work_area() or (0, 0, root.winfo_screenwidth(), root.winfo_screenheight())
    x = left + max(0, (right - left - width) // 2)
    y = top + max(0, int((bottom - top) * 0.2) - height // 2)
    root.geometry(f"+{x}+{y}")


# --- the service -----------------------------------------------------------------------------------------------

def make_service(cfg):
    """The in-process service, with a warm-up of the action prompt when `warmup` is on (see nlsh/warmup.py)."""
    from .service import connect
    service = connect(cfg)
    broker = getattr(service.transport, "broker", None)
    if broker is not None and cfg.warmup and broker.warmer is None:
        from . import act
        from .warmup import Warmer
        broker.warmer = Warmer(cfg, broker.registry, broker.ctx, client_factory=broker.client_factory,
                               contexts=(act.DEFAULT,)).start()

        def warm(reason=None):
            try:
                return broker.warmer.trigger(reason or _("window opened"))
            except Exception:  # a warm-up never bothers the user
                return "error"
        service.warm = warm
    return service


# --- entry point -------------------------------------------------------------------------------------------------

def _fatal(message):
    """Started by pythonw (the Start-menu shortcut) there is no terminal: the message goes into a message box."""
    if sys.platform == "win32" and getattr(sys, "stderr", None) is None:
        try:
            user32 = ctypes.WinDLL("user32")
            user32.MessageBoxW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
            user32.MessageBoxW(None, message, TITLE, 0x10 | 0x10000)          # MB_ICONERROR | MB_SETFOREGROUND
        except (OSError, AttributeError):
            pass
    raise ModelError(message)


def main(cfg, argv=()):
    instance = SingleInstance()
    if not instance.acquire():
        import time
        for _attempt in range(20):            # the first one may still be starting
            hwnd = find_window()
            if hwnd:
                bring_to_front(hwnd)
                return 0
            time.sleep(0.1)
        return 0
    try:
        set_dpi_awareness()
        _app_id()
        try:
            import tkinter
        except ImportError as exc:
            _fatal(_("Tk (tkinter) was not found: {error}. It comes with the Python installer from python.org (the "
                     "\"tcl/tk and IDLE\" option).", error=exc))
        try:
            root = tkinter.Tk(className="nlsh")
        except tkinter.TclError as exc:
            _fatal(_("The window cannot open: {error}", error=exc))
        root.withdraw()
        try:
            from .winawake import pythonw
            root.iconbitmap(default=pythonw())          # Python's icon, like the Start-menu entry
        except (tkinter.TclError, OSError):
            pass
        palette = PALETTES["light" if light_theme() else "dark"]
        scale = root.winfo_fpixels("1i") / 96.0
        view = TkView(root, palette, scale)
        from .voice import VoiceInput
        controller = LauncherController(lambda: make_service(cfg), view, voice=VoiceInput(cfg))
        view.attach(controller)
        place(root, scale)
        root.attributes("-topmost", True)
        root.deiconify()
        root.update_idletasks()
        try:
            hwnd = int(root.wm_frame(), 16)
            if palette is PALETTES["dark"]:
                _dark_title_bar(hwnd)
            if sys.platform == "win32":
                ctypes.WinDLL("user32").SetForegroundWindow(ctypes.c_void_p(hwnd))
        except (ValueError, tkinter.TclError, OSError):
            pass
        root.focus_force()
        view.entry.focus_set()
        controller.warm()
        root.mainloop()
        return 0
    finally:
        instance.release()
