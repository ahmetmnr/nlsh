"""User-defined actions (nlsh/plugins.py): TOML files in an actions.d directory.

Each test writes its files into a fresh temporary directory (mode 0755, files 0644
unless the test is about modes) and loads them with plugins.Loader or with
desktop.build_registry(plugin_dirs=...). Plans go through actions.RecordingRunner:
nothing a plugin describes is ever run. Ownership by root or another user cannot be
arranged without root, so _safe_owner is checked with fake stat results.
"""

import os
import shutil
import tempfile
import textwrap
import types
import unittest
from unittest import mock

from nlsh import act, desktop, i18n, plugins
from nlsh.actions import BUILTIN, CONFIRM, SAFE, ActionError, RecordingRunner
from nlsh.desktop import SystemContext, build_registry
from tests.fixture_desktop import build
from tests.helpers import ROOT, linux_only

# 0.7.0: these use Linux programs, uid/mode bits and symlinks; the Windows rules (ACL
# check, .exe-only programs) are tested in tests/test_windows_backend.py.
LINUX_RULES = "Linux programs and Unix file modes; the Windows plugin rules are in tests/test_windows_backend.py"

EXAMPLES = os.path.join(ROOT, "examples", "actions.d")
BUILTIN_IDS = {a.id for a in build_registry()}

BOOL = '[[param]]\nname = "on"\ntype = "bool"\ndescription = "true: on, false: off"\n'


def toml(argv='[["true"]]', top="", params="", id="my_thing"):
    """A small action file; `top` goes before argv, `params` ([[param]] tables) after it."""
    return (f'id = "{id}"\ntitle = "My thing"\ndescription = "Does my thing."\n{top}\n'
            f'argv = {argv}\n{params}')


def make_ctx(test):
    root = tempfile.mkdtemp(prefix="nlsh-plugins-")
    test.addCleanup(shutil.rmtree, root, True)
    env = build(root)
    return SystemContext(environ=env, root=env["NLSH_FIXTURE_ROOT"]), env


class Base(unittest.TestCase):
    def setUp(self):
        self.ctx, self.env = make_ctx(self)
        self.dir = self.new_dir()

    def new_dir(self):
        path = tempfile.mkdtemp(prefix="nlsh-actions.d-")
        self.addCleanup(shutil.rmtree, path, True)
        os.chmod(path, 0o755)
        return path

    def write(self, name, text, directory=None, mode=0o644):
        path = os.path.join(directory or self.dir, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(textwrap.dedent(text))
        os.chmod(path, mode)
        return path

    def load(self, directory=None):
        loader = plugins.Loader([(directory or self.dir, "user")], make_folder_param=desktop._folder_param)
        _signature, actions, errors = loader.load(BUILTIN_IDS)
        return actions, errors

    def registry(self, *dirs):
        return build_registry(plugin_dirs=[(d, "user") for d in (dirs or (self.dir,))])

    def refused(self, text, expect):
        """A file with `text` is not loaded, and its one error (English) contains `expect`."""
        directory = self.new_dir()
        path = self.write("a.toml", text, directory)
        with i18n.use("en"):
            actions, errors = self.load(directory)
        self.assertEqual(actions, [], text)
        self.assertEqual(len(errors), 1, errors)
        self.assertTrue(errors[0].startswith(path + ": "), errors)
        self.assertIn(expect, errors[0], text)

    def plan(self, reg, action_id, **params):
        action, clean = reg.validate(action_id, params, self.ctx)
        return action.plan(clean, self.ctx, RecordingRunner())


class ExamplesTest(Base):
    def setUp(self):
        super().setUp()
        for name in ("work-vpn.toml", "text-size.toml"):
            shutil.copy(os.path.join(EXAMPLES, name), os.path.join(self.dir, name))
            os.chmod(os.path.join(self.dir, name), 0o644)
        self.reg = self.registry()

    def texts(self, action_id, params):
        action, clean = self.reg.validate(action_id, params, self.ctx)
        return action.title, action.preview(clean, self.ctx), action.done(clean, self.ctx)

    def test_examples_load_without_errors(self):
        self.assertEqual(self.reg.errors, [])
        vpn, size = self.reg.get("work_vpn"), self.reg.get("text_size")
        self.assertEqual(vpn.source, os.path.join(self.dir, "work-vpn.toml"))
        self.assertEqual(size.source, os.path.join(self.dir, "text-size.toml"))
        self.assertEqual((vpn.risk, size.risk), (SAFE, SAFE))
        self.assertEqual(self.reg.get("wifi_set").source, BUILTIN)
        consts = [alt["properties"]["action"]["const"] for alt in self.reg.schema(self.ctx)["anyOf"]]
        self.assertIn("work_vpn", consts)
        self.assertIn("text_size", consts)

    @linux_only(LINUX_RULES)
    def test_work_vpn(self):
        self.assertEqual([s.argv for s in self.plan(self.reg, "work_vpn", on=True)],
                         [["nmcli", "connection", "up", "id", "Work VPN"]])
        steps = self.plan(self.reg, "work_vpn", on=False)
        self.assertEqual([s.argv for s in steps], [["nmcli", "connection", "down", "id", "Work VPN"]])
        self.assertFalse(steps[0].launch)
        with i18n.use("en"):
            self.assertEqual(self.texts("work_vpn", {"on": True}),
                             ("Work VPN", "The work VPN will be connected.", "The work VPN was connected."))
            self.assertEqual(self.texts("work_vpn", {"on": False})[2], "The work VPN was disconnected.")
            self.assertEqual(self.reg.get("work_vpn").description, "Connects to or disconnects from the work VPN.")
            self.assertEqual(self.reg.get("work_vpn").verified, "defined by the user; not checked by nlsh")
        with i18n.use("tr"):
            self.assertEqual(self.texts("work_vpn", {"on": False}),
                             ("İş VPN'i", "İş VPN'i kesilecek.", "İş VPN'i kesildi."))
            self.assertEqual(self.reg.get("work_vpn").verified, "kullanıcı tanımladı; nlsh denetlemedi")
        with self.assertRaises(ActionError):
            self.reg.validate("work_vpn", {"on": "up"}, self.ctx)

    @linux_only(LINUX_RULES)
    def test_text_size(self):
        self.assertEqual([s.argv for s in self.plan(self.reg, "text_size", size="1.25")],
                         [["gsettings", "set", "org.gnome.desktop.interface", "text-scaling-factor", "1.25"]])
        with i18n.use("en"):
            self.assertEqual(self.texts("text_size", {"size": "1.25"}),
                             ("Text size", "The text size will be set to large.", "Done."))
        with i18n.use("tr"):
            self.assertEqual(self.texts("text_size", {"size": "1.5"}),
                             ("Yazı boyutu", "Yazı boyutu daha büyük yapılacak.", "Tamam."))
        for bad in ("2.0", "1.25; reboot", 1.25):
            with self.assertRaises(ActionError, msg=bad):
                self.reg.validate("text_size", {"size": bad}, self.ctx)

    def test_catalogue_and_prompt(self):
        def entry(lang, action_id):
            with i18n.use(lang):
                return next(a for a in self.reg.catalogue(self.ctx) if a["id"] == action_id)
        en, tr = entry("en", "text_size"), entry("tr", "text_size")
        self.assertEqual(en["source"], os.path.join(self.dir, "text-size.toml"))
        self.assertEqual(en["params"][0]["choices"], [{"value": "1.0", "label": "normal"},
                                                      {"value": "1.25", "label": "large"},
                                                      {"value": "1.5", "label": "larger"}])
        self.assertEqual([c["label"] for c in tr["params"][0]["choices"]], ["normal", "büyük", "daha büyük"])
        self.assertEqual(tr["params"][0]["description"], "1.0: normal, 1.25: büyük, 1.5: daha büyük")
        self.assertEqual(entry("en", "wifi_set")["source"], BUILTIN)
        prompt = act.system_prompt(self.reg, self.ctx)
        self.assertIn("work_vpn: Connects to or disconnects from the work VPN (VPN connection of the office). | "
                      "on (true: connect, false: disconnect)\n", prompt)
        self.assertIn('text_size: Changes the text size of the whole desktop (accessibility): normal, large or larger. '
                      '| size: "1.0" (normal) | "1.25" (large) | "1.5" (larger)\n', prompt)
        # What the model is told never depends on the user-interface language.
        with i18n.use("tr"):
            self.assertEqual(act.system_prompt(self.reg, self.ctx), prompt)


class FileRulesTest(Base):
    @linux_only(LINUX_RULES)
    def test_defaults_risk_preview_and_launch(self):
        self.write("hello.toml", toml(argv='[["notify-send", "Hello {who}"]]',
                                      params='[[param]]\nname = "who"\ntype = "enum"\nvalues = ["world", "you"]\n'
                                             'description = "who to greet"\n'))
        self.write("open.toml", toml(id="open_site", top="launch = true\nrisk = \"safe\"",
                                     argv='[["xdg-open", "https://example.org"]]'))
        reg = self.registry()
        self.assertEqual(reg.errors, [])
        hello = reg.get("my_thing")
        self.assertEqual(hello.risk, CONFIRM)           # not given: confirm
        action, p = reg.validate("my_thing", {"who": "world"}, self.ctx)
        with i18n.use("en"):
            self.assertEqual(action.preview(p, self.ctx), "This will run: notify-send 'Hello world'")
            self.assertEqual(action.done(p, self.ctx), "Done.")
        with i18n.use("tr"):
            self.assertEqual(action.preview(p, self.ctx), "Şu çalıştırılacak: notify-send 'Hello world'")
            self.assertEqual(action.title, "My thing")             # English only: shown as it is
            self.assertEqual(action.params[0].description, "who to greet")
        steps = self.plan(reg, "open_site")
        self.assertTrue(steps[0].launch)
        self.assertEqual(reg.get("open_site").risk, SAFE)

    @linux_only(LINUX_RULES)
    def test_group_or_other_writable_files_are_refused(self):
        good = self.write("good.toml", toml(id="good_one"))
        group = self.write("group.toml", toml(id="group_one"), mode=0o664)
        other = self.write("other.toml", toml(id="other_one"), mode=0o646)
        os.mkdir(os.path.join(self.dir, "sub.toml"))           # not a regular file
        self.write("notes.md", "not an action")                 # not *.toml: ignored
        reg = self.registry()
        self.assertEqual(sorted(a.id for a in reg if a.source != BUILTIN), ["good_one"])
        self.assertEqual(reg.get("good_one").source, good)
        with i18n.use("en"):
            _actions, errors = self.load()
        self.assertEqual(len(errors), 3, errors)
        for path in (group, other, os.path.join(self.dir, "sub.toml")):
            self.assertIn(f"{path}: not loaded: the file must belong to you or root and must not be writable "
                          f"by others.", errors)

    @unittest.skipIf(os.name == "nt", "chmod does not change a Windows access list; the Windows rules are tested in "
                                      "tests/test_windows_backend.py")
    def test_group_writable_directory_is_refused(self):
        self.write("good.toml", toml(id="good_one"))
        os.chmod(self.dir, 0o775)
        reg = self.registry()
        self.assertIsNone(reg.get("good_one"))
        with i18n.use("en"):
            _actions, errors = self.load()
        self.assertEqual(errors, [f"{self.dir}: the directory belongs to someone else or is writable by others; "
                                  f"its actions are not loaded"])
        self.assertEqual(len(reg.errors), 1)

    @linux_only(LINUX_RULES)
    def test_symlink_owned_by_someone_else_is_refused(self):
        target = self.write("real.toml", toml(id="real_one"), directory=self.new_dir())
        link = os.path.join(self.dir, "link.toml")
        os.symlink(target, link)
        actions, errors = self.load()
        self.assertEqual([a.id for a in actions], ["real_one"])      # a link of your own is fine
        other = os.getuid() + 4242
        real_lstat = os.lstat

        def lstat(path, *args, **kw):
            st = real_lstat(path, *args, **kw)
            if path == link:
                return types.SimpleNamespace(st_uid=other, st_mode=st.st_mode)
            return st
        with mock.patch("os.lstat", lstat):
            actions, errors = self.load()
        self.assertEqual(actions, [])
        self.assertEqual(len(errors), 1)

    @linux_only(LINUX_RULES)
    def test_safe_owner(self):
        uid = os.getuid()
        other = uid + 4242

        def st(owner, mode):
            return types.SimpleNamespace(st_uid=owner, st_mode=mode)
        for owner, mode in ((0, 0o100644), (uid, 0o100600), (uid, 0o100444), (0, 0o40755), (uid, 0o40700)):
            self.assertTrue(plugins._safe_owner(st(owner, mode)), (owner, oct(mode)))
        for owner, mode in ((other, 0o100644), (other, 0o40755), (uid, 0o100664), (0, 0o100646),
                            (uid, 0o40775), (uid, 0o40777), (0, 0o100666)):
            self.assertFalse(plugins._safe_owner(st(owner, mode)), (owner, oct(mode)))

    def test_size_count_and_missing_directory(self):
        self.refused(toml(top="# " + "x" * (64 * 1024)), "not loaded: larger than 64 KiB.")
        for n in range(plugins.MAX_ACTIONS + 1):
            self.write(f"a{n:02d}.toml", toml(id=f"action_{n:02d}"))
        with i18n.use("en"):
            actions, errors = self.load()
        self.assertEqual(len(actions), plugins.MAX_ACTIONS)
        n = plugins.MAX_ACTIONS
        self.assertEqual(errors, [f"{os.path.join(self.dir, f'a{n}.toml')}: not loaded: at most {n} user-defined actions."])
        self.assertEqual(self.load(os.path.join(self.dir, "missing")), ([], []))


class ProgramRulesTest(Base):
    @linux_only(LINUX_RULES)
    def test_forbidden_programs(self):
        for argv in ('[["sh", "-c", "rm -rf ~"]]', '[["bash", "script.sh"]]', '[["/bin/sh", "-c", "x"]]',
                     '[["/usr/bin/bash"]]', '[["bash5", "x"]]', '[["env", "FOO=1", "ls"]]', '[["sudo", "ls"]]',
                     '[["pkexec", "ls"]]', '[["systemd-run", "--user", "ls"]]', '[["xargs", "rm"]]',
                     '[["awk", "BEGIN{system(\\"x\\")}"]]', '[["busybox", "sh"]]', '[["nohup", "ls"]]',
                     '[["python3", "-c", "print(1)"]]', '[["python3.12", "-c", "x"]]', '[["/usr/bin/perl", "-e", "x"]]',
                     '[["node", "--eval", "x"]]', '[["true"], ["sh", "-c", "x"]]'):
            self.refused(toml(argv=argv), "is not allowed: user-defined actions run one program with fixed "
                                          "arguments, never a shell or code given as text.")

    def test_program_must_be_a_plain_name_or_absolute_path(self):
        for argv in ('[["{prog}", "x"]]', '[["x{prog}"]]', '[["./run.sh"]]', '[["bin/tool"]]',
                     '[["/usr/../bin/sh"]]', '[["my tool"]]', r'[["true\n"]]'):
            self.refused(toml(argv=argv, params='[[param]]\nname = "prog"\ntype = "enum"\nvalues = ["ls"]\n'
                                                'description = "x"\n'),
                         "The program must be a plain name or an absolute path")

    @linux_only(LINUX_RULES)
    def test_allowed_programs(self):
        self.write("a.toml", toml(argv='[["python3", "/opt/tools/report.py", "--quiet"], ["/usr/bin/gio", "open", "x"]]'))
        actions, errors = self.load()
        self.assertEqual((len(actions), errors), (1, []))
        self.assertEqual(actions[0].mechanism, "python3 /opt/tools/report.py --quiet ; /usr/bin/gio open x")

    def test_placeholders(self):
        self.refused(toml(argv='[["echo", "{x}"]]'), "'{x}' uses an unknown parameter 'x'.")
        self.refused(toml(argv='[["echo", "{on"]]', params=BOOL), "Unbalanced braces in '{on'.")
        self.refused(toml(argv='[["echo", "a}"]]'), "Unbalanced braces in 'a}'.")
        self.refused(toml(argv='[["echo", "{n|a|b}"]]',
                          params='[[param]]\nname = "n"\ntype = "int"\nmin = 1\nmax = 5\ndescription = "n"\n'),
                     "'{n|..|..}' is only for bool parameters.")
        self.refused(toml(argv='[["echo", "x"]]', top='preview = "Will {x}."'),
                     "'preview' uses an unknown parameter 'x'.")
        self.refused(toml(argv='[["echo", "x"]]', top='done = { en = "Done {", tr = "Tamam" }'),
                     "Unbalanced braces in 'Done {'.")
        for argv in ('[]', '"true"', '[["a"], ["b"], ["c"], ["d"], ["e"], ["f"]]', '[[]]', '[["true", ""]]'):
            self.refused(toml(argv=argv), "'argv' must be a list of 1 to 5 commands, each a list of strings.")


class SchemaRulesTest(Base):
    def test_top_level_keys(self):
        self.refused(toml(top="shell = true"), "Unknown keys: shell.")
        for bad_id in ("Bad-Id", "x", "1abc", "a" * 41, "my thing", r"my_thing\n", ""):
            self.refused(toml(id=bad_id), "'id' must be 2-40 characters: a-z, 0-9 and _, starting with a letter.")
        for taken in ("wifi_set", "app_close", "reminder_add", "system_info", "none"):
            self.refused(toml(id=taken), f"The id '{taken}' is already taken (built-in or another file).")
        self.refused('title = "x"\ndescription = "y"\nargv = [["true"]]\n', "'id' must be 2-40 characters")
        self.refused('id = "my_thing"\ndescription = "y"\nargv = [["true"]]\n', "'title' is missing.")
        self.refused(toml().replace('title = "My thing"', 'title = "' + "t" * 61 + '"'),
                     "'title' (en) must be one line of at most 60 characters.")
        self.refused(toml().replace('title = "My thing"', 'title = { tr = "Benim" }'),
                     "'title' must be a text or a table with at least 'en'.")
        self.refused(toml(top='risk = "yolo"'), "'risk' must be \"safe\" or \"confirm\".")
        self.refused(toml(top='launch = "yes"'), "'launch' must be true or false.")
        self.refused(toml(top=r'prompt = "two\nlines"'), "'prompt' must be one line of at most 300 characters.")
        self.refused("id = \n", "")            # not TOML at all: the parser's message

    def test_params(self):
        five = "".join(f'[[param]]\nname = "p{i}"\ntype = "bool"\ndescription = "x"\n' for i in range(5))
        self.refused(toml(params=five), "At most 4 [[param]] tables.")
        self.refused(toml(params=BOOL + BOOL), "Parameter 'on' is defined twice.")
        self.refused(toml(params=BOOL + 'regex = ".*"\n'), "Unknown keys in [[param]]: regex.")
        self.refused(toml(params=BOOL.replace('"on"', '"On"')), "Bad parameter name: 'On'.")
        self.refused(toml(params=BOOL.replace('"on"', r'"on\n"')), "Bad parameter name: 'on\\n'.")
        self.refused(toml(params=BOOL.replace('"bool"', '"string"')), "'on': type must be bool, int, enum or folder.")
        self.refused(toml(params=BOOL + 'default = "yes"\n'), "'on': default must be true or false.")

        def enum(values, extra=""):
            return f'[[param]]\nname = "size"\ntype = "enum"\nvalues = {values}\ndescription = "x"\n{extra}'
        words = "'size': 'values' must be 1 to 20 different words"
        for values in ('["a b"]', '["a", "a"]', '[]', '["x;y"]', '[1, 2]', r'["1.0\n"]',
                       "[" + ", ".join(f'"v{i}"' for i in range(21)) + "]"):
            self.refused(toml(params=enum(values)), words)
        self.refused(toml(params=enum('["a", "b"]', 'labels = { c = "see" }\n')),
                     "'size': 'labels' must be a table keyed by the values.")
        self.refused(toml(params=enum('["a", "b"]', 'default = "c"\n')), "'size': default must be one of the values.")

        def integer(lo, hi, extra=""):
            return f'[[param]]\nname = "n"\ntype = "int"\nmin = {lo}\nmax = {hi}\ndescription = "x"\n{extra}'
        for lo, hi in ((5, 5), (6, 5), (1, '"9"'), (0, 2000000), ("true", 3)):
            self.refused(toml(params=integer(lo, hi)), "'n': an int needs min < max")
        self.refused(toml(params=integer(1, 5, "default = 9\n")),
                     "'n': default must be a whole number between min and max.")
        self.refused(toml(params='[[param]]\nname = "where"\ntype = "folder"\ndescription = "x"\ndefault = "home"\n'),
                     "'where': a folder parameter has no default.")

    def test_duplicate_id_across_files_keeps_the_first(self):
        first = self.write("a.toml", toml(id="same_id").replace("My thing", "First"))
        second = self.write("b.toml", toml(id="same_id").replace("My thing", "Second"))
        with i18n.use("en"):
            actions, errors = self.load()
        self.assertEqual([(a.id, a.source) for a in actions], [("same_id", first)])
        self.assertEqual(errors, [f"{second}: The id 'same_id' is already taken (built-in or another file)."])
        # Two directories (system-wide first): the first directory wins.
        later = self.new_dir()
        self.write("0.toml", toml(id="same_id").replace("My thing", "Later"), directory=later)
        reg = build_registry(plugin_dirs=[(self.dir, "system"), (later, "user")])
        with i18n.use("en"):
            self.assertEqual(reg.get("same_id").title, "First")
        self.assertEqual(len(reg.errors), 2)


class FolderParamTest(Base):
    FILE = '''\
        id = "open_in_code"
        title = { en = "Open in VS Code", tr = "VS Code'da aç" }
        description = "Opens a known folder in Visual Studio Code."
        risk = "safe"
        launch = true
        argv = [["code", "--new-window", "{where}"]]
        preview = { en = "{where} will be opened in VS Code.", tr = "{where} VS Code'da açılacak." }

        [[param]]
        name = "where"
        type = "folder"
        description = { en = "which folder", tr = "hangi klasör" }
        '''

    def setUp(self):
        super().setUp()
        self.write("code.toml", self.FILE)
        self.reg = self.registry()

    @linux_only(LINUX_RULES)
    def test_folder_resolves_to_the_absolute_path(self):
        self.assertEqual(self.reg.errors, [])
        steps = self.plan(self.reg, "open_in_code", where="downloads")
        self.assertEqual([s.argv for s in steps],
                         [["code", "--new-window", os.path.join(self.env["HOME"], "İndirilenler")]])
        self.assertTrue(steps[0].launch)
        action, clean = self.reg.validate("open_in_code", {"where": "downloads"}, self.ctx)
        self.assertEqual(clean, {"where": "downloads"})          # the key; the path only in the plan
        with i18n.use("en"):
            self.assertEqual(action.preview(clean, self.ctx), "İndirilenler will be opened in VS Code.")
        with i18n.use("tr"):
            self.assertEqual(action.preview(clean, self.ctx), "İndirilenler VS Code'da açılacak.")
            self.assertEqual(action.params[0].description, "hangi klasör")
        for bad in ("home", "trash", "/etc", "../..", "İndirilenler"):
            with self.assertRaises(ActionError, msg=bad):
                self.reg.validate("open_in_code", {"where": bad}, self.ctx)

    def test_missing_folder(self):
        shutil.rmtree(os.path.join(self.env["HOME"], "Şablonlar"))
        with i18n.use("en"):
            with self.assertRaises(ActionError) as cm:
                self.reg.validate("open_in_code", {"where": "templates"}, self.ctx)
            self.assertEqual(str(cm.exception), "This system has no 'Templates' folder.")
            # Gone between the check and the plan: still refused.
            action, clean = self.reg.validate("open_in_code", {"where": "downloads"}, self.ctx)
            shutil.rmtree(os.path.join(self.env["HOME"], "İndirilenler"))
            with self.assertRaises(ActionError) as cm:
                action.plan(clean, self.ctx, RecordingRunner())
            self.assertEqual(str(cm.exception), "This system has no 'Downloads' folder.")

    def test_prompt_says_folder(self):
        prompt = act.system_prompt(self.reg, self.ctx)
        self.assertIn("open_in_code: Opens a known folder in Visual Studio Code. | where: folder (not home/trash)\n",
                      prompt)
        schema = next(alt for alt in self.reg.schema(self.ctx)["anyOf"]
                      if alt["properties"]["action"]["const"] == "open_in_code")
        self.assertNotIn("home", schema["properties"]["params"]["properties"]["where"]["enum"])


class RefreshTest(Base):
    def bump(self, path, seconds):
        st = os.stat(path)
        os.utime(path, ns=(st.st_atime_ns, st.st_mtime_ns + seconds * 10**9))

    def test_refresh_picks_up_changes(self):
        reg = self.registry()
        self.assertIsNone(reg.get("my_thing"))
        builtin = len(reg.builtin)
        path = self.write("thing.toml", toml())
        self.bump(self.dir, 5)
        reg.refresh()
        self.assertIsNotNone(reg.get("my_thing"))
        entry = next(a for a in reg.catalogue(self.ctx) if a["id"] == "my_thing")
        self.assertEqual(entry["source"], path)
        self.assertEqual(len(list(reg)), builtin + 1)
        # Nothing changed: the same objects.
        action = reg.get("my_thing")
        reg.refresh()
        self.assertIs(reg.get("my_thing"), action)
        # Edited: the new text applies without a restart.
        self.write("thing.toml", toml().replace("My thing", "Renamed"))
        self.bump(path, 10)
        reg.refresh()
        with i18n.use("en"):
            self.assertEqual(reg.get("my_thing").title, "Renamed")
        # Broken: the action is gone and the error is reported; removed: no error either.
        self.write("thing.toml", toml(argv='[["sh", "-c", "x"]]'))
        self.bump(path, 15)
        reg.refresh()
        self.assertIsNone(reg.get("my_thing"))
        self.assertEqual(len(reg.errors), 1)
        self.assertIsNotNone(reg.get("wifi_set"))
        os.remove(path)
        self.bump(self.dir, 20)
        reg.refresh()
        self.assertEqual((reg.errors, len(list(reg))), ([], builtin))


if __name__ == "__main__":
    unittest.main()
