"""Bash-level integration test: drives a real interactive bash inside a private
tmux server, with the stub model server. No real model is needed.

tmux answers the terminal status query (ESC[5n -> ESC[0n), so shells here use the
readline path by default. FallbackPrefillTest repeats the prefill behaviour with
NLSH_PREFILL=read, and `Shell(dsr=...)` puts a pty proxy between tmux and bash
that hides the query from tmux, to play a terminal that never or late answers.

Run:  python3 -m unittest tests.integration.test_shell -v
"""

import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

from tests.helpers import ROOT, free_port
from tests.stub_server import StubServer

BASH_FILE = os.path.join(ROOT, "shell", "nlsh.bash")
PROMPT = "NLSH-TEST:"

RULES = [
    {"stage": "gen", "match": "en büyük 5 dosyayı göster", "reply": {"command": "ls -lS | head -5", "note": "boyuta göre sıralar"}},
    {"stage": "gen", "match": "geçici klasöre git", "reply": {"command": "cd /tmp", "note": ""}},
    {"stage": "gen", "match": "değişken ayarla", "reply": {"command": "export NLSH_T=42", "note": ""}},
    {"stage": "gen", "match": "işaret dosyası oluştur yavaşça", "reply": {"command": "touch MARKER", "note": ""}, "delay": 1.5},
    {"stage": "gen", "match": "işaret dosyası oluştur", "reply": {"command": "touch MARKER", "note": ""}},
    {"stage": "gen", "match": "olmayan dosyayı göster", "reply": {"command": "cat /nonexistent-nlsh", "note": ""}},
    {"stage": "gen", "match": "derleme klasörünü sil", "reply": {"command": "rm -rf ./build-nlsh", "note": ""}},
    {"stage": "gen", "match": "wifi'yi kapat", "reply": {"command": "echo wifi-off", "note": ""}},
    {"stage": "gen", "match": "dosyalarını say", "reply": {"command": "ls *.log | wc -l", "note": ""}},
    {"stage": "gen", "match": "yavaş kısayol isteği", "reply": {"command": "echo late", "note": ""}, "delay": 3},
    {"stage": "gen", "match": "uzun süren istek", "reply": {"command": "echo slow", "note": ""}, "delay": 8},
    {"stage": "gen", "match": "bana bir şiir yaz", "reply": {"command": "", "note": "Bu bir komut değil."}},
    {"stage": "gen", "match": "çıkış kodu üç olsun", "reply": {"command": "(exit 3)", "note": ""}},
    {"stage": "gen", "match": "değişkeni tanımla", "reply": {"command": "declare NLSH_D=7", "note": ""}},
    {"stage": "gen", "match": "tamamlamayı dene", "reply": {"command": "echo al", "note": ""}},
    {"stage": "gen", "match": "türkçe dizin oluştur", "reply": {"command": "mkdir -p Masaüstü-ğş", "note": ""}},
    {"stage": "plan", "match": "iki aşamalı liste", "reply": {"commands": ["ls"], "keywords": ["long listing"]}},
    {"stage": "gen", "match": "iki aşamalı liste", "reply": {"command": "ls -l", "note": ""}},
    {"stage": "explain", "match": "nonexistent-nlsh:", "reply": {"cause": "stub: cat dosyayı bulamadı", "fix": "yolu kontrol edin", "command": ""}},
    {"stage": "explain", "match": "cannot access", "reply": {"cause": "stub: ls dizini bulamadı", "fix": "ls ile bakın", "command": ""}},
    {"stage": "explain", "match": "", "reply": {"cause": "stub: genel açıklama", "fix": "", "command": ""}},
    {"stage": "act", "match": "karanlık moda geç", "reply": {"action": "theme_set", "params": {"mode": "dark"}}},
    {"stage": "act", "match": "switch to dark mode", "reply": {"action": "theme_set", "params": {"mode": "dark"}}},
]


def have_tools():
    return os.name == "posix" and shutil.which("tmux") and shutil.which("bash")


DSR_QUERY = b"\x1b[5n"


def _write_all(fd, data):
    while data:
        data = data[os.write(fd, data):]


def dsr_proxy(argv):
    """Run argv[1:] on a pty of its own and relay it to our terminal (tmux), but
    keep DSR queries (ESC[5n) away from tmux. argv[0] is "drop" (the terminal never
    answers) or "delay:SECONDS" (ESC[0n comes back that much later)."""
    import fcntl
    import pty
    import select
    import termios
    import tty

    mode, cmd = argv[0], argv[1:]
    delay = float(mode.split(":", 1)[1]) if mode.startswith("delay:") else None
    pid, master = pty.fork()
    if pid == 0:
        os.execvp(cmd[0], cmd)
    try:
        fcntl.ioctl(master, termios.TIOCSWINSZ, fcntl.ioctl(0, termios.TIOCGWINSZ, b"\0" * 8))
    except OSError:
        pass
    tty.setraw(0)
    due, held = [], b""
    while True:
        now = time.monotonic()
        while due and due[0] <= now:
            _write_all(master, b"\x1b[0n")
            due.pop(0)
        timeout = max(0.0, due[0] - now) if due else None
        if held:
            timeout = 0.05 if timeout is None else min(timeout, 0.05)
        ready, _, _ = select.select([0, master], [], [], timeout)
        if not ready and held:
            _write_all(1, held)
            held = b""
        if 0 in ready:
            data = os.read(0, 4096)
            if not data:
                break
            _write_all(master, data)
        if master in ready:
            try:
                data = os.read(master, 65536)
            except OSError:
                break
            if not data:
                break
            data, held = held + data, b""
            if DSR_QUERY in data:
                if delay is not None:
                    due.extend([time.monotonic() + delay] * data.count(DSR_QUERY))
                data = data.replace(DSR_QUERY, b"")
            for k in (3, 2, 1):  # a query split across reads
                if data.endswith(DSR_QUERY[:k]):
                    data, held = data[:-k], data[-k:]
                    break
            _write_all(1, data)
    os.waitpid(pid, 0)


def cpu_seconds(pid):
    with open(f"/proc/{pid}/stat") as fh:
        fields = fh.read().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


class Shell:
    """One interactive bash in a private tmux server."""

    def __init__(self, testcase, endpoint, prompt_command="string", extra_rc="", dsr=None):
        self.tc = testcase
        self.dir = tempfile.mkdtemp(prefix="nlsh-it-")
        self.home = os.path.join(self.dir, "home")
        self.work = os.path.join(self.dir, "work")
        os.makedirs(self.home)
        os.makedirs(self.work)
        self.sock = os.path.join(self.dir, "tmux.sock")
        if prompt_command == "array":
            pc = "PROMPT_COMMAND=(__user_hook)"
        elif prompt_command == "none":
            pc = "unset PROMPT_COMMAND"
        else:
            pc = "PROMPT_COMMAND='__user_hook'"
        rc = f"""
export HOME={shlex.quote(self.home)} LANG=C.UTF-8 LC_ALL=C.UTF-8 TERM=xterm-256color
export XDG_RUNTIME_DIR={shlex.quote(self.dir)}
export NLSH_ENDPOINT={shlex.quote(endpoint)} NLSH_MODEL=stub-model NLSH_PIPELINE=single
export NLSH_CONFIG={shlex.quote(os.path.join(self.dir, 'missing.toml'))}
export NLSH_SYSTEM_CONFIG={shlex.quote(os.path.join(self.dir, 'missing-system.toml'))}
export NLSH_CACHE_DIR={shlex.quote(os.path.join(self.dir, 'cache'))}
export NLSH_LANG=tr NLSH_TEST_RUNNER_LOG={shlex.quote(os.path.join(self.dir, 'runner.log'))}
HISTFILE={shlex.quote(os.path.join(self.dir, 'history'))}
HISTCONTROL=
PS1='\\[\\e[32m\\]{PROMPT}\\w\\[\\e[0m\\]\\$ '
__user_pc=0
__user_hook() {{ __user_pc=$((__user_pc + 1)); }}
{pc}
# stand-in for Ubuntu's /etc/bash.bashrc handler
command_not_found_handle() {{ printf 'ORIG-CNF: %s\\n' "$1" >&2; return 127; }}
cd {shlex.quote(self.work)}
{extra_rc}
. {shlex.quote(BASH_FILE)}
"""
        self.rcfile = os.path.join(self.dir, "rc.bash")
        with open(self.rcfile, "w") as fh:
            fh.write(rc)
        command = f"bash --noprofile --rcfile {shlex.quote(self.rcfile)} -i"
        if dsr:
            code = (f"import sys; sys.path.insert(0, {ROOT!r}); "
                    "from tests.integration.test_shell import dsr_proxy; dsr_proxy(sys.argv[1:])")
            command = f"{shlex.quote(sys.executable)} -c {shlex.quote(code)} {shlex.quote(dsr)} {command}"
        self.tmux("new-session", "-d", "-x", "160", "-y", "50", "-s", "t", command)
        self.wait_prompt()

    def tmux(self, *args, check=True):
        return subprocess.run(["tmux", "-S", self.sock, "-f", "/dev/null"] + list(args),
                              capture_output=True, text=True, check=check)

    def close(self):
        self.tmux("kill-server", check=False)
        shutil.rmtree(self.dir, ignore_errors=True)

    def keys(self, *keys):
        self.tmux("send-keys", "-t", "t", *keys)

    def type(self, text, enter=True):
        self.tmux("send-keys", "-t", "t", "-l", text)
        if enter:
            self.keys("Enter")

    def screen(self):
        return self.tmux("capture-pane", "-p", "-J", "-t", "t").stdout

    def lines(self):
        return [ln.rstrip() for ln in self.screen().split("\n") if ln.strip()]

    def last_line(self):
        lines = self.lines()
        return lines[-1] if lines else ""

    def cursor_x(self):
        return int(self.tmux("display", "-p", "-t", "t", "#{cursor_x}").stdout.strip())

    def wait(self, predicate, what, timeout=15):
        deadline = time.time() + timeout
        while time.time() < deadline:
            if predicate():
                return
            time.sleep(0.1)
        self.tc.fail(f"zaman aşımı: {what}\n--- ekran ---\n{self.screen()}")

    def wait_text(self, pattern, timeout=15):
        self.wait(lambda: re.search(pattern, self.screen(), re.M), f"/{pattern}/", timeout)

    def prompt_line(self, cmd=""):
        return f"{PROMPT}{self.work}# {cmd}".rstrip() if os.geteuid() == 0 else f"{PROMPT}{self.work}$ {cmd}".rstrip()

    def wait_prompt(self, cmd="", timeout=15):
        """Wait until the last line is the prompt (optionally prefilled with cmd)."""
        want = self.prompt_line(cmd)
        self.wait(lambda: self.last_line() == want, f"son satır = {want!r}", timeout)

    def run(self, command, timeout=15):
        """Type a command, wait for it to finish, return the output lines."""
        token = f"__done_{time.time_ns()}"
        self.type(f"{command}; echo {token}")
        self.wait(lambda: token in self.lines(), command, timeout)
        out = self.lines()
        idx = max(i for i, ln in enumerate(out) if ln == token)
        start = min(i for i, ln in enumerate(out[:idx]) if f"echo {token}" in ln)
        return out[start + 1:idx]

    def clear(self):
        self.type("clear")
        self.wait_prompt()


class _ShellCase(unittest.TestCase):
    PREFILL = ""  # NLSH_PREFILL for this class's shells ("" = automatic)

    @classmethod
    def setUpClass(cls):
        cls.logdir = tempfile.mkdtemp(prefix="nlsh-stub-")
        cls.log = os.path.join(cls.logdir, "requests.jsonl")
        cls.stub = StubServer(RULES, log_path=cls.log).__enter__()

    @classmethod
    def tearDownClass(cls):
        cls.stub.__exit__(None, None, None)
        shutil.rmtree(cls.logdir, ignore_errors=True)

    def shell(self, **kw):
        if self.PREFILL:
            kw["extra_rc"] = f"export NLSH_PREFILL={self.PREFILL}\n" + kw.get("extra_rc", "")
        sh = Shell(self, self.stub.url, **kw)
        self.addCleanup(sh.close)
        return sh

    @staticmethod
    def wait_any_prompt(sh):
        sh.wait(lambda: re.fullmatch(rf"{PROMPT}\S*[#$]", sh.last_line()), "boş istem")

    def requests_for(self, needle):
        with open(self.log, encoding="utf-8") as fh:
            rows = [json.loads(line) for line in fh]
        return [r for r in rows if needle in json.dumps(r, ensure_ascii=False)]

    def assertNoReplyGarbage(self, sh):
        screen = sh.screen()
        self.assertNotIn("[0n", screen)
        self.assertNotIn("^[", screen)


class PrefillBehaviour:
    """What both prefill paths (readline buffer and the read -e fallback) must do."""

    def test_prefill_prompt_history_and_execution(self):
        sh = self.shell()
        stty_before = sh.run("stty -g")
        sh.type("en büyük 5 dosyayı göster")
        sh.wait_prompt("ls -lS | head -5")
        # The note is printed right above the prefilled line.
        self.assertEqual(sh.lines()[-2], "nlsh: boyuta göre sıralar")
        # Cursor sits right after the command: colour codes in PS1 (\[ \]) are not counted.
        self.assertEqual(sh.cursor_x(), len(sh.prompt_line("ls -lS | head -5")))
        sh.keys("Enter")
        sh.wait_prompt()
        hist = sh.run("history 3")
        self.assertRegex(hist[0], r"^\s*\d+\s+en büyük 5 dosyayı göster$")
        self.assertRegex(hist[1], r"^\s*\d+\s+ls -lS \| head -5$")
        self.assertEqual(sh.run("stty -g"), stty_before)
        self.assertNoReplyGarbage(sh)

    def test_non_ascii_suggestion_cursor_and_run(self):
        sh = self.shell()
        sh.type("türkçe dizin oluştur")
        sh.wait_prompt("mkdir -p Masaüstü-ğş")
        self.assertEqual(sh.cursor_x(), len(sh.prompt_line("mkdir -p Masaüstü-ğş")))
        sh.keys("Enter")
        sh.wait_prompt()
        self.assertTrue(os.path.isdir(os.path.join(sh.work, "Masaüstü-ğş")))

    def test_failure_on_prefill_path_auto_explains(self):
        sh = self.shell()
        sh.type("olmayan dosyayı göster")
        sh.wait_prompt("cat /nonexistent-nlsh")
        sh.keys("Enter")
        sh.wait_text(r"^nlsh: Şu yüzden oldu: stub: cat dosyayı bulamadı$")
        sh.wait_prompt()
        screen = sh.screen()
        self.assertIn("cat: /nonexistent-nlsh: No such file or directory", screen)  # stayed visible live
        self.assertEqual(sh.run('echo "S=$NLSH_STATUS"'), ["S=1"])
        req = self.requests_for("Command: cat /nonexistent-nlsh")
        self.assertTrue(req and "No such file or directory" in json.dumps(req[-1], ensure_ascii=False))
        # stderr is the terminal again, and no trap was left behind.
        self.assertEqual(sh.run("[ -t 2 ] && echo tty2"), ["tty2"])
        self.assertEqual(sh.run("trap -p"), [])

    def test_cd_and_export_persist(self):
        sh = self.shell()
        sh.type("geçici klasöre git")
        sh.wait_prompt("cd /tmp")
        sh.keys("Enter")
        self.wait_any_prompt(sh)
        self.assertEqual(sh.run("pwd"), ["/tmp"])
        sh.type("cd -; clear")
        sh.wait_prompt()
        sh.type("değişken ayarla")
        sh.wait_prompt("export NLSH_T=42")
        sh.keys("Enter")
        sh.wait_prompt()
        self.assertEqual(sh.run('echo "T=$NLSH_T"'), ["T=42"])
        self.assertEqual(sh.run('bash -c \'echo "child=$NLSH_T"\''), ["child=42"])

    def test_ctrl_c_and_empty_line_cancel(self):
        sh = self.shell()
        stty_before = sh.run("stty -g")
        marker = os.path.join(sh.work, "MARKER")
        sh.type("işaret dosyası oluştur")
        sh.wait_prompt("touch MARKER")
        sh.keys("C-c")
        sh.wait_prompt()
        self.assertFalse(os.path.exists(marker))
        self.assertEqual(sh.run("echo alive"), ["alive"])
        self.assertEqual(sh.run("trap -p"), [])
        self.assertEqual(sh.run("stty -g"), stty_before)
        # Empty line (Ctrl-U clears the prefilled text) also cancels.
        sh.type("işaret dosyası oluştur")
        sh.wait_prompt("touch MARKER")
        sh.keys("C-u")
        sh.wait_prompt()
        sh.keys("Enter")
        sh.wait_prompt()
        self.assertFalse(os.path.exists(marker))
        hist = "\n".join(sh.run("history"))
        self.assertNotIn("touch MARKER", hist)
        # No exit-status hint for cancelled suggestions.
        self.assertNotIn("çıkış kodu", sh.screen())
        # Accepting it does run it.
        sh.type("işaret dosyası oluştur")
        sh.wait_prompt("touch MARKER")
        sh.keys("Enter")
        sh.wait_prompt()
        self.assertTrue(os.path.exists(marker))

    def test_typeahead_enter_does_not_accept_suggestion(self):
        sh = self.shell()
        marker = os.path.join(sh.work, "MARKER")
        sh.type("işaret dosyası oluştur yavaşça")
        time.sleep(0.3)
        sh.keys("Enter")  # impatient second Enter while the model is still thinking
        sh.wait_prompt("touch MARKER")
        time.sleep(0.5)
        self.assertEqual(sh.last_line(), sh.prompt_line("touch MARKER"))
        self.assertFalse(os.path.exists(marker))
        sh.keys("C-c")
        sh.wait_prompt()

    def test_risky_warning_above_prefill(self):
        sh = self.shell()
        sh.type("derleme klasörünü sil")
        sh.wait_prompt("rm -rf ./build-nlsh")
        self.assertIn("UYARI: rm -r", "\n".join(sh.lines()[-3:]))
        sh.keys("C-c")
        sh.wait_prompt()


@unittest.skipUnless(have_tools(), "tmux ve bash gerekli (Linux/WSL)")
class ShellIntegrationTest(PrefillBehaviour, _ShellCase):
    """Default shells: tmux answers ESC[5n, so suggestions go into the readline buffer."""

    def test_ctrl_c_while_waiting_for_model(self):
        sh = self.shell()
        sh.type("uzun süren istek")
        time.sleep(1.0)
        sh.keys("C-c")
        sh.wait_prompt(timeout=5)
        self.assertEqual(sh.run("echo alive"), ["alive"])
        time.sleep(8)
        sh.keys("Enter")
        sh.wait_prompt()  # nothing is offered later either
        self.assertNotIn("Traceback", sh.screen())

    def test_glob_and_quotes_reach_model_unexpanded(self):
        sh = self.shell()
        open(os.path.join(sh.work, "a.log"), "w").close()
        sh.type("*.log dosyalarını say")
        sh.wait_prompt("ls *.log | wc -l")
        sh.keys("C-c")
        sh.wait_prompt()
        self.assertTrue(self.requests_for("Request: *.log dosyalarını say"))
        # A line hidden from history (leading space) falls back to the expanded words.
        sh.run("HISTCONTROL=ignorespace")
        sh.type(" *.log dosyalarını say")
        sh.wait_prompt("ls *.log | wc -l")
        sh.keys("C-c")
        self.assertTrue(self.requests_for("Request: a.log dosyalarını say"))

    def test_cannot_map(self):
        sh = self.shell()
        sh.type("bana bir şiir yaz")
        sh.wait_text(r"^nlsh: Bunu bir komuta çeviremedim: Bu bir komut değil\.$")
        sh.wait_prompt()
        self.assertNotIn("çıkış kodu", sh.screen())

    def test_two_call_pipeline_in_shell(self):
        sh = self.shell(extra_rc="export NLSH_PIPELINE=two-call")
        sh.type("iki aşamalı liste yap")
        sh.wait_prompt("ls -l")
        sh.keys("C-c")
        stages = [r["stage"] for r in self.requests_for("iki aşamalı liste")]
        self.assertEqual(stages[:2], ["plan", "gen"])

    # -- coexistence ---------------------------------------------------------------
    def test_single_word_and_function_calls_use_original_handler(self):
        sh = self.shell()
        self.assertEqual(sh.run("sl"), ["ORIG-CNF: sl"])
        self.assertEqual(sh.run("frobnicate --help"), ["ORIG-CNF: frobnicate"])
        self.assertEqual(sh.run("f() { qux arg1 arg2; }; f"), ["ORIG-CNF: qux"])
        self.assertFalse(self.requests_for("qux"))
        self.assertEqual(sh.run("NLSH_DISABLE=1; iki kelime; unset NLSH_DISABLE"), ["ORIG-CNF: iki"])

    def test_existing_prompt_command_string_kept(self):
        sh = self.shell()
        before = int(sh.run('echo "$__user_pc"')[0])
        after = int(sh.run('echo "$__user_pc"')[0])
        self.assertGreater(after, before)
        pc = sh.run('printf "%s|" "$PROMPT_COMMAND"; echo')
        self.assertEqual(pc, ["__nlsh_status_save", "__user_hook", "__nlsh_precmd|"])

    def test_existing_prompt_command_array_kept_and_resource_idempotent(self):
        sh = self.shell(prompt_command="array")
        self.assertEqual(sh.run('declare -p PROMPT_COMMAND'),
                         ['declare -a PROMPT_COMMAND=([0]="__nlsh_status_save" [1]="__user_hook" [2]="__nlsh_precmd")'])
        sh.run(f". {shlex.quote(BASH_FILE)}")
        self.assertEqual(sh.run('declare -p PROMPT_COMMAND'),
                         ['declare -a PROMPT_COMMAND=([0]="__nlsh_status_save" [1]="__user_hook" [2]="__nlsh_precmd")'])
        self.assertEqual(sh.run("sl"), ["ORIG-CNF: sl"])  # original handler survived re-sourcing
        self.assertEqual(sh.run("echo \"$PS0\" | grep -o __nlsh_seq | wc -l"), ["1"])

    # -- hotkey --------------------------------------------------------------------
    def test_hotkey_rewrites_line_in_place(self):
        sh = self.shell()
        sh.type("wifi'yi kapat", enter=False)
        sh.keys("M-Enter")
        sh.wait_prompt("echo wifi-off")
        self.assertTrue(self.requests_for("Request: wifi'yi kapat"))
        # Not executed: the line is still being edited.
        self.assertNotIn("\nwifi-off\n", sh.screen())
        sh.keys("Enter")
        sh.wait_text(r"^wifi-off$")
        sh.wait_prompt()

    def test_ctrl_c_during_hotkey(self):
        sh = self.shell()
        stty_before = sh.run("stty -g")
        sh.type("yavaş kısayol isteği", enter=False)
        sh.keys("M-Enter")
        time.sleep(1.0)
        sh.keys("C-c")
        sh.wait(lambda: sh.last_line().startswith(PROMPT), "istem")
        time.sleep(0.5)
        sh.keys("C-u")
        self.assertEqual(sh.run("echo alive"), ["alive"])
        self.assertEqual(sh.run("stty -g"), stty_before)
        self.assertNotIn("Traceback", sh.screen())

    # -- failures and explanations ----------------------------------------------------
    def test_generic_failure_hint_and_neden_in_tmux(self):
        sh = self.shell()
        sh.type("ls /nonexistent-nlsh2")
        sh.wait_text(r"^nlsh: komut çıkış kodu 2 ile döndü\. Açıklama için: neden$")
        sh.wait_prompt()
        # Pressing Enter on an empty line must not repeat the hint.
        sh.keys("Enter")
        sh.wait_prompt()
        self.assertEqual(sh.screen().count("çıkış kodu 2 ile döndü"), 1)
        sh.type("neden")
        sh.wait_text(r"^nlsh: Şu yüzden oldu: stub: ls dizini bulamadı$")
        sh.wait_prompt()
        req = self.requests_for("Command: ls /nonexistent-nlsh2")
        self.assertTrue(req)
        self.assertIn("cannot access", json.dumps(req[-1], ensure_ascii=False))

    def test_neden_outside_tmux_asks_before_rerun(self):
        sh = self.shell()
        sh.type("ls /nonexistent-nlsh3")
        sh.wait_prompt()
        sh.type("TMUX= neden")
        sh.wait_text(r"yeniden çalıştırılsın mı\? \[e/H\]\s*$")
        self.assertFalse(self.requests_for("Command: ls /nonexistent-nlsh3"))
        sh.type("h")
        sh.wait_text(r"çıktısı olmadan")
        sh.wait_prompt()
        first = self.requests_for("Command: ls /nonexistent-nlsh3")
        self.assertEqual(len(first), 1)
        self.assertIn("(not available)", json.dumps(first[0], ensure_ascii=False))
        sh.type("TMUX= neden")
        sh.wait_text(r"yeniden çalıştırılsın mı\? \[e/H\]\s*$")
        sh.type("e")
        sh.wait_text(r"^nlsh: Şu yüzden oldu: stub: ls dizini bulamadı$")
        sh.wait_prompt()
        second = self.requests_for("Command: ls /nonexistent-nlsh3")
        self.assertEqual(len(second), 2)
        self.assertIn("cannot access", json.dumps(second[1], ensure_ascii=False))

    def test_endpoint_down(self):
        sh = Shell(self, f"http://127.0.0.1:{free_port()}/v1")
        self.addCleanup(sh.close)
        sh.type("en büyük dosyaları göster")
        sh.wait_text(r"^nlsh: Model sunucusuna bağlanılamadı")
        sh.wait_prompt()
        self.assertNotIn("Traceback", sh.screen())
        self.assertEqual(sh.run("echo alive"), ["alive"])

    def test_nlsh_function_with_real_first_word(self):
        sh = self.shell()
        sh.type("nlsh en büyük 5 dosyayı göster")
        sh.wait_prompt("ls -lS | head -5")
        sh.keys("C-c")
        sh.wait_prompt()

    def executed(self, sh):
        path = os.path.join(sh.dir, "runner.log")
        if not os.path.exists(path):
            return []
        with open(path, encoding="utf-8") as fh:
            return [json.loads(line)["payload"]["argv"] for line in fh if '"execute"' in line]

    # -- explicit calls: ai = nlsh, desktop actions first ------------------------------
    def test_ai_runs_a_desktop_action_or_prefills_a_command(self):
        sh = self.shell()
        self.assertEqual(sh.run("type -t ai"), ["function"])
        sh.type("ai karanlık moda geç")
        sh.wait_text(r"^nlsh: Koyu tema uygulandı\.$")
        sh.wait_prompt()
        self.assertIn("nlsh: Tema: Koyu tema uygulanacak.", sh.screen())
        self.assertIn(["gsettings", "set", "org.gnome.desktop.interface", "color-scheme", "prefer-dark"],
                      self.executed(sh))
        self.assertEqual(sh.run('echo "rc=$?"'), ["rc=0"])
        sh.clear()
        sh.type("ai en büyük 5 dosyayı göster")      # selector: none -> the shell command
        sh.wait_prompt("ls -lS | head -5")
        sh.keys("C-c")
        sh.wait_prompt()
        sh.type("nlsh karanlık moda geç")
        sh.wait_text(r"^nlsh: Koyu tema uygulandı\.$")
        sh.wait_prompt()

    def test_bare_sentence_and_hotkey_never_ask_for_an_action(self):
        sh = self.shell()
        sh.type("switch to dark mode now")
        sh.wait_text(r"^nlsh: Bunu bir komuta")
        sh.wait_prompt()
        sh.type("switch to dark mode later", enter=False)
        sh.keys("M-Enter")
        sh.wait(lambda: self.requests_for("switch to dark mode later"), "hotkey request")
        time.sleep(0.5)
        sh.keys("C-u")
        sh.wait_prompt()
        self.assertEqual([r for r in self.requests_for("switch to dark mode") if r["stage"] == "act"], [])
        self.assertEqual(self.executed(sh), [])

    def test_quoted_request_reaches_the_model_without_quotes(self):
        sh = self.shell()
        sh.type('ai "wifi\'yi kapat"')
        sh.wait_prompt("echo wifi-off")
        sh.keys("C-c")
        sh.wait_prompt()
        acts = [r for r in self.requests_for("wifi'yi kapat") if r["stage"] == "act"]
        self.assertEqual(acts[-1]["body"]["messages"][-1]["content"], "wifi'yi kapat")

    def test_sentence_starting_with_a_subcommand_word(self):
        sh = self.shell()
        sh.type("ai help en büyük 5 dosyayı göster")
        sh.wait_prompt("ls -lS | head -5")
        sh.keys("C-c")
        sh.wait_prompt()
        self.assertTrue(self.requests_for("help en büyük 5 dosyayı göster"))
        self.assertNotIn("Kullanım:", sh.screen())

    def test_short_names_left_alone_when_taken(self):
        other = os.path.join(tempfile.mkdtemp(prefix="nlsh-other-"), "bin")
        os.makedirs(other)
        self.addCleanup(shutil.rmtree, os.path.dirname(other), True)
        for name in ("ai", "why"):
            with open(os.path.join(other, name), "w") as fh:
                fh.write(f"#!/bin/sh\necho OTHER-{name} \"$@\"\n")
            os.chmod(os.path.join(other, name), 0o755)
        sh = self.shell(extra_rc=f"PATH={shlex.quote(other)}:$PATH")
        self.assertEqual(sh.run("ai x y"), ["OTHER-ai x y"])
        self.assertEqual(sh.run("why"), ["OTHER-why"])
        self.assertEqual(sh.run("type -t nlsh neden"), ["function", "function"])
        sh = self.shell(extra_rc="alias ai='echo ALIAS'; why() { echo USERFN; }")
        self.assertEqual(sh.run("ai x"), ["ALIAS x"])
        self.assertEqual(sh.run("why"), ["USERFN"])
        # nlsh's own launcher on PATH under the name ai (the package's /usr/bin/ai) is ours.
        mine = os.path.join(tempfile.mkdtemp(prefix="nlsh-mine-"))
        self.addCleanup(shutil.rmtree, mine, True)
        os.symlink(os.path.join(ROOT, "bin", "nlsh"), os.path.join(mine, "ai"))
        sh = self.shell(extra_rc=f"PATH={shlex.quote(mine)}:$PATH")
        self.assertEqual(sh.run("type -t ai why"), ["function", "function"])

    def test_why_and_the_english_hint(self):
        sh = self.shell(extra_rc="export NLSH_LANG=en")
        sh.type("ls /nonexistent-nlsh4")
        sh.wait_text(r"^nlsh: the command returned exit code 2\. To explain it: why$")
        sh.wait_prompt()
        sh.type("why")
        sh.wait_text(r"^nlsh: Cause: stub: ls dizini bulamadı$")
        sh.wait_prompt()
        sh.type("ai why")
        sh.wait_text(r"(?s)Cause: stub: ls dizini bulamadı.*Cause: stub: ls dizini bulamadı")
        sh.wait_prompt()

    def test_no_exit_status_hint_after_nlsh_itself(self):
        sh = self.shell()
        sh.type('ai do "bana bir şiir yaz"')                # selector: none -> exit status 3
        sh.wait_text(r"^nlsh: Bunu yapamam")
        sh.wait_prompt()
        self.assertEqual(sh.run('echo "rc=$?"'), ["rc=3"])
        sh.type('nlsh do "bana bir şiir yaz"')
        sh.wait_prompt()
        self.assertNotIn("çıkış kodu", sh.screen())

    # -- readline path: the suggestion is an ordinary command line -----------------
    def test_status_is_the_commands_own(self):
        sh = self.shell()
        sh.type("çıkış kodu üç olsun")
        sh.wait_prompt("(exit 3)")
        sh.keys("Enter")
        sh.wait_text(r"^nlsh: komut çıkış kodu 3 ile döndü\. Açıklama için: neden$")
        sh.wait_prompt()
        self.assertEqual(sh.run('echo "rc=$? st=$NLSH_STATUS"'), ["rc=3 st=3"])
        self.assertEqual(sh.run("trap -p"), [])  # ( ... ): the one-shot trap never fired, still removed

    def test_declare_runs_at_top_level(self):
        sh = self.shell()
        sh.type("değişkeni tanımla")
        sh.wait_prompt("declare NLSH_D=7")
        sh.keys("Enter")
        sh.wait_prompt()
        self.assertEqual(sh.run('echo "D=${NLSH_D-unset}"'), ["D=7"])

    def test_programmable_completion_on_prefilled_line(self):
        sh = self.shell(extra_rc="complete -W 'alfabe' echo")
        sh.type("tamamlamayı dene")
        sh.wait_prompt("echo al")
        sh.keys("Tab")
        sh.wait_prompt("echo alfabe")
        sh.keys("Enter")
        sh.wait_text(r"^alfabe$")
        sh.wait_prompt()
        hist = sh.run("history 2")
        self.assertRegex(hist[0], r"^\s*\d+\s+echo alfabe$")

    def test_no_answer_ping_pong_after_injection(self):
        # Every redraw of the prefilled prompt sends ESC[5n again; the answers must
        # be swallowed without another redraw, or the shell spins.
        sh = self.shell()
        pid = sh.run("echo $$")[0]
        sh.type("işaret dosyası oluştur")
        sh.wait_prompt("touch MARKER")
        sh.keys("C-l")
        sh.wait(lambda: sh.lines() == [sh.prompt_line("touch MARKER")], "Ctrl-L sonrası istem")
        before = cpu_seconds(pid)
        time.sleep(1.0)
        self.assertLess(cpu_seconds(pid) - before, 0.3)
        self.assertEqual(sh.last_line(), sh.prompt_line("touch MARKER"))
        self.assertNoReplyGarbage(sh)
        sh.keys("Enter")
        sh.wait_prompt()
        self.assertTrue(os.path.exists(os.path.join(sh.work, "MARKER")))

    def test_ps1_is_restored(self):
        sh = self.shell()
        before = sh.run("declare -p PS1")
        sh.type("işaret dosyası oluştur")
        sh.wait_prompt("touch MARKER")
        sh.keys("C-c")
        sh.wait_prompt()
        self.assertEqual(sh.run("declare -p PS1"), before)
        sh.type("işaret dosyası oluştur")
        sh.wait_prompt("touch MARKER")
        sh.keys("Enter")
        sh.wait_prompt()
        self.assertEqual(sh.run("declare -p PS1"), before)

    def test_existing_debug_trap_kept_and_chained(self):
        sh = self.shell(extra_rc="__dbg=(); trap '__dbg+=(\"$BASH_COMMAND\")' DEBUG")
        trap_before = sh.run("trap -p DEBUG")
        sh.type("olmayan dosyayı göster")
        sh.wait_prompt("cat /nonexistent-nlsh")
        sh.keys("Enter")
        sh.wait_text(r"^nlsh: Şu yüzden oldu: stub: cat dosyayı bulamadı$")  # stderr still captured
        sh.wait_prompt()
        self.assertEqual(sh.run("trap -p DEBUG"), trap_before)
        # The user's trap also ran for the suggested command.
        self.assertEqual(sh.run("printf '%s\\n' \"${__dbg[@]}\" | grep -cx 'cat /nonexistent-nlsh'"), ["1"])

    def test_vi_mode(self):
        sh = self.shell(extra_rc="set -o vi")
        sh.type("işaret dosyası oluştur")
        sh.wait_prompt("touch MARKER")
        sh.keys("Escape")  # command mode; Ctrl-L redraws, its ESC[0n arrives in vi-command
        time.sleep(0.6)
        sh.keys("C-l")
        time.sleep(0.5)
        sh.keys("A")
        sh.type("2")
        sh.wait_prompt()
        self.assertTrue(os.path.exists(os.path.join(sh.work, "MARKER2")))
        self.assertNoReplyGarbage(sh)

    def test_resourced_twice_still_injects(self):
        sh = self.shell()
        sh.run(f". {shlex.quote(BASH_FILE)}; . {shlex.quote(BASH_FILE)}")
        sh.type("çıkış kodu üç olsun")
        sh.wait_prompt("(exit 3)")
        sh.keys("Enter")
        sh.wait_prompt()
        self.assertEqual(sh.run('echo "rc=$?"'), ["rc=3"])
        self.assertEqual(sh.run("echo \"$PROMPT_COMMAND\" | grep -c __nlsh_precmd"), ["1"])

    # -- terminals that do not answer like tmux -------------------------------------
    def test_terminal_without_answer_falls_back_to_read_e(self):
        sh = self.shell(dsr="drop")
        marker = os.path.join(sh.work, "MARKER")
        sh.type("işaret dosyası oluştur")
        sh.wait_prompt("touch MARKER")  # first time: after the probe times out
        sh.keys("Enter")
        sh.wait_prompt()
        self.assertTrue(os.path.exists(marker))
        hist = sh.run("history 3")
        self.assertRegex(hist[0], r"^\s*\d+\s+işaret dosyası oluştur$")
        self.assertRegex(hist[1], r"^\s*\d+\s+touch MARKER$")
        self.assertEqual(sh.run('echo "dsr=$__nlsh_dsr_ok"'), ["dsr=0"])
        sh.type("değişken ayarla")  # straight to read -e now
        sh.wait_prompt("export NLSH_T=42")
        sh.keys("C-c")
        sh.wait_prompt()
        self.assertNoReplyGarbage(sh)

    def test_late_answer_is_swallowed(self):
        sh = self.shell(dsr="delay:1.5", extra_rc="__nlsh_dsr_timeout=0.3")
        sh.type("işaret dosyası oluştur")
        sh.wait_prompt("touch MARKER")  # read -e fallback; the answer lands inside it
        time.sleep(2.0)
        self.assertEqual(sh.last_line(), sh.prompt_line("touch MARKER"))
        sh.keys("Enter")
        sh.wait_prompt()
        self.assertTrue(os.path.exists(os.path.join(sh.work, "MARKER")))
        self.assertNoReplyGarbage(sh)

    def test_enter_before_answer_neither_runs_nor_loses_it(self):
        sh = self.shell(dsr="delay:0.8", extra_rc="__nlsh_dsr_timeout=3")
        marker = os.path.join(sh.work, "MARKER")
        sh.type("işaret dosyası oluştur")
        sentence = sh.prompt_line("işaret dosyası oluştur")
        sh.wait(lambda: sh.lines()[-2:] == [sentence, sh.prompt_line()], "boş istem (yanıt yolda)")
        sh.keys("Enter")  # before ESC[0n is back
        sh.wait_prompt("touch MARKER")
        self.assertFalse(os.path.exists(marker))
        time.sleep(1.2)  # the second answer is swallowed
        self.assertEqual(sh.last_line(), sh.prompt_line("touch MARKER"))
        sh.keys("C-c")
        sh.wait_prompt()
        self.assertFalse(os.path.exists(marker))
        self.assertEqual(sh.run('echo "dsr=$__nlsh_dsr_ok"'), ["dsr=1"])  # still the readline path
        self.assertNoReplyGarbage(sh)

    def test_hook_replacing_ps1_after_nlsh(self):
        sh = self.shell()
        sh.run("__late() { PS1=$__ps1; }; __ps1=$PS1; PROMPT_COMMAND+=$'\\n__late'")
        sh.clear()
        sh.type("işaret dosyası oluştur")
        sentence = sh.prompt_line("işaret dosyası oluştur")
        sh.wait(lambda: sh.lines()[-2:] == [sentence, sh.prompt_line()], "boş istem")
        time.sleep(0.5)
        sh.keys("Enter")  # nothing was injected; the next prompt offers it via read -e
        sh.wait_prompt("touch MARKER")
        sh.keys("Enter")
        sh.wait_prompt()
        self.assertTrue(os.path.exists(os.path.join(sh.work, "MARKER")))
        self.assertEqual(sh.run('echo "dsr=$__nlsh_dsr_ok"'), ["dsr=0"])


@unittest.skipUnless(have_tools(), "tmux ve bash gerekli (Linux/WSL)")
class FallbackPrefillTest(PrefillBehaviour, _ShellCase):
    """NLSH_PREFILL=read: the read -e offer, as on terminals that do not answer ESC[5n."""
    PREFILL = "read"

    def test_fallback_is_used_and_keeps_its_known_limits(self):
        sh = self.shell()
        sh.type("çıkış kodu üç olsun")
        sh.wait_prompt("(exit 3)")
        sh.keys("Enter")
        sh.wait_prompt()
        # $? is the sentence's status (README limitation); NLSH_STATUS has the command's.
        self.assertEqual(sh.run('echo "rc=$? st=$NLSH_STATUS dsr=$__nlsh_dsr_ok"'), ["rc=0 st=3 dsr=-1"])


if __name__ == "__main__":
    unittest.main()
