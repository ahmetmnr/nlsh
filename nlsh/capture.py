"""Microphone capture for voice control (0.6.0), without new Python dependencies:
16 kHz mono 16-bit PCM from the default input device.

  Linux    a recorder that a stock Ubuntu 24.04 desktop has, run as a subprocess
           writing raw PCM to a pipe: pw-record (pipewire-bin; the default source
           GNOME's Sound settings show), else arecord (alsa-utils; ALSA "default",
           which pipewire-alsa routes to the same source), else parecord.
  Windows  the winmm waveIn API through ctypes (the default recording device;
           nothing to install).

    rec = open_recorder()          # CaptureError when there is nothing to record with
    rec.start()
    chunk = rec.read(0.1)          # bytes, maybe b""
    rest = rec.stop()

`listen()` runs the loop: stop on a key (Enter), on silence after speech, or at
the maximum length, with an optional level callback for a meter.
"""

import os
import queue
import shutil
import signal
import subprocess
import sys
import threading
import time

from .audio import BYTES_PER_SECOND, RATE, Endpointer, WavStream, convert
from .i18n import _

WINDOWS = sys.platform == "win32"

# name -> argv (raw 16 kHz mono S16_LE on standard output)
LINUX_RECORDERS = [
    ("pw-record", ["pw-record", "--rate", str(RATE), "--channels", "1", "--format", "s16", "--latency", "20ms",
                   "-"]),
    ("arecord", ["arecord", "-q", "-t", "raw", "-f", "S16_LE", "-r", str(RATE), "-c", "1", "-"]),
    ("parecord", ["parecord", "--raw", "--rate", str(RATE), "--channels", "1", "--format", "s16le"]),
]


class CaptureError(Exception):
    """User-facing (already translated)."""


# --- Linux: a recorder program ---------------------------------------------------------

class PipeRecorder:
    """A recorder program writing raw PCM to its standard output."""

    def __init__(self, name, argv):
        self.name = name
        self.argv = argv
        self.proc = None
        self._queue = queue.Queue()
        self._thread = None
        self._stream = WavStream()
        self._err = b""

    def _pump(self):
        fd = self.proc.stdout.fileno()
        while True:
            try:
                data = os.read(fd, 4096)
            except OSError:
                break
            if not data:
                break
            self._queue.put(data)
        self._queue.put(None)

    def start(self):
        try:
            self.proc = subprocess.Popen(self.argv, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                                         stderr=subprocess.PIPE)
        except OSError as exc:
            raise CaptureError(_("Cannot start the recorder {name}: {error}", name=self.name, error=exc)) from None
        self._thread = threading.Thread(target=self._pump, daemon=True)
        self._thread.start()

    def _convert(self, data):
        data = self._stream.feed(data)
        info = self._stream.info
        if data and info and info != (1, 2, RATE):
            return convert(data, *info)
        return data

    def read(self, timeout=0.1):
        out = []
        deadline = time.monotonic() + timeout
        while True:
            try:
                item = self._queue.get(timeout=max(0.0, deadline - time.monotonic()))
            except queue.Empty:
                break
            if item is None:
                self._queue.put(None)
                if not out:
                    self._check_exit()
                break
            out.append(item)
            if self._queue.empty():
                break
        return self._convert(b"".join(out))

    def _check_exit(self):
        """The recorder ended by itself (no device, no sound server): say why."""
        rc = self.proc.poll()
        if rc is None:
            return
        err = (self.proc.stderr.read() or b"").decode("utf-8", "replace").strip() if self.proc.stderr else ""
        detail = err.splitlines()[-1] if err else _("exit status {rc}", rc=rc)
        raise CaptureError(_("The recorder {name} stopped: {error}", name=self.name, error=detail))

    def stop(self):
        if self.proc is None:
            return b""
        if self.proc.poll() is None:
            try:
                self.proc.send_signal(signal.SIGINT)        # pw-record and arecord flush and exit (status 1)
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            except OSError:
                pass
        if self._thread is not None:
            self._thread.join(timeout=2)
        rest = []
        while True:
            try:
                item = self._queue.get_nowait()
            except queue.Empty:
                break
            if item is not None:
                rest.append(item)
        for pipe in (self.proc.stdout, self.proc.stderr):
            try:
                pipe.close()
            except (OSError, AttributeError):
                pass
        return self._convert(b"".join(rest))


def linux_recorder(which=shutil.which):
    for name, argv in LINUX_RECORDERS:
        if which(argv[0]):
            return PipeRecorder(name, list(argv))
    return None


def linux_input_device(run=None):
    """(state, text) about the default input device: "ok", "none" or "unknown"."""
    run = run or _run
    if shutil.which("wpctl"):
        rc, out, _err = run(["wpctl", "inspect", "@DEFAULT_AUDIO_SOURCE@"])
        if rc == 0:
            name = ""
            for line in out.splitlines():
                line = line.strip().lstrip("* ").strip()
                if line.startswith("node.description") or (line.startswith("node.nick") and not name):
                    name = line.split("=", 1)[-1].strip().strip('"')
            return "ok", name or _("the default source")
        if rc == 3:
            return "none", _("PipeWire has no default input device (no microphone?)")
        if rc == 2:
            return "unknown", _("cannot connect to PipeWire")
    if shutil.which("arecord"):
        rc, out, _err = run(["arecord", "-l"])
        if rc == 0 and "card " in out:
            first = next(line for line in out.splitlines() if line.startswith("card "))
            return "ok", first.strip()
        if rc == 0:
            return "none", _("arecord lists no capture device")
    return "unknown", _("no tool to list input devices (wpctl, arecord)")


def _run(argv, timeout=5):
    try:
        proc = subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, text=True, errors="replace",
                              timeout=timeout, env=dict(os.environ, LC_ALL="C.UTF-8"))
        return proc.returncode, proc.stdout, proc.stderr
    except (OSError, subprocess.SubprocessError) as exc:
        return None, "", str(exc)


# --- Windows: winmm waveIn -----------------------------------------------------------------

if WINDOWS:
    import ctypes
    from ctypes import wintypes

    class WAVEFORMATEX(ctypes.Structure):
        _fields_ = [("wFormatTag", wintypes.WORD), ("nChannels", wintypes.WORD),
                    ("nSamplesPerSec", wintypes.DWORD), ("nAvgBytesPerSec", wintypes.DWORD),
                    ("nBlockAlign", wintypes.WORD), ("wBitsPerSample", wintypes.WORD), ("cbSize", wintypes.WORD)]

    class WAVEHDR(ctypes.Structure):
        pass

    WAVEHDR._fields_ = [("lpData", ctypes.c_void_p), ("dwBufferLength", wintypes.DWORD),
                        ("dwBytesRecorded", wintypes.DWORD), ("dwUser", ctypes.c_size_t),
                        ("dwFlags", wintypes.DWORD), ("dwLoops", wintypes.DWORD),
                        ("lpNext", ctypes.POINTER(WAVEHDR)), ("reserved", ctypes.c_size_t)]

    class WAVEINCAPSW(ctypes.Structure):
        _fields_ = [("wMid", wintypes.WORD), ("wPid", wintypes.WORD), ("vDriverVersion", wintypes.UINT),
                    ("szPname", wintypes.WCHAR * 32), ("dwFormats", wintypes.DWORD),
                    ("wChannels", wintypes.WORD), ("wReserved1", wintypes.WORD)]

    WAVE_MAPPER = 0xFFFFFFFF
    WAVE_FORMAT_PCM = 1
    CALLBACK_EVENT = 0x00050000
    WHDR_DONE = 0x00000001
    MMSYSERR_NOERROR = 0
    DRVM_MAPPER_PREFERRED_GET = 0x2000 + 21
    WAIT_TIMEOUT = 0x102


def _winmm():
    winmm = ctypes.WinDLL("winmm")
    hwavein = wintypes.HANDLE
    winmm.waveInGetNumDevs.restype = wintypes.UINT
    winmm.waveInGetDevCapsW.argtypes = [ctypes.c_size_t, ctypes.POINTER(WAVEINCAPSW), wintypes.UINT]
    winmm.waveInOpen.argtypes = [ctypes.POINTER(hwavein), wintypes.UINT, ctypes.POINTER(WAVEFORMATEX),
                                 ctypes.c_size_t, ctypes.c_size_t, wintypes.DWORD]
    for fn in ("waveInPrepareHeader", "waveInUnprepareHeader", "waveInAddBuffer"):
        getattr(winmm, fn).argtypes = [hwavein, ctypes.POINTER(WAVEHDR), wintypes.UINT]
    for fn in ("waveInStart", "waveInStop", "waveInReset", "waveInClose"):
        getattr(winmm, fn).argtypes = [hwavein]
    winmm.waveInMessage.argtypes = [hwavein, wintypes.UINT, ctypes.c_size_t, ctypes.c_size_t]
    winmm.waveInGetErrorTextW.argtypes = [wintypes.UINT, wintypes.LPWSTR, wintypes.UINT]
    for fn in ("waveInGetDevCapsW", "waveInOpen", "waveInPrepareHeader", "waveInUnprepareHeader",
               "waveInAddBuffer", "waveInStart", "waveInStop", "waveInReset", "waveInClose", "waveInMessage",
               "waveInGetErrorTextW"):
        getattr(winmm, fn).restype = wintypes.UINT
    return winmm


def _mm_error(winmm, code):
    buf = ctypes.create_unicode_buffer(256)
    if winmm.waveInGetErrorTextW(code, buf, 256) == MMSYSERR_NOERROR and buf.value:
        return f"{buf.value} (MMRESULT {code})"
    return f"MMRESULT {code}"


def windows_input_device():
    """(state, text): "ok" with the preferred recording device's name, or "none"."""
    winmm = _winmm()
    if winmm.waveInGetNumDevs() == 0:
        return "none", _("Windows reports no recording device (no microphone?)")
    dev, flags = wintypes.DWORD(0), wintypes.DWORD(0)
    rc = winmm.waveInMessage(wintypes.HANDLE(WAVE_MAPPER), DRVM_MAPPER_PREFERRED_GET,
                             ctypes.addressof(dev), ctypes.addressof(flags))
    caps = WAVEINCAPSW()
    device = dev.value if rc == MMSYSERR_NOERROR else WAVE_MAPPER
    if winmm.waveInGetDevCapsW(device, ctypes.byref(caps), ctypes.sizeof(caps)) == MMSYSERR_NOERROR:
        return "ok", caps.szPname
    return "ok", _("the default recording device")


class WaveInRecorder:
    """The default recording device through winmm (WAVE_MAPPER), 16 kHz mono 16-bit."""

    name = "Windows (winmm)"
    BUFFERS = 8
    BUFFER_BYTES = BYTES_PER_SECOND // 10            # 100 ms

    def __init__(self):
        self.winmm = _winmm()
        self.handle = None
        self.event = None
        self.headers = []
        self.buffers = []
        self._next = 0

    def start(self):
        k32 = ctypes.WinDLL("kernel32")
        k32.CreateEventW.restype = wintypes.HANDLE
        k32.CreateEventW.argtypes = [ctypes.c_void_p, wintypes.BOOL, wintypes.BOOL, wintypes.LPCWSTR]
        k32.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
        k32.WaitForSingleObject.restype = wintypes.DWORD
        k32.CloseHandle.argtypes = [wintypes.HANDLE]
        self.k32 = k32
        if self.winmm.waveInGetNumDevs() == 0:
            raise CaptureError(_("Windows reports no recording device (no microphone?)"))
        fmt = WAVEFORMATEX(WAVE_FORMAT_PCM, 1, RATE, BYTES_PER_SECOND, 2, 16, 0)
        self.event = k32.CreateEventW(None, False, False, None)
        handle = wintypes.HANDLE()
        rc = self.winmm.waveInOpen(ctypes.byref(handle), WAVE_MAPPER, ctypes.byref(fmt), self.event or 0, 0,
                                   CALLBACK_EVENT)
        if rc != MMSYSERR_NOERROR:
            self._close_event()
            raise CaptureError(_("Cannot open the microphone: {error}", error=_mm_error(self.winmm, rc)))
        self.handle = handle
        for _i in range(self.BUFFERS):
            buf = ctypes.create_string_buffer(self.BUFFER_BYTES)
            hdr = WAVEHDR()
            hdr.lpData = ctypes.cast(buf, ctypes.c_void_p)
            hdr.dwBufferLength = self.BUFFER_BYTES
            self._check(self.winmm.waveInPrepareHeader(handle, ctypes.byref(hdr), ctypes.sizeof(hdr)))
            self._check(self.winmm.waveInAddBuffer(handle, ctypes.byref(hdr), ctypes.sizeof(hdr)))
            self.buffers.append(buf)
            self.headers.append(hdr)
        self._check(self.winmm.waveInStart(handle))

    def _check(self, rc):
        if rc != MMSYSERR_NOERROR:
            error = _mm_error(self.winmm, rc)
            self.stop()
            raise CaptureError(_("The microphone failed: {error}", error=error))

    def _collect(self, requeue):
        out = []
        for _i in range(self.BUFFERS):
            hdr = self.headers[self._next]
            if not hdr.dwFlags & WHDR_DONE:
                break
            out.append(ctypes.string_at(hdr.lpData, hdr.dwBytesRecorded))
            hdr.dwFlags &= ~WHDR_DONE
            hdr.dwBytesRecorded = 0
            if requeue:
                self.winmm.waveInAddBuffer(self.handle, ctypes.byref(hdr), ctypes.sizeof(hdr))
            self._next = (self._next + 1) % self.BUFFERS
        return b"".join(out)

    def read(self, timeout=0.1):
        if self.handle is None:
            return b""
        data = self._collect(requeue=True)
        if not data:
            self.k32.WaitForSingleObject(self.event, int(timeout * 1000))
            data = self._collect(requeue=True)
        return data

    def stop(self):
        if self.handle is None:
            self._close_event()
            return b""
        self.winmm.waveInStop(self.handle)
        self.winmm.waveInReset(self.handle)       # returns the buffers still queued, marked done
        rest = self._collect(requeue=False)
        for hdr in self.headers:
            self.winmm.waveInUnprepareHeader(self.handle, ctypes.byref(hdr), ctypes.sizeof(hdr))
        self.winmm.waveInClose(self.handle)
        self.handle = None
        self._close_event()
        return rest

    def _close_event(self):
        if self.event:
            self.k32.CloseHandle(self.event)
            self.event = None


# --- common --------------------------------------------------------------------------------

def open_recorder(which=shutil.which):
    """The recorder for this system, not started yet. CaptureError if there is none."""
    if WINDOWS:
        return WaveInRecorder()
    rec = linux_recorder(which)
    if rec is None:
        raise CaptureError(_("No recorder program found (pw-record from pipewire-bin, or arecord from "
                             "alsa-utils; both come with the Ubuntu desktop)."))
    return rec


def recorder_name(which=shutil.which):
    if WINDOWS:
        return WaveInRecorder.name
    rec = linux_recorder(which)
    return rec.name if rec else None


def input_device():
    if WINDOWS:
        return windows_input_device()
    return linux_input_device()


class Keys:
    """Was Enter pressed? Polled without a thread, so no reader is left waiting on the
    terminal afterwards (it would swallow the answer to a later confirmation)."""

    def __init__(self, stream=None):
        self.stream = stream if stream is not None else sys.stdin
        try:
            self.tty = bool(self.stream) and self.stream.isatty()
        except (AttributeError, ValueError):
            self.tty = False

    def enter(self):
        if not self.tty:
            return False
        if WINDOWS:
            import msvcrt
            pressed = False
            while msvcrt.kbhit():
                ch = msvcrt.getwch()
                if ch == "\x03":                 # getwch() reads Ctrl+C as a key
                    raise KeyboardInterrupt
                if ch in ("\r", "\n"):
                    pressed = True
            return pressed
        import select
        try:
            ready, _w, _x = select.select([self.stream], [], [], 0)
        except (OSError, ValueError):
            return False
        if ready:
            try:
                os.read(self.stream.fileno(), 4096)
            except OSError:
                pass
            return True
        return False

    def wait_enter(self):
        """Blocks until Enter (a terminal) - or returns at once when input is not a terminal."""
        if not self.tty:
            return
        if WINDOWS:
            import msvcrt
            while True:
                ch = msvcrt.getwch()
                if ch == "\x03":
                    raise KeyboardInterrupt
                if ch in ("\r", "\n"):
                    return
        self.stream.readline()


def listen(recorder, max_seconds=15.0, silence=1.2, stop=None, on_level=None, clock=time.monotonic):
    """Records until stop() is true (e.g. Enter), `silence` seconds of quiet after
    speech (0: off) or `max_seconds`. Returns (pcm, endpointer). The recorder is
    started and always stopped here."""
    ep = Endpointer(silence=silence)
    chunks = []
    recorder.start()
    started = clock()
    try:
        while True:
            data = recorder.read(0.1)
            if data:
                chunks.append(data)
                if ep.feed(data):
                    break
            if on_level is not None:
                on_level(ep.last_level, clock() - started, ep.heard)
            if stop is not None and stop():
                break
            if clock() - started >= max_seconds:
                break
    finally:
        chunks.append(recorder.stop())
    pcm = b"".join(chunks)
    return pcm[:int(max_seconds * BYTES_PER_SECOND) + BYTES_PER_SECOND], ep
