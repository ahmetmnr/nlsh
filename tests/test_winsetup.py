"""The Windows installer (nlsh/winsetup.py, windows/install.ps1, windows/uninstall.ps1), `nlsh setup`
on Windows and `nlsh doctor`'s Windows checks.

Everything is redirected into throw-away folders: LOCALAPPDATA / APPDATA, a JSON file instead of
HKCU\\Environment (NLSH_USER_ENV_FILE), fake PowerShell profiles (NLSH_PROFILE_DESKTOP / _CORE, so no
PowerShell is asked), a fake execution policy that is only logged when "changed"
(NLSH_EXECUTION_POLICY, NLSH_EXECUTION_POLICY_LOG), a fake task list (NLSH_SCHTASKS_FAKE) and a
temporary Start-menu folder (NLSH_START_MENU_DIR). The real profiles, PATH, Start menu, scheduled
tasks and execution policy are never touched. The file logic runs on any OS; the .ps1 scripts,
the Mark of the Web, the .lnk shortcut and a real folder lock only on Windows."""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from nlsh import doctor, i18n, winsetup
from tests.helpers import BIN, ROOT, free_port, isolated_env, make_config
from tests.stub_server import StubServer

WINDOWS = sys.platform == "win32"
POWERSHELL = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "WindowsPowerShell", "v1.0",
                          "powershell.exe")
REG_EXPAND_SZ = 2
ORIGINAL_PATH = r"C:\Tools;%USERPROFILE%\bin;"


class Sandbox:
    """A throw-away user: folders, a fake user environment, fake profiles, fake tasks."""

    def __init__(self, testcase, policy="CurrentUser=RemoteSigned", core=True):
        self.tmp = tempfile.mkdtemp(prefix="nlsh-winsetup-")
        testcase.addCleanup(shutil.rmtree, self.tmp, True)
        p = lambda *parts: os.path.join(self.tmp, *parts)        # noqa: E731
        self.local, self.roaming = p("Local"), p("Roaming")
        os.makedirs(self.local)
        os.makedirs(self.roaming)
        self.env_file = p("environment.json")
        with open(self.env_file, "w", encoding="utf-8") as fh:
            json.dump({"Path": {"value": ORIGINAL_PATH, "type": REG_EXPAND_SZ}}, fh)
        self.profile51 = p("Documents", "WindowsPowerShell", "Microsoft.PowerShell_profile.ps1")
        self.profile7 = p("Documents", "PowerShell", "Microsoft.PowerShell_profile.ps1")
        self.policy_log = p("policy.log")
        self.tasks = p("tasks.json")
        self.start_menu = p("Start Menu", "Programs")
        env = {k: v for k, v in os.environ.items()
               if not k.startswith(("NLSH_", "XDG_")) and k.upper() not in ("PSEXECUTIONPOLICYPREFERENCE", "PYTHONPATH")}
        env.update(LOCALAPPDATA=self.local, APPDATA=self.roaming, NLSH_USER_ENV_FILE=self.env_file,
                   NLSH_PROFILE_DESKTOP=self.profile51, NLSH_EXECUTION_POLICY=policy,
                   NLSH_EXECUTION_POLICY_LOG=self.policy_log, NLSH_SCHTASKS_FAKE=self.tasks,
                   NLSH_START_MENU_DIR=self.start_menu, NLSH_LANG="en", PYTHONIOENCODING="utf-8",
                   NLSH_VOICE_HOME=p("voice-home"), USERPROFILE=self.tmp)
        if core:
            env["NLSH_PROFILE_CORE"] = self.profile7
        if not WINDOWS:
            env["NLSH_CONFIG"] = os.path.join(self.roaming, "nlsh", "config.toml")
        self.env = env
        self.base = os.path.join(self.local, "Programs", "nlsh")
        self.app = os.path.join(self.base, "app")
        self.bin = os.path.join(self.base, "bin")
        self.config = os.path.join(self.roaming, "nlsh", "config.toml")

    def path_value(self):
        with open(self.env_file, encoding="utf-8") as fh:
            return json.load(fh).get("Path", {}).get("value")

    def write(self, path, data):
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with open(path, "wb") as fh:
            fh.write(data)

    def read(self, path):
        with open(path, "rb") as fh:
            return fh.read()

    def listing(self, top):
        """The files under `top` (without the __pycache__ folders a run of the installed copy leaves)."""
        out = []
        for dirpath, dirs, files in os.walk(top):
            dirs[:] = [d for d in dirs if d != "__pycache__"]
            for f in files:
                out.append(os.path.relpath(os.path.join(dirpath, f), top))
        return sorted(out)


class Answers:
    """ask(prompt) for the installer: the given answers in order (then no); the prompts are kept."""

    def __init__(self, *answers):
        self.answers = list(answers)
        self.prompts = []

    def __call__(self, prompt):
        self.prompts.append(prompt)
        return self.answers.pop(0) if self.answers else False


# --- the pieces ---------------------------------------------------------------------------------------

class PathValueTest(unittest.TestCase):
    ENV = {"USERPROFILE": r"C:\Users\x", "LOCALAPPDATA": r"C:\Users\x\AppData\Local"}

    def test_add_once_and_remove_only_ours(self):
        ours = r"C:\Users\x\AppData\Local\Programs\nlsh\bin"
        value, changed = winsetup.path_add(r"C:\A;%USERPROFILE%\bin", ours, self.ENV)
        self.assertTrue(changed)
        self.assertEqual(value, r"C:\A;%USERPROFILE%\bin;" + ours)
        self.assertEqual(winsetup.path_add(value, ours + "\\", self.ENV), (value, False))
        # already there in another spelling (an unexpanded variable, other case)
        other = r"C:\A;%LOCALAPPDATA%\programs\NLSH\bin"
        self.assertEqual(winsetup.path_add(other, ours, self.ENV), (other, False))
        self.assertEqual(winsetup.path_add("", ours, self.ENV), (ours, True))
        self.assertEqual(winsetup.path_add("C:\\A;", ours, self.ENV), ("C:\\A;" + ours + ";", True))
        self.assertEqual(winsetup.path_remove("C:\\A;" + ours + ";", ours, self.ENV), ("C:\\A;", True))
        self.assertEqual(winsetup.path_remove(value, ours, self.ENV), (r"C:\A;%USERPROFILE%\bin", True))
        self.assertEqual(winsetup.path_remove(other, ours, self.ENV), (r"C:\A", True))
        self.assertEqual(winsetup.path_remove("C:\\A;" + ours + ";", ours, self.ENV), ("C:\\A;", True))
        self.assertEqual(winsetup.path_remove(r"C:\A;C:\B", ours, self.ENV), (r"C:\A;C:\B", False))

    def test_file_store(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        store = winsetup.FileEnv(os.path.join(tmp, "env.json"))
        self.assertEqual(store.get("Path"), (None, None))
        store.set("Path", "C:\\x", 1)
        self.assertEqual(store.get("Path"), ("C:\\x", 1))
        store.delete("Path")
        self.assertEqual(store.get("Path"), (None, None))
        self.assertTrue(store.broadcast())


class ProfileBlockTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nlsh-profile-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        # Windows paths as strings (only the profile file itself is real), so this runs on any OS.
        self.env = {"LOCALAPPDATA": "C:\\Users\\x\\AppData\\Local", "XDG_STATE_HOME": os.path.join(self.tmp, "state")}
        self.shell = "C:\\Users\\x\\AppData\\Local\\Programs\\nlsh\\app\\shell\\nlsh.ps1"
        self.lines = winsetup.block_lines(self.shell, self.env)
        self.path = os.path.join(self.tmp, "Documents", "WindowsPowerShell", "Microsoft.PowerShell_profile.ps1")

    def write(self, data):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        with open(self.path, "wb") as fh:
            fh.write(data)

    def read(self):
        with open(self.path, "rb") as fh:
            return fh.read()

    def round_trip(self, original):
        self.write(original)
        self.assertEqual(winsetup.add_profile_block(self.path, self.lines, self.env), "added")
        after = self.read()
        self.assertEqual(winsetup.add_profile_block(self.path, self.lines, self.env), "present")
        self.assertEqual(self.read(), after)                      # idempotent
        self.assertTrue(winsetup.profile_has_block(self.path))
        self.assertEqual(winsetup.block_target(self.path, self.env), self.shell)
        self.assertTrue(winsetup.remove_profile_block(self.path, self.env))
        self.assertEqual(self.read(), original)                   # byte for byte
        self.assertFalse(winsetup.remove_profile_block(self.path, self.env))
        return after

    def test_the_block(self):
        self.assertEqual(self.lines[0], "# >>> nlsh >>>")
        self.assertEqual(self.lines[-1], "# <<< nlsh <<<")
        self.assertEqual(self.lines[2], 'if (Test-Path -LiteralPath "$env:LOCALAPPDATA\\Programs\\nlsh\\app\\shell\\'
                                        'nlsh.ps1") { . "$env:LOCALAPPDATA\\Programs\\nlsh\\app\\shell\\nlsh.ps1" }')
        self.assertIn("nlsh setup --undo", self.lines[1])
        for line in self.lines:
            line.encode("ascii")
        # elsewhere: a single-quoted literal path, quotes doubled
        other = winsetup.block_lines("D:\\Tom's tools\\nlsh\\shell\\nlsh.ps1", self.env)[2]
        self.assertEqual(other, "if (Test-Path -LiteralPath 'D:\\Tom''s tools\\nlsh\\shell\\nlsh.ps1') "
                                "{ . 'D:\\Tom''s tools\\nlsh\\shell\\nlsh.ps1' }")

    def test_new_file_is_utf8_with_bom_and_goes_away_again(self):
        self.assertEqual(winsetup.add_profile_block(self.path, self.lines, self.env), "added")
        data = self.read()
        self.assertTrue(data.startswith(b"\xef\xbb\xbf# >>> nlsh >>>\r\n"))
        self.assertTrue(data.endswith(b"# <<< nlsh <<<\r\n"))
        self.assertTrue(winsetup.remove_profile_block(self.path, self.env))
        self.assertFalse(os.path.exists(self.path))              # it held nothing else

    def test_existing_files_keep_their_bytes(self):
        after = self.round_trip(b"\xef\xbb\xbfSet-Alias ll Get-ChildItem\r\n# \xc3\xbc\r\n")
        self.assertTrue(after.startswith(b"\xef\xbb\xbfSet-Alias ll Get-ChildItem\r\n# \xc3\xbc\r\n# >>> nlsh >>>\r\n"))
        after = self.round_trip(b"Import-Module posh-git\n$x = 1\n")             # LF stays LF
        self.assertIn(b"$x = 1\n# >>> nlsh >>>\n", after)
        self.assertNotIn(b"\r", after)
        after = self.round_trip(b"# ANSI \xfc\xe7\r\nSet-Alias ll Get-ChildItem")  # no final line break
        self.assertTrue(after.startswith(b"# ANSI \xfc\xe7\r\nSet-Alias ll Get-ChildItem\r\n# >>> nlsh >>>"))
        text = "\ufeffSet-Alias ll Get-ChildItem\r\n# ş\r\n"
        after = self.round_trip(text.encode("utf-16-le"))                       # Windows PowerShell's "Unicode"
        self.assertTrue(after.decode("utf-16-le").endswith("# <<< nlsh <<<\r\n"))

    def test_text_after_the_block_and_updates(self):
        self.write(b"a\r\n")
        winsetup.add_profile_block(self.path, self.lines, self.env)
        with open(self.path, "ab") as fh:
            fh.write(b"b\r\n")
        moved = winsetup.block_lines("D:\\nlsh\\shell\\nlsh.ps1", self.env)
        self.assertEqual(winsetup.add_profile_block(self.path, moved, self.env), "updated")
        self.assertEqual(self.read().count(b"# >>> nlsh >>>"), 1)
        self.assertEqual(winsetup.block_target(self.path, self.env), "D:\\nlsh\\shell\\nlsh.ps1")
        self.assertTrue(winsetup.remove_profile_block(self.path, self.env))
        self.assertEqual(self.read(), b"a\r\nb\r\n")

    def test_an_unclosed_block_is_left_alone(self):
        self.write(b"# >>> nlsh >>>\r\nmine\r\n")
        with self.assertRaises(winsetup.ProfileError):
            winsetup.add_profile_block(self.path, self.lines, self.env)
        self.assertFalse(winsetup.remove_profile_block(self.path, self.env))
        self.assertEqual(self.read(), b"# >>> nlsh >>>\r\nmine\r\n")


class PieceTest(unittest.TestCase):
    def test_launcher(self):
        env = {"LOCALAPPDATA": r"C:\Users\x\AppData\Local", "ProgramFiles": r"C:\Program Files"}
        text = winsetup.launcher_text(r"C:\Program Files\Python313\python.exe",
                                      r"C:\Users\x\AppData\Local\Programs\nlsh\app\bin\nlsh", env)
        self.assertEqual(text.splitlines()[2], '"%ProgramFiles%\\Python313\\python.exe" -X utf8 '
                                               '"%LOCALAPPDATA%\\Programs\\nlsh\\app\\bin\\nlsh" %*')
        self.assertIn("rem nlsh launcher", text)
        self.assertTrue(text.endswith("exit /b %ERRORLEVEL%\r\n"))
        self.assertEqual(winsetup._cmd_path(r"D:\100%\python.exe", env), r"D:\100%%\python.exe")

    def test_other_ai_on_path(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        ours, theirs = os.path.join(tmp, "ours"), os.path.join(tmp, "theirs")
        os.makedirs(ours)
        os.makedirs(theirs)
        with open(os.path.join(ours, "ai.cmd"), "w") as fh:
            fh.write("@echo off\r\nrem nlsh launcher\r\n")
        env = {"PATH": os.pathsep.join([ours, theirs]).replace(os.pathsep, ";"), "PATHEXT": ".EXE;.CMD"}
        self.assertIsNone(winsetup.other_program("ai", env))
        with open(os.path.join(theirs, "ai.exe"), "wb") as fh:
            fh.write(b"MZ")
        self.assertEqual(winsetup.other_program("ai", env), os.path.join(theirs, "ai.exe"))
        self.assertIsNone(winsetup.other_program("ai", env, skip=[theirs]))

    def test_policies(self):
        def verdict(edition, **pol):
            policies = {s: "Undefined" for s in winsetup.SCOPES}
            policies.update(pol)
            host = winsetup.Host(edition, policies=policies, effective=winsetup._effective(policies, edition))
            return winsetup.policy_verdict(host)[:2]
        D, C = winsetup.DESKTOP, winsetup.CORE
        self.assertEqual(verdict(D), ("blocked", "Restricted"))            # the Windows client default
        self.assertEqual(verdict(C), ("ok", "RemoteSigned"))               # PowerShell 7's default
        self.assertEqual(verdict(D, CurrentUser="RemoteSigned"), ("ok", "RemoteSigned"))
        self.assertEqual(verdict(D, LocalMachine="AllSigned"), ("blocked", "AllSigned"))
        self.assertEqual(verdict(D, CurrentUser="RemoteSigned", LocalMachine="AllSigned"), ("ok", "RemoteSigned"))
        self.assertEqual(verdict(D, MachinePolicy="AllSigned", CurrentUser="Bypass"), ("gpo", "AllSigned"))
        self.assertEqual(verdict(D, UserPolicy="RemoteSigned"), ("ok", "RemoteSigned"))
        self.assertEqual(winsetup.policy_verdict(winsetup.Host(D))[0], "unknown")
        self.assertEqual(winsetup._fake_policies("CurrentUser=Restricted; UserPolicy=AllSigned")["UserPolicy"],
                         "AllSigned")

    def test_fake_hosts(self):
        hosts = winsetup.find_hosts({"NLSH_PROFILE_DESKTOP": "p51", "NLSH_EXECUTION_POLICY": "LocalMachine=Bypass"})
        self.assertEqual([(h.label, h.profile, h.effective) for h in hosts], [("Windows PowerShell 5.1", "p51", "Bypass")])
        hosts = winsetup.find_hosts({"NLSH_PROFILE_DESKTOP": "a", "NLSH_PROFILE_CORE": "b"})
        self.assertEqual([h.label for h in hosts], ["Windows PowerShell 5.1", "PowerShell 7"])

    def test_program_files(self):
        files = dict(winsetup.program_files(ROOT))
        names = {f.replace("\\", "/") for f in files}
        for expected in ("nlsh/cli.py", "bin/nlsh", "windows/install.ps1", "windows/uninstall.ps1", "windows/ai.cmd",
                         "config.example.toml", "README.md", "nlsh/winsetup.py"):
            self.assertIn(expected, names)
        self.assertFalse([n for n in names if "__pycache__" in n or n.endswith(".pyc")])
        self.assertFalse([n for n in names if n.startswith(("tests/", "dist/", "packaging/", "vm/"))])

    def test_ps1_files_are_utf8_with_a_bom(self):
        for name in ("install.ps1", "uninstall.ps1"):
            with open(os.path.join(ROOT, "windows", name), "rb") as fh:
                data = fh.read()
            self.assertTrue(data.startswith(b"\xef\xbb\xbf"), name)        # Windows PowerShell 5.1 reads them
            data.decode("utf-8")

    def test_refuses_to_run_on_linux_for_real(self):
        if WINDOWS:
            self.skipTest("Windows")
        with mock.patch.dict(os.environ, {"NLSH_LANG": "en"}):
            os.environ.pop("NLSH_USER_ENV_FILE", None)
            self.assertEqual(winsetup.main(["install"]), 1)


# --- the whole thing, in this process ----------------------------------------------------------------------

class InstallFlowTest(unittest.TestCase):
    """install() / uninstall() against a sandbox (any OS)."""

    def install(self, box, *answers, **opts):
        ask = Answers(*answers)
        with i18n.use("en"):
            rc = winsetup.install(dict({"--no-setup": True}, **opts), ask, environ=box.env, src=ROOT,
                                  python=sys.executable)
        self.assertEqual(rc, 0)
        return ask

    def uninstall(self, box, *answers, **opts):
        ask = Answers(*answers)
        with i18n.use("en"):
            rc = winsetup.uninstall(dict(opts), ask, environ=box.env)
        return rc, ask

    def test_install_twice_upgrade_and_uninstall(self):
        box = Sandbox(self, policy="CurrentUser=Undefined")
        box.write(box.profile51, b"Set-Alias ll Get-ChildItem")           # Notepad leaves no final line break
        original51 = box.read(box.profile51)
        ask = self.install(box, True, False, True)    # 5.1: yes, 7: no, policy (5.1 is Restricted): yes
        self.assertEqual(len(ask.prompts), 3, ask.prompts)
        self.assertIn("Windows PowerShell 5.1", ask.prompts[0])
        self.assertIn("Set-ExecutionPolicy -Scope CurrentUser RemoteSigned", ask.prompts[2])
        with open(box.policy_log, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "Desktop CurrentUser RemoteSigned\n")    # only logged: a fake
        self.assertTrue(os.path.isfile(os.path.join(box.app, "nlsh", "winsetup.py")))
        self.assertTrue(os.path.isfile(os.path.join(box.app, "shell", "nlsh.bash")))
        self.assertFalse([d for d, _s, _f in os.walk(box.app) if d.endswith("__pycache__")])
        with open(os.path.join(box.app, "nlsh-python.txt"), "rb") as fh:
            self.assertEqual(fh.read(), b"\xef\xbb\xbf" + sys.executable.encode("utf-8") + b"\r\n")
        self.assertEqual(sorted(os.listdir(box.bin)), ["ai.cmd", "nlsh.cmd"])
        self.assertEqual(box.path_value(), ORIGINAL_PATH + box.bin + ";")
        self.assertTrue(os.path.isfile(box.config))
        self.assertTrue(winsetup.profile_has_block(box.profile51))
        self.assertFalse(os.path.exists(box.profile7))
        with open(os.path.join(box.base, "install.json"), encoding="utf-8") as fh:
            manifest = json.load(fh)
        self.assertEqual(manifest["profiles"], [box.profile51])
        self.assertEqual(manifest["path"], {"entry": box.bin, "created": False})

        # Again: nothing more changes (the questions that are left: PowerShell 7, the fake policy).
        before = (box.listing(box.base), box.path_value(), box.read(box.profile51))
        with open(box.config, "a", encoding="utf-8") as fh:
            fh.write("# kullanıcı notu\n")
        self.install(box, False, False)
        self.assertEqual((box.listing(box.base), box.path_value(), box.read(box.profile51)), before)
        with open(box.config, encoding="utf-8") as fh:
            self.assertIn("kullanıcı notu", fh.read())

        # An older installation with stale files is replaced.
        stale = [os.path.join(box.app, "nlsh", "old_module.py"), os.path.join(box.app, "gone", "x.txt")]
        for path in stale:
            box.write(path, b"old")
        self.install(box, False, False)
        for path in stale:
            self.assertFalse(os.path.exists(path), path)
        self.assertEqual(box.listing(box.base), before[0])

        # Uninstall: everything back, config kept, then purged.
        voice = box.env["NLSH_VOICE_HOME"]
        box.write(os.path.join(voice, "models", "m.bin"), b"x" * 1000)
        cache = os.path.join(box.local, "nlsh", "cache", "start-apps.json")
        box.write(cache, b"{}")
        rc, ask = self.uninstall(box)
        self.assertEqual(rc, 0)
        self.assertEqual(ask.prompts, [])
        self.assertFalse(os.path.exists(box.base))
        self.assertEqual(box.path_value(), ORIGINAL_PATH)
        self.assertEqual(box.read(box.profile51), original51)
        self.assertTrue(os.path.isfile(box.config))
        self.assertFalse(os.path.exists(cache))
        rc, ask = self.uninstall(box, False, **{"--purge": True})        # the voice question: no
        self.assertEqual(rc, 0)
        self.assertFalse(os.path.exists(os.path.dirname(box.config)))
        self.assertTrue(os.path.isfile(os.path.join(voice, "models", "m.bin")))
        self.assertEqual(len(ask.prompts), 1)
        self.assertIn("voice engine", ask.prompts[0])
        rc, ask = self.uninstall(box, True, **{"--purge": True})
        self.assertFalse(os.path.exists(voice))

    def test_yes_never_changes_the_execution_policy(self):
        box = Sandbox(self, policy="CurrentUser=Undefined", core=False)
        with i18n.use("en"):
            winsetup.install({"--no-setup": True}, None, environ=box.env, src=ROOT, python=sys.executable)
        self.assertTrue(winsetup.profile_has_block(box.profile51))
        self.assertFalse(os.path.exists(box.policy_log))

    def test_options_and_a_foreign_ai(self):
        box = Sandbox(self, core=False)
        other = os.path.join(box.tmp, "other-bin")
        os.makedirs(other)
        with open(os.path.join(other, "ai.exe"), "wb") as fh:
            fh.write(b"MZ")
        box.env["PATH"] = other + ";" + box.env.get("PATH", "")
        box.env["PATHEXT"] = ".COM;.EXE;.BAT;.CMD"
        custom = os.path.join(box.tmp, "custom place")
        self.install(box, **{"--no-profile": True, "--no-path": True, "--install-dir": custom})
        self.assertEqual(os.listdir(os.path.join(custom, "bin")), ["nlsh.cmd"])      # no ai.cmd
        self.assertEqual(box.path_value(), ORIGINAL_PATH)
        self.assertFalse(os.path.exists(box.profile51))
        rc, _ask = self.uninstall(box, **{"--install-dir": custom})
        self.assertFalse(os.path.exists(custom))

    def test_reminders_and_keep_awake_state_on_uninstall(self):
        box = Sandbox(self, core=False)
        self.install(box, False)
        state = os.path.join(box.local, "nlsh", "state", "reminders")
        os.makedirs(state)
        now = time.time()
        for rid, due in (("aaaaaaaaaaaa", now + 3600), ("bbbbbbbbbbbb", now - 60)):
            with open(os.path.join(state, rid + ".json"), "w", encoding="utf-8") as fh:
                json.dump({"text": "çay", "minutes": 1, "created": now, "due": due}, fh)
        with open(box.tasks, "w", encoding="utf-8") as fh:
            json.dump(["\\nlsh-reminder-aaaaaaaaaaaa", "\\nlsh-reminder-bbbbbbbbbbbb", "\\nlsh-reminder-cccccccccccc",
                       "\\SomethingElse"], fh)
        rc, ask = self.uninstall(box, False)                    # keep the pending one
        self.assertEqual(len(ask.prompts), 1)
        with open(box.tasks, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), ["\\nlsh-reminder-aaaaaaaaaaaa", "\\SomethingElse"])
        self.assertTrue(os.path.isfile(os.path.join(state, "aaaaaaaaaaaa.json")))
        rc, ask = self.uninstall(box, True)
        with open(box.tasks, encoding="utf-8") as fh:
            self.assertEqual(json.load(fh), ["\\SomethingElse"])
        self.assertFalse(os.path.exists(os.path.join(state, "aaaaaaaaaaaa.json")))


@unittest.skipUnless(WINDOWS, "Windows only: NTFS streams and folder locks")
class WindowsFileTest(unittest.TestCase):
    def test_mark_of_the_web_is_not_copied(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        src = os.path.join(tmp, "src")
        shutil.copytree(os.path.join(ROOT, "shell"), os.path.join(src, "shell"))
        marked = os.path.join(src, "shell", "nlsh.bash")
        with open(marked + ":Zone.Identifier", "w") as fh:
            fh.write("[ZoneTransfer]\r\nZoneId=3\r\n")
        self.assertTrue(winsetup.has_motw(marked))
        files, motw = winsetup.copy_program(src, os.path.join(tmp, "dest"))
        self.assertEqual(motw, 1)
        self.assertFalse(winsetup.has_motw(os.path.join(tmp, "dest", "shell", "nlsh.bash")))

    def test_a_running_process_in_the_folder_means_an_update_in_place(self):
        box = Sandbox(self, core=False)
        with i18n.use("en"):
            winsetup.install({"--no-setup": True, "--no-profile": True}, None, environ=box.env, src=ROOT,
                             python=sys.executable)
        stale = os.path.join(box.app, "nlsh", "old_module.py")
        with open(stale, "w") as fh:
            fh.write("old")
        holder = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], cwd=box.app,
                                  stdin=subprocess.DEVNULL)
        self.addCleanup(holder.wait, 10)
        self.addCleanup(holder.kill)
        files, _marked, in_place = winsetup.install_program(ROOT, winsetup.Locations(box.env))
        self.assertTrue(in_place)
        self.assertFalse(os.path.exists(stale))
        self.assertTrue(os.path.isfile(os.path.join(box.app, "nlsh", "winsetup.py")))
        self.assertEqual(len(box.listing(box.app)), files)
        self.assertFalse([n for n in os.listdir(box.base) if n.startswith(".app-")])


# --- the scripts, end to end ----------------------------------------------------------------------------------

@unittest.skipUnless(WINDOWS and os.path.isfile(POWERSHELL), "Windows PowerShell 5.1 needed")
class ScriptTest(unittest.TestCase):
    def run_script(self, box, name, answers, *args, tree=ROOT):
        proc = subprocess.run([POWERSHELL, "-NoLogo", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File",
                               os.path.join(tree, "windows", name), *args], input=answers.encode("utf-8"),
                              env=box.env, capture_output=True, timeout=300)
        out = proc.stdout.decode("utf-8", "replace") + proc.stderr.decode("utf-8", "replace")
        self.assertEqual(proc.returncode, 0, out)
        self.assertNotIn("Traceback", out)
        return out

    def test_install_ps1_and_uninstall_ps1(self):
        box = Sandbox(self, policy="CurrentUser=Undefined")
        box.write(box.profile51, b"\xef\xbb\xbf# mine\r\n")
        out = self.run_script(box, "install.ps1", "y\ny\nn\nn\n")    # 5.1, 7, policy: no, setup: no
        self.assertIn("installing for this user", out)
        self.assertIn("Windows PowerShell 5.1: added the nlsh block", out)
        self.assertIn("PowerShell 7: added the nlsh block", out)
        self.assertIn("the execution policy is Restricted", out)
        self.assertIn("Not changed. To do it later", out)
        self.assertFalse(os.path.exists(box.policy_log))
        nlsh_cmd = os.path.join(box.bin, "nlsh.cmd")
        proc = subprocess.run([nlsh_cmd, "--version"], capture_output=True, env=box.env, timeout=60)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(proc.stdout.startswith(b"nlsh "))
        before = (box.listing(box.base), box.path_value(), box.read(box.profile51), box.read(box.profile7))
        out = self.run_script(box, "install.ps1", "", "-Yes", "-NoSetup")
        self.assertIn("the nlsh block is already in", out)
        self.assertEqual((box.listing(box.base), box.path_value(), box.read(box.profile51), box.read(box.profile7)),
                         before)
        out = self.run_script(box, "uninstall.ps1", "", tree=box.app)       # the installed copy removes itself
        self.assertIn("nlsh removed", out)
        self.assertNotIn("Could not delete", out)
        self.assertFalse(os.path.exists(box.base))
        self.assertEqual(box.path_value(), ORIGINAL_PATH)
        self.assertEqual(box.read(box.profile51), b"\xef\xbb\xbf# mine\r\n")
        self.assertFalse(os.path.exists(box.profile7))

    def test_turkish_messages(self):
        box = Sandbox(self, core=False)
        box.env["NLSH_LANG"] = "tr"
        out = self.run_script(box, "install.ps1", "h\n", "-NoSetup")
        self.assertIn("bu kullanıcı için", out)
        self.assertIn("profile dokunulmadı", out)
        out = self.run_script(box, "uninstall.ps1", "", "-Purge")
        self.assertIn("nlsh kaldırıldı", out)

    def test_profile_block_loads_the_script_in_powershell(self):
        """The block really dot-sources the shell script (a stub: generic over shell/nlsh.ps1)."""
        tmp = tempfile.mkdtemp(prefix="nlsh-ps-")
        self.addCleanup(shutil.rmtree, tmp, True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("NLSH_")}
        env["LOCALAPPDATA"] = os.path.join(tmp, "Local")
        for shell_file in (os.path.join(env["LOCALAPPDATA"], "Programs", "nlsh", "app", "shell", "nlsh.ps1"),
                           os.path.join(tmp, "Tom's tools", "nlsh", "shell", "nlsh.ps1")):
            os.makedirs(os.path.dirname(shell_file), exist_ok=True)
            with open(shell_file, "w", encoding="utf-8-sig") as fh:
                fh.write("$global:NlshStubLoaded = 'yes: ' + $PSCommandPath\n")
            profile = os.path.join(tmp, "profile.ps1")
            if os.path.exists(profile):
                os.remove(profile)
            winsetup.add_profile_block(profile, winsetup.block_lines(shell_file, env), env)
            command = f". '{profile}'; Write-Output $global:NlshStubLoaded"
            proc = subprocess.run([POWERSHELL, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                   "-Command", command], capture_output=True, env=env, timeout=60)
            out = proc.stdout.decode("utf-8", "replace").strip()
            self.assertEqual(out, "yes: " + shell_file, proc.stderr)
            os.remove(shell_file)              # missing script: the block does nothing, quietly
            proc = subprocess.run([POWERSHELL, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass",
                                   "-Command", command], capture_output=True, env=env, timeout=60)
            self.assertEqual((proc.returncode, proc.stdout.strip(), proc.stderr.strip()), (0, b"", b""))

    def test_the_real_shell_script_parses(self):
        script = os.path.join(ROOT, "shell", "nlsh.ps1")
        if not os.path.isfile(script):
            self.skipTest("shell/nlsh.ps1 is not there yet")
        command = ("$e = $null; [void][System.Management.Automation.Language.Parser]::ParseFile($env:NLSH_T, "
                   "[ref]$null, [ref]$e); $e.Count")
        proc = subprocess.run([POWERSHELL, "-NoLogo", "-NoProfile", "-NonInteractive", "-Command", command],
                              capture_output=True, env=dict(os.environ, NLSH_T=script), timeout=60)
        self.assertEqual(proc.stdout.strip(), b"0", proc.stderr)


# --- `nlsh setup` and `nlsh doctor` on Windows ------------------------------------------------------------------

@unittest.skipUnless(WINDOWS, "Windows only")
class SetupWindowsTest(unittest.TestCase):
    def test_activate_and_undo(self):
        from nlsh import winshortcut
        box = Sandbox(self, policy="CurrentUser=Undefined")
        tree = os.path.join(box.tmp, "tree")
        os.makedirs(os.path.join(tree, "shell"))
        os.makedirs(os.path.join(tree, "bin"))
        with open(os.path.join(tree, "shell", "nlsh.ps1"), "w") as fh:
            fh.write("# stub\n")
        cfg = make_config()
        ask = Answers(True, False, False, True)      # 5.1 yes, 7 no, policy no, shortcut yes
        with i18n.use("en"):
            done = winsetup.activate_user(cfg, ask, environ=box.env, root=tree)
        self.assertEqual(len(ask.prompts), 4, ask.prompts)
        self.assertIn("Ctrl+Alt+Space", ask.prompts[3])
        self.assertEqual(len(done), 2, done)
        self.assertEqual(winsetup.block_target(box.profile51, box.env), os.path.join(tree, "shell", "nlsh.ps1"))
        info = winshortcut.status(box.env)
        self.assertEqual(info["hotkey"], 0x0620)
        self.assertIn(os.path.join(tree, "bin", "nlsh"), info["arguments"])
        with mock.patch.dict(os.environ, box.env, clear=True):
            with i18n.use("en"):
                removed = winsetup.deactivate_user()
        self.assertEqual(len(removed), 2, removed)
        self.assertFalse(os.path.exists(box.profile51))
        self.assertIsNone(winshortcut.status(box.env))

    def test_an_upgrade_points_the_shortcut_at_the_installation(self):
        from nlsh import winshortcut
        box = Sandbox(self, core=False)
        winshortcut.install("Ctrl+Alt+N", box.env, root=ROOT, probe=lambda word: True)      # made from the source tree
        with i18n.use("en"):
            winsetup.install({"--no-setup": True, "--no-profile": True}, None, environ=box.env, src=ROOT,
                             python=sys.executable)
        info = winshortcut.status(box.env)
        self.assertEqual(info["hotkey"], 0x064E)                                          # the key stays
        self.assertIn(os.path.join(box.app, "bin", "nlsh"), info["arguments"])
        self.assertFalse(winshortcut.refresh(box.env, root=box.app))                       # nothing more to do
        winsetup.uninstall({}, None, environ=box.env)
        self.assertIsNone(winshortcut.status(box.env))

    def test_setup_undo_and_missing_ollama_from_the_cli(self):
        from nlsh import winshortcut
        box = Sandbox(self, core=False)
        winsetup.add_profile_block(box.profile51, winsetup.block_lines(os.path.join(ROOT, "shell", "nlsh.ps1"),
                                                                       box.env), box.env)
        winshortcut.install("Ctrl+Alt+Space", box.env)
        env = isolated_env(**{k: v for k, v in box.env.items() if k.startswith("NLSH_") or k in (
            "LOCALAPPDATA", "APPDATA", "USERPROFILE")})
        env["NLSH_LANG"] = "en"
        env.pop("XDG_STATE_HOME", None)
        proc = subprocess.run([sys.executable, BIN, "setup", "--undo"], env=env, capture_output=True, text=True,
                              encoding="utf-8", timeout=120, stdin=subprocess.DEVNULL)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertIn("Removed: the nlsh block in the Windows PowerShell 5.1 profile, the Start-menu shortcut", proc.stderr)
        self.assertIsNone(winshortcut.status(box.env))
        path = ";".join(d for d in env["PATH"].split(";") if d and not os.path.exists(os.path.join(d, "ollama.exe")))
        env.update(PATH=path, NLSH_ENDPOINT=f"http://127.0.0.1:{free_port()}/v1")
        proc = subprocess.run([sys.executable, BIN, "setup"], env=env, capture_output=True, text=True,
                              encoding="utf-8", timeout=120, stdin=subprocess.DEVNULL)
        self.assertEqual(proc.returncode, 1)
        self.assertIn("https://ollama.com/download/windows", proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)

    def test_full_setup_with_a_model_server(self):
        box = Sandbox(self, core=False)
        env = isolated_env(**{k: v for k, v in box.env.items() if k.startswith("NLSH_") or k in (
            "LOCALAPPDATA", "APPDATA", "USERPROFILE")})
        env["NLSH_LANG"] = "en"
        env.pop("XDG_STATE_HOME", None)
        with StubServer([{"match": "", "reply": {"ok": True}}]) as stub:
            env["NLSH_ENDPOINT"] = stub.url
            proc = subprocess.run([sys.executable, BIN, "setup"], env=env, input="y\nn\nn\n", capture_output=True,
                                  text=True, encoding="utf-8", timeout=300)
        err, out = proc.stderr, proc.stdout
        self.assertNotIn("Traceback", err + out)
        self.assertIn("3/4 Activation for this user", err)
        self.assertIn("Windows PowerShell 5.1: added the nlsh block", err)
        self.assertIn("4/4 Check (nlsh doctor)", err)
        self.assertRegex(out, r"Windows PowerShell 5\.1: the profile (loads nlsh|block points to)")   # doctor saw it
        self.assertIn("Voice control (optional)", err)
        self.assertTrue(winsetup.profile_has_block(box.profile51))


@unittest.skipUnless(WINDOWS, "Windows only")
class DoctorWindowsTest(unittest.TestCase):
    def test_report_on_a_sandbox(self):
        from nlsh import winshortcut
        box = Sandbox(self, policy="CurrentUser=Restricted", core=False)
        winsetup.add_profile_block(box.profile51, winsetup.block_lines(os.path.join(ROOT, "shell", "nlsh.ps1"),
                                                                       box.env), box.env)
        winshortcut.install("Ctrl+Alt+N", box.env)
        env = dict(box.env, NLSH_CACHE_DIR=os.environ["NLSH_CACHE_DIR"])
        with StubServer([{"match": "", "reply": {"ok": True}}]) as stub:
            cfg = make_config(endpoint=stub.url, daemon="off")
            out = io.StringIO()
            with mock.patch.dict(os.environ, env, clear=True):
                with i18n.use("en"):
                    started = time.monotonic()
                    doctor.main(cfg, out)
                    seconds = time.monotonic() - started
        text = out.getvalue()
        self.assertIn("[  OK  ] Installation: source tree", text)
        self.assertIn("nlsh is not installed for this user", text)
        if os.path.isfile(os.path.join(ROOT, "shell", "nlsh.ps1")):
            self.assertIn("[  OK  ] Windows PowerShell 5.1: the profile loads nlsh", text)
        else:
            self.assertIn("the profile block points to a missing file", text)
        self.assertIn("[ FAIL ] Windows PowerShell 5.1: the execution policy is Restricted", text)
        self.assertIn("[  OK  ] Start-menu shortcut: Ctrl+Alt+N opens the window", text)
        self.assertRegex(text, r"Action prompt: about \d+ tokens, \d+ for a compound request \(\d+ actions, \d+ of "
                               r"\d+ applications\)")
        self.assertIn("The programs the Windows actions use are there", text)
        self.assertNotIn("previews only", text)
        self.assertLess(seconds, 60)

    def test_the_in_process_tests_use_a_temporary_cache(self):
        from nlsh import windows
        cache = windows.SystemContext().cache_path()
        self.assertTrue(cache.startswith(os.environ["NLSH_CACHE_DIR"]), cache)
        self.assertNotIn(os.path.join("AppData", "Local", "nlsh"), make_config().resolved_cache_dir())


if __name__ == "__main__":
    unittest.main()
