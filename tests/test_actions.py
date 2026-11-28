"""Action registry: validation, previews, and executors through a recording runner
(no real system changes; file operations run on a throw-away HOME)."""

import json
import os
import shutil
import tempfile
import unittest

from nlsh import act, i18n
from nlsh.actions import (CONFIRM, SAFE, ActionError, Extension, RecordingRunner, Step, SystemRunner,
                          execute_plan, filter_launch_env, fold, render_argv, resolve_option)
from nlsh.desktop import SystemContext, _yaru_variant, build_registry
from tests.fixture_desktop import build

POWER = ["gdbus", "call", "--session", "--dest", "org.gnome.SettingsDaemon.Power", "--object-path",
         "/org/gnome/SettingsDaemon/Power"]


def make_ctx(test):
    root = tempfile.mkdtemp(prefix="nlsh-desk-")
    test.addCleanup(shutil.rmtree, root, True)
    env = build(root)
    return SystemContext(environ=env), env


class RegistryTest(unittest.TestCase):
    def setUp(self):
        self.reg = build_registry()
        self.ctx, self.env = make_ctx(self)

    def valid(self, action_id, **params):
        return self.reg.validate(action_id, params, self.ctx)[1]

    def refused(self, action_id, params):
        with self.assertRaises(ActionError):
            self.reg.validate(action_id, params, self.ctx)

    def test_catalogue_is_complete(self):
        ids = [a.id for a in self.reg]
        self.assertEqual(len(ids), len(set(ids)))
        for expected in ("theme_set", "wifi_set", "bluetooth_set", "volume_set", "volume_up", "volume_down",
                         "volume_mute", "brightness_set", "brightness_up", "brightness_down", "dnd_set",
                         "night_light_set", "screen_lock", "app_open", "folder_open", "files_move",
                         "files_copy", "files_trash", "suspend", "reboot", "poweroff"):
            self.assertIn(expected, ids)
        confirm = {a.id for a in self.reg if a.risk == CONFIRM}
        self.assertEqual(confirm, {"files_move", "files_copy", "files_trash", "suspend", "reboot", "poweroff",
                                   "trash_empty", "app_close", "reminder_cancel"})
        for a in self.reg:
            self.assertTrue(a.title and a.description and a.mechanism and a.verified, a.id)
            self.assertIn(a.risk, (SAFE, CONFIRM))
        json.dumps(self.reg.catalogue(self.ctx), ensure_ascii=False)

    def test_strict_validation(self):
        self.refused("rm_rf", {})
        self.refused("none", {})
        self.refused(None, {})
        self.refused("wifi_set", {})                          # missing
        self.refused("wifi_set", {"on": "false"})             # string, not bool
        self.refused("wifi_set", {"on": 0})
        self.refused("wifi_set", {"on": True, "iface": "x"})  # unknown parameter
        self.refused("wifi_set", ["on"])                      # params not an object
        self.refused("volume_set", {"level": 101})
        self.refused("volume_set", {"level": -1})
        self.refused("volume_set", {"level": 50.0})
        self.refused("volume_set", {"level": True})
        self.refused("theme_set", {"mode": "purple"})
        self.refused("folder_open", {"folder": "/etc"})
        self.refused("folder_open", {"folder": "../.."})
        self.assertEqual(self.valid("wifi_set", on=False), {"on": False})
        self.assertEqual(self.valid("volume_up"), {"step": 10})
        self.assertEqual(self.valid("volume_up", step=None), {"step": 10})
        self.assertEqual(self.valid("screen_lock"), {})

    def test_folder_must_exist_at_run_time(self):
        shutil.rmtree(os.path.join(self.env["HOME"], "Şablonlar"))
        self.refused("folder_open", {"folder": "templates"})
        self.assertEqual(self.valid("folder_open", folder="home"), {"folder": "home"})
        self.assertEqual(self.valid("folder_open", folder="trash"), {"folder": "trash"})

    def test_extension_param(self):
        ext = Extension("ext", "")
        for good, expect in (("pdf", "pdf"), (".PDF", "pdf"), ("Resimler", "images"), ("images", "images"),
                             ("müzik", "audio"), ("JPG", "jpg")):
            self.assertEqual(ext.coerce(good, self.ctx), expect, good)
        for bad in ("all", "*", "tüm", "hepsi", "dosyalar", "", "pdf; rm -rf ~", "a" * 11, None, 3):
            with self.assertRaises(ActionError, msg=repr(bad)):
                ext.coerce(bad, self.ctx)

    def test_transfer_rules(self):
        self.refused("files_move", {"source": "downloads", "dest": "downloads", "ext": "pdf"})
        self.refused("files_move", {"source": "home", "dest": "desktop", "ext": "pdf"})   # home is not allowed
        self.refused("files_move", {"source": "downloads", "dest": "desktop"})
        self.refused("files_trash", {"source": "desktop", "ext": "all"})
        self.assertEqual(self.valid("files_move", source="downloads", dest="desktop", ext="pdf"),
                         {"source": "downloads", "dest": "desktop", "ext": "pdf"})

    def test_schema_matches_registry(self):
        schema = self.reg.schema(self.ctx)
        alts = schema["anyOf"]
        consts = [a["properties"]["action"]["const"] for a in alts]
        self.assertEqual(consts, [a.id for a in self.reg] + ["none"])
        vol = alts[consts.index("volume_set")]["properties"]["params"]
        self.assertEqual(vol["properties"]["level"], {"type": "integer", "minimum": 0, "maximum": 100})
        self.assertEqual(vol["required"], ["level"])
        self.assertFalse(vol["additionalProperties"])
        up = alts[consts.index("volume_up")]["properties"]["params"]
        self.assertEqual(up["required"], [])
        move = alts[consts.index("files_move")]["properties"]["params"]["properties"]
        self.assertNotIn("home", move["source"]["enum"])
        self.assertEqual(move["ext"]["pattern"], "^[A-Za-z0-9]{1,10}$")

    def test_prompt_and_examples(self):
        prompt = act.system_prompt(self.reg, self.ctx)
        for a in self.reg:
            self.assertIn(a.id + ":", prompt)
        self.assertIn("Hesap Makinesi (Calculator)", prompt)
        self.assertIn("Uçbirim (Terminal)", prompt)
        self.assertIn("LibreOffice Writer,", prompt)  # no "(LibreOffice Writer)" repetition
        self.assertNotIn("Gizli Yardımcı", prompt)    # NoDisplay
        self.assertNotIn("Karakterler", prompt)       # hidden by a user override
        self.assertNotIn("Kate", prompt)              # OnlyShowIn=KDE
        self.assertNotIn("Eksik Program", prompt)     # TryExec missing
        self.assertIn("downloads=İndirilenler", prompt)
        # The few-shot replies must themselves be valid registry calls.
        for request, reply in act.EXAMPLES:
            if reply["action"] != "none":
                self.reg.validate(reply["action"], reply["params"], self.ctx)
        msgs = act.messages("wifi'yi kapat", self.reg, self.ctx)
        self.assertEqual(msgs[-1], {"role": "user", "content": "wifi'yi kapat"})
        # Stable prefix: two requests share everything but the last message.
        self.assertEqual(msgs[:-1], act.messages("başka bir şey", self.reg, self.ctx)[:-1])


class ResolveTest(unittest.TestCase):
    def setUp(self):
        self.ctx, _ = make_ctx(self)
        self.apps = self.ctx.apps()

    def resolve(self, text):
        return resolve_option(text, self.apps, what="application").value

    def test_names(self):
        self.assertEqual(self.resolve("Firefox"), "firefox_firefox")
        self.assertEqual(self.resolve("firefox'u"), "firefox_firefox")
        self.assertEqual(self.resolve("hesap makinesi"), "org.gnome.Calculator")
        self.assertEqual(self.resolve("HESAP MAKİNESİ"), "org.gnome.Calculator")
        self.assertEqual(self.resolve("Calculator"), "org.gnome.Calculator")
        self.assertEqual(self.resolve("Dosyalar"), "org.gnome.Nautilus")
        self.assertEqual(self.resolve("nautilus"), "org.gnome.Nautilus")
        self.assertEqual(self.resolve("uçbirim"), "org.gnome.Terminal")
        self.assertEqual(self.resolve("Terminal"), "org.gnome.Terminal")
        self.assertEqual(self.resolve("LibreOffice Writer"), "libreoffice-writer")
        self.assertEqual(self.resolve("org.gnome.TextEditor"), "org.gnome.TextEditor")

    def test_refusals(self):
        for text in ("Photoshop", "libreoffice", "", "'", "Karakterler", "Kate", "Gizli Yardımcı"):
            with self.assertRaises(ActionError, msg=text):
                self.resolve(text)
        with self.assertRaises(ActionError) as ctx:
            self.resolve("libreoffice")
        self.assertIn("birden fazla", str(ctx.exception))

    def test_fold(self):
        self.assertEqual(fold("İndirilenler"), "indirilenler")
        self.assertEqual(fold("ŞARKI ıIi"), "sarki iii")


class ExecutorTest(unittest.TestCase):
    def setUp(self):
        self.reg = build_registry()
        self.ctx, self.env = make_ctx(self)
        self.home = self.env["HOME"]

    def plan(self, action_id, runner=None, **params):
        runner = runner or RecordingRunner()
        action, clean = self.reg.validate(action_id, params, self.ctx)
        return [s.argv if s.argv is not None else (s.op, s.src, s.dst)
                for s in action.plan(clean, self.ctx, runner)], runner

    def argv(self, action_id, **params):
        return self.plan(action_id, **params)[0]

    def test_simple_argv(self):
        self.assertEqual(self.argv("wifi_set", on=False), [["nmcli", "radio", "wifi", "off"]])
        self.assertEqual(self.argv("wifi_set", on=True), [["nmcli", "radio", "wifi", "on"]])
        rfkill = ["gdbus", "call", "--session", "--dest", "org.gnome.SettingsDaemon.Rfkill", "--object-path",
                  "/org/gnome/SettingsDaemon/Rfkill", "--method", "org.freedesktop.DBus.Properties.Set",
                  "org.gnome.SettingsDaemon.Rfkill", "BluetoothAirplaneMode"]
        self.assertEqual(self.argv("bluetooth_set", on=False), [rfkill + ["<true>"]])
        self.assertEqual(self.argv("bluetooth_set", on=True), [rfkill + ["<false>"]])
        self.assertEqual(self.argv("dnd_set", on=True),
                         [["gsettings", "set", "org.gnome.desktop.notifications", "show-banners", "false"]])
        self.assertEqual(self.argv("night_light_set", on=True),
                         [["gsettings", "set", "org.gnome.settings-daemon.plugins.color",
                           "night-light-enabled", "true"]])
        self.assertEqual(self.argv("volume_set", level=35),
                         [["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "35%"],
                          ["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "0"]])
        self.assertEqual(self.argv("volume_up")[0],
                         ["wpctl", "set-volume", "-l", "1.0", "@DEFAULT_AUDIO_SINK@", "10%+"])
        self.assertEqual(self.argv("volume_down", step=5),
                         [["wpctl", "set-volume", "@DEFAULT_AUDIO_SINK@", "5%-"]])
        self.assertEqual(self.argv("volume_mute", mute=True), [["wpctl", "set-mute", "@DEFAULT_AUDIO_SINK@", "1"]])
        self.assertEqual(self.argv("brightness_set", level=70),
                         [POWER + ["--method", "org.freedesktop.DBus.Properties.Set",
                                   "org.gnome.SettingsDaemon.Power.Screen", "Brightness", "<int32 70>"]])
        self.assertEqual(self.argv("screen_lock"),
                         [["gdbus", "call", "--session", "--dest", "org.gnome.ScreenSaver", "--object-path",
                           "/org/gnome/ScreenSaver", "--method", "org.gnome.ScreenSaver.Lock"]])
        self.assertEqual(self.argv("suspend"), [["systemctl", "suspend"]])
        self.assertEqual(self.argv("reboot"), [["systemctl", "reboot"]])
        self.assertEqual(self.argv("poweroff"), [["systemctl", "poweroff"]])

    def test_brightness_reads_then_writes(self):
        get = tuple(POWER + ["--method", "org.freedesktop.DBus.Properties.Get"])
        runner = RecordingRunner({get: (0, "(<55>,)\n", "")})
        steps, _ = self.plan("brightness_up", runner, step=20)
        self.assertEqual(steps[0][-1], "<int32 75>")
        self.assertEqual(runner.calls[0][0], "query")
        steps, _ = self.plan("brightness_down", RecordingRunner({get: (0, "(<5>,)\n", "")}), step=20)
        self.assertEqual(steps[0][-1], "<int32 1>")             # never fully dark
        for answer in ((0, "(<-1>,)\n", ""), (1, "", "GDBus.Error: no such name")):
            with self.assertRaises(ActionError):
                self.plan("brightness_up", RecordingRunner({get: answer}))

    def test_theme_keeps_yaru_variant_in_step(self):
        gtk = ("gsettings", "get", "org.gnome.desktop.interface", "gtk-theme")
        steps, _ = self.plan("theme_set", RecordingRunner({gtk: (0, "'Yaru-blue'\n", "")}), mode="dark")
        self.assertEqual(steps, [["gsettings", "set", "org.gnome.desktop.interface", "color-scheme", "prefer-dark"],
                                 ["gsettings", "set", "org.gnome.desktop.interface", "gtk-theme", "Yaru-blue-dark"]])
        steps, _ = self.plan("theme_set", RecordingRunner({gtk: (0, "'Adwaita'\n", "")}), mode="light")
        self.assertEqual(steps, [["gsettings", "set", "org.gnome.desktop.interface", "color-scheme", "default"]])
        for theme, dark, expect in (("Yaru", True, "Yaru-dark"), ("Yaru-dark", False, "Yaru"),
                                    ("Yaru-prussiangreen-dark", True, "Yaru-prussiangreen-dark"),
                                    ("Yaru-red-dark", False, "Yaru-red"), ("Adwaita", True, None),
                                    ("Yaru-dark-blue", True, None), ("", False, None)):
            self.assertEqual(_yaru_variant(theme, dark), expect, theme)

    def test_launches(self):
        steps, _ = self.plan("app_open", app="Hesap Makinesi")
        self.assertEqual(steps[0][:2], ["gio", "launch"])
        self.assertTrue(steps[0][2].endswith("org.gnome.Calculator.desktop"))
        self.assertEqual(self.argv("folder_open", folder="downloads"),
                         [["gio", "open", os.path.join(self.home, "İndirilenler")]])
        self.assertEqual(self.argv("folder_open", folder="trash"), [["gio", "open", "trash:///"]])
        action, clean = self.reg.validate("app_open", {"app": "Firefox"}, self.ctx)
        step = action.plan(clean, self.ctx, RecordingRunner())[0]
        self.assertTrue(step.launch)
        scoped = RecordingRunner(scope=True)
        self.assertEqual(scoped.wrap(step)[:6], ["systemd-run", "--user", "--scope", "--collect", "--quiet", "--"])
        self.assertEqual(SystemRunner(scope=True).wrap(step)[6:], step.argv)
        self.assertEqual(SystemRunner(scope=False).wrap(step), step.argv)

    def test_launch_env_is_whitelisted(self):
        self.assertEqual(filter_launch_env({"WAYLAND_DISPLAY": "wayland-0", "LD_PRELOAD": "/x.so", "PATH": "/x",
                                            "DISPLAY": 1}), {"WAYLAND_DISPLAY": "wayland-0"})
        runner = RecordingRunner()
        action, clean = self.reg.validate("folder_open", {"folder": "home"}, self.ctx)
        execute_plan(action.plan(clean, self.ctx, runner), runner, env={"WAYLAND_DISPLAY": "wayland-1"})
        self.assertEqual(runner.calls[-1][1]["env"], {"WAYLAND_DISPLAY": "wayland-1"})

    def test_render_argv(self):
        self.assertEqual(render_argv(["a", "{x}", "<{b|yes|no}>", "pre-{x}-post"], {"x": "a b; rm", "b": False}),
                         ["a", "a b; rm", "<no>", "pre-a b; rm-post"])

    def test_previews_and_done_messages(self):
        for action_id, params in (("wifi_set", {"on": False}), ("theme_set", {"mode": "dark"}),
                                  ("volume_set", {"level": 30}), ("volume_up", {}), ("volume_mute", {"mute": True}),
                                  ("brightness_down", {"step": 15}), ("dnd_set", {"on": True}),
                                  ("night_light_set", {"on": False}), ("screen_lock", {}),
                                  ("app_open", {"app": "Firefox"}), ("folder_open", {"folder": "music"}),
                                  ("suspend", {}), ("reboot", {}), ("poweroff", {})):
            action, clean = self.reg.validate(action_id, params, self.ctx)
            self.assertTrue(action.preview(clean, self.ctx).endswith("."), action_id)
            self.assertNotEqual(action.done(clean, self.ctx), "Tamam.", action_id)
        a, p = self.reg.validate("wifi_set", {"on": False}, self.ctx)
        self.assertEqual((a.preview(p, self.ctx), a.done(p, self.ctx)), ("Wi-Fi kapatılacak.", "Wi-Fi kapatıldı."))
        a, p = self.reg.validate("app_open", {"app": "hesap makinesi"}, self.ctx)
        self.assertEqual(a.preview(p, self.ctx), "'Hesap Makinesi' açılacak.")
        a, p = self.reg.validate("folder_open", {"folder": "downloads"}, self.ctx)
        self.assertEqual(a.preview(p, self.ctx), "'İndirilenler' klasörü açılacak.")


class FileActionTest(unittest.TestCase):
    def setUp(self):
        self.reg = build_registry()
        self.ctx, self.env = make_ctx(self)
        self.home = self.env["HOME"]

    def path(self, *parts):
        return os.path.join(self.home, *parts)

    def test_move_preview_plan_and_no_overwrite(self):
        action, p = self.reg.validate("files_move", {"source": "downloads", "dest": "desktop", "ext": "pdf"}, self.ctx)
        preview = action.preview(p, self.ctx)
        # rapor.pdf already exists on the desktop: it is reported and skipped, never overwritten;
        # .gizli.pdf (hidden) and the directory altklasor.pdf are not touched.
        self.assertEqual(preview, "'İndirilenler' klasöründeki 1 PDF dosyası 'Masaüstü' klasörüne taşınacak: "
                                  "fatura.PDF. Hedefte aynı adla bulunan 1 dosya atlanacak (üzerine yazılmaz): "
                                  "rapor.pdf.")
        steps = action.plan(p, self.ctx, RecordingRunner())
        self.assertEqual([(s.op, os.path.basename(s.src)) for s in steps], [("move", "fatura.PDF")])
        result = execute_plan(steps, SystemRunner(scope=False))
        self.assertTrue(result["ok"], result)
        self.assertTrue(os.path.isfile(self.path("Masaüstü", "fatura.PDF")))
        self.assertFalse(os.path.exists(self.path("İndirilenler", "fatura.PDF")))
        with open(self.path("Masaüstü", "rapor.pdf"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "Masaüstü/rapor.pdf\n")          # untouched
        self.assertTrue(os.path.isfile(self.path("İndirilenler", "rapor.pdf")))
        self.assertTrue(os.path.isfile(self.path("İndirilenler", ".gizli.pdf")))
        self.assertTrue(os.path.isdir(self.path("İndirilenler", "altklasor.pdf")))

    def test_target_appearing_after_planning_is_skipped(self):
        action, p = self.reg.validate("files_copy", {"source": "pictures", "dest": "desktop", "ext": "images"},
                                      self.ctx)
        steps = action.plan(p, self.ctx, RecordingRunner())
        self.assertEqual(sorted(os.path.basename(s.src) for s in steps), ["aile.jpeg", "tatil.jpg"])
        with open(self.path("Masaüstü", "tatil.jpg"), "w", encoding="utf-8") as fh:
            fh.write("yeni")
        result = execute_plan(steps, SystemRunner(scope=False))
        self.assertTrue(result["ok"])
        self.assertEqual(result["skipped"], ["tatil.jpg"])
        with open(self.path("Masaüstü", "tatil.jpg"), encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "yeni")
        self.assertTrue(os.path.isfile(self.path("Masaüstü", "aile.jpeg")))
        self.assertTrue(os.path.isfile(self.path("Resimler", "aile.jpeg")))   # copy keeps the source

    def test_nothing_to_do_is_refused(self):
        action, p = self.reg.validate("files_move", {"source": "music", "dest": "desktop", "ext": "pdf"}, self.ctx)
        with self.assertRaises(ActionError) as ctx:
            action.preview(p, self.ctx)
        self.assertIn("PDF dosyası yok", str(ctx.exception))
        action, p = self.reg.validate("files_move", {"source": "desktop", "dest": "downloads", "ext": "pdf"},
                                      self.ctx)
        with self.assertRaises(ActionError) as ctx:
            action.preview(p, self.ctx)
        self.assertIn("üzerine yazılmaz", str(ctx.exception))

    def test_trash_uses_gio_with_separator(self):
        open(self.path("Masaüstü", "-rf.tmp"), "w").close()
        action, p = self.reg.validate("files_trash", {"source": "desktop", "ext": "tmp"}, self.ctx)
        self.assertIn("3 TMP dosyası çöp kutusuna atılacak", action.preview(p, self.ctx))
        steps = action.plan(p, self.ctx, RecordingRunner())
        self.assertEqual(len(steps), 1)
        argv = steps[0].argv
        self.assertEqual(argv[:3], ["gio", "trash", "--"])
        self.assertEqual(sorted(os.path.basename(x) for x in argv[3:]), ["-rf.tmp", "eski.tmp", "gecici.tmp"])

    @unittest.skipUnless(shutil.which("gio"), "gio yok")
    def test_real_gio_trash_on_temp_files(self):
        # gio trash on files inside a throw-away HOME (its own XDG_DATA_HOME/Trash).
        action, p = self.reg.validate("files_trash", {"source": "desktop", "ext": "tmp"}, self.ctx)
        steps = action.plan(p, self.ctx, RecordingRunner())
        runner = SystemRunner(scope=False)
        old = dict(os.environ)
        os.environ.update({"HOME": self.home, "XDG_DATA_HOME": self.env["XDG_DATA_HOME"]})
        try:
            result = execute_plan(steps, runner)
        finally:
            os.environ.clear()
            os.environ.update(old)
        self.assertTrue(result["ok"], result)
        self.assertFalse(os.path.exists(self.path("Masaüstü", "eski.tmp")))
        trash = os.path.join(self.env["XDG_DATA_HOME"], "Trash", "files")
        self.assertIn("eski.tmp", os.listdir(trash))

    def test_step_display_is_quoted(self):
        self.assertEqual(Step(["gio", "open", "/tmp/a b"]).display(), "gio open '/tmp/a b'")
        self.assertIn("üzerine yazmadan taşı", Step(op="move", src="/a", dst="/b").display())

    def test_user_dirs(self):
        dirs = self.ctx.user_dirs()
        self.assertEqual(dirs["downloads"], self.path("İndirilenler"))
        self.assertEqual(len(dirs), 8)
        with open(os.path.join(self.env["XDG_CONFIG_HOME"], "user-dirs.dirs"), "a", encoding="utf-8") as fh:
            fh.write('XDG_PUBLICSHARE_DIR="$HOME"\n')     # disabled
        self.assertNotIn("public", SystemContext(environ=self.env).user_dirs())


class LanguageTest(unittest.TestCase):
    """Texts for people follow the user-interface language; what the model is told does not."""

    def setUp(self):
        self.reg = build_registry()
        self.ctx, self.env = make_ctx(self)
        self.home = self.env["HOME"]

    def texts(self, action_id, params):
        action, clean = self.reg.validate(action_id, params, self.ctx)
        return action.preview(clean, self.ctx), action.done(clean, self.ctx)

    def error(self, action_id, params):
        with self.assertRaises(ActionError) as cm:
            action, clean = self.reg.validate(action_id, params, self.ctx)
            action.preview(clean, self.ctx)
        return str(cm.exception)

    def test_prompt_schema_and_fingerprint_do_not_depend_on_the_language(self):
        out = {}
        for lang in ("en", "tr"):
            with i18n.use(lang):
                out[lang] = (act.prefix_messages(self.reg, self.ctx), self.reg.schema(self.ctx),
                             act.fingerprint(self.reg, self.ctx, "m"))
        self.assertEqual(out["en"], out["tr"])
        prompt = out["en"][0][0]["content"]
        # The texts the action prompt was tuned with.
        self.assertIn("wifi_set: Wi-Fi'ı (kablosuz ağı) açar veya kapatır. | on (true: aç, false: kapat)\n", prompt)
        self.assertIn('theme_set: Masaüstü temasını koyu veya açık yapar (karanlık mod). | '
                      'mode: "dark" (koyu) | "light" (açık)\n', prompt)
        self.assertIn("home=Ev klasörü, trash=Çöp kutusu", prompt)
        self.assertIn("Hesap Makinesi (Calculator)", prompt)
        self.assertNotIn("Turns Wi-Fi", prompt)

    def test_english_previews_and_done_messages(self):
        with i18n.use("en"):
            self.assertEqual(self.texts("wifi_set", {"on": False}), ("Wi-Fi will be turned off.", "Wi-Fi was turned off."))
            self.assertEqual(self.texts("volume_set", {"level": 30}),
                             ("The volume will be set to 30%.", "The volume was set to 30%."))
            self.assertEqual(self.texts("theme_set", {"mode": "dark"}),
                             ("The dark theme will be applied.", "The dark theme was applied."))
            # Real folder names stay as they are on the system; generic ones are translated.
            self.assertEqual(self.texts("folder_open", {"folder": "downloads"})[0],
                             "The folder 'İndirilenler' will be opened.")
            self.assertEqual(self.texts("folder_open", {"folder": "home"})[1], "The folder 'Home folder' was opened.")
            # Applications are shown with the system's name in the user's language.
            self.assertEqual(self.texts("app_open", {"app": "hesap makinesi"})[0], "'Calculator' will be opened.")
            preview, done = self.texts("files_move", {"source": "downloads", "dest": "desktop", "ext": "pdf"})
            self.assertEqual(preview, "1 PDF file in 'İndirilenler' will be moved to 'Masaüstü': fatura.PDF. "
                                      "1 file with the same name is already there and will be skipped "
                                      "(never overwritten): rapor.pdf.")
            self.assertEqual(done, "The files were moved to 'Masaüstü'.")
            self.assertEqual(Step(op="copy", src="/a", dst="/b").display(), "(nlsh, copy without overwriting) /a -> /b")
        with i18n.use("tr"):
            self.assertEqual(self.texts("app_open", {"app": "hesap makinesi"})[0], "'Hesap Makinesi' açılacak.")
            self.assertEqual(self.texts("folder_open", {"folder": "home"})[1], "'Ev klasörü' klasörü açıldı.")

    def test_counts_and_more_files(self):
        for i in range(8):
            open(os.path.join(self.home, "Masaüstü", f"a{i}.log"), "w").close()
        names = "a0.log, a1.log, a2.log, a3.log, a4.log"
        with i18n.use("en"):
            self.assertEqual(self.texts("files_trash", {"source": "desktop", "ext": "log"})[0],
                             f"8 LOG files in 'Masaüstü' will be moved to the trash: {names} and 3 more files.")
            self.assertEqual(self.texts("files_copy", {"source": "pictures", "dest": "desktop", "ext": "images"})[0],
                             "2 image files in 'Resimler' will be copied to 'Masaüstü': aile.jpeg, tatil.jpg.")
            self.assertTrue(self.texts("files_copy", {"source": "music", "dest": "desktop", "ext": "audio"})[0]
                            .startswith("1 audio file in 'Müzik' will be copied"))
        with i18n.use("tr"):
            self.assertEqual(self.texts("files_trash", {"source": "desktop", "ext": "log"})[0],
                             f"'Masaüstü' klasöründeki 8 LOG dosyası çöp kutusuna atılacak: {names} ve 3 dosya daha.")

    def test_refusals_in_both_languages(self):
        shutil.rmtree(os.path.join(self.home, "Şablonlar"))
        cases = (
            (("volume_set", {"level": 500}),
             "'level' must be between 0 and 100 (got 500).", "'level' 0 ile 100 arasında olmalı (gelen: 500)."),
            (("files_move", {"source": "music", "dest": "desktop", "ext": "pdf"}),
             "There are no PDF files in 'Müzik'; nothing to do.",
             "'Müzik' klasöründe PDF dosyası yok; yapılacak bir şey yok."),
            (("folder_open", {"folder": "templates"}),
             "This system has no 'Templates' folder.", "Bu sistemde 'Şablonlar' klasörü tanımlı değil."),
            (("volume_set", {"level": 30, "x": 1, "y": 2}),
             "Unknown parameters for 'Volume': x, y.", "'Ses düzeyi' için bilinmeyen parametre: x, y."),
            (("files_trash", {"source": "desktop", "ext": "all"}),
             "A specific file type is needed (e.g. pdf, jpg or images); nlsh never acts on all files at once.",
             "Belirli bir dosya türü gerekli (ör. pdf, jpg veya resimler); "
             "tüm dosyalar üzerinde toplu işlem yapılmaz."),
        )
        for (action_id, params), english, turkish in cases:
            with i18n.use("en"):
                self.assertEqual(self.error(action_id, params), english)
            with i18n.use("tr"):
                self.assertEqual(self.error(action_id, params), turkish)
        apps = self.ctx.apps()
        with i18n.use("en"):
            with self.assertRaises(ActionError) as cm:
                resolve_option("Photoshop", apps, what="application")
            self.assertEqual(str(cm.exception), "Cannot find an installed application named 'Photoshop'.")
        with i18n.use("tr"):
            with self.assertRaises(ActionError) as cm:
                resolve_option("Photoshop", apps, what="application")
            self.assertEqual(str(cm.exception), "'Photoshop' adlı kurulu bir uygulama bulunamadı.")

    def test_catalogue_in_both_languages(self):
        def entry(lang, action_id):
            with i18n.use(lang):
                return next(a for a in self.reg.catalogue(self.ctx) if a["id"] == action_id)
        en, tr = entry("en", "files_move"), entry("tr", "files_move")
        self.assertEqual((en["title"], tr["title"]), ("Move files", "Dosya taşı"))
        self.assertEqual(tr["description"], "Bir klasördeki belirli türdeki dosyaları başka bir klasöre taşır.")
        self.assertEqual([p["description"] for p in en["params"]][:2], ["source folder", "destination folder"])
        self.assertEqual(en["verified"], "tested here with real files (temporary HOME)")
        en, tr = entry("en", "theme_set"), entry("tr", "theme_set")
        self.assertEqual(en["params"][0]["choices"], [{"value": "dark", "label": "dark"},
                                                      {"value": "light", "label": "light"}])
        self.assertEqual(tr["params"][0]["choices"], [{"value": "dark", "label": "koyu"},
                                                      {"value": "light", "label": "açık"}])
        apps = {c["value"]: c["label"] for c in entry("en", "app_open")["params"][0]["choices"]}
        self.assertEqual(apps["org.gnome.Terminal"], "Terminal")
        apps = {c["value"]: c["label"] for c in entry("tr", "app_open")["params"][0]["choices"]}
        self.assertEqual(apps["org.gnome.Terminal"], "Uçbirim")


if __name__ == "__main__":
    unittest.main()
