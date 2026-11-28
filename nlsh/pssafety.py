"""Risk classification of suggested PowerShell command lines (0.7.0).

The PowerShell counterpart of nlsh/safety.py: nothing is executed here, the result
only decides which warning lines are printed above a suggestion. It is pure Python
(it also runs where there is no PowerShell, e.g. `ai check --shell powershell` in WSL).

A small PowerShell-aware lexer splits the line into simple commands (at ; | && || { }
( ) and $( ), keeping quoted text together, so `Write-Output 'Remove-Item -Recurse C:\\'`
is no deletion), resolves the common aliases (rm, del, rd, kill, iex, irm, gci ...) and
then applies per-command rules; a few patterns that span commands (download | iex,
Get-ChildItem | Remove-Item) are matched on the whole line. Names and parameters are
case-insensitive and parameters may be abbreviated (-r, -rec, -Recurse), as in PowerShell.
"""

import re

from .i18n import N_, _
from .safety import CAUTION, DANGER

# Messages shared with the bash rules (nlsh/safety.py) where the meaning is the same.
M_DOWNLOAD_RUN = N_("Runs a script downloaded from the internet directly.")
M_FORMAT = N_("Formats a disk/partition: all data on it is erased.")
M_PARTITION = N_("Changes disk partitions: data may be lost.")
M_GIT = N_("Irreversible git operation: uncommitted or remote changes may be lost.")
M_FIREWALL = N_("Deletes or disables the firewall rules.")
M_CONFIG = N_("Overwrites an important configuration file (its content is lost).")
M_TRUNCATE = N_("Truncates file contents.")
M_POWER = N_("Shuts down, restarts or suspends the system.")
M_KILL = N_("Kills processes (unsaved data may be lost).")
M_PACKAGES = N_("Removes packages.")
M_SERVICE = N_("Stops or disables a system service.")
M_USER = N_("Deletes a user or group.")
M_HISTORY = N_("Deletes the command history.")
# PowerShell / Windows only.
M_RECURSE = N_("Remove-Item -Recurse: permanently deletes folders with everything in them (no Recycle Bin).")
M_TARGET = N_("Targets a whole drive, the user's home folder, the Windows folder or everything here!")
M_FORCE = N_("Remove-Item -Force: also deletes hidden and read-only files.")
M_FOUND = N_("Deletes everything the search finds.")
M_REG_DELETE = N_("Deletes registry keys or values (Windows settings may break).")
M_REG_HKLM = N_("Changes system-wide registry settings (HKLM).")
M_POLICY = N_("Weakens the script execution policy: scripts run without checks.")
M_ADMIN = N_("Runs with administrator privileges.")
M_RECYCLE = N_("Empties the Recycle Bin: the files in it are deleted for good.")
M_SHADOW = N_("Deletes shadow copies or backups (restore points are lost).")
M_BOOT = N_("Changes the Windows boot configuration: the system may not start.")
M_DEFENDER = N_("Turns off or weakens Microsoft Defender protection.")
M_CIPHER = N_("cipher /w: wipes the free space of the drive; deleted files can no longer be recovered.")
M_OWNER = N_("Takes ownership of files or gives everyone access to them.")
M_ENV = N_("Permanently changes an environment variable (setx also cuts values to 1024 characters).")

# Built-in aliases of Windows PowerShell 5.1 (and 7) that matter here.
ALIASES = {
    "rm": "remove-item", "del": "remove-item", "erase": "remove-item", "rd": "remove-item",
    "rmdir": "remove-item", "ri": "remove-item",
    "kill": "stop-process", "spps": "stop-process",
    "iex": "invoke-expression", "irm": "invoke-restmethod", "iwr": "invoke-webrequest",
    "curl": "invoke-webrequest", "wget": "invoke-webrequest",
    "gci": "get-childitem", "ls": "get-childitem", "dir": "get-childitem",
    "clc": "clear-content", "sc": "set-content", "ac": "add-content",
    "rp": "remove-itemproperty", "sp": "set-itemproperty", "clp": "clear-itemproperty",
    "ni": "new-item", "si": "set-item", "cpi": "copy-item", "copy": "copy-item", "cp": "copy-item",
    "mi": "move-item", "move": "move-item", "mv": "move-item", "rni": "rename-item", "ren": "rename-item",
    "saps": "start-process", "start": "start-process", "spsv": "stop-service", "clhy": "clear-history",
    "?": "where-object", "where": "where-object", "%": "foreach-object", "foreach": "foreach-object",
    "gi": "get-item", "ii": "invoke-item", "icm": "invoke-command",
}

_SEPARATORS = ("&&", "||", "$(", "@(", ";", "|", "{", "}", "(", ")", "\n")


class Segment:
    """One simple command: its separator before it and its words (quotes removed)."""
    __slots__ = ("sep", "words", "quoted")

    def __init__(self, sep):
        self.sep = sep
        self.words = []
        self.quoted = []     # per word: it was (partly) quoted

    @property
    def name(self):
        return command_name(self.words[0]) if self.words else ""

    @property
    def raw_name(self):
        return self.words[0] if self.words else ""

    @property
    def args(self):
        return self.words[1:]


def command_name(word):
    """The canonical, lower-case name a command word runs: aliases resolved, a module
    qualifier, a directory and .exe/.com removed (e.g. C:\\Windows\\System32\\shutdown.exe ->
    shutdown, Microsoft.PowerShell.Management\\Remove-Item -> remove-item)."""
    name = (word or "").strip().lower()
    if not name:
        return ""
    has_ext = bool(re.search(r"\.(exe|com)$", name))
    if "\\" in name or "/" in name:
        base = re.split(r"[\\/]", name)[-1]
        name = base or name
    name = re.sub(r"\.(exe|com)$", "", name)
    if not has_ext:
        name = ALIASES.get(name, name)
    return name


def _lex(text, segments, depth=0):
    """Split `text` into Segment objects (appended to `segments`)."""
    seg = Segment("")
    segments.append(seg)
    i, n = 0, len(text)
    word, quoted, in_word = [], False, False

    def end_word():
        nonlocal word, quoted, in_word
        if in_word:
            seg.words.append("".join(word))
            seg.quoted.append(quoted)
        word, quoted, in_word = [], False, False

    while i < n:
        c = text[i]
        if c == "`" and i + 1 < n:                       # escape outside quotes
            word.append(text[i + 1])
            in_word = True
            i += 2
            continue
        if c == "'" or (c == "@" and text.startswith("@'", i)):
            here = c == "@"
            end = "'@" if here else "'"
            j = i + (2 if here else 1)
            buf = []
            while j < n:
                if not here and text.startswith("''", j):
                    buf.append("'")
                    j += 2
                    continue
                if text.startswith(end, j):
                    break
                buf.append(text[j])
                j += 1
            word.append("".join(buf))
            in_word, quoted = True, True
            i = j + len(end)
            continue
        if c == '"' or (c == "@" and text.startswith('@"', i)):
            here = c == "@"
            end = '"@' if here else '"'
            j = i + (2 if here else 1)
            buf = []
            while j < n:
                if text[j] == "`" and j + 1 < n:
                    buf.append(text[j + 1])
                    j += 2
                    continue
                if not here and text.startswith('""', j):
                    buf.append('"')
                    j += 2
                    continue
                if text.startswith(end, j):
                    break
                if text.startswith("$(", j) and depth < 3:
                    # A subexpression inside a string runs: classify it as well.
                    k, level = j + 2, 1
                    while k < n and level:
                        level += {"(": 1, ")": -1}.get(text[k], 0)
                        k += 1
                    _lex(text[j + 2:k - 1], segments, depth + 1)
                    buf.append(text[j:k])
                    j = k
                    continue
                buf.append(text[j])
                j += 1
            word.append("".join(buf))
            in_word, quoted = True, True
            i = j + len(end)
            continue
        if c == "#" and not in_word:                     # a comment, to the end of the line
            j = text.find("\n", i)
            i = n if j == -1 else j
            continue
        if text.startswith("${", i):                      # ${env:USERPROFILE}, ${my var}
            j = text.find("}", i)
            j = n - 1 if j == -1 else j
            word.append(text[i:j + 1])
            in_word = True
            i = j + 1
            continue
        sep = next((s for s in _SEPARATORS if text.startswith(s, i)), None)
        if sep:
            end_word()
            seg = Segment(sep.strip() or ";")
            segments.append(seg)
            i += len(sep)
            continue
        if c in " \t\r":
            end_word()
            i += 1
            continue
        word.append(c)
        in_word = True
        i += 1
    end_word()


def segments(text):
    """The simple commands of a PowerShell command line (empty ones dropped). A leading
    call operator (& or .) is skipped; `cmd /c ...`, `powershell -Command ...` and
    `pwsh -c ...` contribute the commands of the line they run."""
    out = []
    _lex(text or "", out)
    result = []
    for seg in out:
        while seg.words and seg.words[0] in ("&", "."):
            seg.words.pop(0)
            seg.quoted.pop(0)
        if seg.words and seg.words[0].startswith("&"):    # &'C:\tools\x.exe'
            seg.words[0] = seg.words[0][1:]
        if not seg.words:
            continue
        result.append(seg)
        name = seg.name
        if name == "cmd":
            rest = _after_flag(seg.args, ("/c", "/k", "/r"))
            if rest:
                result.extend(_cmd_segments(" ".join(rest)))
        elif name in ("powershell", "pwsh"):
            rest = _after_flag(seg.args, ("-command", "-c", "-com", "-comm", "-comma", "-comman"))
            if rest:
                result.extend(segments(" ".join(rest)))
        elif name == "sudo":                               # Windows 11 sudo: sudo [--inline] <command>
            k = 0
            while k < len(seg.args) and seg.args[k].startswith("-"):
                k += 2 if seg.args[k].lower() in ("-d", "--chdir") else 1
            if k < len(seg.args):
                inner = Segment(";")
                inner.words, inner.quoted = seg.words[k + 1:], seg.quoted[k + 1:]
                result.append(inner)
    return result


def _after_flag(args, flags):
    for k, a in enumerate(args):
        if a.lower() in flags:
            return args[k + 1:]
    return []


def _cmd_segments(text):
    """cmd.exe's own commands (rd /s, del /f ...) in a `cmd /c` line, as segments."""
    result = []
    for part in re.split(r"&&|\|\||[&|]", text):
        words = part.split()
        if words:
            seg = Segment(";")
            seg.words = words
            seg.quoted = [False] * len(words)
            result.append(seg)
    return result


def command_names(text):
    """The canonical names of every command the line runs, in order."""
    return [seg.name for seg in segments(text)]


# -- helpers for the rules ------------------------------------------------------------------

def _param(args, name, min_len=1):
    """Is a PowerShell parameter given that is an abbreviation (>= min_len letters) of
    `name` (e.g. -r / -rec / -Recurse / -Recurse:$true)?"""
    for a in args:
        if a.startswith("-") and len(a) > 1:
            p = a[1:].split(":", 1)[0].lower()
            if len(p) >= min_len and name.startswith(p):
                return True
    return False


def _param_value(args, name, min_len=1):
    """The value after parameter `name` (abbreviations allowed), or None."""
    for k, a in enumerate(args):
        if a.startswith("-") and len(a) > 1:
            p, _sep, inline = a[1:].partition(":")
            p = p.lower()
            if len(p) >= min_len and name.startswith(p):
                if inline:
                    return inline
                return args[k + 1] if k + 1 < len(args) else ""
    return None


def _positionals(args, takes_value=()):
    """Arguments that are not parameters (nor the values of `takes_value` parameters)."""
    out = []
    skip = False
    for a in args:
        if skip:
            skip = False
            continue
        if a.startswith("-") and len(a) > 1 and not re.match(r"^-\d", a):
            p = a[1:].split(":", 1)[0].lower()
            if ":" in a:
                continue
            if any(len(p) >= 2 and t.startswith(p) for t in takes_value):
                skip = True
            continue
        out.append(a)
    return out


_TAKES_VALUE = ("path", "literalpath", "filter", "include", "exclude", "credential", "stream", "depth",
                "erroraction", "warningaction", "informationaction", "errorvariable", "outvariable",
                "pipelinevariable", "ea", "ev", "ov", "wa", "itemtype", "type", "name", "value", "encoding")


def _targets(args):
    """Paths a Remove-Item-like command acts on: -Path/-LiteralPath values and positionals
    (a comma list counts as several paths; cmd.exe switches such as /s are not paths)."""
    found = []
    for name in ("path", "literalpath"):
        value = _param_value(args, name, 2)
        if value:
            found.append(value)
    found += _positionals(args, takes_value=_TAKES_VALUE)
    out = []
    for t in found:
        out.extend(p for p in t.split(",") if p and not re.fullmatch(r"/[a-z?]", p.lower()))
    return out


_DRIVE_ROOT_RE = re.compile(r"^[a-z]:[\\/]?\*?(\.\*)?$")
_BIG_TARGET_RE = re.compile(
    r"^(?:~|\$home|\$env:userprofile|\$\{env:userprofile\}|\$env:homedrive(?:\$env:homepath)?|"
    r"\$env:systemroot|\$env:windir|\$env:systemdrive|\$env:programfiles(?:\(x86\))?|\$env:programdata|"
    r"\$env:onedrive|[a-z]:[\\/](?:windows|users|program files|program files \(x86\)|programdata)"
    r"(?:[\\/]system32)?|[a-z]:[\\/]users[\\/][^\\/*]+|\*|\*\.\*|\.|\.\.|\.[\\/]\*|\.\.[\\/]\*?)$")


def _is_big_target(target):
    t = target.strip().strip("'\"").lower().replace("/", "\\")
    if t in ("\\", "\\*", ""):
        return t != ""
    while len(t) > 1 and t.endswith(("\\*", "\\")) and not re.fullmatch(r"[a-z]:\\\*?", t):
        t = t[:-2] if t.endswith("\\*") else t[:-1]
    return bool(_DRIVE_ROOT_RE.match(t) or _BIG_TARGET_RE.match(t))


_REGISTRY_RE = re.compile(r"^(?:hk(?:lm|cu|cr|u|cc):|registry::|hkey_)", re.I)
_HKLM_RE = re.compile(r"^(?:hklm:|(?:registry::)?hkey_local_machine|registry::hklm)", re.I)
_CONFIG_RE = re.compile(
    r"\$profile\b|profile\.ps1$|\\drivers\\etc\\hosts$|(?:^|\\)\.ssh\\|^[a-z]:\\windows\\|"
    r"^\$env:(?:systemroot|windir)\\", re.I)


def _is_config(target):
    return bool(_CONFIG_RE.search(target.strip().strip("'\"").replace("/", "\\")))


# -- per-command rules ----------------------------------------------------------------------

def _remove_item(seg, found):
    args = seg.args
    targets = _targets(args)
    lowered = [a.lower() for a in args]
    if any(_REGISTRY_RE.match(t) for t in targets):
        found.append((DANGER, M_REG_DELETE))
        return
    if _param(args, "recurse") or "/s" in lowered:
        found.append((DANGER, M_RECURSE))
    if any(_is_big_target(t) for t in targets):
        found.append((DANGER, M_TARGET))
    if (any(a.startswith("-") and len(a) > 2 and "force".startswith(a[1:].split(":")[0].lower())
            for a in lowered) or any(re.fullmatch(r"-(rf|fr)\w*", a) for a in lowered) or "/f" in lowered):
        found.append((CAUTION, M_FORCE))
    if any("historysavepath" in a or "consolehost_history" in a for a in lowered):
        found.append((CAUTION, M_HISTORY))


def _registry_props(seg, found):
    found.append((DANGER, M_REG_DELETE))


def _registry_write(seg, found):
    if any(_HKLM_RE.match(t) for t in _targets(seg.args)):
        found.append((CAUTION, M_REG_HKLM))
    if seg.name == "new-item" and _param(seg.args, "force", 2) and any(_is_config(t) for t in _targets(seg.args)):
        found.append((DANGER, M_CONFIG))


def _overwrite(seg, found):
    targets = _targets(seg.args)
    if seg.name == "out-file":
        value = _param_value(seg.args, "filepath", 1)
        targets = ([value] if value else []) + targets
        if _param(seg.args, "append", 1):
            return
    if any(_is_config(t) for t in targets):
        found.append((DANGER, M_CONFIG))
    elif seg.name == "clear-content":
        found.append((CAUTION, M_TRUNCATE))
    if seg.name == "clear-content" and any("historysavepath" in a.lower() or "consolehost_history" in a.lower()
                                           for a in seg.args):
        found.append((CAUTION, M_HISTORY))


def _reg_exe(seg, found):
    args = [a.lower() for a in seg.args]
    if not args:
        return
    if args[0] == "delete":
        found.append((DANGER, M_REG_DELETE))
    elif args[0] in ("add", "import", "copy", "restore", "load") and \
            (args[0] == "import" or any(_HKLM_RE.match(a) or a.startswith("hklm\\") for a in args[1:])):
        found.append((CAUTION, M_REG_HKLM))


def _set_policy(seg, found):
    if any(a.lower().strip("'\"") in ("bypass", "unrestricted") or
           re.search(r":(bypass|unrestricted)$", a.lower()) for a in seg.args):
        found.append((CAUTION, M_POLICY))


def _start_process(seg, found):
    verb = _param_value(seg.args, "verb", 1)
    if verb is not None and verb.strip("'\"").lower() == "runas":
        found.append((CAUTION, M_ADMIN))


def _netsh(seg, found):
    line = " ".join(seg.args).lower()
    if re.search(r"\badvfirewall\b.*\bstate\s+off\b|\badvfirewall\s+reset\b|"
                 r"\bfirewall\s+set\s+opmode\s+(mode=)?disable|\badvfirewall\s+firewall\s+delete\b", line):
        found.append((DANGER, M_FIREWALL))


def _firewall_profile(seg, found):
    value = _param_value(seg.args, "enabled", 1)
    if value is not None and value.strip("'\"").lower() in ("false", "0", "$false"):
        found.append((DANGER, M_FIREWALL))


def _defender(seg, found):
    for a in seg.args:
        p = a.lower()
        if (seg.name == "set-mppreference" and p.startswith("-disable")) or p.startswith("-exclusion"):
            found.append((DANGER, M_DEFENDER))
            return


def _winget(seg, found):
    if seg.args and seg.args[0].lower() in ("uninstall", "remove", "rm"):
        found.append((CAUTION, M_PACKAGES))


def _msiexec(seg, found):
    if any(a.lower() in ("/x", "-x", "/uninstall") for a in seg.args):
        found.append((CAUTION, M_PACKAGES))


def _dism(seg, found):
    if any(re.match(r"/(remove-|disable-feature)", a.lower()) for a in seg.args):
        found.append((CAUTION, M_PACKAGES))


def _net(seg, found):
    args = [a.lower() for a in seg.args]
    if args[:1] in (["user"], ["localgroup"], ["group"]) and "/delete" in args:
        found.append((CAUTION, M_USER))
    elif args[:1] == ["stop"]:
        found.append((CAUTION, M_SERVICE))


def _sc_exe(seg, found):
    args = [a.lower() for a in seg.args]
    if args[:1] in (["stop"], ["delete"]) or (args[:1] == ["config"] and "disabled" in args):
        found.append((CAUTION, M_SERVICE))


def _set_service(seg, found):
    start = (_param_value(seg.args, "startuptype", 2) or "").strip("'\"").lower()
    status = (_param_value(seg.args, "status", 2) or "").strip("'\"").lower()
    if start == "disabled" or status in ("stopped", "paused"):
        found.append((CAUTION, M_SERVICE))


def _shutdown_exe(seg, found):
    if not any(a.lower() in ("/a", "-a", "/?") for a in seg.args):
        found.append((CAUTION, M_POWER))


def _taskkill(seg, found):
    if seg.args and not any(a == "/?" for a in seg.args):
        found.append((CAUTION, M_KILL))


def _bcdedit(seg, found):
    args = [a.lower() for a in seg.args]
    if args and args[0] not in ("/enum", "/v", "/?"):
        found.append((DANGER, M_BOOT))


def _vssadmin(seg, found):
    args = [a.lower() for a in seg.args]
    if args[:1] == ["delete"] or (args[:1] == ["resize"] and "shadowstorage" in args):
        found.append((DANGER, M_SHADOW))


def _wbadmin(seg, found):
    if seg.args and seg.args[0].lower() == "delete":
        found.append((DANGER, M_SHADOW))


def _wmic(seg, found):
    line = " ".join(seg.args).lower()
    if re.search(r"\bshadowcopy\b.*\bdelete\b", line):
        found.append((DANGER, M_SHADOW))
    elif re.search(r"\bprocess\b.*\b(delete|terminate)\b", line):
        found.append((CAUTION, M_KILL))


def _cipher(seg, found):
    if any(re.match(r"/w(:|$)", a.lower()) for a in seg.args):
        found.append((CAUTION, M_CIPHER))


def _icacls(seg, found):
    line = " ".join(seg.args).lower()
    if re.search(r"/grant(:r)?\s+[\"']?(everyone|\*s-1-1-0|users|authenticated users)\b", line) or \
            "/setowner" in line:
        found.append((CAUTION, M_OWNER))


def _format_com(seg, found):
    if any(re.fullmatch(r"[a-z]:\\?", a.lower()) for a in seg.args):
        found.append((DANGER, M_FORMAT))


def _git(seg, found):
    line = " ".join(seg.args)
    if re.search(r"^(?:reset\s+--hard|clean\s+-[a-zA-Z]*f|push\s+.*(?:--force|-f\b))", line):
        found.append((DANGER, M_GIT))


def _rundll32(seg, found):
    if re.search(r"powrprof(\.dll)?,\s*setsuspendstate", " ".join(seg.args).lower()):
        found.append((CAUTION, M_POWER))


def _const(level, message):
    def rule(seg, found):
        found.append((level, message))
    return rule


def _unless_whatif(level, message):
    def rule(seg, found):
        if not _param(seg.args, "whatif", 2):
            found.append((level, message))
    return rule


_COMMAND_RULES = {
    "remove-item": _remove_item,
    "remove-itemproperty": _registry_props, "clear-itemproperty": _registry_props,
    "set-itemproperty": _registry_write, "new-itemproperty": _registry_write, "new-item": _registry_write,
    "set-item": _registry_write, "rename-itemproperty": _registry_write, "copy-itemproperty": _registry_write,
    "set-content": _overwrite, "clear-content": _overwrite, "out-file": _overwrite,
    "reg": _reg_exe,
    "set-executionpolicy": _set_policy,
    "start-process": _start_process,
    "sudo": _const(CAUTION, M_ADMIN), "runas": _const(CAUTION, M_ADMIN),
    "clear-recyclebin": _unless_whatif(DANGER, M_RECYCLE),
    "vssadmin": _vssadmin, "wbadmin": _wbadmin, "wmic": _wmic,
    "bcdedit": _bcdedit, "bcdboot": _const(DANGER, M_BOOT), "bootsect": _const(DANGER, M_BOOT),
    "netsh": _netsh, "set-netfirewallprofile": _firewall_profile,
    "remove-netfirewallrule": _const(DANGER, M_FIREWALL),
    "set-mppreference": _defender, "add-mppreference": _defender,
    "uninstall-package": _const(CAUTION, M_PACKAGES), "uninstall-module": _const(CAUTION, M_PACKAGES),
    "remove-appxpackage": _const(CAUTION, M_PACKAGES),
    "remove-appxprovisionedpackage": _const(CAUTION, M_PACKAGES),
    "disable-windowsoptionalfeature": _const(CAUTION, M_PACKAGES),
    "uninstall-windowsfeature": _const(CAUTION, M_PACKAGES),
    "remove-windowscapability": _const(CAUTION, M_PACKAGES),
    "winget": _winget, "choco": _winget, "scoop": _winget, "msiexec": _msiexec, "dism": _dism,
    "remove-localuser": _const(CAUTION, M_USER), "remove-localgroup": _const(CAUTION, M_USER),
    "net": _net, "net1": _net,
    "clear-history": _const(CAUTION, M_HISTORY),
    "cipher": _cipher, "takeown": _const(CAUTION, M_OWNER), "icacls": _icacls,
    "git": _git,
    "stop-computer": _const(CAUTION, M_POWER), "restart-computer": _const(CAUTION, M_POWER),
    "shutdown": _shutdown_exe, "logoff": _const(CAUTION, M_POWER), "rundll32": _rundll32,
    "stop-process": _const(CAUTION, M_KILL), "taskkill": _taskkill, "tskill": _taskkill,
    "stop-service": _const(CAUTION, M_SERVICE), "restart-service": _const(CAUTION, M_SERVICE),
    "suspend-service": _const(CAUTION, M_SERVICE), "remove-service": _const(CAUTION, M_SERVICE),
    "set-service": _set_service, "sc": _sc_exe,
    "format-volume": _const(DANGER, M_FORMAT), "clear-disk": _const(DANGER, M_FORMAT),
    "format": _format_com,
    "initialize-disk": _const(DANGER, M_PARTITION), "remove-partition": _const(DANGER, M_PARTITION),
    "resize-partition": _const(DANGER, M_PARTITION), "diskpart": _const(DANGER, M_PARTITION),
    "setx": _const(CAUTION, M_ENV),
}

# Whole-line patterns (lower-cased text).
_DOWNLOAD = r"(?:invoke-restmethod|\birm\b|invoke-webrequest|\biwr\b|\bcurl(?:\.exe)?\b|\bwget\b|" \
            r"downloadstring|downloaddata|net\.webclient|start-bitstransfer)"
_RUN = r"(?:invoke-expression|\biex\b|\[scriptblock\]::create|\|\s*(?:powershell|pwsh)(?:\.exe)?\b)"
_SEARCH = r"(?:get-childitem|\bgci\b|\bls\b|\bdir\b|where-object)"
_DELETE = r"(?:remove-item|\bri\b|\brm\b|\bdel\b|\berase\b|\brd\b|\brmdir\b|\.delete\(\))"
_LINE_RULES = [
    (DANGER, re.compile(rf"{_DOWNLOAD}.*{_RUN}|{_RUN}.*{_DOWNLOAD}"), M_DOWNLOAD_RUN),
    (DANGER, re.compile(rf"{_SEARCH}[^;]*\|[^;]*{_DELETE}|{_DELETE}[^;]*\(\s*{_SEARCH}|"
                        rf"\bforeach\s*\([^)]*{_SEARCH}[^)]*\)[^;]*{_DELETE}"), M_FOUND),
    (DANGER, re.compile(r"\[(?:system\.)?io\.directory\]::delete\([^)]*,\s*\$true\s*\)"), M_RECURSE),
    (DANGER, re.compile(r"(?:^|[^>2*&0-9])>\s*[\"']?(?:\$profile\b|\S*profile\.ps1\b|\S*\\drivers\\etc\\hosts\b|"
                        r"\S*\\\.ssh\\)"), M_CONFIG),
    (DANGER, re.compile(r"win32_shadowcopy.*remove-ciminstance|remove-ciminstance.*win32_shadowcopy"), M_SHADOW),
    (DANGER, re.compile(r"deletesubkeytree|deletesubkey\(|deletevalue\("), M_REG_DELETE),
    (CAUTION, re.compile(r"setenvironmentvariable\([^)]*(?:machine|user)"), M_ENV),
    (CAUTION, re.compile(r"psconsolereadline\]::clearhistory"), M_HISTORY),
    (CAUTION, re.compile(r"\.kill\(\)"), M_KILL),
]


def classify_powershell(command):
    """[(level, message in the UI language)] for a PowerShell command line, most severe first."""
    if not command or not command.strip():
        return []
    found = []
    for seg in segments(command):
        rule = _COMMAND_RULES.get(seg.name)
        if rule:
            rule(seg, found)
    lowered = command.lower()
    for level, regex, message in _LINE_RULES:
        if regex.search(lowered):
            found.append((level, message))
    result, seen = [], set()
    for level, message in sorted(found, key=lambda x: 0 if x[0] == DANGER else 1):
        if message not in seen:
            seen.add(message)
            result.append((level, _(message)))
    return result
