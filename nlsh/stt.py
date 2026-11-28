"""Speech to text for voice control (0.6.0).

nlsh stays standard-library Python: the recogniser is an optional external
program that nlsh runs as a subprocess, once per utterance, with a multilingual
Whisper model (English and Turkish, offline once downloaded):

  sherpa-onnx  `sherpa-onnx-offline` with the Whisper small model exported to ONNX
               (int8). What `ai voice setup` (nlsh/voicesetup.py) downloads, after
               asking, into its own per-user directory (voice_home()).
  whisper.cpp  `whisper-cli` with a ggml Whisper model: supported when you bring
               it yourself (voice_engine = its path, voice_model = the .bin file),
               e.g. from a distribution package. Measured as the alternative
               (docs/VOICE.md): as accurate, but about twice as slow with language
               detection, and much slower on fewer cores.

    engine = from_config(cfg)            # VoiceError when it is not set up
    t = engine.transcribe(pcm, "auto")   # Transcript(text, language, seconds)
"""

import glob
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time

from .audio import write_wav
from .i18n import N_, _

WINDOWS = sys.platform == "win32"
_SUFFIX = ".exe" if WINDOWS else ""
SHERPA, WHISPER_CPP = "sherpa-onnx", "whisper.cpp"
PROGRAMS = {SHERPA: "sherpa-onnx-offline" + _SUFFIX, WHISPER_CPP: "whisper-cli" + _SUFFIX}
LANGUAGES = ("auto", "en", "tr")
# With "auto", a language outside these is taken as a misdetection (short clips) and the
# clip is transcribed again in the user-interface language.
EXPECTED = ("en", "tr")


class VoiceError(Exception):
    """User-facing (already translated)."""


class ModelFile:
    """One file of a model: size, and the checksum its publisher shows for it
    (Hugging Face: the Git LFS SHA-256, or the git blob SHA-1 for small files)."""

    def __init__(self, name, size, sha256=None, git_sha1=None):
        self.name, self.size, self.sha256, self.git_sha1 = name, size, sha256, git_sha1


class Model:
    def __init__(self, name, repo, commit, files, ram_mb, note):
        self.name, self.repo, self.commit, self.files = name, repo, commit, files
        self.ram_mb, self.note = ram_mb, note

    @property
    def size(self):
        return sum(f.size for f in self.files)

    def url(self, file):
        return f"https://huggingface.co/{self.repo}/resolve/{self.commit}/{file}"


# The sherpa-onnx exports of OpenAI's Whisper (int8), at fixed commits; sizes and checksums
# from the Hugging Face API (checked against the downloaded files). ram_mb: peak memory of
# sherpa-onnx-offline on the eval clips (docs/VOICE.md).
_TOKENS = ModelFile("tokens.txt", 816730, git_sha1="a4edf0b719c10d28cd83f8c294449f99ff5d5dc0")  # same file in both
MODELS = {m.name: m for m in (
    Model("small", "csukuangfj/sherpa-onnx-whisper-small", "8f3c18b358db4d1f2fc1eae49d75cd20989e4309",
          [ModelFile("small-encoder.int8.onnx", 112442483,
                     "4cbe7b22fa9026b843b60a68640c747de05bafb1a11b57edc0e66c232d9f33a9"),
           ModelFile("small-decoder.int8.onnx", 262226114,
                     "acad50b5c782696e91b55914cc5ab4f756f1532f76e22aa6fc615f39fb69a8ee"),
           ModelFile("small-tokens.txt", _TOKENS.size, git_sha1=_TOKENS.git_sha1)],
          700, N_("the default: English and Turkish")),
    Model("base", "csukuangfj/sherpa-onnx-whisper-base", "bb53ee204431c90d314c1cc08d28d23e5b7927cc",
          [ModelFile("base-encoder.int8.onnx", 29120534,
                     "0b8fb1304b6109976038efff5ace81720e00386f3ff6b54ee8c75291ca0a1e11"),
           ModelFile("base-decoder.int8.onnx", 130672026,
                     "9759d217388a01b3a4c7c15533201067b48ae819c4daafc8624e64b9409dc02d"),
           ModelFile("base-tokens.txt", _TOKENS.size, git_sha1=_TOKENS.git_sha1)],
          330, N_("faster and smaller, but weak in Turkish")),
)}
DEFAULT_MODEL = "small"

# Whisper's usual output for silence or noise (subtitle credits it learnt from videos):
# never a request. Whole-text matches, and phrases that make the whole text void.
_NOISE_RE = re.compile(r"^\s*(\[[^\]]*\]|\([^)]*\)|\*[^*]*\*)\s*$")
_HALLUCINATIONS = {"thank you", "thanks for watching", "thank you for watching", "you", "bye",
                   "altyazı mk", "altyazi mk", "teşekkürler", "teşekkür ederim"}
_HALLUCINATION_PARTS = ("izlediğiniz için teşekkür", "abone olmayı unutmayın", "altyazı m k", "subtitles by",
                        "thanks for watching", "thank you for watching")


def voice_home(environ=None):
    """Where `ai voice setup` puts the engine and the models (their own directory:
    ~/.local/share/nlsh is replaced by every install.sh run)."""
    env = os.environ if environ is None else environ
    if env.get("NLSH_VOICE_HOME"):
        return env["NLSH_VOICE_HOME"]
    if WINDOWS:
        base = env.get("LOCALAPPDATA") or os.path.join(os.path.expanduser("~"), "AppData", "Local")
        return os.path.join(base, "nlsh-voice")
    base = env.get("XDG_DATA_HOME") or os.path.join(env.get("HOME") or os.path.expanduser("~"), ".local", "share")
    return os.path.join(base, "nlsh-voice")


def kind_of(program):
    """Which engine a program is, by its name (None: neither)."""
    name = os.path.basename(program or "").lower()
    if name.startswith("sherpa-onnx"):
        return SHERPA
    if name.startswith("whisper-cli") or name.startswith("whisper-"):
        return WHISPER_CPP
    return None


def installed_engines(home=None):
    """Engine programs under voice_home()/engine (what `ai voice setup` unpacked), newest
    release directory first."""
    root = os.path.join(home or voice_home(), "engine")
    found = []
    try:
        releases = sorted(os.listdir(root), reverse=True)
    except OSError:
        return []
    for release in releases:
        for program in PROGRAMS.values():
            for pattern in ("*", "*/bin", "*/*/bin", "*/Release"):
                hits = sorted(glob.glob(os.path.join(root, release, pattern, program)))
                hits += [os.path.join(root, release, program)] if os.path.isfile(
                    os.path.join(root, release, program)) else []
                if hits:
                    found.append(hits[0])
                    break
    return list(dict.fromkeys(found))


def find_engine(setting="", home=None, which=shutil.which):
    """The program to run: the voice_engine setting (a path or a program name), else the
    one `ai voice setup` installed, else sherpa-onnx-offline or whisper-cli on PATH.
    None if there is none."""
    setting = (setting or "").strip()
    if setting:
        path = os.path.expanduser(setting)
        if os.path.isfile(path):
            return path
        return which(setting)
    installed = installed_engines(home)
    if installed:
        return installed[0]
    for program in PROGRAMS.values():
        found = which(program)
        if found:
            return found
    return None


def model_path(setting="", home=None):
    """The model for the voice_model setting: a known name (MODELS, a directory under
    voice_home()/models), or a path (a sherpa-onnx model directory, or a ggml file for
    whisper.cpp)."""
    setting = (setting or DEFAULT_MODEL).strip()
    if setting in MODELS:
        return os.path.join(home or voice_home(), "models", "whisper-" + setting)
    return os.path.expanduser(setting)


def sherpa_files(directory):
    """(encoder, decoder, tokens) of a sherpa-onnx Whisper model directory, or None.
    int8 files are preferred when both kinds are there."""
    def pick(pattern):
        hits = sorted(glob.glob(os.path.join(directory, pattern)))
        int8 = [h for h in hits if ".int8." in h]
        return (int8 or hits or [None])[0]
    files = (pick("*encoder*.onnx"), pick("*decoder*.onnx"), pick("*tokens.txt"))
    return files if all(files) else None


def find_model(setting="", home=None, kind=SHERPA):
    path = model_path(setting, home)
    if kind == WHISPER_CPP:
        return path if os.path.isfile(path) else None
    return path if os.path.isdir(path) and sherpa_files(path) else None


class Transcript:
    def __init__(self, text, language, seconds, retried=False):
        self.text = text
        self.language = language
        self.seconds = seconds
        self.retried = retried

    def as_dict(self):
        return {"text": self.text, "language": self.language, "seconds": round(self.seconds, 3),
                "retried": self.retried}


def clean(text):
    """The recognised sentence, or "" for silence markers and Whisper's stock phrases."""
    text = " ".join((text or "").split())
    parts = [p for p in re.split(r"(\[[^\]]*\]|\([^)]*\))", text) if p and not _NOISE_RE.match(p)]
    text = " ".join(" ".join(parts).split())
    folded = " ".join(re.sub(r"[^\w\s]", " ", text.replace("İ", "i").lower()).split())
    if not folded or folded in _HALLUCINATIONS or any(p in folded for p in _HALLUCINATION_PARTS):
        return ""
    return text


def default_threads():
    return max(1, min(4, os.cpu_count() or 1))


class Engine:
    """A recogniser program run once per utterance. Subclasses build the command line
    and read the result."""

    kind = None

    def __init__(self, exe, model, threads=None, timeout=120.0, run=subprocess.run):
        self.exe = exe
        self.model = model
        self.threads = threads or default_threads()
        self.timeout = timeout
        self._run = run

    def _call(self, argv):
        kw = {"creationflags": subprocess.CREATE_NO_WINDOW} if WINDOWS else {}
        try:
            proc = self._run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=self.timeout, **kw)
        except FileNotFoundError:
            raise VoiceError(_("The speech engine was not found: {path}", path=self.exe)) from None
        except subprocess.TimeoutExpired:
            raise VoiceError(_("The speech engine did not finish in {seconds} seconds.",
                               seconds=f"{self.timeout:g}")) from None
        except OSError as exc:
            raise VoiceError(_("Cannot run the speech engine ({path}): {error}", path=self.exe, error=exc)) from None
        decode = (lambda b: b.decode("utf-8", "replace") if isinstance(b, bytes) else b or "")
        return proc.returncode, decode(proc.stdout), decode(proc.stderr)

    def _once(self, pcm, language):
        """(text, detected language) of one run. Raises VoiceError."""
        raise NotImplementedError

    def transcribe(self, pcm, language="auto", fallback="en"):
        """Transcript of 16 kHz mono 16-bit PCM. language: auto | en | tr. Raises VoiceError."""
        started = time.monotonic()
        text, detected = self._once(pcm, language)
        retried = False
        if language == "auto" and detected not in EXPECTED and fallback in EXPECTED:
            text, detected = self._once(pcm, fallback)
            retried = True
        return Transcript(clean(text), detected, time.monotonic() - started, retried)

    def version(self):
        """(it starts, a short description) - without transcribing anything."""
        rc, out, err = self._call(self.version_argv())
        if rc != 0:
            return False, engine_failure(rc, err + out, self.kind)
        return True, self.describe(out + err)

    def version_argv(self):
        raise NotImplementedError

    def describe(self, output):
        return ""


class SherpaOnnx(Engine):
    """sherpa-onnx-offline with a Whisper model directory (encoder, decoder, tokens).
    Prints one JSON line per file on standard output: {"lang": .., "text": .., ...}."""

    kind = SHERPA

    def argv(self, wav, language):
        files = sherpa_files(self.model)
        if files is None:
            raise VoiceError(_("The speech model was not found ({path}). To download it: ai voice setup",
                               path=self.model))
        encoder, decoder, tokens = files
        return [self.exe, f"--whisper-encoder={encoder}", f"--whisper-decoder={decoder}", f"--tokens={tokens}",
                f"--num-threads={self.threads}", "--model-type=whisper",
                "--whisper-language=" + ("" if language == "auto" else language),
                "--whisper-tail-paddings=300", wav]

    def _once(self, pcm, language):
        with tempfile.TemporaryDirectory(prefix="nlsh-voice-") as tmp:
            wav = os.path.join(tmp, "speech.wav")
            write_wav(wav, pcm)
            rc, out, err = self._call(self.argv(wav, language))
        if rc != 0:
            raise VoiceError(engine_failure(rc, err, self.kind))
        for line in reversed(out.splitlines()):
            line = line.strip()
            if line.startswith("{"):
                try:
                    data = json.loads(line)
                except ValueError:
                    break
                return str(data.get("text") or "").strip(), data.get("lang") or language
        raise VoiceError(_("The speech engine gave no result."))

    def version_argv(self):
        return [self.exe, "--help"]

    def describe(self, output):
        return "sherpa-onnx"


class WhisperCli(Engine):
    """whisper.cpp's whisper-cli with a ggml model file; the result is read from its
    JSON output (-oj). Its decoding defaults are kept (beam search, 5 beams). A
    shortened audio context (-ac), faster for short clips, was measured and rejected:
    it made Turkish clips repeat and garble."""

    kind = WHISPER_CPP

    def argv(self, wav, language, base):
        return [self.exe, "-m", self.model, "-f", wav, "-l", language, "-t", str(self.threads),
                "-nt", "-np", "-oj", "-of", base]

    def _once(self, pcm, language):
        with tempfile.TemporaryDirectory(prefix="nlsh-voice-") as tmp:
            wav = os.path.join(tmp, "speech.wav")
            write_wav(wav, pcm)
            base = os.path.join(tmp, "result")
            rc, out, err = self._call(self.argv(wav, language, base))
            if rc != 0:
                raise VoiceError(engine_failure(rc, err, self.kind))
            try:
                with open(base + ".json", encoding="utf-8") as fh:
                    data = json.load(fh)
                text = "".join(s.get("text", "") for s in data.get("transcription") or [])
                detected = (data.get("result") or {}).get("language") or language
            except (OSError, ValueError, AttributeError):
                text, detected = out, language        # older builds: the text is on standard output
            return text.strip(), detected

    def version_argv(self):
        return [self.exe, "--version"]

    def describe(self, output):
        return next((ln.strip() for ln in output.splitlines() if "version" in ln.lower()), "")


ENGINES = {SHERPA: SherpaOnnx, WHISPER_CPP: WhisperCli}

# Windows: STATUS_DLL_NOT_FOUND (a DLL the program needs is missing).
_DLL_NOT_FOUND = (0xC0000135, -1073741515)


def engine_failure(rc, stderr, kind=SHERPA):
    """A user-facing explanation of a failed engine run."""
    if rc in _DLL_NOT_FOUND:
        if kind == WHISPER_CPP:
            return _("The speech engine cannot start: a DLL is missing. whisper.cpp needs the Microsoft Visual C++ "
                     "Redistributable (x64); install it from Microsoft (https://aka.ms/vs/17/release/vc_redist.x64.exe), "
                     "then try again.")
        return _("The speech engine cannot start: a DLL next to it is missing. Install it again: ai voice setup")
    if "libgomp" in stderr:
        return _("The speech engine cannot start: libgomp.so.1 is missing (sudo apt install libgomp1).")
    lines = [ln.strip() for ln in (stderr or "").splitlines() if ln.strip() and "load_backend" not in ln]
    detail = lines[-1][:300] if lines else _("exit status {rc}", rc=rc)
    detail = re.sub(r"^\S*[\\/]csrc[\\/]\S+:\d+\s*", "", detail)      # sherpa-onnx: drop the source position
    return _("The speech engine failed: {error}", error=detail)


def status(cfg):
    """(engine program or None, its kind, model path or None) for the settings."""
    exe = find_engine(cfg.voice_engine)
    kind = kind_of(exe) or SHERPA
    return exe, kind, find_model(cfg.voice_model, kind=kind)


def from_config(cfg):
    """The engine the settings describe. VoiceError (with the way out) when it is not set up."""
    exe, kind, model = status(cfg)
    if exe is None:
        if cfg.voice_engine:
            raise VoiceError(_("The speech engine in the voice_engine setting was not found: {path}",
                               path=cfg.voice_engine))
        raise VoiceError(_("Voice control is not set up yet: the speech engine is missing. To set it up: "
                           "ai voice setup"))
    if kind_of(exe) is None:
        raise VoiceError(_("Unknown speech engine: {path} (expected sherpa-onnx-offline or whisper-cli).", path=exe))
    if model is None:
        if kind == WHISPER_CPP and cfg.voice_model in MODELS:
            raise VoiceError(_("whisper-cli needs a ggml model file: set voice_model to its path."))
        raise VoiceError(_("The speech model was not found ({path}). To download it: ai voice setup",
                           path=model_path(cfg.voice_model)))
    return ENGINES[kind](exe, model)
