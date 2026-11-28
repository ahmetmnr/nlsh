"""Voice control front-end pieces shared by `ai voice` and the window (0.6.0).

What is said becomes text, the text is shown, and from there it is exactly a
typed sentence: the same request path, the same previews, the same typed or
keyed confirmation for `confirm` actions (never a spoken one), and a shell
command is only printed or put on the prompt, never run. A misheard sentence
can therefore do no more than a mistyped one.
"""

import sys

from . import audio, capture, i18n, stt
from .i18n import _
from .ui import DIM, color_enabled, paint


def no_signal_hint():
    if capture.WINDOWS:
        return _("The microphone delivered only digital silence. Check Settings > Privacy & security > "
                 "Microphone (\"Let desktop apps access your microphone\" must be on) and the input device in "
                 "Settings > System > Sound.")
    return _("The microphone delivered only digital silence. Check the input device and that it is not muted "
             "in Settings > Sound.")


class Meter:
    """A one-line level meter on a terminal while listening."""

    WIDTH = 12

    def __init__(self, stream=None, label=None):
        self.stream = stream or sys.stderr
        self.label = label or _("listening… (Enter: stop)")
        self.active = color_enabled(self.stream)
        self.loudest = 1.0

    def __call__(self, level, elapsed, heard):
        if not self.active:
            return
        self.loudest = max(self.loudest * 0.995, level, 600.0)
        filled = min(self.WIDTH, int(self.WIDTH * level / self.loudest + 0.5))
        bar = "#" * filled + "-" * (self.WIDTH - filled)
        try:
            self.stream.write("\r\033[K" + paint("nlsh: ", DIM, self.stream) + f"{self.label} [{bar}] {elapsed:4.1f} s")
            self.stream.flush()
        except (OSError, ValueError):
            self.active = False

    def done(self):
        if self.active:
            try:
                self.stream.write("\r\033[K")
                self.stream.flush()
            except (OSError, ValueError):
                pass


def check_signal(pcm):
    """CaptureError when the device delivered exact zeros (muted / blocked by privacy settings)."""
    if pcm and audio.peak(pcm) == 0:
        raise capture.CaptureError(no_signal_hint())


class VoiceInput:
    """Records one utterance and returns its text: what the window's microphone button
    uses (`hear(stop_event)`). The engine and the recorder are created lazily."""

    def __init__(self, cfg, engine=None, recorder_factory=None):
        self.cfg = cfg
        self._engine = engine
        self.recorder_factory = recorder_factory or capture.open_recorder

    @property
    def engine(self):
        if self._engine is None:
            self._engine = stt.from_config(self.cfg)
        return self._engine

    def check(self):
        """Raises VoiceError when the engine or the model is missing (before recording)."""
        return self.engine

    def transcribe(self, pcm):
        if not audio.has_speech(pcm):
            return None
        return self.engine.transcribe(pcm, self.cfg.voice_lang, fallback=i18n.language())

    def hear(self, stop_event, on_level=None):
        """Text of what was said ("" when nothing was recognised). Raises VoiceError /
        CaptureError with a user-facing message."""
        self.check()
        pcm, _ep = capture.listen(self.recorder_factory(), self.cfg.voice_max_seconds, self.cfg.voice_silence,
                                  stop=stop_event.is_set, on_level=on_level)
        check_signal(pcm)
        result = self.transcribe(pcm)
        return result.text if result is not None else ""
