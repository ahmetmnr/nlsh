"""Request -> command pipeline.

two-call (default):
  1. plan: the model names up to 3 candidate programs and a few English keywords
  2. ground: keep candidates that exist, add apropos hits, pull trimmed man excerpts
  3. generate: the model writes the command with the excerpts in context
  4. validate: syntax (bash -n) and every command word must exist; one retry otherwise
single: steps 3 and 4 only, without a reference.
"""

import os
import re
import time
from concurrent.futures import ThreadPoolExecutor

from . import prompts
from .client import parse_json_reply
from .i18n import _
from .manpages import ManIndex
from .safety import classify
from .shparse import command_exists, missing_commands, syntax_error

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,40}$")


class Suggestion:
    def __init__(self):
        self.command = ""
        self.note = ""
        self.warnings = []      # [(level, turkish message)]
        self.missing = []       # command words not installed (after the retry)
        self.timings = {}       # stage -> seconds
        self.calls = 0
        self.candidates = []    # programs whose docs were given to the model
        self.not_installed = [] # planner candidates that do not exist here
        self.keywords = []
        self.reference_chars = 0
        self.retried = False
        self.first_command = ""

    def as_dict(self):
        return {
            "command": self.command, "note": self.note,
            "warnings": [{"level": lv, "message": msg} for lv, msg in self.warnings],
            "missing": self.missing, "timings": {k: round(v, 3) for k, v in self.timings.items()},
            "calls": self.calls, "candidates": self.candidates, "not_installed": self.not_installed,
            "keywords": self.keywords, "reference_chars": self.reference_chars,
            "retried": self.retried, "first_command": self.first_command,
        }

    @classmethod
    def from_dict(cls, data):
        """Inverse of as_dict() (used for results that come back from nlshd)."""
        sug = cls()
        sug.command = str(data.get("command") or "")
        sug.note = str(data.get("note") or "")
        sug.warnings = [(w.get("level", ""), w.get("message", "")) for w in data.get("warnings") or []]
        sug.missing = list(data.get("missing") or [])
        sug.timings = {k: float(v) for k, v in (data.get("timings") or {}).items()}
        sug.calls = int(data.get("calls") or 0)
        sug.candidates = list(data.get("candidates") or [])
        sug.not_installed = list(data.get("not_installed") or [])
        sug.keywords = list(data.get("keywords") or [])
        sug.reference_chars = int(data.get("reference_chars") or 0)
        sug.retried = bool(data.get("retried"))
        sug.first_command = str(data.get("first_command") or "")
        return sug


def _as_list(value):
    if isinstance(value, list):
        return value
    if isinstance(value, str) and value.strip():
        return [x for x in re.split(r"[,\s]+", value) if x]
    return []


def clean_command(value):
    """Normalise whatever the model put in "command" into one line of bash."""
    if isinstance(value, list):
        value = " && ".join(str(v).strip() for v in value if str(v).strip())
    if not isinstance(value, str):
        return ""
    text = value.strip()
    fence = re.match(r"^```[a-zA-Z]*\s*(.*?)\s*```$", text, re.S)
    if fence:
        text = fence.group(1)
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        line = re.sub(r"^\$\s+", "", line)
        lines.append(line)
    if not lines:
        return ""
    joined = lines[0]
    for line in lines[1:]:
        joined = joined[:-1] + " " + line if joined.endswith("\\") else joined + " && " + line
    text = joined.strip()
    if len(text) >= 2 and text[0] == "`" and text[-1] == "`" and text.count("`") == 2:
        text = text[1:-1].strip()
    # find's terminator: models sometimes write "{} \ ;" (escaped space + ;).
    text = re.sub(r"(\{\})\s*\\\s+;", r"\1 \\;", text)
    # Drop a stray trailing ";" but keep find's "\;" terminator.
    while text.endswith(";") and not re.search(r"\\\s*;$", text) and not text.endswith(";;"):
        text = text[:-1].rstrip()
    return text


def parse_generation(text):
    """(command, note) from a generator reply."""
    data = parse_json_reply(text)
    if data is None:
        return clean_command(text), ""
    command = clean_command(data.get("command", ""))
    note = data.get("note") or data.get("explanation") or data.get("reason") or ""
    note = re.sub(r"\s+", " ", str(note)).strip()
    return command, note[:200]


def _problems(command, cwd, search_path=None):
    problems = []
    err = syntax_error(command)
    if err:
        problems.append(f"bash syntax error: {err}")
    missing = missing_commands(command, cwd, search_path=search_path)
    if missing:
        problems.append("these programs are not installed on this machine: " + ", ".join(missing))
    return problems


def _ground(text, plan, cfg, man, sug, search_path=None):
    cmds = [c.strip() for c in _as_list(plan.get("commands")) if isinstance(c, str)]
    cmds = [c for c in cmds if _NAME_RE.match(c)][:3]
    keywords = [k.strip() for k in _as_list(plan.get("keywords"))
                if isinstance(k, str) and k.strip()][:4]
    sug.keywords = keywords
    candidates = [c for c in cmds if command_exists(c, search_path=search_path)]
    # Planner noise such as "gz" (from "tar.gz") is not worth reporting as missing.
    lowered = text.lower()
    sug.not_installed = [c for c in cmds if c not in candidates
                         and len(c) > 2 and c.lower() not in lowered]
    extra = []
    # apropos only when the planner's own guesses are thin: extra man excerpts for
    # loosely related programs distract a small model more than they help.
    if keywords and len(candidates) < 2 and cfg.max_excerpts > len(candidates):
        extra = man.apropos(keywords, exclude=set(cmds), limit=2)
    names = candidates[:cfg.max_excerpts]
    for name, _ in extra:
        if len(names) < cfg.max_excerpts and name not in names:
            names.append(name)
    rank_words = keywords + names
    if names:
        with ThreadPoolExecutor(max_workers=min(4, len(names))) as pool:
            excerpts = list(pool.map(lambda n: man.excerpt(n, rank_words, cfg.excerpt_chars), names))
    else:
        excerpts = []
    parts = []
    total = 0
    for name, excerpt in zip(names, excerpts):
        block = excerpt or f"## {name} (installed; no manual page)"
        if total + len(block) > cfg.context_chars:
            room = cfg.context_chars - total
            if room < 200:
                break
            block = block[:room].rsplit("\n", 1)[0]
        parts.append(block)
        total += len(block) + 2
        sug.candidates.append(name)
    if sug.not_installed:
        parts.append("Not installed on this machine (prefer an installed alternative): "
                     + ", ".join(sug.not_installed))
    reference = "\n\n".join(parts)
    sug.reference_chars = len(reference)
    return reference


SHELLS = ("bash", "powershell")


def suggest(text, cfg, client, cwd=None, man=None, search_path=None, shell="bash", ps_exe=None):
    """Turn a natural-language request into a Suggestion. Raises ModelError.
    search_path: PATH of the requesting shell (default: this process's PATH).
    shell="powershell" (0.7.0, Windows): a PowerShell command line instead (nlsh/pwsh.py);
    ps_exe is the PowerShell executable of the requesting shell."""
    if shell == "powershell":
        from .pwsh import suggest_powershell
        return suggest_powershell(text, cfg, client, cwd=cwd, ps_exe=ps_exe, search_path=search_path)
    sug = Suggestion()
    started = time.monotonic()
    cwd = cwd or os.getcwd()
    man = man or ManIndex(cfg.resolved_cache_dir(), search_path=search_path)
    reference = ""
    if cfg.pipeline == "two-call":
        t = time.monotonic()
        plan_reply = client.chat(prompts.plan_messages(text), max_tokens=120)
        sug.calls += 1
        sug.timings["plan"] = time.monotonic() - t
        t = time.monotonic()
        reference = _ground(text, parse_json_reply(plan_reply.text) or {}, cfg, man, sug, search_path)
        sug.timings["man"] = time.monotonic() - t

    t = time.monotonic()
    messages = prompts.gen_messages(text, reference)
    reply = client.chat(messages)
    sug.calls += 1
    sug.timings["generate"] = time.monotonic() - t
    command, note = parse_generation(reply.text)
    sug.first_command = command

    if command:
        problems = _problems(command, cwd, search_path)
        if problems:
            t = time.monotonic()
            reply2 = client.chat(prompts.retry_messages(messages, reply.text, problems))
            sug.calls += 1
            sug.retried = True
            sug.timings["retry"] = time.monotonic() - t
            command2, note2 = parse_generation(reply2.text)
            if command2:
                command, note = command2, note2 or note

    sug.command = command
    sug.note = note
    if command:
        sug.missing = missing_commands(command, cwd, search_path=search_path)
        sug.warnings = classify(command)
        for name in sug.missing:
            sug.warnings.append(("caution", _("'{name}' is not installed on this system (or not on PATH).",
                                              name=name)))
        err = syntax_error(command)
        if err:
            sug.warnings.append(("caution", _("The command has a syntax error: {error}", error=err)))
    sug.timings["total"] = time.monotonic() - started
    return sug
