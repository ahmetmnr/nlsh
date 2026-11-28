"""Reminders and timers (0.5.0): "remind me in 10 minutes to take the pizza out".

A reminder is a small JSON file in $XDG_STATE_HOME/nlsh/reminders/<id>.json plus a
transient systemd user timer:

    systemd-run --user --unit=nlsh-reminder-<id> --on-active=<N>m ... -- <nlsh> reminder-fire --id <id>

Only nlsh's own launcher and the id (12 hex digits) are in the timer's argv: the
user's text never reaches a command line, an environment variable or systemd's
`$VAR` / `%` expansion. When the timer fires, `nlsh reminder-fire` reads the file,
shows a notification (org.freedesktop.Notifications through gdbus, urgency
critical, so it stays until dismissed) and deletes the file.

Transient timers belong to the user's systemd manager: they do not survive a
reboot or the end of the last session (the listing then drops them).
"""

import json
import os
import re
import secrets
import subprocess
import sys
import time

from . import i18n
from .actions import CONFIRM, SAFE, Action, ActionError, Choice, Int, Step, Text
from .i18n import N_, _, _n

ID_RE = re.compile(r"^[0-9a-f]{12}\Z")       # \Z: "$" would also accept a trailing newline


def _dir(ctx):
    return os.path.join(ctx.state_dir(), "reminders")


def unit(rid):
    return f"nlsh-reminder-{rid}"


def _write(path, data):
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as fh:
        json.dump(data, fh, ensure_ascii=False)


def _remove(path):
    try:
        os.unlink(path)
    except FileNotFoundError:
        pass


def load(ctx, rid):
    if not ID_RE.match(rid or ""):
        return None
    try:
        with open(os.path.join(_dir(ctx), rid + ".json"), encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) else None


def pending(ctx, runner=None, now=None):
    """Reminders still to come, soonest first. A file whose time has passed and whose
    timer is gone (reboot, logout) is dropped (without a runner: only left out)."""
    now = time.time() if now is None else now
    out = []
    try:
        names = sorted(os.listdir(_dir(ctx)))
    except OSError:
        return []
    for name in names:
        rid = name[:-5] if name.endswith(".json") else ""
        data = load(ctx, rid)
        if data is None or not isinstance(data.get("due"), (int, float)):
            continue
        if data["due"] <= now:
            if runner is None:
                continue
            rc, out_text, _err = runner.query(["systemctl", "--user", "is-active", unit(rid) + ".timer"])
            if out_text.strip() not in ("active", "activating"):
                _remove(os.path.join(_dir(ctx), name))
                continue
        out.append(dict(data, id=rid))
    return sorted(out, key=lambda d: d["due"])


def _when(due, now=None):
    now = time.time() if now is None else now
    minutes = max(0, int(round((due - now) / 60)))
    return _n("in {n} minute ({clock})", "in {n} minutes ({clock})", minutes,
              clock=time.strftime("%H:%M", time.localtime(due)))


# --- actions ---------------------------------------------------------------------------------

def _add_preview(p, ctx):
    due = time.time() + p["minutes"] * 60
    if p["text"]:
        return _("A reminder will be shown {when}: “{text}”.", when=_when(due), text=p["text"])
    return _("A timer will go off {when}.", when=_when(due))


def _add_done(p, ctx):
    due = time.time() + p["minutes"] * 60
    if p["text"]:
        return _("Reminder set for {clock}: “{text}”.", clock=time.strftime("%H:%M", time.localtime(due)),
                 text=p["text"])
    return _("Timer set for {clock}.", clock=time.strftime("%H:%M", time.localtime(due)))


def _launcher():
    from .usersetup import launcher_path
    path = launcher_path()
    return [path] if os.access(path, os.X_OK) else [sys.executable, path]


def _add_plan(p, ctx, runner):
    if not runner.which("systemd-run"):
        raise ActionError(_("This needs {program}, which is not installed (package {package}).",
                            program="systemd-run", package="systemd"))
    rid = secrets.token_hex(6)
    path = os.path.join(_dir(ctx), rid + ".json")
    now = time.time()
    data = {"text": p["text"], "minutes": p["minutes"], "created": now, "due": now + p["minutes"] * 60,
            "lang": i18n.language()}
    save = Step(call=lambda: _write(path, data), label=_("save the reminder ({path})", path=path))
    save.meta = {"id": rid}
    timer = Step(["systemd-run", "--user", "--unit=" + unit(rid), f"--on-active={p['minutes']}m",
                  "--timer-property=AccuracySec=1s", "--collect", "--quiet", "--description=nlsh reminder",
                  "--", *_launcher(), "reminder-fire", "--id", rid])
    return [save, timer]


def _add_after(p, ctx, state, result, steps):
    for step in steps:
        meta = getattr(step, "meta", None)
        if meta and ID_RE.match(meta.get("id", "")):
            return {"id": meta["id"]}
    return None


def _cancel_steps(ctx, rids):
    steps = [Step(["systemctl", "--user", "stop", *[unit(r) + ".timer" for r in rids]])]
    for rid in rids:
        path = os.path.join(_dir(ctx), rid + ".json")
        steps.append(Step(call=lambda path=path: _remove(path), label=_("delete {path}", path=path)))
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
    lines = []
    for r in items[:10]:
        what = r.get("text") or _("timer")
        lines.append(_("{when}: {what}", when=_when(r["due"]), what=what))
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
    names = "; ".join(f"{_when(r['due'])}: {r.get('text') or _('timer')}" for r in items[:5])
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
            SAFE, _add_preview, _add_done,
            plan=_add_plan, after=_add_after, revert=_add_revert,
            mechanism=N_("a state file in ~/.local/state/nlsh/reminders + systemd-run --user --on-active=N "
                         "(transient timer running `nlsh reminder-fire --id <id>`; the text is never on a "
                         "command line); notification through org.freedesktop.Notifications"),
            verified=N_("argv and state files tested here; the timer and the notification not run in a "
                        "GNOME session; lost on reboot or logout"),
            prompt="Belirtilen dakika sonra bir hatırlatma bildirimi gösterir; metin yoksa zamanlayıcıdır (timer)."),
        Action(
            "reminder_list", N_("Pending reminders"), N_("Lists the reminders that have not gone off yet."), [],
            SAFE, N_("Looking up the pending reminders."), "",
            answer=_list_answer,
            mechanism=N_("reads ~/.local/state/nlsh/reminders; systemctl --user is-active for the ones that are due"),
            verified=N_("tested here with state files"),
            prompt="Bekleyen hatırlatmaları listeler."),
        Action(
            "reminder_cancel", N_("Cancel reminders"), N_("Cancels the most recent reminder, or all of them."),
            [Choice("which", N_("which ones"), [("last", N_("the most recent")), ("all", N_("all"))],
                    prompt="hangileri", prompt_labels={"last": "en son kurulan", "all": "hepsi"})],
            CONFIRM, _cancel_preview, N_("Cancelled."),
            plan=_cancel_plan,
            mechanism=N_("systemctl --user stop nlsh-reminder-<id>.timer and the state file is deleted"),
            verified=N_("argv tested here, not run in a GNOME session"),
            prompt="Bekleyen hatırlatmaları iptal eder (en sonuncusunu veya hepsini)."),
    ]


# --- `nlsh reminder-fire --id <id>` (run by the timer) ------------------------------------------

def _gv(text):
    """GVariant text form of a string (gdbus call arguments)."""
    return "'" + text.replace("\\", "\\\\").replace("'", "\\'").replace("\n", "\\n") + "'"


def notify_argv(summary, body):
    return ["gdbus", "call", "--session", "--dest", "org.freedesktop.Notifications",
            "--object-path", "/org/freedesktop/Notifications", "--method", "org.freedesktop.Notifications.Notify",
            _gv("nlsh"), "0", _gv("alarm-symbolic"), _gv(summary), _gv(body), "[]",
            "{'urgency': <byte 2>}", "0"]


def fire(ctx, rid, run=None):
    """Shows the reminder and deletes its file. Returns an exit status."""
    data = load(ctx, rid)
    if data is None:
        return 1
    with i18n.use(data.get("lang") or "auto"):
        summary = _("Reminder") if data.get("text") else _("Timer")
        body = data.get("text") or _n("{n} minute is up.", "{n} minutes are up.", int(data.get("minutes") or 0))
    run = run or (lambda argv: subprocess.run(argv, stdin=subprocess.DEVNULL, capture_output=True,
                                              timeout=15).returncode)
    try:
        rc = run(notify_argv(summary, body))
    except (OSError, subprocess.SubprocessError):
        rc = 1
    _remove(os.path.join(_dir(ctx), rid + ".json"))
    return 0 if rc == 0 else 1
