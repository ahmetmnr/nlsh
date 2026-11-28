"""install.sh against a throw-away HOME (never the real one). A fake `systemctl`
comes first on PATH, so the real systemd user manager is never touched."""

import os
import shutil
import subprocess
import tempfile
import unittest

from tests.helpers import ROOT

INSTALL = os.path.join(ROOT, "install.sh")

FAKE_SYSTEMCTL = """#!/bin/sh
printf '%s\\n' "$*" >> "$FAKE_SYSTEMCTL_LOG"
case "$*" in
    *show-environment*) exit "${FAKE_SYSTEMD_SESSION_RC:-1}" ;;
esac
exit 0
"""


@unittest.skipUnless(os.name == "posix" and shutil.which("bash"), "bash gerekli")
class InstallTest(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="nlsh-home-")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.bashrc = os.path.join(self.home, ".bashrc")
        with open(self.bashrc, "w") as fh:
            fh.write("# user content\nalias ll='ls -l'")  # no trailing newline on purpose
        self.fakebin = tempfile.mkdtemp(prefix="nlsh-fakebin-")
        self.addCleanup(shutil.rmtree, self.fakebin, True)
        with open(os.path.join(self.fakebin, "systemctl"), "w") as fh:
            fh.write(FAKE_SYSTEMCTL)
        os.chmod(os.path.join(self.fakebin, "systemctl"), 0o755)
        self.systemctl_log = os.path.join(self.fakebin, "calls.log")
        self.session_rc = 1          # default: no systemd user session

    def systemctl_calls(self):
        try:
            with open(self.systemctl_log) as fh:
                return [line.strip() for line in fh if "show-environment" not in line]
        except OSError:
            return []

    def run_install(self, *args, package_root=None, extra_path=None):
        path = os.pathsep.join(([extra_path] if extra_path else []) + [self.fakebin, os.environ["PATH"]])
        env = {"HOME": self.home, "PATH": path, "LANG": "C.UTF-8",
               "FAKE_SYSTEMCTL_LOG": self.systemctl_log, "FAKE_SYSTEMD_SESSION_RC": str(self.session_rc),
               "NLSH_PACKAGE_ROOT": package_root or os.path.join(self.home, "no-package")}
        proc = subprocess.run(["bash", INSTALL, *args], env=env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)
        return proc.stdout

    def read_bashrc(self):
        with open(self.bashrc) as fh:
            return fh.read()

    def test_install_is_idempotent_and_uninstall_restores(self):
        self.run_install()
        self.run_install()
        dest = os.path.join(self.home, ".local", "share", "nlsh")
        link = os.path.join(self.home, ".local", "bin", "nlsh")
        self.assertTrue(os.path.isfile(os.path.join(dest, "shell", "nlsh.bash")))
        self.assertTrue(os.path.islink(link))
        self.assertTrue(os.path.isfile(os.path.join(self.home, ".config", "nlsh", "config.toml")))
        self.assertFalse([d for d, _, _ in os.walk(dest) if d.endswith("__pycache__")])
        text = self.read_bashrc()
        self.assertEqual(text.count("# >>> nlsh >>>"), 1)
        self.assertIn('. "$HOME/.local/share/nlsh/shell/nlsh.bash"', text)
        self.assertTrue(text.startswith("# user content\nalias ll='ls -l'\n# >>> nlsh >>>"))

        # The installed command works through the symlink.
        proc = subprocess.run([link, "--version"], capture_output=True, text=True,
                              env={"HOME": self.home, "PATH": os.environ["PATH"]})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(proc.stdout.startswith("nlsh "))

        # An interactive bash with the new ~/.bashrc loads the integration.
        proc = subprocess.run(
            ["bash", "-ic", "declare -F __nlsh_precmd >/dev/null && echo LOADED"],
            capture_output=True, text=True, stdin=subprocess.DEVNULL,
            start_new_session=True,   # no controlling tty: bash -i cannot stop the test runner
            env={"HOME": self.home, "PATH": os.environ["PATH"], "TERM": "dumb",
                 "NLSH_ENDPOINT": "http://127.0.0.1:9/v1"})
        self.assertIn("LOADED", proc.stdout, proc.stderr)

        # User edits to the config survive a reinstall.
        cfg = os.path.join(self.home, ".config", "nlsh", "config.toml")
        with open(cfg, "a") as fh:
            fh.write("\n# kullanıcı notu\n")
        self.run_install()
        with open(cfg) as fh:
            self.assertIn("kullanıcı notu", fh.read())

        self.run_install("--uninstall")
        self.assertFalse(os.path.exists(dest))
        self.assertFalse(os.path.lexists(link))
        self.assertEqual(self.read_bashrc(), "# user content\nalias ll='ls -l'\n")
        self.assertTrue(os.path.exists(cfg))  # kept without --purge
        self.run_install("--uninstall", "--purge")
        self.assertFalse(os.path.exists(cfg))

    def test_no_bashrc(self):
        before = self.read_bashrc()
        self.run_install("--no-bashrc")
        self.assertEqual(self.read_bashrc(), before)

    def test_user_units_installed_enabled_and_removed(self):
        self.session_rc = 0
        out = self.run_install()
        units = os.path.join(self.home, ".local", "share", "systemd", "user")
        dest = os.path.join(self.home, ".local", "share", "nlsh")
        with open(os.path.join(units, "nlshd.service")) as fh:
            service = fh.read()
        self.assertIn(f'ExecStart="{dest}/bin/nlsh" daemon', service)
        self.assertNotIn("@NLSH_BIN@", service)
        with open(os.path.join(units, "nlshd.socket")) as fh:
            socket_unit = fh.read()
        self.assertIn("ListenStream=%t/nlsh/nlshd.sock", socket_unit)
        self.assertIn("SocketMode=0600", socket_unit)
        self.assertEqual(self.systemctl_calls(), ["--user daemon-reload", "--user enable --now nlshd.socket",
                                                  "--user try-restart nlshd.service"])
        self.assertIn("nlshd user service enabled", out)
        desktop = os.path.join(self.home, ".local", "share", "applications", "nlsh.Launcher.desktop")
        with open(desktop) as fh:
            self.assertIn(f'Exec="{dest}/bin/nlsh" window', fh.read())
        open(self.systemctl_log, "w").close()
        out = self.run_install("--uninstall")
        self.assertEqual(self.systemctl_calls(), ["--user disable --now nlshd.socket nlshd.service",
                                                  "--user daemon-reload"])
        self.assertFalse(os.path.exists(os.path.join(units, "nlshd.service")))
        self.assertFalse(os.path.exists(desktop))

    def test_with_the_system_package_installed_the_user_install_wins(self):
        pkg = os.path.join(self.home, "fake-usr-share-nlsh")
        os.makedirs(os.path.join(pkg, "nlsh"))
        open(os.path.join(pkg, "nlsh", "__init__.py"), "w").close()
        with open(self.bashrc, "a") as fh:      # the package's first-login block, already there
            fh.write("\n# >>> nlsh (paket) >>>\n. /usr/share/nlsh/shell/nlsh.bash\n# <<< nlsh (paket) <<<\n")
        self.session_rc = 0
        out = self.run_install(package_root=pkg)
        self.assertIn("the system package (nlsh .deb) is installed too", out)
        text = self.read_bashrc()
        self.assertEqual(text.count("# >>> nlsh >>>"), 1)          # install.sh adds its own block
        self.assertEqual(text.count("# >>> nlsh (paket) >>>"), 1)  # and leaves the package's alone
        open(self.systemctl_log, "w").close()
        out = self.run_install("--uninstall", package_root=pkg)
        self.assertIn("--user start nlshd.socket", self.systemctl_calls())   # the package's socket takes over
        self.assertIn("the package block in ~/.bashrc is now active", out)
        self.assertIn("# >>> nlsh (paket) >>>", self.read_bashrc())

    def test_no_systemd_session_is_skipped_gracefully(self):
        out = self.run_install()
        self.assertIn("No systemd user session", out)
        self.assertEqual(self.systemctl_calls(), [])
        self.assertFalse(os.path.exists(os.path.join(self.home, ".local", "share", "systemd")))
        self.session_rc = 0
        self.run_install("--no-systemd", "--no-desktop")
        self.assertEqual(self.systemctl_calls(), [])
        self.run_install("--uninstall")

    # -- the short command `ai` ------------------------------------------------------------
    def ai_link(self):
        return os.path.join(self.home, ".local", "bin", "ai")

    def fake_ai(self, directory):
        """Someone else's `ai` program in `directory`."""
        os.makedirs(directory, exist_ok=True)
        path = os.path.join(directory, "ai")
        with open(path, "w") as fh:
            fh.write("#!/bin/sh\necho 'another ai'\n")
        os.chmod(path, 0o755)
        return path

    def test_ai_short_command_is_linked_and_removed(self):
        real = shutil.which("ai")
        if real:
            with open(real, "rb") as fh:
                lines = fh.read(4096).split(b"\n")
            if not (len(lines) > 1 and lines[1].startswith(b"# nlsh launcher")):
                self.skipTest(f"this machine has another `ai` on PATH: {real}")
        out = self.run_install()
        dest = os.path.join(self.home, ".local", "share", "nlsh")
        link = self.ai_link()
        self.assertTrue(os.path.islink(link))
        self.assertEqual(os.readlink(link), os.path.join(dest, "bin", "nlsh"))
        self.assertIn(f"Short command: {link}", out)
        proc = subprocess.run([link, "--version"], capture_output=True, text=True,
                              env={"HOME": self.home, "PATH": os.environ["PATH"]})
        self.assertEqual(proc.returncode, 0, proc.stderr)
        self.assertTrue(proc.stdout.startswith("nlsh "), proc.stdout)
        # Reinstall, with ~/.local/bin itself on PATH: our own link is no conflict.
        out = self.run_install(extra_path=os.path.dirname(link))
        self.assertTrue(os.path.islink(link))
        self.assertNotIn("another program", out)
        self.run_install("--uninstall")
        self.assertFalse(os.path.lexists(link))

    def test_ai_is_not_added_when_another_ai_is_on_path(self):
        other_dir = os.path.join(self.home, "other-bin")
        other = self.fake_ai(other_dir)
        out = self.run_install(extra_path=other_dir)
        self.assertFalse(os.path.lexists(self.ai_link()))
        notes = [line for line in out.splitlines() if "'ai'" in line]
        self.assertEqual(len(notes), 1, out)
        self.assertIn(other, notes[0])
        self.assertIn("was not added", notes[0])
        self.assertTrue(os.path.islink(os.path.join(self.home, ".local", "bin", "nlsh")))   # nlsh itself is there
        # An earlier install made the link; the other `ai` came later: the stale link goes.
        out = self.run_install()
        self.assertTrue(os.path.islink(self.ai_link()))
        out = self.run_install(extra_path=other_dir)
        self.assertFalse(os.path.lexists(self.ai_link()))
        with open(other) as fh:
            self.assertIn("another ai", fh.read())                # untouched

    def test_foreign_ai_in_local_bin_is_left_alone(self):
        foreign = self.fake_ai(os.path.join(self.home, ".local", "bin"))
        out = self.run_install()                    # ~/.local/bin is not even on PATH here
        self.assertFalse(os.path.islink(foreign))
        with open(foreign) as fh:
            self.assertEqual(fh.read(), "#!/bin/sh\necho 'another ai'\n")
        self.assertIn(f"note: {foreign} already exists", out)
        self.run_install("--uninstall")
        self.assertTrue(os.path.isfile(foreign))     # not ours: uninstall keeps it too
        # A symlink that is not ours (here: dangling) is not replaced either.
        os.remove(foreign)
        os.symlink("/nonexistent/ai", foreign)
        self.run_install()
        self.assertEqual(os.readlink(foreign), "/nonexistent/ai")
        self.run_install("--uninstall")
        self.assertEqual(os.readlink(foreign), "/nonexistent/ai")

    def test_packaged_ai_does_not_count_as_a_conflict(self):
        """The .deb's /usr/bin/ai is a symlink to an nlsh launcher (bin/nlsh)."""
        pkg_bin = os.path.join(self.home, "fake-usr", "bin")
        launcher = os.path.join(self.home, "fake-usr", "share", "nlsh", "bin", "nlsh")
        os.makedirs(pkg_bin)
        os.makedirs(os.path.dirname(launcher))
        shutil.copy(os.path.join(ROOT, "bin", "nlsh"), launcher)
        os.chmod(launcher, 0o755)
        os.symlink("../share/nlsh/bin/nlsh", os.path.join(pkg_bin, "ai"))
        out = self.run_install(extra_path=pkg_bin)
        self.assertTrue(os.path.islink(self.ai_link()), out)
        self.assertNotIn("another program", out)


if __name__ == "__main__":
    unittest.main()
