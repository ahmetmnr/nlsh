Türkçe özet: [README.tr.md](../README.tr.md#windows-070)

# nlsh on Windows (0.7.0)

Since 0.7.0 nlsh runs on Windows 11 with the same three levels as on Ubuntu:

1. **PowerShell** (the shell level): type a sentence at the PowerShell prompt and press
   Enter; a **PowerShell** command appears on your own prompt line, and nothing runs
   until you press Enter again. `why` explains a command that failed.
2. **Windows actions** (the service level): "switch to dark mode", "set the volume to
   30", "move the PDFs in Downloads to the desktop", "remind me in 10 minutes…" are
   carried out through Windows' own APIs, with the same rules as on Ubuntu (a fixed
   list, typed parameters, confirmation for risky actions, `ai undo`, `ai history`).
3. **Installation** (the distribution level): `windows\install.ps1` /
   `windows\uninstall.ps1`, per user, no administrator rights; a one-line window with
   a microphone button, opened with **Ctrl+Alt+Space**.

Everything below was built and tested on Windows 11 25H2 with Windows PowerShell 5.1
(PSReadLine 2.0.0), Python 3.13 and Ollama 0.40.18. **PowerShell 7 was not available on
the test machine**: its code paths exist and are unit-tested with fakes, but have not
been run (see [Not verified](#not-verified)).

**Contents:** [Requirements](#requirements) · [Install](#install) ·
[First run](#first-run) · [PowerShell](#powershell) ·
[PowerShell suggestions](#powershell-suggestions) · [Windows actions](#windows-actions) ·
[Your own actions](#your-own-actions) · [The window and the hotkey](#the-window-and-the-hotkey) ·
[What differs from Ubuntu](#what-differs-from-ubuntu) · [Files and locations](#files-and-locations) ·
[Uninstall](#uninstall) · [Not verified](#not-verified) · [Limitations](#limitations) ·
[Tests](#tests) · [Packaging: winget, MSIX, Scoop](#packaging-winget-msix-scoop)

## Requirements

- Windows 11 (Windows 10 is likely to work but was not tried).
- Python 3.11 or newer from [python.org](https://www.python.org/downloads/windows/)
  (keep "tcl/tk and IDLE" ticked: the window needs tkinter). nlsh uses only the
  standard library; no pip. The "python" stub of the Microsoft Store that only opens
  the Store is detected and refused.
- [Ollama for Windows](https://ollama.com/download/windows) and the model
  (`qwen3:4b-instruct-2507-q4_K_M`, ~2.5 GB; `nlsh setup` offers to download it).
- Windows PowerShell 5.1 (part of Windows). PowerShell 7.4+ is supported by the code
  but unverified.
- Optional: a microphone and `ai voice setup` (the same offline speech engine as on
  Ubuntu, [VOICE.md](VOICE.md)).

## Install

From the nlsh folder (a clone of <https://github.com/ahmetmnr/nlsh>, or its ZIP or a
release unpacked), in PowerShell:

```powershell
powershell -ExecutionPolicy Bypass -File .\windows\install.ps1
```

`-ExecutionPolicy Bypass` applies to that one process only, so this works under the
default policy. (A zip extracted with Explorer marks every file as downloaded; under
`RemoteSigned`, `.\windows\install.ps1` alone would then be refused, the line above
still works. `Get-ChildItem -Recurse | Unblock-File` removes the marks.)

What it does, asking first where it touches something of yours:

1. Finds Python 3.11+ (`py -3`, then `python.exe` on PATH) and runs the real installer
   in Python (`nlsh/winsetup.py`), so its messages are in your language.
2. Copies the program to `%LOCALAPPDATA%\Programs\nlsh\app` (a staging folder, then a
   rename; upgrades replace the old copy and remove stale files) and writes the
   launchers `nlsh.cmd` and `ai.cmd` (not `ai.cmd` if another program called `ai` is
   on PATH) into `%LOCALAPPDATA%\Programs\nlsh\bin`, which it appends to your **user**
   PATH. Python copies only file data, so the installed copy never carries the
   downloaded-file mark.
3. Creates `%APPDATA%\nlsh\config.toml` from `config.example.toml` if there is none.
4. **Asks**, for each installed PowerShell (Windows PowerShell 5.1, PowerShell 7),
   whether to add this block to its profile (`$PROFILE.CurrentUserCurrentHost`;
   default: no):

   ```powershell
   # >>> nlsh >>>
   # nlsh PowerShell integration (added by nlsh; to remove it: nlsh setup --undo, or windows\uninstall.ps1).
   if (Test-Path -LiteralPath "$env:LOCALAPPDATA\Programs\nlsh\app\shell\nlsh.ps1") { . "$env:LOCALAPPDATA\Programs\nlsh\app\shell\nlsh.ps1" }
   # <<< nlsh <<<
   ```

   The file keeps its encoding; a new profile is written as UTF-8 with a byte order
   mark (Windows PowerShell 5.1 reads a file without one in the ANSI code page).
5. Checks the **execution policy**: a profile only loads when local scripts may run.
   Windows 11's default for Windows PowerShell is `Restricted`; the installer explains
   this and asks before running `Set-ExecutionPolicy -Scope CurrentUser RemoteSigned`
   (no administrator needed). If Group Policy sets the policy, it says it cannot be
   changed here. `-Yes` never changes the policy; it only prints the command.
6. Offers `nlsh setup`: checks Ollama and the model (asks before downloading it), the
   profile blocks and the Ctrl+Alt+Space shortcut (asks), runs `nlsh doctor`, and offers
   `ai voice setup` (asks; 406 MB).

Options: `-Yes` (answer yes, except the execution policy and the voice download),
`-NoProfile`, `-NoPath`, `-NoSetup`, `-InstallDir D:\x`, `-BinDir D:\y`. Running it
again changes nothing more; running a newer copy upgrades in place. Install and
uninstall take about 0.5 s each.

Without installing: `windows\ai.cmd doctor` (or `py -3 bin\nlsh ...`) runs nlsh from
the source tree; `nlsh setup` there can add a profile block pointing at the source
tree.

## First run

Open a **new** terminal (Windows Terminal or the console window), then:

```powershell
nlsh doctor                               # Python, PATH, profile, policy, PSReadLine, model, actions, voice
show the 5 largest files in this folder   # a bare sentence + Enter: a command on your prompt
ai switch to dark mode                    # a Windows action
ai how much disk space is left            # an answer
ai undo                                   # back to the light theme
```

Then press Ctrl+Alt+Space for the window (after `ai shortcut install`, or the shortcut
step of `nlsh setup`). A step-by-step demo: [DEMO.md](DEMO.md#windows-070).

## PowerShell

`shell\nlsh.ps1`, loaded by the profile block, works in the console host (Windows
Terminal, the classic console window, VS Code's plain terminal), not in ISE, the VS Code
PowerShell extension's own console or remoting sessions, and not in non-interactive
`-Command`/`-File` runs. It adds about 0.2 s to PowerShell's start (0.3-0.36 s on the
first start after a settings or nlsh change, when the helper runs once).

**A sentence + Enter.** The script wraps Enter while Enter is PSReadLine's own
AcceptLine (a custom Enter binding is left alone; then only the hotkeys and `ai` work).
Before PowerShell sees the line, the wrapper decides whether it is a sentence: two or
more words, the first word not a command, alias, function, program, script or keyword
(`date` counts as `Get-Date`), and nothing that is clearly code (`$`, pipes, braces).
A sentence is not run: the helper turns it into a PowerShell command, its note and any
warning appear under the sentence, and a new prompt line with the command follows.
Enter runs it as an ordinary command line (`$?`, `$LASTEXITCODE`, history). PowerShell
never parses the sentence, so apostrophes (`Firefox'u kapat`) and `>` need no quoting.
A bare sentence only ever becomes a command, never a desktop action (as in bash). One-word
typos and `Get-Proces`-style typos get PowerShell's normal error. The Up arrow finds the
sentence. Keys typed while the model thinks are dropped, so an impatient Enter does not
run the suggestion. `NLSH_DISABLE=1` turns bare sentences off for a session.

**Hotkeys: Alt+Enter and Ctrl+Alt+Enter** rewrite the current line in place, whatever it
is (setting `powershell_hotkey`, default `"Alt+Enter,Ctrl+Alt+Enter"`; `""` turns them
off). **Windows Terminal and the classic console window use Alt+Enter for full screen**,
so there Ctrl+Alt+Enter is the one that reaches PowerShell (or remove `alt+enter` from
Windows Terminal's actions). A chord you have already bound in PSReadLine is left alone.

**`ai <sentence>` / `nlsh <sentence>`** first asks the desktop action selector (an
action may run, with its own confirmation); otherwise the command arrives on your next
prompt line. How: PSReadLine cannot start a prompt with text in it, so the helper writes
the command to a pending file and queues one private key chord (Ctrl+Shift+F24, a key no
keyboard has) in this console's input with `WriteConsoleInputW`; at the next prompt
PSReadLine reads it first, and the chord's handler puts the pending command on the line.
This is the Windows counterpart of the terminal-answer trick of the bash integration;
nothing is typed into another window. In `ai …` PowerShell still parses the line, so quote
apostrophes and `> | ;` there (a bare sentence and the hotkeys need no quotes). Inside a
pipeline or an assignment (`$c = ai …`) the command is printed instead. `ai voice` puts
what was heard on the prompt the same way.

**Names.** `nlsh` always; `ai`, `why` and `neden` only if no alias, function, cmdlet,
module command or other program has the name (nlsh's own `ai.cmd` does not count).
Get-PSReadLineKeyHandler shows the bindings as `NlshAcceptLine`, `NlshRewriteLine` and
`NlshPrefill`.

**Your prompt is kept.** The prompt function is wrapped: your prompt (or a theme such as
oh-my-posh set up later in the profile, which is wrapped again at the first Enter) keeps
its output and still sees the right `$?` and `$LASTEXITCODE`.

**`why`.** After a command fails, the wrapper remembers the failure: a PowerShell error
record (`$Error[0]`, its text) or a program's exit code (`$LASTEXITCODE`). It prints one
dim line (`nlsh: the command reported an error. To explain it: why`, or `… returned exit
code 3 …`; not after nlsh's own commands, Ctrl+C or "not recognized"). When the failed
command is the one nlsh just put on the line and it reported an error, the explanation
comes at once (`auto_explain`). `why` explains an error record from its text; for a
program's exit code it shows the command and its safety warnings and asks whether to run
it again to see its output (default no: a guess from the command and the code). There is
no stderr capture on Windows: PowerShell's error records carry the message.

**Ctrl+C** cancels the model call (in the Enter/hotkey path and in `ai`); the session
survives.

**Without PSReadLine** (e.g. Windows PowerShell with a screen reader) there is no Enter
wrapper and no hotkey; `ai <sentence>` types the command into the console's own line
editor, where it can be edited and Enter runs it. With `prefill = "read"` there are no
key bindings at all and `ai` shows the command and asks `[y/N]` (variables the command
assigns then do not persist).

## PowerShell suggestions

On Windows, suggestions are **PowerShell** commands for the PowerShell you typed in
("Windows PowerShell 5.1 on Windows 11", or PowerShell 7's version), not bash:

- **Grounding** in this machine's PowerShell instead of man pages: the planner names up
  to three cmdlets or programs; the ones that exist are kept, Verb-Noun matches from the
  command inventory are added when the guesses are thin, and excerpts come from
  `Get-Command -Syntax` (parameter sets trimmed to the relevant parameters, allowed
  values, output properties; a synopsis only when help is installed locally) and, for
  console programs in System32, their `/?` text (3 s timeout, a deny list such as
  shutdown/format/diskpart).
- **Validation with PowerShell's own parser**: parse errors, every command name in the
  syntax tree (nested script blocks too, resolved like PowerShell does), unknown,
  ambiguous or duplicated parameters; one retry with hints such as "grep (in PowerShell:
  Select-String)" or "did you mean -First?". The command is only parsed, never run.
- **A PowerShell safety classifier** with the same two warning levels as bash:
  Remove-Item -Recurse / -Force, deleting a drive root or the profile folder,
  `Get-ChildItem … | Remove-Item`, Format-Volume/Clear-Disk/diskpart, Stop-Computer,
  Stop-Process -Force, registry deletes, `irm … | iex`, Set-ExecutionPolicy Bypass,
  Start-Process -Verb RunAs, Clear-RecycleBin, overwriting `$PROFILE` or the hosts file,
  vssadmin/bcdedit, turning the firewall or Defender off, uninstalling, … (aliases
  included). `ai check --shell powershell -- <command>` shows them.

The helper PowerShell runs with `-NoProfile`, starts while the model makes its first
call, and is fed the command as data. Cache: `%LOCALAPPDATA%\nlsh\cache\powershell\`
(inventory ~120 KB, rebuilt when modules change or after 7 days; `ai cache-clear`).
Measured: the first suggestion builds the inventory (~0.5 s), later ones add ~0.01 s of
grounding and ~0.07 s of checking. `ai suggest --shell bash` still gives bash.

**Accuracy** (`eval/cases_powershell.toml`, 52 English and Turkish requests, GPU): two-call
**40/52** (77%), single **35/52** (67%); held-out set written after tuning
(`eval/cases_powershell_holdout.toml`, 14, run once): two-call 10/14, single 11/14. The
same model scores ~90% on the bash set: **a 4B model knows PowerShell clearly less well
than bash.** Typical mistakes: invented object properties (`OperatingSystem`,
`SystemUptime`, `Gateway`), `-Directory` where files were meant, writing a file while it is
still being read. Grounding helped (two-call beat single by 5 cases: `Resolve-DnsName`,
`Clear-RecycleBin`, `Get-EventLog -EntryType Error`, …) and once hurt (a Hyper-V
`Get-VMMemory` for "how much RAM"). Every failure: [README.md](../README.md#070-windows).
Read the command before you press Enter.

## Windows actions

The same action ids as on Ubuntu where the meaning is the same. Status: **run** = run on
the test machine without a visible change (the current value written back, a temporary
file recycled and restored); **read** = the read-only part ran, the effect did not;
**not run** = documented, not exercised.

| action | mechanism | status | undo |
|---|---|---|---|
| `theme_set` | HKCU `…\Themes\Personalize` AppsUseLightTheme + SystemUsesLightTheme, then WM_SETTINGCHANGE "ImmersiveColorSet" | run | yes |
| `volume_set/up/down`, `volume_mute` | Core Audio IAudioEndpointVolume of the default playback device (ctypes COM) | run | yes |
| `mic_mute` | the same on the default recording device | run | yes |
| `brightness_set/up/down` | WMI WmiMonitorBrightness / WmiSetBrightness through Windows PowerShell (internal laptop screens) | run | yes |
| `power_profile_set` | PowerSetUserConfiguredACPowerMode / DCPowerMode (the Settings "Power mode", documented for Windows 11) | run | yes |
| `keep_awake` | a detached `pythonw -m nlsh.winawake` holding SetThreadExecutionState for N minutes | run (2 s) | yes |
| `files_move`, `files_copy` | Python inside nlsh, never overwrites; hidden/system files (desktop.ini) left alone | run (temp tree) | yes |
| `files_trash` | SHFileOperationW to the Recycle Bin (restorable); undo moves the item back from `$Recycle.Bin` | run (temp file) | yes |
| `system_info` | disk usage, GlobalMemoryStatusEx, GetSystemPowerStatus, GetAdaptersAddresses, GetTickCount64, the CurrentVersion key, the WLAN API, GetSystemTimes | run (read-only) | — |
| `trash_empty` (confirm) | SHEmptyRecycleBinW; the preview counts with SHQueryRecycleBinW | read (count) | no |
| `app_open` | Get-StartApps (cached) → ShellExecuteW `shell:AppsFolder\<AppID>` (Store apps included) | read (list) | no |
| `app_close` (confirm) | WM_CLOSE to the app's windows (your own processes; not Store apps) | read (lookup) | no |
| `media_control` | play/pause: the media session API (Windows.Media.Control) through Windows PowerShell; toggle/next/previous: media keys | read (session) | no |
| `reminder_add/list/cancel` | a state file + a per-user scheduled task `nlsh-reminder-<id>` (schtasks /XML; no password, no admin) running `pythonw … reminder-fire`; a toast from Windows PowerShell, MessageBox fallback | read (a far-future task created and deleted) | add: yes |
| `folder_open`, `settings_open` (ms-settings: pages), `url_open`, `web_search` | ShellExecuteW | not run | no |
| `screen_lock` | LockWorkStation | not run | no |
| `suspend` (confirm) | SetSuspendState(FALSE, FALSE, FALSE) | not run | no |
| `reboot`, `poweroff` (confirm) | `shutdown.exe /r` / `/s /t 0` | not run | no |

**Left out:** night light and Do Not Disturb (Windows keeps them only in undocumented
registry blobs; `ai open the night light settings` opens the page instead), Wi-Fi and
Bluetooth on/off (no documented route without administrator rights), the clipboard (an
undo cannot restore every format cleanly).

Notes:
- The application list comes from the Start menu (`Get-StartApps`, ~1 s, cached in
  `%LOCALAPPDATA%\nlsh\cache\start-apps.json` until the Start menu changes): on the test
  machine 255 entries, 194 usable, the first 120 shown to the model (regular applications
  first). The action prompt was ~2,780 tokens (2,976 for a compound request).
- A path written in the request (`C:\…`, `\\server`, `%VAR%`) is never a known folder.
- Reminders survive closing the terminal and a reboot; the toast's sender is "Windows
  PowerShell" and it stays until dismissed. The text never appears on a command line.
- The keep-awake helper ends after its minutes, at `ai stop keeping the computer awake`,
  or at sign-out.
- Sleep on a Modern Standby computer (no S3, like the test machine): what SetSuspendState
  does there is not documented.
- Action eval (`eval/actions_windows.toml`, 142 English and Turkish requests incl.
  shell-type, out-of-scope, chains and questions): window context **137/142**, terminal
  context **141/142** (details in the README).

## Your own actions

As on Ubuntu ([ACTIONS.md](ACTIONS.md)), TOML files in `%APPDATA%\nlsh\actions.d` (yours)
and `%ProgramData%\nlsh\actions.d` (system-wide). Windows rules:

- The program must be an `.exe`/`.com`, resolved by nlsh from System32, the Windows folder,
  then PATH (never the current folder, never `.bat`, `.cmd`, `.ps1`, `.vbs`, `.js`, `.lnk`);
  shells, script hosts and launchers (cmd, powershell, pwsh, wscript, mshta, rundll32, …)
  and inline code are refused.
- Instead of Unix owner and mode bits, the access list is checked: the owner must be you,
  SYSTEM, Administrators or TrustedInstaller, and nobody else may write, append, delete or
  change permissions. `C:\ProgramData` lets every user create files, so a system-wide folder
  there is refused until its access list is tightened (the `icacls` line is in ACTIONS.md).
- Example: `examples\actions.d\display-mode.toml` (`DisplaySwitch.exe`: internal screen,
  duplicate, extend, second screen).

## The window and the hotkey

`ai window` opens a one-line window (tkinter): an entry, a microphone button, the result.
Enter sends, a second Enter confirms a risky action, Esc closes, Ctrl+M listens. It follows
the light/dark app theme, is sharp on high-DPI screens, stays on top, and a second start
brings the open window to the front. With `warmup` on it warms the model's action prompt
while you type.

**The hotkey is a Start-menu shortcut** (`nlsh.lnk` with Ctrl+Alt+Space, made by
`ai shortcut install` or the setup step): Explorer handles the key, nothing runs in the
background. Measured: 0.25 s from the key to the window (0.5 s with a cold file cache). A
resident `RegisterHotKey` process would hold 15-46 MB all day to save ~0.2 s, so it was not
built. Ctrl+Alt+Space is not used by Windows 11, Windows Terminal or PowerToys' defaults,
and AltGr+Space types nothing on a Turkish Q keyboard. `ai shortcut install --binding
"Ctrl+Alt+N"` picks another key (the Windows key cannot be used in a shortcut). If the key
does nothing right after installing, sign out and in once.

**No nlshd on Windows.** Every `ai` call runs the broker in its own process. Measured with
an instantly answering model: `ai --version` 0.08 s, `ai do --dry-run` 0.30 s, a PowerShell
suggestion 0.45 s; a daemon would save ~0.2-0.25 s per request against a model call of a
second or more, and the model's prompt cache lives in Ollama anyway.

## What differs from Ubuntu

| | Ubuntu | Windows |
|---|---|---|
| shell | bash, `command_not_found_handle` + a terminal status-report answer | PowerShell, an Enter wrapper + an injected PSReadLine chord |
| hotkey in the shell | Alt+Enter | Alt+Enter, Ctrl+Alt+Enter (Alt+Enter is full screen in Windows Terminal) |
| suggestions | bash, man pages, `bash -n` | PowerShell, Get-Command / `/?`, PowerShell's parser + parameter check |
| `why` input | the command's stderr (tee) or the tmux pane | `$Error[0]` or `$LASTEXITCODE` |
| service | nlshd (systemd socket) | none: in-process |
| window / hotkey | GTK 4, GNOME custom shortcut | tkinter, Start-menu shortcut |
| reminders | transient systemd timers (lost at reboot) | scheduled tasks (survive a reboot) |
| trash | `gio trash` | the Recycle Bin |
| install | `.deb`, `install.sh` | `windows\install.ps1` |
| not on Windows | Wi-Fi, Bluetooth, night light, Do Not Disturb | — |

## Files and locations

| path | what |
|---|---|
| `%LOCALAPPDATA%\Programs\nlsh\app\` | the program (with `nlsh-python.txt`: the Python it uses) |
| `%LOCALAPPDATA%\Programs\nlsh\bin\` | `nlsh.cmd`, `ai.cmd` (on your user PATH) |
| `%LOCALAPPDATA%\Programs\nlsh\install.json` | what the installer did (used by uninstall) |
| `%APPDATA%\nlsh\config.toml`, `%APPDATA%\nlsh\actions.d\` | your settings and actions |
| `%ProgramData%\nlsh\config.toml`, `…\actions.d\` | system-wide (optional) |
| `%LOCALAPPDATA%\nlsh\state\` | `journal.json` (undo/history), `reminders\`, `keep-awake.json`, `profile-blocks.json` |
| `%LOCALAPPDATA%\nlsh\cache\` | `start-apps.json`, `powershell\` (inventory, excerpts) |
| `%LOCALAPPDATA%\nlsh\run\` | the PowerShell integration's pending files and settings cache |
| `%LOCALAPPDATA%\nlsh-voice\` | the speech engine and model (`ai voice setup`) |
| Start menu `nlsh.lnk` | the window with its hotkey |
| Task Scheduler `\nlsh-reminder-<id>` | pending reminders |

## Uninstall

```powershell
powershell -ExecutionPolicy Bypass -File "$env:LOCALAPPDATA\Programs\nlsh\app\windows\uninstall.ps1"
```

Removes the program, the launchers and their PATH entry (the old PATH value comes back
exactly), exactly the profile blocks it added, the Start-menu shortcut, a running
keep-awake helper, the cache, and the reminder tasks (pending ones are listed and asked
about). Your settings and the action history stay unless `-Purge`; the 400 MB voice
engine goes only after its own question. `nlsh setup --undo` removes only the profile
blocks and the shortcut.

## Not verified

On the test machine these were **not** run; please try them:

- PowerShell 7 (pwsh, PSReadLine 2.3+): not installed there.
- Explorer really firing the Ctrl+Alt+Space shortcut (tests never write the real Start
  menu); the window itself was opened and checked.
- The effect of: opening an application, a folder, a Settings page, a web page or a search;
  closing an application; locking; sleep; restart; power off; play/pause/next/previous;
  emptying the Recycle Bin; a reminder's toast going off; the PowerShell integration in
  Windows Terminal itself (it was tested in a pseudo console, the same console layer).
- A live microphone in the window.

## Limitations

- Accuracy of PowerShell commands is clearly below bash (see above).
- The grounding PowerShell runs without your profile, so functions and aliases from your
  profile are reported as missing (and a suggestion using them gets a retry).
- Group Policy `AllSigned`/`Restricted` or Constrained Language Mode stops the helper
  PowerShell; suggestions then come ungrounded and unchecked.
- In `ai …` PowerShell parses the line first (quote apostrophes); bare sentences and the
  hotkeys do not have this problem.
- Wi-Fi names may be withheld by Windows without location permission (24H2+); nlsh then
  says so.
- Ctrl+C on `ai.cmd` run from cmd.exe shows cmd's "Terminate batch job (Y/N)?".

## Tests

```powershell
py -3 -X utf8 -m unittest discover -s tests -t .
```

On Windows the Ubuntu-only tests are skipped with a reason (`tests/helpers.py`
`linux_only`); the PowerShell integration is tested in child `powershell.exe -NoProfile`
processes driven through a pseudo console (`tests/conpty.py`,
`tests/integration/test_powershell.py`), the installer only against redirected
locations (`tests/test_winsetup.py`), and the actions with a fake Windows API layer plus
real calls that write back the current values (`tests/test_windows_backend.py`).

## Packaging: winget, MSIX, Scoop

Researched for 0.7.0, not built:

- **winget**: the community repository does not accept scripts as installers (`.ps1`,
  `.bat`) and a zip of `.py` files is not one of its installer types; a winget package
  would need a real installer `.exe` (e.g. an Inno Setup per-user installer, with
  `Python.Python.3.x` and `Ollama.Ollama` as dependencies). Its required `License`
  field would be MIT ([LICENSE](../LICENSE)). Realistic later, not now.
- **MSIX**: not realistic: it must be signed with a trusted certificate (paid, or a
  self-signed one installed by an administrator), it cannot run install-time scripts or
  change the user PATH or profile, a command needs an `.exe` alias, and the embeddable
  Python has no tkinter.
- **Recommended now**: a versioned zip on a releases page with `windows\install.ps1`, and
  later a Scoop bucket (per user, no admin, `depends: python`, scripts allowed; its
  manifest's `license` would be `MIT`). Neither is built yet.
