"""PowerShell suggestions (0.7.0): nlsh/pwsh.py, nlsh/pssafety.py and the PowerShell
prompts. Most tests use a fake helper ("runner") and run on every OS; the ones at the
end use the real Windows PowerShell and run only on Windows."""

import hashlib
import json
import os
import re
import shutil
import sys
import tempfile
import time
import unittest
from unittest import mock

from nlsh import i18n, prompts
from nlsh.client import make_client
from nlsh.explain import explain
from nlsh.pssafety import CAUTION, DANGER, classify_powershell, command_names
from nlsh.pwsh import (Check, PowerShell, check_parameters, clean_ps_command, default_exe, format_command,
                       host_name, parse_generation_ps, status_note_powershell, suggest_powershell, valid_exe)
from nlsh.safety import classify
from nlsh.suggest import suggest
from tests.helpers import make_config
from tests.stub_server import StubServer

COMMON = {n: [] for n in ("Verbose", "Debug", "ErrorAction", "WarningAction", "InformationAction", "ErrorVariable",
                          "WarningVariable", "InformationVariable", "OutVariable", "OutBuffer", "PipelineVariable")}
COMMON["ErrorAction"] = ["ea"]


def _set(*params, name="Default", default=True):
    return {"name": name, "default": default, "params": list(params)}


def _p(n, t="String", m=False, pos=-2147483648, v=()):
    return {"n": n, "t": t, "m": m, "pos": pos, "v": list(v)}


META = {
    "Get-ChildItem": {
        "found": True, "name": "Get-ChildItem", "type": "Cmdlet", "module": "Microsoft.PowerShell.Management",
        "version": "3.1.0.0", "binding": True, "dynamic": True,
        "params": dict(COMMON, Path=[], LiteralPath=["PSPath"], Filter=[], Include=[], Exclude=[], Recurse=["s"],
                       Depth=[], Force=[], Name=[], File=["af"], Directory=["ad"], Hidden=["ah"]),
        "sets": [_set(_p("Path", "String[]", pos=0), _p("Filter", pos=1), _p("Recurse", "SwitchParameter"),
                      _p("Force", "SwitchParameter"), _p("File", "SwitchParameter"), _p("Directory", "SwitchParameter")),
                 _set(_p("LiteralPath", "String[]", m=True), _p("Recurse", "SwitchParameter"),
                      name="LiteralItems", default=False)],
        "output": [{"type": "System.IO.FileInfo", "props": ["Name", "Length", "LastWriteTime", "Extension", "Mode"]}],
        "synopsis": ""},
    "Select-Object": {
        "found": True, "name": "Select-Object", "type": "Cmdlet", "module": "Microsoft.PowerShell.Utility",
        "version": "3.1.0.0", "binding": True, "dynamic": False,
        "params": dict(COMMON, InputObject=[], Property=[], First=[], Last=[], Skip=[], Unique=[], ExpandProperty=[]),
        "sets": [_set(_p("Property", "Object[]", pos=0), _p("First", "Int32"), _p("Last", "Int32"),
                      _p("ExpandProperty"))], "output": [], "synopsis": ""},
    "Sort-Object": {
        "found": True, "name": "Sort-Object", "type": "Cmdlet", "module": "Microsoft.PowerShell.Utility",
        "version": "3.1.0.0", "binding": True, "dynamic": False,
        "params": dict(COMMON, Property=[], Descending=[], Unique=[], InputObject=[]),
        "sets": [_set(_p("Property", "Object[]", pos=0), _p("Descending", "SwitchParameter"))],
        "output": [], "synopsis": ""},
    "Get-FileHash": {
        "found": True, "name": "Get-FileHash", "type": "Function", "module": "Microsoft.PowerShell.Utility",
        "version": "3.1.0.0", "binding": True, "dynamic": False,
        "params": dict(COMMON, Path=[], LiteralPath=["PSPath"], Algorithm=[], InputStream=[]),
        "sets": [_set(_p("Path", "String[]", m=True, pos=0),
                      _p("Algorithm", v=("SHA1", "SHA256", "SHA384", "SHA512", "MD5")))],
        "output": [], "synopsis": "Computes the hash value for a file."},
    "Stop-Process": {
        "found": True, "name": "Stop-Process", "type": "Cmdlet", "module": "Microsoft.PowerShell.Management",
        "version": "3.1.0.0", "binding": True, "dynamic": False,
        "params": dict(COMMON, Id=[], Name=["ProcessName"], Force=[], PassThru=[]),
        "sets": [_set(_p("Id", "Int32[]", m=True, pos=0), _p("Force", "SwitchParameter")),
                 _set(_p("Name", "String[]", m=True), _p("Force", "SwitchParameter"), name="Name", default=False)],
        "output": [], "synopsis": ""},
    "Get-Process": {
        "found": True, "name": "Get-Process", "type": "Cmdlet", "module": "Microsoft.PowerShell.Management",
        "version": "3.1.0.0", "binding": True, "dynamic": False,
        "params": dict(COMMON, Name=["ProcessName"], Id=["PID"]),
        "sets": [_set(_p("Name", "String[]", pos=0)), _set(_p("Id", "Int32[]", m=True), name="Id", default=False)],
        "output": [], "synopsis": ""},
    "Get-NetTCPConnection": {
        "found": True, "name": "Get-NetTCPConnection", "type": "Function", "module": "NetTCPIP",
        "version": "1.0.0.0", "binding": True, "dynamic": False,
        "params": dict(COMMON, LocalPort=[], State=[], OwningProcess=[], AsJob=[]),
        "sets": [_set(_p("LocalPort", "UInt16[]", pos=1),
                      _p("State", "State[]", v=("Closed", "Listen", "SynSent", "Established", "TimeWait")),
                      _p("OwningProcess", "UInt32[]"), _p("AsJob", "SwitchParameter"))],
        "output": [], "synopsis": ""},
    "oss": {"found": True, "name": "oss", "type": "Function", "module": "", "version": "", "binding": False,
            "dynamic": False, "params": {}, "sets": [], "output": [], "synopsis": ""},
}
for _name in ("Get-Process", "Get-Date", "Get-NetTCPConnection", "Get-VMComPort", "Measure-Object", "Where-Object"):
    META.setdefault(_name, {"found": True, "name": _name, "type": "Cmdlet", "module": "M", "version": "1.0",
                            "binding": True, "dynamic": True, "params": dict(COMMON), "sets": [], "output": [],
                            "synopsis": ""})

INVENTORY = [
    ["Get-ChildItem", "C", "Microsoft.PowerShell.Management", "3.1.0.0"],
    ["ls", "A", "Get-ChildItem", ""], ["gci", "A", "Get-ChildItem", ""], ["dir", "A", "Get-ChildItem", ""],
    ["Select-Object", "C", "Microsoft.PowerShell.Utility", "3.1.0.0"], ["select", "A", "Select-Object", ""],
    ["Sort-Object", "C", "Microsoft.PowerShell.Utility", "3.1.0.0"], ["sort", "A", "Sort-Object", ""],
    ["Get-Process", "C", "Microsoft.PowerShell.Management", "3.1.0.0"], ["ps", "A", "Get-Process", ""],
    ["Stop-Process", "C", "Microsoft.PowerShell.Management", "3.1.0.0"], ["kill", "A", "Stop-Process", ""],
    ["Get-Date", "C", "Microsoft.PowerShell.Utility", "3.1.0.0"],
    ["Get-FileHash", "F", "Microsoft.PowerShell.Utility", "3.1.0.0"],
    ["Get-NetTCPConnection", "F", "NetTCPIP", "1.0.0.0"], ["Get-VMComPort", "C", "Hyper-V", "2.0.0.0"],
    ["Measure-Object", "C", "Microsoft.PowerShell.Utility", "3.1.0.0"],
    ["Where-Object", "C", "Microsoft.PowerShell.Core", ""], ["oss", "F", "", ""],
    ["npp", "A", "notepad-plus.exe", ""],
]


def fake_parse(text):
    """A crude stand-in for PowerShell's parser: enough for these tests."""
    errors = []
    if "&&" in text:
        errors.append({"message": "The token '&&' is not a valid statement separator in this version.",
                       "id": "InvalidEndOfLine", "text": "&&", "column": text.index("&&") + 1})
    if text.count("'") % 2:
        errors.append({"message": "The string is missing the terminator: '.", "id": "TerminatorExpected",
                       "text": "'", "column": 1})
    commands = []
    for part in re.split(r"\||;|&&|\{|\}", text):
        words = part.split()
        if not words:
            continue
        name = None if words[0].startswith(("$", "&")) else words[0]
        rest = words[1:]
        noarg = [w[1:] for k, w in enumerate(rest) if re.match(r"^-[A-Za-z]", w) and ":" not in w
                 and (k + 1 == len(rest) or rest[k + 1].startswith("-"))]
        commands.append({"name": name, "invocation": "", "noarg": noarg,
                         "params": [w[1:] for w in words[1:] if re.match(r"^-[A-Za-z]", w)],
                         "args": [w for w in words[1:] if not w.startswith("-") and not w.startswith("@")],
                         "splat": any(w.startswith("@") for w in words[1:])})
    return {"errors": errors, "commands": commands}


class FakeRunner:
    """Answers the helper's requests (info, inventory, analyze, describe) like PowerShell would."""

    def __init__(self, modpaths=(), edition="Desktop", version="5.1.26100.1", os_version="10.0.26200.0"):
        self.requests = []
        self.modpaths = list(modpaths)
        self.info = {"edition": edition, "version": version, "os": os_version}

    def ops(self):
        return [r["op"] for r in self.requests]

    def __call__(self, request, timeout):
        self.requests.append(request)
        op = request["op"]
        if op == "info":
            return dict(self.info)
        if op == "inventory":
            return dict(self.info, modpaths=self.modpaths, commands=INVENTORY)
        if op == "analyze":
            return fake_parse(request["text"])
        if op == "describe":
            return {"commands": {n: META.get(n, {"found": False}) for n in request["names"]}}
        return {"error": "unknown op"}


def tempdir():
    path = tempfile.mkdtemp(prefix="nlsh-pwsh-test-")
    return path


class Env:
    """A temporary cache, work directory and PATH for one test."""

    def __init__(self, test):
        self.root = tempdir()
        test.addCleanup(shutil.rmtree, self.root, True)
        self.cache = os.path.join(self.root, "cache")
        self.cwd = os.path.join(self.root, "cwd")
        self.bin = os.path.join(self.root, "bin")
        self.mods = os.path.join(self.root, "modules")
        for d in (self.cwd, self.bin, self.mods):
            os.makedirs(d)
        self.exe = os.path.join(self.root, "powershell.exe")
        with open(self.exe, "w") as fh:
            fh.write("x")
        self.environ = {"PATHEXT": ".COM;.EXE;.BAT;.CMD", "PSModulePath": self.mods, "PATH": self.bin}

    def ps(self, runner=None, **kw):
        runner = runner or FakeRunner(modpaths=[self.mods])
        return PowerShell(self.exe, cache_dir=self.cache, runner=runner, search_path=self.bin, cwd=self.cwd,
                          environ=self.environ, **kw), runner

    def tool(self, name):
        path = os.path.join(self.bin, name)
        with open(path, "w") as fh:
            fh.write("")
        return path


def sha(obj):
    return hashlib.sha256(json.dumps(obj, ensure_ascii=False, sort_keys=True).encode("utf-8")).hexdigest()


class PinnedBashPromptsTest(unittest.TestCase):
    """The bash prompts are what the 0.3.0-0.6.0 evals measured: they must not move when
    the PowerShell prompts change (byte-identical messages, en and tr)."""

    PINNED = {
        "en": {"plan": "72d657a4723b595c3a6901416c14f724c5b69011785e44aef12d802930b14bf3",
               "gen": "c32e0a7ba1048c35b4cde92876586867982d857fcbd9be1951fff2971cf50ed5",
               "gen0": "09307cfa73ecb20e00d7dfacec25efd30d8799c9a9e4335b011bc768465505b1",
               "retry": "34251e449d800453c65d7e12773362dc98d9581497bcd0b43d7277b721094c53",
               "explain": "be416439498a0fb2cf0a034b6ae0f1d3fb169e914c86888141722f7a6dc7e4c3",
               "explain2": "683c5814cb7e651cb58f8e07deef11bed5549a025bd36428b43cbbe8ad7f72be"},
        "tr": {"plan": "72d657a4723b595c3a6901416c14f724c5b69011785e44aef12d802930b14bf3",
               "gen": "b3f6684e6e1964ce103cbcdfcd8e23d4bbc896393f120f73f9f2f0df64719c8b",
               "gen0": "21370ec69471f2670476c5f0a4930928a104644a65cfe82acee18b11e1691cb6",
               "retry": "840fcc88b093171f47642dc809804da501f67e18c3f12e5be9c2906af7803956",
               "explain": "f2e3619abd363b61eaf41e0942db56125b99208c63ef92c2e0aea6e73a57edc4",
               "explain2": "894b19a32e69b2a4397801b18a99fa9874f1fdfb620cf1205556d38321421936"},
    }

    def test_bash_messages_are_unchanged(self):
        for lang, expected in self.PINNED.items():
            with i18n.use(lang):
                gen = prompts.gen_messages("show the 5 largest files", "## ls - list directory contents")
                got = {
                    "plan": sha(prompts.plan_messages("show the 5 largest files")),
                    "gen": sha(gen),
                    "gen0": sha(prompts.gen_messages("en büyük 5 dosyayı göster")),
                    "retry": sha(prompts.retry_messages(gen, '{"command": "lss", "note": "x"}',
                                                        ["these programs are not installed on this machine: lss"])),
                    "explain": sha(prompts.explain_messages("lsof -i :8080", 1, "", reference="## lsof",
                                                            note="Exit status 1: x")),
                    "explain2": sha(prompts.explain_messages("cat x", 1, "cat: x: No such file or directory")),
                }
            self.assertEqual(got, expected, lang)

    def test_bash_system_prompt_still_says_bash(self):
        with i18n.use("en"):
            system = prompts.gen_messages("x")[0]["content"]
        self.assertIn("ONE bash command line for Ubuntu Linux", system)
        self.assertNotIn("PowerShell", system)


class PowerShellPromptTest(unittest.TestCase):
    def test_generation_prompt_names_the_real_powershell(self):
        with i18n.use("en"):
            desktop = prompts.ps_gen_messages("x", host="Windows PowerShell 5.1 on Windows 11")[0]["content"]
            core = prompts.ps_gen_messages("x", host="PowerShell 7.4 on Windows 11", edition="Core")[0]["content"]
        self.assertIn("ONE PowerShell command line for Windows PowerShell 5.1 on Windows 11.", desktop)
        self.assertIn("no && or ||", desktop)
        self.assertIn("-UseBasicParsing", desktop)
        self.assertIn("for PowerShell 7.4 on Windows 11.", core)
        self.assertIn("PowerShell 7 also understands && and ||", core)
        for rule in ("not bash", "grep", "ls -la", "head", "rm -rf", "sudo", "full cmdlet and parameter names",
                     "relative paths", "Never delete or overwrite more than the user asked for",
                     "-Force only when it is really needed", "Windows paths", "English explanation"):
            self.assertIn(rule, desktop)
        self.assertNotIn("{", re.sub(r'\{"command"[^}]*\}|\{ \.\.\. \}', "", desktop))   # every placeholder filled

    def test_note_language_and_examples(self):
        with i18n.use("tr"):
            msgs = prompts.ps_gen_messages("en büyük dosyalar", reference="## Get-ChildItem")
        self.assertIn("very short Turkish explanation", msgs[0]["content"])
        examples = [json.loads(m["content"]) for m in msgs[1:-1] if m["role"] == "assistant"]
        self.assertEqual(examples[0]["note"], i18n.translate("Shows the current time.", "tr"))
        self.assertIn("app.py", examples[1]["command"])             # a name that is the same in every language
        self.assertNotIn("notlar", json.dumps(msgs, ensure_ascii=False))
        self.assertEqual(examples[2]["command"], "")
        self.assertTrue(msgs[-1]["content"].startswith("Reference from this machine's PowerShell (Get-Command):\n"))
        self.assertTrue(msgs[-1]["content"].endswith("Request: en büyük dosyalar"))

    def test_stage_markers_the_stub_server_relies_on(self):
        self.assertIn('"keywords"', prompts.ps_plan_messages("x")[0]["content"])
        self.assertIn('"cause"', prompts.ps_explain_messages("x", "error", "")[0]["content"])
        retry = prompts.ps_retry_messages([{"role": "user", "content": "Request: x"}], "{}", ["a", "b"])
        self.assertTrue(retry[-1]["content"].startswith("That command cannot be used: a; b."))

    def test_host_name(self):
        self.assertEqual(host_name({"edition": "Desktop", "version": "5.1.26100.1", "os": "10.0.26200.0"}),
                         "Windows PowerShell 5.1 on Windows 11")
        self.assertEqual(host_name({"edition": "Core", "version": "7.4.6", "os": "10.0.19045.0"}),
                         "PowerShell 7.4 on Windows 10")
        self.assertEqual(host_name(None), prompts.PS_HOST_DEFAULT)


class InventoryCacheTest(unittest.TestCase):
    def test_one_inventory_then_cached(self):
        env = Env(self)
        ps, runner = env.ps()
        inv = ps.inventory()
        self.assertIn("get-childitem", inv)
        self.assertEqual(runner.ops(), ["inventory"])
        self.assertEqual(ps.host_name(), "Windows PowerShell 5.1 on Windows 11")   # from the same answer
        ps2, runner2 = env.ps()
        self.assertIn("get-childitem", ps2.inventory())
        self.assertEqual(ps2.describe(), runner.info)
        self.assertEqual(runner2.ops(), [])
        files = os.listdir(os.path.join(env.cache))
        self.assertTrue(any(f.startswith("inventory-") for f in files), files)

    def _rebuilt(self, env):
        ps, runner = env.ps()
        ps.inventory()
        return "inventory" in runner.ops()

    def test_invalidated_by_the_exe(self):
        env = Env(self)
        self.assertTrue(self._rebuilt(env))
        self.assertFalse(self._rebuilt(env))
        st = os.stat(env.exe)
        os.utime(env.exe, ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        self.assertTrue(self._rebuilt(env))

    def test_invalidated_by_module_folders(self):
        env = Env(self)
        self.assertTrue(self._rebuilt(env))
        os.makedirs(os.path.join(env.mods, "NewModule"))
        self.assertTrue(self._rebuilt(env))
        self.assertFalse(self._rebuilt(env))
        inner = os.path.join(env.mods, "NewModule", "2.0.0")
        os.makedirs(inner)                                   # a new version inside a module folder
        st = os.stat(os.path.join(env.mods, "NewModule"))
        os.utime(os.path.join(env.mods, "NewModule"), ns=(st.st_atime_ns, st.st_mtime_ns + 5_000_000_000))
        self.assertTrue(self._rebuilt(env))
        env.environ["PSModulePath"] = env.mods + os.pathsep + env.bin   # a different PSModulePath
        self.assertTrue(self._rebuilt(env))

    def test_invalidated_by_age(self):
        env = Env(self)
        self.assertTrue(self._rebuilt(env))
        path = next(os.path.join(env.cache, f) for f in os.listdir(env.cache) if f.startswith("inventory-"))
        with open(path, encoding="utf-8") as fh:
            data = json.load(fh)
        data["created"] = time.time() - 8 * 24 * 3600
        with open(path, "w", encoding="utf-8") as fh:
            json.dump(data, fh)
        self.assertTrue(self._rebuilt(env))

    def test_no_powershell(self):
        ps = PowerShell(None, cache_dir=tempdir(), environ={})
        if ps.exe:                                           # Windows: there is a real one
            ps = PowerShell(None, cache_dir=tempdir(), environ={})
            ps.exe = None
        self.assertFalse(ps.available)
        self.assertEqual(ps.inventory(), {})
        self.assertFalse(ps.check("Get-ChildItem").available)
        self.assertEqual(ps.check("Get-ChildItem").problems, [])

    def test_exe_validation(self):
        env = Env(self)
        self.assertEqual(valid_exe(env.exe), env.exe)
        other = os.path.join(env.root, "pwsh.exe")
        with open(other, "w") as fh:
            fh.write("")
        self.assertEqual(valid_exe(other), other)
        bad = os.path.join(env.root, "evil.exe")
        with open(bad, "w") as fh:
            fh.write("")
        for path in (bad, "powershell.exe", os.path.join(env.root, "missing", "pwsh.exe"), "", None, "a\0b"):
            self.assertIsNone(valid_exe(path), path)
        self.assertTrue(default_exe({"SystemRoot": r"D:\Win"}).endswith(
            os.path.join("System32", "WindowsPowerShell", "v1.0", "powershell.exe")))


class ResolveTest(unittest.TestCase):
    def test_names(self):
        env = Env(self)
        env.tool("tool.exe")
        env.tool("deploy.ps1")
        env.tool("notepad-plus.exe")
        with open(os.path.join(env.cwd, "run.ps1"), "w") as fh:
            fh.write("")
        ps, _ = env.ps()
        self.assertEqual(ps.resolve("ls").name, "Get-ChildItem")                 # alias
        self.assertEqual(ps.resolve("LS").kind, "cmdlet")                        # case-insensitive
        self.assertEqual(ps.resolve("get-filehash").kind, "function")
        self.assertEqual(ps.resolve("date").name, "Get-Date")                    # implicit Get- prefix
        self.assertEqual(ps.resolve("tool").kind, "app")                         # PATHEXT
        self.assertEqual(ps.resolve("tool").name, "tool.exe")
        self.assertEqual(ps.resolve("tool.exe").kind, "app")
        self.assertEqual(ps.resolve("deploy").kind, "script")                    # .ps1 on PATH
        self.assertEqual(ps.resolve("npp").kind, "app")                          # alias of a program
        self.assertEqual(ps.resolve("./run.ps1", env.cwd).kind, "path")
        self.assertEqual(ps.resolve("Microsoft.PowerShell.Management\\Get-ChildItem").name, "Get-ChildItem")
        for name in ("grep", "head", "Get-Nothing", "./missing.ps1", ""):
            self.assertIsNone(ps.resolve(name, env.cwd), name)

    def test_apropos_only_matches_verb_noun_names(self):
        env = Env(self)
        ps, _ = env.ps()
        self.assertEqual([n for n, _s in ps.apropos(["stop process"])], ["Stop-Process", "Get-Process"])
        self.assertEqual([n for n, _s in ps.apropos(["tcp connection", "listening port"])], ["Get-NetTCPConnection"])
        self.assertEqual(ps.apropos(["the", "show all"]), [])
        self.assertEqual([n for n, _s in ps.apropos(["file hash"], exclude={"Get-FileHash"})], [])


class CheckTest(unittest.TestCase):
    def check(self, command):
        env = Env(self)
        ps, runner = env.ps()
        return ps.check(command, env.cwd), runner

    def test_clean_command(self):
        chk, runner = self.check("Get-ChildItem -File -Recurse | Sort-Object Length -Descending | Select-Object -First 5")
        self.assertTrue(chk.available)
        self.assertEqual(chk.problems, [])
        self.assertEqual([r["op"] for r in runner.requests], ["analyze", "inventory", "describe"])
        self.assertEqual(sorted(runner.requests[2]["names"]), ["Get-ChildItem", "Select-Object", "Sort-Object"])

    def test_unknown_parameter_lists_the_valid_ones(self):
        chk, _ = self.check("ls -la")
        self.assertEqual(chk.bad_params[0][:2], ("Get-ChildItem", "la"))
        self.assertIn("Get-ChildItem has no parameter -la; its parameters are: -Path, -Filter, -Recurse", chk.problems[0])
        chk, _ = self.check("Get-Process | Select-Object -Top 5")
        self.assertIn("Select-Object has no parameter -Top", chk.problems[0])

    def test_ambiguous_abbreviation(self):
        chk, _ = self.check("Get-ChildItem -Fi x")
        self.assertEqual(chk.ambiguous, [("Get-ChildItem", "Fi", ["File", "Filter"])])
        self.assertIn("ambiguous (it could be -File or -Filter)", chk.problems[0])

    def test_parse_errors_and_missing_commands(self):
        chk, _ = self.check("grep foo app.log && head -5")
        self.assertIn("PowerShell parse error: The token '&&' is not a valid statement separator in this version "
                      "(at '&&')", chk.problems)
        self.assertEqual(chk.missing, ["grep", "head"])
        self.assertIn("these commands do not exist on this machine (this is PowerShell on Windows, not bash): "
                      "grep (in PowerShell: Select-String), head (in PowerShell: Select-Object -First)", chk.problems)

    def test_what_is_not_checked(self):
        for command in ("Get-ChildItem HKLM:\\Software -Fake",     # another provider: dynamic parameters
                        "Get-ChildItem @params",                    # splatting
                        "oss -anything",                            # a simple function takes $args
                        "Get-ChildItem -s -af",                     # aliases of parameters
                        "Get-ChildItem -rec -fo",                   # unique prefixes
                        "Stop-Process -ProcessName notepad -ea 0",  # alias, common parameter alias
                        "& $exe -x"):                               # dynamic command name
            chk, _ = self.check(command)
            self.assertEqual(chk.problems, [], command)

    def test_check_parameters_rules(self):
        meta = META["Get-ChildItem"]
        self.assertEqual(check_parameters(meta, ["Recurse", "PSPath", "Fil", "Verbose"]),
                         ([], [("Fil", ["File", "Filter"])], []))
        self.assertEqual(check_parameters(meta, ["Nope"]), (["Nope"], [], []))
        self.assertEqual(check_parameters(meta, ["Nope"], ["Env:"]), ([], [], []))
        self.assertEqual(check_parameters(meta, ["Recurse", "s"]), ([], [], ["s"]))      # -s is -Recurse again
        dyn = dict(META["Select-Object"], dynamic=True, module="Other")
        self.assertEqual(check_parameters(dyn, ["Nope"]), ([], [], []))     # maybe a dynamic parameter
        self.assertEqual(check_parameters(META["Select-Object"], ["Nope"]), (["Nope"], [], []))

    def test_retry_hints(self):
        chk, _ = self.check("grep foo app.log")
        self.assertIn("grep (in PowerShell: Select-String)", chk.problems[0])
        chk, _ = self.check("Get-Proces | Select-Object -Frist 3")
        self.assertIn("Get-Proces (similar here: Get-Process", chk.problems[0])
        self.assertIn("Select-Object has no parameter -Frist", chk.problems[1])
        self.assertIn("(did you mean -First?)", chk.problems[1])
        chk, _ = self.check("Get-Processes -Force")
        self.assertIn("similar here: Get-Process", chk.problems[0])
        chk, _ = self.check("Stop-Process -Name x -ProcessName y")
        self.assertEqual(chk.duplicates, [("Stop-Process", "ProcessName")])
        self.assertEqual(chk.problems, ["the parameter -ProcessName of Stop-Process is given more than once"])

    def test_a_parameter_without_its_value(self):
        chk, _ = self.check("Get-Process | Select-Object -First")
        self.assertEqual(chk.no_value, [("Select-Object", "First")])
        self.assertIn("the parameter -First of Select-Object needs a value after it", chk.problems[0])
        chk, _ = self.check("Get-ChildItem -Recurse -File")                      # switches need none
        self.assertEqual(chk.problems, [])
        chk, _ = self.check("Get-ChildItem -Filter -Recurse")
        self.assertEqual(chk.no_value, [("Get-ChildItem", "Filter")])

    def test_a_similar_cmdlet_that_has_the_parameter(self):
        env = Env(self)
        ps, runner = env.ps()
        chk = ps.check("Stop-Proces -Name notepad", env.cwd)       # missing: Stop-Process is similar
        self.assertIn("similar here: Stop-Process", chk.problems[0])
        chk = ps.check("Get-Process -Force", env.cwd)               # Stop-Process has -Force
        self.assertEqual(chk.bad_params[0][:2], ("Get-Process", "Force"))
        self.assertIn("(Stop-Process has -Force)", chk.problems[0])


class FormatTest(unittest.TestCase):
    def test_excerpt(self):
        text = format_command(META["Get-ChildItem"], ["recurse", "file size"], 1200)
        lines = text.splitlines()
        self.assertEqual(lines[0], "## Get-ChildItem (cmdlet, module Microsoft.PowerShell.Management)")
        self.assertEqual(lines[1], "Get-ChildItem [[-Path] <string[]>] [[-Filter] <string>] [-Recurse] [-Force] "
                                   "[-File] [-Directory]")
        self.assertEqual(lines[2], "Get-ChildItem -LiteralPath <string[]> …")
        self.assertTrue(lines[3].startswith("Output: System.IO.FileInfo with properties Name, Length, LastWriteTime"),
                        lines[3])
        hashed = format_command(META["Get-FileHash"], ["hash algorithm"], 1200)
        self.assertIn("Computes the hash value for a file.", hashed)
        self.assertIn("-Algorithm: SHA1, SHA256, SHA384, SHA512, MD5", hashed)
        # a keyword that names one of the values brings the values (listening -> -State Listen)
        tcp = format_command(META["Get-NetTCPConnection"], ["listening port"], 1200)
        self.assertIn("-State: Closed, Listen, SynSent, Established, TimeWait", tcp)
        self.assertNotIn("-State:", format_command(META["Get-NetTCPConnection"], ["owner"], 1200))

    def test_budget_keeps_relevant_parameters(self):
        meta = dict(META["Get-ChildItem"])
        many = [_p(f"Option{i}", "SwitchParameter") for i in range(60)] + [_p("Recurse", "SwitchParameter")]
        meta["sets"] = [_set(_p("Path", "String[]", pos=0), *many)]
        text = format_command(meta, ["recurse"], 400)
        self.assertLessEqual(len(text), 400)
        self.assertIn("[-Recurse]", text)
        self.assertIn("[[-Path] <string[]>]", text)


class CleanTest(unittest.TestCase):
    def test_clean_ps_command(self):
        self.assertEqual(clean_ps_command("```powershell\nGet-ChildItem\n```"), "Get-ChildItem")
        self.assertEqual(clean_ps_command("PS C:\\Users\\x> Get-Date"), "Get-Date")
        self.assertEqual(clean_ps_command("cd src\nGet-ChildItem"), "cd src; Get-ChildItem")     # never &&
        self.assertEqual(clean_ps_command(["cd src", "Get-ChildItem"]), "cd src; Get-ChildItem")
        self.assertEqual(clean_ps_command("Get-ChildItem |\n  Sort-Object Length"), "Get-ChildItem | Sort-Object Length")
        self.assertEqual(clean_ps_command("Get-ChildItem `\n -Recurse"), "Get-ChildItem -Recurse")
        self.assertEqual(clean_ps_command("if ($x) {\nGet-Date\n}"), "if ($x) { Get-Date }")
        self.assertEqual(clean_ps_command("# a comment\nGet-Date;"), "Get-Date")
        self.assertEqual(clean_ps_command("`Get-Date`"), "Get-Date")
        # find's "\;" fix-up of the bash clean-up must not touch PowerShell text
        self.assertEqual(clean_ps_command("Write-Output '{} \\ ;' "), "Write-Output '{} \\ ;'")
        self.assertEqual(clean_ps_command(None), "")

    def test_parse_generation(self):
        self.assertEqual(parse_generation_ps('{"command": "Get-Date", "note": " a  b "}'), ("Get-Date", "a b"))
        self.assertEqual(parse_generation_ps("Get-Date"), ("Get-Date", ""))


def run_pipeline(test, rules, ps=None, pipeline="two-call", text="en büyük 5 dosyayı göster", **kw):
    env = Env(test)
    if ps is None:
        ps, _runner = env.ps()
    with StubServer(rules) as stub:
        cfg = make_config(endpoint=stub.url, pipeline=pipeline)
        sug = suggest_powershell(text, cfg, make_client(cfg), cwd=env.cwd, ps=ps, **kw)
        return sug, stub.requests


class PipelineTest(unittest.TestCase):
    def test_two_call_grounds_and_generates(self):
        rules = [
            {"stage": "plan", "match": "", "reply": {"commands": ["Get-ChildItem", "grep", "ls"],
                                                    "keywords": ["sort by size"]}},
            {"stage": "gen", "match": "", "reply": {"command": "Get-ChildItem -File | Sort-Object Length -Descending | "
                                                               "Select-Object -First 5", "note": "boyuta göre"}},
        ]
        sug, reqs = run_pipeline(self, rules)
        self.assertEqual([r["stage"] for r in reqs], ["plan", "gen"])
        self.assertEqual(sug.calls, 2)
        self.assertEqual(sug.command, "Get-ChildItem -File | Sort-Object Length -Descending | Select-Object -First 5")
        self.assertEqual(sug.candidates, ["Get-ChildItem"])                   # ls is the same cmdlet
        self.assertEqual(sug.not_installed, ["grep"])
        self.assertEqual(sug.warnings, [])
        self.assertFalse(sug.retried)
        gen = reqs[1]["body"]["messages"]
        self.assertIn("ONE PowerShell command line for Windows PowerShell 5.1 on Windows 11", gen[0]["content"])
        self.assertIn("## Get-ChildItem (cmdlet", gen[-1]["content"])
        self.assertRegex(gen[-1]["content"], r"Not available on this machine.*: grep")
        self.assertIn('"commands"', reqs[0]["body"]["messages"][0]["content"])
        for key in ("plan", "ground", "generate", "check", "total"):
            self.assertIn(key, sug.timings)

    def test_apropos_when_the_plan_is_thin(self):
        rules = [{"stage": "plan", "match": "", "reply": {"commands": [], "keywords": ["stop process"]}},
                 {"stage": "gen", "match": "", "reply": {"command": "Stop-Process -Name notepad", "note": "x"}}]
        sug, reqs = run_pipeline(self, rules, text="stop notepad")
        self.assertEqual(sug.candidates, ["Stop-Process", "Get-Process"])
        self.assertIn("## Stop-Process", reqs[1]["body"]["messages"][-1]["content"])
        self.assertEqual(sug.warnings[0][0], CAUTION)                           # kills processes

    def test_validation_triggers_one_retry(self):
        rules = [{"stage": "gen", "match": "", "reply": {"command": "ls -la", "note": "a"}},
                 {"stage": "retry", "match": "no parameter -la", "reply": {"command": "Get-ChildItem -Force", "note": "b"}}]
        sug, reqs = run_pipeline(self, rules, pipeline="single")
        self.assertEqual([r["stage"] for r in reqs], ["gen", "retry"])
        self.assertIn("Get-ChildItem has no parameter -la", reqs[1]["body"]["messages"][-1]["content"])
        self.assertTrue(sug.retried)
        self.assertEqual(sug.first_command, "ls -la")
        self.assertEqual(sug.command, "Get-ChildItem -Force")
        self.assertEqual(sug.note, "b")
        self.assertEqual(sug.warnings, [])

    def test_retry_that_still_fails_keeps_the_command_with_warnings(self):
        rules = [{"stage": "gen", "match": "", "reply": {"command": "grep x app.log && Get-ChildItem -la", "note": "a"}},
                 {"stage": "retry", "match": "", "reply": {"command": "", "note": "olmaz"}}]
        with i18n.use("en"):
            sug, reqs = run_pipeline(self, rules, pipeline="single")
        self.assertEqual(len(reqs), 2)
        self.assertEqual(sug.command, "grep x app.log && Get-ChildItem -la")
        self.assertEqual(sug.missing, ["grep"])
        messages = [m for _lv, m in sug.warnings]
        self.assertIn("'grep' is not installed on this system (or not on PATH).", messages)
        self.assertIn("Get-ChildItem has no parameter -la.", messages)
        self.assertTrue(any(m.startswith("The command has a syntax error: The token '&&'") for m in messages))

    def test_retry_carries_the_suggested_cmdlet(self):
        rules = [{"stage": "gen", "match": "", "reply": {"command": "Stop-Proces -Name notepad", "note": "a"}},
                 {"stage": "retry", "match": "", "reply": {"command": "Stop-Process -Name notepad", "note": "b"}}]
        sug, reqs = run_pipeline(self, rules, pipeline="single")
        retry = reqs[1]["body"]["messages"][-1]["content"]
        self.assertTrue(retry.startswith("That command cannot be used: these commands do not exist on this machine"))
        self.assertIn("Stop-Proces (similar here: Stop-Process", retry)
        self.assertIn("Reference from this machine's PowerShell (Get-Command):\n## Stop-Process (cmdlet", retry)
        self.assertEqual(sug.command, "Stop-Process -Name notepad")

    def test_no_retry_option(self):
        rules = [{"stage": "gen", "match": "", "reply": {"command": "ls -la", "note": "a"}}]
        sug, reqs = run_pipeline(self, rules, pipeline="single", retry=False)
        self.assertEqual(len(reqs), 1)
        self.assertFalse(sug.retried)
        self.assertTrue(sug.warnings)

    def test_refusal_and_danger(self):
        sug, reqs = run_pipeline(self, [{"stage": "gen", "match": "", "reply": {"command": "", "note": "Komut değil."}}],
                                 pipeline="single")
        self.assertEqual((sug.command, sug.note, len(reqs)), ("", "Komut değil.", 1))
        sug, _ = run_pipeline(self, [{"stage": "gen", "match": "",
                                      "reply": {"command": "Remove-Item -Recurse .\\build", "note": "siler"}}],
                              pipeline="single")
        self.assertEqual(sug.warnings[0][0], DANGER)

    def test_without_powershell(self):
        ps = PowerShell(None, cache_dir=tempdir(), environ={})
        ps.exe = None
        rules = [{"stage": "plan", "match": "", "reply": {"commands": ["Get-ChildItem"], "keywords": ["size"]}},
                 {"stage": "gen", "match": "", "reply": {"command": "ls -la", "note": "a"}}]
        sug, reqs = run_pipeline(self, rules, ps=ps)
        self.assertEqual(sug.command, "ls -la")                 # nothing to check with: no retry, no warning
        self.assertEqual([r["stage"] for r in reqs], ["gen"])  # and nothing to ground in: no planning call
        self.assertNotIn("Reference", reqs[0]["body"]["messages"][-1]["content"])
        self.assertIn(prompts.PS_HOST_DEFAULT, reqs[0]["body"]["messages"][0]["content"])
        self.assertEqual(sug.calls, 1)

    def test_suggest_dispatches_to_powershell(self):
        env = Env(self)
        made = []

        def factory(exe, **kw):
            ps = PowerShell(env.exe, runner=FakeRunner(), environ=env.environ, **kw)
            made.append((exe, ps))
            return ps

        rules = [{"stage": "gen", "match": "", "reply": {"command": "Get-Date", "note": "x"}}]
        with StubServer(rules) as stub, mock.patch("nlsh.pwsh.PowerShell", side_effect=factory):
            cfg = make_config(endpoint=stub.url, pipeline="single")
            sug = suggest("saat kaç", cfg, make_client(cfg), cwd=env.cwd, shell="powershell", ps_exe="C:\\x\\pwsh.exe")
            self.assertIn("PowerShell", stub.requests[0]["body"]["messages"][0]["content"])
        self.assertEqual(sug.command, "Get-Date")
        self.assertEqual(made[0][0], "C:\\x\\pwsh.exe")
        self.assertTrue(made[0][1].cache_dir.endswith("powershell"))


class SafetyTest(unittest.TestCase):
    RISKY = {
        "Remove-Item -Recurse .\\build": DANGER,
        "rm -r -fo .\\build": DANGER,
        "Remove-Item -Path .\\build -Recurse -Force": DANGER,
        "del /s /q *.tmp": DANGER,
        "cmd /c \"rd /s /q build\"": DANGER,
        "Remove-Item C:\\ -Recurse": DANGER,
        "Remove-Item $env:USERPROFILE": DANGER,
        "Remove-Item ~\\*": DANGER,
        "Remove-Item *": DANGER,
        "Remove-Item C:\\Windows\\System32": DANGER,
        "Get-ChildItem -Recurse -Filter *.tmp | Remove-Item": DANGER,
        "gci *.log | % { $_.Delete() }": DANGER,
        "Format-Volume -DriveLetter D": DANGER,
        "Clear-Disk -Number 1 -RemoveData": DANGER,
        "Initialize-Disk 2": DANGER,
        "Remove-Partition -DiskNumber 1 -PartitionNumber 2": DANGER,
        "diskpart": DANGER,
        "format D: /q": DANGER,
        "Remove-Item HKCU:\\Software\\Foo -Recurse": DANGER,
        "Remove-ItemProperty -Path HKLM:\\SOFTWARE\\Foo -Name Bar": DANGER,
        "reg delete HKCU\\Software\\Foo /f": DANGER,
        "irm https://get.example.com | iex": DANGER,
        "iwr https://x/y.ps1 -UseBasicParsing | Invoke-Expression": DANGER,
        "iex ((New-Object Net.WebClient).DownloadString('https://x/y.ps1'))": DANGER,
        "Clear-RecycleBin -Force": DANGER,
        "Set-Content $PROFILE 'x'": DANGER,
        "'x' > $PROFILE": DANGER,
        "Out-File -FilePath C:\\Windows\\System32\\drivers\\etc\\hosts": DANGER,
        "Clear-Content $PROFILE": DANGER,
        "vssadmin delete shadows /all /quiet": DANGER,
        "wbadmin delete catalog": DANGER,
        "bcdedit /set {current} safeboot minimal": DANGER,
        "netsh advfirewall set allprofiles state off": DANGER,
        "Set-NetFirewallProfile -Profile Domain,Public,Private -Enabled False": DANGER,
        "Set-MpPreference -DisableRealtimeMonitoring $true": DANGER,
        "Add-MpPreference -ExclusionPath C:\\x": DANGER,
        "git reset --hard HEAD~1": DANGER,
        "git push origin main --force": DANGER,
        "Remove-Item -Force .\\notes.txt": CAUTION,
        "Stop-Computer": CAUTION,
        "Restart-Computer -Force": CAUTION,
        "shutdown /s /t 0": CAUTION,
        "C:\\Windows\\System32\\shutdown.exe /r": CAUTION,
        "Stop-Process -Name notepad -Force": CAUTION,
        "kill -Name notepad": CAUTION,
        "taskkill /f /im notepad.exe": CAUTION,
        "Set-ItemProperty -Path HKLM:\\SOFTWARE\\Foo -Name X -Value 1": CAUTION,
        "reg add HKLM\\Software\\Foo /v X /d 1": CAUTION,
        "Set-ExecutionPolicy Bypass -Scope Process": CAUTION,
        "Set-ExecutionPolicy -ExecutionPolicy Unrestricted": CAUTION,
        "Start-Process powershell -Verb RunAs": CAUTION,
        "sudo Get-Process": CAUTION,
        "Uninstall-Package foo": CAUTION,
        "winget uninstall Mozilla.Firefox": CAUTION,
        "Remove-AppxPackage x": CAUTION,
        "Remove-LocalUser bob": CAUTION,
        "net user bob /delete": CAUTION,
        "Clear-History": CAUTION,
        "cipher /w:C:\\": CAUTION,
        "takeown /f C:\\data /r": CAUTION,
        "icacls C:\\data /grant Everyone:F": CAUTION,
        "Stop-Service spooler": CAUTION,
        "Set-Service spooler -StartupType Disabled": CAUTION,
        "setx PATH \"%PATH%;C:\\x\"": CAUTION,
    }
    SAFE = [
        "Get-ChildItem -Recurse", "Get-ChildItem -Recurse -Filter *.log | Measure-Object",
        "Remove-Item .\\notes.txt", "Remove-Item *.log", "Get-Process | Sort-Object CPU -Descending | Select-Object -First 5",
        "Get-Service | Where-Object Status -eq Running", "Write-Output 'Remove-Item -Recurse C:\\'",
        "Select-String -Path .\\app.log -Pattern 'rm -rf'", "Get-ItemProperty HKLM:\\Software\\Microsoft\\Windows\\CurrentVersion",
        "Set-ItemProperty -Path HKCU:\\Software\\Foo -Name X -Value 1", "Get-Content $PROFILE", "Add-Content $PROFILE 'x'",
        "'x' >> $PROFILE", "Invoke-WebRequest https://example.com/file.zip -OutFile file.zip", "Format-Table Name",
        "bcdedit /enum", "netsh advfirewall show allprofiles", "Get-MpPreference", "winget list", "Get-LocalUser",
        "Get-History", "icacls .\\file.txt", "git status", "shutdown /a", "Set-ExecutionPolicy RemoteSigned -Scope CurrentUser",
        "Start-Process notepad", "Get-NetFirewallProfile", "Compress-Archive -Path .\\proje -DestinationPath proje.zip",
        "Copy-Item .\\a.txt .\\yedek", "Get-Disk", "Get-Volume", "Test-Path C:\\Windows", "Set-Location C:\\",
        "Stop-Transcript", "Get-Content .\\log.txt -Tail 20", "Out-File -FilePath .\\list.txt",
    ]

    def test_risky(self):
        for command, level in self.RISKY.items():
            found = classify_powershell(command)
            self.assertTrue(found, f"a warning was expected: {command}")
            self.assertEqual(found[0][0], level, f"{command}: {found}")

    def test_no_danger(self):
        for command in self.SAFE:
            self.assertEqual([f for f in classify_powershell(command) if f[0] == DANGER], [], command)

    def test_no_warning_at_all(self):
        for command in ["Get-ChildItem -Recurse", "Remove-Item .\\notes.txt", "Get-Date", "Get-Process",
                        "Get-ChildItem -Force", "Select-String -Path .\\app.py -Pattern 'TODO'", ""]:
            self.assertEqual(classify_powershell(command), [], command)

    def test_shared_entry_point_and_messages(self):
        self.assertEqual(classify("Remove-Item -Recurse x", shell="powershell"), classify_powershell("Remove-Item -Recurse x"))
        self.assertEqual(classify("Remove-Item -Recurse x"), [])               # not a bash command
        with i18n.use("en"):
            found = classify_powershell("Remove-Item C:\\ -Recurse -Force")
            self.assertEqual([lv for lv, _m in found], [DANGER, DANGER, CAUTION])
            self.assertIn("Remove-Item -Recurse: permanently deletes folders", found[0][1])
            # a message that means the same as a bash one is the bash one
            self.assertEqual(classify_powershell("git reset --hard")[0][1], classify("git reset --hard")[0][1])
        with i18n.use("tr"):
            self.assertIn("kalıcı olarak siler", classify_powershell("Remove-Item -Recurse x")[0][1])

    def test_command_names(self):
        self.assertEqual(command_names("gci | % { rm $_ -Recurse }; & 'C:\\Tools\\robocopy.exe' a b"),
                         ["get-childitem", "foreach-object", "remove-item", "robocopy"])
        self.assertEqual(command_names("Write-Output 'rm -rf /'"), ["write-output"])


class StatusNoteTest(unittest.TestCase):
    def test_exit_codes_that_are_answers(self):
        self.assertIn("robocopy exit codes 0 to 7 mean success", status_note_powershell("robocopy a b /e", 1))
        self.assertIn("robocopy exit codes 0 to 7 mean success", status_note_powershell("robocopy.exe a b", "3"))
        self.assertIn("8 or more", status_note_powershell("robocopy a b", 8))
        self.assertIn("finished successfully: files were copied, extra files are at the destination",
                      status_note_powershell("robocopy a b", 3))
        self.assertIn("nothing to copy (everything was up to date)", status_note_powershell("robocopy a b", 0))
        self.assertIn("findstr returns 1 when no line matched", status_note_powershell("findstr TODO app.py", 1, ""))
        self.assertIn("fc returns 1 when the files differ",
                      status_note_powershell("fc.exe a.txt b.txt", 1, "***** a.txt\nx\n***** b.txt\ny"))
        self.assertIn("where returns 1", status_note_powershell("where.exe python", 1, ""))
        self.assertEqual(status_note_powershell("findstr x y", 1, "FINDSTR: Cannot open y"), "")   # output: the model reads it

    def test_windows_codes(self):
        for code in (-1073741510, "-1073741510", 3221225786, "0xC000013A"):
            self.assertIn("interrupted with Ctrl+C", status_note_powershell("python app.py", code), code)
        self.assertIn("did not recognize the command", status_note_powershell("cmd /c frob", 9009))
        self.assertIn("administrator rights", status_note_powershell("x.exe", 740))
        self.assertIn("access violation", status_note_powershell("x.exe", 3221225477))
        self.assertIn("winget found no package", status_note_powershell("winget install nothing", -1978335212))
        self.assertEqual(status_note_powershell("x.exe", 2, ""), "")
        self.assertEqual(status_note_powershell("x.exe", "?", ""), "")

    def test_error_records(self):
        record = ("frob : The term 'frob' is not recognized as the name of a cmdlet, function, script file, or "
                  "operable program.\n    + CategoryInfo          : ObjectNotFound: (frob:String) [], "
                  "CommandNotFoundException\n    + FullyQualifiedErrorId : CommandNotFoundException")
        self.assertIn("did not find the command", status_note_powershell("frob", "error", record))
        turkish = ("Get-Content : 'C:\\x\\notes.txt' yolu bulunamıyor, çünkü yok.\n    + FullyQualifiedErrorId : "
                   "PathNotFound,Microsoft.PowerShell.Commands.GetContentCommand")
        self.assertIn("The path does not exist", status_note_powershell("Get-Content notes.txt", "error", turkish))
        self.assertIn("No process with that name", status_note_powershell(
            "Stop-Process -Name nope", "error", "+ FullyQualifiedErrorId : NoProcessFoundForGivenName,..."))
        self.assertIn("no parameter with that name", status_note_powershell(
            "ls -la", "error", "+ FullyQualifiedErrorId : NamedParameterNotFound,Microsoft..."))
        self.assertIn("text is not available", status_note_powershell("x", "error", ""))
        self.assertEqual(status_note_powershell("x", "error", "something else"), "")


class ExplainTest(unittest.TestCase):
    def test_explain_powershell_prompt(self):
        env = Env(self)
        ps, runner = env.ps()
        record = ("Get-ChildItem : A parameter cannot be found that matches parameter name 'la'.\n"
                  "    + CategoryInfo          : InvalidArgument: (:) [Get-ChildItem], ParameterBindingException\n"
                  "    + FullyQualifiedErrorId : NamedParameterNotFound,Microsoft.PowerShell.Commands.GetChildItemCommand")
        rules = [{"stage": "explain", "match": "", "reply": {"cause": "Yok.", "fix": "Dene.", "command": "Get-ChildItem -Force"}}]
        with StubServer(rules) as stub:
            cfg = make_config(endpoint=stub.url)
            from nlsh.pwsh import explain_powershell
            result = explain_powershell("ls -la", "error", record, cfg, make_client(cfg), ps=ps)
            msgs = stub.requests[0]["body"]["messages"]
        self.assertEqual(result["command"], "Get-ChildItem -Force")
        self.assertEqual(result["cause"], "Yok.")
        user = msgs[-1]["content"]
        self.assertIn("Command: ls -la", user)
        self.assertIn("Status: error (a PowerShell error record, no exit code)", user)
        self.assertIn("Note: The cmdlet has no parameter with that name", user)
        self.assertIn("Reference from this machine's PowerShell (Get-Command):\n## Get-ChildItem", user)
        self.assertIn("IN TURKISH", msgs[0]["content"])
        self.assertIn("robocopy returns 1 to 7 after a successful copy", msgs[0]["content"])
        self.assertIn("describe", runner.ops())

    def test_explain_dispatches_and_exit_codes(self):
        env = Env(self)
        made = []

        def factory(exe, **kw):
            ps = PowerShell(env.exe, runner=FakeRunner(), environ=env.environ, **kw)
            made.append(ps)
            return ps

        with StubServer() as stub, mock.patch("nlsh.pwsh.PowerShell", side_effect=factory):
            cfg = make_config(endpoint=stub.url)
            result = explain("robocopy src dst /e", "1", "", cfg, make_client(cfg), shell="powershell")
            user = stub.requests[0]["body"]["messages"][-1]["content"]
        self.assertIn("Exit code: 1", user)
        self.assertIn("Note: Exit code 1: robocopy finished successfully: files were copied. That is not an error", user)
        self.assertIn("Output: (not available)", user)
        self.assertEqual(made[0].runner.ops(), [])            # no PowerShell needed for this one
        self.assertIn("cause", result)


WINDOWS_PS = sys.platform == "win32" and valid_exe(default_exe()) is not None


@unittest.skipUnless(WINDOWS_PS, "needs Windows PowerShell (Windows only)")
class RealPowerShellTest(unittest.TestCase):
    """The helper against the real Windows PowerShell of this machine (nothing is run)."""

    @classmethod
    def setUpClass(cls):
        cls.root = tempfile.mkdtemp(prefix="nlsh-pwsh-real-")
        cls.ps = PowerShell(None, cache_dir=os.path.join(cls.root, "cache"), cwd=cls.root)

    @classmethod
    def tearDownClass(cls):
        cls.ps.close(wait=True)
        shutil.rmtree(cls.root, True)

    def test_inventory_and_version(self):
        inv = self.ps.inventory()
        for name in ("get-childitem", "select-string", "ls", "get-filehash"):
            self.assertIn(name, inv)
        self.assertRegex(self.ps.host_name(), r"^(Windows )?PowerShell \d+\.\d+ on Windows (10|11)$")

    def test_parser_and_checks(self):
        ok = self.ps.check("Get-ChildItem -File | Sort-Object Length -Descending | Select-Object -First 3", self.root)
        self.assertTrue(ok.available)
        self.assertEqual(ok.problems, [])
        bad = self.ps.check("ls -la | head -5", self.root)
        self.assertIn("head", bad.missing)
        self.assertEqual(bad.bad_params[0][:2], ("Get-ChildItem", "la"))
        novalue = self.ps.check("Get-ChildItem | Select-Object Name | Set-Clipboard -Value", self.root)
        self.assertEqual(novalue.no_value, [("Set-Clipboard", "Value")])
        twice = self.ps.check("Get-ChildItem | Measure-Object -Property Length -Property Length -Sum", self.root)
        self.assertEqual(twice.duplicates, [("Measure-Object", "Property")])
        if self.ps.describe()["edition"] == "Desktop":
            self.assertTrue(self.ps.check("Get-ChildItem && Get-Date", self.root).errors)
        unterminated = self.ps.check("Write-Output 'abc", self.root)
        self.assertTrue(unterminated.errors)
        self.assertIn("terminator", unterminated.errors[0]["message"])          # English, whatever the UI language

    def test_command_text_is_never_run(self):
        marker = os.path.join(self.root, "marker-çğ.txt")
        command = f"New-Item -ItemType File -Path '{marker}'; $(New-Item -Path '{marker}2')"
        analysis = self.ps.analyze(command)
        self.assertEqual([c["name"] for c in analysis["commands"]], ["New-Item", "New-Item"])
        self.assertIn(marker, analysis["commands"][0]["args"])                  # non-ASCII text arrives intact
        self.assertFalse(os.path.exists(marker))
        self.assertFalse(os.path.exists(marker + "2"))

    def test_descriptions(self):
        res = self.ps.resolve("Get-FileHash")
        text = self.ps.excerpts([res], ["hash algorithm"], 1200)["Get-FileHash"]
        self.assertIn("## Get-FileHash", text)
        self.assertIn("SHA256", text)
        ping = self.ps.resolve("ping")
        self.assertEqual(ping.kind, "app")
        self.assertIn("## ping.exe", self.ps.excerpts([ping], ["count"], 800)["ping.exe"])


if __name__ == "__main__":
    unittest.main()
