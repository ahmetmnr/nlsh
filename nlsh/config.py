"""Configuration: built-in defaults, /etc/nlsh/config.toml (system-wide, from the
.deb package), ~/.config/nlsh/config.toml (the user's own) and NLSH_* environment
overrides.

Precedence (highest first): environment variable, user file, system file,
built-in default. NLSH_CONFIG names another user file, NLSH_SYSTEM_CONFIG
another system file. Problems never raise: they are collected in
Config.problems (in the UI language) so the caller can show them without a
traceback.
"""

import os
import re
import sys
from dataclasses import dataclass, field, fields

from . import i18n
from .i18n import N_, _

try:  # Python 3.11+
    import tomllib
except ImportError:  # pragma: no cover - Ubuntu 24.04 ships 3.12
    tomllib = None

WINDOWS = sys.platform == "win32"
SYSTEM_PATH = "/etc/nlsh/config.toml"


def _local_appdata(environ):
    return environ.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")


def _windows_system_path(environ):
    return os.path.join(environ.get("PROGRAMDATA") or r"C:\ProgramData", "nlsh", "config.toml")

PIPELINES = ("two-call", "single")
_PIPELINE_ALIASES = {
    "two-call": "two-call", "two": "two-call", "2": "two-call", "iki": "two-call",
    "single": "single", "one": "single", "1": "single", "tek": "single",
}
DAEMON_MODES = ("auto", "on", "off")
_DAEMON_ALIASES = {
    "auto": "auto", "otomatik": "auto", "": "auto",
    "on": "on", "true": "on", "yes": "on", "1": "on", "evet": "on", "açık": "on", "acik": "on",
    "off": "off", "false": "off", "no": "off", "0": "off", "hayır": "off", "hayir": "off",
    "kapalı": "off", "kapali": "off",
}
PREFILL_MODES = ("auto", "read")
VOICE_LANGS = ("auto", "en", "tr")
CHAIN_MODES = ("auto", "always", "off")
_PREFILL_ALIASES = {"auto": "auto", "otomatik": "auto", "": "auto", "read": "read"}
# Ollama keep_alive: a Go duration ("30m", "1h30m", "-1m") or plain seconds ("1800", "-1").
_DURATION_RE = re.compile(r"^-?(\d+(\.\d+)?(h|m|s|ms))+$|^-?\d+$")


@dataclass
class Config:
    endpoint: str = "http://localhost:11434/v1"
    model: str = "qwen3:4b-instruct-2507-q4_K_M"
    api_key: str = ""
    temperature: float = 0.1
    max_tokens: int = 200
    timeout: float = 60.0
    pipeline: str = "two-call"
    json_mode: bool = True
    auto_explain: bool = True
    failure_hint: bool = True
    hotkey: str = r"\e\C-m"
    prefill: str = "auto"         # auto: readline buffer via the terminal's status report; read: read -e
    # PowerShell (0.7.0): PSReadLine chords for the in-place rewrite, comma-separated. Windows
    # Terminal and the console window keep Alt+Enter for full screen, hence the second one.
    powershell_hotkey: str = "Alt+Enter,Ctrl+Alt+Enter"
    show_note: bool = True
    lang: str = "auto"            # user-interface language: auto (from the locale) | en | tr
    show_timing: bool = False
    excerpt_chars: int = 1200
    max_excerpts: int = 4
    context_chars: int = 4000
    cache_dir: str = ""
    # level 2
    daemon: str = "auto"          # auto: use nlshd if its socket answers, else talk to the model directly
    socket: str = ""              # nlshd socket ("" = $XDG_RUNTIME_DIR/nlsh/nlshd.sock)
    action_model: str = ""        # model for desktop actions ("" = model)
    shortcut: str = "<Control><Alt>space"
    keep_alive: str = "30m"       # sent with every model request ("" = server default)
    warmup: bool = True           # nlshd pre-processes the action prompt in the background
    auto_action: bool = True      # explicit `nlsh <text>` / `ai <text>`: try the action selector first
    chain_actions: str = "auto"   # auto: up to 3 actions for a compound sentence; always; off
    history: bool = True          # journal of the last actions for `ai undo` / `ai history`
    search_url: str = "https://duckduckgo.com/?q={query}"   # web_search; {query} is URL-encoded
    # level 3 (package)
    first_login_setup: bool = True   # /etc/xdg/autostart: shortcut + ~/.bashrc block at first login
    # voice control (0.6.0; optional, `ai voice setup` downloads the engine and the model)
    voice_engine: str = ""        # sherpa-onnx-offline or whisper-cli ("" = the one ai voice setup installed)
    voice_model: str = "small"    # a model name from ai voice setup, or a path to a model (directory / ggml file)
    voice_lang: str = "auto"      # the language spoken: auto | en | tr
    voice_max_seconds: float = 15.0   # a recording never lasts longer
    voice_silence: float = 1.2    # seconds of quiet after speech that end a recording (0: only Enter)
    # bookkeeping, not settings
    path: str = field(default="", compare=False)
    system_path: str = field(default="", compare=False)
    problems: list = field(default_factory=list, compare=False)

    def resolved_cache_dir(self):
        if self.cache_dir:
            return os.path.expanduser(self.cache_dir)
        if WINDOWS and not os.environ.get("XDG_CACHE_HOME"):
            return os.path.join(_local_appdata(os.environ), "nlsh", "cache")
        base = os.environ.get("XDG_CACHE_HOME") or os.path.expanduser("~/.cache")
        return os.path.join(base, "nlsh")

    def resolved_socket(self):
        if self.socket:
            return os.path.expanduser(self.socket)
        return default_socket_path()


def runtime_dir():
    """Same rule as shell/nlsh.bash: $XDG_RUNTIME_DIR/nlsh, else ${TMPDIR:-/tmp}/nlsh-$UID."""
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    if xdg and os.path.isdir(xdg):
        return os.path.join(xdg, "nlsh")
    uid = os.getuid() if hasattr(os, "getuid") else 0
    return os.path.join(os.environ.get("TMPDIR") or "/tmp", f"nlsh-{uid}")


def default_socket_path():
    # systemd: ListenStream=%t/nlsh/nlshd.sock (%t = $XDG_RUNTIME_DIR)
    return os.path.join(runtime_dir(), "nlshd.sock")


SETTING_NAMES = [f.name for f in fields(Config) if f.name not in ("path", "system_path", "problems")]


def default_path(environ=None):
    environ = os.environ if environ is None else environ
    explicit = environ.get("NLSH_CONFIG")
    if explicit:
        return os.path.expanduser(explicit)
    if WINDOWS and not environ.get("XDG_CONFIG_HOME"):
        base = environ.get("APPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Roaming")
        return os.path.join(base, "nlsh", "config.toml")
    base = environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "nlsh", "config.toml")


def default_system_path(environ=None):
    environ = os.environ if environ is None else environ
    return environ.get("NLSH_SYSTEM_CONFIG") or (_windows_system_path(environ) if WINDOWS else SYSTEM_PATH)


def _coerce(name, kind, value):
    """Convert a TOML or env value to the field's type. Raises ValueError."""
    if kind is bool:
        if isinstance(value, bool):
            return value
        text = str(value).strip().lower()
        if text in ("1", "true", "yes", "on", "evet", "acik", "açık"):
            return True
        if text in ("0", "false", "no", "off", "hayir", "hayır", "kapali", "kapalı", ""):
            return False
        raise ValueError(value)
    if kind is int:
        if isinstance(value, bool):
            raise ValueError(value)
        return int(value)
    if kind is float:
        if isinstance(value, bool):
            raise ValueError(value)
        return float(value)
    if name == "pipeline":
        key = str(value).strip().lower()
        if key not in _PIPELINE_ALIASES:
            raise ValueError(value)
        return _PIPELINE_ALIASES[key]
    if name == "daemon":
        key = str(value).strip().lower() if not isinstance(value, bool) else ("on" if value else "off")
        if key not in _DAEMON_ALIASES:
            raise ValueError(value)
        return _DAEMON_ALIASES[key]
    if name == "prefill":
        key = str(value).strip().lower()
        if key not in _PREFILL_ALIASES:
            raise ValueError(value)
        return _PREFILL_ALIASES[key]
    if name == "lang":
        key = str(value).strip().lower()
        if key not in ("auto",) + tuple(i18n.available()):
            raise ValueError(value)
        return key
    if name == "chain_actions":
        key = str(value).strip().lower() if not isinstance(value, bool) else ("auto" if value else "off")
        if key not in CHAIN_MODES:
            raise ValueError(value)
        return key
    if name == "search_url":
        text = str(value).strip()
        if not re.fullmatch(r"https?://[^\s{}]+\{query\}[^\s{}]*", text):
            raise ValueError(value)
        return text
    if name == "powershell_hotkey":
        text = str(value).strip()
        # PSReadLine chords: "Alt+Enter", "Ctrl+Alt+j", "F12"; "" turns the hotkey off.
        if not re.fullmatch(r"(\s*[A-Za-z0-9+._/?;=\-]{1,40}\s*)(,\s*[A-Za-z0-9+._/?;=\-]{1,40}\s*){0,3}|", text):
            raise ValueError(value)
        return ",".join(c.strip() for c in text.split(",") if c.strip())
    if name == "voice_lang":
        key = str(value).strip().lower()
        if key not in VOICE_LANGS:
            raise ValueError(value)
        return key
    if name == "keep_alive":
        if isinstance(value, bool):
            raise ValueError(value)
        text = str(value).strip()
        if text and not _DURATION_RE.match(text):
            raise ValueError(value)
        return text
    return str(value)


def _read_toml(path, problems):
    if not os.path.isfile(path):
        return {}
    if tomllib is None:
        problems.append((N_("Python 3.11+ is needed; the configuration file was ignored."), {}))
        return {}
    try:
        with open(path, "rb") as fh:
            return tomllib.load(fh)
    except (OSError, ValueError) as exc:
        problems.append((N_("Cannot read the configuration file ({path}): {error}"), {"path": path, "error": exc}))
        return {}


def load(path=None, environ=None, system_path=None):
    cfg = Config()
    environ = os.environ if environ is None else environ
    cfg.path = path or default_path(environ)
    cfg.system_path = system_path or default_system_path(environ)
    types = {f.name: f.type for f in fields(Config)}
    kinds = {"str": str, "int": int, "float": float, "bool": bool}

    def kind_of(name):
        t = types[name]
        return kinds.get(t, t) if isinstance(t, str) else t

    problems = []      # (message, fields): formatted once the language is known
    layers = []
    if os.path.abspath(cfg.system_path) != os.path.abspath(cfg.path):
        layers.append((cfg.system_path, _read_toml(cfg.system_path, problems)))
    layers.append((cfg.path, _read_toml(cfg.path, problems)))
    for source, data in layers:
        where = "" if source == cfg.path else f" ({source})"
        for key, value in data.items():
            if key not in SETTING_NAMES:
                problems.append((N_("Unknown setting ignored{where}: {key}"), {"where": where, "key": key}))
                continue
            try:
                setattr(cfg, key, _coerce(key, kind_of(key), value))
            except (TypeError, ValueError):
                problems.append((N_("Invalid value ignored{where}: {key} = {value}"),
                                 {"where": where, "key": key, "value": repr(value)}))
    for key in SETTING_NAMES:
        env_name = "NLSH_" + key.upper()
        if env_name in environ:
            try:
                setattr(cfg, key, _coerce(key, kind_of(key), environ[env_name]))
            except (TypeError, ValueError):
                problems.append((N_("Invalid environment variable ignored: {name}={value}"),
                                 {"name": env_name, "value": repr(environ[env_name])}))
    cfg.max_excerpts = max(0, cfg.max_excerpts)
    cfg.excerpt_chars = max(200, cfg.excerpt_chars)
    cfg.timeout = max(1.0, cfg.timeout)
    cfg.voice_max_seconds = min(120.0, max(1.0, cfg.voice_max_seconds))
    cfg.voice_silence = min(10.0, max(0.0, cfg.voice_silence))
    with i18n.use(i18n.resolve(cfg.lang, environ)):
        cfg.problems.extend(_(msgid, **kw) for msgid, kw in problems)
    return cfg


def keep_alive_value(text):
    """The JSON value Ollama expects: plain seconds as a number, durations as strings."""
    text = (text or "").strip()
    if re.fullmatch(r"-?\d+", text):
        return int(text)
    return text


_UNITS = {"h": 3600.0, "m": 60.0, "s": 1.0, "ms": 0.001}


def keep_alive_seconds(text):
    """How long the server keeps the model loaded after a request: seconds, or None
    for "forever" (negative values). "" means the server default (Ollama: 5 min)."""
    text = (text or "").strip() or "5m"
    if text.startswith("-"):
        return None
    if re.fullmatch(r"\d+", text):
        return float(text)
    total = 0.0
    for number, unit in re.findall(r"(\d+(?:\.\d+)?)(ms|h|m|s)", text):
        total += float(number) * _UNITS[unit]
    return total
