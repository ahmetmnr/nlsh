import os
import shutil
import tempfile
import unittest

from nlsh.client import make_client
from nlsh.safety import DANGER
from nlsh.suggest import clean_command, parse_generation, suggest
from tests.helpers import make_config
from tests.stub_server import StubServer

HAVE_LS = shutil.which("ls") is not None


def run(rules, **cfg_overrides):
    stub = StubServer(rules)
    stub.__enter__()
    try:
        cfg = make_config(endpoint=stub.url, **cfg_overrides)
        result = suggest("en büyük 5 dosyayı göster", cfg, make_client(cfg), cwd=tempfile.gettempdir())
        return result, stub.requests
    finally:
        stub.__exit__(None, None, None)


@unittest.skipUnless(HAVE_LS, "POSIX araçları gerekli")
class PipelineTest(unittest.TestCase):
    def test_two_call_grounds_and_generates(self):
        rules = [
            {"stage": "plan", "match": "", "reply": {"commands": ["ls", "nlsh-no-such-cmd"],
                                                    "keywords": ["sort by size"]}},
            {"stage": "gen", "match": "", "reply": {"command": "ls -lS | head -5", "note": "boyuta göre"}},
        ]
        sug, reqs = run(rules)
        self.assertEqual(sug.command, "ls -lS | head -5")
        self.assertEqual(sug.note, "boyuta göre")
        self.assertEqual([r["stage"] for r in reqs], ["plan", "gen"])
        self.assertEqual(sug.calls, 2)
        self.assertIn("ls", sug.candidates)
        self.assertEqual(sug.not_installed, ["nlsh-no-such-cmd"])
        gen_prompt = reqs[1]["body"]["messages"][-1]["content"]
        self.assertIn("Request: en büyük 5 dosyayı göster", gen_prompt)
        self.assertRegex(gen_prompt, r"Not installed on this machine.*: nlsh-no-such-cmd")
        if shutil.which("man") and os.path.exists("/usr/share/man/man1"):
            self.assertIn("## ls", gen_prompt)
        for key in ("plan", "man", "generate", "total"):
            self.assertIn(key, sug.timings)
        self.assertEqual(sug.warnings, [])

    def test_single_call(self):
        rules = [{"stage": "gen", "match": "", "reply": {"command": "ls -lS", "note": "x"}}]
        sug, reqs = run(rules, pipeline="single")
        self.assertEqual(sug.command, "ls -lS")
        self.assertEqual([r["stage"] for r in reqs], ["gen"])
        self.assertNotIn("Reference", reqs[0]["body"]["messages"][-1]["content"])
        self.assertNotIn("plan", sug.timings)

    def test_missing_command_triggers_one_retry(self):
        rules = [
            {"stage": "gen", "match": "", "reply": {"command": "nlsh-fakecmd --big", "note": "a"}},
            {"stage": "retry", "match": "nlsh-fakecmd", "reply": {"command": "ls -lS", "note": "b"}},
        ]
        sug, reqs = run(rules, pipeline="single")
        self.assertEqual([r["stage"] for r in reqs], ["gen", "retry"])
        self.assertIn("nlsh-fakecmd", reqs[1]["body"]["messages"][-1]["content"])
        self.assertTrue(sug.retried)
        self.assertEqual(sug.command, "ls -lS")
        self.assertEqual(sug.first_command, "nlsh-fakecmd --big")
        self.assertEqual(sug.missing, [])

    def test_retry_that_still_fails_keeps_command_with_warning(self):
        rules = [
            {"stage": "gen", "match": "", "reply": {"command": "nlsh-fakecmd x", "note": "a"}},
            {"stage": "retry", "match": "", "reply": {"command": "", "note": "yapılamaz"}},
        ]
        sug, reqs = run(rules, pipeline="single")
        self.assertEqual(len(reqs), 2)  # exactly one retry
        self.assertEqual(sug.command, "nlsh-fakecmd x")
        self.assertEqual(sug.missing, ["nlsh-fakecmd"])
        self.assertTrue(any("kurulu değil" in m for _, m in sug.warnings))

    def test_syntax_error_triggers_retry(self):
        rules = [
            {"stage": "gen", "match": "", "reply": {"command": "ls | ", "note": "a"}},
            {"stage": "retry", "match": "", "reply": {"command": "ls", "note": "b"}},
        ]
        sug, reqs = run(rules, pipeline="single")
        self.assertIn("syntax", reqs[1]["body"]["messages"][-1]["content"])
        self.assertEqual(sug.command, "ls")

    def test_refusal(self):
        rules = [{"stage": "gen", "match": "", "reply": {"command": "", "note": "Bu bir komut değil."}}]
        sug, reqs = run(rules)
        self.assertEqual(sug.command, "")
        self.assertEqual(sug.note, "Bu bir komut değil.")
        self.assertEqual(len(reqs), 2)

    def test_risky_command_warns(self):
        rules = [{"stage": "gen", "match": "", "reply": {"command": "rm -rf ./build", "note": "siler"}}]
        sug, _ = run(rules, pipeline="single")
        self.assertEqual(sug.command, "rm -rf ./build")
        self.assertEqual(sug.warnings[0][0], DANGER)

    def test_garbage_plan_is_tolerated(self):
        rules = [
            {"stage": "plan", "match": "", "reply": "I think you need ls"},
            {"stage": "gen", "match": "", "reply": {"command": "ls", "note": ""}},
        ]
        sug, _ = run(rules)
        self.assertEqual(sug.command, "ls")
        self.assertEqual(sug.candidates, [])


class CleanTest(unittest.TestCase):
    def test_clean_command(self):
        self.assertEqual(clean_command("```bash\nls -la\n```"), "ls -la")
        self.assertEqual(clean_command("$ ls -la"), "ls -la")
        self.assertEqual(clean_command("`df -h`"), "df -h")
        self.assertEqual(clean_command("cd /tmp\nls"), "cd /tmp && ls")
        self.assertEqual(clean_command("ls \\\n  -la"), "ls  -la")
        self.assertEqual(clean_command(["cd x", "ls"]), "cd x && ls")
        self.assertEqual(clean_command("# comment only"), "")
        self.assertEqual(clean_command(None), "")
        self.assertEqual(clean_command("ls;"), "ls")
        self.assertEqual(clean_command("find . -exec grep -l x {} \\;"), "find . -exec grep -l x {} \\;")
        self.assertEqual(clean_command("find . -exec grep -l x {} \\ ;"), "find . -exec grep -l x {} \\;")

    def test_parse_generation(self):
        self.assertEqual(parse_generation('{"command": "ls", "note": "  a  b "}'), ("ls", "a b"))
        self.assertEqual(parse_generation('{"command": "", "reason": "olmaz"}'), ("", "olmaz"))
        self.assertEqual(parse_generation("ls -la"), ("ls -la", ""))


if __name__ == "__main__":
    unittest.main()
