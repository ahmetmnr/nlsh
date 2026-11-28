"""The launcher window's state machine (no GTK needed)."""

import unittest

from nlsh import i18n
from nlsh.client import ModelError
from nlsh.gui import BUSY, CONFIRM, IDLE, LauncherController


class FakeView:
    def __init__(self):
        self.shown = []
        self.closed = None

    def show(self, text, kind):
        self.shown.append((kind, text))

    def close_later(self, ms):
        self.closed = ms

    def post(self, fn):
        fn()


class FakeService:
    def __init__(self, acts, results=None, undos=None):
        self.acts = acts
        self.results = results or {}         # token -> what run() returns
        self.undos = list(undos or [])       # what undo() returns, in order
        self.runs = []
        self.acted = []
        self.undo_calls = 0

    def act(self, text):
        self.acted.append(text)
        res = self.acts[text]
        if isinstance(res, Exception):
            raise res
        return res

    def run(self, token=None, confirmed=False, **kw):
        self.runs.append((token, confirmed))
        return self.results.get(token, {"status": "done", "message": "Yapıldı."})

    def undo(self):
        self.undo_calls += 1
        return self.undos.pop(0) if self.undos else {"status": "none", "message": "Geri alınacak bir şey yok."}


def controller(acts, results=None, undos=None):
    view, svc = FakeView(), FakeService(acts, results, undos)
    return LauncherController(lambda: svc, view, spawn=lambda fn: fn()), view, svc


SAFE = {"status": "ok", "risk": "safe", "token": "t1", "preview": "Wi-Fi kapatılacak.", "title": "Wi-Fi"}
RISKY = {"status": "ok", "risk": "confirm", "token": "t2", "preview": "3 PDF taşınacak.", "title": "Dosya taşı"}


class LauncherTest(unittest.TestCase):
    def test_safe_action_runs_on_first_enter_and_closes(self):
        c, view, svc = controller({"wifi kapat": SAFE})
        c.submit("wifi kapat")
        self.assertEqual(svc.runs, [("t1", False)])
        self.assertEqual(view.shown[-1], ("ok", "Yapıldı."))
        self.assertIsNotNone(view.closed)
        self.assertEqual(c.state, IDLE)

    def test_confirm_needs_second_enter(self):
        c, view, svc = controller({"pdf taşı": RISKY})
        c.submit("pdf taşı")
        self.assertEqual(c.state, CONFIRM)
        self.assertEqual(svc.runs, [])
        self.assertIn("Onaylamak için yeniden Enter", view.shown[-1][1])
        c.submit("pdf taşı")
        self.assertEqual(svc.runs, [("t2", True)])

    def test_editing_cancels_confirmation(self):
        c, view, svc = controller({"pdf taşı": RISKY, "pdf taşıma": {"status": "none", "message": "Bunu yapamam."}})
        c.submit("pdf taşı")
        c.text_changed("pdf taşıma")
        self.assertEqual(c.state, IDLE)
        c.submit("pdf taşıma")
        self.assertEqual(svc.runs, [])
        self.assertEqual(view.shown[-1], ("warning", "Bunu yapamam."))

    def test_errors_are_shown_not_raised(self):
        c, view, svc = controller({"x": ModelError("Model sunucusuna bağlanılamadı.")})
        c.submit("x")
        self.assertEqual(view.shown[-1], ("error", "Model sunucusuna bağlanılamadı."))
        self.assertEqual(c.state, IDLE)
        c.submit("   ")
        self.assertEqual(len(view.shown), 2)

    def test_busy_ignores_enter(self):
        c, view, svc = controller({"a": SAFE})
        c.state = BUSY
        c.submit("a")
        self.assertEqual(svc.runs, [])

    def test_window_open_asks_for_warmup_silently(self):
        c, view, svc = controller({})
        calls = []
        svc.warm = lambda reason: calls.append(reason) or "queued"
        c.warm()
        self.assertEqual(calls, ["pencere açıldı"])
        self.assertEqual(view.shown, [])            # nothing shown to the user
        svc.warm = lambda reason: (_ for _ in ()).throw(ModelError("yok"))
        c.warm()                                    # errors are swallowed
        self.assertEqual((view.shown, c.state), ([], IDLE))

    def test_status_texts_follow_the_language(self):
        for lang, busy, confirm, cancelled, warm in (
                ("en", "thinking…", "3 PDF taşınacak.\nPress Enter again to confirm, or Esc to cancel.",
                 "Cancelled; type a new request and press Enter.", "window opened"),
                ("tr", "düşünüyorum…", "3 PDF taşınacak.\nOnaylamak için yeniden Enter'a, vazgeçmek için Esc'e basın.",
                 "Vazgeçildi; yeni isteği yazıp Enter'a basın.", "pencere açıldı")):
            with i18n.use(lang):
                c, view, svc = controller({"pdf taşı": RISKY})
                calls = []
                svc.warm = lambda reason: calls.append(reason)
                c.warm()
                c.submit("pdf taşı")
                c.text_changed("pdf taşıma")
            self.assertEqual(view.shown, [("busy", busy), ("confirm", confirm), ("info", cancelled)], lang)
            self.assertEqual(calls, [warm])

    def test_fallback_messages(self):
        svc_done = {"status": "done"}
        for lang, refused, done, failed in (("en", "I can't do that.", "Done.", "The action failed."),
                                            ("tr", "Bunu yapamam.", "Tamam.", "Eylem başarısız oldu.")):
            with i18n.use(lang):
                c, view, svc = controller({"x": {"status": "none"}, "a": SAFE})
                c.submit("x")
                self.assertEqual(view.shown[-1], ("warning", refused))
                svc.run = lambda **kw: svc_done
                c.submit("a")
                self.assertEqual(view.shown[-1], ("ok", done))
                svc.run = lambda **kw: {"status": "failed"}
                c.submit("a")
                self.assertEqual(view.shown[-1], ("error", failed))

    def test_module_imports_without_gtk(self):
        import nlsh.gui  # noqa: F401  (gi is imported only inside main())


INFO = {"status": "ok", "risk": "safe", "kind": "info", "token": "t3", "action": "system_info",
        "title": "Sistem bilgisi", "preview": "Bakılıyor: bellek kullanımı."}
ANSWER = "Bellek: 7.6 GiB'ın 4.8 GiB'ı kullanımda (%62), 2.9 GiB kullanılabilir."
CHAIN = {"status": "ok", "mode": "chain", "risk": "confirm", "kind": "change", "token": "t4",
         "title": "Ses düzeyi + Uyku",
         "preview": "Ses düzeyi: Ses düzeyi %30 yapılacak.\nUyku: Bilgisayar uyku kipine geçecek.",
         "steps": [{"action": "volume_set", "params": {"level": 30}, "risk": "safe", "kind": "change",
                    "title": "Ses düzeyi", "preview": "Ses düzeyi %30 yapılacak."},
                   {"action": "suspend", "params": {}, "risk": "confirm", "kind": "change",
                    "title": "Uyku", "preview": "Bilgisayar uyku kipine geçecek."}]}
UNDO = {"status": "ok", "kind": "undo", "risk": "safe", "token": "u1", "title": "Geri al", "entry": "abcd1234",
        "preview": "Şu geri alınacak: Koyu tema uygulandı. (10:00)."}
UNDO_FILES = dict(UNDO, risk="confirm", token="u2",
                  preview="Şu geri alınacak: Dosyalar 'Masaüstü' klasörüne taşındı. (10:00). 1 dosya geri taşınacak.")


class LauncherV050Test(unittest.TestCase):
    """0.5.0: read-only answers, `undo` typed in the window, chains."""

    def test_info_answer_runs_at_once_and_stays_open(self):
        c, view, svc = controller({"bellek ne durumda": INFO},
                                  results={"t3": {"status": "done", "kind": "info", "answer": ANSWER,
                                                  "message": ANSWER}})
        c.submit("bellek ne durumda")
        self.assertEqual(svc.runs, [("t3", False)])          # safe: no second Enter
        self.assertEqual(view.shown, [("busy", "düşünüyorum…"), ("ok", ANSWER)])   # no preview line in between
        self.assertIsNone(view.closed)                       # stays until Esc
        self.assertEqual(c.state, IDLE)

    def test_info_answer_falls_back_to_the_message(self):
        c, view, svc = controller({"x": INFO}, results={"t3": {"status": "done", "kind": "info", "message": "m"}})
        c.submit("x")
        self.assertEqual(view.shown[-1], ("ok", "m"))
        self.assertIsNone(view.closed)

    def test_a_change_still_closes_the_window(self):
        c, view, svc = controller({"wifi kapat": SAFE})
        c.submit("wifi kapat")
        self.assertEqual(view.shown, [("busy", "düşünüyorum…"), ("busy", "Wi-Fi kapatılacak."), ("ok", "Yapıldı.")])
        self.assertIsNotNone(view.closed)

    def test_undo_words_call_undo_not_act(self):
        for word in ("undo", "geri al", "Geri Al", "  undo  ", "ai undo"):
            c, view, svc = controller({}, results={"u1": {"status": "done", "kind": "undo",
                                                           "message": "Geri alındı: Koyu tema uygulandı."}},
                                      undos=[UNDO])
            c.submit(word)
            self.assertEqual(svc.acted, [], word)
            self.assertEqual(svc.undo_calls, 1, word)
            self.assertEqual(svc.runs, [("u1", False)], word)
            self.assertEqual(view.shown[-1], ("ok", "Geri alındı: Koyu tema uygulandı."), word)
            self.assertEqual(view.shown[1], ("busy", UNDO["preview"]), word)
            self.assertIsNotNone(view.closed, word)
        c, view, svc = controller({"undo the last email": {"status": "none", "message": "Bunu yapamam."}})
        c.submit("undo the last email")                      # a sentence, not the undo word: the model decides
        self.assertEqual((svc.acted, svc.undo_calls), (["undo the last email"], 0))

    def test_nothing_to_undo_is_a_warning(self):
        c, view, svc = controller({})
        c.submit("geri al")
        self.assertEqual(view.shown[-1], ("warning", "Geri alınacak bir şey yok."))
        self.assertEqual((svc.runs, c.state), ([], IDLE))

    def test_undo_of_a_confirm_action_needs_the_second_enter(self):
        c, view, svc = controller({}, undos=[UNDO_FILES])
        c.submit("geri al")
        self.assertEqual(c.state, CONFIRM)
        self.assertEqual(svc.runs, [])
        self.assertTrue(view.shown[-1][1].startswith(UNDO_FILES["preview"] + "\n"), view.shown[-1])
        self.assertEqual(view.shown[-1][0], "confirm")
        c.submit("geri al")
        self.assertEqual(svc.runs, [("u2", True)])
        self.assertEqual(svc.undo_calls, 1)                  # the second Enter runs the token, no new plan

    def test_chain_with_a_confirm_step_needs_the_second_enter(self):
        text = "sesi 30 yap ve bilgisayarı uyut"
        c, view, svc = controller({text: CHAIN})
        c.submit(text)
        self.assertEqual(c.state, CONFIRM)
        self.assertEqual(svc.runs, [])
        self.assertEqual(view.shown[-1], ("confirm", CHAIN["preview"] + "\n"
                                          "Onaylamak için yeniden Enter'a, vazgeçmek için Esc'e basın."))
        c.submit(text)
        self.assertEqual(svc.runs, [("t4", True)])
        self.assertEqual(view.shown[-1], ("ok", "Yapıldı."))
        self.assertEqual(svc.acted, [text])                  # one selection for the whole chain


if __name__ == "__main__":
    unittest.main()
