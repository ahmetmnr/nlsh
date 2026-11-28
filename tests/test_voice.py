"""Voice control (0.6.0) without audio hardware: audio helpers, the whisper-cli
driver with a stand-in program, capture with stub recorders, `ai voice` end to end
with a fake engine and the stub model server, `ai voice setup` against a local
HTTP server, and the window's microphone button logic."""

import array
import hashlib
import http.server
import io
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
import wave
import zipfile

from nlsh import audio, capture, stt, voice, voicesetup
from tests.helpers import BIN, isolated_env, make_config
from tests.stub_server import StubServer

WINDOWS = sys.platform == "win32"


def tone(seconds, freq=440.0, amp=8000, rate=audio.RATE):
    n = int(seconds * rate)
    return audio.to_bytes(int(amp * math.sin(2 * math.pi * freq * i / rate)) for i in range(n))


def silence(seconds, rate=audio.RATE):
    return bytes(2 * int(seconds * rate))


def write_wav(path, frames, channels=1, width=2, rate=audio.RATE):
    with wave.open(path, "wb") as w:
        w.setnchannels(channels)
        w.setsampwidth(width)
        w.setframerate(rate)
        w.writeframes(frames)
    return path


FAKE_ENGINE = r'''
import json, os, sys
args = sys.argv[1:]
if "--version" in args:
    print("whisper-cli version: fake 0.0")
    sys.exit(0)
def opt(name):
    return args[args.index(name) + 1]
log = os.environ.get("FAKE_STT_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(args) + "\n")
lang = opt("-l")
replies = json.loads(os.environ.get("FAKE_STT_REPLIES", "{}"))
text, detected = replies.get(lang, replies.get("*", ["", lang]))
if os.environ.get("FAKE_STT_FAIL"):
    sys.stderr.write("whisper_init: failed to load model\n")
    sys.exit(3)
with open(opt("-of") + ".json", "w", encoding="utf-8") as fh:
    json.dump({"result": {"language": detected}, "transcription": [{"text": " " + text}]}, fh, ensure_ascii=False)
'''


FAKE_SHERPA = r'''
import json, os, sys
args = sys.argv[1:]
if "--help" in args:
    sys.stderr.write("Usage:\n  --help : Print out usage message\n")
    sys.exit(0)
opts = dict(a[2:].split("=", 1) for a in args if a.startswith("--") and "=" in a)
log = os.environ.get("FAKE_STT_LOG")
if log:
    with open(log, "a", encoding="utf-8") as fh:
        fh.write(json.dumps(args) + "\n")
for key in ("whisper-encoder", "whisper-decoder", "tokens"):
    if not os.path.isfile(opts.get(key, "")):
        sys.stderr.write("C:/a/sherpa-onnx/csrc/offline-whisper-model.cc:Init:42 No such file: " + key + "\n")
        sys.exit(255)
if os.environ.get("FAKE_STT_FAIL"):
    sys.stderr.write("D:/a/sherpa-onnx/csrc/parse-options.cc:Read:379 failed to load model\n")
    sys.exit(255)
lang = opts.get("whisper-language") or "auto"
replies = json.loads(os.environ.get("FAKE_STT_REPLIES", "{}"))
text, detected = replies.get(lang, replies.get("*", ["", lang]))
sys.stderr.write("OfflineRecognizerConfig(...)\nDone!\n")
print(json.dumps({"lang": detected, "lang_probs": [], "emotion": "", "event": "", "text": text, "timestamps": [],
                  "tokens": []}, ensure_ascii=False))
'''


def _program(directory, name, source):
    script = os.path.join(directory, f"fake_{name}.py")
    with open(script, "w", encoding="utf-8") as fh:
        fh.write(source)
    if WINDOWS:
        path = os.path.join(directory, f"{name}.cmd")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(f'@"{sys.executable}" -X utf8 "{script}" %*\n')
    else:
        path = os.path.join(directory, name)
        with open(path, "w", encoding="utf-8") as fh:
            fh.write(f"#!{sys.executable}\n" + source)
        os.chmod(path, 0o755)
    return path


def fake_engine(directory):
    """A whisper-cli stand-in (Python) that answers from FAKE_STT_REPLIES:
    {"<-l value>" or "*": [text, detected language]}."""
    return _program(directory, "whisper-cli", FAKE_ENGINE)


def fake_sherpa(directory):
    """A sherpa-onnx-offline stand-in with the same FAKE_STT_REPLIES; returns
    (program, model directory)."""
    exe = _program(directory, "sherpa-onnx-offline", FAKE_SHERPA)
    model = os.path.join(directory, "whisper-small")
    os.makedirs(model, exist_ok=True)
    for name in ("small-encoder.int8.onnx", "small-decoder.int8.onnx", "small-tokens.txt"):
        open(os.path.join(model, name), "w").close()
    return exe, model


class AudioTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def test_16k_mono_passes_through(self):
        pcm = tone(0.5)
        path = write_wav(os.path.join(self.tmp, "a.wav"), pcm)
        self.assertEqual(audio.read_wav(path), pcm)

    def test_stereo_44k_is_downmixed_and_resampled(self):
        mono = array.array("h", tone(1.0, rate=44100))
        stereo = array.array("h")
        for s in mono:
            stereo.extend((s, s))
        path = write_wav(os.path.join(self.tmp, "b.wav"), audio.to_bytes(stereo), channels=2, rate=44100)
        pcm = audio.read_wav(path)
        self.assertAlmostEqual(audio.seconds(pcm), 1.0, delta=0.01)
        self.assertGreater(audio.level(pcm), 4000)

    def test_8_and_24_bit(self):
        eight = bytes((128 + int(100 * math.sin(i / 5))) % 256 for i in range(8000))
        pcm = audio.read_wav(write_wav(os.path.join(self.tmp, "c.wav"), eight, width=1, rate=8000))
        self.assertAlmostEqual(audio.seconds(pcm), 1.0, delta=0.01)
        three = b"".join(int(1000 * i).to_bytes(3, "little", signed=True) for i in range(-100, 100))
        pcm = audio.read_wav(write_wav(os.path.join(self.tmp, "d.wav"), three, width=3))
        self.assertEqual(len(pcm), 400)

    def test_bad_files(self):
        with self.assertRaises(audio.AudioError):
            audio.read_wav(os.path.join(self.tmp, "missing.wav"))
        junk = os.path.join(self.tmp, "junk.wav")
        with open(junk, "wb") as fh:
            fh.write(b"not a wav file at all")
        with self.assertRaises(audio.AudioError):
            audio.read_wav(junk)

    def test_speech_detection(self):
        self.assertFalse(audio.has_speech(silence(2)))
        self.assertFalse(audio.has_speech(silence(1) + tone(0.06) + silence(1)))      # a click
        self.assertTrue(audio.has_speech(silence(0.5) + tone(0.8, amp=3000) + silence(0.5)))
        self.assertTrue(audio.has_speech(tone(1.5, amp=3000)))          # speech from the very first frame
        quiet_room = audio.to_bytes(int(150 * math.sin(i)) for i in range(32000))
        self.assertFalse(audio.has_speech(quiet_room))

    def test_endpointer_stops_after_speech_and_silence_only(self):
        ep = audio.Endpointer(silence=0.6)
        self.assertFalse(ep.feed(silence(2)))           # never stops before speech
        self.assertFalse(ep.feed(tone(1.0)))
        self.assertTrue(ep.heard)
        self.assertFalse(ep.feed(silence(0.3)))
        self.assertTrue(ep.feed(silence(0.4)))
        off = audio.Endpointer(silence=0)
        off.feed(tone(1.0) + silence(3))
        self.assertTrue(off.heard)

    def test_wav_stream_strips_a_header_and_keeps_raw(self):
        pcm = tone(0.2)
        s = audio.WavStream()
        data = audio.wav_bytes(pcm)
        out = b"".join(s.feed(data[i:i + 7]) for i in range(0, len(data), 7))
        self.assertEqual(out, pcm)
        self.assertEqual(s.info, (1, 2, audio.RATE))
        raw = audio.WavStream()
        self.assertEqual(raw.feed(pcm[:5]) + raw.feed(pcm[5:]), pcm)
        self.assertIsNone(raw.info)


class EngineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.exe = fake_engine(self.tmp)
        self.model = os.path.join(self.tmp, "ggml-test.bin")
        open(self.model, "wb").close()
        self.log = os.path.join(self.tmp, "calls.log")

    def engine(self, replies, fail=False):
        env = {"FAKE_STT_REPLIES": json.dumps(replies), "FAKE_STT_LOG": self.log}
        if fail:
            env["FAKE_STT_FAIL"] = "1"

        def run(argv, **kw):
            return subprocess.run(argv, env=dict(os.environ, **env), **kw)
        return stt.WhisperCli(self.exe, self.model, threads=2, run=run)

    def calls(self):
        with open(self.log, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh]

    def test_transcribes_and_reports_the_language(self):
        t = self.engine({"auto": ["Karanlık moda geç.", "tr"]}).transcribe(tone(1.0), "auto")
        self.assertEqual((t.text, t.language, t.retried), ("Karanlık moda geç.", "tr", False))
        argv = self.calls()[0]
        self.assertEqual(argv[argv.index("-l") + 1], "auto")
        self.assertEqual(argv[argv.index("-t") + 1], "2")
        self.assertIn("-oj", argv)
        self.assertNotIn("-ac", argv)

    def test_misdetected_language_is_retried_in_the_ui_language(self):
        t = self.engine({"auto": ["C'est si tu es mon", "fr"], "tr": ["Sesi tamamen kapat.", "tr"]}) \
            .transcribe(tone(1.0), "auto", fallback="tr")
        self.assertEqual((t.text, t.language, t.retried), ("Sesi tamamen kapat.", "tr", True))
        self.assertEqual([c[c.index("-l") + 1] for c in self.calls()], ["auto", "tr"])

    def test_a_fixed_language_is_never_retried(self):
        t = self.engine({"en": ["Lock the screen.", "en"]}).transcribe(tone(1.0), "en", fallback="tr")
        self.assertEqual(t.text, "Lock the screen.")
        self.assertEqual(len(self.calls()), 1)

    def test_silence_markers_and_stock_phrases_are_nothing(self):
        for text in ("[BLANK_AUDIO]", " (music) ", "Thank you.", "Altyazı M.K.",
                     "Lütfen izlediğiniz için teşekkürler.", "Abone olmayı unutmayın!"):
            self.assertEqual(stt.clean(text), "", text)
        self.assertEqual(stt.clean(" [MUSIC] Turn on dark mode. "), "Turn on dark mode.")

    def test_failures_are_explained(self):
        with self.assertRaises(stt.VoiceError) as cm:
            self.engine({}, fail=True).transcribe(tone(1.0), "en")
        self.assertIn("failed to load model", str(cm.exception))
        self.assertIn("Visual C++", stt.engine_failure(0xC0000135, "", stt.WHISPER_CPP))
        self.assertIn("libgomp1", stt.engine_failure(127, "error while loading shared libraries: libgomp.so.1"))
        missing = stt.WhisperCli(os.path.join(self.tmp, "nope"), self.model)
        with self.assertRaises(stt.VoiceError):
            missing.transcribe(tone(1.0), "en")

    def test_version_check(self):
        ok, info = self.engine({}).version()
        self.assertTrue(ok)
        self.assertIn("fake", info)

    def test_finding_the_engine_and_the_model(self):
        home = os.path.join(self.tmp, "home")
        self.assertIsNone(stt.find_engine("", home, which=lambda p: None))
        sub = os.path.join(home, "engine", "sherpa-onnx-v9", "sherpa-onnx-v9-linux-x64-shared-no-tts", "bin")
        os.makedirs(sub)
        exe = os.path.join(sub, stt.PROGRAMS[stt.SHERPA])
        open(exe, "w").close()
        self.assertEqual(stt.find_engine("", home, which=lambda p: None), exe)
        self.assertEqual(stt.kind_of(exe), stt.SHERPA)
        self.assertEqual(stt.find_engine(self.exe, home), self.exe)                   # the setting wins
        self.assertEqual(stt.kind_of(self.exe), stt.WHISPER_CPP)
        self.assertEqual(stt.find_engine("", os.path.join(self.tmp, "none"),
                                         which=lambda p: "/usr/bin/" + p if p.startswith("whisper") else None),
                         "/usr/bin/" + stt.PROGRAMS[stt.WHISPER_CPP])                  # a distribution package
        self.assertIsNone(stt.find_model("small", home))
        model = stt.model_path("small", home)
        os.makedirs(model)
        for name in ("small-encoder.int8.onnx", "small-decoder.int8.onnx"):
            open(os.path.join(model, name), "w").close()
        self.assertIsNone(stt.find_model("small", home))                  # the tokens are missing
        open(os.path.join(model, "small-tokens.txt"), "w").close()
        self.assertEqual(stt.find_model("small", home), model)
        self.assertEqual(stt.find_model(self.model, home, kind=stt.WHISPER_CPP), self.model)   # a ggml file

    def test_from_config_says_how_to_set_it_up(self):
        cfg = make_config(voice_engine="", lang="en")
        old = os.environ.get("NLSH_VOICE_HOME")
        os.environ["NLSH_VOICE_HOME"] = os.path.join(self.tmp, "empty")
        self.addCleanup(lambda: os.environ.pop("NLSH_VOICE_HOME") if old is None
                        else os.environ.__setitem__("NLSH_VOICE_HOME", old))
        from nlsh import i18n
        with i18n.use("en"):
            if not (shutil.which("whisper-cli") or shutil.which("sherpa-onnx-offline")):
                with self.assertRaises(stt.VoiceError) as cm:
                    stt.from_config(cfg)
                self.assertIn("ai voice setup", str(cm.exception))
            sherpa, model_dir = fake_sherpa(self.tmp)
            cfg.voice_engine = sherpa
            with self.assertRaises(stt.VoiceError) as cm:
                stt.from_config(cfg)
            self.assertIn("ai voice setup", str(cm.exception))         # the model is missing
            cfg.voice_model = model_dir
            self.assertIsInstance(stt.from_config(cfg), stt.SherpaOnnx)
            cfg.voice_engine, cfg.voice_model = self.exe, "small"
            with self.assertRaises(stt.VoiceError) as cm:
                stt.from_config(cfg)
            self.assertIn("ggml", str(cm.exception))                   # whisper-cli needs its own model file
            cfg.voice_model = self.model
            self.assertIsInstance(stt.from_config(cfg), stt.WhisperCli)


class SherpaEngineTest(unittest.TestCase):
    """The default engine's driver, with a stand-in sherpa-onnx-offline."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.exe, self.model = fake_sherpa(self.tmp)
        self.log = os.path.join(self.tmp, "calls.log")

    def engine(self, replies, fail=False, model=None):
        env = {"FAKE_STT_REPLIES": json.dumps(replies), "FAKE_STT_LOG": self.log}
        if fail:
            env["FAKE_STT_FAIL"] = "1"

        def run(argv, **kw):
            return subprocess.run(argv, env=dict(os.environ, **env), **kw)
        return stt.SherpaOnnx(self.exe, model or self.model, threads=3, run=run)

    def calls(self):
        with open(self.log, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh]

    def test_command_line_and_result(self):
        t = self.engine({"auto": ["İndirilenler klasörünü aç.", "tr"]}).transcribe(tone(1.0), "auto")
        self.assertEqual((t.text, t.language, t.retried), ("İndirilenler klasörünü aç.", "tr", False))
        argv = self.calls()[0]
        self.assertIn("--whisper-language=", argv)               # empty: detect
        self.assertIn("--num-threads=3", argv)
        self.assertIn("--model-type=whisper", argv)
        self.assertTrue(any(a.startswith("--whisper-encoder=") and a.endswith("small-encoder.int8.onnx")
                            for a in argv))

    def test_misdetection_retry_and_fixed_language(self):
        t = self.engine({"auto": ["Mój to tłać.", "pl"], "tr": ["Bluetooth'u aç.", "tr"]}).transcribe(
            tone(1.0), "auto", fallback="tr")
        self.assertEqual((t.text, t.retried), ("Bluetooth'u aç.", True))
        self.assertEqual([c[[a.startswith("--whisper-language=") for a in c].index(True)] for c in self.calls()],
                         ["--whisper-language=", "--whisper-language=tr"])

    def test_failure_message_without_the_source_position(self):
        with self.assertRaises(stt.VoiceError) as cm:
            self.engine({}, fail=True).transcribe(tone(1.0), "en")
        self.assertIn("failed to load model", str(cm.exception))
        self.assertNotIn("parse-options.cc", str(cm.exception))
        empty = os.path.join(self.tmp, "empty-model")
        os.makedirs(empty)
        with self.assertRaises(stt.VoiceError):
            self.engine({}, model=empty).transcribe(tone(1.0), "en")
        self.assertIn("ai voice setup", stt.engine_failure(0xC0000135, "", stt.SHERPA))

    def test_version_check(self):
        self.assertEqual(self.engine({}).version(), (True, "sherpa-onnx"))

    def test_voice_home(self):
        self.assertEqual(stt.voice_home({"NLSH_VOICE_HOME": "/x"}), "/x")
        if not WINDOWS:
            self.assertEqual(stt.voice_home({"XDG_DATA_HOME": "/d", "HOME": "/h"}), "/d/nlsh-voice")
            self.assertEqual(stt.voice_home({"HOME": "/h"}), "/h/.local/share/nlsh-voice")


class StubRecorder:
    """Plays back PCM in 100 ms chunks, like a microphone."""

    def __init__(self, pcm):
        self.pcm = pcm
        self.pos = 0
        self.started = self.stopped = False

    def start(self):
        self.started = True

    def read(self, timeout=0.1):
        chunk = self.pcm[self.pos:self.pos + audio.BYTES_PER_SECOND // 10]
        self.pos += len(chunk)
        return chunk

    def stop(self):
        self.stopped = True
        return b""


class FakeClock:
    def __init__(self, rec):
        self.rec = rec

    def __call__(self):
        return self.rec.pos / audio.BYTES_PER_SECOND


class CaptureTest(unittest.TestCase):
    def listen(self, pcm, **kw):
        rec = StubRecorder(pcm)
        out, ep = capture.listen(rec, clock=FakeClock(rec), **kw)
        self.assertTrue(rec.started and rec.stopped)
        return out, ep

    def test_stops_on_silence_after_speech(self):
        pcm, ep = self.listen(silence(0.5) + tone(1.0) + silence(5), max_seconds=15, silence=0.8)
        self.assertTrue(ep.heard)
        self.assertLess(audio.seconds(pcm), 2.6)

    def test_stops_at_the_maximum_length(self):
        pcm, ep = self.listen(silence(30), max_seconds=2, silence=0.8)
        self.assertFalse(ep.heard)
        self.assertLessEqual(audio.seconds(pcm), 2.2)

    def test_stops_on_enter(self):
        presses = iter([False] * 5 + [True])
        pcm, _ep = self.listen(tone(10), max_seconds=15, silence=0.8, stop=lambda: next(presses))
        self.assertAlmostEqual(audio.seconds(pcm), 0.6, delta=0.15)

    def test_level_callback(self):
        seen = []
        self.listen(tone(0.5) + silence(2), max_seconds=15, silence=0.5,
                    on_level=lambda lv, t, heard: seen.append((lv, heard)))
        self.assertTrue(any(heard for _lv, heard in seen))

    def test_digital_silence_is_reported(self):
        with self.assertRaises(capture.CaptureError):
            voice.check_signal(silence(1))
        voice.check_signal(tone(0.2))          # no error

    @unittest.skipIf(WINDOWS, "a recorder program on standard output is the Linux path")
    def test_pipe_recorder_reads_a_programs_output(self):
        pcm = tone(0.4)
        script = ("import sys, time\n"
                  f"data = bytes.fromhex({pcm.hex()!r})\n"
                  "for i in range(0, len(data), 640):\n"
                  "    sys.stdout.buffer.write(data[i:i+640]); sys.stdout.buffer.flush(); time.sleep(0.002)\n"
                  "time.sleep(30)\n")
        rec = capture.PipeRecorder("fake-record", [sys.executable, "-c", script])
        rec.start()
        got = b""
        for _i in range(100):
            got += rec.read(0.05)
            if len(got) >= len(pcm):
                break
        got += rec.stop()
        self.assertEqual(got, pcm)
        self.assertIsNotNone(rec.proc.returncode)          # stopped, not left running

    @unittest.skipIf(WINDOWS, "Linux path")
    def test_pipe_recorder_that_fails_says_why(self):
        rec = capture.PipeRecorder("fake-record", [sys.executable, "-c",
                                                   "import sys; sys.stderr.write('no such device\\n'); sys.exit(1)"])
        rec.start()
        with self.assertRaises(capture.CaptureError) as cm:
            for _i in range(50):
                rec.read(0.05)
        self.assertIn("no such device", str(cm.exception))
        rec.stop()

    def test_linux_recorder_choice_and_device(self):
        self.assertEqual(capture.linux_recorder(lambda p: "/usr/bin/" + p).name, "pw-record")
        self.assertEqual(capture.linux_recorder(lambda p: "/usr/bin/arecord" if p == "arecord" else None).name,
                         "arecord")
        self.assertIsNone(capture.linux_recorder(lambda p: None))
        argv = dict(capture.LINUX_RECORDERS)["pw-record"]
        self.assertEqual(argv[-1], "-")                    # raw PCM on standard output
        self.assertIn("16000", argv)


class FakeVoice:
    def __init__(self, text=None, error=None):
        self.text, self.error = text, error
        self.stops = []

    def hear(self, stop):
        self.stops.append(stop)
        if self.error:
            raise self.error
        return self.text


class GuiVoiceTest(unittest.TestCase):
    def controller(self, fake_voice, acts=None):
        from nlsh.gui import LauncherController
        from tests.test_gui import FakeService, FakeView

        class View(FakeView):
            def __init__(self):
                super().__init__()
                self.entry = ""
                self.listening = []

            def set_entry(self, text):
                self.entry = text

            def set_listening(self, on):
                self.listening.append(on)

        view, svc = View(), FakeService(acts or {})
        return LauncherController(lambda: svc, view, spawn=lambda fn: fn(), voice=fake_voice), view, svc

    def test_recognised_text_only_fills_the_entry(self):
        c, view, svc = self.controller(FakeVoice("turn on dark mode"))
        c.voice_toggle()
        self.assertEqual(view.entry, "turn on dark mode")
        self.assertEqual(svc.acted, [])                 # nothing was sent: the user presses Enter
        self.assertEqual(svc.runs, [])
        self.assertEqual(c.state, "idle")
        self.assertEqual(view.listening, [True, False])

    def test_speech_cancels_a_pending_confirmation(self):
        from tests.test_gui import RISKY
        c, view, svc = self.controller(FakeVoice("pdf'leri taşı"), acts={"pdf'leri taşı": RISKY})
        c.submit("pdf'leri taşı")
        self.assertEqual(c.state, "confirm")
        c.voice_toggle()                                # the same sentence, spoken: no confirmation
        self.assertEqual(svc.runs, [])
        self.assertIsNone(c.pending_token)
        self.assertEqual(c.state, "idle")
        c.submit(view.entry)                            # Enter: a new preview, not a run
        self.assertEqual(c.state, "confirm")
        self.assertEqual(svc.runs, [])

    def test_errors_and_nothing_heard_are_shown(self):
        c, view, _svc = self.controller(FakeVoice(error=capture.CaptureError("no microphone")))
        c.voice_toggle()
        self.assertEqual(view.shown[-1], ("error", "no microphone"))
        c, view, _svc = self.controller(FakeVoice(""))
        c.voice_toggle()
        self.assertEqual(view.shown[-1][0], "warning")
        self.assertEqual(view.entry, "")
        c, view, _svc = self.controller(None)
        c.voice_toggle()
        self.assertIn("ai voice setup", view.shown[-1][1])

    def test_second_press_stops_listening(self):
        holder = {}

        class Slow:
            def hear(self, stop):
                holder["stop"] = stop
                return "x"
        c, view, _svc = self.controller(Slow())
        c.spawn = lambda fn: holder.setdefault("job", fn)       # not run yet: still listening
        c.voice_toggle()
        self.assertEqual(c.state, "listening")
        c.submit("ignored while listening")
        c.voice_toggle()
        holder["job"]()
        self.assertTrue(holder["stop"].is_set())
        self.assertEqual(c.state, "idle")


def nlsh(args, env, stdin=None, timeout=60):
    proc = subprocess.run([sys.executable, BIN] + args, env=env, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout,
                          stdin=subprocess.DEVNULL if stdin is None else None, input=stdin)
    return proc.returncode, proc.stdout, proc.stderr


class VoiceCliTest(unittest.TestCase):
    """`ai voice --file` through the real CLI, a fake whisper-cli and the stub model server."""

    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.exe, self.model = fake_sherpa(self.tmp)             # the default engine
        self.clip = write_wav(os.path.join(self.tmp, "clip.wav"), silence(0.3) + tone(1.0, amp=3000) + silence(0.3))
        self.runner_log = os.path.join(self.tmp, "runner.log")

    def env(self, stub, heard, lang="auto", detected=None, **extra):
        return isolated_env(NLSH_ENDPOINT=stub.url, NLSH_PIPELINE="single", NLSH_LANG="en",
                            NLSH_VOICE_ENGINE=self.exe, NLSH_VOICE_MODEL=self.model, NLSH_VOICE_LANG=lang,
                            NLSH_VOICE_HOME=os.path.join(self.tmp, "voice-home"),
                            NLSH_TEST_RUNNER_LOG=self.runner_log,
                            FAKE_STT_REPLIES=json.dumps({"*": [heard, detected or "en"]}), **extra)

    def executed(self):
        if not os.path.exists(self.runner_log):
            return []
        with open(self.runner_log, encoding="utf-8") as fh:
            return [json.loads(line) for line in fh if '"execute"' in line]

    def test_dry_run_shows_what_was_heard_and_the_plan(self):
        rules = [{"stage": "act", "match": "dark mode", "reply": {"action": "theme_set", "params": {"mode": "dark"}}}]
        with StubServer(rules) as stub:
            rc, out, err = nlsh(["voice", "--file", self.clip, "--dry-run"], self.env(stub, "Turn on dark mode."))
        self.assertEqual(rc, 0, err)
        self.assertIn("Heard: “Turn on dark mode.”", err)
        self.assertLess(err.index("Heard:"), err.index("dry run"))       # shown before anything else
        self.assertIn("dry run, nothing was done", err)
        self.assertEqual(self.executed(), [])

    @unittest.skipIf(WINDOWS, "the Windows backend (preview only) has no confirm actions")
    def test_a_confirm_action_still_needs_a_typed_yes(self):
        rules = [{"stage": "act", "match": "ower off", "reply": {"action": "poweroff", "params": {}}}]
        with StubServer(rules) as stub:
            rc, _out, err = nlsh(["voice", "--file", self.clip], self.env(stub, "Power off the computer."),
                                 stdin="")
        self.assertEqual(rc, 3, err)
        self.assertIn("Do you confirm?", err)
        self.assertIn("Cancelled; nothing was done.", err)
        self.assertEqual(self.executed(), [])

    def test_a_shell_command_is_only_printed(self):
        rules = [{"stage": "act", "match": "", "reply": {"action": "none", "params": {}}},
                 {"stage": "gen", "match": "largest", "reply": {"command": "du -ah . | sort -rh | head -n 10",
                                                                 "note": "Ten largest."}}]
        with StubServer(rules) as stub:
            rc, out, err = nlsh(["voice", "--file", self.clip], self.env(stub, "Show the ten largest files here."))
            rc2, out2, err2 = nlsh(["voice", "--file", self.clip, "--dry-run"],
                                   self.env(stub, "Show the ten largest files here."))
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "du -ah . | sort -rh | head -n 10")
        self.assertEqual(self.executed(), [])
        self.assertEqual((rc2, out2.strip()), (0, "du -ah . | sort -rh | head -n 10"))
        self.assertIn("nlsh never runs it", err2)

    def test_pending_file_for_the_shell_integration(self):
        rules = [{"stage": "act", "match": "", "reply": {"action": "none", "params": {}}},
                 {"stage": "gen", "match": "", "reply": {"command": "uptime", "note": ""}}]
        pending = os.path.join(self.tmp, "pending.1")
        with StubServer(rules) as stub:
            rc, out, err = nlsh(["voice", "--pending", pending, "--file", self.clip], self.env(stub, "How long up?"))
        self.assertEqual((rc, out), (0, ""), err)
        with open(pending, encoding="utf-8") as fh:
            self.assertEqual(fh.read(), "uptime\n")

    def test_transcribe_only(self):
        with StubServer([]) as stub:
            rc, out, err = nlsh(["listen", "--file", self.clip, "--transcribe"], self.env(stub, "Karanlık moda geç.",
                                                                                     detected="tr"))
        self.assertEqual(rc, 0, err)
        self.assertEqual(out.strip(), "Karanlık moda geç.")
        self.assertEqual([r for r in stub.requests if r["stage"] != "pull"], [])     # no model call

    def test_silence_and_nothing_recognised(self):
        quiet = write_wav(os.path.join(self.tmp, "quiet.wav"), silence(2))
        with StubServer([]) as stub:
            rc, _out, err = nlsh(["voice", "--file", quiet, "--dry-run"], self.env(stub, "Thank you."))
            self.assertEqual(rc, 3)
            self.assertIn("No speech was heard", err)
            rc, _out, err = nlsh(["voice", "--file", self.clip, "--dry-run"], self.env(stub, "Thank you."))
            self.assertEqual(rc, 3)
            self.assertIn("Nothing was recognised", err)
            self.assertEqual(stub.requests, [])

    def test_not_set_up(self):
        env = isolated_env(NLSH_LANG="en", NLSH_VOICE_HOME=os.path.join(self.tmp, "empty"),
                           NLSH_VOICE_ENGINE=os.path.join(self.tmp, "no-such-engine"))
        rc, _out, err = nlsh(["voice", "--file", self.clip], env)
        self.assertEqual(rc, 1)
        self.assertIn("voice_engine", err)
        self.assertNotIn("Traceback", err)

    def test_whisper_cpp_engine(self):
        rules = [{"stage": "act", "match": "dark", "reply": {"action": "theme_set", "params": {"mode": "dark"}}}]
        ggml = os.path.join(self.tmp, "ggml-small-q8_0.bin")
        open(ggml, "wb").close()
        with StubServer(rules) as stub:
            env = self.env(stub, "Turn on dark mode.")
            env.update(NLSH_VOICE_ENGINE=fake_engine(self.tmp), NLSH_VOICE_MODEL=ggml)
            rc, _out, err = nlsh(["voice", "--file", self.clip, "--dry-run"], env)
        self.assertEqual(rc, 0, err)
        self.assertIn("Heard: “Turn on dark mode.”", err)

    def test_turkish_ui(self):
        rules = [{"stage": "act", "match": "kilitle", "reply": {"action": "screen_lock", "params": {}}}]
        with StubServer(rules) as stub:
            env = self.env(stub, "Ekranı kilitle.", detected="tr")
            env["NLSH_LANG"] = "tr"
            rc, _out, err = nlsh(["dinle", "--file", self.clip, "--dry-run"], env)
        self.assertEqual(rc, 0, err)
        self.assertIn("Duyulan: “Ekranı kilitle.”", err)


class _Files(http.server.SimpleHTTPRequestHandler):
    def log_message(self, *args):
        pass


class SetupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.www = os.path.join(self.tmp, "www")
        os.makedirs(self.www)
        handler = lambda *a, **kw: _Files(*a, directory=self.www, **kw)      # noqa: E731
        self.httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), handler)
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()
        self.addCleanup(self.httpd.server_close)
        self.addCleanup(self.httpd.shutdown)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}/" + "{file}"

    def publish(self, name, data):
        with open(os.path.join(self.www, name), "wb") as fh:
            fh.write(data)
        return len(data), hashlib.sha256(data).hexdigest()

    def test_download_checks_size_and_sha256(self):
        size, sha = self.publish("m.bin", b"model data" * 1000)
        dest = os.path.join(self.tmp, "out", "m.bin")
        voicesetup.download(self.url.format(file="m.bin"), dest, size, sha, stream=io.StringIO())
        with open(dest, "rb") as fh:
            self.assertEqual(fh.read(), b"model data" * 1000)
        bad = os.path.join(self.tmp, "out", "bad.bin")
        with self.assertRaises(voicesetup.SetupError):
            voicesetup.download(self.url.format(file="m.bin"), bad, size, "0" * 64, stream=io.StringIO())
        self.assertFalse(os.path.exists(bad) or os.path.exists(bad + ".part"))
        with self.assertRaises(voicesetup.SetupError):
            voicesetup.download(self.url.format(file="missing.bin"), bad, size, sha, stream=io.StringIO())

    def test_unsafe_archives_are_refused(self):
        evil = os.path.join(self.tmp, "evil.zip")
        with zipfile.ZipFile(evil, "w") as zf:
            zf.writestr("../escape.txt", "x")
        with self.assertRaises(voicesetup.SetupError):
            voicesetup.extract(evil, os.path.join(self.tmp, "target"))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "escape.txt")))
        self.assertFalse(os.path.exists(os.path.join(self.tmp, "target")))

    def test_git_blob_checksum(self):
        data = b"tokens\n" * 100
        size, _sha = self.publish("t.txt", data)
        blob = hashlib.sha1(b"blob %d\0" % size + data).hexdigest()
        dest = os.path.join(self.tmp, "out", "t.txt")
        voicesetup.download(self.url.format(file="t.txt"), dest, size, stream=io.StringIO(), git_sha1=blob)
        self.assertTrue(os.path.isfile(dest))
        with self.assertRaises(voicesetup.SetupError):
            voicesetup.download(self.url.format(file="t.txt"), dest + "2", size, stream=io.StringIO(),
                                git_sha1="0" * 40)
        with self.assertRaises(voicesetup.SetupError):          # no checksum: never downloaded
            voicesetup.download(self.url.format(file="t.txt"), dest + "3", size, stream=io.StringIO())

    def engine_archive(self):
        """A release-like .tar.bz2 holding a sherpa-onnx-offline that answers --help."""
        import tarfile
        exe, _model = fake_sherpa(os.path.join(self.tmp))
        buf = io.BytesIO()
        name = "sherpa-onnx-v9-linux-x64-shared-no-tts.tar.bz2"
        with tarfile.open(fileobj=buf, mode="w:bz2") as tf:
            tf.add(exe, "sherpa-onnx-v9-linux-x64-shared-no-tts/bin/sherpa-onnx-offline")
        return name, buf.getvalue()

    def test_interactive_setup_asks_then_downloads_and_checks(self):
        if WINDOWS:
            self.skipTest("the installed engine must be an .exe on Windows")
        name, data = self.engine_archive()
        size, sha = self.publish(name, data)
        files = []
        for fname, content in (("base-encoder.int8.onnx", b"e" * 2000), ("base-decoder.int8.onnx", b"d" * 3000),
                               ("base-tokens.txt", b"t" * 100)):
            fsize, fsha = self.publish(fname, content)
            if fname.endswith(".txt"):
                files.append(stt.ModelFile(fname, fsize, git_sha1=hashlib.sha1(b"blob %d\0" % fsize + content)
                                           .hexdigest()))
            else:
                files.append(stt.ModelFile(fname, fsize, fsha))
        cfg = make_config(voice_engine="", voice_model="base", lang="en")
        home = os.path.join(self.tmp, "voice-home")
        from nlsh import i18n
        engines = {"linux-x64": (name, size, sha)}
        patched = dict(stt.MODELS)
        patched["base"] = stt.Model("base", "x/y", "0" * 40, files, 300, stt.MODELS["base"].note)
        old = stt.MODELS
        stt.MODELS = patched
        self.addCleanup(setattr, stt, "MODELS", old)
        with i18n.use("en"):
            out = io.StringIO()
            asked = []
            rc = voicesetup.interactive(cfg, ask=lambda p: asked.append(p) or False, stream=out, home=home,
                                        which=lambda p: None, key="linux-x64", engines=engines,
                                        engine_url=self.url, model_url=self.url)
            self.assertEqual(rc, 1)
            self.assertEqual(len(asked), 1)
            self.assertIn("Nothing was downloaded", out.getvalue())
            self.assertFalse(os.path.exists(os.path.join(home, "engine")))
            out = io.StringIO()
            rc = voicesetup.interactive(cfg, ask=lambda p: True, stream=out, home=home, which=lambda p: None,
                                        key="linux-x64", engines=engines, engine_url=self.url, model_url=self.url)
        self.assertEqual(rc, 0, out.getvalue())
        self.assertIn("the engine starts (sherpa-onnx)", out.getvalue())
        exe = stt.find_engine("", home, which=lambda p: None)
        self.assertTrue(exe and os.access(exe, os.X_OK))
        self.assertEqual(stt.kind_of(exe), stt.SHERPA)
        self.assertTrue(stt.find_model("base", home))
        self.assertFalse(os.listdir(os.path.join(home, "downloads")))       # the archive was removed

    def test_platform_keys_and_pinned_checksums(self):
        self.assertEqual(voicesetup.platform_key("win32", "AMD64"), "windows-x64")
        self.assertEqual(voicesetup.platform_key("linux", "x86_64"), "linux-x64")
        self.assertIsNone(voicesetup.platform_key("linux", "aarch64"))
        self.assertIsNone(voicesetup.platform_key("darwin", "arm64"))
        for key, (file, size, sha) in voicesetup.ENGINES.items():
            self.assertEqual(len(sha), 64, key)
            self.assertGreater(size, 1_000_000, key)
            self.assertIn(voicesetup.ENGINE_RELEASE, file)
        for model in stt.MODELS.values():
            self.assertEqual(len(model.commit), 40, model.name)
            for f in model.files:
                self.assertTrue((f.sha256 and len(f.sha256) == 64) or (f.git_sha1 and len(f.git_sha1) == 40), f.name)
            self.assertEqual(len(model.files), 3, model.name)          # encoder, decoder, tokens
        self.assertIn(stt.DEFAULT_MODEL, stt.MODELS)


class VoiceConfigTest(unittest.TestCase):
    def test_settings(self):
        from nlsh import config as config_mod
        tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, tmp, True)
        path = os.path.join(tmp, "c.toml")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write('voice_lang = "TR"\nvoice_max_seconds = 500\nvoice_silence = -1\nvoice_model = "base"\n')
        cfg = config_mod.load(path=path, environ={}, system_path=os.path.join(tmp, "none.toml"))
        self.assertEqual((cfg.voice_lang, cfg.voice_max_seconds, cfg.voice_silence, cfg.voice_model),
                         ("tr", 120.0, 0.0, "base"))
        self.assertEqual(cfg.problems, [])
        cfg = config_mod.load(path=path, environ={"NLSH_VOICE_LANG": "de"}, system_path=os.path.join(tmp, "n.toml"))
        self.assertEqual(cfg.voice_lang, "tr")
        self.assertTrue(cfg.problems)


if __name__ == "__main__":
    unittest.main()
