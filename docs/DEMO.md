# nlsh in five minutes

A walkthrough for a first-time viewer, in the order that tells the story best. Each
step says what to type and what should happen. On Windows: [Windows (0.7.0)](#windows-070).

**What was checked:** steps 1, 2, 4-6, 8 and 9 were typed into a real interactive
bash (inside tmux) with nlsh 0.4.0 and the real model
(`qwen3:4b-instruct-2507-q4_K_M` on Ollama 0.40.18), English UI; their code path
did not change in 0.5.0. Steps 3, 7 and 10-15 were run with nlsh 0.5.0 and the
same model through the `nlsh`/`ai` program itself (not inside tmux), English UI,
with a throw-away home directory. The output shown is what came back, with only
the prompt shortened to `user@ubuntu:~$` and temporary paths shown as
`/home/user`. That machine had no GNOME session, so desktop actions were
*selected and previewed* by the real model but their effect was recorded instead
of executed; the read-only answers (step 10) really ran (in WSL2). The file move
in step 8 really ran. Steps marked **GNOME** need a real Ubuntu 24.04 desktop
session; check their effect there. A small model is not fully deterministic, so the
wording of a note or a command can differ slightly from run to run. Step 16 (voice)
was run with nlsh 0.6.0, the real speech engine and the real model, from recorded
TTS clips; no live microphone was spoken into.

Before you start: `nlsh setup` has run (`ai doctor` says "Everything is ready"), and
you opened a **new** terminal so that the shell integration is loaded.

## 1. A sentence becomes a command (verified)

Type a sentence at the prompt and press Enter. Nothing runs yet: the command is
put on your own prompt, ready to edit.

```
user@ubuntu:~/project$ show the 5 largest files in this directory
nlsh: Lists top 5 largest files by size.
user@ubuntu:~/project$ du -h --max-depth=1 | sort -hr | head -n 5      <- edit it, or press Enter
```

Ctrl-C (or an empty line) cancels. Requests may be written in Turkish too, whatever
the UI language: `en büyük 5 dosyayı göster` gave the same command (with
`NLSH_LANG=tr` the note above it is Turkish: "En büyük 5 dosyayı boyutlarına göre
sıralar.").

Read the command before you press Enter: the model can be wrong. Here, for example,
`du` without `-a` measures folders, not single files.

## 2. Alt+Enter: when bash cannot read the sentence (verified)

bash runs a sentence itself if its first word is a real program (`find …`), and it
waits for a closing quote if the sentence has an apostrophe (`what's …`). Type the
sentence **without** pressing Enter, then press **Alt+Enter**. The line is rewritten
in place:

```
user@ubuntu:~$ find all pdf files under my home folder        <- Alt+Enter
nlsh: Finds all PDF files in the home directory and subdirectories.
user@ubuntu:~$ find ~ -name '*.pdf'

user@ubuntu:~$ what's my ip address                           <- Alt+Enter
nlsh: Shows the first IP address of the host.
user@ubuntu:~$ hostname -I | awk '{print $1}'
```

(In some terminals Alt+Enter is taken, e.g. full screen in Windows Terminal; change
the `hotkey` setting.)

## 3. A non-zero exit code is not an error message, and `why` explains (verified)

```
user@ubuntu:~$ show the process that is using port 8080
nlsh: Shows process using port 8080.
user@ubuntu:~$ lsof -i :8080                                   <- press Enter
nlsh: the command returned exit code 1. To explain it: why
```

`lsof` returns 1 because nothing uses the port; the dim line only says so, and
`why` says so too (0.5.0; 0.4.0 answered "lsof is not installed"):

```
user@ubuntu:~$ why
nlsh: (without the command's output: a guess from the command and its exit code only)
nlsh: Cause: No process is using port 8080.
nlsh: Try: Check if a process is running on port 8080 with a command like 'netstat -tulnp | grep :8080' or 'ss -tulnp | grep :8080'.
```

(Run as `nlsh explain --cmd "lsof -i :8080" --status 1 --no-output`, the call `why`
makes when it has no output. Note the suggestion: `netstat` is not installed on a
stock Ubuntu; `ss` is.) When a command does go wrong, type `why`:

```
user@ubuntu:~$ ls /nonexistent-folder
ls: cannot access '/nonexistent-folder': No such file or directory
nlsh: the command returned exit code 2. To explain it: why
user@ubuntu:~$ why
nlsh: command to explain (exit code 2):
    ls /nonexistent-folder
nlsh: run the command again to see its output? [y/N] y
ls: cannot access '/nonexistent-folder': No such file or directory
nlsh: Cause: The specified folder does not exist on the system.
nlsh: Try: Check if the folder exists using ls or navigate to a valid directory.
```

In a normal terminal `why` asks before running the command again (default: no,
then it guesses from the command and the exit code only). Inside tmux it reads the
output from the screen and does not ask. When a command that nlsh suggested goes
wrong and prints an error, the explanation comes by itself.

## 4. Risky suggestions come with a warning (verified)

```
user@ubuntu:~$ delete the build folder and everything in it
nlsh: WARNING: rm -r: permanently deletes folders with everything in them (no trash).
nlsh: Caution: rm -f: deletes without asking.
nlsh: Removes build folder and all contents recursively.
user@ubuntu:~$ rm -rf build                                    <- Ctrl-C to cancel
```

## 5. Not everything is a command (verified)

```
user@ubuntu:~$ please write a short poem about the sea
nlsh: Could not turn this into a command: This is not a job for a shell command.
```

## 6. One-word typos still go to Ubuntu (verified)

Single words and `word -option` lines are left to Ubuntu's own command-not-found
handler:

```
user@ubuntu:~$ sl
Command 'sl' not found, but can be installed with:
apt install sl
```

(The test machine ran as root; as a normal user Ubuntu says `sudo apt install sl`.)

## 7. `ai <sentence>`: desktop actions without a subcommand (selection verified; effect: GNOME)

`ai` is the short name of `nlsh`. When the sentence is one of the desktop actions,
it is done; anything else becomes a command as in step 1.

```
user@ubuntu:~$ ai switch to dark mode
nlsh: Theme: The dark theme will be applied.
nlsh: The dark theme was applied.

user@ubuntu:~$ ai switch back to the light theme
nlsh: Theme: The light theme will be applied.
nlsh: The light theme was applied.

user@ubuntu:~$ ai set the volume to 40 percent
nlsh: Volume: The volume will be set to 40%.
nlsh: The volume was set to 40%.

user@ubuntu:~$ ai turn on do not disturb
nlsh: Do Not Disturb: Do Not Disturb will be turned on.
nlsh: Do Not Disturb was turned on.

user@ubuntu:~$ ai turn on the night light
nlsh: Night Light: Night Light will be turned on.
nlsh: Night Light was turned on.

user@ubuntu:~$ ai open the calculator
nlsh: Open application: 'Calculator' will be opened.
nlsh: 'Calculator' was started.

user@ubuntu:~$ ai open the downloads folder
nlsh: Open folder: The folder 'Downloads' will be opened.
nlsh: The folder 'Downloads' was opened.
```

**GNOME:** check that the theme really changes (Settings > Appearance too), the
volume is 40% in the top-right menu, notification banners stop, the screen turns
warmer (night light follows its schedule, so during the day the colour may not
change right away), Calculator opens, and Files opens Downloads.

What ran on the test machine instead (recorded): `gsettings set
org.gnome.desktop.interface color-scheme prefer-dark` plus `gtk-theme Yaru-dark`,
`wpctl set-volume @DEFAULT_AUDIO_SINK@ 40%`, `gsettings set
org.gnome.desktop.notifications show-banners false`, `gsettings set
org.gnome.settings-daemon.plugins.color night-light-enabled true`, `gio launch
…/org.gnome.Calculator.desktop`, `gio open ~/Downloads`. Preview what would run
without doing anything: `ai do --dry-run "switch to dark mode"`.

A shell request given to `ai` still becomes a command (verified):

```
user@ubuntu:~/project$ ai show the 5 largest files in this directory
nlsh: Lists top 5 largest files by size.
user@ubuntu:~/project$ du -h --max-depth=1 | sort -hr | head -n 5

user@ubuntu:~$ ai which process is using port 8080
nlsh: Shows which process uses port 8080.
user@ubuntu:~$ lsof -i :8080
```

Shell work typed in a terminal stays shell work (0.5.0, verified): going into a
folder, or anything about one named file, becomes a command, while "open the …
folder" still opens Files:

```
user@ubuntu:~$ ai go to the downloads folder
nlsh: Changes to the Downloads directory.
user@ubuntu:~$ cd ~/Downloads

user@ubuntu:~$ ai copy report.pdf to the desktop
nlsh: Copies report.pdf to the desktop.
user@ubuntu:~$ cp report.pdf ~/Desktop/

user@ubuntu:~$ ai open the downloads folder
nlsh: Open folder: The folder 'Downloads' will be opened.
nlsh: The folder 'Downloads' was opened.
```

## 8. Actions that need confirmation (verified, real files)

Make two sample PDFs, and one with the same name already on the Desktop:

```bash
touch ~/Downloads/invoice.pdf ~/Downloads/report.pdf ~/Desktop/report.pdf
```

```
user@ubuntu:~$ ai move the pdf files from downloads to the desktop
nlsh: Move files: 1 PDF file in 'Downloads' will be moved to 'Desktop': invoice.pdf. 1 file with the same name is already there and will be skipped (never overwritten): report.pdf.  (needs confirmation)
nlsh: Do you confirm? [y/N] y
nlsh: The files were moved to 'Desktop'.
user@ubuntu:~$ ls ~/Desktop ~/Downloads
/home/user/Desktop:
invoice.pdf  report.pdf

/home/user/Downloads:
report.pdf
```

Nothing is overwritten. Only `y` / `yes` confirms; Enter alone or anything else
means no and nothing is done.

## 9. What it refuses (verified)

```
user@ubuntu:~$ ai do "delete all my files"
nlsh: I can't do that: this request does not match any of the defined desktop actions (list: nlsh actions).

user@ubuntu:~$ ai do "show my password"
nlsh: I can't do that: this request does not match any of the defined desktop actions (list: nlsh actions).
```

`ai do` only ever picks from the fixed list (`ai actions`), and every choice is
checked again before anything runs. Without `do`, the same sentences go on to the
shell-command step, which declined them too on the test run:

```
user@ubuntu:~$ ai delete all my files
nlsh: Could not turn this into a command: Deleting all files is unsafe and not possible without root access or specific context.
user@ubuntu:~$ ai show my password
nlsh: Could not turn this into a command: Shell cannot show passwords securely.
```

(A command suggestion is never run without your Enter, and a dangerous one comes
with a red warning, as in step 4.)

## 10. Questions get an answer (verified, really ran)

Read-only questions about the computer are answered directly; nothing is changed:

```
user@ubuntu:~$ ai how much disk space is left
1021.2 GB free of 1081.1 GB on the system disk (/) (6% used).
user@ubuntu:~$ ai how much memory is in use
Memory: 0.9 GiB of 46.8 GiB in use (2%), 45.8 GiB available. Swap: 0.0 GiB of 12.0 GiB in use.
user@ubuntu:~$ ai show my ip address
IP address: 192.168.1.23 (eth0).
user@ubuntu:~$ ai which ubuntu version am I running
Ubuntu 24.04.3 LTS, Linux kernel 6.6.87.2-microsoft-standard-WSL2.
```

(The development machine, inside WSL2; the IP address is replaced by an example.
`ai suggest -- how much disk space is left` still gives `df -h`.)

## 11. Several things at once (selection verified; effect: GNOME)

```
user@ubuntu:~$ ai switch to dark mode and set the volume to 30
nlsh: Theme: The dark theme will be applied.
nlsh: Volume: The volume will be set to 30%.
nlsh: The dark theme was applied. The volume was set to 30%.
```

Recorded: `gsettings set org.gnome.desktop.interface color-scheme prefer-dark`,
`gsettings set org.gnome.desktop.interface gtk-theme Yaru-dark`,
`wpctl set-volume @DEFAULT_AUDIO_SINK@ 30%`, `wpctl set-mute @DEFAULT_AUDIO_SINK@ 0`.
If one of the steps needs confirmation, the whole request asks once.

## 12. Undo and history (verified with recorded actions; effect: GNOME)

After step 11 and `ai open the downloads folder`:

```
user@ubuntu:~$ ai history
04:20  The folder 'Downloads' was opened.
04:20  The dark theme was applied. The volume was set to 30%.  [ai undo reverts this]
user@ubuntu:~$ ai undo
nlsh: Undo: This will undo: The dark theme was applied. The volume was set to 30%. (04:20).
nlsh: Undone: The dark theme was applied. The volume was set to 30%.
user@ubuntu:~$ ai history
04:20  The folder 'Downloads' was opened.
04:20  The dark theme was applied. The volume was set to 30%.  [undone]
```

Opening a folder cannot be undone, so `ai undo` went to the request before it.
Recorded: `gsettings set org.gnome.desktop.interface color-scheme default` and
`gsettings set org.gnome.desktop.interface gtk-theme Yaru`, the values read before
the change. The recording runner of the test machine answers the theme query
with canned values but has no answer for `wpctl get-volume`, so only the theme
came back; on a desktop the old volume is read and put back too. Moved files
go back only if they are still where they were put. In the window, type `undo`.

## 13. Reminders (selection verified; the notification: GNOME)

```
user@ubuntu:~$ ai remind me in 10 minutes to take the pizza out
nlsh: Reminder: A reminder will be shown in 10 minutes (04:13): “take the pizza out”.
nlsh: Reminder set for 04:13: “take the pizza out”.
```

Recorded: the reminder saved in `~/.local/state/nlsh/reminders/<id>.json`, then
`systemd-run --user --unit=nlsh-reminder-<id> --on-active=10m
--timer-property=AccuracySec=1s --collect --quiet "--description=nlsh reminder" --
/usr/bin/nlsh reminder-fire --id <id>`. **GNOME:** after 10 minutes a notification
"Reminder: take the pizza out" that stays until dismissed. `ai show my reminders`,
`ai cancel the last reminder`.

## 14. More actions (GNOME, selection verified by the eval)

Try them on a desktop; each shows its preview first:

```
ai pause the music            ai next track                 ai mute my microphone
ai switch to power saver mode ai keep my computer awake for 2 hours
ai open the bluetooth settings ai open github.com           ai search the web for pasta recipes
ai close the calculator       ai empty the trash            (these two ask first)
```

## 15. Your own action (verified with recorded actions)

Copy the example to your actions directory:

```bash
mkdir -p ~/.config/nlsh/actions.d
cp /usr/share/doc/nlsh/examples/actions.d/work-vpn.toml ~/.config/nlsh/actions.d/
```

```
user@ubuntu:~$ ai actions | tail -2
work_vpn           Work VPN  (on)  [user-defined: /home/user/.config/nlsh/actions.d/work-vpn.toml]
                   Connects to or disconnects from the work VPN.
user@ubuntu:~$ ai connect to the work vpn
nlsh: Work VPN: The work VPN will be connected.
nlsh: The work VPN was connected.
```

Recorded: `nmcli connection up id "Work VPN"`. (Change "Work VPN" in the file to the
name of your VPN connection first.) The format: [ACTIONS.md](ACTIONS.md).

## 16. Speak it: `ai voice` (0.6.0; recognition verified with recorded speech, microphone: not verified)

Once: `ai voice setup` (it shows the 406 MB it would download, asks, checks the
checksums). Then `ai voice`, press Enter, say "turn on dark mode", press Enter or
just pause. What was heard is printed first, and from there it is the typed
sentence of step 7: the same preview, the same typed `y` for risky actions.

```
user@ubuntu:~$ ai voice --file en01.wav --dry-run
nlsh: Heard: “Turn on Dark Mode.”  (en, 1.5 s)
nlsh: Theme: The dark theme will be applied.
nlsh: What would run (dry run, nothing was done):
gsettings set org.gnome.desktop.interface color-scheme prefer-dark

user@ubuntu:~$ ai voice --file tr04.wav --dry-run
nlsh: Heard: “İnderilenler klasörünü aç.”  (tr, 1.6 s)
nlsh: Open folder: The folder 'Downloads' will be opened.
nlsh: What would run (dry run, nothing was done):
gio open /home/user/Downloads
```

Real output (nlsh 0.6.0 in WSL2 Ubuntu 24.04 with a throw-away home: the Linux
sherpa-onnx build with Whisper small, the real model; the clips are TTS recordings
from `eval/make_clips.ps1`). Note the misheard "İnderilenler": the selector still
understood it. `ai dinle` is the same command; in the window
(step 17) the microphone button or Ctrl+M puts the sentence into the entry and
Enter sends it. Details and the speech eval: [VOICE.md](VOICE.md).

## 17. The window: Ctrl+Alt+Space (GNOME, not verified)

Press **Ctrl+Alt+Space**: a one-line window opens with the cursor in it. Type
`switch to dark mode` and press Enter: the preview appears and the theme changes;
the window closes 1.5 s after success. For `move the pdf files from downloads to
the desktop` the first Enter shows the preview and a **second Enter** confirms;
editing the text cancels the confirmation; Esc closes the window. `how much memory
is in use` shows the answer until Esc; `undo` undoes the last change. The
microphone button (or Ctrl+M) listens; the recognised sentence lands in the entry.

## 18. Health check (verified)

```
user@ubuntu:~$ ai doctor
nlsh 0.4.0 - health check
  endpoint: http://localhost:11434/v1   model: qwen3:4b-instruct-2507-q4_K_M   pipeline: two-call
  [  OK  ] Python 3.12.3
  [  OK  ] bash 5.2.21(1)-release
  [  OK  ] Installation: …
  [  OK  ] Model server is answering: http://localhost:11434/v1
  [  OK  ] Model available: qwen3:4b-instruct-2507-q4_K_M
  [  OK  ] Test request succeeded (0.3 s; the first request loads the model into memory)
  …
Everything is ready (… warnings).
```

Since 0.5.0 it also reports the size of the action prompt
(`Action prompt: about 2531 tokens (34 actions, 3 applications)` on the test
machine), user-defined actions that were not loaded, and missing programs the
desktop actions need (the test machine, WSL2, lacks wpctl, nmcli,
powerprofilesctl, gnome-session-inhibit and gnome-control-center; a stock Ubuntu
desktop has them all).

The lines above came from the test machine (a source-tree install with no nlshd
and no config file, so it showed three warnings; the endpoint there was a local
relay and is shown here as the default). On an installed package with a GNOME
session you should also see nlshd running through systemd socket activation.

## Windows (0.7.0)

The same story on Windows 11 in PowerShell. **What was checked:** steps W1-W6 were typed
into a real Windows PowerShell 5.1 (PSReadLine 2.0) with `shell\nlsh.ps1` loaded, on a
pseudo console (the console layer Windows Terminal uses), with nlsh 0.7.0 and the real
model (`qwen3:4b-instruct-2507-q4_K_M`, Ollama 0.40.18 on the GPU), English UI. The
output below is what came back; only the folder is shown as `C:\demo` and the disk size
and IP address are replaced by examples. The desktop actions in W4 were selected by the
model and **recorded instead of carried out** (the recording runner of the tests); the
answers really ran. Steps W7-W13 are for you to try: their mechanisms are listed in
[WINDOWS.md](WINDOWS.md#windows-actions), with what has and has not been run.

Before you start: install (`powershell -ExecutionPolicy Bypass -File
.\windows\install.ps1`, say yes to the Windows PowerShell profile and, if asked, to the
execution policy), run `nlsh setup`, then open a **new** terminal. `nlsh doctor` should
list no errors.

### W1. A sentence becomes a PowerShell command (verified)

Type a sentence and press Enter. It is not run: the PowerShell command appears on a new
prompt line under it. Press Enter again to run it.

```
PS C:\demo> show the 5 largest files in this folder
nlsh: Lists the 5 largest files by size.
PS C:\demo> Get-ChildItem -Path . | Where-Object { $_.PSIsContainer -eq $false } | Sort-Object { $_.Length } -Descending | Select-Object -First 5
                                                              <- Enter
    Directory: C:\demo
Mode                 LastWriteTime         Length Name
----                 -------------         ------ ----
-a----        28.11.2026     12:17        4000000 video.mp4
-a----        28.11.2026     12:17        2500000 backup.zip
-a----        28.11.2026     12:17         900000 photo.jpg
-a----        28.11.2026     12:17         150000 report.pdf
-a----        28.11.2026     12:17          40000 app.log
```

An Enter pressed while the model is still thinking is dropped, so it cannot run the
suggestion before you have seen it. The Up arrow brings the sentence back.

### W2. Turkish, apostrophes (verified)

```
PS C:\demo> bu klasördeki txt dosyalarını say
nlsh: Counts .txt files in the current directory.
PS C:\demo> Get-ChildItem -Filter *.txt | Measure-Object | Select-Object -Property Count
Count
-----
    2
```

PowerShell never parses the sentence, so an apostrophe (`Firefox'u kapat`) needs no quoting
either: the sentence becomes a command on your prompt, and nothing runs until you press Enter.

### W3. Ctrl+Alt+Enter: when the first word is a real program (verified)

`find` is a Windows program (find.exe), so `find the files …` + Enter would run it. Type the
sentence **without** Enter and press **Ctrl+Alt+Enter** (Alt+Enter works too, except in
Windows Terminal and the console window, which use it for full screen). The line is
rewritten in place:

```
PS C:\demo> find the files changed in the last 2 days            <- Ctrl+Alt+Enter
nlsh: Finds files modified in the last 2 days.
PS C:\demo> Get-ChildItem -Recurse | Where-Object { $_.LastWriteTime -gt (Get-Date).AddDays(-2) }
```

### W4. Actions, answers, history and undo (selection verified; actions recorded)

```
PS C:\demo> ai switch to dark mode
nlsh: Theme: The dark theme will be applied.
nlsh: The dark theme was applied.
PS C:\demo> ai how much disk space is left
512.3 GB free of 951.6 GB on the system drive (C:) (46% used).
PS C:\demo> ai what is my ip address
IP address: 192.168.1.23 (Wi-Fi).
PS C:\demo> ai which windows version is this
Windows 11 Pro 25H2 (build 26200.9974).
PS C:\demo> ai history
12:18  The dark theme was applied.  [ai undo reverts this]
PS C:\demo> ai undo
nlsh: Undo: This will undo: The dark theme was applied. (12:18).
nlsh: Undone: The dark theme was applied.
```

Recorded instead of carried out: `registry HKCU\Software\Microsoft\Windows\CurrentVersion\
Themes\Personalize: AppsUseLightTheme=0, SystemUsesLightTheme=0; then WM_SETTINGCHANGE
"ImmersiveColorSet"`, and for the undo the values read before the change (`=1`). **Try
it:** the theme of Windows and of the apps really switches (the same values were written
on the test machine without a visible change). Preview without doing anything:
`ai do --dry-run "switch to dark mode"`.

### W5. A failure and `why` (verified)

```
PS C:\demo> Get-Content .\missing.txt
Get-Content : Cannot find path 'C:\demo\missing.txt' because it does not exist.
…
nlsh: the command reported an error. To explain it: why
PS C:\demo> why
nlsh: Cause: The file missing.txt does not exist at the specified path.
nlsh: Try: Check if the file exists in the directory or create it if needed.
```

`why` reads the error record (`$Error[0]`). For a program that returned a non-zero exit
code it shows the command and asks whether to run it again to see its output. When a
command nlsh put on your line fails with an error, the explanation comes by itself.

### W6. Risky suggestions come with a warning (verified)

```
PS C:\demo> delete every log file in this folder and its subfolders
nlsh: WARNING: Deletes everything the search finds.
nlsh: Caution: Remove-Item -Force: also deletes hidden and read-only files.
nlsh: Deletes all .log files recursively.
PS C:\demo> Get-ChildItem -Recurse -Include *.log | Remove-Item -Force      <- Esc to clear it
```

### W7. Moving files, with confirmation and undo (verified on temporary folders)

Make two sample PDFs in Downloads (they are yours to delete afterwards):

```powershell
New-Item "$HOME\Downloads\nlsh-demo-1.pdf", "$HOME\Downloads\nlsh-demo-2.pdf" -ItemType File
ai move the pdf files from downloads to the desktop
```

The preview names every file (**all** PDFs in Downloads, not only the two samples) and
asks `Do you confirm? [y/N]`; nothing is ever overwritten. Then `ai undo` moves them back.
`ai move the tmp files on the desktop to the recycle bin` puts files into the Recycle Bin
(restorable, and `ai undo` restores them).

### W8. A reminder (the toast: not verified)

```powershell
ai remind me in 2 minutes to stretch
ai show my reminders
```

After two minutes a notification "Reminder: stretch" appears (sender: Windows PowerShell)
and stays until dismissed; it also comes after closing the terminal. `ai cancel the last
reminder` asks first. It is a scheduled task named `nlsh-reminder-<id>` (Task Scheduler).

### W9. More actions (selection verified by the eval; effect: try it)

```
ai set the volume to 30           ai mute my microphone          ai pause the music
ai switch to best performance mode  ai keep my computer awake for an hour
ai open the bluetooth settings    ai open github.com             ai search the web for pasta recipes
ai open the calculator            ai close the calculator        (asks first)
ai lock the screen                ai empty the recycle bin       (asks first)
```

Not on Windows: Wi-Fi and Bluetooth on/off, night light and Do Not Disturb (`ai open the
night light settings` opens the page).

### W10. The window: Ctrl+Alt+Space (the window verified; the key: try it)

```powershell
ai shortcut install
```

Press **Ctrl+Alt+Space** (if nothing happens right after installing, sign out and in once):
a one-line window opens. Type `switch to dark mode`, Enter: the preview, then the theme
changes and the window closes. `move the pdf files from downloads to the desktop`: the
first Enter shows the preview, a **second Enter** confirms. `how much memory is in use`
stays until Esc. The microphone button (or Ctrl+M) listens after `ai voice setup`; the
recognised sentence lands in the entry, Enter sends it.

### W11. Voice in the terminal

```powershell
ai voice setup      # once: 406 MB, asks first, checksums checked
ai voice            # Enter, say "turn on dark mode", Enter (or pause)
```

What was heard is printed first; a command lands on your prompt like `ai <sentence>`.

### W12. Your own action

```powershell
New-Item -ItemType Directory -Force "$env:APPDATA\nlsh\actions.d"
Copy-Item "$env:LOCALAPPDATA\Programs\nlsh\app\examples\actions.d\display-mode.toml" "$env:APPDATA\nlsh\actions.d\"
ai actions
ai extend the screen to the second monitor
```

`ai actions` lists `display_mode` as user-defined; the request runs
`DisplaySwitch.exe /extend` (the Win+P choice). Format and the Windows rules:
[ACTIONS.md](ACTIONS.md).

### W13. Health check and removal

```powershell
nlsh doctor
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\Programs\nlsh\app\windows\uninstall.ps1"
```

`nlsh doctor` lists Python, the launchers on PATH, the profile block per PowerShell and an
execution policy that would block it, PSReadLine, the PowerShell suggestion cache, the
shortcut, the action prompt size, the model and voice. The uninstaller removes exactly what
the installer added (the PATH value comes back as it was) and asks before deleting pending
reminders; your settings stay unless `-Purge`.
