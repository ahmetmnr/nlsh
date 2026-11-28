"""Reminders and timers on Windows (0.7.0): reminder_add / reminder_list / reminder_cancel.

A reminder is the same small JSON file as on Linux (nlsh/reminders.py), in
%LOCALAPPDATA%\\nlsh\\state\\reminders\\<id>.json, plus a per-user scheduled task:

    schtasks.exe /Create /XML <id>.task.xml /TN nlsh-reminder-<id>

The task definition (Task Scheduler schema 1.2) has a TimeTrigger with an ISO 8601
StartBoundary (locale-independent, unlike schtasks /SD /ST), runs as the user with an
interactive token (no stored password, no administrator rights), starts when available
if the computer was off or asleep at that time, and expires a day later
(DeleteExpiredTaskAfter removes it). Its action runs

    pythonw.exe -X utf8 <nlsh>\\bin\\nlsh reminder-fire --id <id>

Only nlsh's own launcher and the id (12 hex digits) are on that command line: the text
stays in the state file. reminder-fire shows a toast through Windows PowerShell's WinRT
API (ToastNotificationManager, under PowerShell's AppUserModelID, scenario "reminder":
it stays until dismissed; the text goes in on stdin, as data) or, if that fails, a
MessageBoxW; then it deletes the state file and its task. Unlike the systemd timers on
Linux, the tasks survive a reboot and logging off.
"""

import json
import os
import subprocess
import sys
import time
from xml.sax.saxutils import escape

from . import i18n, reminders, winapi
from .actions import CONFIRM, SAFE, Action, ActionError, Choice, Int, Step, Text
from .i18n import N_, _, _n
from .reminders import ID_RE

TASK_PREFIX = "nlsh-reminder-"
EXPIRE_AFTER = 86400                 # a reminder that could not be shown within a day is dropped
POWERSHELL_AUMID = r"{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe"


def task_name(rid):
    return TASK_PREFIX + rid


def schtasks(environ=None):
    return winapi.system_tool("schtasks.exe", environ)


def _xml_path(ctx, rid):
    return os.path.join(reminders._dir(ctx), rid + ".task.xml")


def launcher_argv(executable=None, root=None):
    """[pythonw.exe, -X, utf8, <root>\\bin\\nlsh]: what the task runs, before 'reminder-fire --id <id>'."""
    from .usersetup import package_root
    from .winawake import pythonw
    return [pythonw(executable), "-X", "utf8", os.path.join(root or package_root(), "bin", "nlsh")]


def _iso(ts):
    return time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime(ts))


def task_xml(rid, due, launcher):
    """The task definition. `launcher` is launcher_argv(); everything in it is escaped as XML text."""
    command, args = launcher[0], subprocess.list2cmdline(launcher[1:] + ["reminder-fire", "--id", rid])
    workdir = os.path.dirname(os.path.dirname(launcher[-1]))
    return f"""<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo>
    <Description>nlsh reminder</Description>
  </RegistrationInfo>
  <Triggers>
    <TimeTrigger>
      <StartBoundary>{_iso(due)}</StartBoundary>
      <EndBoundary>{_iso(due + EXPIRE_AFTER)}</EndBoundary>
      <Enabled>true</Enabled>
    </TimeTrigger>
  </Triggers>
  <Principals>
    <Principal id="Author">
      <LogonType>InteractiveToken</LogonType>
      <RunLevel>LeastPrivilege</RunLevel>
    </Principal>
  </Principals>
  <Settings>
    <MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries>
    <StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <AllowHardTerminate>true</AllowHardTerminate>
    <StartWhenAvailable>true</StartWhenAvailable>
    <RunOnlyIfNetworkAvailable>false</RunOnlyIfNetworkAvailable>
    <IdleSettings>
      <StopOnIdleEnd>false</StopOnIdleEnd>
      <RestartOnIdle>false</RestartOnIdle>
    </IdleSettings>
    <AllowStartOnDemand>true</AllowStartOnDemand>
    <Enabled>true</Enabled>
    <Hidden>false</Hidden>
    <RunOnlyIfIdle>false</RunOnlyIfIdle>
    <WakeToRun>false</WakeToRun>
    <ExecutionTimeLimit>PT10M</ExecutionTimeLimit>
    <DeleteExpiredTaskAfter>PT1H</DeleteExpiredTaskAfter>
    <Priority>7</Priority>
  </Settings>
  <Actions Context="Author">
    <Exec>
      <Command>{escape(command)}</Command>
      <Arguments>{escape(args)}</Arguments>
      <WorkingDirectory>{escape(workdir)}</WorkingDirectory>
    </Exec>
  </Actions>
</Task>
"""


def _write_xml(path, text):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with open(path, "w", encoding="utf-16") as fh:          # UTF-16 with a BOM, as schtasks /XML expects
        fh.write(text)


def task_exists(runner, rid, environ=None):
    rc, _out, _err = runner.query([schtasks(environ), "/Query", "/TN", task_name(rid)], timeout=10.0)
    return rc == 0


def pending(ctx, runner=None, now=None):
    """Reminders still to come, soonest first. One whose time has passed and whose task is gone
    (it fired, or was deleted) is dropped (without a runner: only left out)."""
    now = time.time() if now is None else now
    out = []
    try:
        names = sorted(os.listdir(reminders._dir(ctx)))
    except OSError:
        return []
    for name in names:
        if not name.endswith(".json"):
            continue
        rid = name[:-5]
        data = reminders.load(ctx, rid)
        if data is None or not isinstance(data.get("due"), (int, float)):
            continue
        if data["due"] <= now:
            if runner is None:
                continue
            if not task_exists(runner, rid, ctx.environ):
                reminders._remove(os.path.join(reminders._dir(ctx), name))
                reminders._remove(_xml_path(ctx, rid))
                continue
        out.append(dict(data, id=rid))
    return sorted(out, key=lambda d: d["due"])


def _add_plan(p, ctx, runner):
    import secrets
    rid = secrets.token_hex(6)
    path = os.path.join(reminders._dir(ctx), rid + ".json")
    xml_path = _xml_path(ctx, rid)
    now = time.time()
    due = now + p["minutes"] * 60
    data = {"text": p["text"], "minutes": p["minutes"], "created": now, "due": due, "lang": i18n.language()}
    xml = task_xml(rid, due, launcher_argv())
    save = Step(call=lambda: reminders._write(path, data), label=_("save the reminder ({path})", path=path))
    save.meta = {"id": rid}
    write = Step(call=lambda: _write_xml(xml_path, xml),
                 label=_("write the task definition ({path})", path=xml_path))
    create = Step([schtasks(ctx.environ), "/Create", "/XML", xml_path, "/TN", task_name(rid)])
    tidy = Step(call=lambda: reminders._remove(xml_path), label=_("delete {path}", path=xml_path))
    return [save, write, create, tidy]


def _cancel_steps(ctx, rids):
    steps = []
    for rid in rids:
        steps.append(Step([schtasks(ctx.environ), "/Delete", "/TN", task_name(rid), "/F"]))
        path = os.path.join(reminders._dir(ctx), rid + ".json")
        steps.append(Step(call=lambda path=path: reminders._remove(path), label=_("delete {path}", path=path)))
    return steps


def _add_revert(state, ctx, runner):
    rid = state.get("id")
    if not isinstance(rid, str) or not ID_RE.match(rid):
        raise ActionError(_("The saved state of this action cannot be used any more."))
    if not any(r["id"] == rid for r in pending(ctx, runner)):
        raise ActionError(_("Nothing to undo: that reminder has already gone off or was cancelled."))
    return _cancel_steps(ctx, [rid]), _("The reminder will be cancelled.")


def _list_answer(p, ctx, runner):
    items = pending(ctx, runner)
    if not items:
        return _("No reminders are pending.")
    lines = [_("{when}: {what}", when=reminders._when(r["due"]), what=r.get("text") or _("timer")) for r in items[:10]]
    return _n("{n} reminder: {list}.", "{n} reminders: {list}.", len(items), list="; ".join(lines))


def _chosen(p, ctx, runner):
    items = pending(ctx, runner)
    if not items:
        raise ActionError(_("No reminders are pending."))
    if p["which"] == "all":
        return items
    return [max(items, key=lambda r: r.get("created", 0))]


def _cancel_preview(p, ctx):
    items = _chosen(p, ctx, None)
    names = "; ".join(f"{reminders._when(r['due'])}: {r.get('text') or _('timer')}" for r in items[:5])
    return _n("{n} reminder will be cancelled: {list}.", "{n} reminders will be cancelled: {list}.", len(items),
              list=names)


def _cancel_plan(p, ctx, runner):
    return _cancel_steps(ctx, [r["id"] for r in _chosen(p, ctx, runner)])


def build_actions():
    return [
        Action(
            "reminder_add", N_("Reminder"),
            N_("Shows a reminder (a notification) after the given number of minutes; without a text it is a timer."),
            [Int("minutes", N_("in how many minutes (1-1440)"), 1, 1440),
             Text("text", N_("what to remind of (may be empty)"), max_len=120, default="",
                  prompt="neyi hatırlatacağı (boş olabilir)")],
            SAFE, reminders._add_preview, reminders._add_done,
            plan=_add_plan, after=reminders._add_after, revert=_add_revert,
            mechanism=N_("a state file in %LOCALAPPDATA%\\nlsh\\state\\reminders + a per-user scheduled task "
                         "(schtasks /Create /XML, task nlsh-reminder-<id>: ISO 8601 start time, your interactive "
                         "logon, no password, no administrator rights) running `pythonw <nlsh> reminder-fire --id "
                         "<id>`; the text is never on a command line; a toast through Windows PowerShell "
                         "(ToastNotificationManager), else a message box; survives a reboot"),
            verified=N_("task definition registered and deleted again here (a far-future test task); the toast "
                        "was not shown"),
            prompt="Belirtilen dakika sonra bir hatırlatma bildirimi gösterir; metin yoksa zamanlayıcıdır (timer)."),
        Action(
            "reminder_list", N_("Pending reminders"), N_("Lists the reminders that have not gone off yet."), [],
            SAFE, N_("Looking up the pending reminders."), "",
            answer=_list_answer,
            mechanism=N_("reads %LOCALAPPDATA%\\nlsh\\state\\reminders; schtasks /Query for the ones that are due"),
            verified=N_("tested here with state files"),
            prompt="Bekleyen hatırlatmaları listeler."),
        Action(
            "reminder_cancel", N_("Cancel reminders"), N_("Cancels the most recent reminder, or all of them."),
            [Choice("which", N_("which ones"), [("last", N_("the most recent")), ("all", N_("all"))],
                    prompt="hangileri", prompt_labels={"last": "en son kurulan", "all": "hepsi"})],
            CONFIRM, _cancel_preview, N_("Cancelled."),
            plan=_cancel_plan,
            mechanism=N_("schtasks /Delete /TN nlsh-reminder-<id> /F and the state file is deleted"),
            verified=N_("run here on a far-future test task"),
            prompt="Bekleyen hatırlatmaları iptal eder (en sonuncusunu veya hepsini)."),
    ]


# --- `nlsh reminder-fire --id <id>` (run by the scheduled task) -----------------------------------------

_TOAST_SCRIPT = r"""$ErrorActionPreference = 'Stop'
[Console]::InputEncoding = [Text.Encoding]::UTF8
$d = [Console]::In.ReadToEnd() | ConvertFrom-Json
[void][Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
[void][Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom, ContentType = WindowsRuntime]
$x = New-Object Windows.Data.Xml.Dom.XmlDocument
$x.LoadXml('<toast scenario="reminder"><visual><binding template="ToastGeneric"><text/><text/></binding></visual><actions><action arguments="dismiss" activationType="system"/></actions></toast>')
$t = $x.GetElementsByTagName('text')
[void]$t.Item(0).AppendChild($x.CreateTextNode($d.title))
[void]$t.Item(1).AppendChild($x.CreateTextNode($d.body))
$x.GetElementsByTagName('action').Item(0).SetAttribute('content', $d.ok)
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($d.app).Show([Windows.UI.Notifications.ToastNotification]::new($x))
"""


def toast_argv(environ=None):
    return winapi.powershell_argv(_TOAST_SCRIPT, environ)


def toast_input(title, body, ok):
    """What the toast script reads on stdin: JSON, ASCII only (\\u escapes), so no code page is involved."""
    return json.dumps({"title": title, "body": body, "ok": ok, "app": POWERSHELL_AUMID}, ensure_ascii=True)


def _show_toast(title, body, ok):
    proc = subprocess.run(toast_argv(), input=toast_input(title, body, ok).encode("ascii"), capture_output=True,
                          timeout=30, creationflags=0x08000000)       # CREATE_NO_WINDOW
    return proc.returncode


def _message_box(title, body):
    import ctypes
    user32 = ctypes.WinDLL("user32")
    user32.MessageBoxW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_wchar_p, ctypes.c_uint]
    # MB_OK | MB_ICONINFORMATION | MB_SETFOREGROUND | MB_TOPMOST
    return 0 if user32.MessageBoxW(None, body, title, 0x0 | 0x40 | 0x10000 | 0x40000) else 1


def fire(ctx, rid, show=None, runner=None):
    """Shows the reminder, deletes its file and its task. Returns an exit status. `show(title, body,
    ok) -> rc` is injectable (tests); by default a toast, else a message box."""
    data = reminders.load(ctx, rid)
    if data is None:
        return 1
    with i18n.use(data.get("lang") or "auto"):
        title = _("Reminder") if data.get("text") else _("Timer")
        body = data.get("text") or _n("{n} minute is up.", "{n} minutes are up.", int(data.get("minutes") or 0))
        ok = _("OK")
    if show is None:
        def show(t, b, o):
            try:
                if _show_toast(t, b, o) == 0:
                    return 0
            except (OSError, subprocess.SubprocessError):
                pass
            return _message_box(t, b)
    try:
        rc = show(title, body, ok)
    except OSError:
        rc = 1
    reminders._remove(os.path.join(reminders._dir(ctx), rid + ".json"))
    reminders._remove(_xml_path(ctx, rid))
    argv = [schtasks(ctx.environ), "/Delete", "/TN", task_name(rid), "/F"]
    try:
        if runner is not None:
            runner.query(argv, timeout=15.0)
        else:
            subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True, timeout=15,
                           creationflags=0x08000000 if sys.platform == "win32" else 0)
    except (OSError, subprocess.SubprocessError):
        pass
    return 0 if rc == 0 else 1
