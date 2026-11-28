import atexit
import os
import shutil
import socket
import sys
import tempfile
import unittest

from nlsh import config as config_mod


def _tempdir(prefix):
    path = tempfile.mkdtemp(prefix=prefix)
    atexit.register(shutil.rmtree, path, True)
    return path

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BIN = os.path.join(ROOT, "bin", "nlsh")
WINDOWS = sys.platform == "win32"


def linux_only(why):
    """Skips a test of the Ubuntu side on Windows, with the reason (0.7.0: the Windows
    test command runs the whole suite and must pass cleanly)."""
    return unittest.skipIf(WINDOWS, "Linux only: " + why)


def free_port():
    """A local port with nothing listening on it."""
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def make_config(**overrides):
    """A Config isolated from the user's real config file, /etc/nlsh and cache."""
    tmp = _tempdir("nlsh-test-")
    cfg = config_mod.load(path=os.path.join(tmp, "missing.toml"), environ={},
                          system_path=os.path.join(tmp, "missing-system.toml"))
    cfg.cache_dir = os.path.join(tmp, "cache")
    cfg.socket = os.path.join(tmp, "no-daemon.sock")   # never a real nlshd
    cfg.model = "stub-model"
    cfg.lang = "tr"        # the existing tests were written against the Turkish UI
    for key, value in overrides.items():
        setattr(cfg, key, value)
    return cfg


def isolated_env(**extra):
    env = {k: v for k, v in os.environ.items() if not k.startswith("NLSH_")}
    tmp = _tempdir("nlsh-env-")
    env["NLSH_CONFIG"] = os.path.join(tmp, "missing.toml")
    env["NLSH_SYSTEM_CONFIG"] = os.path.join(tmp, "missing-system.toml")   # never /etc/nlsh
    env["NLSH_CACHE_DIR"] = os.path.join(tmp, "cache")
    env["NLSH_SOCKET"] = os.path.join(tmp, "no-daemon.sock")   # never a real nlshd
    env["XDG_STATE_HOME"] = os.path.join(tmp, "state")          # the undo journal, reminders
    env["NLSH_MODEL"] = "stub-model"
    env["NLSH_LANG"] = "tr"        # the existing tests were written against the Turkish UI
    env["PYTHONIOENCODING"] = "utf-8"  # Windows pipes default to the ANSI code page
    env.pop("NLSH_DEBUG", None)
    env.update(extra)
    return env
