"""Declarative registry of permitted desktop actions (level 2).

For desktop requests the model never writes a command. It picks one action id
from this registry and fills typed parameters; nlsh validates the choice again
here, whatever the model (or a frontend) sent. Executors yield argv lists or
file operations - never a shell string - built from validated values only, so
model text cannot reach a shell.

Pieces:
  Param types   Bool, Int(range), Choice(enum, optionally checked against the
                system at run time), Dynamic (free text resolved strictly against
                options read from the system, e.g. installed applications),
                Extension (file extension or a named group of extensions)
  Action        id, title / description / preview / done message, params,
                risk (safe | confirm), executor (argv templates or a plan function)
  Step          one argv to execute, or one no-overwrite file operation
  Runners       SystemRunner (real), RecordingRunner (tests, dry runs)

Texts for people are English, marked with N_() where they are defined and
translated when shown (nlsh/i18n.py). What the model is told (`prompt_text`,
`prompt_choices`, Option.label) is separate fixed text that never depends on the
user-interface language: the action prompt was tuned and evaluated as it is.
"""

import errno
import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import threading
import unicodedata

from . import i18n
from .i18n import N_, _, _n

SAFE = "safe"
CONFIRM = "confirm"
RISKS = (SAFE, CONFIRM)


class ActionError(Exception):
    """User-facing (already translated). Raised before anything runs."""


# --- text helpers -------------------------------------------------------------

def fold(text):
    """Case- and diacritic-insensitive form for matching Turkish/English names."""
    text = str(text).replace("İ", "i").replace("I", "ı").lower().replace("ı", "i")
    text = unicodedata.normalize("NFKD", text)
    text = "".join(c for c in text if not unicodedata.combining(c))
    return re.sub(r"[^a-z0-9]+", " ", text).strip()


def words(text):
    return fold(text).split()


# --- parameter types ------------------------------------------------------------

class Param:
    kind = "?"

    def __init__(self, name, description, default=None, prompt=None):
        self.name = name
        self._description = description   # English, marked with N_(); shown translated (catalogue)
        # What the model is told about the parameter: fixed text, never translated.
        self.prompt_text = description if prompt is None else prompt
        self.default = default
        self.required = default is None
        self.own_description = None      # user-defined actions: {"en": .., "tr": ..}
        self.is_folder = False           # a known folder (XDG key); the prompt says "folder"

    @property
    def description(self):
        if self.own_description:
            return self.own_description.get(i18n.language()) or self.own_description.get(i18n.SOURCE, "")
        return _(self._description) if self._description else ""

    def schema(self, ctx):
        raise NotImplementedError

    def hint(self, ctx):
        return self.prompt_text

    def coerce(self, value, ctx):
        raise NotImplementedError

    def label(self, value, ctx):
        return str(value)

    def describe(self, ctx):
        info = {"name": self.name, "type": self.kind, "description": self.description,
                "required": self.required}
        if self.default is not None:
            info["default"] = self.default
        return info


class Bool(Param):
    kind = "bool"

    def schema(self, ctx):
        return {"type": "boolean"}

    def coerce(self, value, ctx):
        if not isinstance(value, bool):
            raise ActionError(_("'{name}' must be true or false.", name=self.name))
        return value


class Int(Param):
    kind = "int"

    def __init__(self, name, description, lo, hi, default=None, prompt=None):
        super().__init__(name, description, default, prompt)
        self.lo, self.hi = lo, hi

    def schema(self, ctx):
        return {"type": "integer", "minimum": self.lo, "maximum": self.hi}

    def coerce(self, value, ctx):
        if isinstance(value, bool) or not isinstance(value, int):
            raise ActionError(_("'{name}' must be a whole number.", name=self.name))
        if not self.lo <= value <= self.hi:
            raise ActionError(_("'{name}' must be between {lo} and {hi} (got {value}).",
                                name=self.name, lo=self.lo, hi=self.hi, value=value))
        return value

    def describe(self, ctx):
        return dict(super().describe(ctx), min=self.lo, max=self.hi)


class Choice(Param):
    """A fixed enum. `available(value, ctx)` may reject a value at run time
    (e.g. the user has no Templates folder) without changing the schema, which
    keeps the prompt and schema identical between requests (KV-cache friendly)."""
    kind = "enum"

    def __init__(self, name, description, choices, default=None, available=None, labeler=None,
                 prompt=None, prompt_labels=None):
        super().__init__(name, description, default, prompt)
        self.choices = list(choices)          # [(value, English label marked with N_())]
        self.values = [v for v, _lb in self.choices]
        # [(value, label the model is shown)]: fixed text, never translated
        self.prompt_choices = [(v, (prompt_labels or {}).get(v, lb)) for v, lb in self.choices]
        self.available = available
        self.labeler = labeler

    def schema(self, ctx):
        return {"enum": list(self.values)}

    def coerce(self, value, ctx):
        if not isinstance(value, str) or value not in self.values:
            raise ActionError(_("Invalid value for '{name}': {value}.", name=self.name, value=repr(value)))
        if self.available is not None:
            problem = self.available(value, ctx)
            if problem:
                raise ActionError(problem)
        return value

    def label(self, value, ctx):
        if self.labeler is not None:
            return self.labeler(value, ctx)
        label = dict(self.choices).get(value)
        return _(label) if label else value

    def describe(self, ctx):
        return dict(super().describe(ctx), choices=[{"value": v, "label": self.label(v, ctx)} for v in self.values])


class Option:
    __slots__ = ("value", "label", "names", "data", "labels")

    def __init__(self, value, label, names=(), data=None, labels=None):
        self.value = value      # what the executor gets (e.g. a desktop-file id)
        self.label = label      # the name the model is shown (fixed: Turkish when the system has one)
        self.names = list(names) or [label]
        self.data = data
        self.labels = dict(labels or {})    # {language code: name for people in that language}

    def shown(self):
        """The name for people, in the user-interface language when the system has one."""
        return self.labels.get(i18n.language()) or self.labels.get(i18n.SOURCE) or self.label


class Dynamic(Param):
    """Options read from the system at run time (installed applications).
    The model writes a name; it is resolved strictly against the options, and
    anything that does not resolve to exactly one option is refused."""
    kind = "dynamic"

    def __init__(self, name, description, options, what="option", max_len=60, prompt=None):
        super().__init__(name, description, prompt=prompt)
        self.options = options              # callable(ctx) -> [Option]
        self.what = what                    # which messages resolve_option uses ("application")
        self.max_len = max_len

    def schema(self, ctx):
        return {"type": "string", "minLength": 1, "maxLength": self.max_len}

    def coerce(self, value, ctx):
        if not isinstance(value, str) or not value.strip() or len(value) > self.max_len:
            raise ActionError(_("'{name}' must be a name.", name=self.name))
        return resolve_option(value, self.options(ctx), what=self.what).value

    def label(self, value, ctx):
        for opt in self.options(ctx):
            if opt.value == value:
                return opt.shown()
        return value

    def describe(self, ctx):
        return dict(super().describe(ctx),
                    choices=[{"value": o.value, "label": o.shown()} for o in self.options(ctx)])


_CONTROL_RE = re.compile(r"[\x00-\x1f\x7f-\x9f  ‪-‮⁦-⁩]")


class Text(Param):
    """Short free text for people (a reminder's message, a search query). It never
    reaches a shell or an argv template: the executors that take one pass it to an API
    as data (a notification body, an URL-encoded query). Control and bidi characters
    are refused; whitespace is collapsed."""
    kind = "text"

    def __init__(self, name, description, max_len=120, default=None, prompt=None):
        super().__init__(name, description, default, prompt)
        self.max_len = max_len

    def schema(self, ctx):
        return {"type": "string", "maxLength": self.max_len}

    def coerce(self, value, ctx):
        if not isinstance(value, str):
            raise ActionError(_("'{name}' must be text.", name=self.name))
        if _CONTROL_RE.search(value):
            raise ActionError(_("'{name}' contains characters that are not allowed.", name=self.name))
        text = re.sub(r"\s+", " ", value).strip()
        if len(text) > self.max_len:
            raise ActionError(_("'{name}' is too long (at most {limit} characters).", name=self.name,
                                limit=self.max_len))
        if not text and self.required:
            raise ActionError(_("'{name}' must not be empty.", name=self.name))
        return text

    def describe(self, ctx):
        return dict(super().describe(ctx), max_length=self.max_len)


_HOST_RE = re.compile(r"^(?=.{1,253}$)([^\W_]([\w-]{0,61}[^\W_])?\.)*[^\W_]([\w-]{0,61}[^\W_])?$")


class Url(Param):
    """A web address: http(s) only, a real host name, no user:password@ part, no
    spaces. "github.com" becomes "https://github.com"."""
    kind = "url"
    MAX = 400

    def schema(self, ctx):
        return {"type": "string", "minLength": 3, "maxLength": self.MAX}

    def coerce(self, value, ctx):
        from urllib.parse import urlsplit
        if not isinstance(value, str) or not value.strip() or len(value) > self.MAX:
            raise ActionError(_("'{name}' must be a web address.", name=self.name))
        raw = value.strip()
        if re.search(r"\s", raw) or _CONTROL_RE.search(raw):
            raise ActionError(_("Invalid web address: {value}.", value=repr(value)))
        if "://" not in raw:
            raw = "https://" + raw
        try:
            parts = urlsplit(raw)
            host = parts.hostname or ""
            parts.port          # raises ValueError for a bad port
        except ValueError:
            raise ActionError(_("Invalid web address: {value}.", value=repr(value))) from None
        if parts.scheme.lower() not in ("http", "https") or "@" in parts.netloc or not _HOST_RE.match(host) \
                or ("." not in host and host != "localhost"):
            raise ActionError(_("Only http and https web addresses can be opened (got {value}).",
                                value=repr(value)))
        return raw


def _name_score(query_words, name):
    """2 = same words, 1 = every query word starts a word of the name (or vice
    versa for long words), 0 = no match."""
    name_words = words(name)
    if not name_words:
        return 0
    if query_words == name_words:
        return 2

    def hit(q):
        for w in name_words:
            if w == q or (len(q) >= 3 and w.startswith(q)) or (len(w) >= 5 and q.startswith(w)):
                return True
        return False

    return 1 if all(hit(q) for q in query_words) else 0


# what -> (invalid name, several matches, no match)
_RESOLVE_MESSAGES = {
    "application": (N_("Invalid application name: {text}."),
                    N_("'{name}' matches more than one application ({names}); write which one you mean."),
                    N_("Cannot find an installed application named '{name}'.")),
    "option": (N_("Invalid name: {text}."),
               N_("'{name}' matches more than one option ({names}); write which one you mean."),
               N_("Cannot find an option named '{name}'.")),
}


def resolve_option(text, options, what="option"):
    """Exactly one option or ActionError. `what` picks the messages ("application")."""
    invalid, several, missing = _RESOLVE_MESSAGES.get(what, _RESOLVE_MESSAGES["option"])
    raw = str(text).strip()
    raw = re.split(r"['’]", raw, maxsplit=1)[0]      # "Firefox'u" -> "Firefox"
    query = words(raw)
    if not query:
        raise ActionError(_(invalid, text=repr(text)))
    for opt in options:
        if fold(opt.value) == " ".join(query):
            return opt
    best, best_score = [], 0
    for opt in options:
        score = max((_name_score(query, n) for n in opt.names), default=0)
        if score > best_score:
            best, best_score = [opt], score
        elif score and score == best_score:
            best.append(opt)
    if best_score and len(best) == 1:
        return best[0]
    if len(best) > 1:
        names = ", ".join(o.shown() for o in best[:5])
        raise ActionError(_(several, name=raw, names=names))
    raise ActionError(_(missing, name=raw))


EXT_GROUPS = {
    "images": ["jpg", "jpeg", "png", "gif", "webp", "heic", "heif", "bmp", "tif", "tiff", "svg"],
    "videos": ["mp4", "mkv", "webm", "avi", "mov", "m4v", "mpg", "mpeg"],
    "audio": ["mp3", "flac", "ogg", "oga", "opus", "wav", "m4a", "aac"],
    "documents": ["pdf", "odt", "ods", "odp", "doc", "docx", "xls", "xlsx", "ppt", "pptx",
                  "rtf", "txt", "md", "epub"],
    "archives": ["zip", "tar", "gz", "tgz", "xz", "bz2", "7z", "rar", "zst"],
}
# For people: "there are no image files", uncounted.
_KIND_LABELS = {"images": N_("image files"), "videos": N_("video files"), "audio": N_("audio files"),
                "documents": N_("document files"), "archives": N_("archive files")}


def kind_label(ext):
    """An extension or group as an uncounted noun phrase: 'PDF files', 'image files'."""
    if ext in _KIND_LABELS:
        return _(_KIND_LABELS[ext])
    return _("{ext} files", ext=ext.upper())


def count_files(n, ext):
    """'1 PDF file', '3 image files'."""
    if ext == "images":
        return _n("{n} image file", "{n} image files", n)
    if ext == "videos":
        return _n("{n} video file", "{n} video files", n)
    if ext == "audio":
        return _n("{n} audio file", "{n} audio files", n)
    if ext == "documents":
        return _n("{n} document file", "{n} document files", n)
    if ext == "archives":
        return _n("{n} archive file", "{n} archive files", n)
    return _n("{n} {ext} file", "{n} {ext} files", n, ext=ext.upper())
_EXT_ALIASES = {
    "image": "images", "photo": "images", "photos": "images", "pictures": "images",
    "resim": "images", "resimler": "images", "foto": "images", "fotograf": "images",
    "fotograflar": "images", "video": "videos", "videolar": "videos", "film": "videos",
    "music": "audio", "muzik": "audio", "sarki": "audio", "ses": "audio",
    "document": "documents", "docs": "documents", "belge": "documents", "belgeler": "documents",
    "archive": "archives", "arsiv": "archives",
}
# Words a model might use for "every file". Never a valid extension.
_EXT_FORBIDDEN = {"all", "any", "every", "everything", "file", "files", "tum", "tumu", "hepsi",
                  "her", "hersey", "dosya", "dosyalar", "none", "null"}


class Extension(Param):
    """A file extension (pdf, jpg, ...) or a group name (images, videos, audio,
    documents, archives). Never a wildcard: there is no way to say "all files"."""
    kind = "extension"

    def schema(self, ctx):
        return {"type": "string", "pattern": "^[A-Za-z0-9]{1,10}$"}

    def coerce(self, value, ctx):
        if not isinstance(value, str):
            raise ActionError(_("A file extension is needed (e.g. pdf)."))
        raw = value.strip()
        raw = raw[1:] if raw.startswith(".") else raw
        if not re.fullmatch(r"[^\W_]{1,12}", raw):          # letters/digits only, no spaces or symbols
            raise ActionError(_("Invalid file type: {value} (e.g. pdf, jpg or images).", value=repr(value)))
        key = fold(raw).replace(" ", "")
        key = _EXT_ALIASES.get(key, key)
        if key in EXT_GROUPS:
            return key
        if key in _EXT_FORBIDDEN or not re.fullmatch(r"[a-z0-9]{1,10}", key):
            raise ActionError(_("A specific file type is needed (e.g. pdf, jpg or images); "
                                "nlsh never acts on all files at once."))
        return key

    def label(self, value, ctx):
        return kind_label(value)


def extensions_of(value):
    return EXT_GROUPS[value] if value in EXT_GROUPS else [value]


# "rapor.txt", "fatura.PDF'yi", "project.tar.gz" - but not "tar.gz files", "3.5" or "v1.2".
_FILE_NAME_RE = re.compile(r"(?<![\w.])([^\W_][\w.-]*?)\.([^\W_]{1,6})(?!\w)(?!\.\w)")
_KNOWN_EXTS = {e for group in EXT_GROUPS.values() for e in group}


# Web host names and abbreviations look like file names ("github.com", "e.g.") but are not.
_NOT_FILE_EXTS = {"com", "org", "net", "io", "gov", "edu", "info", "dev", "app", "co", "uk", "de", "eu"}


def named_files(text):
    """File names written in a request. Actions that handle every file of a type
    (by_type) cannot do what such a request asks for (one particular file)."""
    out = []
    for stem, ext in _FILE_NAME_RE.findall(str(text)):
        if not any(c.isalpha() for c in ext) or fold(stem) in _KNOWN_EXTS:
            continue
        if ext.lower() in _NOT_FILE_EXTS or stem.lower().startswith("www.") or (len(stem) == 1 and len(ext) == 1):
            continue
        out.append(f"{stem}.{ext}")
    return out


# The shell's working directory, which is never one of the known folders (folded forms).
_HERE_RE = re.compile(r"\b(this (folder|directory|dir)|current (folder|directory|dir)|here|"
                      r"bu (klasor|dizin)\w*|gecerli (klasor|dizin)\w*|bulundugum (klasor|dizin)\w*|"
                      r"burada\w*|buradaki\w*)\b")


def mentions_here(text):
    """Does the request speak of the current directory ("this folder", "bu klasördeki")?"""
    return bool(_HERE_RE.search(fold(text)))


# Terminal rules (0.5.0): `ai <sentence>` typed in a shell uses the window's prompt; these
# words in a request whose pick could be shell work make it fall through to a shell
# command. Folded (lower-case, no diacritics) English and Turkish. Measured on
# eval/actions.toml, eval/actions_routing_holdout.toml and eval/cases.toml (README).
SHELL_WORDS = {
    "navigate": re.compile(r"\b(cd|go (in)?to|go into|take me (in)?to|switch to|change (in)?to|navigate|move into|"
                           r"get into|jump to|enter|gir|girelim|girin|git|gidelim|gidin|gec|gecelim|gecin|geciver|"
                           r"icine)\b"),
    "create": re.compile(r"\b(create|make|new|mkdir|touch|olustur\w*|yeni|yarat\w*|yap)\b"),
    "list": re.compile(r"\b(list\w*|ls|contents?|whats in|what s in|what is in|which files|files in|find|search|"
                       r"neler var|ne var|hangi dosya\w*|dosyalari\w*|dosyalarin\w*|icerig\w*|icindekiler\w*|"
                       r"bul|ara)\b"),
    "measure": re.compile(r"\b(size|how big|how large|count|boyut\w*|kapl\w*|ne kadar yer|say\w*)\b"),
    "process": re.compile(r"\b(process\w*|islem\w*|surec\w*|kill|pkill|pid)\b"),
    "web": re.compile(r"\b(web\w*|internet\w*|online|google\w*|browser\w*|tarayici\w*|duckduckgo|bing|"
                      r"wikipedia\w*|cevrimici)\b"),
}


def shell_words(text, kinds):
    """The kinds of shell work (keys of SHELL_WORDS) the request speaks of."""
    folded = fold(text)
    return [k for k in kinds if SHELL_WORDS[k].search(folded)]


# --- steps and runners -------------------------------------------------------------

class Step:
    """argv to execute, a file operation ("move"/"copy") that never overwrites, or
    `call`: a function of nlsh itself (saving its own state, e.g. a reminder) with
    `label` for people. A RecordingRunner records a call without making it."""

    def __init__(self, argv=None, op=None, src=None, dst=None, launch=False, call=None, label=None):
        if argv is not None and (not argv or not all(isinstance(a, str) for a in argv)):
            raise ValueError("argv must be a non-empty list of strings")
        self.argv = list(argv) if argv is not None else None
        self.op, self.src, self.dst = op, src, dst
        self.launch = launch     # starts a GUI program: detach, no output capture
        self.call = call         # callable() -> None; raises OSError / ActionError
        self.label = label
        self.meta = {}           # what an action's after() hook needs to know (e.g. a reminder's id)
        if call is not None:
            self.op = "call"

    def display(self):
        if self.argv is not None:
            return shlex.join(self.argv)
        if self.op == "call":
            return _("(nlsh) {what}", what=self.label or "")
        src, dst = shlex.quote(self.src), shlex.quote(self.dst)
        if self.op == "move":
            return _("(nlsh, move without overwriting) {src} -> {dst}", src=src, dst=dst)
        if self.op == "copy":
            return _("(nlsh, copy without overwriting) {src} -> {dst}", src=src, dst=dst)
        return f"(nlsh, {self.op}) {src} -> {dst}"

    def as_dict(self):
        if self.argv is not None:
            return {"argv": self.argv, "launch": self.launch, "display": self.display()}
        if self.op == "call":
            return {"op": "call", "display": self.display()}
        return {"op": self.op, "src": self.src, "dst": self.dst, "display": self.display()}

    def __repr__(self):
        return f"Step({self.display()})"


# Only these variables from a frontend may reach launched programs.
LAUNCH_ENV_KEYS = ("WAYLAND_DISPLAY", "DISPLAY", "XAUTHORITY", "XDG_ACTIVATION_TOKEN", "DESKTOP_STARTUP_ID")


def filter_launch_env(env):
    if not isinstance(env, dict):
        return {}
    return {k: v for k, v in env.items()
            if k in LAUNCH_ENV_KEYS and isinstance(v, str) and len(v) < 4096 and "\0" not in v}


def _move_noreplace(src, dst):
    """Rename without ever replacing dst: link()+unlink() on the same file system
    (link fails with EEXIST), exclusive-create copy otherwise."""
    try:
        os.link(src, dst, follow_symlinks=False)
    except FileExistsError:
        raise
    except OSError as exc:
        if exc.errno not in (errno.EXDEV, errno.EPERM, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EMLINK):
            raise
        _copy_noreplace(src, dst)
    os.unlink(src)


def _copy_noreplace(src, dst):
    with open(src, "rb") as fin:
        try:
            fout = open(dst, "xb")
        except FileExistsError:
            raise
        try:
            with fout:
                shutil.copyfileobj(fin, fout, 1 << 20)
        except BaseException:
            try:
                os.unlink(dst)
            except OSError:
                pass
            raise
    try:
        shutil.copystat(src, dst)
    except OSError:
        pass


# Windows (0.7.0): console tools (schtasks, shutdown, powershell) run without a console window of
# their own, also from a frontend that has none (pythonw). Nothing is passed on other systems.
_NO_WINDOW = {"creationflags": 0x08000000} if os.name == "nt" else {}      # CREATE_NO_WINDOW


class SystemRunner:
    """Executes steps for real. Queries are read-only lookups used while planning."""

    def __init__(self, timeout=20.0, scope=None):
        self.timeout = timeout
        # Wrap GUI launches in their own systemd scope when running as a systemd
        # service, so stopping/restarting nlshd never kills programs it started.
        if scope is None:
            scope = bool(os.environ.get("INVOCATION_ID")) and shutil.which("systemd-run") is not None
        self.scope = scope

    def _env(self, extra=None):
        env = dict(os.environ)
        for key in ("LISTEN_FDS", "LISTEN_PID", "LISTEN_FDNAMES", "NOTIFY_SOCKET"):
            env.pop(key, None)
        env.update(extra or {})
        return env

    def query(self, argv, timeout=5.0):
        try:
            proc = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                                  env=self._env({"LC_ALL": "C.UTF-8"}), **_NO_WINDOW)
        except FileNotFoundError:
            return 127, "", _("program not found: {program}", program=argv[0])
        except (OSError, subprocess.SubprocessError) as exc:
            return 1, "", str(exc)
        return (proc.returncode, proc.stdout.decode("utf-8", "replace"),
                proc.stderr.decode("utf-8", "replace"))

    @staticmethod
    def which(program):
        return shutil.which(program)

    def wrap(self, step):
        """The argv that really runs (systemd-run scope for launches when applicable)."""
        if step.launch and self.scope:
            return ["systemd-run", "--user", "--scope", "--collect", "--quiet", "--"] + step.argv
        return step.argv

    def execute(self, step, env=None, timeout=None):
        timeout = self.timeout if timeout is None else timeout
        if step.op == "call":
            try:
                step.call()
            except ActionError as exc:
                return 1, "", str(exc)
            except OSError as exc:
                return 1, "", exc.strerror or str(exc)
            return 0, "", ""
        if step.argv is None:
            try:
                if step.op == "move":
                    _move_noreplace(step.src, step.dst)
                elif step.op == "copy":
                    _copy_noreplace(step.src, step.dst)
                else:
                    return 1, "", _("unknown operation: {op}", op=step.op)
            except FileExistsError:
                return errno.EEXIST, "", _("a file with the same name is already there")
            except OSError as exc:
                return 1, "", exc.strerror or str(exc)
            return 0, "", ""
        argv = self.wrap(step)
        try:
            if step.launch and os.name == "nt":
                # Windows (0.7.0; user-defined actions with launch = true): the GUI program itself is
                # started detached and never waited for.
                subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, env=self._env(env), close_fds=True,
                                 creationflags=0x00000008 | 0x00000200)   # DETACHED_PROCESS | NEW_PROCESS_GROUP
                return 0, "", ""
            if step.launch:
                # The launcher (gio) exits right after spawning the program; the program
                # must not inherit our pipes, or waiting would last as long as it runs.
                with tempfile.TemporaryFile() as err:
                    proc = subprocess.run(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                          stderr=err, timeout=timeout, env=self._env(env),
                                          start_new_session=True)
                    err.seek(0)
                    return proc.returncode, "", err.read(4000).decode("utf-8", "replace")
            proc = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=timeout,
                                  env=self._env(env), **_NO_WINDOW)
        except FileNotFoundError:
            return 127, "", _("program not found: {program}", program=argv[0])
        except subprocess.TimeoutExpired:
            return 124, "", _("did not finish in {seconds} seconds", seconds=f"{timeout:g}")
        except (OSError, subprocess.SubprocessError) as exc:
            return 1, "", str(exc)
        return (proc.returncode, proc.stdout.decode("utf-8", "replace"),
                proc.stderr.decode("utf-8", "replace"))


class RecordingRunner:
    """Records what would run; changes nothing. `answers` maps an argv tuple (or a
    prefix tuple) to (rc, stdout, stderr) for queries and executions."""

    def __init__(self, answers=None, log_path=None, scope=False, missing=()):
        self.answers = dict(answers or {})
        self.calls = []                 # [("query"|"execute", argv-or-step-dict)]
        self.log_path = log_path
        self.scope = scope
        self.missing = set(missing)     # programs which() does not find
        self.lock = threading.Lock()

    def which(self, program):
        return None if program in self.missing else "/usr/bin/" + program

    def _answer(self, argv):
        key = tuple(argv)
        for n in range(len(key), 0, -1):
            if key[:n] in self.answers:
                return tuple(self.answers[key[:n]])
        return 0, "", ""

    def _record(self, kind, payload):
        with self.lock:
            self.calls.append((kind, payload))
            if self.log_path:
                with open(self.log_path, "a", encoding="utf-8") as fh:
                    fh.write(json.dumps({"kind": kind, "payload": payload}, ensure_ascii=False) + "\n")

    def query(self, argv, timeout=5.0):
        self._record("query", list(argv))
        return self._answer(argv)

    def wrap(self, step):
        if step.launch and self.scope:
            return ["systemd-run", "--user", "--scope", "--collect", "--quiet", "--"] + step.argv
        return step.argv

    def execute(self, step, env=None, timeout=None):
        payload = step.as_dict()
        if step.argv is not None:
            payload["argv"] = self.wrap(step)
        if env:
            payload["env"] = dict(env)
        self._record("execute", payload)
        if step.argv is None:
            return 0, "", ""
        return self._answer(self.wrap(step))

    def executed(self):
        return [p.get("argv") or (("call", p["display"]) if p["op"] == "call" else (p["op"], p["src"], p["dst"]))
                for k, p in self.calls if k == "execute"]


# Canned answers so dry runs and test daemons can plan actions that read state first.
DEFAULT_QUERY_ANSWERS = {
    ("gsettings", "get", "org.gnome.desktop.interface", "gtk-theme"): (0, "'Yaru'\n", ""),
    ("gsettings", "get", "org.gnome.desktop.interface", "color-scheme"): (0, "'default'\n", ""),
    ("gdbus", "call", "--session", "--dest", "org.gnome.SettingsDaemon.Power"): (0, "(<50>,)\n", ""),
}


def runner_from_env(environ=None):
    """NLSH_TEST_RUNNER_LOG=<file>: record instead of executing (tests only)."""
    environ = os.environ if environ is None else environ
    log = environ.get("NLSH_TEST_RUNNER_LOG")
    if log:
        return RecordingRunner(DEFAULT_QUERY_ANSWERS, log_path=log)
    return SystemRunner()


# --- actions ------------------------------------------------------------------------

_PLACEHOLDER = re.compile(r"\{(\w+)(?:\|([^|{}]*)\|([^|{}]*))?\}")


def render_argv(template, params):
    """argv template -> argv. "{p}" is the validated value of p; "{p|a|b}" is a if
    the bool p is true, else b. A placeholder fills (part of) exactly one argv
    element; values are never split or passed through a shell."""
    out = []
    for elem in template:
        def sub(m):
            name, if_true, if_false = m.groups()
            value = params[name]
            if if_true is not None:
                if not isinstance(value, bool):
                    raise ValueError(f"{name} is not a bool")
                return if_true if value else if_false
            if isinstance(value, bool):
                return "true" if value else "false"
            return str(value)
        out.append(_PLACEHOLDER.sub(sub, elem))
    return out


CHANGE = "change"      # changes something (argv / plan)
INFO = "info"          # only reads and answers (answer); never changes anything
BUILTIN = "built-in"


def render_text(template, params, param_defs, ctx):
    """A plugin's preview/done text: "{p}" is the label of p's value, "{p|a|b}" is a
    if the bool p is true, else b. Unknown names stay as they are."""
    labels = {p.name: p for p in param_defs}

    def sub(m):
        name, if_true, if_false = m.groups()
        if name not in params or name not in labels:
            return m.group(0)
        value = params[name]
        if if_true is not None:
            return if_true if value else if_false
        return labels[name].label(value, ctx)
    return _PLACEHOLDER.sub(sub, template)


class Action:
    """title, description, preview/done templates, mechanism and verified are English
    messages marked with N_() (shown translated); `prompt` is what the model is told
    about the action (fixed text, never translated; the description by default).

    Exactly one of: `argv` (templates), `plan(params, ctx, runner) -> [Step]`, or
    `answer(params, ctx, runner) -> text` (an INFO action: read-only).

    Undo (nlsh/journal.py): `before(params, ctx, runner) -> state` reads what the
    action is about to change (read-only queries); `after(params, ctx, state, result,
    steps) -> state` may refine it from what really ran (which files were moved); and
    `revert(state, ctx, runner) -> ([Step], note)` builds the steps that put it back,
    validating everything it reads from the journal (note: extra preview text)."""

    def __init__(self, id, title, description, params=(), risk=SAFE, preview="", done="",
                 argv=None, plan=None, check=None, launch=False, mechanism="", verified="", prompt=None,
                 by_type=False, answer=None, before=None, after=None, revert=None, source=BUILTIN,
                 texts=None, terminal_rule=None, veto=None):
        if risk not in RISKS:
            raise ValueError(risk)
        if sum(x is not None for x in (argv, plan, answer)) != 1:
            raise ValueError(f"{id}: exactly one of argv / plan / answer")
        self.id = id
        self._title = title                 # short
        self._description = description     # for people (nlsh actions)
        self.prompt_text = description if prompt is None else prompt    # for the model
        self.params = list(params)
        self.risk = risk
        self._preview = preview             # str template or callable(params, ctx)
        self._done = done
        self.argv = argv                    # [argv template, ...]
        self._plan = plan                   # callable(params, ctx, runner) -> [Step]
        self.check = check                  # callable(params, ctx): cross-parameter rules
        self.launch = launch
        self._mechanism = mechanism         # how it is done, for docs
        self._verified = verified           # how sure we are, for docs
        self.by_type = by_type              # handles every file of one type (never one named file)
        # terminal_rule(params, request text) -> True when, typed in a shell, the request is shell work
        # (nlsh/act.py TERMINAL_MODE); veto(params, text) -> reason the pick does not fit, or None.
        self.terminal_rule = terminal_rule
        self.veto = veto
        self._answer = answer
        self.kind = INFO if answer is not None else CHANGE
        self.before, self.after, self.revert = before, after, revert
        self.source = source                # BUILTIN or the plugin file it came from
        # Plugins bring their own texts for people: {"title": {"en": .., "tr": ..}, ...}
        self._texts = texts or {}

    def _own(self, key, msgid):
        own = self._texts.get(key)
        if own:
            return own.get(i18n.language()) or own.get(i18n.SOURCE) or next(iter(own.values()))
        return _(msgid) if msgid else ""

    title = property(lambda self: self._own("title", self._title))
    description = property(lambda self: self._own("description", self._description))
    mechanism = property(lambda self: _(self._mechanism) if self._mechanism else "")
    verified = property(lambda self: _(self._verified) if self._verified else "")
    reversible = property(lambda self: self.revert is not None)

    def _text(self, template, params, ctx):
        if callable(template):
            return template(params, ctx)
        labels = {p.name: p.label(params[p.name], ctx) for p in self.params if p.name in params}
        return _(template, **labels)

    def preview(self, params, ctx):
        if "preview" in self._texts:
            return render_text(self._own("preview", ""), params, self.params, ctx)
        return self._text(self._preview, params, ctx)

    def done(self, params, ctx):
        if "done" in self._texts:
            return render_text(self._own("done", ""), params, self.params, ctx)
        return self._text(self._done, params, ctx) if self._done else _("Done.")

    def answer(self, params, ctx, runner):
        """INFO actions: the short answer for people (UI language)."""
        return self._answer(params, ctx, runner)

    def plan(self, params, ctx, runner):
        if self.kind == INFO:
            return []
        if self._plan is not None:
            steps = self._plan(params, ctx, runner)
        else:
            steps = [Step(render_argv(t, params), launch=self.launch) for t in self.argv]
        if not steps:
            raise ActionError(_("Nothing to do."))
        return steps

    def schema(self, ctx):
        props = {p.name: p.schema(ctx) for p in self.params}
        return {"type": "object",
                "properties": {"action": {"const": self.id},
                               "params": {"type": "object", "properties": props,
                                          "required": [p.name for p in self.params if p.required],
                                          "additionalProperties": False}},
                "required": ["action", "params"], "additionalProperties": False}

    def describe(self, ctx):
        return {"id": self.id, "title": self.title, "description": self.description, "risk": self.risk,
                "kind": self.kind, "reversible": self.reversible, "source": self.source,
                "params": [p.describe(ctx) for p in self.params],
                "mechanism": self.mechanism, "verified": self.verified}


NONE_ID = "none"


MAX_CHAIN = 3


class Registry:
    """The built-in actions of a backend plus, optionally, user-defined ones:
    `extra()` returns (signature, [Action], [error text]) and is asked again by
    refresh() (each request), so edited plugin files apply without a restart.
    `platform` is how the selector prompt names the desktop (nlsh/act.py)."""

    def __init__(self, actions, extra=None, platform="Ubuntu (GNOME)"):
        self.builtin = {}
        for action in actions:
            if action.id in self.builtin or action.id == NONE_ID:
                raise ValueError(f"duplicate action id {action.id}")
            self.builtin[action.id] = action
        self.actions = dict(self.builtin)
        self.platform = platform
        self._extra = extra
        self._signature = None
        self.errors = []                    # problems of the user-defined actions (doctor)
        self._lock = threading.Lock()
        self.refresh()

    def refresh(self):
        if self._extra is None:
            return
        with self._lock:
            signature, extra, errors = self._extra(set(self.builtin), self._signature)
            if signature == self._signature:
                return
            actions = dict(self.builtin)
            for action in extra:
                actions[action.id] = action
            self.actions, self.errors, self._signature = actions, list(errors), signature

    def __iter__(self):
        return iter(list(self.actions.values()))

    def get(self, action_id):
        return self.actions.get(action_id)

    def validate(self, action_id, params, ctx):
        """(Action, validated params) or ActionError. Strict: unknown ids, unknown or
        missing parameters, wrong types and out-of-range values are all refused."""
        if not isinstance(action_id, str) or action_id not in self.actions:
            raise ActionError(_("Unknown action: {action}.", action=repr(action_id)))
        action = self.actions[action_id]
        if params is None:
            params = {}
        if not isinstance(params, dict):
            raise ActionError(_("The action parameters must be an object."))
        known = {p.name for p in action.params}
        extra = sorted(k for k in params if k not in known)
        if extra:
            raise ActionError(_n("Unknown parameter for '{action}': {names}.",
                                 "Unknown parameters for '{action}': {names}.", len(extra),
                                 action=action.title, names=", ".join(extra)))
        clean = {}
        for p in action.params:
            if p.name not in params or params[p.name] is None:
                if p.required:
                    raise ActionError(_("'{action}' needs '{param}'.", action=action.title, param=p.name))
                clean[p.name] = p.default
                continue
            clean[p.name] = p.coerce(params[p.name], ctx)
        if action.check is not None:
            action.check(clean, ctx)
        return action, clean

    @staticmethod
    def _none_schema():
        return {"type": "object",
                "properties": {"action": {"const": NONE_ID},
                               "params": {"type": "object", "properties": {}, "additionalProperties": False}},
                "required": ["action", "params"], "additionalProperties": False}

    def schema(self, ctx):
        """JSON schema the model's reply must follow: {"action": id, "params": {...}},
        one alternative per action plus "none"."""
        alts = [a.schema(ctx) for a in self]
        alts.append(self._none_schema())
        return {"anyOf": alts}

    def chain_schema(self, ctx, max_steps=MAX_CHAIN):
        """For a request that asks for several things: {"actions": [step, ...]} with
        1..max_steps steps, each one of the alternatives of schema()."""
        return {"type": "object",
                "properties": {"actions": {"type": "array", "minItems": 1, "maxItems": max_steps,
                                           "items": self.schema(ctx)}},
                "required": ["actions"], "additionalProperties": False}

    def catalogue(self, ctx):
        return [a.describe(ctx) for a in self]


def execute_plan(steps, runner, env=None):
    """Runs steps in order; stops at the first failure. A file operation whose target
    appeared meanwhile is skipped (never overwritten) and reported."""
    results, skipped = [], []
    for step in steps:
        rc, out, err = runner.execute(step, env=env if step.launch else None)
        entry = dict(step.as_dict(), rc=rc)
        if step.argv is not None and hasattr(runner, "wrap"):
            entry["argv"] = runner.wrap(step)
        if err.strip():
            entry["stderr"] = err.strip()[-500:]
        results.append(entry)
        if rc == errno.EEXIST and step.argv is None:
            skipped.append(os.path.basename(step.dst))
            continue
        if rc != 0:
            return {"ok": False, "steps": results, "skipped": skipped,
                    "error": _failure_text(step, rc, err)}
    return {"ok": True, "steps": results, "skipped": skipped, "error": ""}


def _failure_text(step, rc, err):
    lines = [ln.strip() for ln in (err or "").splitlines() if ln.strip()]
    detail = lines[-1] if lines else _("exit status {rc}", rc=rc)
    detail = re.sub(r"^GDBus\.Error:[\w.]+:\s*", "", detail)[:240]
    if rc == 127:
        return detail + " " + _("(the program this action needs is not installed)")
    return detail
