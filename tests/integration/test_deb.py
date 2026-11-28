"""The .deb (packaging/build-deb.sh): built for real, inspected with dpkg-deb, and
installed for real only into a throw-away root (dpkg --root --force-script-chrootless,
so the maintainer scripts run with DPKG_ROOT set and never touch this system).
The maintainer scripts are also run on their own with every system tool they call
replaced by a recording fake. Skipped where dpkg is not available."""

import email.utils
import gzip
import os
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest

from tests.helpers import ROOT, isolated_env
from tests.stub_server import StubServer

BUILD = os.path.join(ROOT, "packaging", "build-deb.sh")
HAVE_DPKG = os.name == "posix" and shutil.which("dpkg-deb") and shutil.which("dpkg") and shutil.which("bash")
# Released packages kept next to the new build in dist/: 0.3.0 (the first one users
# installed), 0.4.0, 0.5.0 and 0.6.0 (the previous release).
OLD_DEB = os.path.join(ROOT, "dist", "nlsh_0.3.0_all.deb")
PREV_DEB = os.path.join(ROOT, "dist", "nlsh_0.4.0_all.deb")
LAST_DEB = os.path.join(ROOT, "dist", "nlsh_0.5.0_all.deb")
DEB_060 = os.path.join(ROOT, "dist", "nlsh_0.6.0_all.deb")

# Stand-ins for the tools the maintainer scripts call. They record their arguments
# and refuse to act on the real system: with DPKG_ROOT set the scripts must not call
# them at all (debhelper's own guard), without it they only log.
RECORDER = """#!/bin/sh
printf '%s|%s\\n' "$(basename "$0") $*" "${DPKG_ROOT:-}" >> "$NLSH_DEB_LOG"
exit 0
"""


def run(argv, **kw):
    kw.setdefault("capture_output", True)
    kw.setdefault("text", True)
    return subprocess.run(argv, **kw)


@unittest.skipUnless(HAVE_DPKG, "dpkg-deb/dpkg yok")
class DebPackageTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp(prefix="nlsh-deb-test-")
        proc = run(["bash", BUILD, os.path.join(cls.tmp, "dist")])
        if proc.returncode != 0:
            raise AssertionError("build-deb.sh failed:\n" + proc.stdout + proc.stderr)
        version = run([sys.executable, "-c", "import nlsh; print(nlsh.__version__)"], cwd=ROOT).stdout.strip()
        cls.deb = os.path.join(cls.tmp, "dist", f"nlsh_{version}_all.deb")
        cls.version = version

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.tmp, True)

    def field(self, name):
        return run(["dpkg-deb", "-f", self.deb, name]).stdout.strip()

    def members(self):
        """{path: TarInfo} of the data archive."""
        proc = subprocess.run(["dpkg-deb", "--fsys-tarfile", self.deb], capture_output=True, check=True)
        path = os.path.join(self.tmp, "data.tar")
        with open(path, "wb") as fh:
            fh.write(proc.stdout)
        with tarfile.open(path) as tar:
            return {m.name.lstrip("./"): m for m in tar.getmembers()}

    def control_dir(self):
        target = tempfile.mkdtemp(prefix="ctrl-", dir=self.tmp)
        subprocess.run(["dpkg-deb", "-e", self.deb, target], check=True)
        return target

    # -- what is in it ---------------------------------------------------------------
    def test_metadata(self):
        self.assertEqual(self.field("Package"), "nlsh")
        self.assertEqual(self.field("Architecture"), "all")
        self.assertEqual(self.field("Version"), self.version)
        depends = self.field("Depends")
        for dep in ("python3 (>= 3.11)", "python3-gi", "gir1.2-gtk-4.0", "libglib2.0-bin",
                    "init-system-helpers (>= 1.61)"):
            self.assertIn(dep, depends)
        self.assertNotIn("ollama", depends.lower())          # not in Ubuntu's archive
        self.assertEqual(self.field("Maintainer"), "ahmetmnr <ahmetmnr@users.noreply.github.com>")
        self.assertEqual(self.field("Homepage"), "https://github.com/ahmetmnr/nlsh")
        ctrl = self.control_dir()
        with open(os.path.join(ctrl, "conffiles")) as fh:
            self.assertEqual(fh.read().split(), ["/etc/nlsh/config.toml",
                                                 "/etc/xdg/autostart/nlsh-first-login.desktop"])
        for script in ("postinst", "prerm", "postrm"):
            self.assertTrue(os.access(os.path.join(ctrl, script), os.X_OK), script)
        with open(os.path.join(ctrl, "md5sums")) as fh:
            self.assertIn("usr/share/nlsh/nlsh/cli.py", fh.read())

    def test_layout_modes_and_owners(self):
        m = self.members()
        for path, info in m.items():
            self.assertEqual((info.uname, info.gname), ("root", "root"), path)
            if info.isdir():
                self.assertEqual(info.mode, 0o755, path)
        self.assertEqual(m["usr/share/nlsh/bin/nlsh"].mode, 0o755)
        self.assertEqual(m["usr/share/nlsh/nlsh/cli.py"].mode, 0o644)
        self.assertEqual(m["usr/share/nlsh/shell/nlsh.bash"].mode, 0o644)
        self.assertTrue(m["usr/bin/nlsh"].issym())
        self.assertEqual(m["usr/bin/nlsh"].linkname, "../share/nlsh/bin/nlsh")
        self.assertTrue(m["usr/bin/ai"].issym())                   # the short command
        self.assertEqual(m["usr/bin/ai"].linkname, "../share/nlsh/bin/nlsh")
        for path in ("usr/lib/systemd/user/nlshd.socket", "usr/lib/systemd/user/nlshd.service",
                     "usr/share/applications/nlsh.Launcher.desktop", "etc/nlsh/config.toml",
                     "etc/xdg/autostart/nlsh-first-login.desktop", "usr/share/doc/nlsh/copyright",
                     "usr/share/doc/nlsh/changelog.gz", "usr/share/doc/nlsh/README.md.gz",
                     "usr/share/doc/nlsh/README.tr.md.gz", "usr/share/doc/nlsh/ACTIONS.md.gz",
                     "usr/share/doc/nlsh/VOICE.md.gz", "usr/share/nlsh/nlsh/stt.py",
                     "usr/share/nlsh/nlsh/capture.py", "usr/share/nlsh/nlsh/windows.py",
                     "usr/share/doc/nlsh/examples/actions.d/work-vpn.toml",
                     "usr/share/doc/nlsh/examples/actions.d/text-size.toml",
                     "usr/share/nlsh/nlsh/lang_tr.py", "usr/share/nlsh/nlsh/plugins.py"):
            self.assertIn(path, m)
            self.assertEqual(m[path].mode, 0o644, path)
        self.assertFalse([p for p in m if "__pycache__" in p or p.endswith(".pyc")])
        self.assertFalse([p for p in m if p.startswith("usr/share/nlsh/tests")])
        if "SOURCE_DATE_EPOCH" not in os.environ:
            # Timestamps are clamped to the date of the first changelog entry.
            with open(os.path.join(ROOT, "packaging", "debian", "changelog"), encoding="utf-8") as fh:
                trailer = next(line for line in fh if line.startswith(" -- "))
            stamp = int(email.utils.parsedate_to_datetime(trailer.rstrip("\n").split(">  ", 1)[1]).timestamp())
            self.assertEqual({info.mtime for info in m.values()}, {stamp})

    def test_both_readmes_are_shipped(self):
        root = tempfile.mkdtemp(prefix="docs-", dir=self.tmp)
        subprocess.run(["dpkg-deb", "-x", self.deb, root], check=True)
        docs = os.path.join(root, "usr", "share", "doc", "nlsh")
        for name in ("README.md", "README.tr.md"):
            with gzip.open(os.path.join(docs, name + ".gz"), "rb") as fh:
                shipped = fh.read()
            with open(os.path.join(ROOT, name), "rb") as fh:
                self.assertEqual(shipped, fh.read(), name)
        # The copyright file: uncompressed, as in the source, DEP-5 with the MIT (Expat) text.
        with open(os.path.join(docs, "copyright"), encoding="utf-8") as fh:
            shipped = fh.read()
        with open(os.path.join(ROOT, "packaging", "debian", "copyright"), encoding="utf-8") as fh:
            self.assertEqual(shipped, fh.read())
        self.assertTrue(shipped.startswith("Format: https://www.debian.org/doc/packaging-manuals/copyright-format/1.0/\n"))
        self.assertIn("\nFiles: *\nCopyright: 2026 ahmetmnr\nLicense: Expat\n", shipped)
        self.assertIn("\nLicense: Expat\n Permission is hereby granted, free of charge,", shipped)

    # -- installed for real into a throw-away root --------------------------------------
    def fake_tools(self):
        stubs = tempfile.mkdtemp(prefix="stubs-", dir=self.tmp)
        for tool in ("deb-systemd-helper", "deb-systemd-invoke", "systemctl"):
            with open(os.path.join(stubs, tool), "w") as fh:
                fh.write(RECORDER)
            os.chmod(os.path.join(stubs, tool), 0o755)
        return stubs

    def dpkg(self, root, *args, env=None):
        argv = ["dpkg", f"--root={root}", f"--log={root}/dpkg.log", "--force-script-chrootless",
                "--force-depends"]
        if os.geteuid() != 0:
            argv.append("--force-not-root")
        proc = run(argv + list(args), env=env)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc

    def empty_root(self):
        root = tempfile.mkdtemp(prefix="root-", dir=self.tmp)
        for d in ("var/lib/dpkg/info", "var/lib/dpkg/updates", "var/lib/dpkg/triggers"):
            os.makedirs(os.path.join(root, d))
        for f in ("var/lib/dpkg/status", "var/lib/dpkg/available"):
            open(os.path.join(root, f), "w").close()
        return root

    def _upgrade_from(self, old_deb, missing_setting):
        """old_deb -> this build, with the conffile untouched and with it changed by the
        admin (dpkg keeps the admin's copy). `missing_setting`: a setting the old
        /etc/nlsh/config.toml does not have and this build's does."""
        log = os.path.join(self.tmp, "upgrade-tools.log")
        env = dict(os.environ, PATH=self.fake_tools() + os.pathsep + os.environ["PATH"], NLSH_DEB_LOG=log)
        for edited in (False, True):
            root = self.empty_root()
            self.dpkg(root, "-i", old_deb, env=env)
            conf = os.path.join(root, "etc", "nlsh", "config.toml")
            if edited:
                with open(conf, encoding="utf-8") as fh:
                    text = fh.read()
                self.assertIn('pipeline = "two-call"', text)
                with open(conf, "w", encoding="utf-8") as fh:
                    fh.write(text.replace('pipeline = "two-call"', 'pipeline = "single"'))
            self.dpkg(root, "--force-confold", "-i", self.deb, env=env)
            status = run(["dpkg-query", f"--root={root}", "-W", "-f=${Status} ${Version}", "nlsh"]).stdout
            self.assertEqual(status, f"install ok installed {self.version}")
            self.assertFalse(os.path.exists(log), "system tools were called with DPKG_ROOT set")
            self.assertEqual(os.readlink(os.path.join(root, "usr", "bin", "ai")), "../share/nlsh/bin/nlsh")
            with open(conf, encoding="utf-8") as fh:
                text = fh.read()
            if edited:
                self.assertIn('pipeline = "single"', text)          # the admin's file is kept...
                self.assertNotIn(missing_setting, text)
            else:
                self.assertIn(missing_setting + " = ", text)        # ...an untouched one is replaced
            for name in ("nlsh", "ai"):
                proc = run([os.path.join(root, "usr", "bin", name), "--version"], env=isolated_env())
                self.assertEqual(proc.stdout.strip(), f"nlsh {self.version}", proc.stderr)
            # The new code's defaults fill in what an old /etc/nlsh/config.toml lacks.
            proc = run([os.path.join(root, "usr", "bin", "ai"), "config"],
                       env=isolated_env(NLSH_SYSTEM_CONFIG=conf, NLSH_LANG="en"))
            self.assertIn("auto_action = true", proc.stdout)
            self.assertIn('chain_actions = "auto"', proc.stdout)
            self.assertIn("history = true", proc.stdout)
            self.assertIn('voice_lang = "auto"', proc.stdout)
            self.assertIn('lang = "en"', proc.stdout)                  # (from NLSH_LANG)
            self.assertIn("# system-wide settings:", proc.stdout)
            self.assertIn(("single" if edited else "two-call"), proc.stdout)
            self.assertNotIn("warning", proc.stdout)                  # an old file is valid for the new code
            pycache = os.path.join(root, "usr", "share", "nlsh", "nlsh", "__pycache__")
            self.assertTrue([f for f in os.listdir(pycache) if f.startswith("lang_tr.")])
            self.assertTrue([f for f in os.listdir(pycache) if f.startswith("plugins.")])   # new modules compiled
            docs = os.path.join(root, "usr", "share", "doc", "nlsh")
            self.assertTrue(os.path.isfile(os.path.join(docs, "examples", "actions.d", "work-vpn.toml")))
            self.dpkg(root, "-P", "nlsh", env=env)
            self.assertFalse(os.path.lexists(os.path.join(root, "usr", "bin", "ai")))
            self.assertFalse(os.path.exists(os.path.join(root, "usr", "share", "nlsh")))
            self.assertFalse(os.path.exists(docs))

    @unittest.skipUnless(os.path.isfile(OLD_DEB), "dist/nlsh_0.3.0_all.deb yok")
    def test_upgrade_from_0_3_0_in_throwaway_root(self):
        self._upgrade_from(OLD_DEB, "auto_action")

    @unittest.skipUnless(os.path.isfile(PREV_DEB), "dist/nlsh_0.4.0_all.deb yok")
    def test_upgrade_from_0_4_0_in_throwaway_root(self):
        self._upgrade_from(PREV_DEB, "chain_actions")

    @unittest.skipUnless(os.path.isfile(LAST_DEB), "dist/nlsh_0.5.0_all.deb yok")
    def test_upgrade_from_0_5_0_in_throwaway_root(self):
        self._upgrade_from(LAST_DEB, "voice_model")
        # The package never contains a speech engine or model (ai voice setup downloads them).
        names = list(self.members())
        self.assertIn("usr/share/doc/nlsh/VOICE.md.gz", names)
        self.assertIn("usr/share/nlsh/nlsh/stt.py", names)
        self.assertFalse([p for p in names if "whisper" in p.lower() or p.endswith((".bin", ".onnx", ".gguf"))])

    @unittest.skipUnless(os.path.isfile(DEB_060), "dist/nlsh_0.6.0_all.deb yok")
    def test_upgrade_from_0_6_0_in_throwaway_root(self):
        # 0.7.0 added the PowerShell hotkey setting to /etc/nlsh/config.toml.
        self._upgrade_from(DEB_060, "powershell_hotkey")
        names = list(self.members())
        # The Windows modules travel along (one source tree; they are only imported on
        # Windows) but nothing Windows-only that cannot run on Ubuntu is installed.
        for module in ("pwsh.py", "pssafety.py", "windows.py", "winapi.py", "console.py"):
            self.assertIn("usr/share/nlsh/nlsh/" + module, names)
        self.assertFalse([p for p in names if p.endswith((".ps1", ".cmd", ".lnk", ".exe"))])

    def test_install_use_remove_purge_in_throwaway_root(self):
        root = tempfile.mkdtemp(prefix="root-", dir=self.tmp)
        for d in ("var/lib/dpkg/info", "var/lib/dpkg/updates", "var/lib/dpkg/triggers"):
            os.makedirs(os.path.join(root, d))
        for f in ("var/lib/dpkg/status", "var/lib/dpkg/available"):
            open(os.path.join(root, f), "w").close()
        log = os.path.join(self.tmp, "tools.log")
        dpkg_env = dict(os.environ, PATH=self.fake_tools() + os.pathsep + os.environ["PATH"], NLSH_DEB_LOG=log)
        self.dpkg(root, "-i", self.deb, env=dpkg_env)
        status = run(["dpkg-query", f"--root={root}", "-W", "-f=${Status} ${Version}", "nlsh"]).stdout
        self.assertEqual(status, f"install ok installed {self.version}")
        self.assertFalse(os.path.exists(log), "system tools were called with DPKG_ROOT set")
        share = os.path.join(root, "usr", "share", "nlsh")
        self.assertTrue(os.listdir(os.path.join(share, "nlsh", "__pycache__")))     # postinst compiled
        nlsh = os.path.join(root, "usr", "bin", "nlsh")
        proc = run([nlsh, "--version"], env=isolated_env())
        self.assertEqual(proc.stdout.strip(), f"nlsh {self.version}", proc.stderr)
        ai = os.path.join(root, "usr", "bin", "ai")
        self.assertEqual(os.readlink(ai), "../share/nlsh/bin/nlsh")
        proc = run([ai, "--version"], env=isolated_env(NLSH_PACKAGE_ONLY="1"))
        self.assertEqual(proc.stdout.strip(), f"nlsh {self.version}", proc.stderr)

        home = tempfile.mkdtemp(prefix="home-", dir=self.tmp)
        with open(os.path.join(home, ".bashrc"), "w") as fh:
            fh.write("# user\n")
        with StubServer([{"match": "", "reply": {"ok": True}}]) as stub:
            env = isolated_env(NLSH_ENDPOINT=stub.url, HOME=home)
            proc = run([nlsh, "doctor"], env=env)
            self.assertIn(f"Kurulum: sistem paketi ({share})", proc.stdout, proc.stdout + proc.stderr)
            self.assertIn("Model mevcut: stub-model", proc.stdout)
            # First login in a session without GNOME/D-Bus/systemd: the shell block is still
            # added, the rest is skipped quietly, and the login is never failed.
            bare = dict(env, PATH=self.fake_tools() + os.pathsep + "/usr/bin:/bin", NLSH_DEB_LOG=log)
            for key in ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR"):
                bare.pop(key, None)
            proc = run([nlsh, "setup", "--first-login"], env=bare)
            self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(os.path.join(home, ".bashrc")) as fh:
            text = fh.read()
        self.assertIn(f". {share}/shell/nlsh.bash", text)
        probe = run(["bash", "-ic", 'declare -F __nlsh_precmd >/dev/null && echo "LOADED $__nlsh_helper"'],
                    env=dict(isolated_env(HOME=home, TERM="dumb")), stdin=subprocess.DEVNULL,
                    start_new_session=True)   # no controlling tty: bash -i cannot stop us (SIGTTIN)
        self.assertIn(f"LOADED {share}/shell/../bin/nlsh", probe.stdout, probe.stderr)
        proc = run([nlsh, "setup", "--undo"], env=isolated_env(HOME=home, PATH="/usr/bin:/bin"))
        self.assertEqual(proc.returncode, 0, proc.stderr)
        with open(os.path.join(home, ".bashrc")) as fh:
            self.assertEqual(fh.read(), "# user\n")

        # A per-user install (install.sh) in that HOME wins for every entry point but `setup`.
        dev = os.path.join(home, ".local", "share", "nlsh", "bin")
        os.makedirs(dev)
        with open(os.path.join(dev, "nlsh"), "w") as fh:
            fh.write('#!/bin/sh\necho "DEV $*"\n')
        os.chmod(os.path.join(dev, "nlsh"), 0o755)
        e = isolated_env(HOME=home)
        e.pop("XDG_DATA_HOME", None)
        self.assertEqual(run([nlsh, "--version"], env=e).stdout.strip(), "DEV --version")
        self.assertEqual(run([nlsh, "--version"], env=dict(e, NLSH_PACKAGE_ONLY="1")).stdout.strip(),
                         f"nlsh {self.version}")
        proc = run([nlsh, "setup", "--undo"], env=dict(e, PATH="/usr/bin:/bin"))
        self.assertNotIn("DEV", proc.stdout)
        self.assertIn("nlsh setup", proc.stderr)
        shutil.rmtree(os.path.join(home, ".local", "share", "nlsh"))

        self.dpkg(root, "-r", "nlsh", env=dpkg_env)
        left = sorted(os.path.relpath(os.path.join(d, f), root)
                      for d, _, files in os.walk(root) for f in files
                      if not os.path.relpath(d, root).startswith("var") and f != "dpkg.log")
        self.assertEqual(left, ["etc/nlsh/config.toml", "etc/xdg/autostart/nlsh-first-login.desktop"])
        self.assertFalse(os.path.exists(share))                 # no stray __pycache__ kept it alive
        self.assertFalse(os.path.lexists(nlsh))
        self.assertFalse(os.path.lexists(ai))
        self.dpkg(root, "-P", "nlsh", env=dpkg_env)
        if os.path.exists(log):    # (systemctl lines come from first-login above)
            with open(log) as fh:
                self.assertFalse([line for line in fh if line.startswith("deb-systemd")])
        self.assertFalse(os.path.exists(os.path.join(root, "etc", "nlsh")))
        self.assertFalse(os.path.exists(os.path.join(root, "etc", "xdg", "autostart", "nlsh-first-login.desktop")))
        self.assertFalse(os.path.exists(os.path.join(root, "usr", "bin", "nlsh")))

    # -- the maintainer scripts on their own, every tool faked ------------------------------
    def test_maintainer_scripts_call_the_debian_helpers(self):
        ctrl = self.control_dir()
        stubs = self.fake_tools()
        for tool in ("py3compile", "py3clean"):
            with open(os.path.join(stubs, tool), "w") as fh:
                fh.write(RECORDER)
            os.chmod(os.path.join(stubs, tool), 0o755)
        log = os.path.join(self.tmp, "scripts.log")
        env = {"PATH": stubs + os.pathsep + "/usr/bin:/bin", "NLSH_DEB_LOG": log}

        def script(name, *args):
            if os.path.exists(log):
                os.remove(log)
            proc = run(["sh", os.path.join(ctrl, name), *args], env=env)
            self.assertEqual(proc.returncode, 0, proc.stderr)
            with open(log) as fh:
                return [line.split("|")[0] for line in fh.read().splitlines()]

        systemd_running = os.path.isdir("/run/systemd/system")
        calls = script("postinst", "configure", "")
        self.assertEqual(calls[:4], ["py3compile -p nlsh /usr/share/nlsh",
                                     "deb-systemd-helper --user unmask nlshd.socket",
                                     "deb-systemd-helper --quiet --user was-enabled nlshd.socket",
                                     "deb-systemd-helper --user enable nlshd.socket"])
        if systemd_running:
            self.assertEqual(calls[4:], ["deb-systemd-invoke --user daemon-reload",
                                         "deb-systemd-invoke --user start nlshd.socket"])
            upgrade = script("postinst", "configure", "0.2.0")
            self.assertEqual(upgrade[-1], "deb-systemd-invoke --user restart nlshd.service")
        calls = script("prerm", "remove")
        self.assertEqual(calls[-1], "py3clean -p nlsh")
        if systemd_running:
            self.assertEqual(calls[0], "deb-systemd-invoke --user stop nlshd.socket nlshd.service")
        if os.path.exists("/usr/bin/deb-systemd-helper"):
            self.assertEqual(script("postrm", "purge"), ["deb-systemd-helper --user purge nlshd.socket"])

    def test_real_deb_systemd_helper_enables_the_socket_for_all_users(self):
        """What postinst asks deb-systemd-helper for, done by the real helper inside a
        throw-away root (DPKG_ROOT): the global wants link, and purge removes it."""
        helper = shutil.which("deb-systemd-helper")
        if not helper:
            self.skipTest("deb-systemd-helper yok")
        root = tempfile.mkdtemp(prefix="dsh-", dir=self.tmp)
        subprocess.run(["dpkg-deb", "-x", self.deb, root], check=True)
        # As dpkg would call it from postinst (the helper refuses to run otherwise).
        env = dict(os.environ, DPKG_ROOT=root, DPKG_MAINTSCRIPT_PACKAGE="nlsh", DPKG_MAINTSCRIPT_NAME="postinst")
        self.assertEqual(run([helper, "--quiet", "--user", "was-enabled", "nlshd.socket"], env=env).returncode, 0)
        proc = run([helper, "--user", "enable", "nlshd.socket"], env=env)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        link = os.path.join(root, "etc", "systemd", "user", "sockets.target.wants", "nlshd.socket")
        self.assertEqual(os.readlink(link), "/usr/lib/systemd/user/nlshd.socket")
        self.assertEqual(run([helper, "--user", "is-enabled", "nlshd.socket"], env=env).returncode, 0)
        run([helper, "--user", "purge", "nlshd.socket"], env=env)
        self.assertFalse(os.path.lexists(link))
        self.assertFalse(os.path.exists(os.path.join(root, "var", "lib", "systemd",
                                                     "deb-systemd-user-helper-enabled", "nlshd.socket.dsh-also")))


if __name__ == "__main__":
    unittest.main()
