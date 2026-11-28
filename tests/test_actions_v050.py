"""The 0.5.0 desktop actions (media, microphone, power mode, Settings pages, web pages
and search, emptying the trash, closing applications, keep-awake), the Text and Url
parameter types, the terminal word lists and rules, the system_info veto, and the
undo helpers of nlsh/desktop.py.

Everything goes through actions.RecordingRunner with canned answers: no gsettings,
gdbus, systemd or pkill ever runs. File operations (undo of move / copy) run on the
throw-away HOME of tests/fixture_desktop.py.
"""

import os
import shutil
import tempfile
import unittest

from nlsh import i18n
from nlsh.actions import (CONFIRM, INFO, SAFE, ActionError, RecordingRunner, SystemRunner, Text, execute_plan,
                          mentions_here, named_files, shell_words)
from nlsh.desktop import TERMINAL_RULES, SystemContext, build_registry
from tests.fixture_desktop import build
from tests.helpers import linux_only


def make_ctx(test, **kw):
    root = tempfile.mkdtemp(prefix="nlsh-v050-")
    test.addCleanup(shutil.rmtree, root, True)
    env = build(root)
    return SystemContext(environ=env, root=env["NLSH_FIXTURE_ROOT"], **kw), env


def gdbus(dest, path, method, *args):
    return ["gdbus", "call", "--session", "--dest", dest, "--object-path", path, "--method", method, *args]


IFACE = "org.gnome.desktop.interface"
LIST_NAMES = tuple(gdbus("org.freedesktop.DBus", "/org/freedesktop/DBus", "org.freedesktop.DBus.ListNames"))
FIREFOX = "org.mpris.MediaPlayer2.firefox.instance_1_42"
RHYTHMBOX = "org.mpris.MediaPlayer2.rhythmbox"
POWER = ("org.gnome.SettingsDaemon.Power", "/org/gnome/SettingsDaemon/Power")
RFKILL = ("org.gnome.SettingsDaemon.Rfkill", "/org/gnome/SettingsDaemon/Rfkill")
AWAKE_ACTIVE = ("systemctl", "--user", "is-active", "nlsh-keep-awake.service")
AWAKE_STOP = ["systemctl", "--user", "stop", "nlsh-keep-awake.service"]


def awake_start(*extra):
    return ["systemd-run", "--user", "--unit=nlsh-keep-awake.service", "--collect", "--quiet",
            "--description=nlsh: keep the computer awake", *extra, "--", "gnome-session-inhibit", "--app-id", "nlsh",
            "--reason", "nlsh: keep awake", "--inhibit", "idle:suspend", "--inhibit-only"]


def media_runner(players):
    """players: [(bus name, PlaybackStatus or None for a player that does not answer)]."""
    names = ", ".join(f"'{n}'" for n in ["org.freedesktop.DBus", ":1.42", *[p for p, _s in players],
                                          "org.gnome.Shell"])
    answers = {LIST_NAMES: (0, f"([{names}],)\n", "")}
    for name, status in players:
        answers[("gdbus", "call", "--session", "--dest", name)] = \
            (0, f"(<'{status}'>,)\n", "") if status else (1, "", "GDBus.Error: timeout")
    return RecordingRunner(answers)


class Base(unittest.TestCase):
    def setUp(self):
        self.reg = build_registry()
        self.ctx, self.env = make_ctx(self)
        self.home = self.env["HOME"]

    def steps(self, action_id, runner=None, **params):
        action, clean = self.reg.validate(action_id, params, self.ctx)
        return action.plan(clean, self.ctx, runner or RecordingRunner())

    def argv(self, action_id, runner=None, **params):
        return [s.argv for s in self.steps(action_id, runner, **params)]

    def preview(self, action_id, **params):
        action, clean = self.reg.validate(action_id, params, self.ctx)
        return action.preview(clean, self.ctx)

    def error(self, call, *args, **kw):
        with self.assertRaises(ActionError) as cm:
            call(*args, **kw)
        return str(cm.exception)


class NewActionsTest(Base):
    def test_media_control_picks_the_playing_or_paused_player(self):
        runner = media_runner([(RHYTHMBOX, "Paused"), (FIREFOX, "Playing")])

        def player(name, method):
            return [gdbus(name, "/org/mpris/MediaPlayer2", "org.mpris.MediaPlayer2.Player." + method)]
        self.assertEqual(self.argv("media_control", runner, op="pause"), player(FIREFOX, "Pause"))
        self.assertEqual(self.argv("media_control", runner, op="next"), player(FIREFOX, "Next"))
        self.assertEqual(self.argv("media_control", runner, op="previous"), player(FIREFOX, "Previous"))
        self.assertEqual(self.argv("media_control", runner, op="toggle"), player(FIREFOX, "PlayPause"))
        self.assertEqual(self.argv("media_control", runner, op="play"), player(RHYTHMBOX, "Play"))
        # Reads only: ListNames, then each player's PlaybackStatus.
        queries = [argv for kind, argv in runner.calls if kind == "query"][:3]
        self.assertEqual(queries[0], list(LIST_NAMES))
        self.assertEqual(queries[1], gdbus(RHYTHMBOX, "/org/mpris/MediaPlayer2", "org.freedesktop.DBus.Properties.Get",
                                           "org.mpris.MediaPlayer2.Player", "PlaybackStatus"))
        self.assertTrue(all(kind == "query" for kind, _a in runner.calls))
        # A player that does not answer counts as stopped, and is still used when it is the only one.
        self.assertEqual(self.argv("media_control", media_runner([(FIREFOX, None)]), op="pause"),
                         player(FIREFOX, "Pause"))
        self.assertEqual(self.argv("media_control", media_runner([(FIREFOX, None), (RHYTHMBOX, "Paused")]),
                                   op="pause"), player(RHYTHMBOX, "Pause"))
        self.refused_param("media_control", {"op": "stop"})

    def test_media_control_without_players(self):
        with i18n.use("en"):
            message = self.error(self.steps, "media_control", media_runner([]), op="pause")
            self.assertEqual(message, "No media player is running (players and browsers that play media show up "
                                      "here through MPRIS).")
            message = self.error(self.steps, "media_control", RecordingRunner({LIST_NAMES: (1, "", "no bus")}),
                                 op="play")
            self.assertEqual(message, "Cannot reach the session bus (D-Bus).")
            self.assertEqual(self.preview("media_control", op="pause"), "Playback will be paused.")
        with i18n.use("tr"):
            self.assertEqual(self.preview("media_control", op="pause"), "Çalma duraklatılacak.")

    def refused_param(self, action_id, params):
        with self.assertRaises(ActionError):
            self.reg.validate(action_id, params, self.ctx)

    def test_mic_mute(self):
        self.assertEqual(self.argv("mic_mute", mute=True), [["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "1"]])
        self.assertEqual(self.argv("mic_mute", mute=False), [["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "0"]])
        self.refused_param("mic_mute", {"mute": "true"})

    def test_power_profile(self):
        self.assertEqual(self.argv("power_profile_set", profile="power-saver"),
                         [["powerprofilesctl", "set", "power-saver"]])
        self.assertEqual(self.argv("power_profile_set", profile="performance"),
                         [["powerprofilesctl", "set", "performance"]])
        self.refused_param("power_profile_set", {"profile": "turbo"})
        with i18n.use("en"):
            message = self.error(self.steps, "power_profile_set", RecordingRunner(missing={"powerprofilesctl"}),
                                 profile="balanced")
            self.assertEqual(message, "This needs powerprofilesctl, which is not installed "
                                      "(package power-profiles-daemon).")
            self.assertEqual(self.preview("power_profile_set", profile="balanced"),
                             "The power mode will be set to balanced.")
        with i18n.use("tr"):
            self.assertEqual(self.preview("power_profile_set", profile="balanced"),
                             "Güç kipi 'dengeli' olarak ayarlanacak.")

    def test_settings_pages(self):
        for panel, args in (("wifi", ["wifi"]), ("appearance", ["background"]), ("about", ["system", "about"]),
                            ("datetime", ["system", "datetime"]), ("accessibility", ["universal-access"]),
                            ("apps", ["applications"]), ("dock", ["ubuntu"])):
            steps = self.steps("settings_open", panel=panel)
            self.assertEqual([s.argv for s in steps], [["gnome-control-center", *args]], panel)
            self.assertTrue(steps[0].launch, panel)
        self.refused_param("settings_open", {"panel": "../../bin/sh"})
        with i18n.use("en"):
            self.assertEqual(self.preview("settings_open", panel="appearance"), "Settings will open at 'Appearance'.")
        with i18n.use("tr"):
            self.assertEqual(self.preview("settings_open", panel="appearance"),
                             "Ayarlar 'Görünüm' sayfasında açılacak.")

    def url(self, value):
        return self.reg.validate("url_open", {"url": value}, self.ctx)[1]["url"]

    def test_url_open_accepts_web_addresses(self):
        for given, expect in (("github.com", "https://github.com"),
                              ("  github.com/nlsh/nlsh  ", "https://github.com/nlsh/nlsh"),
                              ("http://example.org/a?b=1#c", "http://example.org/a?b=1#c"),
                              ("HTTPS://Example.COM/x", "HTTPS://Example.COM/x"),
                              ("localhost:8080", "https://localhost:8080"),
                              ("http://localhost/status", "http://localhost/status"),
                              ("https://127.0.0.1:631/", "https://127.0.0.1:631/")):
            self.assertEqual(self.url(given), expect, given)
        steps = self.steps("url_open", url="github.com")
        self.assertEqual([s.argv for s in steps], [["gio", "open", "https://github.com"]])
        self.assertTrue(steps[0].launch)
        with i18n.use("en"):
            self.assertEqual(self.preview("url_open", url="github.com"), "https://github.com will be opened in the browser.")

    def test_url_open_refuses_everything_else(self):
        for bad in ("ftp://example.org/file", "javascript:alert(1)", "file:///etc/passwd", "data:text/html,<b>x</b>",
                    "https://user:pw@example.com", "https://user@example.com/", "https://example.com\\@evil.com",
                    "exa mple.com", "https://example.com/a b", "https://example.com/\x00", "intranet", "http://",
                    "//evil.com", "https://-bad-.com", "https://example.com:99999", "https://example.com‮/moc",
                    "", "   ", "x" * 401, 42, ["github.com"]):
            with self.assertRaises(ActionError, msg=repr(bad)):
                self.url(bad)
        with i18n.use("en"):
            self.assertEqual(self.error(self.url, "ftp://example.org/file"),
                             "Only http and https web addresses can be opened (got 'ftp://example.org/file').")
            self.assertEqual(self.error(self.url, "exa mple.com"), "Invalid web address: 'exa mple.com'.")

    def test_web_search_encodes_the_query(self):
        steps = self.steps("web_search", query="çay & kahve  tarifi")
        self.assertEqual([s.argv for s in steps],
                         [["gio", "open", "https://duckduckgo.com/?q=%C3%A7ay+%26+kahve+tarifi"]])
        self.assertTrue(steps[0].launch)
        ctx = SystemContext(environ=self.env, root=self.env["NLSH_FIXTURE_ROOT"],
                            search_url="https://www.startpage.com/do/search?q={query}&cat=web")
        action, clean = self.reg.validate("web_search", {"query": "a&b=c#d /e"}, ctx)
        self.assertEqual(action.plan(clean, ctx, RecordingRunner())[0].argv,
                         ["gio", "open", "https://www.startpage.com/do/search?q=a%26b%3Dc%23d+%2Fe&cat=web"])
        self.refused_param("web_search", {"query": "   "})
        self.refused_param("web_search", {"query": "x" * 201})
        with i18n.use("en"):
            self.assertEqual(self.preview("web_search", query="çay  tarifi"), "The web will be searched for “çay tarifi”.")
        with i18n.use("tr"):
            self.assertEqual(self.preview("web_search", query="çay tarifi"), "Web'de “çay tarifi” aranacak.")

    def test_trash_empty(self):
        self.assertEqual(self.ctx.trash_files(), ["eski-not.txt"])
        with i18n.use("en"):
            self.assertEqual(self.preview("trash_empty"), "The trash will be emptied: 1 item will be deleted permanently.")
        with i18n.use("tr"):
            self.assertEqual(self.preview("trash_empty"), "Çöp kutusu boşaltılacak: 1 öğe kalıcı olarak silinecek.")
        self.assertEqual(self.argv("trash_empty"), [["gio", "trash", "--empty"]])
        self.assertEqual(self.reg.get("trash_empty").risk, CONFIRM)
        os.remove(os.path.join(self.env["XDG_DATA_HOME"], "Trash", "files", "eski-not.txt"))
        with i18n.use("en"):
            self.assertEqual(self.error(self.preview, "trash_empty"), "The trash is already empty.")
            self.assertEqual(self.error(self.steps, "trash_empty"), "The trash is already empty.")

    @linux_only("symlinks and /proc of the GNOME backend; the Windows file and app actions are in tests/test_windows_backend.py")
    def test_app_close_only_running_applications(self):
        self.assertEqual(self.reg.get("app_close").risk, CONFIRM)
        with i18n.use("en"):
            self.assertEqual(self.preview("app_close", app="Firefox"),
                             "'Firefox Web Browser' will be closed; unsaved work in it may be lost.")
            self.assertEqual(self.error(self.preview, "app_close", app="Text Editor"),
                             "'Text Editor' does not seem to be running.")
            # rhythmbox runs in the fixture, but as another user.
            self.assertEqual(self.error(self.preview, "app_close", app="Rhythmbox"),
                             "'Rhythmbox' does not seem to be running.")
            # The kernel keeps 15 characters of a process name: gnome-calculator -> gnome-calculato.
            self.assertTrue(self.preview("app_close", app="Calculator").startswith("'Calculator' will be closed"))
        with i18n.use("tr"):
            self.assertEqual(self.preview("app_close", app="Firefox"),
                             "'Firefox Web Tarayıcısı' kapatılacak; içindeki kaydedilmemiş işler kaybolabilir.")
        uid = str(os.getuid())
        self.assertEqual(self.argv("app_close", app="Firefox"), [["pkill", "-TERM", "-u", uid, "-x", "firefox"]])
        self.assertEqual(self.argv("app_close", app="Hesap Makinesi"),
                         [["pkill", "-TERM", "-u", uid, "-x", "gnome-calculato"]])

    def test_app_close_needs_a_program_name(self):
        apps = os.path.join(self.env["XDG_DATA_DIRS"], "applications")
        with open(os.path.join(apps, "org.example.Flat.desktop"), "w", encoding="utf-8") as fh:
            fh.write("[Desktop Entry]\nType=Application\nName=Flat Thing\nExec=flatpak run org.example.Flat\n")
        with i18n.use("en"):
            self.assertEqual(self.error(self.preview, "app_close", app="Flat Thing"),
                             "Cannot tell which program belongs to 'Flat Thing'.")
            self.assertEqual(self.error(self.steps, "app_close", app="Flat Thing"),
                             "Cannot tell which program belongs to 'Flat Thing'.")

    def test_keep_awake(self):
        inactive = RecordingRunner({AWAKE_ACTIVE: (3, "inactive\n", "")})
        active = RecordingRunner({AWAKE_ACTIVE: (0, "active\n", "")})
        activating = RecordingRunner({AWAKE_ACTIVE: (0, "activating\n", "")})
        with i18n.use("en"):
            self.assertEqual(self.error(self.steps, "keep_awake", inactive, on=False), "Keep-awake is not on.")
        self.assertEqual(self.argv("keep_awake", active, on=False), [AWAKE_STOP])
        self.assertEqual(self.argv("keep_awake", activating, on=False), [AWAKE_STOP])
        self.assertEqual(self.argv("keep_awake", inactive, on=True), [awake_start()])
        self.assertEqual(self.argv("keep_awake", active, on=True), [AWAKE_STOP, awake_start()])
        self.assertEqual(self.argv("keep_awake", inactive, on=True, minutes=90),
                         [awake_start("--property=RuntimeMaxSec=5400")])
        self.refused_param("keep_awake", {"on": True, "minutes": 1441})
        self.refused_param("keep_awake", {"on": True, "minutes": -1})
        missing = RecordingRunner({AWAKE_ACTIVE: (3, "inactive\n", "")}, missing={"gnome-session-inhibit"})
        with i18n.use("en"):
            self.assertEqual(self.error(self.steps, "keep_awake", missing, on=True),
                             "This needs gnome-session-inhibit, which is not installed (package gnome-session-bin).")
            self.assertEqual(self.preview("keep_awake", on=True, minutes=1),
                             "The computer will stay awake (no screen blanking, no automatic suspend) for 1 minute.")
            self.assertEqual(self.preview("keep_awake", on=False),
                             "The computer may go to sleep and dim the screen again.")
        with i18n.use("tr"):
            self.assertEqual(self.preview("keep_awake", on=True, minutes=30),
                             "Bilgisayar 30 dakika uyanık kalacak (ekran kararmaz, kendiliğinden uykuya geçmez).")

    def test_keep_awake_undo(self):
        action = self.reg.get("keep_awake")
        inactive = RecordingRunner({AWAKE_ACTIVE: (3, "inactive\n", "")})
        active = RecordingRunner({AWAKE_ACTIVE: (0, "active\n", "")})
        self.assertEqual(action.before({"on": True, "minutes": 0}, self.ctx, inactive), {"active": False})
        self.assertEqual(action.before({"on": False, "minutes": 0}, self.ctx, active), {"active": True})
        steps, note = action.revert({"active": True}, self.ctx, inactive)
        self.assertEqual(([s.argv for s in steps], note), ([awake_start()], ""))
        steps, _note = action.revert({"active": False}, self.ctx, active)
        self.assertEqual([s.argv for s in steps], [AWAKE_STOP])
        with i18n.use("en"):
            self.assertEqual(self.error(action.revert, {"active": True}, self.ctx, active),
                             "Nothing to undo: keep-awake is already as it was.")
        for bad in ({}, {"active": "yes"}, {"active": 1}):
            with self.assertRaises(ActionError, msg=bad):
                action.revert(bad, self.ctx, active)


class TextParamTest(Base):
    def test_text_is_cleaned_and_limited(self):
        t = Text("note", "", max_len=10)
        self.assertEqual(t.coerce("  a   b  ", self.ctx), "a b")
        self.assertEqual(t.coerce("a" + " " * 30 + "b", self.ctx), "a b")      # collapsed before the length check
        self.assertEqual(t.coerce("a  b", self.ctx), "a b")           # no-break spaces are whitespace too
        self.assertEqual(t.coerce("x" * 10, self.ctx), "x" * 10)
        self.assertEqual(t.coerce("çay; rm -f", self.ctx), "çay; rm -f")    # data, never a shell: kept as is
        for bad in ("x" * 11, "a\x00b", "a\nb", "a\tb", "a\x1b[2Jb", "a\x7fb", "a\x85b", "abc‮def",
                    "⁦x⁩", "a b", "a b", "", "   ", 5, None, ["a"]):
            with self.assertRaises(ActionError, msg=repr(bad)):
                t.coerce(bad, self.ctx)
        self.assertEqual(Text("q", "", default="").coerce("   ", self.ctx), "")     # optional: may be empty
        self.assertEqual(t.schema(self.ctx), {"type": "string", "maxLength": 10})
        self.assertEqual(t.describe(self.ctx)["max_length"], 10)
        with i18n.use("en"):
            self.assertEqual(self.error(t.coerce, "a‮b", self.ctx), "'note' contains characters that are not allowed.")
            self.assertEqual(self.error(t.coerce, "x" * 11, self.ctx), "'note' is too long (at most 10 characters).")
            self.assertEqual(self.error(t.coerce, "  ", self.ctx), "'note' must not be empty.")
            self.assertEqual(self.error(t.coerce, 5, self.ctx), "'note' must be text.")
        with i18n.use("tr"):
            self.assertEqual(self.error(t.coerce, "  ", self.ctx), "'note' boş olamaz.")

    def test_text_through_the_registry(self):
        self.assertEqual(self.reg.validate("reminder_add", {"minutes": 5}, self.ctx)[1], {"minutes": 5, "text": ""})
        self.assertEqual(self.reg.validate("web_search", {"query": " a  b "}, self.ctx)[1], {"query": "a b"})
        schema = self.reg.schema(self.ctx)["anyOf"]
        by_id = {alt["properties"]["action"]["const"]: alt["properties"]["params"] for alt in schema}
        self.assertEqual(by_id["web_search"]["properties"]["query"], {"type": "string", "maxLength": 200})
        self.assertEqual(by_id["url_open"]["properties"]["url"], {"type": "string", "minLength": 3, "maxLength": 400})
        self.assertEqual(by_id["reminder_add"]["required"], ["minutes"])


class WordsTest(unittest.TestCase):
    def test_named_files(self):
        for text, expect in (("open rapor.txt in nano", ["rapor.txt"]),
                             ("fatura.PDF'yi masaüstüne taşı", ["fatura.PDF"]),
                             ("extract project.tar.gz here", ["project.tar.gz"]),
                             ("notlar.md dosyasını aç", ["notlar.md"]),
                             ("move the tar.gz files to documents", []),     # a type, not a file
                             ("version 3.5 and v1.2", []),
                             ("İndirilenler'deki pdf'leri masaüstüne taşı", []),
                             ("move the pdf files from downloads to the desktop", []),
                             ("open www.example.com in firefox", []),         # web addresses are not files
                             ("open github.com", []),
                             ("move the photos, e.g. the jpg files, to the desktop", [])):
            self.assertEqual(named_files(text), expect, text)

    def test_mentions_here(self):
        for text in ("move the pdfs in this folder to the desktop", "copy the images from the current directory",
                     "bu klasördeki pdf'leri sil", "buradaki dosyaları listele", "Bulunduğum dizindeki dosyalar",
                     "geçerli klasördeki resimler"):
            self.assertTrue(mentions_here(text), text)
        for text in ("move pdfs from downloads to desktop", "where are my files", "there it is",
                     "indirilenlerdeki pdf'leri taşı"):
            self.assertFalse(mentions_here(text), text)

    def test_shell_words(self):
        kinds = ("navigate", "create", "list", "measure", "process", "web")
        for text, expect in (("go to the downloads folder", ["navigate"]),
                             ("indirilenler klasörüne gir", ["navigate"]),
                             ("belgeler klasörüne geç", ["navigate"]),
                             ("masaüstünde yeni bir klasör oluştur", ["create"]),
                             ("list the files in documents", ["list"]),
                             ("belgeler klasöründe neler var", ["list"]),
                             ("how big is the downloads folder", ["measure"]),
                             ("indirilenler ne kadar yer kaplıyor", ["measure"]),
                             ("kill the firefox process", ["process"]),
                             ("firefox işlemini öldür", ["process"]),
                             ("internette kedi ara", ["list", "web"]),
                             ("open the downloads folder", []),
                             ("indirilenler klasörünü aç", []),
                             ("close firefox", [])):
            self.assertEqual(shell_words(text, kinds), expect, text)
        self.assertEqual(shell_words("search the web for cats", ("web",)), ["web"])
        self.assertEqual(shell_words("search the web for cats", ("navigate", "process")), [])


class TerminalRulesTest(Base):
    def rule(self, action_id, params, text):
        action, clean = self.reg.validate(action_id, params, self.ctx)
        return action.terminal_rule(clean, text)

    def test_rules_are_attached(self):
        self.assertEqual({a.id for a in self.reg if a.terminal_rule is not None}, set(TERMINAL_RULES))
        self.assertIsNone(self.reg.get("wifi_set").terminal_rule)

    def test_shell_work_falls_through(self):
        downloads = {"folder": "downloads"}
        for text, shell in (("go to the downloads folder", True), ("cd into downloads", True),
                            ("indirilenler klasörüne geç", True), ("list the downloads folder", True),
                            ("how big is the downloads folder", True), ("make a new folder in downloads", True),
                            ("open the downloads folder", False), ("indirilenler klasörünü aç", False)):
            self.assertEqual(self.rule("folder_open", downloads, text), shell, text)
        for text, shell in (("kill the firefox process", True), ("firefox işlemini öldür", True),
                            ("close firefox", False), ("firefox'u kapat", False)):
            self.assertEqual(self.rule("app_close", {"app": "Firefox"}, text), shell, text)
        for text, shell in (("find the IP address of example.com", True), ("look up cats", True),
                            ("search the web for cats", False), ("google'da kedi ara", False)):
            self.assertEqual(self.rule("web_search", {"query": "cats"}, text), shell, text)
        self.assertTrue(self.rule("app_open", {"app": "Text Editor"}, "open notes.md in the text editor"))
        self.assertFalse(self.rule("app_open", {"app": "Text Editor"}, "open the text editor"))
        move = {"source": "downloads", "dest": "desktop", "ext": "pdf"}
        self.assertTrue(self.rule("files_move", move, "move the pdfs from downloads into a new folder"))
        self.assertFalse(self.rule("files_move", move, "move the pdfs from downloads to the desktop"))
        self.assertTrue(self.rule("files_copy", dict(move), "pdf'leri yeni bir klasöre kopyala"))


class CatalogueTest(Base):
    def test_system_info_veto(self):
        veto = self.reg.get("system_info").veto
        with i18n.use("en"):
            self.assertEqual(veto({"topic": "disk"}, "how big is my downloads folder"),
                             "this tells how much space is free on the disks, not how big a folder is.")
            self.assertEqual(veto({"topic": "disk"}, "list the disk partitions"),
                             "this tells how much space is free, not which disks and partitions there are.")
            self.assertEqual(veto({"topic": "disk"}, "bağlı diskleri listele"),
                             "this tells how much space is free, not which disks and partitions there are.")
            self.assertIsNotNone(veto({"topic": "disk"}, "indirilenler klasörü ne kadar yer kaplıyor"))
        for text in ("how much free space is left in my home folder", "diskte ne kadar boş yer kaldı",
                     "how much disk space do I have"):
            self.assertIsNone(veto({"topic": "disk"}, text), text)
        self.assertIsNone(veto({"topic": "memory"}, "list the memory of this folder"))
        with i18n.use("tr"):
            self.assertEqual(veto({"topic": "disk"}, "how big is my downloads folder"),
                             "bu, disklerde ne kadar boş yer kaldığını söyler; bir klasörün boyutunu değil.")

    def test_every_action_has_its_texts_in_both_languages(self):
        catalogue = i18n.catalogue("tr")
        texts = {}
        for lang in ("en", "tr"):
            with i18n.use(lang):
                for a in self.reg:
                    for field in ("title", "description", "mechanism", "verified"):
                        value = getattr(a, field)
                        self.assertIsInstance(value, str)
                        self.assertTrue(value.strip(), (lang, a.id, field))
                    texts[lang, a.id] = a.description
        for a in self.reg:
            for msgid in (a._title, a._description, a._verified):
                self.assertIn(msgid, catalogue, a.id)
            self.assertNotEqual(texts["en", a.id], texts["tr", a.id], a.id)

    def test_new_actions_risk_kind_and_undo(self):
        ids = {a.id for a in self.reg}
        new = {"media_control", "mic_mute", "power_profile_set", "settings_open", "url_open", "web_search",
               "trash_empty", "app_close", "keep_awake", "reminder_add", "reminder_list", "reminder_cancel",
               "system_info"}
        self.assertLessEqual(new, ids)
        for action_id in new - {"trash_empty", "app_close", "reminder_cancel"}:
            self.assertEqual(self.reg.get(action_id).risk, SAFE, action_id)
        self.assertEqual({a.id for a in self.reg if a.kind == INFO}, {"system_info", "reminder_list"})
        self.assertEqual({a.id for a in self.reg if a.reversible},
                         {"wifi_set", "bluetooth_set", "theme_set", "volume_set", "volume_up", "volume_down",
                          "volume_mute", "brightness_set", "brightness_up", "brightness_down", "dnd_set",
                          "night_light_set", "files_move", "files_copy", "files_trash", "mic_mute",
                          "power_profile_set", "keep_awake", "reminder_add"})
        self.assertEqual(self.reg.get("system_info").plan({"topic": "disk"}, self.ctx, RecordingRunner()), [])

    def test_chain_schema(self):
        chain = self.reg.chain_schema(self.ctx)
        self.assertEqual(chain["type"], "object")
        self.assertEqual(chain["required"], ["actions"])
        self.assertFalse(chain["additionalProperties"])
        self.assertEqual(set(chain["properties"]), {"actions"})
        items = chain["properties"]["actions"]
        self.assertEqual((items["type"], items["minItems"], items["maxItems"]), ("array", 1, 3))
        self.assertEqual(items["items"], self.reg.schema(self.ctx))
        self.assertEqual(self.reg.chain_schema(self.ctx, max_steps=2)["properties"]["actions"]["maxItems"], 2)


class UndoHelpersTest(Base):
    """before() reads with canned answers; revert() checks what it reads back from the journal."""

    def revert_argv(self, action_id, state, runner=None):
        steps, note = self.reg.get(action_id).revert(state, self.ctx, runner or RecordingRunner())
        return [s.argv for s in steps]

    def bad_states(self, action_id, *states):
        for state in states:
            with self.assertRaises(ActionError, msg=(action_id, state)):
                self.reg.get(action_id).revert(state, self.ctx, RecordingRunner())

    def test_theme(self):
        action = self.reg.get("theme_set")
        runner = RecordingRunner({("gsettings", "get", IFACE, "color-scheme"): (0, "'prefer-dark'\n", ""),
                                  ("gsettings", "get", IFACE, "gtk-theme"): (0, "'Yaru-dark'\n", "")})
        state = action.before({"mode": "light"}, self.ctx, runner)
        self.assertEqual(state, {"color_scheme": "prefer-dark", "gtk_theme": "Yaru-dark"})
        steps, note = action.revert(state, self.ctx, RecordingRunner())
        self.assertEqual([s.argv for s in steps], [["gsettings", "set", IFACE, "color-scheme", "prefer-dark"],
                                                   ["gsettings", "set", IFACE, "gtk-theme", "Yaru-dark"]])
        self.assertEqual(note, "")
        # An unreadable color-scheme: nothing recorded; an unreadable gtk-theme: only the scheme.
        self.assertIsNone(action.before({"mode": "dark"}, self.ctx, RecordingRunner(
            {("gsettings", "get", IFACE, "color-scheme"): (1, "", "no dconf")})))
        state = action.before({"mode": "dark"}, self.ctx, RecordingRunner(
            {("gsettings", "get", IFACE, "color-scheme"): (0, "'default'\n", "")}))
        self.assertEqual(state, {"color_scheme": "default", "gtk_theme": None})
        self.assertEqual(self.revert_argv("theme_set", state), [["gsettings", "set", IFACE, "color-scheme", "default"]])
        self.bad_states("theme_set", {}, {"color_scheme": "bogus", "gtk_theme": "Yaru"},
                        {"color_scheme": "default", "gtk_theme": "x; rm -rf ~"},
                        {"color_scheme": "default", "gtk_theme": "Yaru dark"},
                        {"color_scheme": "default", "gtk_theme": "Yaru\n"},
                        {"color_scheme": "default", "gtk_theme": 5},
                        {"color_scheme": "default", "gtk_theme": "a" * 65})
        with i18n.use("en"):
            self.assertEqual(self.error(action.revert, {"color_scheme": "bogus"}, self.ctx, RecordingRunner()),
                             "The saved state of this action cannot be used any more.")

    def test_volume_and_microphone(self):
        sink = ("wpctl", "get-volume", "@DEFAULT_AUDIO_SINK@")
        source = ("wpctl", "get-volume", "@DEFAULT_AUDIO_SOURCE@")
        runner = RecordingRunner({sink: (0, "Volume: 0.40 [MUTED]\n", ""), source: (0, "Volume: 1.25\n", "")})
        for action_id in ("volume_set", "volume_up", "volume_down", "volume_mute"):
            self.assertEqual(self.reg.get(action_id).before({}, self.ctx, runner), {"volume": 40, "muted": True})
        self.assertEqual(self.reg.get("mic_mute").before({"mute": True}, self.ctx, runner),
                         {"volume": 125, "muted": False})
        self.assertIsNone(self.reg.get("volume_set").before({}, self.ctx, RecordingRunner({sink: (1, "", "")})))
        self.assertEqual(self.revert_argv("volume_set", {"volume": 40, "muted": True}),
                         [["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "40%"],
                          ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1"]])
        self.assertEqual(self.revert_argv("mic_mute", {"volume": 125, "muted": False}),
                         [["wpctl", "set-volume", "@DEFAULT_AUDIO_SOURCE@", "125%"],
                          ["wpctl", "set-mute", "@DEFAULT_AUDIO_SOURCE@", "0"]])
        self.bad_states("volume_set", {}, {"volume": 151, "muted": False}, {"volume": -1, "muted": False},
                        {"volume": True, "muted": False}, {"volume": "40", "muted": False},
                        {"volume": 40.0, "muted": False}, {"volume": 40, "muted": "yes"}, {"volume": 40})

    def test_wifi_bluetooth_brightness(self):
        wifi = self.reg.get("wifi_set")
        for out, state in (("enabled\n", {"on": True}), ("disabled\n", {"on": False}), ("unknown\n", None)):
            self.assertEqual(wifi.before({"on": False}, self.ctx,
                                         RecordingRunner({("nmcli", "radio", "wifi"): (0, out, "")})), state, out)
        self.assertEqual(self.revert_argv("wifi_set", {"on": False}), [["nmcli", "radio", "wifi", "off"]])
        self.assertEqual(self.revert_argv("wifi_set", {"on": True}), [["nmcli", "radio", "wifi", "on"]])
        self.bad_states("wifi_set", {}, {"on": "on"}, {"on": 1})

        bt = self.reg.get("bluetooth_set")
        get = ("gdbus", "call", "--session", "--dest", RFKILL[0])
        self.assertEqual(bt.before({"on": True}, self.ctx, RecordingRunner({get: (0, "(<true>,)\n", "")})),
                         {"airplane": True})
        self.assertEqual(bt.before({"on": True}, self.ctx, RecordingRunner({get: (0, "(<false>,)\n", "")})),
                         {"airplane": False})
        self.assertIsNone(bt.before({"on": True}, self.ctx, RecordingRunner({get: (1, "", "no rfkill")})))
        rfkill_set = gdbus(*RFKILL, "org.freedesktop.DBus.Properties.Set", "org.gnome.SettingsDaemon.Rfkill",
                           "BluetoothAirplaneMode")
        self.assertEqual(self.revert_argv("bluetooth_set", {"airplane": True}), [rfkill_set + ["<true>"]])
        self.assertEqual(self.revert_argv("bluetooth_set", {"airplane": False}), [rfkill_set + ["<false>"]])
        self.bad_states("bluetooth_set", {}, {"airplane": "false"})

        power_get = tuple(gdbus(*POWER, "org.freedesktop.DBus.Properties.Get"))
        for action_id in ("brightness_set", "brightness_up", "brightness_down"):
            action = self.reg.get(action_id)
            self.assertEqual(action.before({}, self.ctx, RecordingRunner({power_get: (0, "(<55>,)\n", "")})),
                             {"level": 55})
            self.assertIsNone(action.before({}, self.ctx, RecordingRunner({power_get: (0, "(<-1>,)\n", "")})))
        self.assertEqual(self.revert_argv("brightness_up", {"level": 55}),
                         [gdbus(*POWER, "org.freedesktop.DBus.Properties.Set", "org.gnome.SettingsDaemon.Power.Screen",
                                "Brightness", "<int32 55>")])
        self.bad_states("brightness_set", {}, {"level": 0}, {"level": 101}, {"level": True}, {"level": "55"})

    def test_power_profile_and_boolean_settings(self):
        action = self.reg.get("power_profile_set")
        get = ("powerprofilesctl", "get")
        self.assertEqual(action.before({}, self.ctx, RecordingRunner({get: (0, "performance\n", "")})),
                         {"profile": "performance"})
        self.assertIsNone(action.before({}, self.ctx, RecordingRunner({get: (0, "turbo\n", "")})))
        self.assertIsNone(action.before({}, self.ctx, RecordingRunner({get: (127, "", "not found")})))
        self.assertEqual(self.revert_argv("power_profile_set", {"profile": "balanced"}),
                         [["powerprofilesctl", "set", "balanced"]])
        self.bad_states("power_profile_set", {}, {"profile": "turbo"}, {"profile": "balanced; reboot"})

        banners = ("gsettings", "get", "org.gnome.desktop.notifications", "show-banners")
        dnd = self.reg.get("dnd_set")
        self.assertEqual(dnd.before({"on": True}, self.ctx, RecordingRunner({banners: (0, "true\n", "")})),
                         {"value": True})
        self.assertIsNone(dnd.before({"on": True}, self.ctx, RecordingRunner({banners: (0, "'x'\n", "")})))
        self.assertEqual(self.revert_argv("dnd_set", {"value": True}),
                         [["gsettings", "set", "org.gnome.desktop.notifications", "show-banners", "true"]])
        self.assertEqual(self.revert_argv("night_light_set", {"value": False}),
                         [["gsettings", "set", "org.gnome.settings-daemon.plugins.color", "night-light-enabled",
                           "false"]])
        self.bad_states("night_light_set", {}, {"value": "false"}, {"value": 0})


class FileUndoTest(Base):
    """Undo of files_move / files_copy / files_trash with real files in the fixture's HOME."""

    def path(self, *parts):
        return os.path.join(self.home, *parts)

    def write(self, *parts, text="x"):
        with open(self.path(*parts), "w", encoding="utf-8") as fh:
            fh.write(text)
        return self.path(*parts)

    def revert(self, action_id, state, runner=None):
        return self.reg.get(action_id).revert(state, self.ctx, runner or RecordingRunner())

    def test_move_after_records_what_moved(self):
        a, b = self.path("İndirilenler", "a.pdf"), self.path("Masaüstü", "a.pdf")
        result = {"steps": [{"op": "move", "src": a, "dst": b, "rc": 0},
                            {"op": "move", "src": a + "x", "dst": b + "x", "rc": 17},
                            {"argv": ["true"], "rc": 0}]}
        after = self.reg.get("files_move").after
        self.assertEqual(after({}, self.ctx, None, result, []), {"moved": [[a, b]]})
        self.assertIsNone(after({}, self.ctx, None, {"steps": []}, []))

    def test_move_revert_moves_back_or_skips(self):
        back_src, back_dst = self.path("İndirilenler", "taşındı.pdf"), self.write("Masaüstü", "taşındı.pdf")
        gone_src, gone_dst = self.path("İndirilenler", "yok.pdf"), self.path("Masaüstü", "yok.pdf")
        # rapor.pdf: its old place in İndirilenler is taken again.
        taken_src, taken_dst = self.path("İndirilenler", "rapor.pdf"), self.path("Masaüstü", "rapor.pdf")
        state = {"moved": [[back_src, back_dst], [gone_src, gone_dst], [taken_src, taken_dst]]}
        with i18n.use("en"):
            steps, note = self.revert("files_move", state)
            self.assertEqual(note, "1 file will be moved back: taşındı.pdf. 2 files are skipped (moved again, or "
                                   "their old place is taken): yok.pdf, rapor.pdf.")
        self.assertEqual([(s.op, s.src, s.dst) for s in steps], [("move", back_dst, back_src)])
        result = execute_plan(steps, SystemRunner(scope=False))
        self.assertTrue(result["ok"], result)
        self.assertTrue(os.path.isfile(back_src))
        self.assertFalse(os.path.exists(back_dst))
        # Nothing left that can go back.
        with i18n.use("en"):
            self.assertEqual(self.error(self.revert, "files_move", state),
                             "Nothing can be undone: the files are no longer where they were put, or something "
                             "else is now in their old place.")

    @linux_only("symlinks and /proc of the GNOME backend; the Windows file and app actions are in tests/test_windows_backend.py")
    def test_move_revert_skips_symlinks(self):
        target = self.write("Belgeler", "gerçek.txt")
        link = self.path("Masaüstü", "bağ.txt")
        os.symlink(target, link)
        with self.assertRaises(ActionError):
            self.revert("files_move", {"moved": [[self.path("İndirilenler", "bağ.txt"), link]]})

    def test_move_revert_refuses_paths_outside_home(self):
        inside = self.write("Masaüstü", "a.txt")
        outside = tempfile.mkdtemp(prefix="nlsh-outside-")
        self.addCleanup(shutil.rmtree, outside, True)
        for state in ({"moved": [["/etc/passwd", inside]]}, {"moved": [[self.path("Belgeler", "a.txt"),
                                                                        os.path.join(outside, "a.txt")]]},
                      {"moved": [["a.txt", inside]]},
                      {"moved": [[self.path("Masaüstü", "..", "..", "kaçış.txt"), inside]]},
                      {"moved": [[self.path("Belgeler", "a\0.txt"), inside]]},
                      {"moved": [[inside]]}, {"moved": [inside, inside]}, {"moved": "x"}, {}):
            with i18n.use("en"):
                self.assertEqual(self.error(self.revert, "files_move", state),
                                 "The saved state of this action cannot be used any more.", state)
        self.assertTrue(os.path.isfile(inside))

    def test_copy_revert_trashes_only_unchanged_copies(self):
        action, p = self.reg.validate("files_copy", {"source": "pictures", "dest": "desktop", "ext": "images"},
                                      self.ctx)
        steps = action.plan(p, self.ctx, RecordingRunner())
        result = execute_plan(steps, SystemRunner(scope=False))
        self.assertTrue(result["ok"], result)
        state = action.after(p, self.ctx, None, result, steps)
        copies = [self.path("Masaüstü", "aile.jpeg"), self.path("Masaüstü", "tatil.jpg")]
        self.assertEqual([c["path"] for c in state["copies"]], copies)
        self.assertEqual(state["copies"][0]["size"], os.stat(copies[0]).st_size)
        steps, _note = self.revert("files_copy", state)
        self.assertEqual([s.argv for s in steps], [["gio", "trash", "--", *copies]])
        # Same size, another modification time: changed since, left alone.
        st = os.stat(copies[1])
        os.utime(copies[1], ns=(st.st_atime_ns, st.st_mtime_ns + 5 * 10**9))
        with i18n.use("en"):
            steps, note = self.revert("files_copy", state)
            self.assertEqual(note, "1 copy will be moved to the trash: aile.jpeg. 1 copy was changed or removed "
                                   "since and is left alone.")
        self.assertEqual([s.argv for s in steps], [["gio", "trash", "--", copies[0]]])
        with open(copies[0], "a", encoding="utf-8") as fh:      # another size
            fh.write("more")
        with i18n.use("en"):
            self.assertEqual(self.error(self.revert, "files_copy", state),
                             "Nothing can be undone: the copies are gone or were changed since.")
        for bad in ({}, {"copies": "x"}, {"copies": [{"path": "/etc/passwd", "size": 1, "mtime_ns": 1}]},
                    {"copies": ["/home/x"]}):
            with self.assertRaises(ActionError, msg=bad):
                self.revert("files_copy", bad)

    def test_trash_after_and_revert(self):
        a, b = self.path("Masaüstü", "a.tmp"), self.path("Masaüstü", "b.tmp")
        after = self.reg.get("files_trash").after
        self.assertEqual(after({}, self.ctx, None, {"steps": [{"argv": ["gio", "trash", "--", a, b], "rc": 0}]}, []),
                         {"trashed": [a, b]})
        self.assertIsNone(after({}, self.ctx, None, {"steps": [{"argv": ["gio", "trash", "--", a], "rc": 1}]}, []))
        listing = f"trash:///a.tmp\t{a}\ntrash:///b.tmp\t{b}\ntrash:///c.txt\t/elsewhere/c.txt\n"
        runner = RecordingRunner({("gio", "trash", "--list"): (0, listing, "")})
        with i18n.use("en"):
            steps, note = self.revert("files_trash", {"trashed": [a, b]}, runner)
            self.assertEqual(note, "2 files will be restored from the trash.")
        self.assertEqual([s.argv for s in steps], [["gio", "trash", "--restore", "trash:///a.tmp"],
                                                   ["gio", "trash", "--restore", "trash:///b.tmp"]])
        self.assertIn(("query", ["gio", "trash", "--list"]), runner.calls)
        # b.tmp's old place is taken now: it stays in the trash.
        self.write("Masaüstü", "b.tmp")
        with i18n.use("en"):
            steps, note = self.revert("files_trash", {"trashed": [a, b]}, runner)
            self.assertEqual(note, "1 file will be restored from the trash. 1 file is skipped: b.tmp.")
        self.assertEqual([s.argv for s in steps], [["gio", "trash", "--restore", "trash:///a.tmp"]])

    def test_trash_revert_refusals(self):
        a = self.path("Masaüstü", "a.tmp")
        # Two trashed files with the same old path: which one is meant is unclear, so neither.
        twice = RecordingRunner({("gio", "trash", "--list"): (0, f"trash:///a.tmp\t{a}\ntrash:///a.2.tmp\t{a}\n", "")})
        control = RecordingRunner({("gio", "trash", "--list"): (0, f"trash:///a\x1b.tmp\t{a}\n", "")})
        for runner in (twice, control, RecordingRunner()):
            with self.assertRaises(ActionError):
                self.revert("files_trash", {"trashed": [a]}, runner)
        with i18n.use("en"):
            self.assertEqual(self.error(self.revert, "files_trash", {"trashed": [a]},
                                        RecordingRunner({("gio", "trash", "--list"): (1, "", "no gvfs")})),
                             "Cannot read the trash (gio trash --list).")
        for bad in ({}, {"trashed": a}, {"trashed": ["/etc/passwd"]}, {"trashed": ["a.tmp"]}):
            with self.assertRaises(ActionError, msg=bad):
                self.revert("files_trash", bad, RecordingRunner())


if __name__ == "__main__":
    unittest.main()
