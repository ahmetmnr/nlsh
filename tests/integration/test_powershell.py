"""PowerShell-level integration test (Windows): drives a real interactive Windows
PowerShell on a private pseudo console (tests/conpty.py, ConPTY), with shell/nlsh.ps1
dot-sourced from a temporary profile and the stub model server. No real model is needed.

Nothing here touches the user's real setup: PowerShell runs with -NoProfile (the
temporary profile is dot-sourced by -Command), PSReadLine saves no history, nlsh's
settings, cache, state and runtime files are in temporary folders, desktop actions are
only recorded (NLSH_TEST_RUNNER_LOG), and keys reach only the pseudo console.

Run:  py -3 -m unittest tests.integration.test_powershell -v
"""

import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest

from tests import conpty
from tests.helpers import ROOT, free_port, isolated_env
from tests.stub_server import StubServer

PS_FILE = os.path.join(ROOT, "shell", "nlsh.ps1")
PROMPT = "NLSH-PS>"
POWERSHELL = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0",
                          "powershell.exe")

BIG5 = "Get-ChildItem | Sort-Object Length -Descending | Select-Object -First 5"
RULES = [
    {"stage": "gen", "match": "en büyük 5 dosyayı göster", "reply": {"command": BIG5, "note": "boyuta göre sıralar"}},
    {"stage": "gen", "match": "Firefox'u kapat", "reply": {"command": "Write-Output firefox-closed", "note": ""}},
    {"stage": "gen", "match": "işaret dosyası oluştur yavaşça",
     "reply": {"command": "New-Item -ItemType File -Path MARKER | Out-Null", "note": ""}, "delay": 2},
    {"stage": "gen", "match": "işaret dosyası oluştur",
     "reply": {"command": "New-Item -ItemType File -Path MARKER | Out-Null", "note": ""}},
    {"stage": "gen", "match": "olmayan dosyayı göster", "reply": {"command": r"Get-Item C:\nonexistent-nlsh-ps", "note": ""}},
    {"stage": "gen", "match": "değişken ayarla", "reply": {"command": "$NLSH_T = 42", "note": ""}},
    {"stage": "gen", "match": "çıkış kodu üç olsun", "reply": {"command": "cmd /c exit 3", "note": ""}},
    {"stage": "gen", "match": "türkçe dizin oluştur",
     "reply": {"command": "New-Item -ItemType Directory -Path Masaüstü-ğş | Out-Null", "note": ""}},
    {"stage": "gen", "match": "bana bir şiir yaz", "reply": {"command": "", "note": "Bu bir komut değil."}},
    {"stage": "gen", "match": "uzun süren istek", "reply": {"command": "Write-Output slow", "note": ""}, "delay": 8},
    {"stage": "gen", "match": "big files over", "reply": {"command": "Get-ChildItem -File | Where-Object Length -gt 10MB",
                                                         "note": ""}},
    {"stage": "gen", "match": "show the biggest files", "reply": {"command": BIG5, "note": "sorts by size"}},
    {"stage": "explain", "match": "nonexistent-nlsh-ps",
     "reply": {"cause": "stub: dosya bulunamadı", "fix": "yolu kontrol edin", "command": ""}},
    {"stage": "explain", "match": "rerun-output", "reply": {"cause": "stub: çıktı görüldü", "fix": "", "command": ""}},
    {"stage": "explain", "match": "", "reply": {"cause": "stub: genel açıklama", "fix": "", "command": ""}},
    {"stage": "act", "match": "kapat bilgisayarı", "reply": {"action": "poweroff", "params": {}}},
    {"stage": "act", "match": "bellek ne kadar dolu", "reply": {"action": "system_info", "params": {"topic": "memory"}}},
]


def have_tools():
    return sys.platform == "win32" and conpty.supported() and os.path.isfile(POWERSHELL)


def ps_quote(text):
    return "'" + text.replace("'", "''") + "'"


class PSession:
    """One interactive Windows PowerShell on a pseudo console, nlsh.ps1 loaded by a
    temporary profile: `prelude` runs before it, `after` after it."""

    def __init__(self, tc, env, prelude="", after="", cols=160, rows=50):
        self.tc = tc
        self.dir = tempfile.mkdtemp(prefix="nlsh-ps-")
        self.work = os.path.join(self.dir, "work")
        os.makedirs(self.work)
        profile = os.path.join(self.dir, "profile.ps1")
        lines = [
            "$ErrorActionPreference = 'Continue'",
            # never the user's real PSReadLine history file (not even read: it is read at the first prompt)
            "if (Get-Module PSReadLine) { Set-PSReadLineOption -HistorySaveStyle SaveNothing "
            f"-HistorySavePath {ps_quote(os.path.join(self.dir, 'history.txt'))} }}",
            f"Set-Location -LiteralPath {ps_quote(self.work)}",
            "function global:prompt { 'NLSH-PS> ' }",
            prelude,
            "$global:__nlsh_test_sw = [Diagnostics.Stopwatch]::StartNew()",
            f". {ps_quote(PS_FILE)}",
            "$global:__nlsh_load_ms = $global:__nlsh_test_sw.Elapsed.TotalMilliseconds",
            after,
        ]
        with open(profile, "w", encoding="utf-8-sig") as fh:
            fh.write("\n".join(lines) + "\n")
        command = (f'"{POWERSHELL}" -NoLogo -NoProfile -NoExit -ExecutionPolicy Bypass '
                   f'-Command ". {ps_quote(profile)}"')
        self.pc = conpty.PseudoConsole(command, cols, rows, env=env, cwd=self.work)

    def close(self):
        self.pc.close()
        shutil.rmtree(self.dir, ignore_errors=True)

    # -- keys
    def type(self, text, enter=True):
        self.pc.send(text)
        if enter:
            time.sleep(0.05)
            self.pc.send("\r")

    def key(self, name, mods=0):
        self.pc.key(name, mods)

    # -- screen
    def screen(self):
        return self.pc.text()

    def lines(self):
        return self.pc.lines()

    def cursor_line(self):
        return self.pc.cursor_line()

    def prompt_line(self, cmd=""):
        return f"{PROMPT} {cmd}".rstrip()

    def wait(self, predicate, what, timeout=20):
        if not self.pc.wait(predicate, timeout):
            self.tc.fail(f"timeout: {what}\n--- screen ---\n{self.screen()}")

    def wait_text(self, pattern, timeout=20):
        rx = re.compile(pattern, re.M)
        self.wait(lambda: rx.search(self.screen()), f"/{pattern}/", timeout)

    def wait_prompt(self, cmd="", timeout=20):
        """Wait until the cursor's line is the prompt (optionally with cmd on it)."""
        want = self.prompt_line(cmd)
        self.wait(lambda: self.cursor_line() == want, f"cursor line = {want!r}", timeout)

    def run(self, command, timeout=20):
        """Type a command, wait for it to finish, return the output lines."""
        token = f"__done_{time.time_ns()}"
        self.wait_prompt()
        self.type(f"{command}; '{token}'")
        self.wait(lambda: token in self.lines(), command, timeout)
        out = self.lines()
        end = max(i for i, ln in enumerate(out) if ln == token)
        start = max(i for i, ln in enumerate(out[:end]) if ln.endswith(f"'{token}'"))
        self.wait_prompt()
        return out[start + 1:end]

    def clear(self):
        self.type("Clear-Host")
        self.wait(lambda: self.lines() == [PROMPT], "clear screen")


@unittest.skipUnless(have_tools(), "Windows with Windows PowerShell and a pseudo console (ConPTY, Windows 10 1809+)")
class PowerShellIntegrationTest(unittest.TestCase):

    @classmethod
    def setUpClass(cls):
        cls.base = tempfile.mkdtemp(prefix="nlsh-ps-class-")
        cls.log = os.path.join(cls.base, "requests.jsonl")
        cls.runner_log = os.path.join(cls.base, "runner.log")
        cls.stub = StubServer(RULES, log_path=cls.log).__enter__()
        cls.env = cls.make_env(cls.stub.url)

    @classmethod
    def make_env(cls, endpoint, **extra):
        env = isolated_env(NLSH_ENDPOINT=endpoint, NLSH_PIPELINE="single", NLSH_PYTHON=sys.executable,
                           XDG_RUNTIME_DIR=cls.base, NLSH_TEST_RUNNER_LOG=cls.runner_log,
                           NLSH_CACHE_DIR=os.path.join(cls.base, "cache"),
                           # PowerShell's own cache of module exports: not the user's file
                           PSModuleAnalysisCachePath=os.path.join(cls.base, "ModuleAnalysisCache"))
        for k in ("NO_COLOR", "NLSH_DISABLE", "NLSH_PREFILL", "LC_ALL", "LC_MESSAGES", "LANG"):
            env.pop(k, None)
        for k, v in extra.items():          # (Windows names are case-insensitive: one entry each)
            for old in [o for o in env if o.upper() == k.upper()]:
                del env[old]
            env[k] = v
        return env

    @classmethod
    def tearDownClass(cls):
        cls.stub.__exit__(None, None, None)
        shutil.rmtree(cls.base, ignore_errors=True)

    def session(self, env=None, **kw):
        ps = PSession(self, env or self.env, **kw)
        self.addCleanup(ps.close)
        ps.wait_prompt(timeout=40)
        return ps

    def requests(self):
        if not os.path.exists(self.log):
            return []
        with open(self.log, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh]

    def requests_for(self, needle, stage=None):
        return [r for r in self.requests() if needle in json.dumps(r, ensure_ascii=False)
                and (stage is None or r["stage"] == stage)]

    def executed(self):
        if not os.path.exists(self.runner_log):
            return []
        with open(self.runner_log, encoding="utf-8") as fh:
            return [line for line in fh if '"execute"' in line]

    # -- the bare sentence ---------------------------------------------------------------
    def test_sentence_becomes_a_command_on_the_prompt_and_enter_runs_it(self):
        ps = self.session()
        ps.type("en büyük 5 dosyayı göster")
        ps.wait_prompt(BIG5)
        lines = ps.lines()
        self.assertEqual(lines[-3:], [ps.prompt_line("en büyük 5 dosyayı göster"), "nlsh: boyuta göre sıralar",
                                      ps.prompt_line(BIG5)])
        # The cursor is right after the command.
        self.assertEqual(ps.pc.cursor()[0], len(ps.prompt_line(BIG5)))
        ps.type("")                                   # Enter runs the suggested command
        ps.wait_prompt()
        # PSReadLine's own history (Up arrow): the command, then the sentence before it.
        ps.key("up")
        ps.wait_prompt(BIG5)
        ps.key("up")
        ps.wait_prompt("en büyük 5 dosyayı göster")
        ps.key("escape")
        ps.wait_prompt()
        self.assertEqual(ps.run("$?"), ["True"])
        # PowerShell never saw the sentence: its history has the command only.
        self.assertEqual(ps.run(f"(Get-History).CommandLine -ceq {ps_quote(BIG5)}"), [BIG5])
        self.assertEqual(ps.run("(Get-History).CommandLine -like 'en b*'"), [])
        self.assertNotIn("CommandNotFoundException", ps.screen())

    def test_status_of_the_suggested_command_is_its_own(self):
        ps = self.session()
        ps.type("çıkış kodu üç olsun")
        ps.wait_prompt("cmd /c exit 3")
        ps.type("")
        ps.wait_text(r"^nlsh: komut çıkış kodu 3 ile döndü\. Açıklama için: neden$")
        ps.wait_prompt()
        self.assertEqual(ps.run("\"rc=$LASTEXITCODE\""), ["rc=3"])

    def test_non_ascii_command_and_top_level_variables(self):
        ps = self.session()
        ps.type("türkçe dizin oluştur")
        ps.wait_prompt("New-Item -ItemType Directory -Path Masaüstü-ğş | Out-Null")
        ps.type("")
        ps.wait_prompt()
        self.assertTrue(os.path.isdir(os.path.join(ps.work, "Masaüstü-ğş")))
        ps.type("değişken ayarla")
        ps.wait_prompt("$NLSH_T = 42")
        ps.type("")
        ps.wait_prompt()
        self.assertEqual(ps.run('"T=$NLSH_T"'), ["T=42"])

    def test_turkish_apostrophe_sentence(self):
        ps = self.session()
        ps.type("Firefox'u kapat")
        ps.wait_prompt("Write-Output firefox-closed")
        self.assertTrue(self.requests_for("Request: Firefox'u kapat", "gen"))
        self.assertNotIn(">>", ps.screen())          # no continuation prompt for the open quote
        ps.type("")
        ps.wait_text(r"^firefox-closed$")
        ps.wait_prompt()

    def test_cannot_map(self):
        ps = self.session()
        ps.type("bana bir şiir yaz")
        ps.wait_text(r"^nlsh: Bunu bir komuta çeviremedim: Bu bir komut değil\.$")
        ps.wait_prompt()
        self.assertNotIn("çıkış kodu", ps.screen())

    def test_typeahead_enter_does_not_accept_the_suggestion(self):
        ps = self.session()
        marker = os.path.join(ps.work, "MARKER")
        ps.type("işaret dosyası oluştur yavaşça")
        time.sleep(0.6)
        ps.type("")                                   # an impatient second Enter while the model thinks
        ps.wait_prompt("New-Item -ItemType File -Path MARKER | Out-Null")
        time.sleep(0.8)
        self.assertEqual(ps.cursor_line(), ps.prompt_line("New-Item -ItemType File -Path MARKER | Out-Null"))
        self.assertFalse(os.path.exists(marker))
        ps.key("escape")                              # Escape clears the line: nothing runs
        ps.wait_prompt()
        ps.type("")
        ps.wait_prompt()
        self.assertFalse(os.path.exists(marker))

    def test_ctrl_c_while_the_model_thinks(self):
        ps = self.session()
        ps.type("uzun süren istek")
        time.sleep(1.5)
        ps.pc.send("\x03")
        ps.wait_prompt(timeout=6)
        self.assertEqual(ps.run("'alive'"), ["alive"])
        time.sleep(1)
        self.assertNotIn("Write-Output slow", ps.screen())
        self.assertNotIn("Traceback", ps.screen())

    def test_ctrl_c_during_ai(self):
        ps = self.session()
        ps.type("ai uzun süren istek")
        time.sleep(1.5)
        ps.pc.send("\x03")
        ps.wait_prompt(timeout=6)
        self.assertEqual(ps.run("'alive'"), ["alive"])
        self.assertNotIn("Traceback", ps.screen())

    def test_vi_mode(self):
        ps = self.session(prelude="Set-PSReadLineOption -EditMode Vi")
        ps.type("en büyük 5 dosyayı göster")         # insert mode
        ps.wait_prompt(BIG5)
        ps.key("escape")                              # command mode: Enter runs the command
        time.sleep(0.3)
        ps.type("")
        ps.wait_prompt()
        self.assertEqual(ps.run("(Get-History -Count 1).CommandLine"), [BIG5])
        ps.type("Firefox'u kapat", enter=False)
        ps.key("escape")
        time.sleep(0.3)
        ps.type("")                                   # Enter in command mode on a sentence
        ps.wait_prompt("Write-Output firefox-closed")

    def test_bindings_come_back_after_an_edit_mode_change(self):
        ps = self.session()
        ps.run("Set-PSReadLineOption -EditMode Emacs")
        ps.type("en büyük 5 dosyayı göster")
        ps.wait_prompt(BIG5)
        ps.pc.send("\x15")                            # Ctrl+U (Emacs): clear the line
        ps.wait_prompt()
        self.assertEqual(ps.run("(Get-PSReadLineKeyHandler -Bound | Where-Object Function -like 'Nlsh*' | "
                                "Sort-Object Key | ForEach-Object { $_.Key + '=' + $_.Function }) -join ' '"),
                         ["Alt+Enter=NlshRewriteLine Ctrl+Alt+Enter=NlshRewriteLine Enter=NlshAcceptLine "
                          "Shift+Ctrl+F24=NlshPrefill"])
        self.assertEqual(ps.run("(Get-PSReadLineKeyHandler -Bound | Where-Object Function -eq NlshAcceptLine).Description"),
                         ["nlsh: bir cümle yeni bir istem satırında PowerShell komutuna dönüşür; diğer satırlar her "
                          "zamanki gibi çalışır"])

    def test_ai_voice_puts_what_was_heard_on_the_prompt(self):
        from tests.test_voice import fake_sherpa, silence, tone, write_wav
        tmp = tempfile.mkdtemp(prefix="nlsh-voice-")
        self.addCleanup(shutil.rmtree, tmp, True)
        exe, model = fake_sherpa(tmp)
        clip = write_wav(os.path.join(tmp, "clip.wav"), silence(0.3) + tone(1.0, amp=3000) + silence(0.3))
        env = self.make_env(self.stub.url, NLSH_VOICE_ENGINE=exe, NLSH_VOICE_MODEL=model, NLSH_VOICE_LANG="tr",
                            NLSH_VOICE_HOME=os.path.join(tmp, "voice-home"),
                            FAKE_STT_REPLIES=json.dumps({"*": ["en büyük 5 dosyayı göster", "tr"]}))
        ps = self.session(env=env)
        ps.type(f"ai voice --file {ps_quote(clip)}")
        ps.wait_prompt(BIG5)
        self.assertIn("nlsh: Duyulan: “en büyük 5 dosyayı göster”", ps.screen())

    # -- what is not a sentence ------------------------------------------------------------
    def test_commands_and_code_are_not_intercepted(self):
        ps = self.session()
        before = len(self.requests())
        self.assertEqual(ps.run("Get-Date -Format yyyy"), [time.strftime("%Y")])
        self.assertEqual(ps.run("cmd /c echo native ok"), ["native ok"])
        self.assertEqual(ps.run("echo iki kelime"), ["iki", "kelime"])
        self.assertEqual(len(ps.run("Get-ChildItem $env:SystemRoot | Select-Object -First 1")), 4)
        self.assertEqual(ps.run("function selam { \"merhaba $args\" }; selam büyük dünya"), ["merhaba büyük dünya"])
        self.assertEqual(ps.run("$x = 'a b'; $x"), ["a b"])
        self.assertEqual(ps.run("date | Out-Null; 'implicit Get- ok'"), ["implicit Get- ok"])
        out = "\n".join(ps.run("bilinmeyen $x kelime"))   # code (a variable): PowerShell's own error
        self.assertIn("CommandNotFoundException", out)
        out = "\n".join(ps.run("gti"))                   # a one-word typo: PowerShell's own error, no hint
        self.assertIn("CommandNotFoundException", out)
        out = "\n".join(ps.run("Get-Proces -Name x"))   # a Verb-Noun typo
        self.assertIn("CommandNotFoundException", out)
        self.assertEqual(len(self.requests()), before)
        self.assertNotIn("nlsh:", ps.screen())

    def test_nlsh_disable(self):
        ps = self.session()
        before = len(self.requests())
        ps.run("$env:NLSH_DISABLE = '1'")
        out = "\n".join(ps.run("en büyük 5 dosyayı göster"))
        self.assertIn("CommandNotFoundException", out)
        self.assertEqual(len(self.requests()), before)
        ps.run("Remove-Item Env:NLSH_DISABLE")
        ps.type("en büyük 5 dosyayı göster")
        ps.wait_prompt(BIG5)

    # -- ai / nlsh ----------------------------------------------------------------------
    def test_ai_sentence_lands_on_the_next_prompt(self):
        ps = self.session()
        ps.type("ai en büyük 5 dosyayı göster")
        ps.wait_prompt(BIG5)
        acts = [r for r in self.requests_for("en büyük 5 dosyayı göster") if r["stage"] == "act"]
        self.assertEqual(acts[-1]["body"]["messages"][-1]["content"], "en büyük 5 dosyayı göster")
        ps.key("escape")
        ps.wait_prompt()
        ps.type("nlsh en büyük 5 dosyayı göster")
        ps.wait_prompt(BIG5)
        ps.type("")                                   # Enter runs it like a typed command
        ps.wait_prompt()
        self.assertEqual(ps.run("(Get-History -Count 1).CommandLine"), [BIG5])

    def test_ai_keeps_the_text_as_typed(self):
        ps = self.session()
        ps.type("ai big files over 10MB here")
        ps.wait_prompt("Get-ChildItem -File | Where-Object Length -gt 10MB")
        self.assertTrue(self.requests_for("Request: big files over 10MB here", "gen"))
        ps.key("escape")
        ps.type("ai \"Firefox'u kapat\"")              # quotes: the words without them
        ps.wait_prompt("Write-Output firefox-closed")
        acts = [r for r in self.requests_for("Firefox'u kapat") if r["stage"] == "act"]
        self.assertEqual(acts[-1]["body"]["messages"][-1]["content"], "Firefox'u kapat")

    def test_ai_desktop_actions_answer_or_ask_and_never_prefill(self):
        ps = self.session()
        before = len(self.executed())
        ps.type("ai bellek ne kadar dolu")              # read-only answer on standard output
        ps.wait_text(r"^Bellek: ")
        ps.wait_prompt()
        ps.type("ai kapat bilgisayarı")                 # confirm action: asks first; "no" does nothing
        ps.wait_text(r"Onaylıyor musunuz\? \[e/H\]\s*$")
        ps.type("h")
        ps.wait_text(r"^nlsh: Vazgeçildi; hiçbir şey yapılmadı\.$")
        ps.wait_prompt()
        time.sleep(0.5)
        self.assertEqual(ps.cursor_line(), ps.prompt_line())
        self.assertEqual(len(self.executed()), before)
        self.assertNotIn("komut çıkış kodu", ps.screen())   # no hint after nlsh's own commands

    def test_ai_in_a_pipeline_or_assignment_prints_the_command(self):
        ps = self.session()
        # (the note goes to the console, the command to the variable)
        self.assertEqual(ps.run("$c = ai en büyük 5 dosyayı göster; \"C=$c\""), ["nlsh: boyuta göre sıralar", f"C={BIG5}"])
        self.assertEqual(ps.run("ai türkçe dizin oluştur | ForEach-Object { \"[$_]\" }"),
                         ["[New-Item -ItemType Directory -Path Masaüstü-ğş | Out-Null]"])     # UTF-8 through the pipe
        time.sleep(0.5)
        self.assertEqual(ps.cursor_line(), ps.prompt_line())

    def test_ai_subcommands_go_to_the_helper(self):
        ps = self.session()
        out = ps.run("ai version; \"rc=$LASTEXITCODE\"")
        self.assertRegex(out[0], r"^nlsh \d+\.\d+")
        self.assertEqual(out[1], "rc=0")
        self.assertIn("Kullanım:", "\n".join(ps.run("ai help")))
        ps.type("ai help en büyük 5 dosyayı göster")    # a sentence that starts with a subcommand word
        ps.wait_prompt(BIG5)

    # -- hotkeys ----------------------------------------------------------------------------
    def test_hotkeys_rewrite_the_line_in_place(self):
        ps = self.session()
        ps.type("Firefox'u kapat", enter=False)
        ps.pc.send("\x1b\r")                           # Alt+Enter
        ps.wait_prompt("Write-Output firefox-closed")
        self.assertNotIn("\nfirefox-closed\n", "\n" + ps.screen() + "\n")    # not run
        ps.key("escape")
        ps.wait_prompt()
        ps.type("en büyük 5 dosyayı göster", enter=False)
        ps.key("enter", conpty.CTRL | conpty.ALT)       # Ctrl+Alt+Enter
        ps.wait_prompt(BIG5)
        ps.key("escape")
        ps.type("çıkış kodu üç olsun", enter=False)
        ps.pc.send("\x1b\r")
        ps.wait_prompt("cmd /c exit 3")
        self.assertEqual([r for r in self.requests() if r["stage"] == "act"
                          and "çıkış kodu üç olsun" in json.dumps(r, ensure_ascii=False)], [])

    def test_an_existing_binding_is_left_alone(self):
        ps = self.session(prelude="Set-PSReadLineKeyHandler -Chord Alt+Enter -ScriptBlock { "
                                  "[Microsoft.PowerShell.PSConsoleReadLine]::Insert('USER-ALT') }")
        ps.type("abc", enter=False)
        ps.pc.send("\x1b\r")
        ps.wait_prompt("abcUSER-ALT")
        ps.key("escape")
        ps.type("Firefox'u kapat", enter=False)
        ps.key("enter", conpty.CTRL | conpty.ALT)       # the other hotkey is nlsh's
        ps.wait_prompt("Write-Output firefox-closed")

    def test_a_custom_enter_binding_is_left_alone(self):
        ps = self.session(prelude="Set-PSReadLineKeyHandler -Chord Enter -BriefDescription MyEnter -ScriptBlock { "
                                  "param($k, $a) [Microsoft.PowerShell.PSConsoleReadLine]::AcceptLine($k, $a) }")
        before = len(self.requests())
        out = "\n".join(ps.run("en büyük 5 dosyayı göster"))
        self.assertIn("CommandNotFoundException", out)
        self.assertEqual(len(self.requests()), before)
        self.assertEqual(ps.run("(Get-PSReadLineKeyHandler -Bound | Where-Object Key -eq 'Enter').Function"), ["MyEnter"])
        ps.type("en büyük 5 dosyayı göster", enter=False)
        ps.key("enter", conpty.CTRL | conpty.ALT)
        ps.wait_prompt(BIG5)

    # -- the prompt hook: failures, hints, why ------------------------------------------------
    def test_the_users_prompt_keeps_its_output_and_sees_the_status(self):
        prompt = "function global:prompt { \"Q[$?|$global:LASTEXITCODE]> \" }"
        ps = PSession(self, self.env, prelude=prompt)
        self.addCleanup(ps.close)
        ps.wait(lambda: ps.cursor_line() == "Q[True|]>", "user prompt")
        ps.type("cmd /c exit 4")
        ps.wait(lambda: ps.cursor_line() == "Q[False|4]>", "prompt after a failing program")
        self.assertIn("nlsh: komut çıkış kodu 4 ile döndü. Açıklama için: neden", ps.screen())
        ps.type("Get-Date | Out-Null")
        ps.wait(lambda: ps.cursor_line() == "Q[True|4]>", "prompt after a cmdlet")
        ps.type(r"Get-Item C:\nonexistent-nlsh-ps")
        ps.wait(lambda: ps.cursor_line() == "Q[False|4]>", "prompt after a cmdlet error")
        self.assertIn("nlsh: komut bir hata bildirdi. Açıklama için: neden", ps.screen())
        ps.type("")                                   # an empty line repeats no hint
        ps.wait(lambda: ps.screen().count("komut bir hata bildirdi") == 1 and ps.cursor_line().startswith("Q["), "")
        time.sleep(0.5)
        self.assertEqual(ps.screen().count("komut bir hata bildirdi"), 1)
        # the sentence path redraws the prompt with the same status
        ps.type("cmd /c exit 5")
        ps.wait(lambda: ps.cursor_line() == "Q[False|5]>", "status 5")
        ps.type("en büyük 5 dosyayı göster")
        ps.wait(lambda: ps.cursor_line() == "Q[False|5]> " + BIG5, "redrawn prompt keeps $? and $LASTEXITCODE")

    def test_a_prompt_set_after_nlsh_is_wrapped_again(self):
        ps = PSession(self, self.env, after="function global:prompt { \"LATE[$?]> \" }")
        self.addCleanup(ps.close)
        ps.wait(lambda: ps.cursor_line() == "LATE[True]>", "late prompt")
        ps.type("Get-Date | Out-Null")                  # the first Enter puts the wrapper back
        ps.wait(lambda: ps.cursor_line() == "LATE[True]>" and ps.screen().count("LATE[") >= 2, "")
        ps.type(r"Get-Item C:\nonexistent-nlsh-ps")
        ps.wait(lambda: ps.cursor_line() == "LATE[False]>", "late prompt sees $?")
        self.assertIn("nlsh: komut bir hata bildirdi. Açıklama için: neden", ps.screen())
        ps.type(". " + ps_quote(PS_FILE) + "; . " + ps_quote(PS_FILE))      # loaded again: still one wrapper
        ps.wait(lambda: ps.cursor_line() == "LATE[True]>", "")
        ps.type("cmd /c exit 6")
        ps.wait(lambda: ps.cursor_line() == "LATE[False]>", "")
        time.sleep(0.5)
        self.assertEqual(ps.screen().count("çıkış kodu 6 ile döndü"), 1)

    def test_why_explains_a_cmdlet_error_with_its_text(self):
        ps = self.session()
        before = len(self.requests_for("nonexistent-nlsh-ps", "explain"))
        ps.type(r"Get-Item C:\nonexistent-nlsh-ps")
        ps.wait_text(r"^nlsh: komut bir hata bildirdi\. Açıklama için: neden$")
        ps.wait_prompt()
        self.assertEqual(len(self.requests_for("nonexistent-nlsh-ps", "explain")), before)   # only a hint
        ps.type("neden")
        ps.wait_text(r"^nlsh: Şu yüzden oldu: stub: dosya bulunamadı$")
        ps.wait_prompt()
        self.assertEqual(len(self.requests_for("nonexistent-nlsh-ps", "explain")), before + 1)
        req = self.requests_for("nonexistent-nlsh-ps", "explain")[-1]
        content = req["body"]["messages"][-1]["content"]
        self.assertIn(r"Command: Get-Item C:\nonexistent-nlsh-ps", content)
        self.assertIn("Status: error", content)
        self.assertIn("PathNotFound", content)                 # the error record's text
        self.assertNotIn("komut bir hata bildirdi", ps.screen().split("neden")[-1])

    def test_why_after_a_program_asks_before_running_it_again(self):
        ps = self.session(env=self.make_env(self.stub.url, NLSH_LANG="en"))
        ps.type('cmd /c "echo rerun-output& exit 3"')
        ps.wait_text(r"^nlsh: the command returned exit code 3\. To explain it: why$")
        ps.wait_prompt()
        ps.type("why")
        ps.wait_text(r"run the command again to see its output\? \[y/N\]\s*$")
        self.assertIn("nlsh: command to explain (exit code 3):", ps.screen())
        ps.type("n")
        ps.wait_text(r"without the command's output")
        ps.wait_prompt()
        mine = lambda: [r["body"]["messages"][-1]["content"] for r in self.requests_for("rerun-output& exit 3", "explain")]  # noqa: E731
        self.assertEqual(len(mine()), 1)
        self.assertIn('Command: cmd /c "echo rerun-output& exit 3"', mine()[0])
        self.assertIn("Output: (not available)", mine()[0])
        ps.type("ai why")
        ps.wait_text(r"(?s)\[y/N\].*\[y/N\]\s*$")
        ps.type("y")
        ps.wait_text(r"^nlsh: Cause: stub: çıktı görüldü$")
        ps.wait_prompt()
        self.assertEqual(len(mine()), 2)
        self.assertIn("Exit code: 3", mine()[1])
        self.assertIn("rerun-output", mine()[1].split("Output", 1)[1])

    def test_nothing_to_explain(self):
        ps = self.session()
        ps.type("neden")
        ps.wait_text(r"^nlsh: açıklanacak bir komut yok")
        ps.wait_prompt()

    def test_auto_explain_after_a_suggested_command_fails(self):
        ps = self.session()
        ps.type("olmayan dosyayı göster")
        ps.wait_prompt(r"Get-Item C:\nonexistent-nlsh-ps")
        ps.type("")
        ps.wait_text(r"^nlsh: Şu yüzden oldu: stub: dosya bulunamadı$")
        ps.wait_prompt()
        self.assertNotIn("komut bir hata bildirdi", ps.screen())
        self.assertIn("ItemNotFoundException", self.requests_for("nonexistent-nlsh-ps", "explain")[-1]["body"]
                      ["messages"][-1]["content"])

    def test_auto_explain_and_failure_hint_can_be_turned_off(self):
        ps = self.session(env=self.make_env(self.stub.url, NLSH_AUTO_EXPLAIN="false"))
        before = len(self.requests_for("nonexistent-nlsh-ps", "explain"))
        ps.type("olmayan dosyayı göster")
        ps.wait_prompt(r"Get-Item C:\nonexistent-nlsh-ps")
        ps.type("")
        ps.wait_text(r"^nlsh: komut bir hata bildirdi\. Açıklama için: neden$")     # only the hint
        ps.wait_prompt()
        self.assertEqual(len(self.requests_for("nonexistent-nlsh-ps", "explain")), before)
        ps = self.session(env=self.make_env(self.stub.url, NLSH_FAILURE_HINT="false"))
        for command in ("cmd /c exit 3", r"Get-Item C:\nonexistent-nlsh-ps"):
            ps.type(command)
            ps.wait(lambda: ps.cursor_line() == PROMPT and ps.lines()[-1] == PROMPT and command in ps.screen(), command)
        time.sleep(0.5)
        self.assertNotIn("nlsh:", ps.screen())
        ps.type("neden")                              # why still works
        ps.wait_text(r"^nlsh: Şu yüzden oldu: stub: dosya bulunamadı$")

    # -- names ------------------------------------------------------------------------------
    def test_short_names_are_left_alone_when_taken(self):
        other = tempfile.mkdtemp(prefix="nlsh-other-")
        self.addCleanup(shutil.rmtree, other, True)
        with open(os.path.join(other, "why.cmd"), "w") as fh:
            fh.write("@echo OTHER-why %*\n")
        env = self.make_env(self.stub.url, PATH=other + os.pathsep + os.environ.get("PATH", ""))
        ps = self.session(env=env, prelude="function global:ai { \"USER-AI $args\" }; Set-Alias -Name neden -Value Get-Date")
        self.assertEqual(ps.run("ai x y"), ["USER-AI x y"])
        self.assertEqual(ps.run("why a"), ["OTHER-why a"])
        self.assertEqual(ps.run("(Get-Command neden).CommandType"), ["Alias"])
        ps.type("nlsh en büyük 5 dosyayı göster")
        ps.wait_prompt(BIG5)
        ps.key("escape")
        ps.type(r"Get-Item C:\nonexistent-nlsh-ps")    # the hint names what works: nlsh why
        ps.wait_text(r"^nlsh: komut bir hata bildirdi\. Açıklama için: nlsh why$")

    def test_nlsh_own_launcher_on_path_is_not_another_program(self):
        mine = tempfile.mkdtemp(prefix="nlsh-mine-")
        self.addCleanup(shutil.rmtree, mine, True)
        shutil.copy(os.path.join(ROOT, "windows", "ai.cmd"), os.path.join(mine, "ai.cmd"))
        env = self.make_env(self.stub.url, PATH=mine + os.pathsep + os.environ.get("PATH", ""))
        ps = self.session(env=env)
        self.assertEqual(ps.run("(Get-Command ai).CommandType; (Get-Command why).CommandType"), ["Function", "Function"])

    def test_a_module_that_provides_ai_wins_at_its_first_use(self):
        mods = tempfile.mkdtemp(prefix="nlsh-mods-")
        self.addCleanup(shutil.rmtree, mods, True)
        os.makedirs(os.path.join(mods, "FakeAi"))
        with open(os.path.join(mods, "FakeAi", "FakeAi.psm1"), "w") as fh:
            fh.write("function ai { \"MODULE-AI $args\" }\nExport-ModuleMember -Function ai\n")
        with open(os.path.join(mods, "FakeAi", "FakeAi.psd1"), "w") as fh:
            fh.write("@{ RootModule = 'FakeAi.psm1'; ModuleVersion = '1.0'; "
                     "GUID = '6f1f3c3e-2f7e-4c55-9a51-3b1d1bb0c0de'; FunctionsToExport = @('ai') }\n")
        env = self.make_env(self.stub.url, PSModulePath=mods + os.pathsep + os.environ.get("PSModulePath", ""))
        ps = self.session(env=env)
        self.assertEqual(ps.run("ai bir iki"), ["MODULE-AI bir iki"])
        self.assertEqual(ps.run("ai uc"), ["MODULE-AI uc"])
        self.assertEqual(ps.run("(Get-Command ai).Source"), ["FakeAi"])

    # -- without PSReadLine, prefill = "read" -------------------------------------------------
    def test_without_psreadline_ai_types_the_command(self):
        ps = self.session(prelude="Remove-Module PSReadLine")
        before = len(self.requests())
        out = "\n".join(ps.run("en büyük 5 dosyayı göster"))      # no Enter wrapper: PowerShell's error
        self.assertIn("CommandNotFoundException", out)
        self.assertEqual(len(self.requests()), before)
        ps.type("ai en büyük 5 dosyayı göster")
        ps.wait_prompt(BIG5)
        ps.type("")
        ps.wait_prompt()
        self.assertEqual(ps.run("(Get-History -Count 1).CommandLine"), [BIG5])

    def test_prefill_read_offers_and_asks(self):
        ps = self.session(env=self.make_env(self.stub.url, NLSH_PREFILL="read"))
        marker = os.path.join(ps.work, "MARKER")
        self.assertEqual(ps.run("(Get-PSReadLineKeyHandler -Bound | Where-Object Function -like 'Nlsh*').Count"), ["0"])
        ps.type("ai işaret dosyası oluştur")
        ps.wait_text(r"^nlsh: önerilen komut \(hiçbir şey çalışmadı\): New-Item -ItemType File -Path MARKER \| Out-Null$")
        ps.wait_text(r"çalıştırılsın mı\? \[e/H\]\s*$")
        ps.type("h")
        ps.wait_prompt()
        self.assertFalse(os.path.exists(marker))                        # no: nothing ran
        ps.type("ai işaret dosyası oluştur")
        ps.wait_text(r"(?s)çalıştırılsın mı\? \[e/H\].*çalıştırılsın mı\? \[e/H\]\s*$")
        ps.type("e")
        ps.wait_prompt()
        self.assertTrue(os.path.exists(marker))
        self.assertEqual(ps.run("(Get-History).CommandLine -ceq 'New-Item -ItemType File -Path MARKER | Out-Null'"),
                         ["New-Item -ItemType File -Path MARKER | Out-Null"])
        ps.type("ai çıkış kodu üç olsun")
        ps.wait_text(r"(?s)cmd /c exit 3.*\[e/H\]\s*$")
        ps.type("e")
        ps.wait_text(r"^nlsh: komut çıkış kodu 3 ile döndü\. Açıklama için: neden$")
        ps.wait_prompt()

    # -- loading ------------------------------------------------------------------------------
    def test_load_time_and_settings_cache(self):
        runtime = tempfile.mkdtemp(prefix="nlsh-ps-rt-")
        self.addCleanup(shutil.rmtree, runtime, True)
        env = self.make_env(self.stub.url, XDG_RUNTIME_DIR=runtime)
        times = []
        for _ in range(3):
            ps = PSession(self, env)
            try:
                ps.wait_prompt(timeout=40)
                times.append(float(ps.run("[int]$global:__nlsh_load_ms")[0]))
            finally:
                ps.close()
        sys.stderr.write(f"\nnlsh.ps1 load time (ms): first {times[0]:.0f} (runs the helper), then "
                         f"{', '.join(f'{t:.0f}' for t in times[1:])} (cached settings)\n")
        self.assertTrue(os.path.exists(os.path.join(runtime, "nlsh", "shell-env.cache")))
        self.assertLess(min(times[1:]), 600)
        # a settings change (here: an environment variable) runs the helper again
        ps = self.session(env=dict(env, NLSH_POWERSHELL_HOTKEY="Ctrl+Alt+j"))
        self.assertEqual(ps.run("(Get-PSReadLineKeyHandler -Bound | Where-Object Function -eq NlshRewriteLine).Key"),
                         ["Ctrl+Alt+j"])

    def test_installed_layout_finds_python_in_nlsh_python_txt(self):
        """As windows\\install.ps1 lays it out: <app>\\shell\\nlsh.ps1, <app>\\bin\\nlsh, and the
        python.exe on the first line of <app>\\nlsh-python.txt (UTF-8 with a BOM)."""
        app = os.path.join(tempfile.mkdtemp(prefix="nlsh-app-"), "app")
        self.addCleanup(shutil.rmtree, os.path.dirname(app), True)
        shutil.copytree(os.path.join(ROOT, "nlsh"), os.path.join(app, "nlsh"),
                        ignore=shutil.ignore_patterns("__pycache__"))
        for part in ("bin", "shell"):
            os.makedirs(os.path.join(app, part))
        shutil.copy(os.path.join(ROOT, "bin", "nlsh"), os.path.join(app, "bin", "nlsh"))
        shutil.copy(PS_FILE, os.path.join(app, "shell", "nlsh.ps1"))
        with open(os.path.join(app, "nlsh-python.txt"), "w", encoding="utf-8-sig", newline="\r\n") as fh:
            fh.write(sys.executable + "\n")
        env = self.make_env(self.stub.url)
        del env["NLSH_PYTHON"]
        ps = PSession(self, env, prelude=f"$global:__nlsh_app = {ps_quote(app)}")
        self.addCleanup(ps.close)
        ps.wait_prompt(timeout=40)
        self.assertEqual(ps.run(". (Join-Path $global:__nlsh_app 'shell\\nlsh.ps1'); $global:__nlsh.py -join ' '"),
                         [sys.executable])
        ps.type("en büyük 5 dosyayı göster")
        ps.wait_prompt(BIG5)

    def test_helper_missing(self):
        env = self.make_env(self.stub.url, NLSH_PYTHON=os.path.join(self.base, "no-python.exe"), NLSH_LANG="en")
        ps = PSession(self, env)
        self.addCleanup(ps.close)
        ps.wait_prompt(timeout=40)
        self.assertIn("nlsh: the helper did not run (", ps.screen())
        self.assertEqual(ps.run("[bool](Get-Command ai -ErrorAction Ignore)"), ["False"])

    def test_endpoint_down(self):
        ps = self.session(env=self.make_env(f"http://127.0.0.1:{free_port()}/v1"))
        ps.type("en büyük 5 dosyayı göster")
        ps.wait_text(r"^nlsh: Model sunucusuna bağlanılamadı")
        ps.wait_prompt()
        self.assertNotIn("Traceback", ps.screen())
        self.assertEqual(ps.run("'alive'"), ["alive"])


if __name__ == "__main__":
    unittest.main()
