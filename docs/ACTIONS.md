# Desktop actions and user-defined actions

nlsh never lets the language model write a command for the desktop. The model picks
an entry from a fixed list of actions (and fills in typed parameters); nlsh checks the
choice again, shows a preview, asks for confirmation where the action is `confirm`,
and only then runs argv lists it builds itself. This page lists the built-in actions
and explains how to add your own.

`ai actions` shows the list on your machine, with where each action comes from;
`ai actions --json` gives the parameters too. `ai do --dry-run "<sentence>"` prints
the argv that would run, without running it.

## Built-in actions (Ubuntu 24.04, GNOME 46)

**Verified** means: compared with the source of the versions Ubuntu 24.04 ships
(GNOME 46, GLib 2.80, wireplumber 0.4.17, power-profiles-daemon 0.21, systemd 255),
and the argv checked by the tests. **None of them has been run in a real GNOME
session** by the developers so far; the checklist in the README lists what to try.
Every program used is on a stock Ubuntu 24.04 desktop (`ai doctor` reports missing
ones).

| action | what | risk | argv (examples) | undo |
|---|---|---|---|---|
| `theme_set` | dark / light theme | safe | `gsettings set org.gnome.desktop.interface color-scheme prefer-dark` (+ `gtk-theme Yaru-dark`) | yes |
| `wifi_set` | Wi-Fi on/off | safe | `nmcli radio wifi off` | yes |
| `bluetooth_set` | Bluetooth on/off | safe | `gdbus call --session --dest org.gnome.SettingsDaemon.Rfkill … BluetoothAirplaneMode <true>` | yes |
| `volume_set` / `volume_up` / `volume_down` | volume | safe | `wpctl set-volume @DEFAULT_AUDIO_SINK@ 30%`, `wpctl set-mute @DEFAULT_AUDIO_SINK@ 0` | yes |
| `volume_mute` | mute / unmute | safe | `wpctl set-mute @DEFAULT_AUDIO_SINK@ 1` | yes |
| `mic_mute` | microphone mute / unmute | safe | `wpctl set-mute @DEFAULT_AUDIO_SOURCE@ 1` | yes |
| `brightness_set` / `_up` / `_down` | screen brightness | safe | `gdbus call … org.gnome.SettingsDaemon.Power.Screen Brightness <int32 70>` | yes |
| `dnd_set` | Do Not Disturb | safe | `gsettings set org.gnome.desktop.notifications show-banners false` | yes |
| `night_light_set` | Night Light | safe | `gsettings set org.gnome.settings-daemon.plugins.color night-light-enabled true` | yes |
| `power_profile_set` | power saver / balanced / performance | safe | `powerprofilesctl set power-saver` | yes |
| `keep_awake` | no screen blanking, no automatic suspend | safe | `systemd-run --user --unit=nlsh-keep-awake --collect --quiet --description=… [--property=RuntimeMaxSec=7200] -- gnome-session-inhibit --app-id nlsh --reason "nlsh: keep awake" --inhibit idle:suspend --inhibit-only`; off: `systemctl --user stop nlsh-keep-awake.service` | yes |
| `media_control` | play, pause, play/pause, next, previous | safe | `gdbus call --session --dest org.mpris.MediaPlayer2.<player> --object-path /org/mpris/MediaPlayer2 --method org.mpris.MediaPlayer2.Player.Pause` (the player that is playing, else a paused one) | no |
| `screen_lock` | lock the screen | safe | `gdbus call --session --dest org.gnome.ScreenSaver … org.gnome.ScreenSaver.Lock` | no |
| `app_open` | start an installed application | safe | `gio launch /usr/share/applications/<id>.desktop` | no |
| `app_close` | close a running application | confirm | `pkill -TERM -u <uid> -x <program>` (the program of its .desktop file; only your processes) | no |
| `folder_open` | open a known folder or the trash | safe | `gio open ~/Downloads`, `gio open trash:///` | no |
| `settings_open` | open a Settings page | safe | `gnome-control-center bluetooth`, `gnome-control-center system about` | no |
| `url_open` | open a web address | safe | `gio open https://github.com` | no |
| `web_search` | search the web | safe | `gio open "https://duckduckgo.com/?q=pasta+recipes"` (setting `search_url`) | no |
| `files_move` / `files_copy` | move / copy every file of a type between known folders | confirm | inside nlsh: link+unlink / exclusive-create copy; never overwrites | yes (only files still where they were put, never over another file; copies go to the trash, and only if unchanged) |
| `files_trash` | move files of a type to the trash | confirm | `gio trash -- <files>` | yes (`gio trash --restore`) |
| `trash_empty` | empty the trash | confirm | `gio trash --empty` | no |
| `reminder_add` | reminder or timer in N minutes | safe | a state file + `systemd-run --user --unit=nlsh-reminder-<id> --on-active=10m --timer-property=AccuracySec=1s --collect --quiet --description="nlsh reminder" -- <nlsh> reminder-fire --id <id>` | yes (cancels it) |
| `reminder_list` | pending reminders | read-only | reads `~/.local/state/nlsh/reminders` | — |
| `reminder_cancel` | cancel the last / all reminders | confirm | `systemctl --user stop nlsh-reminder-<id>.timer` | no |
| `system_info` | disk, memory, battery, IP, uptime, version, Wi-Fi, CPU | read-only | `os.statvfs`, `/proc`, `/sys/class/power_supply`, `/etc/os-release`, `ip -j addr show`, `nmcli -t …`, `gnome-shell --version` | — |
| `suspend` / `reboot` / `poweroff` | | confirm | `systemctl suspend` | no |

Notes:

- **Screenshots are not an action.** GNOME 46 lets only its own components call
  `org.gnome.Shell.Screenshot`; `gnome-screenshot` is not installed by default; the
  xdg-desktop-portal route needs a caller that stays connected until the portal
  answers, and its non-interactive form shows a permission dialog the first time.
  None of this could be tried here, so it was left out (Print still works).
- **Reminders** are transient systemd user timers: they do not survive a reboot or
  logging out. The text you give is stored in a file and shown in the notification;
  it never appears on a command line, so systemd's `$VAR` and `%` expansion never
  sees it.
- **Keep awake** uses a GNOME session inhibitor (`gnome-session-inhibit`, in
  gnome-session-bin), because GNOME 46 ignores logind `idle` locks
  (`systemd-inhibit --what=idle`).
- **Typed in a terminal**, `ai <sentence>` asks the same selector, and then the
  "terminal rules" turn shell work into a shell command instead of an action: going
  into a folder, listing, creating, measuring, editing or one named file
  (`ai go to the downloads folder` → `cd ~/Downloads`, not a Files window). See
  `TERMINAL_RULES` in `nlsh/desktop.py` and `SHELL_WORDS` in `nlsh/actions.py`.
- **Several actions in one request** ("switch to dark mode and set the volume to 30"):
  at most 3, previewed together; if one of them needs confirmation, the request asks
  once. If any step is invalid, nothing runs.
- **Undo** (`ai undo`, or "undo" in the window) reverts the most recent request that
  changed something reversible, using what the action recorded before it ran
  (`~/.local/state/nlsh/journal.json`, the last 50 requests). `ai history` lists them.
  `history = false` turns the journal off.

## Built-in actions (Windows 11, 0.7.0)

The same rules as on GNOME, and the same action ids where the meaning is the same.
Every step is either a built-in Windows tool with a fixed argv (`shutdown.exe`,
`schtasks.exe`, Windows PowerShell with a fixed script) or a *call*: one documented
Windows API call that nlsh makes itself through `nlsh/winapi.py` (ctypes, no extra
modules); `ai do --dry-run` shows calls as `(nlsh) <API and values>`. **Run here**
means: exercised on Windows 11 25H2 without a visible change (the current value written
back); **not run** means: documented, but it could not be tried without a visible
effect.

| action | what | risk | mechanism | checked | undo |
|---|---|---|---|---|---|
| `theme_set` | dark / light (apps and Windows) | safe | `HKCU\Software\Microsoft\Windows\CurrentVersion\Themes\Personalize` `AppsUseLightTheme` + `SystemUsesLightTheme`, then `WM_SETTINGCHANGE "ImmersiveColorSet"` (SendMessageTimeoutW, HWND_BROADCAST, SMTO_ABORTIFHUNG) | run here | yes |
| `volume_set` / `_up` / `_down`, `volume_mute` | volume | safe | Core Audio `IAudioEndpointVolume` of the default playback device (eRender, eMultimedia): SetMasterVolumeLevelScalar, SetMute | run here | yes (level + mute) |
| `mic_mute` | microphone | safe | the same on the default recording device (eCapture) | run here | yes |
| `brightness_set` / `_up` / `_down` | built-in laptop screen | safe | WMI `WmiMonitorBrightness` / `WmiMonitorBrightnessMethods.WmiSetBrightness` through Windows PowerShell (external monitors: no) | run here | yes |
| `power_profile_set` | best power efficiency / balanced / best performance | safe | `PowerSetUserConfiguredACPowerMode` + `...DCPowerMode` (powrprof, documented for Windows 11): the Settings "Power mode", plugged in and on battery. Not power plans: on Modern Standby PCs `powercfg /list` has only "Balanced" | run here | yes (both modes) |
| `keep_awake` | no display sleep, no idle sleep | safe | a detached `pythonw -m nlsh.winawake --minutes N` holding `SetThreadExecutionState(ES_CONTINUOUS \| ES_SYSTEM_REQUIRED \| ES_DISPLAY_REQUIRED)`; off: its named event `Local\nlsh-keep-awake-<token>` is set after its PID and start time are checked | run here (2 s) | yes |
| `media_control` | play, pause, play/pause, next, previous | safe | play / pause: the current media session (`GlobalSystemMediaTransportControlsSessionManager`, Windows PowerShell) `TryPlayAsync` / `TryPauseAsync` — play and pause are told apart for players that show in the media flyout; play/pause, next, previous: `SendInput` of the media keys | session read here; no key sent | no |
| `screen_lock` | lock | safe | `LockWorkStation` | not run | no |
| `app_open` | a Start-menu app (Store apps too) | safe | `ShellExecuteW` of `shell:AppsFolder\<AppID>`; the list is `Get-StartApps`, cached in `%LOCALAPPDATA%\nlsh\cache\start-apps.json` until the Start menu changes | list + names read here | no |
| `app_close` | close an app | confirm | `PostMessageW(WM_CLOSE)` to the visible top-level windows of its program (from the AppID or the Start-menu shortcut), only your own processes; Store apps and the Windows shell are refused | lookup run here | no |
| `folder_open` | known folder, home, Recycle Bin | safe | `ShellExecuteW` of the known folder (`SHGetKnownFolderPath`) / `shell:RecycleBinFolder` | not opened | no |
| `settings_open` | a Settings page | safe | `ShellExecuteW` of a documented `ms-settings:` page | not opened | no |
| `url_open`, `web_search` | browser | safe | `ShellExecuteW` of the checked http(s) address (setting `search_url`) | not opened | no |
| `files_move` / `files_copy` | every file of a type between known folders | confirm | as on GNOME (inside nlsh, never overwrites); hidden and system files (`desktop.ini`) are left alone | run here (temporary tree) | yes (copies go to the Recycle Bin) |
| `files_trash` | files of a type to the Recycle Bin | confirm | `SHFileOperationW(FO_DELETE, FOF_ALLOWUNDO \| FOF_NOCONFIRMATION \| FOF_SILENT \| FOF_NOERRORUI \| FOF_WANTNUKEWARNING)` | run here on a temporary file | yes: moved back from `<drive>:\$Recycle.Bin\<your SID>` (`$I` record checked, `$R` file moved, never over another file) |
| `trash_empty` | empty the Recycle Bin | confirm | `SHEmptyRecycleBinW` (no UI); the preview counts with `SHQueryRecycleBinW` | count read here | no |
| `reminder_add` / `_list` / `_cancel` | reminders and timers | safe / read-only / confirm | a state file + a per-user scheduled task `nlsh-reminder-<id>` (`schtasks /Create /XML`, see below) | task created and deleted here | yes (cancels it) |
| `system_info` | disk, memory, battery, IP, uptime, version, Wi-Fi, CPU | read-only | disk usage, `GlobalMemoryStatusEx`, `GetSystemPowerStatus`, `GetAdaptersAddresses`, `GetTickCount64`, the `CurrentVersion` key (build ≥ 22000 is Windows 11), the WLAN API, `GetSystemTimes` | run here | — |
| `suspend` | sleep | confirm | `SetSuspendState(FALSE, FALSE, FALSE)` with SeShutdownPrivilege enabled; on Modern Standby (S0) PCs there is no S3 sleep and the result is not documented | not run | no |
| `reboot` / `poweroff` | | confirm | `shutdown.exe /r /t 0`, `/s /t 0` | not run | no |

Not on Windows, and why:

- **Wi-Fi and Bluetooth on/off** (`wifi_set`, `bluetooth_set`): there is no documented way
  for a program without administrator rights. `settings_open wifi` / `bluetooth` opens
  the page.
- **Night light and Do Not Disturb** (`night_light_set`, `dnd_set`): Windows keeps them
  in undocumented binary registry blobs (CloudStore) and WNF state. `settings_open
  nightlight` / `notifications` opens the page.
- **The clipboard**: clearing it and putting every format back on undo is not possible
  cleanly; nothing else in nlsh needs it.

**Reminders.** The task runs `pythonw.exe -X utf8 <nlsh>\bin\nlsh reminder-fire --id
<id>` as you (interactive logon, no stored password, least privilege), starts later if
the PC was off or asleep, and expires a day after its time (the definition has an ISO
8601 `StartBoundary`, so it does not depend on the date format). The text stays in
`%LOCALAPPDATA%\nlsh\state\reminders\<id>.json`; the notification is a toast through
Windows PowerShell (it shows "Windows PowerShell" as its sender and stays until you
dismiss it), or a message box if that fails. Unlike on Linux, reminders survive a reboot.

**State files** (`%LOCALAPPDATA%\nlsh\state`): `journal.json` (undo), `reminders\`,
`keep-awake.json`. The Start-menu list cache is `%LOCALAPPDATA%\nlsh\cache\start-apps.json`.

## User-defined actions

You can add your own actions as small TOML files. One file is one action:

- `~/.config/nlsh/actions.d/*.toml` — yours (next to `config.toml`; with
  `NLSH_CONFIG=/x/config.toml` it is `/x/actions.d`);
- `/etc/nlsh/actions.d/*.toml` — for every user (the directory of the system
  configuration file).

Files are read again when they change; nlshd needs no restart. `ai actions` marks
them as `user-defined: <path>`, and `ai doctor` lists the files it did not load and why.
Two examples come with nlsh: `examples/actions.d/` in the source tree,
`/usr/share/doc/nlsh/examples/actions.d/` in the package.

```toml
id = "work_vpn"                          # a-z, 0-9, _ ; 2-40 characters; not a built-in id
title = { en = "Work VPN", tr = "İş VPN'i" }
description = { en = "Connects to or disconnects from the work VPN.",
                tr = "İş VPN'ine bağlanır veya bağlantıyı keser." }
prompt = "Connects to or disconnects from the work VPN."   # optional: what the model is told
risk = "safe"                            # optional; the default is "confirm"
launch = false                           # optional; true for a GUI program (detached)
argv = [["nmcli", "connection", "{on|up|down}", "id", "Work VPN"]]
preview = { en = "The work VPN will be {on|connected|disconnected}.", tr = "İş VPN'i {on|bağlanacak|kesilecek}." }
done = { en = "The work VPN was {on|connected|disconnected}." }        # optional

[[param]]
name = "on"
type = "bool"
description = { en = "true: connect, false: disconnect", tr = "true: bağlan, false: bağlantıyı kes" }
```

**Keys.** `id`, `title`, `description` and `argv` are required. A text is either a
string (English) or a table of languages with at least `en`; nlsh shows the one in
the user-interface language. Unknown keys are an error.

**Parameters** (at most 4, `[[param]]`): `name`, `type`, `description`, and per type:

| type | value the model gives | in argv | extra keys |
|---|---|---|---|
| `bool` | true / false | `{name}` → `true`/`false`; `{name\|a\|b}` → a or b | `default` |
| `int` | a whole number | `{name}` | `min`, `max` (required), `default` |
| `enum` | one of `values` | `{name}` | `values` (1-20 words of letters, digits, `_ . : @ % + = , / -`), `labels` (per value, `{ en = .., tr = .. }`), `default` |
| `folder` | a known folder (desktop, documents, downloads, music, pictures, videos, templates, public) | `{name}` → its absolute path | — |

There is deliberately **no free-text parameter**: whatever the model writes, only
values you listed (or a number in your range, or a known folder) can reach your
command.

**argv** is 1-5 commands, each a list of strings; they run in order and stop at the
first failure. A placeholder fills (part of) exactly one argv element, never splits
one, and is never seen by a shell. The program (first element) is a plain name or an
absolute path and cannot be a placeholder. Refused as the program: shells (`sh`,
`bash`, `dash`, `zsh`, …), `env`, `sudo`, `pkexec`, `su`, `xargs`, `nohup`, `setsid`,
`timeout`, `systemd-run`, `awk`, … and interpreters with inline code (`python3 -c`,
`perl -e`, `node -e`, …). Running your own script is fine:
`argv = [["/home/you/bin/backup.sh", "{folder}"]]`.

**Who may write the files.** A file (and its directory) must belong to you or root
and must not be writable by the group or others (`chmod 644 file`,
`chmod 755 directory`); otherwise it is skipped. A symlink must be owned by you or
root too. At most 20 user-defined actions, 64 KiB per file: each costs ~30-40 tokens
of the selector prompt, which must fit the model server's context (Ollama: 4096 by
default; `ai doctor` shows the prompt's size and warns when it gets close).

**On Windows** the files are in `%APPDATA%\nlsh\actions.d\*.toml` (yours) and
`%ProgramData%\nlsh\actions.d\*.toml` (for every user); the example
`examples/actions.d/display-mode.toml` switches the display mode with `DisplaySwitch.exe`.
The rules that differ:

- **The program** is a plain name (`DisplaySwitch.exe` or `DisplaySwitch`) or an absolute
  path (`C:\Tools\backup.exe`), and it must be an `.exe` or `.com` file. nlsh resolves a
  plain name itself — `System32`, the Windows folder, then the folders in `PATH`, never
  the current directory and never `PATHEXT`'s scripts — and runs that absolute path.
  Refused: `.bat`, `.cmd`, `.ps1`, `.vbs`, `.js`, `.lnk` and any other extension (they run
  through an interpreter or the shell), and programs that run a shell, a script or code
  given as text, start other programs from text, install software or change who runs a
  program: `cmd`, `powershell`, `pwsh`, `wscript`, `cscript`, `mshta`, `rundll32`,
  `regsvr32`, `msbuild`, `installutil`, `msiexec`, `wsl`, `bash`, `conhost`, `wt`,
  `forfiles`, `schtasks`, `sc`, `runas`, `sudo`, `psexec`, `reg`, `regedit`, `wmic`,
  `explorer`, `control`, `mmc`, `certutil`, `bitsadmin`, `netsh`, debuggers (`cdb`,
  `windbg`) and more (`WIN_FORBIDDEN` in `nlsh/plugins.py`), and `python`/`py`/`node`/…
  with inline code (`-c`, `-e`). A placeholder can never be the program; values are passed
  as separate arguments (no `cmd.exe`, so `%`-expansion does not happen).
- **Who may write the files.** Instead of uid and mode bits, nlsh reads the owner and the
  access list (`GetNamedSecurityInfoW`) of the directory and of each file. The owner must
  be you, SYSTEM, Administrators or TrustedInstaller, and no access entry may let anyone
  else write, append, delete, or change the permissions or the owner (entries for
  `Everyone`, `Users`, `Authenticated Users`, `INTERACTIVE`, other accounts…). Links are
  not followed. The folders under `%APPDATA%` are fine as Windows creates them.
  **`C:\ProgramData` is not:** it lets every user create files in new subfolders, so a
  system-wide `actions.d` there is refused until an administrator tightens it, e.g.
  `icacls "%ProgramData%\nlsh\actions.d" /inheritance:r /grant:r *S-1-5-18:(OI)(CI)F
  *S-1-5-32-544:(OI)(CI)F *S-1-5-32-545:(OI)(CI)RX` (SYSTEM and Administrators full,
  Users read).
- `launch = true` starts the program detached (it is never waited for).

**Risk.** Without `risk`, a user-defined action is `confirm`: nlsh shows the exact
argv it is about to run (`This will run: …`) and asks first. Use `"safe"` only for
something harmless to run by mistake.

**What the model sees.** Each action is one line in the selector prompt: the `id`,
the `prompt` text (or the English description) and the parameter hints. Keep it
short and specific; every token is processed again when the server's prompt cache
misses (~60 tokens/s on a 4-thread CPU). Check how well it is picked with a few
sentences and `ai do --dry-run "<sentence>"`.

## Backends (for contributors)

`nlsh/backend.py` chooses the module that knows this desktop. A backend module
provides `SystemContext` (user folders, installed applications, processes, state
directory, trash) and `build_registry(plugin_dirs=None)`. Everything above it — the
selector prompt and schema (`nlsh/act.py`), validation and tokens, confirmation,
chains, the undo journal (`nlsh/broker.py`, `nlsh/journal.py`) and every frontend
(shell, window, a future voice front-end) — talks only to the registry and the
context. There are two backends: GNOME on Ubuntu (`nlsh/desktop.py`, with the Linux
parts in `nlsh/sysinfo.py` and `nlsh/reminders.py`) and, since 0.7.0, Windows 11
(`nlsh/windows.py`, with `nlsh/winapi.py` — every raw Windows call, behind one object the
tests replace — `nlsh/winsysinfo.py`, `nlsh/winreminders.py` and `nlsh/winawake.py`). A
backend may add optional hooks the selector prompt uses only when present:
`registry.folders` (its folder keys), `registry.chain_examples` (compound few-shot turns
for its ids) and `ctx.prompt_apps()` (which applications fit the prompt; Windows shows at
most 120, the installed applications and common Windows tools first). The GNOME prompt is
unchanged by them (a hash test in `tests/test_windows_backend.py`).
