import os
import tempfile
import unittest

from nlsh import config as config_mod

NO_SYSTEM = "/nonexistent/etc-nlsh.toml"


class ConfigTest(unittest.TestCase):
    def write(self, text):
        fd, path = tempfile.mkstemp(suffix=".toml")
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(text)
        self.addCleanup(os.remove, path)
        return path

    def load(self, path, environ=None, system_path=NO_SYSTEM):
        return config_mod.load(path=path, environ=environ or {}, system_path=system_path)

    def test_defaults_without_file(self):
        cfg = self.load("/nonexistent/nlsh.toml")
        self.assertEqual(cfg.endpoint, "http://localhost:11434/v1")
        self.assertEqual(cfg.pipeline, "two-call")
        self.assertTrue(cfg.auto_explain)
        self.assertEqual((cfg.prefill, cfg.keep_alive, cfg.warmup, cfg.first_login_setup),
                         ("auto", "30m", True, True))
        self.assertEqual(cfg.problems, [])

    def test_file_values(self):
        path = self.write('model = "gemma3:4b"\ntimeout = 12\npipeline = "single"\nauto_explain = false\n')
        cfg = self.load(path)
        self.assertEqual(cfg.model, "gemma3:4b")
        self.assertEqual(cfg.timeout, 12.0)
        self.assertEqual(cfg.pipeline, "single")
        self.assertFalse(cfg.auto_explain)

    def test_env_overrides_file(self):
        path = self.write('model = "gemma3:4b"\n')
        env = {"NLSH_MODEL": "qwen3:4b", "NLSH_ENDPOINT": "http://h:1/v1",
               "NLSH_AUTO_EXPLAIN": "0", "NLSH_PIPELINE": "tek", "NLSH_MAX_TOKENS": "99"}
        cfg = self.load(path, env)
        self.assertEqual(cfg.model, "qwen3:4b")
        self.assertEqual(cfg.endpoint, "http://h:1/v1")
        self.assertFalse(cfg.auto_explain)
        self.assertEqual(cfg.pipeline, "single")
        self.assertEqual(cfg.max_tokens, 99)

    def test_bad_values_are_reported_not_raised(self):
        path = self.write('timeout = "çok"\npipeline = "three"\nfoo = 1\n')
        cfg = self.load(path, {"NLSH_MAX_TOKENS": "x"})
        self.assertEqual(cfg.timeout, 60.0)
        self.assertEqual(cfg.pipeline, "two-call")
        self.assertEqual(len(cfg.problems), 4)
        self.assertTrue(any("foo" in p for p in cfg.problems))

    def test_broken_toml(self):
        path = self.write('model = "unterminated\n')
        cfg = self.load(path)
        self.assertEqual(cfg.model, "qwen3:4b-instruct-2507-q4_K_M")
        self.assertTrue(cfg.problems and "Cannot read the configuration file" in cfg.problems[0])
        cfg = self.load(path, environ={"NLSH_LANG": "tr"})
        self.assertTrue(cfg.problems and "okunamad" in cfg.problems[0])

    def test_lang_setting(self):
        self.assertEqual(self.load(self.write('lang = "TR"\n')).lang, "tr")
        self.assertEqual(self.load("/nonexistent/nlsh.toml", environ={"NLSH_LANG": "en"}).lang, "en")
        cfg = self.load(self.write('lang = "xx"\nfoo = 1\n'))
        self.assertEqual(cfg.lang, "auto")
        self.assertEqual(len(cfg.problems), 2)
        # Problems come in the language the same settings ask for.
        cfg = self.load(self.write('lang = "tr"\nfoo = 1\n'))
        self.assertEqual(cfg.problems, ["Bilinmeyen ayar yok sayıldı: foo"])
        cfg = self.load(self.write('lang = "en"\nfoo = 1\n'))
        self.assertEqual(cfg.problems, ["Unknown setting ignored: foo"])

    def test_example_config_parses_cleanly(self):
        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        example = os.path.join(root, "config.example.toml")
        cfg = self.load(example)
        self.assertEqual(cfg.problems, [])
        # Every setting is documented in the example (it is also /etc/nlsh/config.toml).
        with open(example, "rb") as fh:
            import tomllib
            keys = set(tomllib.load(fh))
        self.assertEqual(keys, set(config_mod.SETTING_NAMES))
        # ...and its values are the built-in defaults, so the system layer changes nothing
        # until an administrator edits it.
        self.assertEqual(cfg, config_mod.Config())

    # -- level 3: /etc/nlsh/config.toml below the user's file -------------------------
    def test_system_layer_is_below_user_file_and_env(self):
        system = self.write('model = "sistem:1b"\npipeline = "single"\nfirst_login_setup = false\n'
                            'keep_alive = "10m"\n')
        user = self.write('model = "kullanici:2b"\n')
        cfg = self.load(user, system_path=system)
        self.assertEqual(cfg.model, "kullanici:2b")          # user file beats the system file
        self.assertEqual(cfg.pipeline, "single")             # not set by the user: system value
        self.assertFalse(cfg.first_login_setup)
        self.assertEqual(cfg.keep_alive, "10m")
        self.assertEqual(cfg.system_path, system)
        cfg = self.load(user, {"NLSH_PIPELINE": "two-call", "NLSH_FIRST_LOGIN_SETUP": "1"}, system_path=system)
        self.assertEqual(cfg.pipeline, "two-call")           # environment beats both
        self.assertTrue(cfg.first_login_setup)
        cfg = self.load("/nonexistent/user.toml", system_path=system)
        self.assertEqual(cfg.model, "sistem:1b")             # no user file: system values

    def test_system_layer_problems_name_the_file(self):
        system = self.write('bogus = 1\nwarmup = "belki"\n')
        cfg = self.load("/nonexistent/user.toml", system_path=system)
        self.assertEqual(len(cfg.problems), 2)
        self.assertTrue(all(system in p for p in cfg.problems), cfg.problems)
        self.assertTrue(cfg.warmup)

    def test_system_path_from_environment(self):
        system = self.write('model = "env-sistem"\n')
        cfg = config_mod.load(path="/nonexistent/user.toml", environ={"NLSH_SYSTEM_CONFIG": system})
        self.assertEqual((cfg.model, cfg.system_path), ("env-sistem", system))
        if config_mod.WINDOWS:      # 0.7.0: %ProgramData%\nlsh\config.toml on Windows
            self.assertEqual(config_mod.default_system_path({"PROGRAMDATA": r"C:\PD"}), r"C:\PD\nlsh\config.toml")
        else:
            self.assertEqual(config_mod.default_system_path({}), "/etc/nlsh/config.toml")

    def test_same_file_for_both_layers_is_read_once(self):
        path = self.write('foo = 1\n')
        cfg = self.load(path, system_path=path)
        self.assertEqual(len(cfg.problems), 1)

    def test_prefill_and_keep_alive_validation(self):
        cfg = self.load("/nonexistent", {"NLSH_PREFILL": "read", "NLSH_KEEP_ALIVE": "1h30m"})
        self.assertEqual((cfg.prefill, cfg.keep_alive), ("read", "1h30m"))
        cfg = self.load("/nonexistent", {"NLSH_PREFILL": "tmux", "NLSH_KEEP_ALIVE": "yarım saat"})
        self.assertEqual((cfg.prefill, cfg.keep_alive), ("auto", "30m"))
        self.assertEqual(len(cfg.problems), 2)
        for good in ("", "0", "-1", "300", "5m", "1h", "90s", "-1m"):
            self.assertEqual(config_mod._coerce("keep_alive", str, good), good)
        self.assertEqual(config_mod.keep_alive_value("300"), 300)
        self.assertEqual(config_mod.keep_alive_value("-1"), -1)
        self.assertEqual(config_mod.keep_alive_value("30m"), "30m")
        self.assertEqual(config_mod.keep_alive_seconds("30m"), 1800.0)
        self.assertEqual(config_mod.keep_alive_seconds("1h30m"), 5400.0)
        self.assertEqual(config_mod.keep_alive_seconds(""), 300.0)      # Ollama's default
        self.assertIsNone(config_mod.keep_alive_seconds("-1"))          # forever


if __name__ == "__main__":
    unittest.main()
