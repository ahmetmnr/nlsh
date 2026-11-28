"""Audio for voice control (0.6.0): 16 kHz mono 16-bit little-endian PCM, which is
what the recorders deliver and the speech engine gets.

    pcm = read_wav("clip.wav")       # any PCM WAV: converted (channels, width, rate)
    write_wav(path, pcm)
    Endpointer(...).feed(chunk)      # speech started? silence long enough to stop?

Standard library only (`audioop` is gone since Python 3.13): array + wave.
"""

import array
import math
import struct
import sys
import wave

from .i18n import _

RATE = 16000
WIDTH = 2                 # bytes per sample
CHANNELS = 1
BYTES_PER_SECOND = RATE * WIDTH * CHANNELS


class AudioError(Exception):
    """User-facing (already translated)."""


def _samples(data, width):
    """Signed integer samples of little-endian PCM with `width` bytes per sample."""
    if width == 2:
        out = array.array("h")
        out.frombytes(data[:len(data) - len(data) % 2])
        if sys.byteorder == "big":
            out.byteswap()
        return out
    if width == 1:                       # unsigned 8-bit
        return array.array("h", ((b - 128) << 8 for b in data))
    if width == 3:
        n = len(data) // 3
        return array.array("h", (int.from_bytes(data[3 * i + 1:3 * i + 3], "little", signed=True)
                                 for i in range(n)))
    if width == 4:
        out = array.array("i")
        out.frombytes(data[:len(data) - len(data) % 4])
        if sys.byteorder == "big":
            out.byteswap()
        return array.array("h", (s >> 16 for s in out))
    raise AudioError(_("Unsupported WAV sample width: {bits} bits.", bits=width * 8))


def to_bytes(samples):
    out = array.array("h", samples)
    if sys.byteorder == "big":
        out.byteswap()
    return out.tobytes()


def convert(data, channels, width, rate):
    """PCM in any (channels, width, rate) -> 16 kHz mono 16-bit bytes."""
    samples = _samples(data, width)
    if channels > 1:
        n = len(samples) // channels
        samples = array.array("h", (sum(samples[i * channels:(i + 1) * channels]) // channels for i in range(n)))
    if rate != RATE:
        samples = resample(samples, rate, RATE)
    return to_bytes(samples)


def resample(samples, src, dst):
    """Linear interpolation (enough for speech going to a 16 kHz recogniser)."""
    if src == dst or not samples:
        return array.array("h", samples)
    n_out = int(len(samples) * dst / src)
    step = src / dst
    last = len(samples) - 1
    out = array.array("h", bytes(2 * n_out))
    for i in range(n_out):
        pos = i * step
        j = int(pos)
        if j >= last:
            out[i] = samples[last]
            continue
        frac = pos - j
        out[i] = int(samples[j] + (samples[j + 1] - samples[j]) * frac)
    return out


def read_wav(path):
    """16 kHz mono 16-bit PCM bytes from a PCM WAV file. Raises AudioError."""
    try:
        with wave.open(path, "rb") as w:
            channels, width, rate = w.getnchannels(), w.getsampwidth(), w.getframerate()
            data = w.readframes(w.getnframes())
    except FileNotFoundError:
        raise AudioError(_("File not found: {path}", path=path)) from None
    except (OSError, EOFError, wave.Error) as exc:
        raise AudioError(_("Cannot read the WAV file {path}: {error} (a PCM .wav file is needed).",
                           path=path, error=exc)) from None
    if not data:
        raise AudioError(_("The WAV file {path} has no audio.", path=path))
    if (channels, width, rate) == (CHANNELS, WIDTH, RATE):
        return data
    return convert(data, channels, width, rate)


def write_wav(path, pcm, rate=RATE):
    with wave.open(path, "wb") as w:
        w.setnchannels(CHANNELS)
        w.setsampwidth(WIDTH)
        w.setframerate(rate)
        w.writeframes(pcm)


def wav_bytes(pcm, rate=RATE):
    """The WAV container for 16-bit mono PCM, in memory."""
    header = b"RIFF" + struct.pack("<I", 36 + len(pcm)) + b"WAVE"
    header += b"fmt " + struct.pack("<IHHIIHH", 16, 1, CHANNELS, rate, rate * WIDTH * CHANNELS, WIDTH * CHANNELS, 16)
    return header + b"data" + struct.pack("<I", len(pcm)) + pcm


def level(pcm):
    """Root mean square of 16-bit PCM, 0..32767."""
    samples = _samples(pcm, 2)
    if not samples:
        return 0.0
    return math.sqrt(sum(s * s for s in samples) / len(samples))


def peak(pcm):
    samples = _samples(pcm, 2)
    return max((abs(s) for s in samples), default=0)


def seconds(pcm):
    return len(pcm) / BYTES_PER_SECOND


class WavStream:
    """Raw PCM from a recorder's standard output, which may start with a WAV header
    (pw-record writes one even to a pipe, with unknown lengths): the header is
    skipped, the rest is passed through. `info` is (channels, width, rate) of the
    header, or None for headerless (raw) data."""

    def __init__(self):
        self._head = b""
        self.done_header = False
        self.info = None

    def feed(self, data):
        if self.done_header:
            return data
        self._head += data
        if len(self._head) < 12:
            return b""
        if self._head[:4] != b"RIFF" or self._head[8:12] != b"WAVE":
            self.done_header = True
            out, self._head = self._head, b""
            return out
        pos = 12
        while pos + 8 <= len(self._head):
            chunk, size = self._head[pos:pos + 4], struct.unpack("<I", self._head[pos + 4:pos + 8])[0]
            if chunk == b"data":
                self.done_header = True
                out, self._head = self._head[pos + 8:], b""
                return out
            if chunk == b"fmt " and pos + 8 + 16 <= len(self._head):
                _fmt, channels, rate, _bps, _align, bits = struct.unpack("<HHIIHH", self._head[pos + 8:pos + 24])
                self.info = (channels, bits // 8, rate)
            if size > 1 << 16:          # not a header we understand: treat everything as raw
                self.done_header = True
                out, self._head = self._head, b""
                return out
            pos += 8 + size + (size & 1)
        return b""


FRAME = int(0.03 * BYTES_PER_SECOND)       # 30 ms
FRAME_SECONDS = FRAME / BYTES_PER_SECOND


def _threshold(noise, floor, ratio, cap):
    """Speech is louder than `ratio` x the background noise - but never has to be louder
    than `cap` (continuous speech or a loud room would push the noise estimate up) and
    is never quieter than `floor`."""
    return max(floor, min(noise * ratio, cap))


def _noise(levels):
    """Background noise: the 10th percentile of the frame levels so far."""
    ordered = sorted(levels)
    return ordered[len(ordered) // 10] if ordered else 0.0


class Endpointer:
    """Decides, frame by frame, whether someone has spoken and when they stopped:
    speech = at least `min_speech` seconds clearly above the background noise (the
    quietest frames so far); stop = `silence` seconds below that after speech. A
    deliberately simple energy rule: it never ends a recording before speech, so a
    very quiet speaker just runs until Enter or the maximum length."""

    FRAME = FRAME

    def __init__(self, silence=1.2, min_speech=0.25, floor=200.0, ratio=3.0, cap=1500.0):
        self.silence = silence
        self.min_speech = min_speech
        self.floor, self.ratio, self.cap = floor, ratio, cap
        self._buf = b""
        self.levels = []
        self.speech_seconds = 0.0
        self.quiet_seconds = 0.0
        self.heard = False                 # speech started
        self.last_level = 0.0

    @property
    def threshold(self):
        noise = _noise(self.levels[-500:]) if len(self.levels) >= 5 else 0.0
        return _threshold(noise, self.floor, self.ratio, self.cap)

    def feed(self, data):
        """True when the recording should stop (speech, then enough silence)."""
        self._buf += data
        stop = False
        while len(self._buf) >= self.FRAME:
            frame, self._buf = self._buf[:self.FRAME], self._buf[self.FRAME:]
            lv = level(frame)
            self.last_level = lv
            self.levels.append(lv)
            if lv >= self.threshold:
                self.speech_seconds += FRAME_SECONDS
                self.quiet_seconds = 0.0
                if self.speech_seconds >= self.min_speech:
                    self.heard = True
            else:
                self.quiet_seconds += FRAME_SECONDS
                if not self.heard:
                    self.speech_seconds = 0.0       # a click is not speech
            if self.heard and self.silence and self.quiet_seconds >= self.silence:
                stop = True
        return stop


def frame_levels(pcm):
    return [level(pcm[i:i + FRAME]) for i in range(0, len(pcm) - FRAME + 1, FRAME)]


def has_speech(pcm, min_speech=0.25, floor=200.0, ratio=3.0, cap=1500.0):
    """Did anyone speak in this audio? The Endpointer's rule, with the noise measured
    over the whole clip first (so speech right at the start counts too)."""
    levels = frame_levels(pcm)
    if not levels:
        return False
    threshold = _threshold(_noise(levels), floor, ratio, cap)
    run = longest = 0
    for lv in levels:
        run = run + 1 if lv >= threshold else 0
        longest = max(longest, run)
    return longest * FRAME_SECONDS >= min_speech
