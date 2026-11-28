"""`nlsh shortcut`: a GNOME custom keybinding appended without clobbering others.

Unit tests use a fake gsettings. The integration test runs the real `gsettings`
binary against a private copy of the media-keys schema (same keys and types as
gnome-settings-daemon 46) with the keyfile backend in a throw-away HOME, so the
user's real settings (dconf) are never touched."""

import os
import shutil
import subprocess
import sys
import tempfile
import unittest

from nlsh import i18n
from nlsh.shortcut import (ENTRY_SCHEMA, LIST_KEY, NLSH_PATH, SCHEMA, Shortcuts, ShortcutError, format_strv,
                           gvariant_string, human_binding, is_warning, parse_strv)
from tests.helpers import BIN, isolated_env

OTHER = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/custom0/"


class FakeGsettings:
    def __init__(self, has_schema=True):
        self.has_schema = has_schema
        self.values = {(SCHEMA, LIST_KEY): "@as []"}
        self.log = []

    def __call__(self, args):
        self.log.append(list(args))
        verb = args[0]
        if verb == "list-keys":
            return (0, LIST_KEY + "\n", "") if self.has_schema else (1, "", "No such schema\n")
        if verb == "get":
            return 0, self.values.get((args[1], args[2]), "''") + "\n", ""
        if verb == "set":
            self.values[(args[1], args[2])] = args[3]
            return 0, "", ""
        if verb == "reset":
            self.values.pop((args[1], args[2]), None)
            return 0, "", ""
        return 1, "", "unknown"


class ShortcutUnitTest(unittest.TestCase):
    def test_strv_round_trip(self):
        for items in ([], [OTHER], [OTHER, NLSH_PATH], ["a'b", "c\\d"]):
            self.assertEqual(parse_strv(format_strv(items)), items)
        self.assertEqual(parse_strv("@as []"), [])
        self.assertEqual(parse_strv("['/a/', '/b/']"), ["/a/", "/b/"])
        self.assertEqual(gvariant_string("it's"), "'it\\'s'")
        with self.assertRaises(ShortcutError):
            parse_strv("garbage")

    def test_install_appends_and_is_idempotent(self):
        g = FakeGsettings()
        g.values[(SCHEMA, LIST_KEY)] = format_strv([OTHER])
        g.values[(f"{ENTRY_SCHEMA}:{OTHER}", "binding")] = "'<Super>t'"
        g.values[(f"{ENTRY_SCHEMA}:{OTHER}", "name")] = "'Terminal'"
        sc = Shortcuts(run=g)
        notes = sc.install("/opt/nlsh/bin/nlsh window", "<Control><Alt>space")
        self.assertIn("Kısayol eklendi", notes[-1])
        self.assertEqual(parse_strv(g.values[(SCHEMA, LIST_KEY)]), [OTHER, NLSH_PATH])
        self.assertEqual(g.values[(f"{ENTRY_SCHEMA}:{NLSH_PATH}", "command")], "'/opt/nlsh/bin/nlsh window'")
        self.assertEqual(g.values[(f"{ENTRY_SCHEMA}:{NLSH_PATH}", "binding")], "'<Control><Alt>space'")
        # The entry is written before it is published in the list.
        sets = [a for a in g.log if a[0] == "set"]
        self.assertEqual(sets[-1][1:3], [SCHEMA, LIST_KEY])
        notes = sc.install("/opt/nlsh/bin/nlsh window", "<Super>n")
        self.assertIn("güncellendi", notes[-1])
        self.assertEqual(parse_strv(g.values[(SCHEMA, LIST_KEY)]), [OTHER, NLSH_PATH])
        self.assertEqual(sc.status()["binding"], "<Super>n")

    def test_conflict_warning_and_bad_binding(self):
        g = FakeGsettings()
        g.values[(SCHEMA, LIST_KEY)] = format_strv([OTHER])
        g.values[(f"{ENTRY_SCHEMA}:{OTHER}", "binding")] = "'<Control><Alt>space'"
        g.values[(f"{ENTRY_SCHEMA}:{OTHER}", "name")] = "'Başka'"
        notes = Shortcuts(run=g).install("nlsh window", "<Control><Alt>space")
        self.assertTrue(notes[0].startswith("Uyarı"), notes)
        self.assertTrue(is_warning(notes[0]))
        self.assertFalse(is_warning(notes[1]))
        for bad in ("", "Ctrl+Alt+Space", "<Control><Alt>", "<Control>space; rm"):
            with self.assertRaises(ShortcutError):
                Shortcuts(run=FakeGsettings()).install("x", bad)

    def test_messages_in_english(self):
        g = FakeGsettings()
        g.values[(SCHEMA, LIST_KEY)] = format_strv([OTHER])
        g.values[(f"{ENTRY_SCHEMA}:{OTHER}", "binding")] = "'<Control><Alt>space'"
        g.values[(f"{ENTRY_SCHEMA}:{OTHER}", "name")] = "'Other'"
        with i18n.use("en"):
            notes = Shortcuts(run=g).install("nlsh window", "<Control><Alt>space")
            self.assertEqual(notes, ["Warning: <Control><Alt>space is already used by the 'Other' shortcut; "
                                     "GNOME runs only one of them.",
                                     "Shortcut added: <Control><Alt>space -> nlsh window"])
            self.assertTrue(is_warning(notes[0]))
            self.assertFalse(is_warning(notes[1]))
            self.assertEqual(Shortcuts(run=g).remove(), ["nlsh shortcut removed (other shortcuts were left alone)."])
            with self.assertRaises(ShortcutError) as ctx:
                Shortcuts(run=FakeGsettings(has_schema=False)).install("x", "<Super>n")
            self.assertIn("GNOME shortcut schema not found", str(ctx.exception))
            self.assertEqual(human_binding("<Control><Alt>space"), "Ctrl+Alt+Space")
            self.assertEqual(human_binding("<Super>n"), "Super+N")
        with i18n.use("tr"):
            self.assertEqual(human_binding("<Control><Alt>space"), "Ctrl+Alt+Boşluk")

    def test_gsettings_failure_names_the_step(self):
        def failing(args):
            if args[0] == "set":
                return 1, "", "GLib-GIO-Message: no backend\nError: permission denied\n"
            return FakeGsettings()(args)
        with i18n.use("en"):
            with self.assertRaises(ShortcutError) as ctx:
                Shortcuts(run=failing).install("x", "<Super>n")
        self.assertEqual(str(ctx.exception), "Writing the shortcut name failed: Error: permission denied")
        with i18n.use("tr"):
            with self.assertRaises(ShortcutError) as ctx:
                Shortcuts(run=lambda a: (0, "@as []\n", "") if a[0] != "set" else (4, "", "")).install(
                    "x", "<Super>n")
        self.assertEqual(str(ctx.exception), "Kısayol adı yazılması başarısız: çıkış kodu 4")

    def test_remove_keeps_others(self):
        g = FakeGsettings()
        g.values[(SCHEMA, LIST_KEY)] = format_strv([OTHER, NLSH_PATH])
        sc = Shortcuts(run=g)
        self.assertIn("kaldırıldı", sc.remove()[0])
        self.assertEqual(parse_strv(g.values[(SCHEMA, LIST_KEY)]), [OTHER])
        self.assertIn("zaten yok", sc.remove()[0])
        self.assertIsNone(sc.status())

    def test_no_gnome_schema(self):
        with self.assertRaises(ShortcutError) as ctx:
            Shortcuts(run=FakeGsettings(has_schema=False)).install("x", "<Super>n")
        self.assertIn("GNOME kısayol şeması bulunamadı", str(ctx.exception))


SCHEMA_XML = """<?xml version="1.0" encoding="UTF-8"?>
<schemalist>
  <schema id="org.gnome.settings-daemon.plugins.media-keys" path="/org/gnome/settings-daemon/plugins/media-keys/">
    <key name="custom-keybindings" type="as"><default>[]</default></key>
  </schema>
  <schema id="org.gnome.settings-daemon.plugins.media-keys.custom-keybinding">
    <key name="name" type="s"><default>''</default></key>
    <key name="binding" type="s"><default>''</default></key>
    <key name="command" type="s"><default>''</default></key>
  </schema>
</schemalist>
"""


def _compile_schemas():
    for cand in (shutil.which("glib-compile-schemas"),
                 "/usr/lib/x86_64-linux-gnu/glib-2.0/glib-compile-schemas",
                 "/usr/lib/aarch64-linux-gnu/glib-2.0/glib-compile-schemas"):
        if cand and os.path.exists(cand):
            return cand
    return None


COMPILER = _compile_schemas()


@unittest.skipUnless(os.name == "posix" and shutil.which("gsettings") and COMPILER, "gsettings yok")
class RealGsettingsTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nlsh-gs-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        schemas = os.path.join(self.tmp, "schemas")
        os.makedirs(schemas)
        with open(os.path.join(schemas, "org.gnome.settings-daemon.plugins.media-keys.gschema.xml"), "w") as fh:
            fh.write(SCHEMA_XML)
        subprocess.run([COMPILER, schemas], check=True)
        home = os.path.join(self.tmp, "home")
        os.makedirs(home)
        self.env = isolated_env(HOME=home, XDG_CONFIG_HOME=os.path.join(home, ".config"),
                                GSETTINGS_BACKEND="keyfile", GSETTINGS_SCHEMA_DIR=schemas)
        for key in ("DBUS_SESSION_BUS_ADDRESS", "XDG_RUNTIME_DIR"):
            self.env.pop(key, None)
        self.keyfile = os.path.join(home, ".config", "glib-2.0", "settings", "keyfile")

    def gs(self, *args):
        proc = subprocess.run(["gsettings", *args], env=self.env, capture_output=True, text=True)
        self.assertEqual(proc.returncode, 0, proc.stderr)
        return proc.stdout.strip()

    def nlsh(self, *args):
        proc = subprocess.run([sys.executable, BIN, "shortcut", *args], env=self.env, capture_output=True,
                              text=True, encoding="utf-8")
        return proc.returncode, proc.stderr

    def test_install_and_remove_with_real_gsettings(self):
        # Someone else's shortcut, made the way GNOME Settings makes them.
        self.gs("set", f"{ENTRY_SCHEMA}:{OTHER}", "name", "'Terminal'")
        self.gs("set", f"{ENTRY_SCHEMA}:{OTHER}", "command", "'gnome-terminal'")
        self.gs("set", f"{ENTRY_SCHEMA}:{OTHER}", "binding", "'<Super>t'")
        self.gs("set", SCHEMA, LIST_KEY, f"['{OTHER}']")
        rc, err = self.nlsh("install")
        self.assertEqual(rc, 0, err)
        self.assertEqual(parse_strv(self.gs("get", SCHEMA, LIST_KEY)), [OTHER, NLSH_PATH])
        self.assertEqual(self.gs("get", f"{ENTRY_SCHEMA}:{NLSH_PATH}", "binding"), "'<Control><Alt>space'")
        command = self.gs("get", f"{ENTRY_SCHEMA}:{NLSH_PATH}", "command")
        self.assertTrue(command.endswith(" window'"), command)
        self.assertEqual(self.gs("get", f"{ENTRY_SCHEMA}:{OTHER}", "binding"), "'<Super>t'")
        self.assertTrue(os.path.isfile(self.keyfile))       # really the keyfile backend
        rc, err = self.nlsh("install", "--binding", "<Super>space")
        self.assertEqual(rc, 0, err)
        self.assertEqual(parse_strv(self.gs("get", SCHEMA, LIST_KEY)), [OTHER, NLSH_PATH])
        rc, err = self.nlsh("status")
        self.assertIn("<Super>space", err)
        rc, err = self.nlsh("remove")
        self.assertEqual(rc, 0, err)
        self.assertEqual(parse_strv(self.gs("get", SCHEMA, LIST_KEY)), [OTHER])
        self.assertEqual(self.gs("get", f"{ENTRY_SCHEMA}:{NLSH_PATH}", "binding"), "''")
        self.assertEqual(self.gs("get", f"{ENTRY_SCHEMA}:{OTHER}", "command"), "'gnome-terminal'")


if __name__ == "__main__":
    unittest.main()
