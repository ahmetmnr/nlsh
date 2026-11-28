import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.helpers import BIN, ROOT, free_port, isolated_env, linux_only
from tests.stub_server import StubServer


def nlsh(args, env, timeout=60):
    proc = subprocess.run([sys.executable, BIN] + args, env=env, capture_output=True,
                          text=True, encoding="utf-8", errors="replace", timeout=timeout,
                          stdin=subprocess.DEVNULL)
    return proc.returncode, proc.stdout, proc.stderr


class CliTest(unittest.TestCase):
    def test_print_mode(self):
        rules = [{"stage": "gen", "match": "disk", "reply": {"command": "df -h", "note": "Boş alanı gösterir."}}]
        with StubServer(rules) as stub:
            env = isolated_env(NLSH_ENDPOINT=stub.url, NLSH_PIPELINE="single")
            rc, out, err = nlsh(["suggest", "--print", "--", "disk", "doluluğu"], env)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "df -h")
        self.assertIn("Boş alanı gösterir.", err)

    def test_bare_text_is_suggest(self):
        rules = [{"stage": "gen", "match": "", "reply": {"command": "uptime", "note": ""}}]
        with StubServer(rules) as stub:
            env = isolated_env(NLSH_ENDPOINT=stub.url, NLSH_PIPELINE="single")
            rc, out, _ = nlsh(["sistem", "ne", "kadar", "açık"], env)
        self.assertEqual((rc, out.strip()), (0, "uptime"))

    def test_pending_file(self):
        rules = [{"stage": "gen", "match": "", "reply": {"command": "ls -la", "note": ""}}]
        pending = os.path.join(tempfile.mkdtemp(), "pending.1")
        with StubServer(rules) as stub:
            env = isolated_env(NLSH_ENDPOINT=stub.url, NLSH_PIPELINE="single")
            rc, out, _ = nlsh(["suggest", "--pending", pending, "--", "her şeyi listele"], env)
        self.assertEqual(rc, 0)
        self.assertEqual(out, "")
        with open(pending, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "ls -la\n")

    def test_refusal_exit_code_and_message(self):
        rules = [{"stage": "gen", "match": "", "reply": {"command": "", "note": "Bu bir komut değil."}}]
        with StubServer(rules) as stub:
            env = isolated_env(NLSH_ENDPOINT=stub.url, NLSH_PIPELINE="single")
            rc, out, err = nlsh(["suggest", "--", "bana", "şiir", "yaz"], env)
        self.assertEqual(rc, 3)
        self.assertEqual(out, "")
        self.assertIn("Bunu bir komuta çeviremedim: Bu bir komut değil.", err)

    def test_endpoint_down_no_traceback(self):
        env = isolated_env(NLSH_ENDPOINT=f"http://127.0.0.1:{free_port()}/v1")
        for args in (["suggest", "--", "en", "büyük", "dosyalar"],
                     ["explain", "--cmd", "ls /yok", "--status", "2"]):
            rc, out, err = nlsh(args, env)
            self.assertEqual(rc, 2, err)
            self.assertIn("Model sunucusuna bağlanılamadı", err)
            self.assertNotIn("Traceback", err)

    def test_timeout_no_traceback(self):
        rules = [{"match": "", "reply": "{}", "delay": 3}]
        with StubServer(rules) as stub:
            env = isolated_env(NLSH_ENDPOINT=stub.url, NLSH_TIMEOUT="1", NLSH_PIPELINE="single")
            rc, _, err = nlsh(["suggest", "--", "a", "b"], env)
        self.assertEqual(rc, 2)
        self.assertIn("yanıt vermedi", err)
        self.assertNotIn("Traceback", err)

    def test_explain_output(self):
        rules = [{"stage": "explain", "match": "Permission denied",
                  "reply": {"cause": "Yetki yok.", "fix": "sudo ile deneyin.", "command": "sudo cat /etc/shadow"}}]
        errfile = os.path.join(tempfile.mkdtemp(), "err")
        with open(errfile, "w", encoding="utf-8") as fh:
            fh.write("cat: /etc/shadow: Permission denied\n")
        with StubServer(rules) as stub:
            env = isolated_env(NLSH_ENDPOINT=stub.url)
            rc, _, err = nlsh(["explain", "--shell", "bash", "--cmd", "cat /etc/shadow", "--status", "1",
                               "--stderr-file", errfile], env)
        self.assertEqual(rc, 0, err)
        self.assertIn("Şu yüzden oldu: Yetki yok.", err)
        self.assertIn("Şunu deneyin: sudo ile deneyin.", err)
        self.assertIn("sudo cat /etc/shadow", err)
        self.assertIn("root", err)  # sudo warning for the suggested fix

    def test_auto_explain_disabled_prints_hint_only(self):
        env = isolated_env(NLSH_ENDPOINT=f"http://127.0.0.1:{free_port()}/v1", NLSH_AUTO_EXPLAIN="0")
        rc, _, err = nlsh(["explain", "--auto", "--cmd", "false", "--status", "1"], env)
        self.assertEqual(rc, 0)
        self.assertIn("komut çıkış kodu 1 ile döndü. Açıklama için: neden", err)
        self.assertNotIn("başarısız", err)
        rc, _, err = nlsh(["explain", "--auto", "--cmd", "false", "--status", "1"], dict(env, NLSH_LANG="en"))
        self.assertIn("the command returned exit code 1. To explain it: why", err)

    def test_check(self):
        rc, _, err = nlsh(["check", "--", "sudo rm -rf /"], isolated_env())
        self.assertEqual(rc, 0)
        self.assertIn("UYARI", err)

    def test_shell_env(self):
        env = isolated_env(NLSH_HOTKEY=r"\C-x\C-n", NLSH_FAILURE_HINT="false")
        rc, out, _ = nlsh(["shell-env"], env)
        self.assertEqual(rc, 0)
        self.assertIn("__nlsh_cfg_hotkey='\\C-x\\C-n'", out)
        self.assertIn("__nlsh_cfg_failure_hint=0", out)
        self.assertIn("__nlsh_cfg_auto_explain=1", out)
        self.assertIn("__nlsh_cfg_prefill=auto", out)

    def test_shell_env_prefill_from_config_file(self):
        cfg = os.path.join(tempfile.mkdtemp(), "config.toml")
        with open(cfg, "w", encoding="utf-8") as fh:
            fh.write('prefill = "read"\n')
        rc, out, _ = nlsh(["shell-env"], isolated_env(NLSH_CONFIG=cfg))
        self.assertEqual(rc, 0)
        self.assertIn("__nlsh_cfg_prefill=read", out)

    def test_shell_function_knows_every_subcommand(self):
        """shell/nlsh.bash's __nlsh_entry() (behind nlsh() and ai()) sends known first
        words to the helper and everything else to the request path; its lists must
        not drift from nlsh/cli.py."""
        import re
        from nlsh.cli import ALWAYS_SUBCOMMAND, SHORTCUT_WORDS, VOICE_OP_WORDS, VOICE_WORDS, conditional_words
        from tests.helpers import ROOT
        with open(os.path.join(ROOT, "shell", "nlsh.bash"), encoding="utf-8") as fh:
            text = fh.read()
        body = re.search(r"^__nlsh_entry\(\) \{\n(.*?)^\}", text, re.M | re.S)
        self.assertIsNotNone(body, "__nlsh_entry() not found in shell/nlsh.bash")
        cases = re.findall(r"^\s*([^\s()]+)\)$", body.group(1), re.M)
        self.assertEqual(len(cases), 4, cases)
        always, conditional, shortcut, voice_ops = (set(c.split("|")) for c in cases)
        self.assertEqual(always - {"''", "-*"}, ALWAYS_SUBCOMMAND)
        self.assertEqual(conditional, conditional_words())
        self.assertEqual(shortcut, SHORTCUT_WORDS)
        self.assertEqual(voice_ops, VOICE_OP_WORDS)
        for word in VOICE_WORDS:          # the voice words are tested by name in the function body
            self.assertIn(f"$1 == {word}", body.group(1))
        self.assertRegex(text, r'(?m)^nlsh\(\) \{ __nlsh_entry nlsh "\$@"; \}$')
        self.assertRegex(text, r'(?m)^    function ai \{ __nlsh_entry ai "\$@"; \}$')

    def test_sentence_or_subcommand(self):
        from nlsh.cli import is_subcommand
        for argv in (["doctor"], ["help"], ["version"], ["config"], ["do", "karanlık", "mod"], ["yap", "x"],
                     ["suggest", "--", "x"], ["check", "--", "rm -rf /"], ["explain", "--cmd", "x"],
                     ["shortcut", "install"], ["shortcut", "kur"], ["shortcut"], ["window"], ["pencere"],
                     ["setup", "--yes"], ["--help"], ["daemon", "--foreground"],
                     ["voice"], ["voice", "--dry-run"], ["voice", "setup"], ["listen"], ["dinle", "kur"],
                     ["dinle", "--file", "x.wav"]):
            self.assertTrue(is_subcommand(argv), argv)
        for argv in (["help", "me", "find", "big", "files"], ["check", "the", "disk", "usage"],
                     ["window", "manager", "restart"], ["config", "files", "in", "etc"],
                     ["explain", "how", "tar", "works"], ["shortcut", "keys", "list"], ["turn", "off", "wifi"],
                     ["listen", "to", "music"], ["voice", "recorder", "open"], ["dinle", "bu", "şarkıyı"]):
            self.assertFalse(is_subcommand(argv), argv)

    def test_english_is_the_default_ui_language(self):
        env = isolated_env(LANG="C.UTF-8", LC_ALL="", LC_MESSAGES="")
        env.pop("NLSH_LANG")
        rc, out, _err = nlsh(["--help"], env)
        self.assertEqual(rc, 0)
        self.assertIn("Usage:", out)
        self.assertIn("ai do", out)
        self.assertNotIn("Kullanım", out)
        rc, out, _err = nlsh(["help"], dict(env, LANG="tr_TR.UTF-8"))
        self.assertIn("Kullanım:", out)
        self.assertIn("yap (do), pencere (window), neden (why)", out)
        rc, _out, err = nlsh(["suggest", "--bogus", "x"], dict(env, NLSH_LANG="en", LANG="tr_TR.UTF-8"))
        self.assertIn("unknown option: --bogus", err)
        self.assertIn("help: ai --help", err)

    def test_english_shell_env_messages(self):
        rc, out, _err = nlsh(["shell-env"], isolated_env(NLSH_LANG="en"))
        self.assertEqual(rc, 0)
        self.assertIn("__nlsh_m_hint='the command returned exit code %s. To explain it: %s'", out)
        self.assertIn("__nlsh_m_why=why", out)
        rc, out, _err = nlsh(["shell-env"], isolated_env())
        self.assertIn("__nlsh_m_hint='komut çıkış kodu %s ile döndü. Açıklama için: %s'", out)
        self.assertIn("__nlsh_m_why=neden", out)

    @linux_only("the stub expects the two bash calls (plan, generate); on Windows `ai` suggests PowerShell, "
                "tested in tests/test_pwsh.py")
    def test_model_note_follows_the_ui_language(self):
        rules = [{"stage": "gen", "match": "", "reply": {"command": "uptime", "note": "x"}}]
        with StubServer(rules) as stub:
            nlsh(["suggest", "--", "how long is the system up"],
                 isolated_env(NLSH_ENDPOINT=stub.url, NLSH_PIPELINE="single", NLSH_LANG="en"))
            nlsh(["suggest", "--", "sistem ne kadar açık"],
                 isolated_env(NLSH_ENDPOINT=stub.url, NLSH_PIPELINE="single", NLSH_LANG="tr"))
            en, tr = (r["body"]["messages"] for r in stub.requests)
        self.assertIn("at most 10 English words", en[0]["content"])
        self.assertIn('"note": "Shows the current time."', en[2]["content"])
        self.assertIn("at most 10 Turkish words", tr[0]["content"])
        self.assertIn('"note": "Şu anki saati gösterir."', tr[2]["content"])

    def test_config_shows_both_layers(self):
        rc, out, _ = nlsh(["config"], isolated_env())
        self.assertEqual(rc, 0)
        self.assertIn("# sistem geneli ayarlar:", out)
        self.assertIn("keep_alive = \"30m\"", out)
        self.assertIn("first_login_setup = true", out)

    def test_usage_errors_are_turkish(self):
        rc, _, err = nlsh(["suggest", "--bogus", "x"], isolated_env())
        self.assertEqual(rc, 1)
        self.assertIn("bilinmeyen seçenek", err)
        rc, _, err = nlsh(["suggest", "--pipeline", "three", "--", "x"], isolated_env())
        self.assertEqual(rc, 1)
        self.assertIn("geçersiz değer", err)
        rc, out, _ = nlsh(["--help"], isolated_env())
        self.assertEqual(rc, 0)
        self.assertIn("Kullanım:", out)

    def test_doctor_with_stub(self):
        with StubServer([{"match": "", "reply": {"ok": True}}]) as stub:
            env = isolated_env(NLSH_ENDPOINT=stub.url, HOME=tempfile.mkdtemp())
            rc, out, err = nlsh(["doctor"], env)
        self.assertNotIn("Traceback", out + err)
        self.assertIn("Model sunucusu yanıt veriyor", out)
        self.assertIn("Model mevcut: stub-model", out)
        self.assertIn("Deneme isteği başarılı", out)

    def test_doctor_endpoint_down(self):
        env = isolated_env(NLSH_ENDPOINT=f"http://127.0.0.1:{free_port()}/v1", HOME=tempfile.mkdtemp())
        rc, out, err = nlsh(["doctor"], env)
        self.assertEqual(rc, 1)
        self.assertIn("[ HATA  ] Model sunucusuna bağlanılamadı", out)
        self.assertNotIn("Traceback", out + err)


ACT_RULES = [
    {"stage": "act", "match": "wifi", "reply": {"action": "wifi_set", "params": {"on": False}}},
    {"stage": "act", "match": "kapat bilgisayarı", "reply": {"action": "poweroff", "params": {}}},
    {"stage": "act", "match": "uydur", "reply": {"action": "format_disk", "params": {}}},
    {"stage": "gen", "match": "", "reply": {"command": "df -h", "note": "Boş alanı gösterir."}},
]


@linux_only("routes to the GNOME actions and bash suggestions; on Windows the CLI uses the Windows backend "
            "and PowerShell (tests/test_windows_backend.py, tests/integration/test_powershell.py)")
class AutoRoutingTest(unittest.TestCase):
    """`nlsh <request>` (and `ai <request>`): a desktop action when the selector picks
    one, else the shell command. Actions are recorded, never executed."""

    def setUp(self):
        self.stub = StubServer(ACT_RULES)
        self.stub.__enter__()
        self.addCleanup(self.stub.__exit__, None, None, None)
        self.log = os.path.join(tempfile.mkdtemp(), "runner.log")
        self.env = isolated_env(NLSH_ENDPOINT=self.stub.url, NLSH_PIPELINE="single", NLSH_TEST_RUNNER_LOG=self.log)

    def executed(self):
        if not os.path.exists(self.log):
            return []
        import json
        with open(self.log, encoding="utf-8") as fh:
            return [json.loads(line)["payload"]["argv"] for line in fh if '"execute"' in line]

    def stages(self):
        return [r["stage"] for r in self.stub.requests]

    def test_action_is_run_like_do(self):
        rc, out, err = nlsh(["wifi'yi", "kapat"], self.env)
        self.assertEqual(rc, 0, err)
        self.assertEqual(out, "")
        self.assertIn("Wi-Fi kapatıldı.", err)
        self.assertEqual(self.executed(), [["nmcli", "radio", "wifi", "off"]])
        self.assertEqual(self.stages(), ["act"])                 # no shell suggestion asked for

    def test_confirm_action_asks_first(self):
        rc, _out, err = nlsh(["kapat", "bilgisayarı"], self.env)       # stdin: EOF = no
        self.assertEqual(rc, 3, err)
        self.assertIn("Onaylıyor musunuz? [e/H]", err)
        self.assertEqual(self.executed(), [])
        proc = subprocess.run([sys.executable, BIN, "kapat", "bilgisayarı"], env=dict(self.env, NLSH_LANG="en"),
                              input="y\n", capture_output=True, text=True, encoding="utf-8", timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Do you confirm? [y/N]", proc.stderr)
        self.assertEqual(self.executed(), [["systemctl", "poweroff"]])

    def test_none_and_rejected_fall_through_to_the_command(self):
        rc, out, err = nlsh(["disk", "doluluğu"], self.env)              # act: stub default "none"
        self.assertEqual((rc, out.strip()), (0, "df -h"), err)
        rc, out, err = nlsh(["diski", "uydur"], self.env)               # act: unknown action -> rejected
        self.assertEqual((rc, out.strip()), (0, "df -h"), err)
        self.assertNotIn("Bunu yapamam", err)
        self.assertEqual(self.stages(), ["act", "gen", "act", "gen"])
        self.assertEqual(self.executed(), [])

    def test_switch_off_and_explicit_suggest_never_ask_for_an_action(self):
        rc, out, _err = nlsh(["wifi'yi", "kapat"], dict(self.env, NLSH_AUTO_ACTION="false"))
        self.assertEqual((rc, out.strip()), (0, "df -h"))
        rc, out, _err = nlsh(["suggest", "--", "wifi'yi", "kapat"], self.env)
        self.assertEqual((rc, out.strip()), (0, "df -h"))
        self.assertEqual(self.stages(), ["gen", "gen"])
        self.assertEqual(self.executed(), [])

    def test_timing_includes_the_action_selection(self):
        rc, _out, err = nlsh(["disk", "doluluğu"], dict(self.env, NLSH_SHOW_TIMING="1", NLSH_LANG="en"))
        self.assertEqual(rc, 0, err)
        self.assertRegex(err, r"time: action selection \d+\.\d\d s · .*total")

    def test_english_aliases(self):
        rc, _out, err = nlsh(["do", "--dry-run", "wifi kapat"], dict(self.env, NLSH_LANG="en"))
        self.assertEqual(rc, 0, err)
        self.assertIn("What would run (dry run, nothing was done):", err)
        self.assertIn("Wi-Fi will be turned off.", err)
        rc, _out, err = nlsh(["yap", "--dry-run", "wifi kapat"], self.env)
        self.assertIn("Çalıştırılacaklar (deneme, hiçbir şey yapılmadı):", err)
        self.assertEqual(self.executed(), [])


V050_RULES = [
    {"stage": "act", "match": "memory", "reply": {"action": "system_info", "params": {"topic": "memory"}}},
    {"stage": "act", "match": "brightness", "reply": {"action": "brightness_set", "params": {"level": 70}}},
    {"stage": "gen", "match": "", "reply": {"command": "free -h", "note": "Shows the memory use."}},
]
POWER_SET = ["gdbus", "call", "--session", "--dest", "org.gnome.SettingsDaemon.Power", "--object-path",
             "/org/gnome/SettingsDaemon/Power", "--method", "org.freedesktop.DBus.Properties.Set",
             "org.gnome.SettingsDaemon.Power.Screen", "Brightness"]


class V050CliTest(unittest.TestCase):
    """0.5.0 on the command line: read-only answers, undo, history, the action list,
    reminder-fire. Actions are recorded (NLSH_TEST_RUNNER_LOG), never executed; the
    journal lives in the isolated XDG_STATE_HOME."""

    def setUp(self):
        self.stub = StubServer(V050_RULES)
        self.stub.__enter__()
        self.addCleanup(self.stub.__exit__, None, None, None)
        self.log = os.path.join(tempfile.mkdtemp(), "runner.log")
        self.env = isolated_env(NLSH_ENDPOINT=self.stub.url, NLSH_PIPELINE="single", NLSH_TEST_RUNNER_LOG=self.log,
                                NLSH_LANG="en")

    executed = AutoRoutingTest.executed
    stages = AutoRoutingTest.stages

    @linux_only("expects the Linux system_info mechanism text; the Windows one is in tests/test_windows_backend.py")
    def test_info_answer_goes_to_stdout(self):
        rc, out, err = nlsh(["how", "much", "memory", "is", "in", "use"], self.env)
        self.assertEqual(rc, 0, err)
        self.assertRegex(out, r"^Memory: \d+\.\d GiB of \d+\.\d GiB in use \(\d+%\), \d+\.\d GiB available\.")
        self.assertEqual(out.count("\n"), 1)
        self.assertNotIn("Looking up", out + err)               # no preview line for a read-only answer
        self.assertNotIn("Memory:", err)
        self.assertNotIn("free -h", out)
        self.assertEqual(self.stages(), ["act"])                 # answered; no shell command asked for
        self.assertEqual(self.executed(), [])
        # What shell/nlsh.bash runs for `ai <sentence>`: the answer is printed, never put on the prompt.
        pending = os.path.join(tempfile.mkdtemp(), "pending.1")
        rc, out, err = nlsh(["suggest", "--auto", "--pending", pending, "--", "how much memory is in use"], self.env)
        self.assertEqual(rc, 0, err)
        self.assertTrue(out.startswith("Memory: "), out)
        self.assertFalse(os.path.exists(pending))
        rc, out, err = nlsh(["do", "--dry-run", "how much memory is in use"], self.env)
        self.assertEqual(rc, 0, err)
        self.assertIn("System information: Looking up: memory use.", err)
        self.assertTrue(out.startswith("(read-only) read-only: os.statvfs"), out)

    def test_undo_and_history_with_an_empty_journal(self):
        rc, out, err = nlsh(["undo"], self.env)
        self.assertEqual((rc, out), (3, ""), err)
        self.assertIn("Nothing to undo.", err)
        rc, out, err = nlsh(["undo"], dict(self.env, NLSH_LANG="tr"))
        self.assertEqual(rc, 3, err)
        self.assertIn("Geri alınacak bir şey yok.", err)
        rc, out, err = nlsh(["history"], self.env)
        self.assertEqual((rc, out), (0, ""), err)
        self.assertIn("No actions yet.", err)
        rc, out, err = nlsh(["undo", "--dry-run", "extra"], self.env)   # (`ai undo extra` is a sentence)
        self.assertEqual(rc, 1, err)
        self.assertIn("unexpected argument: extra", err)
        self.assertEqual(self.stub.requests, [])                 # none of these asked the model

    @linux_only("uses the GNOME brightness action through the recording runner; Windows undo/history is in "
                "tests/test_windows_backend.py")
    def test_history_and_undo_after_an_action(self):
        rc, _out, err = nlsh(["do", "set the brightness to 70"], self.env)
        self.assertEqual(rc, 0, err)
        self.assertIn("The screen brightness was set to 70%.", err)
        self.assertEqual(self.executed(), [POWER_SET + ["<int32 70>"]])
        rc, out, err = nlsh(["history"], self.env)
        self.assertEqual(rc, 0, err)
        (line,) = out.splitlines()
        self.assertRegex(line, r"^\d\d:\d\d  The screen brightness was set to 70%\.  \[ai undo reverts this\]$")
        rc, out, err = nlsh(["undo", "--dry-run"], self.env)
        self.assertEqual(rc, 0, err)
        self.assertIn("'<int32 50>'", out)                       # the brightness read before the change
        self.assertEqual(len(self.executed()), 1)
        rc, out, err = nlsh(["undo"], self.env)
        self.assertEqual(rc, 0, err)
        self.assertRegex(err, r"Undo: This will undo: The screen brightness was set to 70%\. \(\d\d:\d\d\)\.")
        self.assertIn("Undone: The screen brightness was set to 70%.", err)
        self.assertEqual(self.executed(), [POWER_SET + ["<int32 70>"], POWER_SET + ["<int32 50>"]])
        rc, out, err = nlsh(["history"], self.env)
        self.assertIn("[undone]", out)
        self.assertNotIn("[ai undo reverts this]", out)
        rc, out, err = nlsh(["undo"], self.env)
        self.assertEqual(rc, 3, err)
        self.assertIn("Nothing to undo.", err)
        self.assertEqual(len(self.executed()), 2)
        rc, out, err = nlsh(["history", "--json"], self.env)
        data = json.loads(out)
        self.assertTrue(data["enabled"])
        (entry,) = data["entries"]
        self.assertEqual(entry["text"], "set the brightness to 70")
        self.assertTrue(entry["undone"])
        self.assertEqual([(s["action"], s["reversible"]) for s in entry["steps"]], [("brightness_set", True)])
        rc, out, err = nlsh(["history"], dict(self.env, NLSH_LANG="tr"))
        self.assertIn("[geri alındı]", out)
        rc, out, err = nlsh(["history"], dict(self.env, NLSH_HISTORY="false"))
        self.assertIn("The action history is off (history = false).", err)

    def actions_listing(self, env):
        rc, out, err = nlsh(["actions"], env)
        self.assertEqual(rc, 0, err)
        lines = {line.split()[0]: line for line in out.splitlines() if line.strip() and not line.startswith(" ")}
        return lines, err

    def test_actions_show_marks_and_the_user_defined_file(self):
        plugins = os.path.join(os.path.dirname(self.env["NLSH_CONFIG"]), "actions.d")
        os.makedirs(plugins)
        os.chmod(plugins, 0o700)
        path = os.path.join(plugins, "text-size.toml")
        shutil.copyfile(os.path.join(ROOT, "examples", "actions.d", "text-size.toml"), path)
        os.chmod(path, 0o600)
        env = dict(self.env, NLSH_SYSTEM_CONFIG=os.path.join(tempfile.mkdtemp(), "system", "missing.toml"))
        lines, err = self.actions_listing(env)
        self.assertIn("[can be undone]", lines["theme_set"])
        self.assertIn("[read-only]", lines["system_info"])
        self.assertIn("[confirm]", lines["files_move"])
        self.assertIn("can be undone", lines["files_move"])
        self.assertNotIn("[", lines["screen_lock"])
        self.assertIn(f"[user-defined: {path}]", lines["text_size"])
        self.assertIn("Text size", lines["text_size"])
        self.assertNotIn("skipped", err)
        lines, err = self.actions_listing(dict(env, NLSH_LANG="tr"))
        self.assertIn("[geri alınabilir]", lines["theme_set"])
        self.assertIn("[yalnızca okur]", lines["system_info"])
        self.assertIn(f"[kullanıcı tanımlı: {path}]", lines["text_size"])
        self.assertIn("Yazı boyutu", lines["text_size"])
        rc, out, err = nlsh(["actions", "--json"], env)
        entry = next(a for a in json.loads(out) if a["id"] == "text_size")
        self.assertEqual((entry["source"], entry["reversible"], entry["kind"]), (path, False, "change"))

    def test_reminder_fire_is_a_subcommand(self):
        from nlsh.cli import is_subcommand
        for argv in (["reminder-fire", "--id", "bad"], ["undo"], ["undo", "--dry-run"], ["history"],
                     ["history", "--json"]):
            self.assertTrue(is_subcommand(argv), argv)
        self.assertFalse(is_subcommand(["history", "of", "my", "bash", "commands"]))
        for rid in ("bad", "0123456789ab", "../../etc/passwd"):
            rc, out, err = nlsh(["reminder-fire", "--id", rid], self.env)
            self.assertEqual((rc, out), (1, ""), err)
            self.assertNotIn("Traceback", err)
        rc, out, err = nlsh(["reminder-fire"], self.env)
        self.assertEqual(rc, 1, err)
        self.assertEqual(self.stub.requests, [])                 # never treated as a sentence

    def test_help_mentions_undo_and_history(self):
        for lang in ("en", "tr"):
            rc, out, _err = nlsh(["help"], dict(self.env, NLSH_LANG=lang))
            self.assertEqual(rc, 0)
            self.assertIn("ai undo", out, lang)
            self.assertIn("ai history", out, lang)


class PowerShellCliTest(unittest.TestCase):
    """The helper's side of shell/nlsh.ps1 (0.7.0): shell-env --shell powershell and the
    flags that bring a command to the PowerShell prompt. The console functions are always
    mocked: a child process started here would share the developer's own console, and a
    key queued there would land in their terminal."""

    PS_FILE = os.path.join(ROOT, "shell", "nlsh.ps1")

    def ps_text(self):
        with open(self.PS_FILE, "rb") as fh:
            data = fh.read()
        data.decode("ascii")          # Windows PowerShell reads a file without a BOM in the ANSI code page
        return data.decode("ascii")

    def test_shell_env_json(self):
        from nlsh.cli import PS_MESSAGES
        rc, out, _err = nlsh(["shell-env", "--shell", "powershell"],
                             isolated_env(NLSH_LANG="en", NLSH_POWERSHELL_HOTKEY="Ctrl+Alt+j, F12", NLSH_PREFILL="read"))
        self.assertEqual(rc, 0)
        self.assertEqual(len(out.strip().splitlines()), 1)
        out.encode("ascii")
        data = json.loads(out)
        self.assertEqual(data["hotkey"], ["Ctrl+Alt+j", "F12"])
        self.assertEqual((data["prefill"], data["lang"], data["why"], data["chord"]), ("read", "en", "why", "Ctrl+Shift+F24"))
        self.assertTrue(data["auto_explain"] and data["failure_hint"])
        self.assertEqual(set(data["messages"]), set(PS_MESSAGES))
        self.assertTrue({"y", "yes", "e", "evet"} <= set(data["yes"]))
        rc, out, _err = nlsh(["shell-env", "--shell", "powershell"], isolated_env())
        data = json.loads(out)
        self.assertEqual(data["hotkey"], ["Alt+Enter", "Ctrl+Alt+Enter"])
        self.assertEqual(data["why"], "neden")
        self.assertEqual(data["messages"]["hint_error"], "komut bir hata bildirdi. Açıklama için: %s")

    def test_powershell_profile_uses_the_cli_word_lists(self):
        """nlsh.ps1's `ai`/`nlsh` decide subcommand-or-sentence with is_subcommand()'s word
        lists, which they get from shell-env (no copy in the script that could drift)."""
        import re
        from nlsh.cli import (ALWAYS_SUBCOMMAND, PS_MESSAGES, SHORTCUT_WORDS, VOICE_OP_WORDS, VOICE_WORDS,
                              conditional_words)
        rc, out, _err = nlsh(["shell-env", "--shell", "powershell"], isolated_env())
        words = json.loads(out)["words"]
        self.assertEqual(set(words["always"]), ALWAYS_SUBCOMMAND)
        self.assertEqual(set(words["conditional"]), conditional_words())
        self.assertEqual(set(words["shortcut_ops"]), SHORTCUT_WORDS)
        self.assertEqual(set(words["voice"]), VOICE_WORDS)
        self.assertEqual(set(words["voice_ops"]), VOICE_OP_WORDS)
        text = self.ps_text()
        body = re.search(r"^function global:__nlsh_entry\(.*?\n(.*?)^\}", text, re.M | re.S).group(1)
        for key in words:
            self.assertIn(f"$w.{key} -ccontains", body)
        for word in ("'do'", "'yap'", "'explain'", "'doctor'", "'dinle'", "'kur'"):   # no copy of a list
            self.assertNotIn(word, body)
        self.assertIn("$first -ceq 'shortcut' -and $w.shortcut_ops", body)          # (as in nlsh.bash)
        self.assertIn("shortcut", conditional_words())
        self.assertRegex(text, r"(?m)^        function global:ai \{ .*__nlsh_entry 'ai' \$args \$MyInvocation \}$")
        self.assertRegex(text, r"(?m)^        function global:nlsh \{ .*__nlsh_entry 'nlsh' \$args \$MyInvocation \}$")
        # every message the script uses comes from PS_MESSAGES
        used = set(re.findall(r"\$(?:s\.)?m\.([a-z_]+)", text))
        self.assertTrue(used)
        self.assertEqual(used - set(PS_MESSAGES), set())

    def run_suggest(self, args, command="Get-ChildItem | Select-Object -First 5"):
        """cmd_suggest in this process, with the console functions mocked."""
        from unittest import mock
        from nlsh import cli, console, i18n
        rules = [{"stage": "gen", "match": "", "reply": {"command": command, "note": ""}}]
        calls = {"inject": 0, "typed": []}
        old_lang = i18n._default
        self.addCleanup(setattr, i18n, "_default", old_lang)
        with StubServer(rules) as stub, \
                mock.patch.dict(os.environ, isolated_env(NLSH_ENDPOINT=stub.url, NLSH_PIPELINE="single",
                                                         NLSH_REQUEST="list files"), clear=True), \
                mock.patch.object(console, "inject_prefill_key", lambda: calls.__setitem__("inject", calls["inject"] + 1)), \
                mock.patch.object(console, "type_text", lambda text: calls["typed"].append(text) or self.typed_ok), \
                mock.patch.object(cli, "_flush_typeahead", lambda: None), \
                mock.patch("sys.stderr", new=__import__("io").StringIO()):
            rc = cli.main(["suggest", "--shell", "powershell", "--text-env", "NLSH_REQUEST"] + args)
        return rc, calls

    def test_inject_flags(self):
        pending = os.path.join(tempfile.mkdtemp(), "pending.1")
        self.typed_ok = True
        rc, calls = self.run_suggest(["--pending", pending, "--inject"])
        self.assertEqual((rc, calls["inject"], calls["typed"]), (0, 1, []))
        with open(pending, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "Get-ChildItem | Select-Object -First 5\n")
        os.unlink(pending)
        # Without PSReadLine: the command is typed into the console's own line editor...
        rc, calls = self.run_suggest(["--pending", pending, "--inject-text"], command="Write-Output 'büyük'")
        self.assertEqual((rc, calls["inject"], calls["typed"]), (0, 0, ["Write-Output 'büyük'"]))
        self.assertFalse(os.path.exists(pending))
        # ...or, when that is not possible, left in the pending file for the script to offer.
        self.typed_ok = False
        rc, calls = self.run_suggest(["--pending", pending, "--inject-text"])
        self.assertEqual(rc, 0)
        self.assertTrue(os.path.exists(pending))

    def test_voice_forwards_the_prefill_flags(self):
        from types import SimpleNamespace
        from unittest import mock
        from nlsh import audio, cli, i18n, stt
        old_lang = i18n._default
        self.addCleanup(setattr, i18n, "_default", old_lang)
        engine = SimpleNamespace(transcribe=lambda pcm, lang, fallback=None: SimpleNamespace(
            text="list the files", language="en", seconds=0.4))
        seen = []
        with mock.patch.dict(os.environ, isolated_env(), clear=True), \
                mock.patch.object(stt, "from_config", lambda cfg: engine), \
                mock.patch.object(audio, "read_wav", lambda path: b"\0\1" * 100), \
                mock.patch.object(audio, "has_speech", lambda pcm: True), \
                mock.patch.object(cli, "_flush_typeahead", lambda: None), \
                mock.patch.object(cli, "cmd_suggest", lambda argv: seen.append(argv) or 0), \
                mock.patch("sys.stderr", new=__import__("io").StringIO()):
            for flag in ("--inject", "--inject-text"):
                self.assertEqual(cli.cmd_voice(["--file", "x.wav", "--pending", "P", flag]), 0)
            self.assertEqual(cli.cmd_voice(["--file", "x.wav", "--inject"]), 0)       # no pending file: printed
        self.assertEqual(seen, [["--print", "--auto", "--pending", "P", "--inject", "--", "list the files"],
                                ["--print", "--auto", "--pending", "P", "--inject-text", "--", "list the files"],
                                ["--print", "--auto", "--", "list the files"]])


if __name__ == "__main__":
    unittest.main()
