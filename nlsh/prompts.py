"""Prompt texts. Instructions are in English (small models follow them better);
the request may be in any language, and the model writes the sentences it shows
the user ("note", explanations) in the UI language ({LANG}, nlsh/i18n.py). For
Turkish the text is exactly the prompt that was evaluated.

The system prompt and few-shot turns come first and never change, so servers
that reuse the KV cache of a common prefix (Ollama, llama-server) only have to
process the per-request part.
"""

import json

from .i18n import N_, _, language_name

PLAN_SYSTEM = """\
You are step 1 of a tool that turns a user's request into a bash command on Ubuntu Linux.
The request may be in Turkish or English. Do NOT write the command itself.
Return JSON only, exactly in this form:
{"commands": ["program1", "program2"], "keywords": ["english keyword", "english keyword"]}
- "commands": up to 3 names of Linux programs most likely needed (for example find, du, sort, grep, tar, ss, apt), best first.
- "keywords": up to 4 short English keywords for the options or task (for example "modification time", "human readable", "listening ports").
- If the request is not a task for a shell command, return {"commands": [], "keywords": []}."""

PLAN_EXAMPLES = [
    ("masaüstündeki resim dosyalarını say",
     {"commands": ["find", "wc"], "keywords": ["file name pattern", "count lines"]}),
]

GEN_SYSTEM = """\
You turn a user's request into ONE bash command line for Ubuntu Linux.
The request may be in Turkish or English. Keep file names, paths and quoted words exactly as the user wrote them.
Return JSON only: {"command": "<one line of bash>", "note": "<very short {LANG} explanation>"}
Rules:
- "command" is a single line of bash: no markdown, no comments, no explanations.
- Use only programs installed on this machine. Prefer the programs and options shown in the reference; do not invent options.
- If the best program is not installed, use an installed alternative; if there is none, still give the right command.
- Prefer simple, standard commands. Never delete or overwrite more than the user asked for.
- Use sudo only when root is really needed (installing or removing packages, managing system services).
- Work in the current directory (use relative paths) unless the user names another place.
- "note": at most 10 {LANG} words saying what the command does.
- If the request is not something a shell command can do, return {"command": "", "note": "<one short {LANG} sentence why>"}."""

GEN_EXAMPLES = [
    ("Request: saat kaç",
     {"command": "date +%H:%M", "note": N_("Shows the current time.")}),
    # A file name that is the same in every language: with "notlar.txt" here the model
    # turned "notes.txt" in English requests into "notlar.txt" (0.4.0 eval).
    ("Request: app.py dosyasında TODO geçen satırları numaralarıyla göster",
     {"command": "grep -n 'TODO' app.py", "note":N_("Shows the lines containing TODO with their line numbers.")}),
    ("Request: bana bir şiir yaz",
     {"command": "", "note": N_("This is not a job for a shell command.")}),
]

RETRY_TEMPLATE = """\
That command cannot be used: {problems}.
Return a corrected JSON answer that uses only programs installed on this machine \
(or {{"command": "", "note": "..."}} if it is impossible)."""

EXPLAIN_SYSTEM = """\
A command returned a non-zero exit status in the user's bash shell on Ubuntu Linux. Explain briefly, IN {LANG_UPPER}, what the status means and what to try.
Return JSON only: {"cause": "<one short {LANG} sentence>", "fix": "<one short {LANG} sentence>", "command": "<a corrected bash command to try, or empty>"}
- Base the explanation on the error output and the note. Do not invent errors that are not shown.
- A non-zero status is not always a failure: searching and comparing programs (grep, lsof, pgrep, diff, test) return 1 when they find nothing or the answer is "no". Then say what was not found.
- Say that a program is not installed only when the exit status is 127 or the output says "command not found".
- If there is no output, reason from the command, the exit status and the note (126: not executable, 127: command not found, 130: interrupted with Ctrl-C, above 128: stopped by a signal).
- "command" must be one line of bash that is likely to work, or "" if there is no sensible command."""


def _lang(text):
    name = language_name()
    return text.replace("{LANG_UPPER}", name.upper()).replace("{LANG}", name)


def _turns(examples):
    msgs = []
    for user, reply in examples:
        if "note" in reply:
            reply = dict(reply, note=_(reply["note"]))
        msgs.append({"role": "user", "content": user})
        msgs.append({"role": "assistant", "content": json.dumps(reply, ensure_ascii=False)})
    return msgs


def plan_messages(request):
    return ([{"role": "system", "content": PLAN_SYSTEM}] + _turns(PLAN_EXAMPLES)
            + [{"role": "user", "content": request}])


def gen_messages(request, reference=""):
    parts = []
    if reference:
        parts.append("Reference from this machine's manual pages:\n" + reference)
    parts.append(f"Request: {request}")
    return ([{"role": "system", "content": _lang(GEN_SYSTEM)}] + _turns(GEN_EXAMPLES)
            + [{"role": "user", "content": "\n\n".join(parts)}])


def retry_messages(previous_messages, previous_reply, problems):
    return previous_messages + [
        {"role": "assistant", "content": previous_reply},
        {"role": "user", "content": RETRY_TEMPLATE.format(problems="; ".join(problems))},
    ]


def explain_messages(command, status, output, reference="", note=""):
    parts = [f"Command: {command}", f"Exit status: {status}"]
    if note:
        parts.append(f"Note: {note}")
    if output and output.strip():
        parts.append("Output (last part):\n" + output.strip())
    else:
        parts.append("Output: (not available)")
    if reference:
        parts.append("Reference from this machine's manual page:\n" + reference)
    return [{"role": "system", "content": _lang(EXPLAIN_SYSTEM)},
            {"role": "user", "content": "\n\n".join(parts)}]


# --- PowerShell (0.7.0) ------------------------------------------------------------------
# The same pipeline for a PowerShell prompt on Windows (nlsh/pwsh.py). {SHELL} is the real
# PowerShell, e.g. "Windows PowerShell 5.1 on Windows 11"; {SHELL_NOTE} what that version
# lacks. Both are fixed for one PowerShell, so the cached prompt prefix stays the same.

PS_HOST_DEFAULT = "Windows PowerShell 5.1 on Windows 11"
PS_NOTE_DESKTOP = ("Windows PowerShell 5.1 has no && or || (use ; or if ($?) { ... }), no ternary ?: "
                   "and no ForEach-Object -Parallel; give Invoke-WebRequest -UseBasicParsing.")
PS_NOTE_CORE = "PowerShell 7 also understands && and ||, but prefer ; when it is enough."

PS_PLAN_SYSTEM = """\
You are step 1 of a tool that turns a user's request into a PowerShell command on Windows.
The request may be in Turkish or English. Do NOT write the command itself.
Return JSON only, exactly in this form:
{"commands": ["Cmdlet-Name", "Cmdlet-Name"], "keywords": ["english keyword", "english keyword"]}
- "commands": up to 3 full names of the PowerShell cmdlets (for example Get-ChildItem, Sort-Object, Select-String, Get-NetTCPConnection) or Windows programs (for example ipconfig, robocopy) most likely needed, best first. No aliases and no Unix tools.
- "keywords": up to 4 short English keywords for the parameters, properties or task (for example "recurse", "file size", "listening port").
- If the request is not a task for a shell command, return {"commands": [], "keywords": []}."""

PS_PLAN_EXAMPLES = [
    ("masaüstündeki resim dosyalarını say",
     {"commands": ["Get-ChildItem", "Measure-Object"], "keywords": ["file extension filter", "count"]}),
]

PS_GEN_SYSTEM = """\
You turn a user's request into ONE PowerShell command line for {SHELL}.
The request may be in Turkish or English. Keep file names, paths and quoted words exactly as the user wrote them.
Return JSON only: {"command": "<one line of PowerShell>", "note": "<very short {LANG} explanation>"}
Rules:
- "command" is a single line of PowerShell: no markdown, no comments, no explanations. Join steps with a pipeline | or with ;.
- Write PowerShell, not bash or cmd: no Unix tools or options (grep, ls -la, head, tail, cat -n, wc, awk, sed, rm -rf, sudo, find . -name). Use cmdlets: Select-String (not grep), Select-Object -First / -Last (not head / tail), Measure-Object (not wc), Where-Object, Sort-Object.
- Work with objects: filter with a cmdlet's own parameters (see the reference) before Where-Object; read JSON, CSV and XML with ConvertFrom-Json, Import-Csv and [xml]; environment variables are $env:NAME.
- Use full cmdlet and parameter names, not aliases or abbreviations (Get-ChildItem, not ls, dir or gci; Where-Object, not ? or where; -Descending, not -desc).
- Use only cmdlets, functions and programs that exist on this machine. Prefer the commands, parameters and properties shown in the reference; do not invent parameters or properties.
- {SHELL_NOTE}
- Work in the current directory with relative paths (.\\notes.txt) unless the user names another place: a file or folder named without a path is here. Use Windows paths ($env:USERPROFILE\\Desktop, C:\\...).
- Never delete or overwrite more than the user asked for. Use -Force only when it is really needed, and -Recurse only for folders.
- Do not start an administrator process (Start-Process -Verb RunAs, sudo) unless the user asks for it.
- "note": at most 10 {LANG} words saying what the command does.
- PowerShell can do almost every task on files, text, processes, services, the network, disks, the registry and Windows settings: always give the best command for such a task. Return {"command": "", "note": "<one short {LANG} sentence why>"} only when the request is not a computer task at all (chat, a joke, an opinion, a poem)."""

PS_GEN_EXAMPLES = [
    ("Request: saat kaç",
     {"command": "Get-Date -Format 'HH:mm'", "note": N_("Shows the current time.")}),
    # A file name that is the same in every language (see GEN_EXAMPLES).
    ("Request: app.py dosyasında TODO geçen satırları numaralarıyla göster",
     {"command": "Select-String -Path .\\app.py -Pattern 'TODO'",
      "note": N_("Shows the lines containing TODO with their line numbers.")}),
    ("Request: bana bir şiir yaz",
     {"command": "", "note": N_("This is not a job for a shell command.")}),
]

PS_RETRY_TEMPLATE = """\
That command cannot be used: {problems}.
Return a corrected JSON answer with one line of PowerShell that uses only cmdlets, parameters and programs \
that exist on this machine (or {{"command": "", "note": "..."}} if it is impossible)."""

PS_EXPLAIN_SYSTEM = """\
A command failed in the user's PowerShell ({SHELL}). Explain briefly, IN {LANG_UPPER}, what went wrong and what to try.
Return JSON only: {"cause": "<one short {LANG} sentence>", "fix": "<one short {LANG} sentence>", "command": "<a corrected PowerShell command to try, or empty>"}
- "Status: error" means PowerShell reported an error (the output is the error record); a number is the exit code of a program.
- Base the explanation on the error output and the note. Do not invent errors that are not shown.
- A non-zero exit code is not always a failure: findstr, find, fc and where.exe return 1 when they find nothing or the files differ, and robocopy returns 1 to 7 after a successful copy. Then say what was or was not found.
- Say that a command is not installed only when the output says it is not recognized as the name of a cmdlet, function, script file, or operable program (CommandNotFoundException), or the exit code is 9009.
- "command" must be one line of PowerShell (not bash or cmd) that is likely to work, or "" if there is no sensible command."""


def _ps_host(text, host, edition=""):
    note = PS_NOTE_CORE if edition == "Core" else PS_NOTE_DESKTOP
    return text.replace("{SHELL_NOTE}", note).replace("{SHELL}", host or PS_HOST_DEFAULT)


def ps_plan_messages(request):
    return ([{"role": "system", "content": PS_PLAN_SYSTEM}] + _turns(PS_PLAN_EXAMPLES)
            + [{"role": "user", "content": request}])


def ps_gen_messages(request, reference="", host=PS_HOST_DEFAULT, edition="Desktop"):
    parts = []
    if reference:
        parts.append("Reference from this machine's PowerShell (Get-Command):\n" + reference)
    parts.append(f"Request: {request}")
    return ([{"role": "system", "content": _lang(_ps_host(PS_GEN_SYSTEM, host, edition))}] + _turns(PS_GEN_EXAMPLES)
            + [{"role": "user", "content": "\n\n".join(parts)}])


def ps_retry_messages(previous_messages, previous_reply, problems, reference=""):
    """reference: Get-Command excerpts of what the problems suggest instead (Test-Connection ...)."""
    content = PS_RETRY_TEMPLATE.format(problems="; ".join(problems))
    if reference:
        content += "\n\nReference from this machine's PowerShell (Get-Command):\n" + reference
    return previous_messages + [
        {"role": "assistant", "content": previous_reply},
        {"role": "user", "content": content},
    ]


def ps_explain_messages(command, status, output, reference="", note="", host=PS_HOST_DEFAULT):
    if str(status).strip().lower() in ("error", ""):
        parts = [f"Command: {command}", "Status: error (a PowerShell error record, no exit code)"]
    else:
        parts = [f"Command: {command}", f"Exit code: {status}"]
    if note:
        parts.append(f"Note: {note}")
    if output and output.strip():
        parts.append("Output (last part):\n" + output.strip())
    else:
        parts.append("Output: (not available)")
    if reference:
        parts.append("Reference from this machine's PowerShell (Get-Command):\n" + reference)
    return [{"role": "system", "content": _lang(_ps_host(PS_EXPLAIN_SYSTEM, host))},
            {"role": "user", "content": "\n\n".join(parts)}]
