"""`ai voice setup` (0.6.0): downloads the speech engine (sherpa-onnx's prebuilt
command-line programs for this system) and a Whisper model, after showing what, how
big and where, and asking. Every file is checked against the checksum its publisher
shows for it before it is used: the GitHub release's SHA-256 asset digest for the
engine, Hugging Face's Git LFS SHA-256 (or git blob SHA-1 for the small tokens file)
for the model, both at fixed versions. Everything goes into voice_home()
(nlsh/stt.py): its own per-user directory, never the package or the source tree;
removing that directory removes it all.
"""

import hashlib
import os
import platform
import shutil
import sys
import tarfile
import urllib.error
import urllib.request
import zipfile

from . import __version__
from . import stt
from .i18n import _
from .ui import BOLD, DIM, GREEN, RED, YELLOW, paint, say

# sherpa-onnx v2.0.3 (2026-11-22), the shared-library CPU builds without text-to-speech:
# the Windows one links the C runtime statically (no Visual C++ Redistributable needed),
# the Linux one is built on manylinux2014 (glibc 2.17+). Sizes and SHA-256 as the release's
# asset digests give them (checked against the downloaded files).
ENGINE_RELEASE = "v2.0.3"
ENGINE_URL = "https://github.com/k2-fsa/sherpa-onnx/releases/download/" + ENGINE_RELEASE + "/{file}"
ENGINES = {
    "windows-x64": ("sherpa-onnx-v2.0.3-win-x64-shared-MT-Release-no-tts.tar.bz2", 30850705,
                    "e1536db1fcd1dde829f3cf26dfdbf60909aee6984983f6cd16b03b1352ac43fc"),
    "linux-x64": ("sherpa-onnx-v2.0.3-linux-x64-shared-no-tts.tar.bz2", 27264882,
                  "c16987540bc90cd10bab271023b2dcfb0864892b5af74cb1c9a9c7f1c4efe3af"),
}


class SetupError(Exception):
    """User-facing (already translated)."""


def platform_key(system=None, machine=None):
    system = system or sys.platform
    machine = (machine or platform.machine() or "").lower()
    if system == "win32":
        return "windows-x64" if machine in ("amd64", "x86_64") else None
    if system.startswith("linux"):
        return {"x86_64": "linux-x64", "amd64": "linux-x64"}.get(machine)
    return None


def _mb(n):
    if n >= 1e10:
        return _("{n} GB", n=f"{n / 1e9:.0f}")
    return _("{n} MB", n=f"{n / 1e6:.0f}" if n >= 1e7 else f"{n / 1e6:.1f}")


def download(url, dest, size, sha256=None, stream=None, opener=None, git_sha1=None):
    """url -> dest, only if its length and its SHA-256 (or git blob SHA-1) are the
    expected ones (a .part file until then). Raises SetupError."""
    stream = stream or sys.stderr
    tty = getattr(stream, "isatty", lambda: False)()
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    part = dest + ".part"
    digest = hashlib.sha256() if sha256 else hashlib.sha1(b"blob %d\0" % size)
    expected = sha256 or git_sha1
    if not expected:
        raise SetupError(_("No checksum is known for {file}; not downloading it.", file=os.path.basename(dest)))
    done, shown = 0, -1
    request = urllib.request.Request(url, headers={"User-Agent": f"nlsh/{__version__}"})
    try:
        with (opener or urllib.request.urlopen)(request, timeout=60) as resp, open(part, "wb") as fh:
            while True:
                chunk = resp.read(1 << 16)
                if not chunk:
                    break
                fh.write(chunk)
                digest.update(chunk)
                done += len(chunk)
                pct = int(100 * done / size) if size else 0
                if tty and pct != shown:
                    stream.write("\r   " + _("downloading: {pct:3d}%  ({done} / {total})", pct=pct,
                                             done=_mb(done), total=_mb(size)))
                    stream.flush()
                    shown = pct
                elif not tty and pct // 25 != shown // 25:
                    say("   " + _("downloading: {pct}% ({done} / {total})", pct=pct, done=_mb(done),
                                  total=_mb(size)), DIM, stream)
                    shown = pct
    except (urllib.error.URLError, OSError, ValueError) as exc:
        _remove(part)
        if tty and shown >= 0:
            stream.write("\n")
        raise SetupError(_("Download failed: {error}", error=getattr(exc, "reason", None) or exc)) from None
    if tty and shown >= 0:
        stream.write("\n")
    if done != size or digest.hexdigest() != expected:
        _remove(part)
        raise SetupError(_("The downloaded file is not the expected one (size {got} instead of {size}, or a "
                           "different checksum); it was deleted. Nothing was installed.", got=done, size=size))
    os.replace(part, dest)
    return dest


def _remove(path):
    try:
        os.unlink(path)
    except OSError:
        pass


def _inside(root, name):
    target = os.path.realpath(os.path.join(root, name))
    return target == os.path.realpath(root) or target.startswith(os.path.realpath(root) + os.sep)


def extract(archive, target):
    """A .zip or a .tar.* into `target` (replaced if it exists). Members that would land
    outside it, device files and absolute links are refused."""
    tmp = target + ".tmp"
    shutil.rmtree(tmp, ignore_errors=True)
    os.makedirs(tmp)
    try:
        if archive.endswith(".zip"):
            with zipfile.ZipFile(archive) as zf:
                for info in zf.infolist():
                    if not _inside(tmp, info.filename):
                        raise SetupError(_("Unsafe path in the archive: {name}", name=info.filename))
                zf.extractall(tmp)
        else:
            with tarfile.open(archive, "r:*") as tf:
                if hasattr(tarfile, "data_filter"):
                    tf.extractall(tmp, filter="data")
                else:  # pragma: no cover - Python without extraction filters
                    for member in tf.getmembers():
                        if not _inside(tmp, member.name) or member.isdev() or (
                                member.issym() and os.path.isabs(member.linkname)):
                            raise SetupError(_("Unsafe path in the archive: {name}", name=member.name))
                    tf.extractall(tmp)
    except (OSError, zipfile.BadZipFile, tarfile.TarError) as exc:
        shutil.rmtree(tmp, ignore_errors=True)
        raise SetupError(_("Cannot unpack {archive}: {error}", archive=os.path.basename(archive), error=exc)) from None
    except SetupError:
        shutil.rmtree(tmp, ignore_errors=True)
        raise
    shutil.rmtree(target, ignore_errors=True)
    os.replace(tmp, target)
    return target


def _free(path):
    probe = path
    while probe and not os.path.isdir(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    try:
        return shutil.disk_usage(probe).free
    except OSError:
        return None


def install_engine(home, key, stream=None, engines=None, url=None, opener=None):
    """Downloads and unpacks sherpa-onnx for `key`; returns the sherpa-onnx-offline path."""
    file, size, sha = (engines or ENGINES)[key]
    archive = download((url or ENGINE_URL).format(file=file), os.path.join(home, "downloads", file), size, sha,
                       stream, opener)
    extract(archive, os.path.join(home, "engine", "sherpa-onnx-" + ENGINE_RELEASE))
    _remove(archive)
    found = [p for p in stt.installed_engines(home) if stt.kind_of(p) == stt.SHERPA]
    if not found:
        raise SetupError(_("The engine archive did not contain {exe}.", exe=stt.PROGRAMS[stt.SHERPA]))
    return found[0]


def install_model(home, model, stream=None, url=None, opener=None):
    """The model's files into voice_home()/models/whisper-<name>/ (each checked)."""
    target = stt.model_path(model.name, home)
    for f in model.files:
        say("   " + f.name, DIM, stream)
        download((url or model.url("{file}")).format(file=f.name), os.path.join(target, f.name), f.size, f.sha256,
                 stream, opener, git_sha1=f.git_sha1)
    return target


def interactive(cfg, ask=None, model_name=None, stream=None, home=None, which=shutil.which, key=None,
                engines=None, engine_url=None, model_url=None, opener=None):
    """`ai voice setup`. ask(prompt) -> bool; None = yes (--yes). Returns an exit code."""
    stream = stream or sys.stderr
    home = home or stt.voice_home()
    name = model_name or (cfg.voice_model if cfg.voice_model in stt.MODELS else stt.DEFAULT_MODEL)
    if name not in stt.MODELS:
        say(_("Unknown model: {name} (known: {names})", name=name, names=", ".join(stt.MODELS)), RED, stream)
        return 1
    model = stt.MODELS[name]
    say(paint(_("nlsh {version} voice setup", version=__version__), BOLD), stream=stream)
    say(_("Everything goes into {path} (remove that folder to remove it all).", path=home), DIM, stream)

    say(_("1/3 Speech engine: sherpa-onnx (sherpa-onnx-offline)"), stream=stream)
    exe = stt.find_engine(cfg.voice_engine, home, which)
    kind = stt.kind_of(exe) or stt.SHERPA
    key = key or platform_key()
    todo = []
    if exe:
        say("    " + _("found: {path}", path=exe), GREEN, stream)
    elif cfg.voice_engine:
        say("    " + _("The speech engine in the voice_engine setting was not found: {path}",
                      path=cfg.voice_engine), RED, stream)
        return 1
    elif key is None:
        say("    " + _("There is no prebuilt sherpa-onnx for this system ({system} {machine}). Build sherpa-onnx "
                      "(or whisper.cpp) yourself and set voice_engine to its sherpa-onnx-offline (or whisper-cli).",
                      system=sys.platform, machine=platform.machine()), YELLOW, stream)
        return 1
    else:
        file, size, _sha = (engines or ENGINES)[key]
        say("    " + _("not installed. Download: sherpa-onnx {release} {file} ({size}) from GitHub",
                      release=ENGINE_RELEASE, file=file, size=_mb(size)), stream=stream)
        todo.append(("engine", size))

    if kind == stt.WHISPER_CPP:
        path = stt.find_model(cfg.voice_model, kind=kind)
        say(_("2/3 Speech model (whisper.cpp): {path}", path=path or cfg.voice_model), stream=stream)
        if not path:
            say("    " + _("whisper-cli needs a ggml model file: set voice_model to its path."), RED, stream)
            return 1
    else:
        say(_("2/3 Speech model: Whisper {name} ({note})", name=model.name, note=_(model.note)), stream=stream)
        own = cfg.voice_model not in stt.MODELS and model_name is None and stt.find_model(cfg.voice_model)
        path = own or stt.find_model(model.name, home)
        if path:
            say("    " + _("found: {path}", path=path), GREEN, stream)
        else:
            say("    " + _("not downloaded. Download: {files} files, {size}, from Hugging Face ({repo}); it needs "
                          "about {ram} MB of RAM while it transcribes", files=len(model.files), size=_mb(model.size),
                          repo=model.repo, ram=model.ram_mb), stream=stream)
            todo.append(("model", model.size))

    if todo:
        total = sum(size for _what, size in todo)
        free = _free(home)
        if free is not None:
            low = free < total * 1.5
            say("    " + _("free disk space: {free}", free=_mb(free)) + ("  — " + _("it may not be enough!") if low
                                                                          else ""), YELLOW if low else DIM, stream)
        say("    " + _("Each file is checked against its published checksum before it is used."), DIM, stream)
        if ask is not None and not ask(_("Download {size} now? [y/N] ", size=_mb(total))):
            say("    " + _("Nothing was downloaded. Voice control needs both; later: ai voice setup"), YELLOW, stream)
            return 1
        try:
            if any(what == "engine" for what, _s in todo):
                say("    " + _("speech engine…"), stream=stream)
                exe = install_engine(home, key, stream, engines, engine_url, opener)
                say("    " + _("installed: {path}", path=exe), GREEN, stream)
            if any(what == "model" for what, _s in todo):
                say("    " + _("speech model…"), stream=stream)
                path = install_model(home, model, stream, model_url, opener)
                say("    " + _("downloaded: {path}", path=path), GREEN, stream)
        except SetupError as exc:
            say(str(exc), RED, stream)
            return 1

    say(_("3/3 Check"), stream=stream)
    ok, info = stt.ENGINES[stt.kind_of(exe) or stt.SHERPA](exe, path).version()
    if ok:
        say("    " + _("the engine starts{version}", version=f" ({info})" if info else ""), GREEN, stream)
    else:
        say("    " + info, RED, stream)
        return 1
    from . import capture
    recorder = capture.recorder_name(which)
    if recorder:
        say("    " + _("recorder: {name}", name=recorder), GREEN, stream)
    else:
        say("    " + _("No recorder program found (pw-record from pipewire-bin, or arecord from alsa-utils; both "
                      "come with the Ubuntu desktop)."), YELLOW, stream)
    try:
        state, device = capture.input_device()
    except (OSError, AttributeError) as exc:
        state, device = "unknown", str(exc)
    say("    " + _("input device: {device}", device=device), GREEN if state == "ok" else YELLOW, stream)
    if cfg.voice_model != name and model_name:
        say("    " + _("To use this model, set voice_model = \"{name}\" in {path}.", name=name, path=cfg.path),
            YELLOW, stream)
    say(_("Ready. Try it: ai voice   (or with a file: ai voice --file speech.wav --dry-run)"), GREEN, stream)
    return 0
