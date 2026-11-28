"""Command-line entry point. Never shows a Python traceback to the user
(set NLSH_DEBUG=1 to see one)."""

import json
import os
import shlex
import shutil
import sys
import tempfile

from . import __version__
from . import config as config_mod
from . import i18n
from .client import ModelError
from .i18n import N_, _
from .safety import DANGER, classify
from .ui import BOLD, DIM, GREEN, RED, YELLOW, Thinking, paint, say

USAGE = N_("""\
nlsh (short name: ai) - natural language for the shell and the desktop

Usage:
  ai <request...>                 If the request is one of the desktop actions, do it
                                  (like "ai do"); otherwise put a shell command for it
                                  on your prompt (auto_action = false: always a command)
  ai do [--dry-run] [--json] "<request>"
                                  Only desktop actions: preview, confirmation for the
                                  risky ones, then run (--dry-run: only show what would run)
  ai suggest [options] -- <request...>
                                  Only a shell command, never an action (for scripts)
        --print                   Print the command on standard output (default)
        --pending FILE            Write the command to FILE (shell integration)
        --json                    Print the whole result as JSON
        --timing                  Show how long each stage took
        --pipeline two-call|single, --model NAME   Change a setting for this run
  ai voice [--dry-run] [--file F.wav] [--lang auto|en|tr] [--transcribe]
                                  Say the request: Enter starts, Enter (or a pause) stops.
                                  What was heard is shown, then handled like ai <request>
                                  (--file: a recording instead of the microphone;
                                  --transcribe: only print what was heard). Alias: listen
  ai voice setup [--yes] [--model NAME]
                                  Download the speech engine and model (asks first)
  ai actions [--json]             List the desktop actions
  ai undo [--dry-run] [--json]    Undo the most recent action that can be undone
  ai history [--json]             The last actions, and which ones can be undone
  ai window                       One-line desktop window (GTK 4; tkinter on Windows)
  ai shortcut install [--binding KEY] | remove | status
                                  Keyboard shortcut for the window: GNOME, or a Start-menu
                                  shortcut on Windows (default <Control><Alt>space)
  ai explain --cmd COMMAND --status CODE [--stderr-file F | --pane-file F | --output-file F]
                                  Explain why a command returned a non-zero exit code
  ai check -- <command>           Safety warnings for a command
  ai doctor                       Check the installation and the model connection
  ai config                       Show the current settings
  ai setup [--yes]                Check Ollama and the model, download the model (asks
                                  first), turn on the shortcut and the shell integration
  ai setup --undo                 Remove this user's shortcut and ~/.bashrc block
  ai setup --first-login          (package) Runs once by itself at the first login
  ai cache-clear                  Delete the man page cache
  ai daemon [--foreground] [--socket PATH] [--idle-exit SEC]
                                  Run the nlshd service (normally started by systemd)
  ai help | ai version

In the shell (bash, and PowerShell on Windows): type a sentence and press Enter for
a command (never an action); Alt+Enter (PowerShell also Ctrl+Alt+Enter) rewrites the
line in place. After a command that failed, `why` explains it.
""")

EXIT_OK, EXIT_ERROR, EXIT_MODEL, EXIT_NOCMD, EXIT_INTERRUPT = 0, 1, 2, 3, 130


class UsageError(Exception):
    pass


def _parse(argv, flags, options):
    """Tiny option parser: returns (opts, positional). Everything after -- is positional."""
    opts = {}
    rest = []
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg == "--":
            rest.extend(argv[i + 1:])
            break
        if arg in flags:
            opts[arg] = True
        elif arg in options:
            if i + 1 >= len(argv):
                raise UsageError(_("{option} needs a value", option=arg))
            opts[arg] = argv[i + 1]
            i += 1
        elif arg.startswith("--") and "=" in arg and arg.split("=", 1)[0] in options:
            key, value = arg.split("=", 1)
            opts[key] = value
        elif arg.startswith("--") and not rest:
            raise UsageError(_("unknown option: {option}", option=arg))
        else:
            rest.append(arg)
        i += 1
    return opts, rest


def _load_config(overrides=None):
    cfg = config_mod.load()
    for key, value in (overrides or {}).items():
        if value is not None:
            try:
                setattr(cfg, key, config_mod._coerce(key, type(getattr(cfg, key)), value))
            except (TypeError, ValueError):
                raise UsageError(_("invalid value: {key} = {value}", key=key, value=repr(value))) from None
    return cfg


def _show_problems(cfg):
    for problem in cfg.problems:
        say(problem, DIM)


def _print_warnings(warnings):
    for level, message in warnings:
        if level == DANGER:
            say(_("WARNING: {message}", message=message), RED)
        else:
            say(_("Caution: {message}", message=message), YELLOW)


_STAGES = {"action": N_("action selection"), "plan": N_("plan"), "man": N_("man"),
           "generate": N_("generation"), "retry": N_("retry"), "total": N_("total"),
           "ground": N_("grounding"), "check": N_("check")}      # PowerShell (0.7.0)


def _format_timings(timings):
    parts = [_("{stage} {seconds} s", stage=_(_STAGES[k]) if k in _STAGES else k, seconds=f"{v:.2f}")
             for k, v in timings.items()]
    return _("time: {stages}", stages=" · ".join(parts))


def _write_pending(path, command):
    directory = os.path.dirname(os.path.abspath(path))
    fd, tmp = tempfile.mkstemp(prefix=".pending.", dir=directory)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as fh:
            fh.write(command + "\n")
        os.replace(tmp, path)
    except BaseException:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def _flush_typeahead():
    """Drop keys typed while the model was thinking. Otherwise an impatient extra
    Enter would accept the suggestion before the user has seen it."""
    try:
        if sys.stdin is None or not sys.stdin.isatty():
            return
        if sys.platform == "win32":
            import msvcrt
            while msvcrt.kbhit():
                msvcrt.getwch()
            return
        import termios
        termios.tcflush(sys.stdin.fileno(), termios.TCIFLUSH)
    except (OSError, ValueError, AttributeError):
        pass


def _select_action(service, cfg, text):
    """Auto-routing (explicit `ai <request>`): the action selector's verdict, or None
    when it could not be asked and the shell suggestion should still be tried."""
    from .service import ServiceError
    try:
        with Thinking():
            return service.act(text, context="terminal")
    except ServiceError:
        return None
    except ModelError:
        if cfg.action_model and cfg.action_model != cfg.model:
            return None          # a separate action model may be missing; the shell model may answer
        raise


def default_shell():
    """The shell whose commands are suggested when --shell is not given (0.7.0)."""
    return "powershell" if sys.platform == "win32" else "bash"


def _shell_option(opts):
    from .suggest import SHELLS
    shell = opts.get("--shell") or default_shell()
    if shell not in SHELLS:
        raise UsageError(_("invalid value: {key} = {value}", key="--shell", value=repr(shell)))
    return shell


def _ps_exe(opts):
    """The requesting PowerShell (--ps-exe, else NLSH_PS_EXE from the profile script)."""
    return opts.get("--ps-exe") or os.environ.get("NLSH_PS_EXE") or None


_TEXT_ENV_RE = r"NLSH_[A-Z0-9_]{1,40}"


def _request_text(opts, words):
    """The request: the words, or (--text-env NAME) an environment variable. Windows
    PowerShell 5.1 cannot pass an argument with double quotes in it to a program intact,
    so the PowerShell integration hands the sentence over this way."""
    import re
    name = opts.get("--text-env")
    if name:
        if not re.fullmatch(_TEXT_ENV_RE, name):
            raise UsageError(_("invalid value: {key} = {value}", key="--text-env", value=repr(name)))
        return (os.environ.get(name) or "").strip()
    return " ".join(words).strip()


def cmd_suggest(argv):
    from .service import connect

    opts, words = _parse(argv, {"--print", "--json", "--timing", "--hotkey", "--auto", "--dry-run", "--inject",
                                "--inject-text"},
                         {"--pending", "--pipeline", "--model", "--cwd", "--shell", "--ps-exe", "--text-env"})
    text = _request_text(opts, words)
    if not text:
        raise UsageError(_("the request is empty"))
    shell = _shell_option(opts)
    cfg = _load_config({"pipeline": opts.get("--pipeline"), "model": opts.get("--model")})
    as_json = opts.get("--json")
    dry_run = opts.get("--dry-run")
    if dry_run:
        opts.pop("--pending", None)      # a dry run only shows: the command is printed, not put on the prompt
    if not as_json:
        _show_problems(cfg)
    # nlshd when its socket answers, otherwise the same pipeline in this process.
    service = connect(cfg)
    # --hotkey: called from bind -x. bash 5.1+ clears the visible line before the
    # call and redraws prompt + READLINE_LINE afterwards, so our lines simply
    # appear above the rewritten prompt.
    hotkey = opts.get("--hotkey")
    act_seconds = None
    # --auto: an explicit `ai <request>` / `nlsh <request>` (and what `ai voice` heard).
    # A desktop action wins; "none" (or an action the registry rejects) falls through to
    # the shell command.
    if opts.get("--auto") and cfg.auto_action and not as_json and not hotkey:
        res = _select_action(service, cfg, text)
        if res is not None and res.get("status") == "ok":
            if opts.get("--pending"):
                _flush_typeahead()
            return _do_action(service, res, dry_run=dry_run)
        if res is not None:
            act_seconds = res.get("seconds")
    with Thinking(enabled=not as_json):
        if shell == "bash":
            sug = service.suggest(text, cwd=opts.get("--cwd"))
        else:
            sug = service.suggest(text, cwd=opts.get("--cwd"), shell=shell, ps_exe=_ps_exe(opts))
    if opts.get("--pending") or hotkey:
        _flush_typeahead()
    timings = dict(sug.timings)
    if act_seconds:
        timings = dict({"action": act_seconds}, **timings)
        timings["total"] = timings.get("total", 0.0) + act_seconds
    if as_json:
        print(json.dumps(sug.as_dict(), ensure_ascii=False))
        return EXIT_OK if sug.command else EXIT_NOCMD
    if not sug.command:
        reason = sug.note or _("The model did not suggest a command.")
        say(_("Could not turn this into a command: {reason}", reason=reason), YELLOW)
        if opts.get("--timing") or cfg.show_timing:
            say(_format_timings(timings), DIM)
        return EXIT_NOCMD
    _print_warnings(sug.warnings)
    if cfg.show_note and sug.note:
        say(sug.note, DIM)
    if opts.get("--timing") or cfg.show_timing:
        say(_format_timings(timings), DIM)
    if dry_run:
        say(_("Suggested shell command (dry run; nlsh never runs it):"), DIM)
    if opts.get("--pending"):
        from . import console
        if opts.get("--inject-text") and console.type_text(sug.command):
            # PowerShell without PSReadLine (0.7.0): typed into the console's own line
            # editor, editable, not submitted; nothing is left pending.
            pass
        else:
            _write_pending(opts["--pending"], sug.command)
            if opts.get("--inject"):
                # PowerShell (0.7.0): a private key chord in the console's input queue makes the
                # profile's PSReadLine handler put the pending command on the next prompt line.
                console.inject_prefill_key()
    else:
        sys.stdout.write(sug.command + "\n")
        sys.stdout.flush()
    return EXIT_OK


def _read_file(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as fh:
            return fh.read()
    except OSError:
        return ""


EXIT_HINT = N_("the command returned exit code {status}. To explain it: {why}")


def cmd_explain(argv):
    from .explain import output_from_pane
    from .service import connect

    opts, rest = _parse(argv, {"--auto", "--no-output"},
                        {"--cmd", "--status", "--stderr-file", "--pane-file", "--output-file", "--shell", "--ps-exe",
                         "--cmd-env"})
    command = opts.get("--cmd") or " ".join(rest)
    if opts.get("--cmd-env"):
        command = _request_text({"--text-env": opts["--cmd-env"]}, [])
    if not command.strip():
        raise UsageError(_("--cmd is required"))
    shell = _shell_option(opts)
    status = opts.get("--status", "?")
    cfg = _load_config()
    if opts.get("--auto") and not cfg.auto_explain:
        say(_(EXIT_HINT, status=status, why=_("why")), DIM)
        return EXIT_OK
    _show_problems(cfg)
    output = ""
    if opts.get("--stderr-file"):
        output = _read_file(opts["--stderr-file"])
    elif opts.get("--output-file"):
        output = _read_file(opts["--output-file"])
    elif opts.get("--pane-file"):
        output = output_from_pane(_read_file(opts["--pane-file"]), command)
    service = connect(cfg)
    with Thinking(_("preparing an explanation…")):
        if shell == "bash":
            result = service.explain(command, status, output)
        else:
            result = service.explain(command, status, output, shell=shell, ps_exe=_ps_exe(opts))
    if opts.get("--no-output") or not output.strip():
        say(_("(without the command's output: a guess from the command and its exit code only)"), DIM)
    if result["cause"]:
        say(paint(_("Cause: "), BOLD) + result["cause"])
    if result["fix"]:
        say(paint(_("Try: "), BOLD) + result["fix"])
    if result["command"]:
        say("  " + paint(result["command"], BOLD))
        _print_warnings(classify(result["command"], shell))
    if not (result["cause"] or result["fix"] or result["command"]):
        say(_("The model gave no explanation."), YELLOW)
    return EXIT_OK


def cmd_check(argv):
    opts, rest = _parse(argv, set(), {"--shell", "--cmd-env"})
    command = " ".join(rest)
    if opts.get("--cmd-env"):
        command = _request_text({"--text-env": opts["--cmd-env"]}, [])
    _print_warnings(classify(command, _shell_option(opts)))
    return EXIT_OK


def cmd_config(argv):
    cfg = _load_config()
    present = lambda path: _("present") if os.path.isfile(path) else _("missing")   # noqa: E731
    print(_("# system-wide settings: {path} ({state})", path=cfg.system_path, state=present(cfg.system_path)))
    print(_("# user settings:        {path} ({state})", path=cfg.path, state=present(cfg.path)))
    print(_("# precedence: NLSH_* environment variable > user file > system file > built-in default"))
    for name in config_mod.SETTING_NAMES:
        value = getattr(cfg, name)
        if name == "api_key" and value:
            value = "***"
        print(f"{name} = {json.dumps(value, ensure_ascii=False)}")
    for problem in cfg.problems:
        print(_("# warning: {problem}", problem=problem))
    return EXIT_OK


def cmd_cache_clear(argv):
    cfg = _load_config()
    path = os.path.join(cfg.resolved_cache_dir(), "man")
    shutil.rmtree(path, ignore_errors=True)
    say(_("Cache deleted: {path}", path=path))
    ps_path = os.path.join(cfg.resolved_cache_dir(), "powershell")     # 0.7.0: PowerShell grounding
    if os.path.isdir(ps_path):
        shutil.rmtree(ps_path, ignore_errors=True)
        say(_("Cache deleted: {path}", path=ps_path))
    return EXIT_OK


# Messages of shell/nlsh.bash (printf formats), handed over by `shell-env` so that
# the shell speaks the same language as the helper.
SHELL_MESSAGES = {
    "bash_old": N_("bash 4.4 or newer is needed (this shell: %s); shell integration not loaded."),
    "rundir": N_("cannot create a safe runtime directory (%s); shell integration not loaded."),
    "not_found": N_("%s: command not found"),
    "hint": N_("the command returned exit code %s. To explain it: %s"),
    "hint_nocmd": N_("the command returned exit code %s."),
    "not_placed": N_("the suggested command could not be put on the command line: %s"),
    "nothing": N_("nothing to explain (no command returned a non-zero exit code)."),
    "last": N_("command to explain (exit code %s):"),
    "rerun": N_("run the command again to see its output? [y/N] "),
}


# Messages of shell/nlsh.ps1 (0.7.0; "%s" is filled in by the script, in order).
PS_MESSAGES = {
    "hint": SHELL_MESSAGES["hint"],
    "hint_error": N_("the command reported an error. To explain it: %s"),
    "nothing": SHELL_MESSAGES["nothing"],
    "last": SHELL_MESSAGES["last"],
    "rerun": SHELL_MESSAGES["rerun"],
    "not_placed": SHELL_MESSAGES["not_placed"],
    "offer": N_("suggested command (nothing has run): %s"),
    "run_it": N_("run it? [y/N] "),
    "helper": N_("the helper did not run (%s); PowerShell integration not loaded."),
    # descriptions of nlsh's key bindings (Get-PSReadLineKeyHandler shows them)
    "key_enter": N_("nlsh: a sentence becomes a PowerShell command on a new prompt line; other lines run as usual"),
    "key_hotkey": N_("nlsh: turn the text on the line into a PowerShell command (nothing runs)"),
    "key_prefill": N_("nlsh: put the suggested command on the prompt line"),
}


def cmd_shell_env(argv):
    opts, _rest = _parse(argv, set(), {"--shell"})
    if opts.get("--shell") == "powershell":
        return _shell_env_powershell()
    cfg = _load_config()
    values = {
        "__nlsh_cfg_hotkey": cfg.hotkey,
        "__nlsh_cfg_auto_explain": "1" if cfg.auto_explain else "0",
        "__nlsh_cfg_failure_hint": "1" if cfg.failure_hint else "0",
        "__nlsh_cfg_prefill": cfg.prefill,
        "__nlsh_lang": i18n.language(),
        "__nlsh_m_why": _("why"),
    }
    values.update({f"__nlsh_m_{key}": _(msgid) for key, msgid in SHELL_MESSAGES.items()})
    for key, value in values.items():
        print(f"{key}={shlex.quote(value)}")
    return EXIT_OK


def _shell_env_powershell():
    """Settings and messages for shell/nlsh.ps1: one line of JSON, ASCII only (\\u escapes),
    so the console's code page cannot garble it and nothing has to be evaluated."""
    from .console import PREFILL_CHORD
    cfg = _load_config()
    data = {
        "version": __version__,
        "hotkey": [c for c in cfg.powershell_hotkey.split(",") if c],
        "auto_explain": cfg.auto_explain, "failure_hint": cfg.failure_hint,
        "prefill": cfg.prefill, "lang": i18n.language(), "why": _("why"),
        "chord": PREFILL_CHORD,
        "messages": {key: _(msgid) for key, msgid in PS_MESSAGES.items()},
        "yes": sorted(i18n.yes_words()),
        # is_subcommand()'s word lists, so that `ai <words>` in PowerShell decides the same way
        "words": {"always": sorted(ALWAYS_SUBCOMMAND), "conditional": sorted(conditional_words()),
                  "shortcut_ops": sorted(SHORTCUT_WORDS), "voice": sorted(VOICE_WORDS),
                  "voice_ops": sorted(VOICE_OP_WORDS)},
    }
    print(json.dumps(data, ensure_ascii=True))
    return EXIT_OK


def cmd_doctor(argv):
    from . import doctor
    return doctor.main(_load_config())


# --- level 2 ---------------------------------------------------------------------

def _ask_yes(prompt):
    """y/yes (or the UI language's own words) from stdin (a terminal or a pipe). Default: no."""
    _flush_typeahead()
    try:
        sys.stderr.write(paint("nlsh: ", DIM) + paint(prompt, BOLD))
        sys.stderr.flush()
        answer = sys.stdin.readline() if sys.stdin is not None else ""
    except (OSError, ValueError):
        return False
    try:
        echoed = sys.stdin.isatty()
    except (AttributeError, ValueError):
        echoed = False
    if not echoed or not answer.endswith("\n"):     # piped answer / EOF: end the prompt line
        sys.stderr.write("\n")
    return answer.strip().lower() in i18n.yes_words()


def _do_action(service, res, dry_run=False, as_json=False):
    """After a successful selection (`ai do`, or `ai <request>` routed to an action):
    preview, confirmation for `confirm` actions, run."""
    from .service import ServiceError

    risk_note = _("  (needs confirmation)") if res["risk"] == "confirm" else ""
    steps = res.get("steps") or []
    if len(steps) > 1:
        for step in steps:
            say(paint(step["title"] + ": ", BOLD) + step["preview"])
        if risk_note:
            say(paint(risk_note.strip(), YELLOW))
    elif res.get("kind") != "info" or dry_run:
        say(paint(res["title"] + ": ", BOLD) + res["preview"] + paint(risk_note, YELLOW))
    try:
        if dry_run:
            out = service.run(token=res["token"], dry_run=True)
            if as_json:
                print(json.dumps(dict(res, plan=out), ensure_ascii=False))
                return EXIT_OK
            say(_("What would run (dry run, nothing was done):"), DIM)
            for line in out.get("display", []):
                print(line)
            return EXIT_OK
        confirmed = False
        if res["risk"] == "confirm":
            if not _ask_yes(_("Do you confirm? [y/N] ")):
                say(_("Cancelled; nothing was done."), DIM)
                return EXIT_NOCMD
            confirmed = True
        with Thinking(_("working…")):
            out = service.run(token=res["token"], confirmed=confirmed)
    except ServiceError as exc:
        say(str(exc), RED)
        return EXIT_ERROR
    if out.get("status") == "done":
        if out.get("kind") == "info":           # the answer is what was asked for: standard output
            sys.stdout.write((out.get("answer") or out.get("message") or "") + "\n")
            sys.stdout.flush()
        else:
            say(out.get("message") or _("Done."), GREEN)
        return EXIT_OK
    say(out.get("message") or _("The action failed."), RED)
    return EXIT_ERROR


def cmd_do(argv):
    from .service import connect

    opts, words = _parse(argv, {"--dry-run", "--json"}, {"--model"})
    text = " ".join(words).strip()
    if not text:
        raise UsageError(_("the request is empty (e.g. ai do \"turn on dark mode\")"))
    cfg = _load_config({"action_model": opts.get("--model")})
    as_json = opts.get("--json")
    if not as_json:
        _show_problems(cfg)
    service = connect(cfg)
    with Thinking(enabled=not as_json):
        res = service.act(text)
    if as_json and (res.get("status") != "ok" or not opts.get("--dry-run")):
        print(json.dumps(res, ensure_ascii=False))
        return EXIT_OK if res.get("status") == "ok" else EXIT_NOCMD
    if res.get("status") != "ok":
        say(res.get("message") or _("I can't do that."), YELLOW)
        return EXIT_NOCMD
    return _do_action(service, res, dry_run=opts.get("--dry-run"), as_json=as_json)


def cmd_actions(argv):
    from .service import connect

    opts, _words = _parse(argv, {"--json"}, set())
    cfg = _load_config()
    data = connect(cfg).catalogue()
    actions, errors = data.get("actions", []), data.get("errors", [])
    if opts.get("--json"):
        print(json.dumps(actions, ensure_ascii=False, indent=1))
        return EXIT_OK
    width = max([18] + [len(a["id"]) + 1 for a in actions])
    for a in actions:
        params = ", ".join(p["name"] for p in a["params"])
        risk = paint(_(" [confirm]"), YELLOW) if a["risk"] == "confirm" else ""
        marks = []
        if a.get("kind") == "info":
            marks.append(_("read-only"))
        if a.get("reversible"):
            marks.append(_("can be undone"))
        source = a.get("source") or "built-in"
        if source != "built-in":
            marks.append(_("user-defined: {path}", path=source))
        extra = paint("  [" + "; ".join(marks) + "]", DIM) if marks else ""
        print(f"{a['id']:{width}} {a['title']}{risk}" + (f"  ({params})" if params else "") + extra)
        print(f"{'':{width}} {a['description']}")
    for error in errors:
        say(_("user-defined action skipped: {error}", error=error), YELLOW)
    return EXIT_OK


def cmd_undo(argv):
    from .service import connect

    opts, rest = _parse(argv, {"--dry-run", "--json"}, set())
    if rest:
        raise UsageError(_("unexpected argument: {arg}", arg=rest[0]))
    cfg = _load_config()
    _show_problems(cfg)
    service = connect(cfg)
    res = service.undo()
    if opts.get("--json") and (res.get("status") != "ok" or not opts.get("--dry-run")):
        print(json.dumps(res, ensure_ascii=False))          # like `ai do --json`: the plan only
        return EXIT_OK if res.get("status") == "ok" else EXIT_NOCMD
    if res.get("status") != "ok":
        say(res.get("message") or _("Nothing to undo."), YELLOW)
        return EXIT_NOCMD
    return _do_action(service, res, dry_run=opts.get("--dry-run"), as_json=opts.get("--json"))


def _when(stamp):
    import time
    try:
        t = time.localtime(float(stamp))
    except (TypeError, ValueError, OverflowError):
        return "?"
    today = time.localtime()
    return time.strftime("%H:%M" if t[:3] == today[:3] else "%Y-%m-%d %H:%M", t)


def cmd_history(argv):
    from .service import connect

    opts, rest = _parse(argv, {"--json"}, {"--limit"})
    if rest:
        raise UsageError(_("unexpected argument: {arg}", arg=rest[0]))
    try:
        limit = int(opts.get("--limit", 20))
    except ValueError:
        raise UsageError(_("--limit must be a number")) from None
    cfg = _load_config()
    data = connect(cfg).history(limit=limit)
    if opts.get("--json"):
        print(json.dumps(data, ensure_ascii=False, indent=1))
        return EXIT_OK
    if not data.get("enabled", True):
        say(_("The action history is off (history = false)."), YELLOW)
        return EXIT_OK
    entries = data.get("entries", [])
    if not entries:
        say(_("No actions yet."), DIM)
        return EXIT_OK
    undo_next = data.get("next_undo") if "next_undo" in data else next(
        (e["id"] for e in entries if not e.get("undone") and any(s["reversible"] for s in e["steps"])), None)
    for e in entries:
        text = " ".join(s.get("message") or s.get("title") or "" for s in e["steps"])
        if e.get("undone"):
            mark = paint("  " + _("[undone]"), DIM)
        elif e["id"] == undo_next:
            mark = paint("  " + _("[ai undo reverts this]"), GREEN)
        elif any(s["reversible"] for s in e["steps"]):
            mark = paint("  " + _("[can be undone]"), DIM)
        else:
            mark = ""
        print(f"{_when(e.get('time'))}  {text}{mark}")
    return EXIT_OK


def cmd_reminder_fire(argv):
    """Run by a reminder's systemd timer (Windows: its scheduled task): show it, forget it."""
    opts, _rest = _parse(argv, set(), {"--id"})
    if sys.platform == "win32":
        from . import winreminders
        from .windows import SystemContext as WindowsContext
        return winreminders.fire(WindowsContext(), opts.get("--id") or "")
    from . import reminders
    from .desktop import SystemContext

    return reminders.fire(SystemContext(), opts.get("--id") or "")


def cmd_daemon(argv):
    from . import daemon

    if not daemon.supported():
        say(_("nlshd needs Unix sockets; on this system nlsh runs every request in its own process."), YELLOW)
        return EXIT_ERROR
    opts, rest = _parse(argv, {"--foreground"}, {"--socket", "--idle-exit"})
    if rest:
        raise UsageError(_("unexpected argument: {arg}", arg=rest[0]))
    try:
        idle = float(opts.get("--idle-exit", 0) or 0)
    except ValueError:
        raise UsageError(_("--idle-exit must be a number (seconds)")) from None
    cfg = _load_config()
    for problem in cfg.problems:
        daemon.log(problem)
    try:
        return daemon.run(cfg, socket_path=opts.get("--socket"), idle_exit=idle)
    except daemon.DaemonStartError as exc:
        say(str(exc), RED)
        return EXIT_ERROR


def cmd_window(argv):
    if sys.platform == "win32":                 # 0.7.0: the Tk window (nlsh/wingui.py)
        from . import wingui
        return wingui.main(_load_config(), argv) or EXIT_OK
    from . import gui
    return gui.main(_load_config(), argv) or EXIT_OK


VOICE_OPS = {"setup": "setup", "kur": "setup"}


def _record_terminal(cfg):
    """Push-to-talk on a terminal: Enter starts, Enter (or a pause after speech, or
    voice_max_seconds) stops. Without a terminal it starts at once."""
    from . import capture, voice
    keys = capture.Keys()
    recorder = capture.open_recorder()
    seconds = f"{cfg.voice_max_seconds:g}"
    if keys.tty:
        say(_("Press Enter and speak; Enter again stops (a pause or {seconds} s also stop).", seconds=seconds), BOLD)
        keys.wait_enter()
    else:
        say(_("Listening (at most {seconds} s)…", seconds=seconds), DIM)
    meter = voice.Meter()
    try:
        pcm, _ep = capture.listen(recorder, cfg.voice_max_seconds, cfg.voice_silence, stop=keys.enter, on_level=meter)
    finally:
        meter.done()
    return pcm


def cmd_voice(argv):
    """`ai voice`: what is said becomes the text of `ai <request>` (shown first)."""
    from . import audio, capture, stt, voice
    if argv and argv[0] in VOICE_OPS:
        return cmd_voice_setup(argv[1:])
    opts, rest = _parse(argv, {"--dry-run", "--transcribe", "--inject", "--inject-text"},
                        {"--file", "--lang", "--max-seconds", "--pending"})
    if rest:
        raise UsageError(_("unexpected argument: {arg}", arg=rest[0]))
    cfg = _load_config({"voice_lang": opts.get("--lang"), "voice_max_seconds": opts.get("--max-seconds")})
    cfg.voice_max_seconds = min(120.0, max(1.0, cfg.voice_max_seconds))
    _show_problems(cfg)
    try:
        engine = stt.from_config(cfg)
        if opts.get("--file"):
            pcm = audio.read_wav(opts["--file"])
        else:
            pcm = _record_terminal(cfg)
            voice.check_signal(pcm)          # exact zeros: a muted or blocked microphone
    except (stt.VoiceError, audio.AudioError, capture.CaptureError) as exc:
        say(str(exc), RED)
        return EXIT_ERROR
    if not audio.has_speech(pcm):
        say(_("No speech was heard (only silence or noise)."), YELLOW)
        return EXIT_NOCMD
    try:
        with Thinking(_("recognising…")):
            heard = engine.transcribe(pcm, cfg.voice_lang, fallback=i18n.language())
    except stt.VoiceError as exc:
        say(str(exc), RED)
        return EXIT_ERROR
    if not heard.text:
        say(_("Nothing was recognised; try again a little closer to the microphone."), YELLOW)
        return EXIT_NOCMD
    # Shown before anything happens; from here on it is a typed sentence.
    say(paint(_("Heard: “{text}”", text=heard.text), BOLD)
        + paint("  " + _("({language}, {seconds} s)", language=heard.language, seconds=f"{heard.seconds:.1f}"), DIM))
    _flush_typeahead()
    if opts.get("--transcribe"):
        sys.stdout.write(heard.text + "\n")
        sys.stdout.flush()
        return EXIT_OK
    args = ["--print", "--auto"]
    if opts.get("--dry-run"):
        args.append("--dry-run")
    elif opts.get("--pending"):
        args += ["--pending", opts["--pending"]]
        # PowerShell (0.7.0): how the command reaches the next prompt (see cmd_suggest).
        args += [flag for flag in ("--inject", "--inject-text") if opts.get(flag)]
    return cmd_suggest(args + ["--", heard.text])


def cmd_voice_setup(argv):
    from . import voicesetup
    opts, rest = _parse(argv, {"--yes"}, {"--model"})
    if rest:
        raise UsageError(_("unexpected argument: {arg}", arg=rest[0]))
    cfg = _load_config()
    return voicesetup.interactive(cfg, ask=None if opts.get("--yes") else _ask_yes, model_name=opts.get("--model"))


def _launcher_command():
    from .usersetup import LAUNCHER_SUBCOMMAND, launcher_path
    return f"{shlex.quote(launcher_path())} {LAUNCHER_SUBCOMMAND}"


SHORTCUT_OPS = {"install": "install", "kur": "install", "remove": "remove", "kaldır": "remove",
                "kaldir": "remove", "status": "status", "durum": "status"}


def cmd_shortcut(argv):
    from .shortcut import Shortcuts, ShortcutError, is_warning

    opts, rest = _parse(argv, set(), {"--binding", "--command"})
    action = SHORTCUT_OPS.get(rest[0] if rest else "status")
    cfg = _load_config()
    if sys.platform == "win32":                 # 0.7.0: a Start-menu shortcut with a key (nlsh/winshortcut.py)
        from . import winshortcut
        return winshortcut.cli(action, rest[0] if rest else "status", opts, cfg)
    sc = Shortcuts()
    try:
        if action == "install":
            notes = sc.install(opts.get("--command") or _launcher_command(), opts.get("--binding") or cfg.shortcut)
        elif action == "remove":
            notes = sc.remove()
        elif action == "status":
            entry = sc.status()
            notes = ([_("nlsh shortcut: {binding} -> {command}", binding=entry["binding"], command=entry["command"])]
                     if entry else [_("The nlsh shortcut is not installed (to install it: ai shortcut install).")])
        else:
            raise UsageError(_("unknown shortcut operation: {op} (install | remove | status)", op=rest[0]))
    except ShortcutError as exc:
        say(str(exc), RED)
        return EXIT_ERROR
    for note in notes:
        say(note, YELLOW if is_warning(note) else None)
    return EXIT_OK


def cmd_setup(argv):
    from . import usersetup as setup
    opts, rest = _parse(argv, {"--first-login", "--undo", "--yes"}, set())
    if rest:
        raise UsageError(_("unexpected argument: {arg}", arg=rest[0]))
    if opts.get("--first-login") and opts.get("--undo"):
        raise UsageError(_("--first-login and --undo cannot be used together"))
    cfg = _load_config()
    if opts.get("--first-login"):
        return setup.first_login(cfg)
    if opts.get("--undo"):
        return setup.undo(cfg)
    return setup.interactive(cfg, ask=None if opts.get("--yes") else _ask_yes)


# Canonical (English) names; Turkish aliases keep working.
COMMANDS = {
    "suggest": cmd_suggest, "explain": cmd_explain, "check": cmd_check, "doctor": cmd_doctor,
    "config": cmd_config, "cache-clear": cmd_cache_clear, "shell-env": cmd_shell_env,
    "do": cmd_do, "actions": cmd_actions, "daemon": cmd_daemon, "window": cmd_window,
    "shortcut": cmd_shortcut, "setup": cmd_setup, "undo": cmd_undo, "history": cmd_history,
    "reminder-fire": cmd_reminder_fire, "voice": cmd_voice,
}
ALIASES = {"yap": "do", "pencere": "window", "listen": "voice", "dinle": "voice"}
HELP_WORDS = ("-h", "--help", "help", "yardım")
VERSION_WORDS = ("--version", "version", "sürüm")

# First words that always start a subcommand (they take a free-text request)...
ALWAYS_SUBCOMMAND = {"suggest", "do", "yap"}
# ...and words that start one only when nothing, an option, or (for shortcut) one of
# its operations follows: `ai help me find big files` and `ai check the disk usage`
# are sentences. shell/nlsh.bash's __nlsh_entry() must list the same words
# (tests/test_cli.py checks that they do not drift apart).
SHORTCUT_WORDS = set(SHORTCUT_OPS)
VOICE_WORDS = {"voice", "listen", "dinle"}          # `ai voice setup` / `ai dinle kur`
VOICE_OP_WORDS = set(VOICE_OPS)


def subcommand_words():
    """Every first word that can start a subcommand."""
    return set(COMMANDS) | set(ALIASES) | {w for w in HELP_WORDS + VERSION_WORDS if not w.startswith("-")}


def conditional_words():
    return subcommand_words() - ALWAYS_SUBCOMMAND


def is_subcommand(argv):
    """Is argv a subcommand call (True) or a request sentence (False)?"""
    if not argv or argv[0].startswith("-") or argv[0] in ALWAYS_SUBCOMMAND:
        return True
    if argv[0] not in subcommand_words():
        return False
    if len(argv) == 1 or argv[1].startswith("-"):
        return True
    if argv[0] in VOICE_WORDS:
        return argv[1] in VOICE_OP_WORDS
    return argv[0] == "shortcut" and argv[1] in SHORTCUT_WORDS


def _init_language():
    try:
        i18n.set_language(config_mod.load().lang)
    except Exception:  # never let the language choice stop the command
        i18n.set_language(os.environ.get("NLSH_LANG", "auto"))


def main(argv=None):
    argv = list(sys.argv[1:] if argv is None else argv)
    _init_language()
    try:
        if argv and not is_subcommand(argv):
            return cmd_suggest(["--print", "--auto", "--"] + argv)
        if not argv or argv[0] in HELP_WORDS:
            sys.stdout.write(_(USAGE))
            return EXIT_OK
        if argv[0] in VERSION_WORDS:
            print(f"nlsh {__version__}")
            return EXIT_OK
        handler = COMMANDS.get(ALIASES.get(argv[0], argv[0]))
        if handler is None:
            return cmd_suggest(["--print", "--auto", "--"] + argv)
        return handler(argv[1:])
    except UsageError as exc:
        say(_("usage error: {error}  (help: ai --help)", error=exc), RED)
        return EXIT_ERROR
    except ModelError as exc:
        say(str(exc), RED)
        return EXIT_MODEL
    except KeyboardInterrupt:
        try:
            sys.stderr.write("\r\033[K" if sys.stderr.isatty() else "\n")
        except (OSError, ValueError):
            pass
        return EXIT_INTERRUPT
    except BrokenPipeError:
        return EXIT_OK
    except Exception as exc:  # last line of defence: no tracebacks in the user's terminal
        if os.environ.get("NLSH_DEBUG"):
            raise
        say(_("unexpected error: {kind}: {error}  (details: NLSH_DEBUG=1)", kind=type(exc).__name__, error=exc), RED)
        return EXIT_ERROR
