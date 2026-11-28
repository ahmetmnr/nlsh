"""The Windows action backend (0.7.0).

Most tests run on any OS: the system is tests/fixture_windows.py (known folders in a
temporary profile, a Get-StartApps list, FakeAPI in place of nlsh/winapi.WinAPI), so
plans, previews, call steps, undo and the broker path are checked without touching a
real system. Call steps run against FakeAPI only.

WindowsRealTest (Windows only) exercises the mechanisms for real WITHOUT a visible
change: it reads a value and writes the same value back (volume, mute, microphone,
theme, power mode, brightness), keeps the computer awake for two seconds, recycles and
restores a uniquely named temporary file, reads the Recycle Bin count, the Start-menu
list and every system_info topic, and checks file permissions of temporary files. It
never opens, closes, locks or suspends anything and never sends media keys.
"""

import hashlib
import json
import os
import shutil
import struct
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

from nlsh import act, backend, i18n, plugins, windows, winawake, winreminders, winsysinfo
from nlsh.actions import CONFIRM, ActionError, RecordingRunner, SystemRunner, execute_plan
from nlsh.broker import PROTOCOL, Broker
from nlsh.journal import Journal
from tests import fixture_windows
from tests.helpers import make_config
from tests.stub_server import StubServer

WIN = sys.platform == "win32"


def run_steps(steps):
    """Runs the steps for real: call steps reach FakeAPI, file operations the temporary profile."""
    result = execute_plan(steps, SystemRunner())
    if not result["ok"]:
        raise AssertionError(result["error"])
    return result


class Base(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp(prefix="nlsh-win-")
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.ctx, self.api, self.data = fixture_windows.context(self.tmp)
        self.registry = windows.build_registry()
        self.runner = RecordingRunner()
        winawake.STARTUP_CHECK = 0
        lang = i18n.use("en")
        lang.__enter__()
        self.addCleanup(lang.__exit__, None, None, None)

    def check(self, action_id, **params):
        action, clean = self.registry.validate(action_id, params, self.ctx)
        return action, clean

    def plan(self, action_id, **params):
        action, clean = self.check(action_id, **params)
        return action.plan(clean, self.ctx, self.runner)

    def preview(self, action_id, **params):
        action, clean = self.check(action_id, **params)
        return action.preview(clean, self.ctx)

    def folder(self, key):
        return self.data["folders"][key]


class RegistryTest(Base):
    def test_the_backend_is_chosen_by_platform(self):
        self.assertEqual(backend.default_name("win32"), "windows")
        self.assertEqual(backend.default_name("linux"), "gnome")
        self.assertIs(backend.load("windows"), windows)

    def test_the_actions(self):
        ids = {a.id for a in self.registry}
        self.assertEqual(ids, {
            "theme_set", "volume_set", "volume_up", "volume_down", "volume_mute", "mic_mute", "brightness_set",
            "brightness_up", "brightness_down", "screen_lock", "media_control", "app_open", "app_close",
            "folder_open", "settings_open", "url_open", "web_search", "files_move", "files_copy", "files_trash",
            "trash_empty", "power_profile_set", "keep_awake", "suspend", "reboot", "poweroff", "reminder_add",
            "reminder_list", "reminder_cancel", "system_info"})
        self.assertEqual(self.registry.platform, "Windows 11")
        confirm = {a.id for a in self.registry if a.risk == CONFIRM}
        self.assertEqual(confirm, {"app_close", "files_move", "files_copy", "files_trash", "trash_empty", "suspend",
                                   "reboot", "poweroff", "reminder_cancel"})
        reversible = {a.id for a in self.registry if a.reversible}
        self.assertEqual(reversible, {"theme_set", "volume_set", "volume_up", "volume_down", "volume_mute", "mic_mute",
                                      "brightness_set", "brightness_up", "brightness_down", "files_move",
                                      "files_copy", "files_trash", "power_profile_set", "keep_awake", "reminder_add"})
        for action in self.registry:
            self.assertTrue(action.mechanism and action.verified, action.id)
            self.assertNotIn("planned", action.mechanism)

    def test_terminal_rules_are_the_gnome_ones(self):
        from nlsh import desktop
        for action_id, rule in desktop.TERMINAL_RULES.items():
            self.assertIs(self.registry.get(action_id).terminal_rule, rule, action_id)


class ContextTest(Base):
    def test_state_and_cache_follow_the_xdg_variables_when_set(self):
        env = {"LOCALAPPDATA": "L", "USERPROFILE": "P"}
        ctx = windows.SystemContext(environ=env, api=self.api, folders={})
        self.assertEqual(ctx.state_dir(), os.path.join("L", "nlsh", "state"))
        self.assertEqual(ctx.cache_path(), os.path.join("L", "nlsh", "cache", "start-apps.json"))
        ctx = windows.SystemContext(environ=dict(env, XDG_STATE_HOME="S", NLSH_CACHE_DIR="C"), api=self.api, folders={})
        self.assertEqual(ctx.state_dir(), os.path.join("S", "nlsh"))
        self.assertEqual(ctx.cache_path(), os.path.join("C", "start-apps.json"))

    def test_folders_and_their_explorer_names(self):
        self.assertEqual(sorted(self.ctx.user_dirs()), sorted(fixture_windows.FOLDERS))
        self.assertEqual(self.ctx.folder_label("downloads"), "İndirilenler")
        self.assertEqual(self.ctx.folder_label("trash"), "Recycle Bin")
        self.assertEqual(self.ctx.folder_label("home"), "Home folder")
        self.assertTrue(self.ctx.state_dir().startswith(self.data["environ"]["LOCALAPPDATA"]))
        with self.assertRaises(ActionError):
            ctx, _api, _data = fixture_windows.context(os.path.join(self.tmp, "x"))
            shutil.rmtree(ctx.folder_path("music"))
            self.registry.validate("folder_open", {"folder": "music"}, ctx)

    def test_start_menu_entries_become_applications(self):
        labels = [o.label for o in self.ctx.apps()]
        for name in ("Hesap Makinesi", "Google Chrome", "Firefox", "Görev Yöneticisi", "Spotify", "Komut İstemi"):
            self.assertIn(name, labels)
        for name in ("Uninstall Foo", "7-Zip Help", "VideoLAN Website", "Steam Support Center", "readme",
                     "license.txt", "Escape", "Office Language Preferences"):
            self.assertNotIn(name, labels)
        self.assertIn("Fotoğraflar (Microsoft.Windows.Photos)", labels)
        self.assertIn("Fotoğraflar (Microsoft.OneDrive.Photos)", labels)
        self.assertEqual(labels, sorted(labels, key=str.lower))

    def test_names_resolve_in_english_and_turkish(self):
        calc = "Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"
        for text in ("Hesap Makinesi", "calculator", "hesap makinesini", "Hesap Makinesi (Calculator)"):
            self.assertEqual(self.check("app_open", app=text)[1]["app"], calc, text)
        self.assertTrue(self.check("app_open", app="task manager")[1]["app"].startswith("Microsoft.AutoGenerated."))
        self.assertTrue(self.check("app_open", app="winword")[1]["app"].endswith("WINWORD.EXE"))
        with i18n.use("en"):
            self.assertIn("'Calculator' will be opened.", self.preview("app_open", app="calculator"))
        with i18n.use("tr"):
            self.assertIn("Hesap Makinesi", self.preview("app_open", app="calculator"))
        with self.assertRaises(ActionError):
            self.check("app_open", app="photoshop")
        with self.assertRaises(ActionError):
            self.check("app_open", app="fotoğraflar")               # two of them: say which one
        self.assertEqual(self.check("app_open", app="Fotoğraflar (Microsoft.Windows.Photos)")[1]["app"],
                         "Microsoft.Windows.Photos_8wekyb3d8bbwe!App")

    def test_appids_are_checked(self):
        self.assertTrue(windows.valid_appid("Microsoft.WindowsCalculator_8wekyb3d8bbwe!App"))
        self.assertTrue(windows.valid_appid("{6D809377-6AF0-444B-8957-A3773F02200E}\\7-Zip\\7zFM.exe"))
        self.assertTrue(windows.valid_appid("C:\\Tools\\app.exe"))
        for bad in ("https://example.com", "C:\\a\\..\\b.exe", "a\nb", "x<y", "a/b", "shell:x:y", " lead", "a\"b",
                    "", "D:x.exe", "x" * 300):
            self.assertFalse(windows.valid_appid(bad), bad)

    def test_the_prompt_list_is_ranked_when_it_is_too_long(self):
        apps = self.ctx.apps()
        self.assertEqual(self.ctx.prompt_apps(), apps)            # everything fits
        shown = self.ctx.prompt_apps(limit=20)
        self.assertEqual(len(shown), 20)
        self.assertEqual(shown, [o for o in apps if o in shown])  # still alphabetical
        self.assertEqual({windows._rank(o) for o in shown}, {0})
        labels = [o.label for o in shown]
        self.assertIn("Görev Yöneticisi", labels)                  # a common Windows tool is an application
        self.assertNotIn("Olay Görüntüleyicisi", labels)           # the other tools come after the applications
        self.assertEqual(windows._rank(next(o for o in apps if o.label == "Olay Görüntüleyicisi")), 1)

    def test_disk_cache_until_the_start_menu_changes(self):
        env = dict(self.data["environ"])
        api = fixture_windows.FakeAPI()
        calls = []
        api.start_apps = lambda: calls.append(1) or [{"Name": "Paint", "AppID": "Microsoft.Paint_8wekyb3d8bbwe!App"}]
        ctx = windows.SystemContext(environ=env, api=api, apps_ttl=0, folders=self.data["folders"])
        self.assertEqual([o.label for o in ctx.apps()], ["Paint"])
        self.assertEqual([o.label for o in ctx.apps()], ["Paint"])
        self.assertEqual(len(calls), 1)                            # the second time from the disk cache
        self.assertTrue(os.path.isfile(ctx.cache_path()))
        api.reg_key_time = lambda path, hive="HKCU": 2             # a Store app was installed
        ctx.apps()
        self.assertEqual(len(calls), 2)

    def test_lnk_target(self):
        path = os.path.join(self.tmp, "Google Chrome.lnk")
        with open(path, "wb") as fh:
            fh.write(make_lnk(r"C:\Program Files\Google\Chrome\Application\chrome.exe"))
        self.assertEqual(windows.lnk_target(path), r"C:\Program Files\Google\Chrome\Application\chrome.exe")
        with open(path, "wb") as fh:
            fh.write(b"not a shortcut")
        self.assertIsNone(windows.lnk_target(path))


def make_lnk(target):
    """A minimal shell link (MS-SHLLINK): header + LinkInfo with a local base path."""
    header = struct.pack("<I16sIIqqqIIIH10s", 0x4C, b"\x01\x14\x02\0\0\0\0\0\xc0\0\0\0\0\0\0\x46", 0x2, 0x20,
                         0, 0, 0, 0, 0, 1, 0, b"\0" * 10)
    volume = struct.pack("<IIII", 0x11, 3, 0, 0x10) + b"\0"
    base = target.encode("latin-1") + b"\0"
    head_size = 0x1C
    body = volume + base + b"\0"
    info = struct.pack("<IIIIIII", head_size + len(body), head_size, 1, head_size, head_size + len(volume), 0,
                       head_size + len(volume) + len(base)) + body
    return header + info


class SimpleActionsTest(Base):
    def test_theme_writes_both_values_and_broadcasts(self):
        steps = self.plan("theme_set", mode="dark")
        self.assertEqual(len(steps), 1)
        self.assertIn("AppsUseLightTheme=0, SystemUsesLightTheme=0", steps[0].display())
        self.assertIn("ImmersiveColorSet", steps[0].display())
        action, clean = self.check("theme_set", mode="dark")
        state = action.before(clean, self.ctx, self.runner)
        self.assertEqual(state, {"apps": 1, "system": 1})
        run_steps(steps)
        self.assertEqual(self.api.registry, {"AppsUseLightTheme": 0, "SystemUsesLightTheme": 0})
        self.assertIn(("broadcast", "ImmersiveColorSet"), self.api.calls)
        back, _note = action.revert(state, self.ctx, self.runner)
        run_steps(back)
        self.assertEqual(self.api.registry, {"AppsUseLightTheme": 1, "SystemUsesLightTheme": 1})
        for bad in ({"apps": 2, "system": 1}, {"apps": True, "system": 0}, {}):
            with self.assertRaises(ActionError):
                action.revert(bad, self.ctx, self.runner)

    def test_volume(self):
        run_steps(self.plan("volume_set", level=30))
        self.assertEqual(self.api.audio["render"], [30, False])
        run_steps(self.plan("volume_up", step=50))
        run_steps(self.plan("volume_up", step=50))
        self.assertEqual(self.api.audio["render"], [100, False])
        run_steps(self.plan("volume_down"))
        self.assertEqual(self.api.audio["render"][0], 90)
        run_steps(self.plan("volume_mute", mute=True))
        self.assertTrue(self.api.audio["render"][1])
        self.assertIn("SetMasterVolumeLevelScalar(0.30)", self.plan("volume_set", level=30)[0].display())
        action, clean = self.check("volume_set", level=10)
        state = action.before(clean, self.ctx, self.runner)
        self.assertEqual(state, {"volume": 90, "muted": True})
        run_steps(action.revert({"volume": 40, "muted": False}, self.ctx, self.runner)[0])
        self.assertEqual(self.api.audio["render"], [40, False])
        for bad in ({"volume": 101, "muted": False}, {"volume": "40", "muted": False}, {"volume": 4, "muted": 1}):
            with self.assertRaises(ActionError):
                action.revert(bad, self.ctx, self.runner)

    def test_microphone(self):
        run_steps(self.plan("mic_mute", mute=True))
        self.assertEqual(self.api.audio["capture"], [70, True])
        self.assertEqual(self.api.audio["render"], [40, False])

    def test_no_device(self):
        from nlsh import winapi

        def missing(flow, **kw):
            raise winapi.NoDevice(flow)
        self.api.audio_set = missing
        result = execute_plan(self.plan("volume_set", level=5), SystemRunner())
        self.assertFalse(result["ok"])
        self.assertIn("no playback device", result["error"])

    def test_media(self):
        run_steps(self.plan("media_control", op="pause"))
        self.assertIn(("media_session", "pause"), self.api.calls)
        run_steps(self.plan("media_control", op="next"))
        self.assertIn(("media_key", 0xB0), self.api.calls)
        self.assertIn("VK_MEDIA_PLAY_PAUSE", self.plan("media_control", op="toggle")[0].display())
        self.api.media_session = lambda op: 3
        result = execute_plan(self.plan("media_control", op="play"), SystemRunner())
        self.assertIn("No media player", result["error"])
        argv = windows.media_session_argv("pause", {"SystemRoot": r"C:\Windows"})
        self.assertEqual(argv[:2], [r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", "-NoProfile"])
        self.assertIn("-EncodedCommand", argv)

    def test_lock_suspend_reboot(self):
        run_steps(self.plan("screen_lock"))
        self.assertIn(("lock",), self.api.calls)
        self.assertEqual(self.plan("suspend")[0].display(), "(nlsh) SetSuspendState(FALSE, FALSE, FALSE)")
        self.assertEqual(self.plan("reboot")[0].argv, [r"C:\Windows\System32\shutdown.exe", "/r", "/t", "0"])
        self.assertEqual(self.plan("poweroff")[0].argv, [r"C:\Windows\System32\shutdown.exe", "/s", "/t", "0"])

    def test_open_things(self):
        run_steps(self.plan("app_open", app="spotify"))
        run_steps(self.plan("folder_open", folder="downloads"))
        run_steps(self.plan("folder_open", folder="trash"))
        run_steps(self.plan("settings_open", panel="bluetooth"))
        run_steps(self.plan("url_open", url="github.com"))
        run_steps(self.plan("web_search", query="kolay makarna tarifi"))
        opened = [c[1] for c in self.api.calls if c[0] == "shell_open"]
        self.assertEqual(opened, ["shell:AppsFolder\\SpotifyAB.SpotifyMusic_zpdnekdrzrea0!Spotify",
                                  self.folder("downloads"), "shell:RecycleBinFolder", "ms-settings:bluetooth",
                                  "https://github.com", "https://duckduckgo.com/?q=kolay+makarna+tarifi"])
        self.ctx.search_url = "file:///C:/x?q={query}"
        with self.assertRaises(ActionError):
            self.plan("web_search", query="x")

    def test_settings_pages_are_ms_settings_names(self):
        for value, (page, _label, _prompt) in windows.SETTINGS.items():
            self.assertRegex(page, r"^[a-z][a-z-]+\Z", value)
        with self.assertRaises(ActionError):
            self.check("settings_open", panel="dock")

    def test_power_mode(self):
        steps = self.plan("power_profile_set", profile="performance")
        self.assertIn("ded574b5-45a0-4f42-8737-46345c09c238", steps[0].display())
        action, clean = self.check("power_profile_set", profile="performance")
        state = action.before(clean, self.ctx, self.runner)
        self.assertEqual(state, {"ac": "balanced", "dc": "power-saver"})
        run_steps(steps)
        self.assertEqual(self.api.power, ("ded574b5-45a0-4f42-8737-46345c09c238",) * 2)
        run_steps(action.revert(state, self.ctx, self.runner)[0])
        self.assertEqual(self.api.power, ("00000000-0000-0000-0000-000000000000",
                                          "961cc777-2547-4f9d-8174-7d86181b8a7a"))
        with self.assertRaises(ActionError):
            action.revert({"ac": "turbo", "dc": "balanced"}, self.ctx, self.runner)

    def test_brightness(self):
        get = tuple(windows.brightness_get_argv(self.ctx.environ))
        runner = RecordingRunner({get: (0, "70\r\n", "")})
        action, clean = self.check("brightness_up", step=20)
        steps = action.plan(clean, self.ctx, runner)
        self.assertEqual(steps[0].argv[:4], [r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe",
                                            "-NoProfile", "-NonInteractive", "-Command"])
        self.assertIn("Brightness=90}", steps[0].argv[4])
        self.assertEqual(action.before(clean, self.ctx, runner), {"level": 70})
        self.assertIn("Brightness=70}", action.revert({"level": 70}, self.ctx, runner)[0][0].argv[4])
        with self.assertRaises(ActionError) as cm:
            action.plan(clean, self.ctx, RecordingRunner({get: (3, "", "")}))
        self.assertIn("no backlight", str(cm.exception))


class AppCloseTest(Base):
    def test_a_program_from_its_appid(self):
        self.assertIn("unsaved work", self.preview("app_close", app="firefox"))
        steps = self.plan("app_close", app="firefox")
        self.assertIn("firefox.exe", steps[0].display())
        run_steps(steps)
        self.assertIn(("close_windows", [101]), self.api.calls)

    def test_a_program_from_its_shortcut(self):
        run_steps(self.plan("app_close", app="google chrome"))
        self.assertIn(("close_windows", [102, 103]), self.api.calls)

    def test_refused(self):
        with self.assertRaises(ActionError) as cm:
            self.preview("app_close", app="calculator")        # a Store app
        self.assertIn("Store app", str(cm.exception))
        with self.assertRaises(ActionError) as cm:
            self.preview("app_close", app="word")              # not running
        self.assertIn("does not seem to be running", str(cm.exception))
        with self.assertRaises(ActionError):
            self.preview("app_close", app="file explorer")     # no program known
        ctx, _api, _data = fixture_windows.context(os.path.join(self.tmp, "e"))
        ctx._start_apps = [{"Name": "Explorer", "AppID": "C:\\Windows\\explorer.exe"}]
        ctx._apps = None
        action, clean = self.registry.validate("app_close", {"app": "explorer"}, ctx)
        with self.assertRaises(ActionError) as cm:
            action.preview(clean, ctx)
        self.assertIn("Windows shell", str(cm.exception))

    def test_no_window(self):
        self.api.windows = {}
        result = execute_plan(self.plan("app_close", app="firefox"), SystemRunner())
        self.assertIn("no open window", result["error"])


class FilesTest(Base):
    def test_move_skips_hidden_files_and_conflicts_and_undoes(self):
        if WIN:
            with self.assertRaises(ActionError):                 # desktop.ini is hidden and system
                self.preview("files_move", source="desktop", dest="documents", ext="ini")
        preview = self.preview("files_move", source="downloads", dest="desktop", ext="pdf")
        self.assertIn("1 PDF file in 'İndirilenler' will be moved to 'Masaüstü': fatura.PDF.", preview)
        self.assertIn("rapor.pdf", preview)          # already on the desktop: skipped
        action, clean = self.check("files_move", source="downloads", dest="desktop", ext="pdf")
        steps = action.plan(clean, self.ctx, self.runner)
        result = run_steps(steps)
        moved = os.path.join(self.folder("desktop"), "fatura.PDF")
        self.assertTrue(os.path.isfile(moved))
        state = action.after(clean, self.ctx, None, result, steps)
        back, note = action.revert(state, self.ctx, self.runner)
        self.assertIn("1 file will be moved back", note)
        run_steps(back)
        self.assertTrue(os.path.isfile(os.path.join(self.folder("downloads"), "fatura.PDF")))

    def test_copy_undo_recycles_the_unchanged_copies(self):
        action, clean = self.check("files_copy", source="pictures", dest="documents", ext="images")
        steps = action.plan(clean, self.ctx, self.runner)
        result = run_steps(steps)
        state = action.after(clean, self.ctx, None, result, steps)
        with open(os.path.join(self.folder("documents"), "aile.jpeg"), "a", encoding="utf-8") as fh:
            fh.write("changed\n")
        os.utime(os.path.join(self.folder("documents"), "aile.jpeg"), (1, 1))
        back, note = action.revert(state, self.ctx, self.runner)
        self.assertIn("1 copy will be moved to the Recycle Bin: tatil.jpg.", note)
        self.assertIn("1 copy was changed or removed since and is left alone.", note)
        run_steps(back)
        self.assertIn(("recycle", [os.path.join(self.folder("documents"), "tatil.jpg")]), self.api.calls)

    def test_trash_and_restore_from_the_recycle_bin(self):
        self.assertEqual(self.preview("files_trash", source="desktop", ext="tmp"),
                         "2 TMP files in 'Masaüstü' will be moved to the Recycle Bin: eski.tmp, gecici.tmp.")
        action, clean = self.check("files_trash", source="desktop", ext="tmp")
        steps = action.plan(clean, self.ctx, self.runner)
        self.assertIn("SHFileOperationW FO_DELETE", steps[0].display())
        result = run_steps(steps)
        state = action.after(clean, self.ctx, None, result, steps)
        files = [os.path.join(self.folder("desktop"), n) for n in ("eski.tmp", "gecici.tmp")]
        self.assertEqual(state, {"trashed": files})
        # What Windows would have done: $R content + $I record per file in the user's Recycle Bin.
        bin_dir = self.data["bin_dir"]
        for n, path in enumerate(files):
            fake_recycle(path, bin_dir, f"ABC{n}.tmp")
        fake_recycle(os.path.join(self.folder("desktop"), "other.tmp"), bin_dir, "ZZZ.tmp", size=5)
        back, note = action.revert(state, self.ctx, self.runner)
        self.assertIn("2 files will be restored from the Recycle Bin.", note)
        run_steps(back)
        for path in files:
            self.assertTrue(os.path.isfile(path))
        self.assertEqual(sorted(os.listdir(bin_dir)), ["$IZZZ.tmp", "$RZZZ.tmp"])     # nothing else touched
        with self.assertRaises(ActionError):
            action.revert(state, self.ctx, self.runner)          # nothing left in the bin
        with self.assertRaises(ActionError):
            action.revert({"trashed": [os.path.join(self.tmp, "..", "x")]}, self.ctx, self.runner)

    def test_restore_never_overwrites(self):
        action, _clean = self.check("files_trash", source="desktop", ext="tmp")
        target = os.path.join(self.folder("desktop"), "eski.tmp")
        fake_recycle(target, self.data["bin_dir"], "Q1.tmp", keep=True)
        with self.assertRaises(ActionError):                     # its old place is taken
            action.revert({"trashed": [target]}, self.ctx, self.runner)

    def test_recycle_info_records(self):
        path = "C:\\Users\\test\\Desktop\\a.tmp"
        v2 = struct.pack("<qqqI", 2, 7, 133000000000000000, len(path) + 1) + (path + "\0").encode("utf-16-le")
        self.assertEqual(windows.parse_recycle_info(v2), (7, 133000000000000000, path))
        v1 = struct.pack("<qqq", 1, 7, 1) + (path + "\0").encode("utf-16-le").ljust(520, b"\0")
        self.assertEqual(windows.parse_recycle_info(v1)[2], path)
        for bad in (b"", v2[:30], struct.pack("<qqqI", 3, 7, 1, 2) + b"a\0b\0", struct.pack("<qqqI", 2, 7, 1, 99999)):
            self.assertIsNone(windows.parse_recycle_info(bad))

    def test_empty_the_recycle_bin(self):
        self.assertEqual(self.preview("trash_empty"),
                         "The Recycle Bin will be emptied: 3 items will be deleted permanently.")
        run_steps(self.plan("trash_empty"))
        self.assertIn(("recycle_bin_empty",), self.api.calls)
        with self.assertRaises(ActionError):
            self.preview("trash_empty")


def fake_recycle(path, bin_dir, suffix, size=None, keep=False):
    """Moves `path` (or a new file) into a fake $Recycle.Bin folder the way Windows records it."""
    content = os.path.join(bin_dir, "$R" + suffix)
    if os.path.exists(path):
        if keep:
            shutil.copy(path, content)
        else:
            os.replace(path, content)
    else:
        with open(content, "wb") as fh:
            fh.write(b"x" * (size or 1))
    record = struct.pack("<qqqI", 2, os.path.getsize(content), 133000000000000000, len(path) + 1)
    with open(os.path.join(bin_dir, "$I" + suffix), "wb") as fh:
        fh.write(record + (path + "\0").encode("utf-16-le"))


class KeepAwakeTest(Base):
    def test_on_off_and_undo(self):
        steps = self.plan("keep_awake", on=True, minutes=30)
        self.assertIn("--minutes 30", steps[0].display())
        run_steps(steps)
        spawn = [c for c in self.api.calls if c[0] == "spawn"][0]
        self.assertEqual(spawn[1][-5:-2], ["nlsh.winawake", "--minutes", "30"])
        self.assertTrue(spawn[2] & winawake.DETACHED_PROCESS)
        state = winawake.status(self.ctx)
        self.assertEqual(state["minutes"], 30)
        action, clean = self.check("keep_awake", on=False)
        self.assertEqual(action.before(clean, self.ctx, self.runner), {"active": True})
        run_steps(action.plan(clean, self.ctx, self.runner))
        self.assertIn(("set_event", "Local\\nlsh-keep-awake-" + state["token"]), self.api.calls)
        self.assertIsNone(winawake.status(self.ctx))
        with self.assertRaises(ActionError):
            action.plan(clean, self.ctx, self.runner)
        back, _note = action.revert({"active": True}, self.ctx, self.runner)
        self.assertIn("--minutes 0", back[0].display())

    def test_a_stale_or_reused_pid_is_not_touched(self):
        run_steps(self.plan("keep_awake", on=True))
        state = winawake.status(self.ctx)
        self.api.alive[state["pid"]] += 1                         # the PID now belongs to another process
        self.assertIsNone(winawake.status(self.ctx))
        self.assertFalse(os.path.exists(winawake.state_path(self.ctx)))
        self.assertNotIn("set_event", [c[0] for c in self.api.calls])

    def test_the_process_arguments(self):
        self.assertEqual(winawake.main(["--minutes", "x", "--event", "0" * 16]), 2)
        self.assertEqual(winawake.main(["--minutes", "5", "--event", "bad"]), 2)
        self.assertEqual(winawake.main(["--minutes", "99999", "--event", "0" * 16]), 2)


class RemindersTest(Base):
    def test_add_creates_a_task_from_a_definition_file(self):
        steps = self.plan("reminder_add", minutes=10, text="çamaşırları as")
        self.assertEqual([s.op for s in steps], ["call", "call", None, "call"])
        create = steps[2].argv
        self.assertEqual(create[0], r"C:\Windows\System32\schtasks.exe")
        self.assertEqual(create[1:3], ["/Create", "/XML"])
        rid = steps[0].meta["id"]
        self.assertEqual(create[4:], ["/TN", "nlsh-reminder-" + rid])
        self.assertNotIn("çamaşır", " ".join(create))
        run_steps([steps[0], steps[1]])
        with open(create[3], encoding="utf-16") as fh:
            xml = fh.read()
        self.assertNotIn("çamaşır", xml)                          # the text stays in the state file
        self.assertRegex(xml, r"<StartBoundary>\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d</StartBoundary>")
        self.assertIn("<LogonType>InteractiveToken</LogonType>", xml)
        self.assertIn(f"reminder-fire --id {rid}</Arguments>", xml)
        if WIN:
            self.assertIn("pythonw.exe</Command>", xml)
        self.assertEqual(winreminders.pending(self.ctx)[0]["text"], "çamaşırları as")

    def test_list_cancel_and_undo(self):
        self.assertIn("fırını kapat", self.registry.get("reminder_list").answer({}, self.ctx, self.runner))
        steps = self.plan("reminder_cancel", which="all")
        self.assertEqual(steps[0].argv[1:], ["/Delete", "/TN", "nlsh-reminder-0123456789ab", "/F"])
        action = self.registry.get("reminder_add")
        back, note = action.revert({"id": "0123456789ab"}, self.ctx, self.runner)
        self.assertEqual(back[0].argv[1:3], ["/Delete", "/TN"])
        with self.assertRaises(ActionError):
            action.revert({"id": "../../x"}, self.ctx, self.runner)

    def test_a_past_reminder_whose_task_is_gone_is_dropped(self):
        path = os.path.join(self.ctx.state_dir(), "reminders", "aaaaaaaaaaaa.json")
        with open(path, "w", encoding="utf-8") as fh:
            json.dump({"text": "x", "minutes": 1, "created": 1, "due": 2}, fh)
        query = (r"C:\Windows\System32\schtasks.exe", "/Query", "/TN", "nlsh-reminder-aaaaaaaaaaaa")
        kept = winreminders.pending(self.ctx, RecordingRunner({query: (0, "", "")}))
        self.assertIn("aaaaaaaaaaaa", [r["id"] for r in kept])
        winreminders.pending(self.ctx, RecordingRunner({query: (1, "", "")}))
        self.assertFalse(os.path.exists(path))

    def test_fire_shows_deletes_and_never_puts_the_text_on_a_command_line(self):
        shown = []
        runner = RecordingRunner()
        rc = winreminders.fire(self.ctx, "0123456789ab", show=lambda *a: shown.append(a) or 0, runner=runner)
        self.assertEqual(rc, 0)
        self.assertEqual(shown, [("Hatırlatma", "fırını kapat", "Tamam")])
        self.assertIsNone(winreminders.reminders.load(self.ctx, "0123456789ab"))
        self.assertEqual(runner.calls[0][1][1:], ["/Delete", "/TN", "nlsh-reminder-0123456789ab", "/F"])
        self.assertEqual(winreminders.fire(self.ctx, "0123456789ab", show=lambda *a: 0, runner=runner), 1)
        data = json.loads(winreminders.toast_input("T", "fırın \"x\" <b>", "OK"))
        self.assertEqual(data["body"], "fırın \"x\" <b>")
        self.assertTrue(winreminders.toast_input("T", "fırın", "OK").isascii())
        self.assertNotIn("fırın", " ".join(winreminders.toast_argv()))


class SystemInfoTest(Base):
    def answer(self, topic):
        return self.registry.get("system_info").answer({"topic": topic}, self.ctx, self.runner)

    def test_every_topic(self):
        self.assertIn("free of", self.answer("disk"))
        self.assertEqual(self.answer("memory"), "Memory: 6.0 GiB of 16.0 GiB in use (38%), 10.0 GiB available.")
        self.assertEqual(self.answer("battery"), "Battery: 76%, on battery, about 3 hours 10 minutes left.")
        self.assertEqual(self.answer("ip"), "IP address: 192.168.1.23 (Wi-Fi). IPv6: 2001:db8::23 (Wi-Fi).")
        self.assertTrue(self.answer("uptime").startswith("Up for 3 hours 3 minutes"))
        self.assertEqual(self.answer("os"), "Windows 11 Pro 25H2 (build 26200.7000).")
        self.assertEqual(self.answer("wifi"), "Wi-Fi: connected to 'EvAgi' (signal 82%).")
        with mock.patch("time.sleep"):
            self.assertEqual(self.answer("cpu"), f"CPU: 20% busy ({os.cpu_count()} logical processors, Test CPU 3000).")

    def test_other_states(self):
        self.api.power_status = lambda: {"ac": 1, "flag": 128, "percent": 255, "seconds": -1, "saver": False}
        self.assertIn("No battery", self.answer("battery"))
        self.api.wifi = lambda: [{"connected": True, "ssid": None, "denied": True, "radio_on": True}]
        self.assertIn("location access", self.answer("wifi"))
        self.api.wifi = lambda: [{"connected": False, "ssid": None, "denied": False, "radio_on": False}]
        self.assertEqual(self.answer("wifi"), "Wi-Fi is turned off.")
        self.api.wifi = lambda: []
        self.assertEqual(self.answer("wifi"), "This computer has no Wi-Fi adapter.")
        self.api.adapters = lambda: []
        self.assertIn("No network address", self.answer("ip"))

    def test_a_written_path_is_not_a_known_folder(self):
        action = self.registry.get("folder_open")
        for text in ("C:\\Windows klasörünü aç", "open \\\\server\\share", "open %TEMP%", "/etc klasörünü aç",
                     "open D:/data"):
            self.assertIsNotNone(action.veto({"folder": "home"}, text), text)
        for text in ("indirilenler klasörünü aç", "open the downloads folder", "çöp kutusunu aç"):
            self.assertIsNone(action.veto({"folder": "downloads"}, text), text)
        self.assertIsNotNone(self.registry.get("files_move").veto({}, "C:\\Temp'teki pdf'leri masaüstüne taşı"))

    def test_the_disk_is_not_a_folder_size(self):
        action = self.registry.get("system_info")
        self.assertIsNotNone(action.veto({"topic": "disk"}, "how big is the downloads folder"))
        self.assertIsNone(action.veto({"topic": "disk"}, "how much disk space is left"))


class PromptTest(Base):
    def test_the_windows_prompt(self):
        msgs = act.prefix_messages(self.registry, self.ctx)
        system = msgs[0]["content"]
        self.assertIn("desktop assistant on Windows 11", system)
        self.assertIn("Folders: desktop=Masaüstü, documents=Belgeler, downloads=İndirilenler, music=Müzik, "
                      "pictures=Resimler, videos=Videolar, home=Ev klasörü, trash=Çöp kutusu (Geri Dönüşüm Kutusu)",
                      system)
        self.assertNotIn("templates", system)
        self.assertIn("Hesap Makinesi (Calculator)", system)
        self.assertNotIn("Uninstall", system)
        shown = " ".join(m["content"] for m in msgs[1:])
        self.assertNotIn("wifi_set", shown)
        self.assertIn("files_copy", shown)
        chain = " ".join(m["content"] for m in act.prefix_messages(self.registry, self.ctx, chain=True)[1:])
        self.assertNotIn("dnd_set", chain)
        self.assertNotIn("night_light_set", chain)
        self.assertIn("koyu temaya geç ve ekranı kilitle", chain)
        self.assertLess(sum(len(m["content"]) for m in msgs), 9000)

    def test_gnome_prompt_is_byte_identical(self):
        """The GNOME prompt must not change with the Windows backend's optional hooks (registry.folders,
        registry.chain_examples, ctx.prompt_apps): these hashes are those of the 0.6.0 code."""
        from nlsh import desktop
        from tests.fixture_desktop import build
        env = build(os.path.join(self.tmp, "fixture"))
        ctx = desktop.SystemContext(environ=env, root=env["NLSH_FIXTURE_ROOT"])
        registry = desktop.build_registry()
        for chain, expected in ((False, "89f164ae78231dedf59523f8c02a99682511adfe4bea6f61a32076491a2d74e2"),
                                (True, "e6b63f308011a495a4fc95dddfa33420543349e6a95a5ffbf5dceb410f212115")):
            for context in (act.DEFAULT, act.TERMINAL):
                msgs = act.prefix_messages(registry, ctx, context, chain=chain)
                digest = hashlib.sha256(json.dumps(msgs, ensure_ascii=False).encode("utf-8")).hexdigest()
                self.assertEqual(digest, expected, (chain, context))
        self.assertEqual(len(act.prefix_messages(registry, ctx)), 1 + 2 * len(act.EXAMPLES))


class BrokerTest(Base):
    def test_act_run_undo_history(self):
        rules = [{"stage": "act", "match": "dark", "reply": {"action": "theme_set", "params": {"mode": "dark"}}},
                 {"stage": "act", "match": "disk", "reply": {"action": "system_info", "params": {"topic": "memory"}}},
                 {"stage": "act", "match": "volume", "reply": {"actions": [
                     {"action": "volume_set", "params": {"level": 25}},
                     {"action": "power_profile_set", "params": {"profile": "performance"}}]}}]
        with StubServer(rules) as stub:
            cfg = make_config(endpoint=stub.url, lang="en")
            journal = Journal(os.path.join(self.ctx.state_dir(), "journal.json"))
            broker = Broker(cfg, registry=self.registry, ctx=self.ctx, runner=SystemRunner(), journal=journal)
            res = broker.handle({"v": PROTOCOL, "op": "act", "text": "dark mode please"})["result"]
            self.assertEqual((res["status"], res["action"]), ("ok", "theme_set"))
            dry = broker.handle({"v": PROTOCOL, "op": "run", "token": res["token"], "dry_run": True})["result"]
            self.assertIn("AppsUseLightTheme=0", " ".join(dry["display"]))
            self.assertEqual(self.api.registry["AppsUseLightTheme"], 1)      # a dry run changes nothing
            out = broker.handle({"v": PROTOCOL, "op": "run", "token": res["token"]})["result"]
            self.assertEqual(out["status"], "done", out)
            self.assertEqual(self.api.registry["AppsUseLightTheme"], 0)
            res = broker.handle({"v": PROTOCOL, "op": "act", "text": "volume 25 and performance"})["result"]
            self.assertEqual(len(res["steps"]), 2)
            out = broker.handle({"v": PROTOCOL, "op": "run", "token": res["token"]})["result"]
            self.assertEqual(out["status"], "done", out)
            self.assertEqual(self.api.audio["render"][0], 25)
            undo = broker.handle({"v": PROTOCOL, "op": "undo"})["result"]
            self.assertEqual(undo["status"], "ok")
            out = broker.handle({"v": PROTOCOL, "op": "run", "token": undo["token"]})["result"]
            self.assertEqual(out["status"], "done", out)
            self.assertEqual(self.api.audio["render"][0], 40)
            self.assertEqual(self.api.power[0], "00000000-0000-0000-0000-000000000000")
            history = broker.handle({"v": PROTOCOL, "op": "history"})["result"]
            self.assertEqual(len(history["entries"]), 2)
            res = broker.handle({"v": PROTOCOL, "op": "act", "text": "free disk"})["result"]
            out = broker.handle({"v": PROTOCOL, "op": "run", "token": res["token"]})["result"]
            self.assertIn("Memory:", out["answer"])

    def test_confirm_and_revalidation(self):
        rules = [{"stage": "act", "match": "pdf", "reply": {"action": "files_move", "params": {
            "source": "downloads", "dest": "documents", "ext": "pdf"}}}]
        with StubServer(rules) as stub:
            cfg = make_config(endpoint=stub.url, lang="en", history=False)
            broker = Broker(cfg, registry=self.registry, ctx=self.ctx, runner=SystemRunner())
            res = broker.handle({"v": PROTOCOL, "op": "act", "text": "move the pdf files"})["result"]
            self.assertEqual(res["risk"], CONFIRM)
            out = broker.handle({"v": PROTOCOL, "op": "run", "token": res["token"]})
            self.assertEqual(out["error"]["code"], "confirm_required")
            for name in ("rapor.pdf", "fatura.PDF"):          # the files went away meanwhile
                os.unlink(os.path.join(self.folder("downloads"), name))
            out = broker.handle({"v": PROTOCOL, "op": "run", "token": res["token"], "confirmed": True})
            self.assertEqual(out["error"]["code"], "action")


class PluginRulesTest(unittest.TestCase):
    """The Windows rules of user-defined actions (nlsh/plugins.py), on any OS."""

    def parse(self, argv):
        data = {"id": "my_thing", "title": "T", "description": "D.", "argv": argv}
        return plugins.parse(data, "x.toml", windows._folder_param)

    def test_programs(self):
        with mock.patch.object(plugins, "WINDOWS", True):
            for ok in ([r"C:\Windows\System32\DisplaySwitch.exe", "/extend"], ["DisplaySwitch.exe", "/clone"],
                       ["DisplaySwitch", "/internal"], ["tool.com"], ["python", "C:\\scripts\\x.py"]):
                self.parse([ok])
            for bad in (["cmd", "/c", "dir"], ["powershell.exe", "-c", "x"], ["PwSh"], ["wscript.exe", "a.vbs"],
                        ["mshta"], ["rundll32.exe"], ["C:\\x\\run.bat"], ["a.cmd"], ["x.ps1"], ["s.vbs"], ["s.js"],
                        ["app.lnk"], ["python", "-c", "print(1)"], ["py", "-c", "1"], ["node.exe", "-e", "1"],
                        ["schtasks"], ["runas"], ["msiexec"], ["wsl"], ["bash.exe"], ["forfiles"], ["conhost"],
                        ["regsvr32"], ["C:\\a\\..\\b.exe"], ["\\\\server\\share\\x.exe"], ["x;y"], ["./x.exe"],
                        ["explorer.exe", "C:\\"], ["sudo"]):
                with self.assertRaises(plugins.PluginError, msg=bad):
                    self.parse([bad])

    def test_resolution(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        os.makedirs(os.path.join(tmp, "System32"))
        for name in ("System32/DisplaySwitch.exe", "System32/thing.bat"):
            open(os.path.join(tmp, name), "w").close()
        env = {"SystemRoot": tmp, "PATH": ""}
        self.assertEqual(plugins.windows_program("DisplaySwitch", env), os.path.join(tmp, "System32", "DisplaySwitch.exe"))
        with self.assertRaises(ActionError):
            plugins.windows_program("thing", env)                # only .exe / .com, never PATHEXT's .bat

    def test_acl(self):
        api = fixture_windows.FakeAPI()
        me = api.sid
        cases = [((me, [(0, 0, 0x1F01FF, me), (0, 0, 0x1200A9, "S-1-5-32-545")]), None),
                 (("S-1-5-32-544", [(0, 0, 0x1F01FF, "S-1-5-18")]), None),
                 (("S-1-5-21-9", []), "belongs to"),
                 ((me, None), "no access list"),
                 ((me, [(0, 0, 0x116, "S-1-5-32-545")]), "BUILTIN\\Users may change it"),
                 ((me, [(0, 0x08, 0x1F01FF, "S-1-1-0")]), None),               # inherit-only: not for this file
                 ((me, [(1, 0, 0x1F01FF, "S-1-1-0")]), None),                  # a deny entry
                 ((me, [(0, 0, 0x10000000, "S-1-1-0")]), "Everyone may change it"),
                 ((me, [(5, 0, 0x2, None)]), "cannot check")]
        with i18n.use("en"):
            for security, expect in cases:
                api.file_security = lambda path, s=security: s
                problem = plugins.acl_problem("x", api)
                if expect is None:
                    self.assertIsNone(problem, security)
                else:
                    self.assertIn(expect, problem or "", security)

    def test_the_windows_example(self):
        from tests.helpers import ROOT
        import tomllib
        with open(os.path.join(ROOT, "examples", "actions.d", "display-mode.toml"), "rb") as fh:
            data = tomllib.load(fh)
        with mock.patch.object(plugins, "WINDOWS", True):
            action = plugins.parse(data, "display-mode.toml", windows._folder_param)
        self.assertEqual(action.id, "display_mode")
        self.assertEqual(action.risk, "safe")


@unittest.skipUnless(WIN, "exercises real Windows APIs (without visible changes)")
class WindowsRealTest(unittest.TestCase):
    def setUp(self):
        from nlsh import winapi
        self.api = winapi.WinAPI()

    def test_volume_and_mute_set_to_the_same_values(self):
        for flow in ("render", "capture"):
            try:
                level, muted = self.api.audio_get(flow)
            except OSError as exc:
                self.skipTest(f"no {flow} device: {exc}")
            self.api.audio_set(flow, level=level, mute=muted)
            self.assertEqual(self.api.audio_get(flow), (level, muted))

    def test_theme_written_as_it_is_and_broadcast(self):
        key = windows._PERSONALIZE
        values = {k: self.api.reg_get_dword(key, k) for k in windows._THEME_KEYS}
        if None in values.values():
            self.skipTest("the theme values are not set on this machine")
        for name, value in values.items():
            self.api.reg_set_dword(key, name, value)
        self.assertTrue(self.api.broadcast_setting_change("ImmersiveColorSet"))
        self.assertEqual({k: self.api.reg_get_dword(key, k) for k in windows._THEME_KEYS}, values)

    def test_power_mode_set_to_the_current_one(self):
        ac, dc = self.api.power_mode_get()
        self.api.power_mode_set(ac, dc)
        self.assertEqual(self.api.power_mode_get(), (ac, dc))

    def test_brightness_read_and_set_to_the_same_value(self):
        runner = SystemRunner()
        rc, out, _err = runner.query(windows.brightness_get_argv(), timeout=30)
        if rc != 0:
            self.skipTest("no internal screen with a backlight")
        level = int(out.strip())
        rc, _out, err = runner.execute(windows.Step(windows.brightness_set_argv(level)), timeout=30)
        self.assertEqual(rc, 0, err)
        self.assertEqual(runner.query(windows.brightness_get_argv(), timeout=30)[1].strip(), str(level))

    def test_keep_awake_for_two_seconds(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        ctx = windows.SystemContext(environ={"LOCALAPPDATA": tmp, "USERPROFILE": tmp}, api=self.api)
        winawake.STARTUP_CHECK = 0.5
        pid = winawake.start(ctx, 1)
        try:
            self.assertIsNotNone(winawake.status(ctx))
            time.sleep(2)
            self.assertIsNotNone(self.api.process_identity(pid))
        finally:
            winawake.stop(ctx)
        self.assertIsNone(winawake.status(ctx))
        self.assertIsNone(self.api.process_identity(pid))

    def test_recycle_and_restore_a_temporary_file(self):
        count, _size = self.api.recycle_bin_query()
        self.assertGreaterEqual(count, 0)
        home = os.path.expanduser("~")
        tmp = tempfile.mkdtemp(prefix="nlsh-recycle-test-", dir=os.environ.get("TEMP"))
        self.addCleanup(shutil.rmtree, tmp, True)
        if not os.path.realpath(tmp).startswith(os.path.realpath(home) + os.sep):
            self.skipTest("TEMP is outside the profile folder")
        name = f"nlsh-test-{os.getpid()}-{time.time_ns()}.tmp"
        path = os.path.join(tmp, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("nlsh recycle test\n")
        ctx = windows.SystemContext(environ={"USERPROFILE": home, "LOCALAPPDATA": tmp}, api=self.api)
        sid = self.api.user_sid()
        self.api.recycle([path])
        self.assertFalse(os.path.exists(path))
        found = windows.find_in_recycle_bin(path, ctx.recycle_bin_folder(path, sid))
        self.assertEqual(len(found), 1)
        registry = windows.build_registry()
        steps, _note = registry.get("files_trash").revert({"trashed": [path]}, ctx, RecordingRunner())
        run_steps(steps)
        self.assertTrue(os.path.isfile(path))
        self.assertEqual(windows.find_in_recycle_bin(path, ctx.recycle_bin_folder(path, sid)), [])

    def test_system_info_every_topic(self):
        registry = windows.build_registry()
        ctx = windows.SystemContext(api=self.api)
        with i18n.use("en"):
            for topic in winsysinfo.ANSWERS:
                answer = registry.get("system_info").answer({"topic": topic}, ctx, SystemRunner())
                self.assertTrue(answer, topic)

    def test_start_apps_and_shell_names(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        environ = {k: v for k, v in os.environ.items() if k not in ("NLSH_CACHE_DIR", "XDG_CACHE_HOME")}
        ctx = windows.SystemContext(environ=dict(environ, LOCALAPPDATA=tmp), api=self.api)
        apps = ctx.apps()
        self.assertGreater(len(apps), 5)
        self.assertTrue(os.path.isfile(ctx.cache_path()))
        self.assertTrue(self.api.shell_resolves("shell:AppsFolder\\" + apps[0].value))
        self.assertTrue(self.api.shell_resolves(windows.RECYCLE_BIN))
        self.assertGreater(len(self.api.user_processes()), 0)

    def test_media_session_is_readable(self):
        status = self.api.media_session_status()
        self.assertTrue(status is None or len(status) == 2)

    def test_plugin_permissions_of_temporary_files(self):
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        me = self.api.user_sid()
        icacls = os.path.join(os.environ.get("SystemRoot", r"C:\Windows"), "System32", "icacls.exe")
        subprocess.run([icacls, tmp, "/inheritance:r", "/grant:r", f"*{me}:(OI)(CI)F", "*S-1-5-18:(OI)(CI)F",
                        "*S-1-5-32-544:(OI)(CI)F"], check=True, capture_output=True)
        path = os.path.join(tmp, "a.toml")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write('id = "display_mode_test"\n')
        self.assertIsNone(plugins.acl_problem(tmp, self.api))
        self.assertIsNone(plugins.acl_problem(path, self.api))
        subprocess.run([icacls, path, "/grant", "*S-1-1-0:(W)"], check=True, capture_output=True)
        with i18n.use("en"):
            self.assertIn("may change it", plugins.acl_problem(path, self.api))


if __name__ == "__main__":
    unittest.main()
