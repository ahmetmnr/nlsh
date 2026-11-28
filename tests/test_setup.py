"""`nlsh setup` (nlsh/usersetup.py): first-login activation, --undo and the
interactive model setup, always against a throw-away HOME. gsettings is either a
fake or the real binary with the keyfile backend and a private schema; gdbus and
systemctl are fakes; the model server is the stub (with its Ollama endpoints)."""

import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from nlsh import doctor, i18n, usersetup
from nlsh.shortcut import ENTRY_SCHEMA, LIST_KEY, NLSH_PATH, SCHEMA, format_strv, parse_strv
from tests.helpers import BIN, ROOT, free_port, isolated_env, linux_only, make_config
from tests.stub_server import StubServer
from tests.test_shortcut import COMPILER, OTHER, SCHEMA_XML, FakeGsettings

SHELL_FILE = os.path.join(ROOT, "shell", "nlsh.bash")


class FakeSystemctl:
    def __init__(self, session=True, active=False, enabled="enabled"):
        self.session, self.active, self.enabled = session, active, enabled
        self.calls = []

    def __call__(self, args):
        self.calls.append(list(args))
        verb = args[0]
        if verb == "show-environment":
            return (0 if self.session else 1), ""
        if verb == "is-active":
            return (0, "active") if self.active else (3, "inactive")
        if verb == "is-enabled":
            return 0, self.enabled
        if verb == "start":
            self.active = True
            return 0, ""
        return 0, ""


class UserSetupTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="nlsh-setup-home-")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.env = {"HOME": self.home}
        self.bashrc = os.path.join(self.home, ".bashrc")
        with open(self.bashrc, "w", encoding="utf-8") as fh:
            fh.write("# kullanıcının satırları\nalias ll='ls -l'")      # no trailing newline
        self.stub = StubServer().__enter__()
        self.addCleanup(self.stub.__exit__, None, None, None)
        self.cfg = make_config(endpoint=self.stub.url)
        self.gs = FakeGsettings()
        self.sysctl = FakeSystemctl()
        self.notes = []

    def notifier(self, argv):
        self.notes.append(argv)
        return 0

    def first_login(self, **kw):
        opts = dict(environ=self.env, gsettings=self.gs, systemctl=self.sysctl, notifier=self.notifier,
                    shell_file=SHELL_FILE, packaged=True)
        opts.update(kw)
        return usersetup.first_login(self.cfg, **opts)

    def read(self):
        with open(self.bashrc, encoding="utf-8") as fh:
            return fh.read()

    def marker(self):
        with open(usersetup.user_paths(self.env)["marker"], encoding="utf-8") as fh:
            return json.load(fh)

    @linux_only("the ~/.bashrc block and bash; the Windows profile block is in tests/test_winsetup.py")
    def test_first_login_activates_once_and_notifies(self):
        self.assertEqual(self.first_login(), 0)
        text = self.read()
        self.assertTrue(text.startswith("# kullanıcının satırları\nalias ll='ls -l'\n# >>> nlsh (paket) >>>\n"))
        self.assertIn(f". {SHELL_FILE}\n", text)
        self.assertIn('[ ! -f "$HOME/.local/share/nlsh/shell/nlsh.bash" ]', text)
        self.assertTrue(text.endswith("# <<< nlsh (paket) <<<\n"))
        self.assertEqual(parse_strv(self.gs.values[(SCHEMA, LIST_KEY)]), [NLSH_PATH])
        command = self.gs.values[(f"{ENTRY_SCHEMA}:{NLSH_PATH}", "command")]
        self.assertTrue(command.endswith(" window'"), command)
        self.assertEqual(self.sysctl.calls[-1], ["start", "nlshd.socket"])
        (argv,) = self.notes
        self.assertEqual(argv[:3], ["gdbus", "call", "--session"])
        body = argv[-4]
        self.assertIn("Ctrl+Alt+Boşluk", body)
        self.assertIn("nlsh setup --undo", body)
        self.assertEqual(len(self.marker()["done"]), 3)
        # Second login: nothing happens.
        self.assertEqual(self.first_login(), 0)
        self.assertEqual(self.read(), text)
        self.assertEqual(len(self.notes), 1)

    @linux_only("the ~/.bashrc block and bash; the Windows profile block is in tests/test_winsetup.py")
    def test_block_really_loads_the_integration_and_steps_aside_for_install_sh(self):
        self.first_login()
        env = {"HOME": self.home, "PATH": os.environ["PATH"], "TERM": "dumb",
               "NLSH_ENDPOINT": "http://127.0.0.1:9/v1", "NLSH_SYSTEM_CONFIG": "/nonexistent"}
        probe = "declare -F __nlsh_precmd >/dev/null && echo LOADED || echo ABSENT"
        out = subprocess.run(["bash", "-ic", probe], capture_output=True, text=True, env=env,
                             stdin=subprocess.DEVNULL, start_new_session=True).stdout
        self.assertIn("LOADED", out)
        dev = os.path.join(self.home, ".local", "share", "nlsh", "shell")
        os.makedirs(dev)
        with open(os.path.join(dev, "nlsh.bash"), "w") as fh:
            fh.write("__nlsh_dev_copy=1\n")
        out = subprocess.run(["bash", "-ic", probe], capture_output=True, text=True, env=env,
                             stdin=subprocess.DEVNULL, start_new_session=True).stdout
        self.assertIn("ABSENT", out)              # the package block skips itself

    def test_opt_out_and_existing_per_user_install(self):
        self.cfg.first_login_setup = False
        self.first_login()
        self.assertNotIn("nlsh", self.read())
        self.assertFalse(os.path.exists(usersetup.user_paths(self.env)["marker"]))
        self.cfg.first_login_setup = True
        os.makedirs(os.path.join(self.home, ".local", "share", "nlsh", "shell"))
        open(os.path.join(self.home, ".local", "share", "nlsh", "shell", "nlsh.bash"), "w").close()
        self.first_login()
        self.assertNotIn("nlsh", self.read())          # install.sh manages this user
        self.assertEqual(self.gs.log, [])
        self.assertEqual(self.notes, [])
        self.assertEqual(self.marker()["done"], [])

    def test_shortcut_left_alone_when_key_taken_or_already_set(self):
        self.gs.values[(SCHEMA, LIST_KEY)] = format_strv([OTHER])
        self.gs.values[(f"{ENTRY_SCHEMA}:{OTHER}", "binding")] = "'<Control><Alt>space'"
        self.gs.values[(f"{ENTRY_SCHEMA}:{OTHER}", "name")] = "'Başka'"
        done, notes = usersetup.activate_user(self.cfg, self.env, self.gs, self.sysctl, SHELL_FILE, True)
        self.assertEqual(parse_strv(self.gs.values[(SCHEMA, LIST_KEY)]), [OTHER])
        self.assertTrue(any("'Başka'" in n for n in notes), notes)
        self.gs.values[(SCHEMA, LIST_KEY)] = format_strv([NLSH_PATH])
        self.gs.values[(f"{ENTRY_SCHEMA}:{NLSH_PATH}", "binding")] = "'<Super>n'"
        done, notes = usersetup.activate_user(self.cfg, self.env, self.gs, self.sysctl, SHELL_FILE, True)
        self.assertTrue(any("zaten var (<Super>n)" in n for n in notes), notes)

    def test_no_gnome_still_adds_the_shell_block(self):
        done, notes = usersetup.activate_user(self.cfg, self.env, FakeGsettings(has_schema=False),
                                              FakeSystemctl(session=False), SHELL_FILE, True)
        self.assertEqual(len(done), 1)
        self.assertIn("nlsh (paket)", self.read())
        self.assertTrue(any("kısayolu eklenmedi" in n for n in notes), notes)

    def test_undo_removes_only_ours_and_sticks(self):
        self.first_login()
        self.gs.values[(SCHEMA, LIST_KEY)] = format_strv([OTHER, NLSH_PATH])
        self.assertEqual(usersetup.undo(self.cfg, environ=self.env, gsettings=self.gs), 0)
        self.assertEqual(self.read(), "# kullanıcının satırları\nalias ll='ls -l'\n")
        self.assertEqual(parse_strv(self.gs.values[(SCHEMA, LIST_KEY)]), [OTHER])
        self.assertTrue(self.marker()["undone"])
        self.first_login()                       # a later login does not add them back
        self.assertNotIn("nlsh", self.read())

    def test_model_hint_in_notification(self):
        self.cfg.endpoint = f"http://127.0.0.1:{free_port()}/v1"
        self.first_login()
        self.assertIn("nlsh setup", self.notes[0][-4])
        self.assertIn("bulunamadı", self.notes[0][-4])

    def test_ensure_socket_states(self):
        self.assertEqual(usersetup.ensure_socket(FakeSystemctl(session=False)), "nosystemd")
        self.assertEqual(usersetup.ensure_socket(FakeSystemctl(active=True)), "active")
        self.assertEqual(usersetup.ensure_socket(FakeSystemctl(enabled="masked")), "masked")
        self.assertEqual(usersetup.ensure_socket(FakeSystemctl(enabled="disabled")), "disabled")
        fake = FakeSystemctl(enabled="")
        self.assertEqual(usersetup.ensure_socket(fake), "missing")
        self.assertIn(["daemon-reload"], fake.calls)
        self.assertEqual(usersetup.ensure_socket(FakeSystemctl()), "started")

    def test_notify_quotes_for_gvariant(self):
        seen = []
        usersetup.notify("nlsh's", "a\nb\\c", runner=lambda argv: seen.append(argv) or 0)
        self.assertEqual(seen[0][-5:-3], ["'nlsh\\'s'", "'a\\nb\\\\c'"])

    def test_first_login_notification_in_english_and_turkish(self):
        with i18n.use("en"):
            self.assertEqual(self.first_login(), 0)
        summary, body = self.notes[0][-5:-3]
        self.assertEqual(summary, "'nlsh is ready'")
        self.assertIn("Turned on for this user: ", body)
        self.assertIn("the Ctrl+Alt+Space shortcut (nlsh window)", body)
        self.assertIn("To undo, run in a terminal: nlsh setup --undo", body)
        self.assertIn("natural language in new terminals", body)
        self.assertIn("# nlsh shell integration (added by nlsh setup", self.read())   # the block's comment
        os.remove(usersetup.user_paths(self.env)["marker"])
        with open(self.bashrc, "w", encoding="utf-8") as fh:
            fh.write("# user\n")
        self.gs = FakeGsettings()
        with i18n.use("tr"):
            self.first_login()
        summary, body = self.notes[1][-5:-3]
        self.assertEqual(summary, "'nlsh hazır'")
        self.assertIn("Bu kullanıcı için açıldı: ", body)
        self.assertIn("Ctrl+Alt+Boşluk kısayolu (nlsh penceresi)", body)
        self.assertIn("# nlsh kabuk entegrasyonu (nlsh setup ekledi", self.read())

    def test_sizes_follow_the_language(self):
        with i18n.use("en"):
            self.assertEqual(usersetup._gb(2497293803), "2.5 GB")
            self.assertEqual(usersetup._gb(0), "0.0 GB")
        with i18n.use("tr"):
            self.assertEqual(usersetup._gb(2497293803), "2,5 GB")
            self.assertEqual(usersetup._gb(12_960_000_000), "13,0 GB")


class DoctorTest(unittest.TestCase):
    """`nlsh doctor`'s report (in-process, stub model server, no daemon)."""

    def report(self, lang):
        with StubServer([{"match": "", "reply": {"ok": True}}]) as stub:
            cfg = make_config(endpoint=stub.url, daemon="off")
            out = io.StringIO()
            with i18n.use(lang):
                rc = doctor.main(cfg, out)
        return rc, out.getvalue()

    def test_english_report(self):
        rc, text = self.report("en")
        self.assertIn("health check", text.splitlines()[0])
        self.assertIn("[  OK  ] Model server is answering: http://", text)
        self.assertIn("[  OK  ] Model available: stub-model", text)
        self.assertIn("[  OK  ] Test request succeeded (", text)
        self.assertRegex(text, r"\n(Everything is ready \(\d+ warnings?\)|\d+ errors?, \d+ warnings?)\.\n$")
        self.assertNotIn("[ TAMAM ]", text)

    def test_turkish_report(self):
        rc, text = self.report("tr")
        self.assertIn("durum denetimi", text.splitlines()[0])
        self.assertIn("[ TAMAM ] Model mevcut: stub-model", text)
        self.assertIn("[ TAMAM ] Deneme isteği başarılı (", text)
        self.assertRegex(text, r"\n(Her şey hazır \(\d+ uyarı\)|\d+ hata, \d+ uyarı)\.\n$")

    def test_missing_model_fails(self):
        with StubServer(models=["başka:1b"]) as stub:
            cfg = make_config(endpoint=stub.url, daemon="off")
            out = io.StringIO()
            with i18n.use("en"):
                rc = doctor.main(cfg, out)
        self.assertEqual(rc, 1)
        self.assertIn("[ FAIL ] Model not installed: stub-model  (to download it: nlsh setup)", out.getvalue())
        self.assertRegex(out.getvalue(), r"\n\d+ errors?, \d+ warnings?\.\n$")


@unittest.skipUnless(os.name == "posix", "POSIX gerekli")
class SetupLanguageTest(unittest.TestCase):
    """`nlsh setup` without a model server, in English and in Turkish (the CLI)."""

    def run_setup(self, lang):
        home = tempfile.mkdtemp(prefix="nlsh-setup-lang-")
        self.addCleanup(shutil.rmtree, home, True)
        path = os.pathsep.join(d for d in os.environ["PATH"].split(os.pathsep)
                               if not os.path.exists(os.path.join(d, "ollama")))
        env = isolated_env(HOME=home, PATH=path, NLSH_LANG=lang, NLSH_ALLOW_ROOT="1",
                           NLSH_ENDPOINT=f"http://127.0.0.1:{free_port()}/v1")
        proc = subprocess.run([sys.executable, BIN, "setup"], env=env, capture_output=True, text=True,
                              encoding="utf-8", stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(proc.returncode, 1, proc.stderr)
        self.assertNotIn("Traceback", proc.stderr)
        return proc.stderr

    def test_english(self):
        err = self.run_setup("en")
        self.assertIn("setup", err.splitlines()[0])
        self.assertIn("1/4 Model server: http://127.0.0.1:", err)
        self.assertIn("nlsh: Ollama was not found.", err)
        self.assertIn("nlsh: nlsh never runs a remote script for you.", err)
        self.assertIn("nlsh:     https://ollama.com/download/linux", err)
        self.assertIn("run again: nlsh setup", err)

    def test_turkish(self):
        err = self.run_setup("tr")
        self.assertIn("kurulumu", err.splitlines()[0])
        self.assertIn("1/4 Model sunucusu: http://127.0.0.1:", err)
        self.assertIn("nlsh: Ollama bulunamadı.", err)
        self.assertIn("nlsh: nlsh uzaktan bir betiği sizin yerinize çalıştırmaz.", err)


FAKE_TOOL = """#!/bin/sh
printf '%s\\n' "$(basename "$0") $*" >> "$FAKE_LOG"
case "$(basename "$0") $*" in
    "systemctl --user show-environment"*) exit 1 ;;
esac
exit 0
"""


@unittest.skipUnless(os.name == "posix" and shutil.which("gsettings") and COMPILER, "gsettings yok")
class SetupCliTest(unittest.TestCase):
    """The real CLI: `nlsh setup`, `--first-login`, `--undo` with real gsettings
    (keyfile backend, private schema) and fake gdbus/systemctl/ollama on PATH."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nlsh-setup-cli-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        schemas = os.path.join(self.tmp, "schemas")
        os.makedirs(schemas)
        with open(os.path.join(schemas, "org.gnome.settings-daemon.plugins.media-keys.gschema.xml"), "w") as fh:
            fh.write(SCHEMA_XML)
        subprocess.run([COMPILER, schemas], check=True)
        self.home = os.path.join(self.tmp, "home")
        os.makedirs(self.home)
        with open(os.path.join(self.home, ".bashrc"), "w") as fh:
            fh.write("# user\n")
        fakebin = os.path.join(self.tmp, "bin")
        os.makedirs(fakebin)
        for tool in ("gdbus", "systemctl"):
            with open(os.path.join(fakebin, tool), "w") as fh:
                fh.write(FAKE_TOOL)
            os.chmod(os.path.join(fakebin, tool), 0o755)
        self.log = os.path.join(self.tmp, "calls.log")
        # PATH without any real `ollama`, plus the fakes.
        path = os.pathsep.join([fakebin] + [d for d in os.environ["PATH"].split(os.pathsep)
                                             if not os.path.exists(os.path.join(d, "ollama"))])
        self.env = isolated_env(HOME=self.home, XDG_CONFIG_HOME=os.path.join(self.home, ".config"),
                                GSETTINGS_BACKEND="keyfile", GSETTINGS_SCHEMA_DIR=schemas, PATH=path,
                                FAKE_LOG=self.log, NLSH_ALLOW_ROOT="1")   # the suite may run as root (WSL)
        for key in ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR", "XDG_STATE_HOME", "XDG_DATA_HOME"):
            self.env.pop(key, None)

    def nlsh(self, *args, stdin="", **env):
        proc = subprocess.run([sys.executable, BIN, *args], env=dict(self.env, **env), input=stdin,
                              capture_output=True, text=True, encoding="utf-8", timeout=120)
        return proc.returncode, proc.stdout, proc.stderr

    def calls(self, tool):
        try:
            with open(self.log, encoding="utf-8") as fh:
                return [line.split(" ", 1)[1].strip() for line in fh if line.startswith(tool + " ")]
        except OSError:
            return []

    def gs(self, *args):
        return subprocess.run(["gsettings", *args], env=self.env, capture_output=True, text=True).stdout.strip()

    def test_first_login_and_undo_from_the_source_tree(self):
        with StubServer() as stub:
            rc, out, err = self.nlsh("setup", "--first-login", NLSH_ENDPOINT=stub.url)
        self.assertEqual(rc, 0, err)
        self.assertEqual(parse_strv(self.gs("get", SCHEMA, LIST_KEY)), [NLSH_PATH])
        self.assertEqual(self.gs("get", f"{ENTRY_SCHEMA}:{NLSH_PATH}", "binding"), "'<Control><Alt>space'")
        (notify,) = self.calls("gdbus")
        self.assertIn("org.freedesktop.Notifications.Notify", notify)
        self.assertIn("nlsh setup --undo", notify)
        with open(os.path.join(self.home, ".bashrc")) as fh:
            text = fh.read()
        if usersetup.is_packaged(os.path.dirname(os.path.dirname(os.path.realpath(BIN)))):
            self.assertIn("# >>> nlsh (paket) >>>", text)      # suite run against an installed .deb tree
        else:
            self.assertEqual(text, "# user\n")                  # source tree: install.sh's job
        self.assertTrue(os.path.isfile(os.path.join(self.home, ".local", "state", "nlsh", "first-login")))
        rc, out, err = self.nlsh("setup", "--first-login")
        self.assertEqual(len(self.calls("gdbus")), 1)     # once per user
        rc, out, err = self.nlsh("setup", "--undo")
        self.assertEqual(rc, 0, err)
        self.assertRegex(err, r"Kaldırıldı: (~/\.bashrc bloğu, )?GNOME kısayolu")
        self.assertEqual(parse_strv(self.gs("get", SCHEMA, LIST_KEY)), [])

    def test_interactive_without_ollama_explains_and_stops(self):
        rc, out, err = self.nlsh("setup", NLSH_ENDPOINT=f"http://127.0.0.1:{free_port()}/v1")
        self.assertEqual(rc, 1)
        self.assertIn("Ollama bulunamadı", err)
        self.assertIn("https://ollama.com/download/linux", err)
        self.assertIn("sizin yerinize çalıştırmaz", err)
        self.assertNotIn("Traceback", err)

    def test_interactive_asks_before_pulling(self):
        with StubServer(models=["başka:1b"], ollama=True) as stub:
            rc, out, err = self.nlsh("setup", stdin="h\n", NLSH_ENDPOINT=stub.url,
                                     NLSH_MODEL="qwen3:4b-instruct-2507-q4_K_M")
            self.assertEqual(rc, 1, err)
            self.assertIn("Ollama 0.0.0-stub", err)
            self.assertIn("İndirme boyutu: ~2,5 GB", err)
            self.assertIn("indirilsin mi? [e/H]", err)
            self.assertIn("İndirilmedi", err)
            self.assertIn("açıldı: Ctrl+Alt+Boşluk kısayolu", err)      # activation runs anyway
            self.assertFalse([r for r in stub.requests if r["stage"] == "pull"])
            rc, out, err = self.nlsh("setup", stdin="e\n", NLSH_ENDPOINT=stub.url,
                                     NLSH_MODEL="qwen3:4b-instruct-2507-q4_K_M")
            pulls = [r for r in stub.requests if r["stage"] == "pull"]
        self.assertEqual([p["body"]["model"] for p in pulls], ["qwen3:4b-instruct-2507-q4_K_M"])
        self.assertIn("indirildi: qwen3:4b-instruct-2507-q4_K_M", err)
        self.assertIn("4/4 Denetim", err)
        self.assertIn("Model mevcut: qwen3:4b-instruct-2507-q4_K_M", out)        # doctor ran after the pull
        self.assertIn("GNOME kısayolu zaten var", err)
        self.assertNotIn("Traceback", out + err)

    @unittest.skipUnless(hasattr(os, "geteuid") and os.geteuid() == 0, "root gerekli")
    def test_root_gets_no_shell_block_or_shortcut(self):
        env = dict(self.env)
        env.pop("NLSH_ALLOW_ROOT")
        with StubServer() as stub:
            proc = subprocess.run([sys.executable, BIN, "setup"], env=dict(env, NLSH_ENDPOINT=stub.url),
                                  capture_output=True, text=True, encoding="utf-8", timeout=120)
        self.assertIn("root olarak çalışıyorsunuz", proc.stderr)
        self.assertEqual(parse_strv(self.gs("get", SCHEMA, LIST_KEY)), [])

    def test_pull_failure_is_reported(self):
        with StubServer(models=[], ollama=True, pull_error="dosya bulunamadı") as stub:
            rc, out, err = self.nlsh("setup", "--yes", NLSH_ENDPOINT=stub.url, NLSH_MODEL="x:1b")
        self.assertEqual(rc, 1)
        self.assertIn("İndirme başarısız: dosya bulunamadı", err)
        self.assertIn("bilinmiyor", err)                    # unknown model size


if __name__ == "__main__":
    unittest.main()
