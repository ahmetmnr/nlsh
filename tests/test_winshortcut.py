"""`nlsh shortcut` on Windows (nlsh/winshortcut.py): the key syntax on any OS; the Start-menu .lnk
(ctypes COM) only on Windows, and only in a temporary folder (NLSH_START_MENU_DIR) - never in the real
Start menu, so Explorer never registers a key from these tests."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from nlsh import i18n, winshortcut
from nlsh.shortcut import ShortcutError
from tests.helpers import BIN, ROOT, isolated_env

WINDOWS = sys.platform == "win32"


class KeyTest(unittest.TestCase):
    def test_both_syntaxes(self):
        for text in ("<Control><Alt>space", "<Primary><Alt>space", "Ctrl+Alt+Space", "ctrl + alt + space",
                     "Alt+Ctrl+Spacebar"):
            self.assertEqual(winshortcut.parse_binding(text), 0x0620, text)
        self.assertEqual(winshortcut.parse_binding("Ctrl+Alt+N"), 0x064E)
        self.assertEqual(winshortcut.parse_binding("<Control><Shift>n"), 0x034E)
        self.assertEqual(winshortcut.parse_binding("Ctrl+Alt+F12"), 0x067B)
        self.assertEqual(winshortcut.parse_binding("Alt+7"), 0x0437)

    def test_bad_keys(self):
        for bad in ("", "space", "Shift+A", "Ctrl+Alt+", "Ctrl+Alt+Space; rm", "Ctrl+Hyperspace", "<Control>",
                    "Ctrl+Alt+F25"):
            with self.assertRaises(ShortcutError, msg=bad):
                winshortcut.parse_binding(bad)
        with i18n.use("en"):
            with self.assertRaises(ShortcutError) as ctx:
                winshortcut.parse_binding("<Super>n")
        self.assertIn("cannot use the Windows key", str(ctx.exception))

    def test_names_and_register_flags(self):
        with i18n.use("en"):
            self.assertEqual(winshortcut.human(0x0620), "Ctrl+Alt+Space")
            self.assertEqual(winshortcut.human(0x077B), "Ctrl+Alt+Shift+F12")
        with i18n.use("tr"):
            self.assertEqual(winshortcut.human(0x0620), "Ctrl+Alt+Boşluk")
        mods, vk = winshortcut.register_flags(0x0620)
        self.assertEqual((mods, vk), (winshortcut.MOD_NOREPEAT | winshortcut.MOD_CONTROL | winshortcut.MOD_ALT, 0x20))

    def test_ours(self):
        self.assertTrue(winshortcut.is_ours({"arguments": '-X utf8 "C:\\Program Files\\nlsh\\app\\bin\\nlsh" window'}))
        self.assertTrue(winshortcut.is_ours({"arguments": "-X utf8 C:\\x\\bin\\nlsh window"}))
        self.assertFalse(winshortcut.is_ours({"arguments": "-m something"}))
        self.assertFalse(winshortcut.is_ours(None))

    def test_where(self):
        self.assertEqual(winshortcut.start_menu_dir({"NLSH_START_MENU_DIR": "X"}), "X")
        self.assertEqual(winshortcut.link_path({"APPDATA": "R"}),
                         os.path.join("R", "Microsoft", "Windows", "Start Menu", "Programs", "nlsh.lnk"))
        program, args, workdir = winshortcut.target(root=ROOT, executable=sys.executable,
                                                    environ={"USERPROFILE": "H"})
        self.assertTrue(args.startswith("-X utf8 "))
        self.assertTrue(args.endswith(" window"))
        self.assertIn(os.path.join(ROOT, "bin", "nlsh"), args)
        self.assertEqual(workdir, "H")          # not the program folder: an open window never blocks an upgrade


@unittest.skipUnless(WINDOWS, "the .lnk file is written through the Windows shell's COM objects")
class LinkTest(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="nlsh-startmenu-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.env = dict(os.environ, NLSH_START_MENU_DIR=self.dir)

    def test_install_read_back_update_remove(self):
        with i18n.use("en"):
            notes = winshortcut.install(None, self.env, probe=lambda word: True)
            self.assertTrue(notes[0].startswith("Shortcut added: Ctrl+Alt+Space -> "), notes)
            info = winshortcut.status(self.env)
            self.assertEqual(info["hotkey"], 0x0620)
            self.assertTrue(info["program"].lower().endswith("pythonw.exe"))
            self.assertTrue(os.path.isfile(info["program"]))
            self.assertIn(os.path.join(ROOT, "bin", "nlsh"), info["arguments"])
            self.assertIn("Ctrl+Alt+Space", info["description"])
            notes = winshortcut.install("Ctrl+Alt+N", self.env, probe=lambda word: False)
            self.assertTrue(winshortcut.is_warning(notes[0]), notes)          # someone else has that key
            self.assertTrue(notes[1].startswith("Shortcut updated: Ctrl+Alt+N"))
            self.assertEqual(winshortcut.status(self.env)["hotkey"], 0x064E)
            self.assertEqual(os.listdir(self.dir), ["nlsh.lnk"])
            self.assertEqual(winshortcut.remove(self.env), ["nlsh shortcut removed (other shortcuts were left alone)."])
            self.assertEqual(os.listdir(self.dir), [])
            self.assertEqual(winshortcut.remove(self.env), ["There is no nlsh shortcut (nothing to remove)."])

    def test_someone_elses_nlsh_lnk_is_left_alone(self):
        path = winshortcut.link_path(self.env)
        winshortcut.write_link(path, os.path.join(os.environ["SystemRoot"], "notepad.exe"), "", self.dir, "not ours", 0)
        with self.assertRaises(ShortcutError):
            winshortcut.install(None, self.env, probe=lambda word: True)
        self.assertIsNone(winshortcut.status(self.env))
        winshortcut.remove(self.env)
        self.assertTrue(os.path.isfile(path))
        self.assertEqual(winshortcut.read_link(path)["description"], "not ours")

    def test_the_key_probe(self):
        # Ctrl+Alt+Shift+F23: no keyboard has it, so nobody has registered it; it is released at once.
        self.assertIs(winshortcut.key_free(winshortcut.parse_binding("Ctrl+Alt+Shift+F23")), True)

    def test_the_cli(self):
        env = isolated_env(NLSH_START_MENU_DIR=self.dir, NLSH_LANG="en")

        def nlsh(*args):
            proc = subprocess.run([sys.executable, BIN, "shortcut", *args], env=env, capture_output=True, text=True,
                                  encoding="utf-8", timeout=60, stdin=subprocess.DEVNULL)
            return proc.returncode, proc.stderr
        rc, err = nlsh("status")
        self.assertEqual(rc, 0, err)
        self.assertIn("is not installed", err)
        rc, err = nlsh("install", "--binding", "Ctrl+Alt+Shift+F23")
        self.assertEqual(rc, 0, err)
        self.assertIn("Shortcut added: Ctrl+Alt+Shift+F23", err)
        rc, err = nlsh("status")
        self.assertIn("nlsh shortcut: Ctrl+Alt+Shift+F23 -> ", err)
        rc, err = nlsh("install", "--binding", "<Super>space")
        self.assertEqual(rc, 1)
        self.assertIn("Windows key", err)
        rc, err = nlsh("install", "--command", "x")
        self.assertEqual(rc, 1)
        self.assertIn("--command", err)
        rc, err = nlsh("remove")
        self.assertEqual(rc, 0, err)
        self.assertEqual(os.listdir(self.dir), [])


if __name__ == "__main__":
    unittest.main()
