"""User-interface language.

English is the source language: messages are written in English in the code.
Each other language is one catalogue file, nlsh/lang_<code>.py, whose MESSAGES
dict maps every English message to its translation (and NAME gives the
language's English name, used in model prompts). Adding a language means adding
one such file; tests/test_i18n.py checks that every catalogue covers every
message used in the code.

    from .i18n import _, N_, _n
    say(_("Cannot reach the model server ({url}).", url=url))
    TITLE = N_("Volume")          # marked at import time, translated where shown: _(TITLE)
    _n("{n} file", "{n} files", count)

Placeholders use str.format names; a message is formatted only when keyword
arguments are given (then literal braces are doubled).

The language comes from the `lang` setting (NLSH_LANG or config: "auto", "en",
"tr", ...). "auto" reads LC_ALL, LC_MESSAGES and LANG (the first one that is set,
as the C library does); anything without a catalogue is English. nlshd serves
frontends with different settings, so a request can switch the language for its
own thread (use()).
"""

import importlib
import os
import re
import sys
import threading

SOURCE = "en"
SOURCE_NAME = "English"

_local = threading.local()
_lock = threading.Lock()
_default = None
_catalogues = {}
_available = None


def available():
    """Language codes with a catalogue (plus the source language)."""
    global _available
    if _available is None:
        codes = {SOURCE}
        try:
            for name in os.listdir(os.path.dirname(os.path.abspath(__file__))):
                m = re.fullmatch(r"lang_([a-z]{2,3})\.py", name)
                if m:
                    codes.add(m.group(1))
        except OSError:
            pass
        _available = sorted(codes)
    return _available


def locale_language(environ=None):
    """The language part of the locale ("tr" for tr_TR.UTF-8), or "". On Windows, where
    these variables are usually unset, the user's display language (tr-TR)."""
    real = environ is None
    environ = os.environ if environ is None else environ
    for var in ("LC_ALL", "LC_MESSAGES", "LANG"):
        value = environ.get(var)
        if value:
            return re.split(r"[_.@]", value, maxsplit=1)[0].lower()
    if real and sys.platform == "win32":
        return _windows_ui_language()
    return ""


def _windows_ui_language():
    try:
        import ctypes
        k32 = ctypes.WinDLL("kernel32")
        buf = ctypes.create_unicode_buffer(85)
        langid = k32.GetUserDefaultUILanguage()
        if k32.LCIDToLocaleName(langid, buf, 85, 0):
            return buf.value.split("-")[0].lower()
    except (OSError, AttributeError, ValueError):
        pass
    return ""


def resolve(setting="auto", environ=None):
    """A `lang` setting -> a language code that has a catalogue."""
    code = str(setting or "auto").strip().lower()
    if code == "auto":
        code = locale_language(environ)
    return code if code in available() else SOURCE


def set_language(setting):
    """The process-wide language (the CLI calls this once it has read its settings)."""
    global _default
    _default = resolve(setting)
    return _default


def language():
    code = getattr(_local, "code", None)
    if code:
        return code
    if _default is None:
        set_language(os.environ.get("NLSH_LANG", "auto"))
    return _default


class use:
    """with use("tr"): ...  -- this thread's language for the block."""

    def __init__(self, setting):
        self.code = resolve(setting)

    def __enter__(self):
        self.saved = getattr(_local, "code", None)
        _local.code = self.code
        return self.code

    def __exit__(self, *exc):
        _local.code = self.saved
        return False


def _module(code):
    with _lock:
        if code not in _catalogues:
            try:
                _catalogues[code] = importlib.import_module(f"{__package__}.lang_{code}")
            except ImportError:
                _catalogues[code] = None
        return _catalogues[code]


def catalogue(code):
    if code == SOURCE:
        return {}
    module = _module(code)
    return getattr(module, "MESSAGES", {}) if module else {}


def language_name(code=None):
    """English name of the language, for instructions to the model ("Turkish")."""
    code = code or language()
    if code == SOURCE:
        return SOURCE_NAME
    module = _module(code)
    return getattr(module, "NAME", SOURCE_NAME) if module else SOURCE_NAME


def translate(msgid, code=None):
    text = catalogue(code or language()).get(msgid, msgid)
    return text if isinstance(text, str) else text[0]


def _(msgid, **kw):
    text = translate(msgid)
    return text.format(**kw) if kw else text


def N_(msgid):
    """Marks a message for the catalogue without translating it yet."""
    return msgid


def _n(singular, plural, n, **kw):
    """Singular/plural by n ({n} is always available). A catalogue entry is keyed
    by the singular and is either one string or a (singular, plural) pair."""
    entry = catalogue(language()).get(singular)
    if entry is None:
        text = singular if n == 1 else plural
    elif isinstance(entry, str):
        text = entry
    else:
        text = entry[0] if n == 1 else entry[1]
    return text.format(n=n, **kw)


def yes_words():
    """Answers that mean yes, in every language (a Turkish user may answer 'y')."""
    words = {"y", "yes"}
    for code in available():
        words.update(w.strip().lower() for w in translate(N_("y|yes"), code).split("|"))
    return words
