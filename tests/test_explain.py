import unittest

from nlsh.client import make_client
from nlsh.explain import explain, output_from_pane, status_note, tail_text
from tests.helpers import make_config
from tests.stub_server import StubServer


class ExplainTest(unittest.TestCase):
    def test_explain_uses_error_output(self):
        rules = [{"stage": "explain", "match": "No such file",
                  "reply": {"cause": "Dosya yok.", "fix": "Yolu kontrol edin.", "command": "ls /tmp"}}]
        with StubServer(rules) as stub:
            cfg = make_config(endpoint=stub.url)
            result = explain("cat /yok", 1, "cat: /yok: No such file or directory\n", cfg, make_client(cfg))
            prompt = stub.requests[0]["body"]["messages"][-1]["content"]
        self.assertEqual(result["cause"], "Dosya yok.")
        self.assertEqual(result["fix"], "Yolu kontrol edin.")
        self.assertEqual(result["command"], "ls /tmp")
        self.assertIn("Command: cat /yok", prompt)
        self.assertIn("Exit status: 1", prompt)
        self.assertIn("No such file or directory", prompt)

    def test_same_command_is_not_suggested_back(self):
        rules = [{"stage": "explain", "match": "", "reply": {"cause": "x", "fix": "y", "command": "cat /yok"}}]
        with StubServer(rules) as stub:
            cfg = make_config(endpoint=stub.url)
            result = explain("cat /yok", 1, "", cfg, make_client(cfg))
            self.assertIn("(not available)", stub.requests[0]["body"]["messages"][-1]["content"])
        self.assertEqual(result["command"], "")

    def test_tail_text(self):
        self.assertEqual(tail_text("\x1b[31mred\x1b[0m\r\n"), "red")
        self.assertEqual(tail_text("progress 10%\rprogress 100%\ndone"), "progress 100%\ndone")
        long = "\n".join(f"line {i}" for i in range(2000))
        out = tail_text(long, 100)
        self.assertLessEqual(len(out), 100)
        self.assertTrue(out.endswith("line 1999"))
        self.assertTrue(out.startswith("line "))

    def test_output_from_pane(self):
        pane = "\n".join([
            "user@pc:~$ echo ok",
            "ok",
            "user@pc:~$ ls /yok",
            "ls: cannot access '/yok': No such file or directory",
            "nlsh: komut çıkış kodu 2 ile döndü. Açıklama için: neden",
            "user@pc:~$ neden",
            "", "",
        ])
        self.assertEqual(output_from_pane(pane, "ls /yok"),
                         "ls: cannot access '/yok': No such file or directory")

    def test_output_from_pane_after_why(self):
        pane = ("u$ ls /yok\nls: cannot access '/yok': No such file or directory\n"
                "nlsh: the command returned exit code 2. To explain it: why\nu$ why\n")
        self.assertEqual(output_from_pane(pane, "ls /yok"), "ls: cannot access '/yok': No such file or directory")

    def test_output_from_pane_prefers_prompt_line(self):
        pane = "u$ frobx a b\nbash: frobx: command not found\nu$ neden\n"
        self.assertEqual(output_from_pane(pane, "frobx a b"), "bash: frobx: command not found")


class StatusNoteTest(unittest.TestCase):
    """0.5.0: a fact about the exit status for the model (nlsh/explain.py status_note)."""

    def test_status_1_of_search_programs_is_an_answer(self):
        note = status_note("lsof -i :8080", 1, "")
        self.assertIn("lsof returns 1", note)
        self.assertIn("nothing is using it", note)
        self.assertIn("lsof itself is installed and ran", note)
        self.assertIn("grep returns 1", status_note("ps aux | grep -q x", 1, ""))          # the last program
        self.assertIn("grep returns 1", status_note("grep -r TODO src", "1", "\n  \n"))   # blank output
        self.assertIn("pgrep returns 1", status_note("pgrep firefox", 1))
        self.assertIn("lsof returns 1", status_note("sudo lsof -i :80", 1, ""))           # wrapper skipped
        self.assertIn("lsof returns 1", status_note("/usr/bin/lsof -i :80", 1, ""))       # by path
        self.assertIn("lsof returns 1", status_note("sudo -u root timeout 5 lsof -i :80", 1, ""))

    def test_diff_keeps_its_note_with_output(self):
        note = status_note("diff a.txt b.txt", 1, "1c1\n< a\n---\n> b\n")
        self.assertIn("diff returns 1 when the files differ", note)
        self.assertIn("cmp returns 1", status_note("cmp a b", 1, "a b differ: byte 1, line 1"))

    def test_status_1_with_output_is_left_to_the_model(self):
        self.assertEqual(status_note("grep foo notes.txt", 1, "grep: notes.txt: No such file or directory"), "")
        self.assertEqual(status_note("lsof -i :80", 1, "lsof: WARNING: can't stat() fuse"), "")

    def test_shell_statuses(self):
        note = status_note("frobx a b", 127, "")
        self.assertIn("127", note)
        self.assertIn("did not find the command", note)
        self.assertIn("not installed, or mistyped", note)
        note = status_note("./run.sh", 126, "bash: ./run.sh: Permission denied")
        self.assertIn("126", note)
        self.assertIn("cannot be run", note)

    def test_signals(self):
        note = status_note("sleep 100", 130, "")
        self.assertIn("signal 2", note)
        self.assertIn("SIGINT", note)
        self.assertIn("Ctrl-C", note)
        note = status_note("python3 big.py", 137, "Killed")
        self.assertIn("signal 9", note)
        self.assertIn("SIGKILL", note)
        self.assertIn("out-of-memory", note)
        self.assertIn("SIGTERM", status_note("x", 143))
        self.assertEqual(status_note("x", 200), "")                  # 200 - 128 is no signal listed

    def test_systemctl(self):
        note = status_note("systemctl is-active nginx", 3, "inactive")
        self.assertIn("systemctl is-active returns 3", note)
        self.assertIn("not running (inactive) or unknown", note)
        self.assertIn("systemctl itself works", note)
        self.assertIn("not enabled", status_note("systemctl is-enabled cups", 1, "disabled"))
        self.assertIn("systemctl status returns 3", status_note("sudo systemctl status nginx", 3, "inactive (dead)"))
        self.assertEqual(status_note("systemctl restart nginx", 1, "Failed to restart"), "")

    def test_no_note(self):
        for status in ("?", "", "abc", None, "1.5"):
            self.assertEqual(status_note("lsof -i :8080", status, ""), "", repr(status))
        self.assertEqual(status_note("ls /yok", 2, ""), "")
        self.assertEqual(status_note("grep x y", 2, ""), "")         # 2 is grep's real error
        self.assertEqual(status_note("make", 1, ""), "")
        self.assertEqual(status_note("", 1, ""), "")

    def test_note_and_rule_reach_the_model(self):
        with StubServer() as stub:
            cfg = make_config(endpoint=stub.url)
            explain("lsof -i :8080", 1, "", cfg, make_client(cfg))
            explain("cat /yok", 1, "cat: /yok: No such file or directory\n", cfg, make_client(cfg))
            explain("frobx", 127, "", cfg, make_client(cfg))
            with_note, without_note, missing = (r["body"]["messages"] for r in stub.requests)
        user = with_note[-1]["content"]
        self.assertIn("Note: Exit status 1: lsof returns 1 when no open file or port matched", user)
        self.assertLess(user.index("Exit status: 1"), user.index("Note: "))
        self.assertLess(user.index("Note: "), user.index("Output: (not available)"))
        self.assertNotIn("Note:", without_note[-1]["content"])
        self.assertIn("Note: Exit status 127: the shell did not find the command", missing[-1]["content"])
        system = with_note[0]["content"]
        self.assertIn('Say that a program is not installed only when the exit status is 127 or the output says '
                      '"command not found".', system)
        self.assertIn("127: command not found", system)
        self.assertIn("grep, lsof, pgrep, diff, test", system)
        self.assertIn("IN TURKISH", system)


if __name__ == "__main__":
    unittest.main()
