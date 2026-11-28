"""Explaining why a command returned a non-zero exit status ("cause / try this")."""

import os
import re
import time

from . import prompts
from .client import parse_json_reply
from .manpages import ManIndex
from .shparse import command_exists, command_words
from .suggest import clean_command

MAX_OUTPUT_CHARS = 2500
_ANSI_RE = re.compile(r"\x1b\[[0-9;?]*[A-Za-z]|\x1b\][^\x07]*\x07")
_OPTION_HINT_RE = re.compile(
    r"\b(option|usage|invalid|unrecognized|unknown|illegal|missing operand|argument|"
    r"seçenek|geçersiz|kullanım)\b", re.I)


def tail_text(text, max_chars=MAX_OUTPUT_CHARS):
    text = _ANSI_RE.sub("", text or "").replace("\r\n", "\n")
    text = "\n".join(line.rsplit("\r", 1)[-1] for line in text.split("\n"))
    text = text.strip("\n")
    if len(text) <= max_chars:
        return text
    cut = text[-max_chars:]
    nl = cut.find("\n")
    return cut[nl + 1:] if 0 <= nl < 200 else cut


def output_from_pane(pane, command):
    """From a tmux pane capture, the output printed after the failed command line."""
    lines = _ANSI_RE.sub("", pane or "").replace("\r", "").split("\n")
    while lines and not lines[-1].strip():
        lines.pop()
    end = len(lines)
    # Drop the line on which `why` (or `neden`) itself was typed.
    for i in range(len(lines) - 1, max(-1, len(lines) - 4), -1):
        if re.search(r"(^|\s)(why|neden)\s*$", lines[i]):
            end = i
            break
    start = None
    needle = command.strip()
    if needle:
        # The prompt line ends with the typed command; prefer that over output lines
        # that merely mention it (e.g. "bash: foo: command not found").
        for test in (lambda ln: ln.rstrip().endswith(needle), lambda ln: needle in ln):
            for i in range(end - 1, -1, -1):
                if test(lines[i]):
                    start = i + 1
                    break
            if start is not None:
                break
    prompt = ""
    if start is None:
        start = max(0, end - 30)
    elif lines[start - 1].rstrip().endswith(needle):
        prompt = lines[start - 1].rstrip()[: -len(needle)].rstrip()
    body = lines[start:end]
    # Drop our own hint line(s) and empty prompt lines (Enter on an empty line).
    body = [ln for ln in body
            if not ln.startswith("nlsh: ") and not (prompt and ln.rstrip() == prompt)]
    return tail_text("\n".join(body))


_WRAPPERS = {"sudo", "doas", "env", "time", "nohup", "nice", "ionice", "timeout", "stdbuf", "command", "exec"}
# Exit status 1 of these means "nothing found / false / different", not a failure. What the
# model is told (fixed English text, not shown to people).
_STATUS_1 = {
    "grep": "no line matched the pattern", "egrep": "no line matched the pattern",
    "fgrep": "no line matched the pattern", "zgrep": "no line matched the pattern",
    "rg": "no line matched the pattern",
    "lsof": "no open file or port matched (for a port: nothing is using it; without sudo only your own "
            "processes are listed)",
    "fuser": "no process uses that file or port",
    "pgrep": "no matching process is running", "pidof": "no matching process is running",
    "pkill": "no matching process was running", "killall": "no matching process was running",
    "diff": "the files differ", "cmp": "the files differ",
    "test": "the condition is false (for example the file does not exist)",
    "[": "the condition is false (for example the file does not exist)",
    "[[": "the condition is false (for example the file does not exist)",
    "which": "the program is not on PATH",
}
_SIGNALS = {1: "SIGHUP: the terminal was closed", 2: "SIGINT: Ctrl-C was pressed",
            3: "SIGQUIT: Ctrl-\\ was pressed", 6: "SIGABRT: the program aborted itself",
            9: "SIGKILL: killed by force, often by the out-of-memory killer",
            11: "SIGSEGV: the program crashed", 13: "SIGPIPE: the reader of its output went away",
            15: "SIGTERM: asked to stop"}


def status_note(command, status, output=""):
    """A fact about the exit status for the model (0.5.0, eval/explain.toml): small
    models read exit status 1 of grep/lsof as "not installed" without it."""
    try:
        code = int(str(status).strip())
    except ValueError:
        return ""
    words = [w for w in command_words(command) if w not in _WRAPPERS]
    last = os.path.basename(words[-1]) if words else ""
    if code == 127:
        return "Exit status 127: the shell did not find the command (not installed, or mistyped)."
    if code == 126:
        return "Exit status 126: the file was found but cannot be run (no execute permission, or not a program)."
    if code > 128 and code - 128 in _SIGNALS:
        return f"Exit status {code}: the command was stopped by signal {code - 128} ({_SIGNALS[code - 128]})."
    if code == 1 and last in _STATUS_1 and (not (output or "").strip() or last in ("diff", "cmp")):
        return (f"Exit status 1: {last} returns 1 when {_STATUS_1[last]}. That is an answer, not an error; "
                f"{last} itself is installed and ran.")
    if last == "systemctl" and code in (1, 3, 4):
        sub = next((w for w in re.findall(r"\b(is-active|is-enabled|is-failed|status)\b", command)), "")
        if sub:
            return (f"Exit status {code}: systemctl {sub} returns {code} when the unit is not "
                    f"{'enabled' if sub == 'is-enabled' else 'running (inactive) or unknown'}; systemctl itself works.")
    return ""


def _reference(command, output, cfg, man, search_path=None):
    if not _OPTION_HINT_RE.search(output or ""):
        return ""
    words = [w for w in command_words(command) if w not in ("sudo", "doas", "env", "time", "nohup")]
    if not words or not command_exists(words[0], search_path=search_path):
        return ""
    man = man or ManIndex(cfg.resolved_cache_dir(), search_path=search_path)
    keywords = re.findall(r"[A-Za-z][A-Za-z-]{3,}", output)[:12]
    return man.excerpt(words[0], keywords, min(900, cfg.excerpt_chars))


def explain(command, status, output, cfg, client, man=None, search_path=None, shell="bash", ps_exe=None):
    """Returns dict(cause, fix, command, seconds). Raises ModelError.
    shell="powershell" (0.7.0): a command that failed in PowerShell (nlsh/pwsh.py); its
    status is an exit code or "error" (a PowerShell error record, the output is its text)."""
    if shell == "powershell":
        from .pwsh import explain_powershell
        return explain_powershell(command, status, output, cfg, client, ps_exe=ps_exe, search_path=search_path)
    output = tail_text(output)
    reference = _reference(command, output, cfg, man, search_path)
    note = status_note(command, status, output)
    start = time.monotonic()
    reply = client.chat(prompts.explain_messages(command, status, output, reference, note=note), max_tokens=220)
    seconds = time.monotonic() - start
    data = parse_json_reply(reply.text) or {}
    cause = re.sub(r"\s+", " ", str(data.get("cause") or "")).strip()
    fix = re.sub(r"\s+", " ", str(data.get("fix") or "")).strip()
    fixed = clean_command(data.get("command") or "")
    if fixed.strip() == command.strip():
        fixed = ""
    if not cause and not fix and reply.text and not data:
        cause = re.sub(r"\s+", " ", reply.text).strip()[:300]
    return {"cause": cause, "fix": fix, "command": fixed, "seconds": seconds}
