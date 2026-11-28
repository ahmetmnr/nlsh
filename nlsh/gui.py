"""`nlsh window` (alias `nlsh pencere`): a one-line launcher window (GTK 4 via PyGObject).

Enter sends the sentence to nlshd and shows the preview; safe actions run right
away, `confirm` actions run on a second Enter; Esc closes the window. Answers of
the read-only actions ("how much disk space is left") stay until Esc; "undo" (or
"geri al") alone undoes the most recent action, like `ai undo`.

Voice (0.6.0): the microphone button or Ctrl+M starts listening, the same again
(or a pause) stops; the recognised sentence is put into the entry and nothing
else happens - the user reads it and presses Enter, as if it had been typed. A
pending confirmation is cancelled by it, so a spoken sentence never confirms.

PyGObject is the one non-stdlib dependency (preinstalled on Ubuntu desktop) and
is imported only inside main(). The state machine (LauncherController) has no
GTK dependency so it can be tested without a display.
"""

import threading

from .client import ModelError
from .i18n import _

APP_ID = "nlsh.Launcher"     # must match desktop/nlsh.Launcher.desktop (Wayland app id)
CLOSE_AFTER_MS = 1500

IDLE, BUSY, CONFIRM, LISTENING = "idle", "busy", "confirm", "listening"
# Typed alone, these undo the most recent action (no model call): `ai undo` in the window.
UNDO_WORDS = {"undo", "undo that", "undo it", "ai undo", "geri al", "geri al.", "geri alır mısın", "geri"}


class LauncherController:
    """view must provide: show(text, kind) with kind in info|busy|ok|warning|error|confirm,
    close_later(ms), post(callable) (run on the UI thread), set_entry(text) and
    set_listening(bool). `spawn` runs work off the UI thread (a thread by default;
    tests pass a synchronous one). `voice` (nlsh.voice.VoiceInput or a stand-in with
    hear(stop_event)) is None when voice control is not wanted."""

    def __init__(self, service_factory, view, spawn=None, voice=None):
        self.service_factory = service_factory
        self.view = view
        self.spawn = spawn or (lambda fn: threading.Thread(target=fn, daemon=True).start())
        self.voice = voice
        self.state = IDLE
        self.pending_text = None
        self.pending_token = None
        self._service = None
        self._stop_listening = None

    def _svc(self):
        if self._service is None:
            self._service = self.service_factory()
        return self._service

    def _work(self, job, on_result):
        def runner():
            try:
                result = job(self._svc())
            except ModelError as exc:
                self.view.post(lambda: self._fail(str(exc)))
                return
            except Exception as exc:  # ServiceError and anything unexpected: show it, never crash
                message = str(exc) or type(exc).__name__
                self.view.post(lambda: self._fail(message))
                return
            self.view.post(lambda: on_result(result))
        self.spawn(runner)

    def warm(self):
        """The window just opened: let nlshd pre-process the action prompt while the
        user types (on a CPU that is most of the first request's cost). Silent."""
        def runner():
            try:
                self._svc().warm(_("window opened"))     # shown in nlshd's log
            except Exception:
                pass
        self.spawn(runner)

    def _fail(self, message):
        self.state = IDLE
        self.pending_text = self.pending_token = None
        self.view.show(message, "error")

    # -- voice -------------------------------------------------------------------------
    def voice_toggle(self):
        """The microphone button / Ctrl+M: start listening, or stop it."""
        if self.state == LISTENING:
            if self._stop_listening is not None:
                self._stop_listening.set()
            return
        if self.state == BUSY:
            return
        if self.voice is None:
            self.view.show(_("Voice control is not set up yet: ai voice setup"), "warning")
            return
        # A pending confirmation never survives speech: the confirmation is a key press.
        self.pending_text = self.pending_token = None
        self.state = LISTENING
        stop = threading.Event()
        self._stop_listening = stop
        self.view.set_listening(True)
        self.view.show(_("Listening… speak now; the microphone button or Ctrl+M again stops (so does a pause)."),
                       "busy")

        def runner():
            try:
                text = self.voice.hear(stop)
            except Exception as exc:  # VoiceError, CaptureError and anything unexpected: show it
                message = str(exc) or type(exc).__name__
                self.view.post(lambda: self._heard(None, message))
                return
            self.view.post(lambda: self._heard(text, None))
        self.spawn(runner)

    def _heard(self, text, error):
        self.state = IDLE
        self._stop_listening = None
        self.view.set_listening(False)
        if error:
            self.view.show(error, "error")
            return
        if not text:
            self.view.show(_("Nothing was recognised; try again a little closer to the microphone."), "warning")
            return
        self.view.set_entry(text)          # (text_changed: nothing is pending any more)
        self.view.show(_("Heard: “{text}”. Press Enter to send it, or correct it first.", text=text), "info")

    def submit(self, text):
        text = (text or "").strip()
        if self.state in (BUSY, LISTENING):
            return
        if self.state == CONFIRM:
            if text == self.pending_text:
                self._run(self.pending_token, confirmed=True)
                return
            self.state = IDLE            # edited after the preview: start over
        if not text:
            return
        self.state = BUSY
        self.view.show(_("thinking…"), "busy")
        if text.lower() in UNDO_WORDS:
            self._work(lambda s: s.undo(), lambda res: self._on_act(text, res))
            return
        self._work(lambda s: s.act(text), lambda res: self._on_act(text, res))

    def _on_act(self, text, res):
        if res.get("status") != "ok":
            self.state = IDLE
            self.view.show(res.get("message") or _("I can't do that."), "warning")
            return
        if res.get("risk") == "confirm":
            self.state = CONFIRM
            self.pending_text, self.pending_token = text, res["token"]
            self.view.show(res["preview"] + "\n" + _("Press Enter again to confirm, or Esc to cancel."),
                           "confirm")
            return
        if res.get("kind") != "info":
            self.view.show(res["preview"], "busy")
        self._run(res["token"], confirmed=False)

    def _run(self, token, confirmed):
        self.state = BUSY
        self.pending_text = self.pending_token = None
        self._work(lambda s: s.run(token=token, confirmed=confirmed), self._on_run)

    def _on_run(self, out):
        self.state = IDLE
        if out.get("status") == "done" and out.get("kind") == "info":
            self.view.show(out.get("answer") or out.get("message") or "", "ok")     # stays until Esc
        elif out.get("status") == "done":
            self.view.show(out.get("message") or _("Done."), "ok")
            self.view.close_later(CLOSE_AFTER_MS)
        else:
            self.view.show(out.get("message") or _("The action failed."), "error")

    def text_changed(self, text):
        if self.state == CONFIRM and (text or "").strip() != self.pending_text:
            self.state = IDLE
            self.pending_text = self.pending_token = None
            self.view.show(_("Cancelled; type a new request and press Enter."), "info")


def main(cfg, argv=()):
    try:
        import gi
        gi.require_version("Gtk", "4.0")
        gi.require_version("Gdk", "4.0")
        from gi.repository import Gdk, Gio, GLib, Gtk
    except (ImportError, ValueError) as exc:
        raise ModelError(_("GTK 4 (PyGObject) was not found: {error}. It comes with the Ubuntu desktop; "
                           "otherwise: sudo apt install python3-gi gir1.2-gtk-4.0", error=exc)) from None
    if not Gtk.init_check():
        raise ModelError(_("No graphical session found (no WAYLAND_DISPLAY/DISPLAY); cannot open the window."))
    from .service import connect

    flags = getattr(Gio.ApplicationFlags, "DEFAULT_FLAGS", Gio.ApplicationFlags.FLAGS_NONE)
    app = Gtk.Application(application_id=APP_ID, flags=flags)

    class View:
        def __init__(self, window, label):
            self.window, self.label = window, label

        def show(self, text, kind):
            for cls in ("error", "warning", "success", "dim-label"):
                self.label.remove_css_class(cls)
            css = {"error": "error", "warning": "warning", "ok": "success", "busy": "dim-label"}.get(kind)
            if css:
                self.label.add_css_class(css)
            self.label.set_text(text)

        def close_later(self, ms):
            GLib.timeout_add(ms, lambda: (self.window.close(), False)[1])

        def post(self, fn):
            GLib.idle_add(lambda: (fn(), False)[1])

        def set_entry(self, text):
            self.entry.set_text(text)
            self.entry.set_position(-1)
            self.entry.grab_focus()

        def set_listening(self, on):
            if on:
                self.mic.add_css_class("destructive-action")
                self.mic.set_tooltip_text(_("Stop listening (Ctrl+M)"))
            else:
                self.mic.remove_css_class("destructive-action")
                self.mic.set_tooltip_text(_("Speak the request (Ctrl+M)"))

    def build(application):
        from .voice import VoiceInput
        window = Gtk.ApplicationWindow(application=application, title="nlsh")
        window.set_default_size(560, -1)
        window.set_resizable(False)
        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        for side in ("top", "bottom", "start", "end"):
            getattr(box, f"set_margin_{side}")(12)
        row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        entry = Gtk.Entry()
        entry.set_hexpand(True)
        entry.set_placeholder_text(_("What should I do? e.g. turn off Wi-Fi, set the volume to 30%, "
                                     "move the PDFs in Downloads to the desktop"))
        mic = Gtk.Button.new_from_icon_name("audio-input-microphone-symbolic")
        mic.set_tooltip_text(_("Speak the request (Ctrl+M)"))
        row.append(entry)
        row.append(mic)
        label = Gtk.Label(xalign=0.0)
        label.set_wrap(True)
        label.set_selectable(True)
        box.append(row)
        box.append(label)
        window.set_child(box)
        view = View(window, label)
        view.entry, view.mic = entry, mic
        controller = LauncherController(lambda: connect(cfg), view, voice=VoiceInput(cfg))
        entry.connect("activate", lambda e: controller.submit(e.get_text()))
        entry.connect("changed", lambda e: controller.text_changed(e.get_text()))
        mic.connect("clicked", lambda b: controller.voice_toggle())
        keys = Gtk.EventControllerKey()

        def on_key(ctrl, keyval, keycode, state):
            if keyval == Gdk.KEY_Escape:
                window.close()
                return True
            if keyval in (Gdk.KEY_m, Gdk.KEY_M) and state & Gdk.ModifierType.CONTROL_MASK:
                controller.voice_toggle()
                return True
            return False

        keys.connect("key-pressed", on_key)
        window.add_controller(keys)
        window.controller = controller
        window.entry = entry
        controller.warm()
        return window

    def on_activate(application):
        # Single instance: pressing the shortcut again brings the same window back.
        window = application.get_active_window() or build(application)
        window.present()
        window.entry.grab_focus()

    app.connect("activate", on_activate)
    return app.run([])
