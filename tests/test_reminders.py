"""nlsh/reminders.py: reminder_add / reminder_list / reminder_cancel, the state files in
$XDG_STATE_HOME/nlsh/reminders, undo of a reminder, and `nlsh reminder-fire` (fire()).

systemd is never touched: plans go through actions.RecordingRunner (systemctl answers
are canned) and only nlsh's own "call" steps (writing / deleting the state files in
the fixture's throw-away HOME) are run for real. The notification is a fake `run`.
"""

import json
import os
import shutil
import tempfile
import time
import unittest

from nlsh import i18n, reminders
from nlsh.actions import CONFIRM, SAFE, ActionError, RecordingRunner, SystemRunner, execute_plan
from nlsh.desktop import SystemContext, build_registry
from tests.fixture_desktop import build
from tests.helpers import linux_only

FIXTURE_ID = "0123456789ab"       # tests/fixture_desktop.py: "fırını kapat", Turkish, due in ten years


def make_ctx(test, empty_state=False):
    root = tempfile.mkdtemp(prefix="nlsh-reminders-")
    test.addCleanup(shutil.rmtree, root, True)
    env = build(root)
    if empty_state:
        env["XDG_STATE_HOME"] = os.path.join(root, "state")       # no reminders yet
    return SystemContext(environ=env, root=env["NLSH_FIXTURE_ROOT"]), env


def is_active(rid, state):
    return {("systemctl", "--user", "is-active", f"nlsh-reminder-{rid}.timer"): (0 if state == "active" else 3,
                                                                                  state + "\n", "")}


class Base(unittest.TestCase):
    empty_state = False

    def setUp(self):
        self.reg = build_registry()
        self.ctx, self.env = make_ctx(self, self.empty_state)
        self.dir = os.path.join(self.ctx.state_dir(), "reminders")

    def put(self, rid, **data):
        os.makedirs(self.dir, exist_ok=True)
        with open(os.path.join(self.dir, rid + ".json"), "w", encoding="utf-8") as fh:
            json.dump(data, fh, ensure_ascii=False)
        return os.path.join(self.dir, rid + ".json")

    def validate(self, action_id, **params):
        return self.reg.validate(action_id, params, self.ctx)

    def error(self, call, *args, **kw):
        with self.assertRaises(ActionError) as cm:
            call(*args, **kw)
        return str(cm.exception)


class AddTest(Base):
    def test_plan_is_a_state_file_and_a_timer(self):
        action, p = self.validate("reminder_add", minutes=10, text="take the pizza out")
        self.assertEqual(action.risk, SAFE)
        runner = RecordingRunner()
        with i18n.use("en"):        # the step's label is written when planning
            save, timer = action.plan(p, self.ctx, runner)
        self.assertEqual(save.op, "call")
        self.assertIsNone(save.argv)
        rid = save.meta["id"]
        self.assertRegex(rid, r"^[0-9a-f]{12}$")
        self.assertEqual(timer.argv, ["systemd-run", "--user", f"--unit=nlsh-reminder-{rid}", "--on-active=10m",
                                      "--timer-property=AccuracySec=1s", "--collect", "--quiet",
                                      "--description=nlsh reminder", "--", *reminders._launcher(),
                                      "reminder-fire", "--id", rid])
        self.assertFalse(any("pizza" in arg for arg in timer.argv))    # the text never reaches a command line
        self.assertEqual(reminders.unit(rid), f"nlsh-reminder-{rid}")
        path = os.path.join(self.dir, rid + ".json")
        with i18n.use("en"):
            self.assertEqual(save.display(), f"(nlsh) save the reminder ({path})")
        self.assertEqual(save.as_dict(), {"op": "call", "display": save.display()})
        # A fresh id each time.
        self.assertNotEqual(action.plan(p, self.ctx, runner)[0].meta["id"], rid)

    @linux_only("systemd timers and Unix file modes; Windows reminders are in tests/test_windows_backend.py")
    def test_running_the_call_writes_the_state_file(self):
        with i18n.use("en"):
            action, p = self.validate("reminder_add", minutes=10, text="take the pizza out")
            steps = action.plan(p, self.ctx, RecordingRunner())
        rid = steps[0].meta["id"]
        path = os.path.join(self.dir, rid + ".json")
        # A recording runner records the call without making it.
        recorder = RecordingRunner()
        execute_plan(steps, recorder)
        self.assertFalse(os.path.exists(path))
        self.assertEqual(recorder.executed()[0][0], "call")
        self.assertEqual(recorder.executed()[1][0], "systemd-run")
        before = time.time()
        self.assertEqual(SystemRunner(scope=False).execute(steps[0]), (0, "", ""))
        self.assertEqual(os.stat(path).st_mode & 0o777, 0o600)
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        self.assertEqual(set(data), {"text", "minutes", "created", "due", "lang"})
        self.assertEqual((data["text"], data["minutes"], data["lang"]), ("take the pizza out", 10, "en"))
        self.assertAlmostEqual(data["created"], before, delta=60)
        self.assertEqual(data["due"], data["created"] + 600)
        # Never overwritten: the same step a second time fails.
        rc, _out, _err = SystemRunner(scope=False).execute(steps[0])
        self.assertEqual(rc, 1)
        self.assertEqual(reminders.load(self.ctx, rid)["text"], "take the pizza out")

    def test_validation_and_texts(self):
        for bad in ({"minutes": 0}, {"minutes": 1441}, {"minutes": "10"}, {"text": "x"},
                    {"minutes": 5, "text": "a\nb"}, {"minutes": 5, "text": "x" * 121},
                    {"minutes": 5, "text": "\u202eevil"}):
            with self.assertRaises(ActionError, msg=bad):
                self.reg.validate("reminder_add", bad, self.ctx)
        with i18n.use("en"):
            action, p = self.validate("reminder_add", minutes=10, text="take the pizza out")
            self.assertRegex(action.preview(p, self.ctx),
                             r"^A reminder will be shown in 10 minutes \(\d\d:\d\d\): “take the pizza out”\.$")
            self.assertRegex(action.done(p, self.ctx), r"^Reminder set for \d\d:\d\d: “take the pizza out”\.$")
            action, p = self.validate("reminder_add", minutes=1)
            self.assertRegex(action.preview(p, self.ctx), r"^A timer will go off in 1 minute \(\d\d:\d\d\)\.$")
            self.assertRegex(action.done(p, self.ctx), r"^Timer set for \d\d:\d\d\.$")
        with i18n.use("tr"):
            self.assertRegex(action.preview(p, self.ctx), r"^Zamanlayıcı 1 dakika sonra \(\d\d:\d\d\) çalacak\.$")

    def test_needs_systemd_run(self):
        action, p = self.validate("reminder_add", minutes=5)
        with i18n.use("en"):
            self.assertEqual(self.error(action.plan, p, self.ctx, RecordingRunner(missing={"systemd-run"})),
                             "This needs systemd-run, which is not installed (package systemd).")

    def test_after_and_revert(self):
        action, p = self.validate("reminder_add", minutes=10, text="tea")
        steps = action.plan(p, self.ctx, RecordingRunner())
        rid = steps[0].meta["id"]
        self.assertEqual(action.after(p, self.ctx, None, {"ok": True, "steps": []}, steps), {"id": rid})
        self.assertIsNone(action.after(p, self.ctx, None, {}, steps[1:]))
        steps[0].meta = {"id": "../../etc"}
        self.assertIsNone(action.after(p, self.ctx, None, {}, steps))
        steps[0].meta = {"id": rid}
        with i18n.use("en"):
            # Not saved yet: nothing to undo.
            self.assertEqual(self.error(action.revert, {"id": rid}, self.ctx, RecordingRunner()),
                             "Nothing to undo: that reminder has already gone off or was cancelled.")
            SystemRunner(scope=False).execute(steps[0])
            back, note = action.revert({"id": rid}, self.ctx, RecordingRunner())
            self.assertEqual(note, "The reminder will be cancelled.")
        self.assertEqual(back[0].argv, ["systemctl", "--user", "stop", f"nlsh-reminder-{rid}.timer"])
        self.assertEqual([s.op for s in back[1:]], ["call"])
        self.assertEqual(SystemRunner(scope=False).execute(back[1]), (0, "", ""))
        self.assertIsNone(reminders.load(self.ctx, rid))
        for bad in ({}, {"id": 5}, {"id": "../../etc/x"}, {"id": "0123456789AB"}):
            with i18n.use("en"):
                self.assertEqual(self.error(action.revert, bad, self.ctx, RecordingRunner()),
                                 "The saved state of this action cannot be used any more.", bad)


class PendingTest(Base):
    def test_soonest_first_and_past_due_dropped(self):
        now = time.time()
        self.put("aaaaaaaaaaaa", text="soon", minutes=10, created=now, due=now + 600, lang="en")
        past = self.put("bbbbbbbbbbbb", text="past", minutes=1, created=now - 120, due=now - 60, lang="en")
        # Not reminders: wrong names, not an object, no due time.
        self.put("not-an-id", text="x", due=now + 60)
        self.put("ABCDEF123456", text="x", due=now + 60)
        with open(os.path.join(self.dir, "cccccccccccc.json"), "w", encoding="utf-8") as fh:
            fh.write("[1, 2]")
        with open(os.path.join(self.dir, "dddddddddddd.json"), "w", encoding="utf-8") as fh:
            fh.write("{broken")
        self.put("eeeeeeeeeeee", text="no due", minutes=5)
        self.put("ffffffffffff", text="bad due", due="tomorrow")
        # Without a runner a past-due reminder is only left out.
        self.assertEqual([r["id"] for r in reminders.pending(self.ctx)], ["aaaaaaaaaaaa", FIXTURE_ID])
        self.assertTrue(os.path.exists(past))
        # Its timer still runs (systemd is a little late): it stays.
        items = reminders.pending(self.ctx, RecordingRunner(is_active("bbbbbbbbbbbb", "active")))
        self.assertEqual([r["id"] for r in items], ["bbbbbbbbbbbb", "aaaaaaaaaaaa", FIXTURE_ID])
        self.assertEqual(items[1], {"text": "soon", "minutes": 10, "created": now, "due": now + 600, "lang": "en",
                                    "id": "aaaaaaaaaaaa"})
        # Its timer is gone (reboot, logout): the file is dropped.
        runner = RecordingRunner(is_active("bbbbbbbbbbbb", "inactive"))
        self.assertEqual([r["id"] for r in reminders.pending(self.ctx, runner)], ["aaaaaaaaaaaa", FIXTURE_ID])
        self.assertFalse(os.path.exists(past))
        self.assertEqual([argv for kind, argv in runner.calls],
                         [["systemctl", "--user", "is-active", "nlsh-reminder-bbbbbbbbbbbb.timer"]])
        # `now` decides what is due.
        self.assertEqual([r["id"] for r in reminders.pending(self.ctx, now=now + 3600)], [FIXTURE_ID])

    @linux_only("systemd timers and Unix file modes; Windows reminders are in tests/test_windows_backend.py")
    def test_load_accepts_only_ids(self):
        self.assertEqual(reminders.load(self.ctx, FIXTURE_ID)["text"], "fırını kapat")
        self.put("aaaaaaaaaaaa", text="x", due=1.0)
        shutil.copy(os.path.join(self.dir, "aaaaaaaaaaaa.json"), os.path.join(self.dir, "..", "aaaaaaaaaaaa.json"))
        for bad in ("0123456789AB", "0123456789a", "0123456789abc", "../aaaaaaaaaaaa", "../" + FIXTURE_ID,
                    "0123456789ab\n", "", None, "g123456789ab"):
            self.assertIsNone(reminders.load(self.ctx, bad), repr(bad))
        with open(os.path.join(self.dir, "cccccccccccc.json"), "w", encoding="utf-8") as fh:
            fh.write('"just a string"')
        self.assertIsNone(reminders.load(self.ctx, "cccccccccccc"))
        self.assertIsNone(reminders.load(self.ctx, "dddddddddddd"))      # no such file
        # A trailing newline is not part of an id, even when such a file exists.
        self.put("eeeeeeeeeeee\n", text="x", due=1.0)
        self.assertIsNone(reminders.load(self.ctx, "eeeeeeeeeeee\n"))

    def test_no_directory(self):
        ctx = SystemContext(environ=dict(self.env, XDG_STATE_HOME=os.path.join(self.env["HOME"], "nowhere")))
        self.assertEqual(reminders.pending(ctx, RecordingRunner()), [])


class ListAndCancelTest(Base):
    empty_state = True

    def answer(self):
        action, p = self.validate("reminder_list")
        return action.answer(p, self.ctx, RecordingRunner())

    @staticmethod
    def clock(due):
        return time.strftime("%H:%M", time.localtime(due))

    def test_list(self):
        self.assertEqual(self.reg.get("reminder_list").kind, "info")
        with i18n.use("en"):
            self.assertEqual(self.answer(), "No reminders are pending.")
        with i18n.use("tr"):
            self.assertEqual(self.answer(), "Bekleyen hatırlatma yok.")
        now = time.time()
        soon, later = now + 620, now + 1820          # ~10 and ~30 minutes, whatever the test's own delay
        self.put("aaaaaaaaaaaa", text="take the pizza out", minutes=10, created=now, due=soon, lang="en")
        with i18n.use("en"):
            self.assertEqual(self.answer(), f"1 reminder: in 10 minutes ({self.clock(soon)}): take the pizza out.")
        self.put("bbbbbbbbbbbb", text="", minutes=30, created=now, due=later, lang="en")
        with i18n.use("en"):
            self.assertEqual(self.answer(), f"2 reminders: in 10 minutes ({self.clock(soon)}): take the pizza out; "
                                            f"in 30 minutes ({self.clock(later)}): timer.")
        with i18n.use("tr"):
            self.assertEqual(self.answer(), f"2 hatırlatma: 10 dakika sonra ({self.clock(soon)}): take the pizza out; "
                                            f"30 dakika sonra ({self.clock(later)}): zamanlayıcı.")

    def test_cancel_last_and_all(self):
        action = self.reg.get("reminder_cancel")
        self.assertEqual(action.risk, CONFIRM)
        with i18n.use("en"):
            action, p = self.validate("reminder_cancel", which="last")
            self.assertEqual(self.error(action.preview, p, self.ctx), "No reminders are pending.")
            self.assertEqual(self.error(action.plan, p, self.ctx, RecordingRunner()), "No reminders are pending.")
        now = time.time()
        first = self.put("aaaaaaaaaaaa", text="tea", minutes=30, created=now - 50, due=now + 1820)
        newest = self.put("bbbbbbbbbbbb", text="", minutes=10, created=now, due=now + 620)
        # "last" is the one set most recently, not the one due first.
        action, p = self.validate("reminder_cancel", which="last")
        with i18n.use("en"):
            self.assertEqual(action.preview(p, self.ctx),
                             f"1 reminder will be cancelled: in 10 minutes ({self.clock(now + 620)}): timer.")
            steps = action.plan(p, self.ctx, RecordingRunner())
            self.assertEqual(steps[1].display(), f"(nlsh) delete {newest}")
        self.assertEqual(steps[0].argv, ["systemctl", "--user", "stop", "nlsh-reminder-bbbbbbbbbbbb.timer"])
        self.assertEqual([s.op for s in steps[1:]], ["call"])
        # "all": one stop for every timer (soonest first), then each file.
        action, p = self.validate("reminder_cancel", which="all")
        with i18n.use("en"):
            self.assertTrue(action.preview(p, self.ctx).startswith("2 reminders will be cancelled: in 10 minutes"))
        steps = action.plan(p, self.ctx, RecordingRunner())
        self.assertEqual(steps[0].argv, ["systemctl", "--user", "stop", "nlsh-reminder-bbbbbbbbbbbb.timer",
                                         "nlsh-reminder-aaaaaaaaaaaa.timer"])
        self.assertEqual([s.op for s in steps[1:]], ["call", "call"])
        runner = SystemRunner(scope=False)
        for step in steps[1:]:                # only nlsh's own calls; systemctl never runs here
            self.assertEqual(runner.execute(step), (0, "", ""))
        self.assertFalse(os.path.exists(first) or os.path.exists(newest))
        self.assertEqual(runner.execute(steps[1]), (0, "", ""))          # already gone: fine
        self.assertEqual(reminders.pending(self.ctx), [])


class FireTest(Base):
    def fake(self, rc=0, exc=None):
        calls = []

        def run(argv):
            calls.append(argv)
            if exc:
                raise exc
            return rc
        return run, calls

    def test_fire_shows_the_notification_and_removes_the_file(self):
        run, calls = self.fake()
        with i18n.use("en"):          # the reminder's own language (Turkish here) is used, not the current one
            self.assertEqual(reminders.fire(self.ctx, FIXTURE_ID, run=run), 0)
        self.assertEqual(calls, [["gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications",
                                  "--object-path", "/org/freedesktop/Notifications",
                                  "--method", "org.freedesktop.Notifications.Notify",
                                  "'nlsh'", "0", "'alarm-symbolic'", "'Hatırlatma'", "'fırını kapat'", "[]",
                                  "{'urgency': <byte 2>}", "0"]])
        self.assertIsNone(reminders.load(self.ctx, FIXTURE_ID))
        self.assertFalse(os.path.exists(os.path.join(self.dir, FIXTURE_ID + ".json")))

    def test_timer_texts_and_escaping(self):
        self.put("aaaaaaaaaaaa", text="", minutes=10, created=1.0, due=601.0, lang="en")
        run, calls = self.fake()
        self.assertEqual(reminders.fire(self.ctx, "aaaaaaaaaaaa", run=run), 0)
        self.assertEqual(calls[0][12:14], ["'Timer'", "'10 minutes are up.'"])
        self.put("bbbbbbbbbbbb", text="it's C:\\temp", minutes=1, created=1.0, due=61.0, lang="tr")
        self.assertEqual(reminders.fire(self.ctx, "bbbbbbbbbbbb", run=run), 0)
        self.assertEqual(calls[1][12:14], ["'Hatırlatma'", "'it\\'s C:\\\\temp'"])
        self.assertEqual(reminders.notify_argv("a\nb", "x")[12], "'a\\nb'")

    def test_fire_failures(self):
        run, calls = self.fake(rc=1)
        self.assertEqual(reminders.fire(self.ctx, FIXTURE_ID, run=run), 1)
        self.assertEqual(len(calls), 1)
        self.assertIsNone(reminders.load(self.ctx, FIXTURE_ID))       # removed all the same: never shown twice
        self.put("aaaaaaaaaaaa", text="x", minutes=1, due=1.0, lang="en")
        run, calls = self.fake(exc=OSError("no gdbus"))
        self.assertEqual(reminders.fire(self.ctx, "aaaaaaaaaaaa", run=run), 1)
        for rid in ("ffffffffffff", FIXTURE_ID, "../etc/passwd", ""):
            run, calls = self.fake()
            self.assertEqual(reminders.fire(self.ctx, rid, run=run), 1, rid)
            self.assertEqual(calls, [], rid)


if __name__ == "__main__":
    unittest.main()
