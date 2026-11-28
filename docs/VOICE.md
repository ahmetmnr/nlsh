# Voice control (0.6.0)

Türkçe özet: [README.tr.md, "Sesli komut"](../README.tr.md#sesli-komut-060).

Say the request instead of typing it. What nlsh heard is shown first; from there
on it is exactly a typed sentence:

```
user@pc:~$ ai voice
nlsh: Press Enter and speak; Enter again stops (a pause or 15 s also stop).
nlsh: listening… (Enter: stop) [#######-----]  1.6 s
nlsh: Heard: “Turn on dark mode.”  (en, 1.6 s)
nlsh: Theme: The dark theme will be applied.
nlsh: The dark theme was applied.
```

- **Offline.** Speech is recognised on this machine by
  [sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx) running OpenAI's multilingual
  Whisper `small` model (ONNX, 8-bit). After the one-time download nothing needs
  the network.
- **Optional, and not in the package.** nlsh itself stays standard-library
  Python; the recogniser is an external program (`sherpa-onnx-offline`) that nlsh
  runs as a subprocess. `ai voice setup` downloads it and the model after asking,
  checks the checksums their publishers show, and keeps them in their own
  directory.
- **English and Turkish**, detected per request (`voice_lang = "auto"`) or fixed.
- **The same code on Ubuntu and Windows.** Microphone capture needs nothing new:
  `pw-record` / `arecord` on Ubuntu (both on a stock 24.04 desktop), the winmm
  waveIn API through `ctypes` on Windows.

**Contents:** [Safety](#safety) · [Setup on Ubuntu](#setup-on-ubuntu-2404) ·
[Setup on Windows](#setup-on-windows-11-preview) ·
[First live test on Windows](#first-live-test-on-windows) · [Using it](#using-it) ·
[Settings](#settings) · [Choosing the engine](#choosing-the-engine-measurements) ·
[Speech eval](#speech-eval) · [What was not tested](#what-was-not-tested) ·
[Troubleshooting](#troubleshooting) · [Removing it](#removing-it)

## Safety

A misheard sentence can do no more than a mistyped one:

- The recognised sentence is printed (the window: put into the entry) **before**
  anything else happens.
- It then goes through the same path as `ai <sentence>`: the action selector, the
  registry's validation, the same previews.
- `confirm` actions (moving or trashing files, emptying the trash, closing an
  application, suspend, restart, power off) still need a **typed** `y` - never a
  spoken one. In the window a spoken sentence cancels a pending confirmation, and
  only a key press (Enter) confirms.
- On the shell path the command is only printed or put on your prompt, never run.
- Silence and noise are not sent to the recogniser (a simple energy check), and
  Whisper's stock phrases for silence ("Thank you.", "Altyazı M.K.", "İzlediğiniz
  için teşekkürler") count as "nothing recognised".
- `--dry-run` shows the selection and what would run, and runs nothing.

## Setup on Ubuntu 24.04

```bash
ai voice setup          # shows what, how big and where; asks; downloads; checks
ai doctor               # "Speech engine", "Speech model", "Recorder", "Default input device"
ai voice --transcribe   # microphone test: Enter, speak, Enter -> prints what it heard
ai voice --dry-run      # the whole path, nothing is run
```

`ai voice setup` downloads, after a `[y/N]` question:

| What | From | Size | Checked against |
|---|---|---|---|
| `sherpa-onnx-v2.0.3-linux-x64-shared-no-tts.tar.bz2` (prebuilt CPU programs) | github.com/k2-fsa/sherpa-onnx releases | 27 MB | the release's SHA-256 asset digest |
| `small-encoder.int8.onnx`, `small-decoder.int8.onnx`, `small-tokens.txt` | huggingface.co/csukuangfj/sherpa-onnx-whisper-small, fixed commit | 375 MB | Git LFS SHA-256 (the tokens file: its git blob SHA-1) |

into `~/.local/share/nlsh-voice/` (`engine/sherpa-onnx-v2.0.3/`,
`models/whisper-small/`), never into the package or `~/.local/share/nlsh` (which
`install.sh` replaces). No compiler and no extra package: the Linux build is
sherpa-onnx's own manylinux2014 binary (glibc 2.17 or newer), unpacked with
Python's `tarfile` (no `bzip2` program needed). Recording uses `pw-record`
(pipewire-bin), else `arecord` (alsa-utils): both are on the Ubuntu 24.04 desktop
image. Other machines (arm64, macOS): build sherpa-onnx yourself and set
`voice_engine` to its `sherpa-onnx-offline`, or use whisper.cpp (below).

**whisper.cpp instead.** nlsh also drives whisper.cpp's `whisper-cli` - for
example Ubuntu 26.04's `whisper.cpp` package, or whisper.cpp's own prebuilt
binaries. Set `voice_engine` to the program and `voice_model` to a ggml model file
(`ggml-small-q8_0.bin` from huggingface.co/ggerganov/whisper.cpp was measured below).
`ai voice setup` does not download it: in the measurements it was as accurate but
about twice as slow with language detection, and much slower on fewer cores.

## Setup on Windows 11 (preview)

The full Windows port (PowerShell commands, real Windows actions, an installer) is a
later piece of work. What runs on Windows now, from the source tree with Python
3.11+ (python.org or the Microsoft Store), nothing else installed:

- `ai doctor`, `ai voice`, `ai voice setup`, `ai do --dry-run`, `ai actions`,
  `ai suggest` (a **bash** command for Ubuntu: Windows commands do not exist yet).
- The in-process broker (no nlshd: Windows has no Unix sockets for it).
- A small, honest set of Windows actions - theme light/dark, volume set/up/down,
  mute, open an application (Start menu), open a known folder, open a web address,
  web search, lock the screen, system information - that **preview only**: every
  one shows what it would do, and running one says that it is not implemented yet.
  Nothing on the system is changed.

The engine there is `sherpa-onnx-v2.0.3-win-x64-shared-MT-Release-no-tts.tar.bz2`
(31 MB, SHA-256 checked; built with the C runtime linked in, so no Visual C++
Redistributable is needed), installed with the model into
`%LOCALAPPDATA%\nlsh-voice\` (441 MB unpacked). The user-interface language follows
the Windows display language (`set NLSH_LANG=en` or `lang = "en"` to change it).

## First live test on Windows

On the test machine `ai voice setup` has already run, so the engine and the model
are in `%LOCALAPPDATA%\nlsh-voice`. In a terminal (Windows Terminal, cmd or
PowerShell), in the folder that holds this source tree:

```
windows\ai.cmd voice setup         -> "found: ..." twice, the check, "Ready."
windows\ai.cmd doctor              -> Speech engine / Speech model / Recorder: Windows (winmm) /
                                      Default input device: Microphone Array (...)
windows\ai.cmd voice --transcribe  -> Enter, say "turn on dark mode", Enter (or just pause)
```

You should see (shown in English here; on a Turkish Windows the messages are
Turkish):

```
nlsh: Press Enter and speak; Enter again stops (a pause or 15 s also stop).
nlsh: Heard: “Turn on dark mode.”  (en, 1.5 s)
Turn on dark mode.
```

(While you speak, a level meter `listening… (Enter: stop) [######------]  1.9 s`
moves on the line in between; it disappears when recording stops.)

Then the whole path, still changing nothing (`--dry-run`), and once without it. These
are real outputs from the test machine with recorded clips (`--file`) instead of the
microphone:

```
> windows\ai.cmd voice --file en01.wav --dry-run
nlsh: Heard: “Turn on Dark Mode.”  (en, 1.5 s)
nlsh: Theme: The dark theme will be applied. (Windows: preview only; nothing is changed yet.)
nlsh: What would run (dry run, nothing was done):
(nlsh) not implemented on Windows yet: HKCU\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize AppsUseLightTheme=0, SystemUsesLightTheme=0

> windows\ai.cmd voice --file tr04.wav --dry-run
nlsh: Heard: “İndirilenler klasörünü aç.”  (tr, 1.7 s)
nlsh: Open folder: The folder 'Downloads' will be opened. (Windows: preview only; nothing is changed yet.)
nlsh: What would run (dry run, nothing was done):
(nlsh) not implemented on Windows yet: explorer.exe C:\Users\<you>\Downloads

> windows\ai.cmd voice --file en10.wav --dry-run
nlsh: Heard: “Show the 10 largest files in this folder.”  (en, 1.7 s)
nlsh: Caution: 'du' is not installed on this system (or not on PATH).
nlsh: Caution: 'head' is not installed on this system (or not on PATH).
nlsh: Lists top 10 largest files by size.
nlsh: This is a bash command for Ubuntu; commands for Windows (PowerShell) are not implemented yet.
nlsh: Suggested shell command (dry run; nlsh never runs it):
find . -type f -exec du -h {} \; | sort -hr | head -10

> windows\ai.cmd voice --file en05.wav
nlsh: Heard: “Lock the screen.”  (en, 1.5 s)
nlsh: Lock screen: The screen will be locked. (Windows: preview only; nothing is changed yet.)
nlsh: The action failed: Running actions on Windows is not implemented yet in this version of nlsh; nothing was changed. Use --dry-run to see what it would do.
```

So for the live test: `windows\ai.cmd voice --dry-run`, Enter, say "lock the screen"
or "karanlık moda geç", and the preview appears; `windows\ai.cmd voice` without
`--dry-run` ends with "not implemented yet" on Windows.

If the meter stays at `[------------]` while you speak, or nlsh says the
microphone delivered only digital silence: Settings > Privacy & security >
Microphone > "Let desktop apps access your microphone" must be on, and the right
input device chosen in Settings > System > Sound. `windows\ai.cmd voice --file
clip.wav --dry-run` works without a microphone (any PCM WAV; it is converted).

## Using it

| | |
|---|---|
| `ai voice` (`ai listen`, `ai dinle`) | Enter starts, Enter stops; so do a 1.2 s pause after speech and 15 s at most. Then like `ai <sentence>`: an action (preview, typed confirmation when needed) or a shell command on your prompt (through the shell integration; printed otherwise). |
| `ai voice --dry-run` | The selection and what would run; nothing runs, and a shell command is printed instead of put on the prompt. |
| `ai voice --file clip.wav` | A recording instead of the microphone (any PCM WAV). |
| `ai voice --transcribe` | Only print what was heard (standard output). |
| `ai voice --lang tr` | This time Turkish (or `en`, `auto`). |
| `ai voice setup [--yes] [--model small\|base]` | Download the engine and a model. |
| The window (`ai window`) | The microphone button or Ctrl+M: listening, the same again (or a pause) stops; the sentence lands in the entry; Enter sends it. |

Without a terminal (piped input) recording starts at once and stops on a pause or
the maximum length.

## Settings

In `~/.config/nlsh/config.toml` (Windows: `%APPDATA%\nlsh\config.toml`) or as
`NLSH_<NAME>` environment variables:

| Setting | Default | |
|---|---|---|
| `voice_engine` | `""` | the program: empty = the one `ai voice setup` installed, else `sherpa-onnx-offline` or `whisper-cli` on PATH; or a path |
| `voice_model` | `"small"` | `small` (English and Turkish), `base` (smaller, faster, weak in Turkish), or a path: a sherpa-onnx Whisper model directory, or a ggml file for `whisper-cli` |
| `voice_lang` | `"auto"` | `auto` (English or Turkish, detected), `en`, `tr`. A fixed language is never misdetected. |
| `voice_silence` | `1.2` | seconds of quiet after speech that end a recording (0: only Enter) |
| `voice_max_seconds` | `15` | the longest recording |

With `auto`, a clip detected as some third language (Whisper does this with very
short Turkish clips: Burmese, Polish, Russian in the eval) is transcribed again in
the user-interface language; in the eval this recovers exactly the result of the
language given in advance.

## Choosing the engine: measurements

Candidates (researched in November 2026):

- **sherpa-onnx** (Apache-2.0) - prebuilt CPU programs for Windows x64 and Linux
  x64 on its GitHub releases with SHA-256 digests; runs Whisper exported to ONNX
  (int8); `sherpa-onnx-offline` prints one JSON line (text + detected language).
- **whisper.cpp** (MIT) - prebuilt CPU programs for Windows x64 and Ubuntu x64/arm64
  with SHA-256 digests, ggml models on Hugging Face with SHA-256; packaged in Ubuntu
  26.04 and Debian testing, not in 24.04. The Windows build needs the Visual C++
  Redistributable, the Linux one `libgomp1`.
- **Vosk** (Apache-2.0) - `libvosk` for both systems but no command-line program
  (nlsh would have to load the library into its own process), last binary release
  2022, one model per language (no detection), a 35 MB Turkish model without a
  published accuracy.
- Others with Turkish and CPU builds (faster-whisper needs pip; NVIDIA's and Qwen's
  newer models are ≥ 475 MB through sherpa-onnx and were not tried).

Measured on the 24 eval clips (12 English, 12 Turkish; TTS, see below), Windows 11,
Intel Core Ultra 9 285HX, **4 CPU threads, no GPU**, one engine run per clip (model
loading included). "Exact" = the transcript equals the sentence after normalising
case, punctuation and number words. Peak RAM = the process's peak working set.
"Auto" = the engine's own language detection (without nlsh's retry); "given" = the
clip's language passed in. All numbers and transcripts:
`eval/results/voice-engine-selection.json`.

| Engine, model | Download | Peak RAM | Exact (en / tr), auto | Median s, auto | Exact, given | Median s, given |
|---|---|---|---|---|---|---|
| Vosk small-en + small-tr | 41 + 37 MB | 167 MB | - (no detection) | - | 12/24 (10 / 2) | 0.7 |
| whisper.cpp tiny | 78 MB | 204 MB | 13/24 | 0.6 | | |
| whisper.cpp base | 148 MB | 318 MB | 15/24 (12 / 3) | 1.3 | 15/24 | 0.9 |
| sherpa-onnx base int8 | 160 MB | 327 MB | 13/24 (11 / 2) | 0.7 | 13/24 | 0.7 |
| whisper.cpp small-q5_1 | 190 MB | 505 MB | 18/24 (12 / 6) | 4.2 | 18/24 | 2.3 |
| whisper.cpp small-q8_0 | 264 MB | 579 MB | 18/24 (12 / 6) | 3.2 | 18/24 | 1.8 |
| whisper.cpp small (f16) | 488 MB | 806 MB | 18/24 (12 / 6) | 4.7 | 18/24 | 2.7 |
| **sherpa-onnx small int8** | **375 MB** | **683-716 MB** | **18/24 (12 / 6)** | **1.6** | **18/24** | **1.6** |
| whisper.cpp large-v3-turbo-q5_0 | 574 MB | 851 MB | 21/24 (12 / 9) | 20.1 | | ~10 |

The same on Linux (the prebuilt Linux programs inside WSL2 Ubuntu 24.04, same
machine, model on the Linux disk), and with fewer threads, which is closer to an
8 GB laptop without a GPU:

| | 4 threads, median / worst | 2 threads, median / worst | Max RSS |
|---|---|---|---|
| sherpa-onnx small int8 | 1.5 s / 4.5 s | **1.6 s / 4.4 s** | 687 MB |
| whisper.cpp small-q8_0 | 2.9 s / 5.9 s | 5.4 s / 8.6 s | 545 MB |

**Choice: sherpa-onnx with Whisper small (int8).** It is exactly as accurate as
whisper.cpp's small models on these clips. With language detection, which a
bilingual tool needs by default, it is twice as fast: whisper.cpp runs the audio
encoder twice (once to detect the language). Most of sherpa-onnx's time is loading
the model, so it barely slows down on two cores, where whisper.cpp takes 5-9 s. It
also needs neither the Visual C++ Redistributable on Windows nor `libgomp` on Linux.
The price: a larger download (406 MB instead of 274 MB) and ~120 MB more RAM. With
the 4B language model loaded (~3.2 GB) the recogniser's ~0.7 GB still fits an 8 GB
machine, and the two never run at the same time (recognition first, then the
request). `tiny` and `base` are fast but fail most Turkish clips ("Ekranı kilitli",
"kulağı sorunu", another language altogether); `large-v3-turbo` is clearly more
accurate but takes ~20 s per request on four CPU threads.

Tried and rejected on whisper.cpp: a shortened audio context (`-ac`, faster for
short clips) made Turkish transcripts repeat and garble (4/12 exact instead of 6);
greedy decoding instead of beam search was no faster (the encoder dominates); a
vocabulary prompt made Turkish worse (WER 27% instead of 21%).

## Speech eval

`eval/voice.toml`: 24 real nlsh requests in English and Turkish (desktop actions,
an answer, a reminder, a confirm action and a shell request in each language). The
clips are made on Windows with the local OneCore voices (`eval/make_clips.ps1`:
Mark, Zira, David for English, Tolga for Turkish - Windows' only Turkish voice;
nothing is sent to an online service), then:

```
powershell -NoProfile -ExecutionPolicy Bypass -File eval\make_clips.ps1 -OutDir <dir>
py -3 -X utf8 eval\run_voice.py --clips <dir> --route --out eval\results\voice-....json
```

`--route` sends both the typed sentence and what was heard through the real action
selector and, when no action fits, the real shell-command pipeline (terminal
context, like `ai <sentence>`), against the throw-away desktop of the tests; nothing
is executed. `--noise 10` adds white noise 10 dB below the speech.

**TTS speech is much easier than a real voice**: clean, evenly paced, no room
echo, no accent. Read every number here as an upper bound. Turkish is limited
further: one synthetic voice, which mispronounces some words ("Diskte" is heard as
"Dispte"/"Dizipte" by every model, "Bluetooth'u" as gibberish).

Results with the chosen engine (sherpa-onnx, Whisper small int8, 4 threads, Windows;
`voice_lang = "auto"`, so with nlsh's retry) and the default language model
(qwen3:4b-instruct-2507-q4_K_M on Ollama). "Typed" is the clip's sentence sent as
text, "spoken" is what was heard; a pick is right when it is the expected action
with the expected key parameters, or for the two shell requests a command with
`du`, `ls`, `sort` or `find`:

| | Transcript exact | WER | Typed right | Spoken right | Median / worst recognition |
|---|---|---|---|---|---|
| Clean, English | 12/12 | 0% | 12/12 | 12/12 | 1.7 s / 3.4 s (all clips) |
| Clean, Turkish | 6/12 | 29% | 11/12 | 9/12 | |
| White noise at 10 dB SNR, English | 10/12 | 8% | 12/12 | 11/12 | 1.8 s / 3.6 s |
| White noise at 10 dB SNR, Turkish | 0/12 | 77% | 11/12 | 5/12 | |

(`eval/results/voice-windows-sherpa-small-route.json`,
`voice-windows-sherpa-small-noise10-route.json`; the one typed failure is the
language model reading "On dakika sonra" as 60 minutes.)

Every clean misrecognition, verbatim:

| Said | Heard | Then |
|---|---|---|
| Sesi yüzde elliye ayarla. | Sesi %50 ayarlı. | volume_set 50 (right) |
| Ekranı kilitle. | Ekranı kilitli. | screen_lock (right) |
| Diskte ne kadar boş yer kaldı? | Dizipte ne kadar boş yer kaldı. | system_info disk (right) |
| Sesi tamamen kapat. | Sizi de maalesef yapar. | no action, no command |
| Bluetooth'u aç. | Bu yüce tlaç. | no action, no command |
| Gece ışığını aç. | Gidiyo şunaç. | no action, no command |

The last three were detected as Burmese, Polish and Russian and transcribed again as
Turkish (the retry); English clips came back exactly ("Turn on Dark Mode.", "Set the
volume to 30%."). With noise, the Turkish failures were also refusals ("İngilizlemler
basörünü aç.", "Çin sisteminden kapat.", "(Ses"), with two exceptions worth knowing:
"İnternette İstanbul hava durumunu ara." became a web search for "İslam'ın hava
dilinilara", and "On dakika sonra çayı hatırlat." a reminder in 10 minutes saying "çayı
hazırla" - wrong text, harmless effect, and exactly what typing the misheard sentence
would have done. No misrecognition chose a different action or a risky one.

## What was not tested

- **A real voice into a live microphone.** On the Windows test machine the capture
  code opened the default device (an Intel Smart Sound microphone array) and
  returned audio frames - 2.01 s of 16 kHz audio in 2 s, room noise at RMS ~31 (not
  muted, not blocked), and `echo. | ai voice --max-seconds 3 --dry-run` recorded
  for 3 s and answered "No speech was heard" - but nobody spoke into it; the speech
  in every test is TTS sent straight to the recogniser.
- **The window's microphone button.** Its logic (listening, filling the entry,
  cancelling a pending confirmation) is unit-tested without GTK; the GTK widget and
  Ctrl+M have not been seen in a GNOME session.
- **`pw-record` / `arecord` on a real Ubuntu desktop.** Their command lines and raw
  output were taken from the PipeWire 1.0.5 and alsa-utils 1.2.9 sources; the pipe
  reading is tested with a stand-in program. WSL has neither tool.
- Real accents, background noise beyond the synthetic noise test, far-field
  microphones, and machines slower than the one measured.

## Troubleshooting

| Message | What to do |
|---|---|
| Voice control is not set up yet | `ai voice setup` |
| The speech engine cannot start: a DLL next to it is missing | `ai voice setup` again (the unpacked folder is incomplete) |
| No recorder program found | `sudo apt install pipewire-bin` (or `alsa-utils`) |
| The microphone delivered only digital silence | the microphone is muted, or (Windows) desktop apps may not use it: Settings > Privacy & security > Microphone |
| No speech was heard | speak louder or closer; the meter shows the level |
| A Turkish request heard as nonsense | `voice_lang = "tr"` (or `ai voice --lang tr`), and a slightly longer sentence ("Bluetooth'u açar mısın") |
| whisper.cpp: a DLL is missing / libgomp.so.1 is missing | the Visual C++ Redistributable (x64) / `sudo apt install libgomp1` |

## Removing it

Delete `~/.local/share/nlsh-voice` (Windows: `%LOCALAPPDATA%\nlsh-voice`). Nothing
else was installed for voice control.
