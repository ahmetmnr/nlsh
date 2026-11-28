"""The Windows window (nlsh/wingui.py): the Tk view with the real LauncherController, in a Tk root that
is never mapped (skipped when Tk cannot start), the theme, the single-instance mutex and the window
lookup. The state machine itself is tested in tests/test_gui.py."""

import subprocess
import sys
import threading
import time
import unittest
import uuid

from nlsh import i18n, wingui
from nlsh.gui import CONFIRM, IDLE, LauncherController
from tests.helpers import ROOT, make_config

WINDOWS = sys.platform == "win32"


def tk_root():
    try:
        import tkinter
        root = tkinter.Tk()
    except Exception as exc:  # no tkinter, no display
        raise unittest.SkipTest(f"Tk cannot start here: {exc}")
    root.withdraw()                        # never mapped: nothing appears on the screen
    return root


class Service:
    def __init__(self):
        self.runs = []

    def act(self, text):
        return {"status": "ok", "risk": "confirm", "token": "t1", "title": "Move",
                "preview": "3 PDF files will be moved to the desktop."}

    def run(self, token=None, confirmed=False, **kw):
        self.runs.append((token, confirmed))
        return {"status": "done", "kind": "info", "answer": "Disk: " + "plenty of space left. " * 12}

    def warm(self, reason=None):
        return "off"


class ViewTest(unittest.TestCase):
    def setUp(self):
        self.root = tk_root()
        self.addCleanup(self.destroy)
        self.view = wingui.TkView(self.root, wingui.PALETTES["dark"], 1.0)

    def destroy(self):
        if not self.view.closed:
            self.view.close()

    def pump(self, seconds=0.3):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            self.root.update()
            time.sleep(0.01)

    def test_messages_colours_and_height(self):
        v = self.view
        v.show("one line", "busy")
        self.assertEqual(v.text.get("1.0", "end").strip(), "one line")
        self.assertEqual(v.text.tag_names("1.0"), ("busy",))
        self.assertEqual(v.text.tag_cget("busy", "foreground"), wingui.PALETTES["dark"]["dim"])
        self.assertEqual(int(v.text.cget("height")), 1)
        v.show("first\nsecond\nthird", "confirm")
        self.assertEqual(int(v.text.cget("height")), 3)
        self.assertEqual(v.text.tag_names("1.0"), ())
        v.show("x " * 2000, "error")
        self.assertEqual(int(v.text.cget("height")), wingui.MAX_LINES)
        self.assertEqual(v.text.cget("state"), "disabled")      # selectable, not editable

    def test_entry_hint_microphone_and_close(self):
        v = self.view
        self.pump(0.1)
        self.assertEqual(v.hint.winfo_manager(), "place")      # the empty entry shows the example
        v.set_entry("geri al")
        self.assertEqual(v.var.get(), "geri al")
        self.assertEqual(v.hint.winfo_manager(), "")
        v.set_listening(True)
        self.assertEqual(v.mic.cget("bg"), wingui.PALETTES["dark"]["listening"])
        with i18n.use("en"):
            v.set_listening(False)
            self.assertEqual(v.tip_text, "Speak the request (Ctrl+M)")
        self.assertEqual(v.mic.cget("bg"), wingui.PALETTES["dark"]["button"])
        v.close_later(10)
        self.pump(0.2)
        self.assertTrue(v.closed)
        v.show("after close", "ok")                             # ignored, no error

    def test_with_the_controller_and_worker_threads(self):
        """A real thread pool: workers only post(); the Tk thread runs the results."""
        svc = Service()
        with i18n.use("en"):
            c = LauncherController(lambda: svc, self.view)      # spawn: real threads
            self.view.attach(c)
            self.view.set_entry("move the pdfs")
            c.submit(self.view.var.get())
            self.pump()
            self.assertEqual(c.state, CONFIRM)
            self.assertIn("Press Enter again to confirm", self.view.text.get("1.0", "end"))
            c.submit(self.view.var.get())
            self.pump()
            self.assertEqual(c.state, IDLE)
            self.assertEqual(svc.runs, [("t1", True)])
            self.assertTrue(self.view.text.get("1.0", "end").startswith("Disk: plenty"))
            self.view.mic.invoke()                              # no voice set up: says so
            self.assertIn("ai voice setup", self.view.text.get("1.0", "end"))
            self.assertEqual(self.view.text.tag_names("1.0"), ("warning",))

    def test_post_from_another_thread(self):
        seen = []
        thread = threading.Thread(target=lambda: self.view.post(lambda: seen.append(threading.current_thread())))
        thread.start()
        thread.join()
        self.assertEqual(seen, [])                              # not run on the worker thread
        self.pump(0.2)
        self.assertEqual(seen, [threading.main_thread()])

    def test_position(self):
        wingui.place(self.root, 1.0, area=(100, 50, 1100, 850))
        geometry = self.root.geometry()
        x, y = (int(n) for n in geometry.split("+")[1:3])
        width = self.root.winfo_reqwidth()
        self.assertEqual(x, 100 + (1000 - width) // 2)
        self.assertLess(y, 50 + 800 // 4)


class PieceTest(unittest.TestCase):
    def test_theme(self):
        self.assertTrue(wingui.light_theme(lambda: 1))
        self.assertFalse(wingui.light_theme(lambda: 0))
        self.assertTrue(wingui.light_theme(lambda: (_ for _ in ()).throw(OSError("no key"))))

    def test_icon_font(self):
        self.assertEqual(wingui.icon_font({"Segoe UI", "Segoe MDL2 Assets"}), "Segoe MDL2 Assets")
        self.assertEqual(wingui.icon_font({"Segoe Fluent Icons", "Segoe MDL2 Assets"}), "Segoe Fluent Icons")
        self.assertIsNone(wingui.icon_font({"DejaVu Sans"}))

    def test_importing_does_not_load_tk(self):
        code = "import sys; import nlsh.wingui; print('tkinter' in sys.modules)"
        out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.strip(), "False", out.stderr)

    def test_the_service_gets_a_warmer(self):
        cfg = make_config(warmup=True)
        service = wingui.make_service(cfg)
        broker = service.transport.broker
        self.assertIsNotNone(broker.warmer)
        broker.warmer.stop()
        cfg = make_config(warmup=False)
        service = wingui.make_service(cfg)
        self.assertIsNone(service.transport.broker.warmer)
        self.assertEqual(service.warm("x"), "off")             # in-process without a warmer: nothing to do


@unittest.skipUnless(WINDOWS, "named mutexes and window lookup are Windows")
class SingleInstanceTest(unittest.TestCase):
    def test_second_one_is_refused_until_released(self):
        name = "Local\\nlsh-test-" + uuid.uuid4().hex
        first, second = wingui.SingleInstance(name), wingui.SingleInstance(name)
        self.assertTrue(first.acquire())
        self.assertFalse(second.acquire())
        # another process sees it too
        code = ("import sys; sys.path.insert(0, r'%s'); from nlsh import wingui; "
                "print(wingui.SingleInstance(%r).acquire())" % (ROOT, name))
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.stdout.strip(), "False", out.stderr)
        first.release()
        self.assertTrue(second.acquire())
        second.release()

    def test_no_window_to_find(self):
        self.assertIsNone(wingui.find_window(title="nlsh-test-" + uuid.uuid4().hex))

    def test_dpi_awareness_is_set_in_a_fresh_process(self):
        code = ("import sys; sys.path.insert(0, r'%s'); from nlsh import wingui; print(wingui.set_dpi_awareness())"
                % ROOT)
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        self.assertIn(out.stdout.strip(), ("per-monitor-v2", "per-monitor", "system"), out.stderr)


if __name__ == "__main__":
    unittest.main()
