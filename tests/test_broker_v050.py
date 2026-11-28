"""0.5.0 broker features, in process: chains of actions, the terminal context,
read-only answers, the undo journal and history, and single-use tokens.

The model is the stub server; actions run through a recording runner (nothing on
the system changes), except the file moves, which run for real on a throw-away
HOME (tests/fixture_desktop.py)."""

import json
import os
import shutil
import stat
import tempfile
import unittest

from nlsh import act
from nlsh.actions import MAX_CHAIN, RecordingRunner, SystemRunner
from nlsh.broker import PROTOCOL, TOKEN_TTL, Broker
from nlsh.client import make_client
from nlsh.desktop import SystemContext, build_registry
from nlsh.journal import Journal
from tests.fixture_desktop import build
from tests.helpers import make_config
from tests.stub_server import StubServer

IFACE = "org.gnome.desktop.interface"
SCHEME_GET = ("gsettings", "get", IFACE, "color-scheme")
GTK_GET = ("gsettings", "get", IFACE, "gtk-theme")
VOLUME_GET = ("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@")
ANSWERS = {SCHEME_GET: (0, "'default'\n", ""), GTK_GET: (0, "'Yaru'\n", ""), VOLUME_GET: (0, "Volume: 0.45\n", "")}

DARK = [["gsettings", "set", IFACE, "color-scheme", "prefer-dark"], ["gsettings", "set", IFACE, "gtk-theme", "Yaru-dark"]]
LIGHT_AGAIN = [["gsettings", "set", IFACE, "color-scheme", "default"], ["gsettings", "set", IFACE, "gtk-theme", "Yaru"]]
VOLUME_30 = [["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "30%"], ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"]]
VOLUME_BACK = [["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "45%"], ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"]]


def one(action, **params):
    return {"action": action, "params": params}


def rule(match, reply):
    return {"stage": "act", "match": match, "reply": reply}


RULES = [
    # chains (compound sentences)
    rule("dark mode and set the volume", {"actions": [one("theme_set", mode="dark"), one("volume_set", level=30)]}),
    rule("volume to 30 and then suspend", {"actions": [one("volume_set", level=30), one("suspend")]}),
    rule("dark mode and the volume to 500", {"actions": [one("theme_set", mode="dark"), one("volume_set", level=500)]}),
    # single actions
    rule("dark mode please", one("theme_set", mode="dark")),
    rule("lock the screen", one("screen_lock")),
    rule("memory", one("system_info", topic="memory")),
    rule("how big", one("system_info", topic="disk")),
    rule("go to the downloads", one("folder_open", folder="downloads")),
    rule("open the downloads", one("folder_open", folder="downloads")),
    rule("rapor.pdf", one("files_move", source="downloads", dest="desktop", ext="pdf")),
    rule("in this folder", one("files_copy", source="downloads", dest="desktop", ext="pdf")),
    rule("move the pdf files", one("files_move", source="downloads", dest="desktop", ext="pdf")),
]


class BrokerCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nlsh-b050-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.env = build(os.path.join(self.tmp, "desk"))
        self.home = self.env["HOME"]
        self.ctx = SystemContext(environ=self.env, root=self.env["NLSH_FIXTURE_ROOT"])
        self.stub = StubServer(RULES).__enter__()
        self.addCleanup(self.stub.__exit__, None, None, None)
        self.cfg = make_config(endpoint=self.stub.url, lang="en")
        self.runner = RecordingRunner(ANSWERS)
        self.journal = Journal(os.path.join(self.tmp, "state", "nlsh", "journal.json"))
        self.broker = self.make_broker()

    def make_broker(self, cfg=None, runner=None, journal="default"):
        return Broker(cfg or self.cfg, registry=build_registry(), ctx=self.ctx, runner=runner or self.runner,
                      client_factory=make_client, journal=self.journal if journal == "default" else journal)

    def call(self, op, broker=None, **fields):
        request = {"v": PROTOCOL, "op": op}
        request.update(fields)
        return (broker or self.broker).handle(request)

    def ok(self, op, broker=None, **fields):
        response = self.call(op, broker, **fields)
        self.assertTrue(response["ok"], response)
        return response["result"]

    def error(self, op, broker=None, **fields):
        response = self.call(op, broker, **fields)
        self.assertFalse(response["ok"], response)
        return response["error"]

    def act_ok(self, text, broker=None, **fields):
        res = self.ok("act", broker, text=text, **fields)
        self.assertEqual(res["status"], "ok", res)
        return res

    def run_text(self, text, broker=None):
        res = self.act_ok(text, broker)
        out = self.ok("run", broker, token=res["token"], confirmed=True)
        self.assertEqual(out["status"], "done", out)
        return out

    def path(self, *parts):
        return os.path.join(self.home, *parts)

    def read(self, *parts):
        with open(self.path(*parts), encoding="utf-8") as fh:
            return fh.read()

    def write(self, text, *parts):
        with open(self.path(*parts), "w", encoding="utf-8") as fh:
            fh.write(text)

    def last_schema(self):
        return self.stub.requests[-1]["body"]["response_format"]["json_schema"]["schema"]


class ChainTest(BrokerCase):
    def test_compound_sentence_gives_one_preview_and_one_token(self):
        res = self.act_ok("switch to dark mode and set the volume to 30")
        self.assertEqual((res["mode"], res["risk"], res["kind"]), ("chain", "safe", "change"))
        self.assertEqual([(s["action"], s["params"]) for s in res["steps"]],
                         [("theme_set", {"mode": "dark"}), ("volume_set", {"level": 30})])
        self.assertEqual([s["preview"] for s in res["steps"]],
                         ["The dark theme will be applied.", "The volume will be set to 30%."])
        self.assertEqual([s["risk"] for s in res["steps"]], ["safe", "safe"])
        self.assertEqual(res["title"], "Theme + Volume")
        self.assertEqual(res["preview"], "Theme: The dark theme will be applied.\nVolume: The volume will be set to 30%.")
        self.assertNotIn("action", res)                  # a chain has no single action/params
        self.assertEqual(len(self.broker._tokens), 1)    # one token for the whole chain
        # The chain prompt and schema were used.
        body = self.stub.requests[-1]["body"]
        self.assertTrue(body["messages"][0]["content"].endswith(act.CHAIN_NOTE))
        self.assertEqual(body["max_tokens"], 60 + 80 * MAX_CHAIN)
        schema = self.last_schema()
        self.assertEqual(schema["required"], ["actions"])
        self.assertEqual(schema["properties"]["actions"]["maxItems"], MAX_CHAIN)
        self.assertNotIn("anyOf", schema)
        self.assertEqual(self.runner.executed(), [])     # act never runs anything
        out = self.ok("run", token=res["token"])
        self.assertEqual(out["status"], "done", out)
        self.assertEqual(out["message"], "The dark theme was applied. The volume was set to 30%.")
        self.assertEqual([r["status"] for r in out["results"]], ["done", "done"])
        self.assertEqual(self.runner.executed(), DARK + VOLUME_30)

    def test_tokens_are_single_use_for_chains_too(self):
        res = self.act_ok("switch to dark mode and set the volume to 30")
        self.ok("run", token=res["token"])
        self.assertEqual(self.error("run", token=res["token"])["code"], "token")
        self.assertEqual(self.runner.executed(), DARK + VOLUME_30)            # not twice

    def test_a_confirm_step_makes_the_chain_confirm(self):
        res = self.act_ok("set the volume to 30 and then suspend")
        self.assertEqual(res["risk"], "confirm")
        self.assertEqual([s["risk"] for s in res["steps"]], ["safe", "confirm"])
        err = self.error("run", token=res["token"])
        self.assertEqual(err["code"], "confirm_required")
        self.assertEqual(self.runner.executed(), [])                          # nothing ran, not even step 1
        out = self.ok("run", token=res["token"], confirmed=True)             # the token survived the refusal
        self.assertEqual(out["status"], "done", out)
        self.assertEqual(self.runner.executed(), VOLUME_30 + [["systemctl", "suspend"]])
        self.assertEqual(self.error("run", token=res["token"], confirmed=True)["code"], "token")

    def test_an_invalid_step_refuses_the_whole_chain(self):
        res = self.ok("act", text="switch to dark mode and the volume to 500")
        self.assertEqual(res["status"], "none")
        self.assertIn("step 2", res["message"])
        self.assertTrue(res["message"].startswith("I can't do that: step 2: "), res["message"])
        self.assertEqual(res["rejected"]["action"], "volume_set")
        self.assertNotIn("token", res)
        self.assertEqual(self.broker._tokens, {})
        res = self.ok("act", text="switch to dark mode and the volume to 500", settings={"lang": "tr"})
        self.assertEqual(res["status"], "none")
        self.assertIn("2. adım", res["message"])
        self.assertTrue(res["message"].startswith("Bunu yapamam: 2. adım: "), res["message"])

    def test_a_simple_sentence_uses_the_single_schema(self):
        res = self.act_ok("switch to dark mode please")
        self.assertEqual((res["mode"], res["action"], res["params"]), ("single", "theme_set", {"mode": "dark"}))
        self.assertEqual(len(res["steps"]), 1)
        schema = self.last_schema()
        self.assertIn("anyOf", schema)
        self.assertNotIn("actions", schema.get("properties", {}))
        self.assertNotIn(act.CHAIN_NOTE, self.stub.requests[-1]["body"]["messages"][0]["content"])
        self.assertEqual(self.stub.requests[-1]["body"]["max_tokens"], 100)

    def test_chain_actions_setting(self):
        res = self.act_ok("switch to dark mode please", settings={"chain_actions": "always"})
        self.assertEqual(res["mode"], "chain")
        self.assertIn("actions", self.last_schema()["properties"])
        res = self.act_ok("switch to dark mode and set the volume to 30", settings={"chain_actions": "off"})
        self.assertEqual(res["mode"], "single")
        self.assertIn("anyOf", self.last_schema())


class TerminalContextTest(BrokerCase):
    def test_go_to_a_folder_is_shell_work_in_a_terminal(self):
        res = self.ok("act", text="go to the downloads folder", context="terminal")
        self.assertEqual(res["status"], "none")
        self.assertEqual(res["rejected"]["action"], "folder_open")
        self.assertIn("shell command", res["message"])
        self.assertNotIn("token", res)
        res = self.act_ok("go to the downloads folder")                       # the window: the folder opens
        self.assertEqual(res["action"], "folder_open")
        res = self.act_ok("go to the downloads folder", context="default")
        self.assertEqual(res["action"], "folder_open")

    def test_open_a_folder_is_still_an_action_in_a_terminal(self):
        res = self.act_ok("open the downloads folder", context="terminal")
        self.assertEqual((res["action"], res["params"]), ("folder_open", {"folder": "downloads"}))

    def test_rules_mode_sends_the_window_prompt_unchanged(self):
        self.assertEqual(act.TERMINAL_MODE, "rules")
        self.ok("act", text="open the downloads folder", context="terminal")
        self.ok("act", text="open the downloads folder")
        terminal, default = (r["body"]["messages"] for r in self.stub.requests)
        self.assertEqual(terminal, default)
        self.assertNotIn(act.TERMINAL_NOTE.strip(), terminal[0]["content"])

    def test_a_named_file_is_shell_work_in_a_terminal(self):
        res = self.ok("act", text="move rapor.pdf from downloads to the desktop", context="terminal")
        self.assertEqual(res["status"], "none")
        self.assertEqual(res["rejected"]["action"], "files_move")
        self.assertIn("rapor.pdf", res["message"])
        res = self.act_ok("move rapor.pdf from downloads to the desktop")
        self.assertEqual(res["action"], "files_move")

    def test_this_folder_is_shell_work_in_a_terminal(self):
        res = self.ok("act", text="copy the pdf files in this folder to the desktop", context="terminal")
        self.assertEqual((res["status"], res["rejected"]["action"]), ("none", "files_copy"))
        self.assertIn("current directory", res["message"])
        self.assertEqual(self.act_ok("copy the pdf files in this folder to the desktop")["action"], "files_copy")

    def test_disk_space_is_not_a_folder_size_in_any_context(self):
        for context in ("terminal", "default"):
            res = self.ok("act", text="how big is the downloads folder", context=context)
            self.assertEqual(res["status"], "none", context)
            self.assertEqual(res["rejected"]["action"], "system_info")
            self.assertIn("not how big a folder is", res["message"])

    def test_invalid_context(self):
        for context in ("shell", 3, ["terminal"]):
            err = self.error("act", text="open the downloads folder", context=context)
            self.assertEqual(err["code"], "bad_request", context)
            self.assertIn("context", err["message"])
        self.assertEqual(self.stub.requests, [])                              # refused before the model


class InfoActionTest(BrokerCase):
    def test_run_gives_the_answer(self):
        out = self.ok("run", action="system_info", params={"topic": "memory"})
        self.assertEqual((out["status"], out["kind"], out["action"]), ("done", "info", "system_info"))
        self.assertTrue(out["answer"].startswith("Memory: 4.8 GiB of 7.6 GiB in use ("), out["answer"])
        self.assertIn("2.9 GiB available.", out["answer"])
        self.assertEqual(out["message"], out["answer"])
        self.assertEqual(out["steps"], [])
        self.assertEqual(self.runner.executed(), [])
        self.assertEqual(self.journal.entries(), [])                          # nothing to undo or list

    def test_act_then_run(self):
        res = self.act_ok("how much memory is in use")
        self.assertEqual((res["kind"], res["risk"], res["action"]), ("info", "safe", "system_info"))
        self.assertEqual(res["preview"], "Looking up: memory use.")
        out = self.ok("run", token=res["token"])
        self.assertTrue(out["answer"].startswith("Memory: "), out)

    def test_dry_run_says_read_only(self):
        out = self.ok("run", action="system_info", params={"topic": "memory"}, dry_run=True)
        self.assertEqual(out["status"], "dry-run")
        self.assertEqual(len(out["display"]), 1)
        self.assertTrue(out["display"][0].startswith("(read-only) read-only: os.statvfs"), out["display"])
        self.assertNotIn("answer", out)
        out = self.ok("run", action="system_info", params={"topic": "memory"}, dry_run=True, settings={"lang": "tr"})
        self.assertTrue(out["display"][0].startswith("(yalnızca okur) "), out["display"])


class UndoTest(BrokerCase):
    def test_theme_is_recorded_and_undone(self):
        self.run_text("switch to dark mode please")
        self.assertEqual(self.runner.executed(), DARK)
        (entry,) = self.journal.entries()
        self.assertEqual(entry["text"], "switch to dark mode please")
        self.assertEqual(entry["steps"][0]["action"], "theme_set")
        self.assertEqual(entry["steps"][0]["state"], {"color_scheme": "default", "gtk_theme": "Yaru"})
        self.assertIsNone(entry["undone"])
        if os.name == "posix":
            self.assertEqual(stat.S_IMODE(os.stat(self.journal.path).st_mode), 0o600)
        res = self.ok("undo")
        self.assertEqual((res["status"], res["kind"], res["risk"], res["entry"]), ("ok", "undo", "safe", entry["id"]))
        self.assertEqual(res["title"], "Undo")
        self.assertRegex(res["preview"], r"^This will undo: The dark theme was applied\. \(\d\d:\d\d\)\.$")
        self.assertTrue(res["token"])
        self.assertEqual(self.runner.executed(), DARK)                        # planning the undo runs nothing
        dry = self.ok("run", token=res["token"], dry_run=True)
        self.assertEqual(dry["status"], "dry-run")
        self.assertEqual(dry["display"], ["gsettings set org.gnome.desktop.interface color-scheme default",
                                          "gsettings set org.gnome.desktop.interface gtk-theme Yaru"])
        out = self.ok("run", token=res["token"])
        self.assertEqual((out["status"], out["kind"]), ("done", "undo"))
        self.assertEqual(out["message"], "Undone: The dark theme was applied.")
        self.assertEqual(self.runner.executed(), DARK + LIGHT_AGAIN)
        self.assertIsInstance(self.journal.get(entry["id"])["undone"], float)
        self.assertEqual(self.error("run", token=res["token"])["code"], "token")
        again = self.ok("undo")
        self.assertEqual((again["status"], again["message"]), ("none", "Nothing to undo."))
        self.assertNotIn("token", again)
        self.assertEqual(self.ok("undo", settings={"lang": "tr"})["message"], "Geri alınacak bir şey yok.")

    def test_nothing_recorded_yet(self):
        res = self.ok("undo")
        self.assertEqual((res["status"], res["message"]), ("none", "Nothing to undo."))
        self.assertEqual(self.ok("history"), {"entries": [], "enabled": True, "next_undo": None})

    def test_a_chain_is_one_entry_undone_newest_first(self):
        self.run_text("switch to dark mode and set the volume to 30")
        (entry,) = self.journal.entries()
        self.assertEqual([s["state"] for s in entry["steps"]],
                         [{"color_scheme": "default", "gtk_theme": "Yaru"}, {"volume": 45, "muted": False}])
        res = self.ok("undo")
        self.assertIn("The dark theme was applied. The volume was set to 30%.", res["preview"])
        n = len(self.runner.executed())
        self.ok("run", token=res["token"])
        self.assertEqual(self.runner.executed()[n:], VOLUME_BACK + LIGHT_AGAIN)

    def test_a_failed_chain_keeps_what_was_done_undoable(self):
        self.runner.answers[("wpctl", "set-volume")] = (1, "", "wpctl: no default sink\n")
        res = self.act_ok("switch to dark mode and set the volume to 30")
        out = self.ok("run", token=res["token"])
        self.assertEqual(out["status"], "failed")
        self.assertIn("The dark theme was applied.", out["message"])
        self.assertIn("no default sink", out["message"])
        self.assertEqual([r["status"] for r in out["results"]], ["done", "failed"])
        (entry,) = self.journal.entries()
        self.assertEqual([s["action"] for s in entry["steps"]], ["theme_set"])
        self.assertEqual(self.ok("undo")["entry"], entry["id"])

    def test_screen_lock_is_listed_but_never_offered(self):
        self.run_text("lock the screen")
        (entry,) = self.journal.entries()
        self.assertEqual(entry["steps"][0]["action"], "screen_lock")
        self.assertIsNone(entry["steps"][0]["state"])
        self.assertIsNone(self.journal.latest_undoable())
        res = self.ok("undo")
        self.assertEqual((res["status"], res["message"]), ("none", "Nothing to undo."))

    def test_history_newest_first_with_marks(self):
        self.run_text("switch to dark mode please")
        self.run_text("lock the screen")
        hist = self.ok("history")
        self.assertTrue(hist["enabled"])
        entries = hist["entries"]
        self.assertEqual([e["steps"][0]["action"] for e in entries], ["screen_lock", "theme_set"])
        self.assertEqual([e["steps"][0]["reversible"] for e in entries], [False, True])
        self.assertEqual([e["undone"] for e in entries], [None, None])
        self.assertEqual([e["text"] for e in entries], ["lock the screen", "switch to dark mode please"])
        self.assertEqual(entries[1]["steps"][0]["title"], "Theme")
        self.assertEqual(entries[1]["steps"][0]["message"], "The dark theme was applied.")
        self.assertEqual(entries[0]["steps"][0]["message"], "The screen was locked.")
        self.assertGreaterEqual(entries[0]["time"], entries[1]["time"])
        # The undo skips the newer, non-reversible entry.
        res = self.ok("undo")
        self.assertEqual(res["entry"], entries[1]["id"])
        self.ok("run", token=res["token"])
        entries = self.ok("history")["entries"]
        self.assertIsNone(entries[0]["undone"])
        self.assertIsInstance(entries[1]["undone"], float)
        self.assertEqual(len(self.ok("history", limit=1)["entries"]), 1)
        self.assertEqual(self.ok("history", settings={"lang": "tr"})["entries"][1]["steps"][0]["title"], "Tema")

    def test_history_off(self):
        cfg = make_config(endpoint=self.stub.url, lang="en", history=False)
        broker = self.make_broker(cfg=cfg, journal=None)
        self.assertIsNone(broker.journal)
        self.run_text("switch to dark mode please", broker)
        self.assertNotIn(["query", list(SCHEME_GET)], [[k, p] for k, p in self.runner.calls])   # no state read
        res = self.ok("undo", broker)
        self.assertEqual((res["status"], res["message"]), ("none", "The action history is off (history = false)."))
        self.assertEqual(self.ok("history", broker), {"entries": [], "enabled": False})
        self.assertFalse(os.path.exists(os.path.join(self.ctx.state_dir(), "journal.json")))
        self.assertFalse(os.path.exists(self.journal.path))

    def test_default_journal_lives_in_the_state_dir(self):
        broker = Broker(self.cfg, registry=build_registry(), ctx=self.ctx, runner=self.runner)
        self.assertEqual(broker.journal.path, os.path.join(self.ctx.state_dir(), "journal.json"))
        self.assertTrue(broker.journal.path.startswith(self.home + os.sep))

    def tamper(self, change):
        with open(self.journal.path, encoding="utf-8") as fh:
            data = json.load(fh)
        change(data["entries"][-1]["steps"][0])
        with open(self.journal.path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)

    def test_a_tampered_state_is_refused(self):
        self.run_text("switch to dark mode please")
        for change in (lambda s: s["state"].update(gtk_theme="Yaru; rm -rf ~"),
                       lambda s: s["state"].update(gtk_theme="Yaru", color_scheme="--help"),
                       lambda s: s["state"].update(color_scheme="default", gtk_theme=["Yaru"])):
            self.tamper(change)
            res = self.ok("undo")
            self.assertEqual(res["status"], "none")
            self.assertEqual(res["message"], "Cannot undo: The saved state of this action cannot be used any more.")
            self.assertIn("cannot be used", res["message"])
        self.tamper(lambda s: s.update(action="rm_rf"))
        res = self.ok("undo")
        self.assertEqual(res["message"], "Cannot undo: The action 'rm_rf' is not available any more.")
        self.assertEqual(self.runner.executed(), DARK)                        # nothing of it ran

    def test_odd_journal_entries_never_break_undo(self):
        self.run_text("switch to dark mode please")
        with open(self.journal.path, encoding="utf-8") as fh:
            data = json.load(fh)
        entry = data["entries"][-1]
        entry["steps"].insert(0, "not a step")
        entry["time"] = "yesterday"
        with open(self.journal.path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        res = self.ok("undo")
        self.assertEqual(res["status"], "ok", res)
        self.assertTrue(res["preview"].startswith("This will undo: The dark theme was applied. ("), res["preview"])
        out = self.ok("run", token=res["token"])
        self.assertEqual((out["status"], out["message"]), ("done", "Undone: The dark theme was applied."))
        self.assertEqual(self.runner.executed(), DARK + LIGHT_AGAIN)
        self.assertEqual(len(self.ok("history")["entries"][0]["steps"]), 1)

    def test_two_undo_tokens_undo_once(self):
        self.run_text("switch to dark mode please")
        first, second = self.ok("undo"), self.ok("undo")
        self.assertEqual(first["entry"], second["entry"])
        self.ok("run", token=first["token"])
        err = self.error("run", token=second["token"])
        self.assertEqual((err["code"], err["message"]), ("action", "Cannot undo: Nothing to undo."))
        self.assertEqual(self.runner.executed(), DARK + LIGHT_AGAIN)

    def test_state_tampered_after_the_preview(self):
        self.run_text("switch to dark mode please")
        res = self.ok("undo")
        self.tamper(lambda s: s["state"].update(gtk_theme="$(reboot)"))
        err = self.error("run", token=res["token"])
        self.assertEqual(err["code"], "action")
        self.assertIn("cannot be used", err["message"])
        self.assertEqual(self.error("run", token=res["token"])["code"], "token")      # dropped
        self.assertEqual(self.runner.executed(), DARK)


class FileUndoTest(BrokerCase):
    """files_move for real on the fixture HOME, then `undo` moves the files back."""

    def setUp(self):
        super().setUp()
        self.files = self.make_broker(runner=SystemRunner(scope=False))
        self.write("ek\n", "İndirilenler", "ek.pdf")

    def move(self):
        res = self.act_ok("move the pdf files from downloads to the desktop", self.files)
        self.assertEqual(res["risk"], "confirm")
        self.assertEqual(self.error("run", self.files, token=res["token"])["code"], "confirm_required")
        out = self.ok("run", self.files, token=res["token"], confirmed=True)
        self.assertEqual(out["status"], "done", out)
        for name in ("ek.pdf", "fatura.PDF"):
            self.assertTrue(os.path.isfile(self.path("Masaüstü", name)), name)
            self.assertFalse(os.path.exists(self.path("İndirilenler", name)), name)
        (entry,) = self.journal.entries()
        self.assertEqual(entry["steps"][0]["state"]["moved"],
                         [[self.path("İndirilenler", n), self.path("Masaüstü", n)] for n in ("ek.pdf", "fatura.PDF")])
        return entry

    def test_move_and_undo_with_a_new_file_in_the_old_place(self):
        entry = self.move()
        self.write("new\n", "İndirilenler", "ek.pdf")              # something else took ek.pdf's old place
        res = self.ok("undo", self.files)
        self.assertEqual((res["status"], res["risk"], res["entry"]), ("ok", "confirm", entry["id"]))
        self.assertIn("1 file will be moved back: fatura.PDF.", res["preview"])
        self.assertIn("1 file is skipped (moved again, or its old place is taken): ek.pdf.", res["preview"])
        err = self.error("run", self.files, token=res["token"])     # moving files back needs a yes too
        self.assertEqual(err["code"], "confirm_required")
        self.assertTrue(os.path.isfile(self.path("Masaüstü", "fatura.PDF")))
        out = self.ok("run", self.files, token=res["token"], confirmed=True)
        self.assertEqual(out["status"], "done", out)
        self.assertEqual(out["message"], "Undone: The files were moved to 'Masaüstü'.")
        self.assertEqual(self.read("İndirilenler", "fatura.PDF"), "İndirilenler/fatura.PDF\n")
        self.assertFalse(os.path.exists(self.path("Masaüstü", "fatura.PDF")))
        self.assertEqual(self.read("İndirilenler", "ek.pdf"), "new\n")          # never overwritten
        self.assertEqual(self.read("Masaüstü", "ek.pdf"), "ek\n")                # left where it is
        self.assertEqual(self.read("Masaüstü", "rapor.pdf"), "Masaüstü/rapor.pdf\n")
        self.assertEqual(self.ok("undo", self.files)["message"], "Nothing to undo.")

    def test_nothing_left_to_move_back(self):
        self.move()
        os.unlink(self.path("Masaüstü", "fatura.PDF"))
        self.write("new\n", "İndirilenler", "ek.pdf")
        res = self.ok("undo", self.files)
        self.assertEqual(res["status"], "none")
        self.assertTrue(res["message"].startswith("Cannot undo: Nothing can be undone: the files are no longer "
                                                  "where they were put"), res["message"])
        self.assertNotIn("token", res)
        res = self.ok("undo", self.files, settings={"lang": "tr"})
        self.assertTrue(res["message"].startswith("Geri alınamıyor: Hiçbir şey geri alınamıyor"), res["message"])
        self.assertEqual(self.read("İndirilenler", "ek.pdf"), "new\n")

    def test_paths_outside_home_are_refused(self):
        self.move()
        with open(self.journal.path, encoding="utf-8") as fh:
            data = json.load(fh)
        data["entries"][-1]["steps"][0]["state"]["moved"] = [["/etc/passwd", self.path("Masaüstü", "ek.pdf")]]
        with open(self.journal.path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        res = self.ok("undo", self.files)
        self.assertEqual(res["message"], "Cannot undo: The saved state of this action cannot be used any more.")


class TokenTest(BrokerCase):
    def test_unknown_expired_and_bad_tokens(self):
        self.assertEqual(self.error("run", token="no-such-token")["code"], "token")
        res = self.act_ok("switch to dark mode and set the volume to 30")
        job, created = self.broker._tokens[res["token"]]
        self.broker._tokens[res["token"]] = (job, created - TOKEN_TTL - 1)        # five minutes later
        err = self.error("run", token=res["token"])
        self.assertEqual(err["code"], "token")
        self.assertIn("no longer valid", err["message"])
        self.assertEqual(self.error("run", token=12)["code"], "bad_request")
        self.ok("run", token=self.act_ok("switch to dark mode please")["token"])
        undo = self.ok("undo")
        job, created = self.broker._tokens[undo["token"]]
        self.broker._tokens[undo["token"]] = (job, created - TOKEN_TTL - 1)
        self.assertEqual(self.error("run", token=undo["token"])["code"], "token")
        self.assertEqual(self.runner.executed(), DARK)
        self.assertEqual(self.error("run", token="x", settings={"lang": "tr"})["code"], "token")


class MootEntryTest(BrokerCase):
    def test_a_newer_entry_that_cannot_be_undone_does_not_block_older_ones(self):
        self.run_text("switch to dark mode please")
        theme_entry = self.journal.entries()[-1]["id"]
        # A reminder that has already gone off: its state file is gone, so it cannot be cancelled.
        self.journal.append([{"action": "reminder_add", "params": {"minutes": 1, "text": "x"},
                              "message": "Reminder set for 12:00: “x”.", "state": {"id": "aaaaaaaaaaaa"}}])
        res = self.ok("undo")
        self.assertEqual((res["status"], res["entry"]), ("ok", theme_entry), res)
        self.assertTrue(res["preview"].startswith("Skipped (it cannot be undone any more): Reminder set for 12:00"),
                        res["preview"])
        self.assertIn("This will undo: The dark theme was applied.", res["preview"])
        self.assertEqual(self.ok("history")["next_undo"], theme_entry)
        out = self.ok("run", token=res["token"])
        self.assertEqual(out["status"], "done", out)
        self.assertEqual(self.ok("undo")["message"],
                         "Cannot undo: Nothing to undo: that reminder has already gone off or was cancelled.")
        self.assertIsNone(self.ok("history")["next_undo"])


if __name__ == "__main__":
    unittest.main()
