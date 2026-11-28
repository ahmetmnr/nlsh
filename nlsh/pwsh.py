"""PowerShell suggestions (0.7.0): the level-1 pipeline for a PowerShell prompt on Windows.

The same steps as the bash pipeline (nlsh/suggest.py), grounded in the requesting
PowerShell itself instead of man pages:

  1. plan: the model names up to 3 cmdlets/programs and a few English keywords
  2. ground: the ones that exist are kept (cmdlets, functions and aliases from one
     Get-Command inventory, programs from PATH), Verb-Noun matches from the inventory
     fill in when the guesses are thin, and Get-Command's parameter sets (plus output
     properties, and `/?` for console programs in System32) become the reference
  3. generate: one line of PowerShell for the real PowerShell version
  4. validate: PowerShell's own parser (Parser::ParseInput) finds syntax errors and
     every command name; names that do not exist and parameters a cmdlet does not have
     are problems; one retry, then warnings

Every PowerShell call goes to one helper process per request (started while the model
plans, so its ~0.25 s start-up is mostly hidden), run with -NoLogo -NoProfile
-NonInteractive, without a window, reading one JSON request per line on stdin and
answering one JSON line (ASCII) on stdout. Command lines only ever reach it as data on
stdin and are parsed, never run. Results are cached under <cache_dir>/powershell/.
Without PowerShell (e.g. in WSL) the pipeline still works, ungrounded and unvalidated.
"""

import difflib
import hashlib
import json
import os
import queue
import re
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor

from . import prompts
from .client import parse_json_reply
from .i18n import _
from .manpages import _stem, _stem_hit
from .pssafety import classify_powershell, command_names
from .suggest import Suggestion, _as_list

WINDOWS = sys.platform == "win32"
CACHE_VERSION = 1
INVENTORY_MAX_AGE = 7 * 24 * 3600
EXE_NAMES = ("powershell.exe", "pwsh.exe")
CREATE_NO_WINDOW = getattr(subprocess, "CREATE_NO_WINDOW", 0x08000000) if WINDOWS else 0
# Seconds a helper request may take (the first one includes PowerShell's start-up).
TIMEOUTS = {"info": 15.0, "inventory": 40.0, "analyze": 10.0, "describe": 30.0}
NATIVE_HELP_TIMEOUT = 3.0

_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._+-]{0,63}$")
_COMMON = frozenset(p.lower() for p in (
    "Verbose", "Debug", "ErrorAction", "WarningAction", "InformationAction", "ErrorVariable",
    "WarningVariable", "InformationVariable", "OutVariable", "OutBuffer", "PipelineVariable",
    "ProgressAction", "WhatIf", "Confirm", "UseTransaction"))
# `/?` is never run for these console programs (they could act on their own, wait for
# input, or take "/?" for a host name or a URL).
NO_HELP_RUN = frozenset("""
    shutdown format diskpart logoff tsdiscon rwinsta reset tskill bcdedit bcdboot bootsect convert
    recover defrag chkdsk chkntfs sfc dism mavinject wsl wslconfig bash wscript cscript mshta rundll32
    regsvr32 msiexec cmd powershell pwsh conhost runas sudo psr msra sdbinst pnputil manage-bde cipher
    takeown lpksetup systemreset rstrui wuauclt usoclient wusa label subst mountvol fsutil vssadmin
    wbadmin bitsadmin diskraid choice timeout waitfor more edit telnet ftp tftp ssh sftp scp tar curl
    certreq ntdsutil reagentc repair-bde wpr xperf secedit gpupdate wmic winget openfiles setx
""".split())
_STOPWORDS = frozenset("""
    the and for with from into that this are use using command commands windows powershell cmdlet
    terminal shell show all list get set new item items value values
""".split())


# -- the helper script ---------------------------------------------------------------------

HELPER = r"""# nlsh PowerShell helper (0.7.0). It parses command lines and describes commands for nlsh;
# it never runs a command line it is given. One JSON request per line on stdin, one JSON
# answer per line on stdout. Started by nlsh with -NoProfile -NonInteractive.
$ErrorActionPreference = 'Stop'
$ProgressPreference = 'SilentlyContinue'
$userCulture = [Threading.Thread]::CurrentThread.CurrentUICulture.Name
try { [Threading.Thread]::CurrentThread.CurrentUICulture = [Globalization.CultureInfo]::GetCultureInfo('en-US') } catch { }
$utf8 = New-Object Text.UTF8Encoding($false)
$reader = New-Object IO.StreamReader([Console]::OpenStandardInput(), $utf8)
$writer = New-Object IO.StreamWriter([Console]::OpenStandardOutput(), $utf8)
$writer.AutoFlush = $true
$common = @('Verbose','Debug','ErrorAction','WarningAction','InformationAction','ErrorVariable','WarningVariable',
            'InformationVariable','OutVariable','OutBuffer','PipelineVariable','ProgressAction','WhatIf','Confirm','UseTransaction')

function Send-Answer($obj) {
    $json = ConvertTo-Json -Compress -Depth 10 -InputObject $obj
    $json = [regex]::Replace($json, '[^\x00-\x7f]', { param($m) '\u{0:x4}' -f [int][char]$m.Value })
    $writer.WriteLine($json)
}

function Get-Info {
    $edition = [string]$PSVersionTable.PSEdition
    if (-not $edition) { $edition = 'Desktop' }
    @{ edition = $edition; version = $PSVersionTable.PSVersion.ToString(); os = [Environment]::OSVersion.Version.ToString() }
}

function Get-Inventory {
    $rows = New-Object 'Collections.Generic.List[object]'
    foreach ($c in (Get-Command -CommandType Alias,Function,Filter,Cmdlet -ErrorAction SilentlyContinue)) {
        $t = [string]$c.CommandType
        if ($t -eq 'Alias') { $rows.Add(@([string]$c.Name, 'A', [string]$c.Definition, '')) }
        else { $rows.Add(@([string]$c.Name, $t.Substring(0, 1), [string]$c.ModuleName, [string]$c.Version)) }
    }
    $info = Get-Info
    $info.modpaths = @([string]$env:PSModulePath -split ';' | Where-Object { $_ })
    $info.commands = $rows.ToArray()
    $info
}

function Get-Analysis([string]$text) {
    $tokens = $null; $errors = $null
    $ast = [System.Management.Automation.Language.Parser]::ParseInput($text, [ref]$tokens, [ref]$errors)
    $errs = @(foreach ($e in $errors) {
        @{ message = [string]$e.Message; id = [string]$e.ErrorId; text = [string]$e.Extent.Text; column = $e.Extent.StartColumnNumber }
    })
    $found = $ast.FindAll({ param($n) $n -is [System.Management.Automation.Language.CommandAst] }, $true)
    $cmds = @(foreach ($c in $found) {
        $params = @(); $argv = @(); $noarg = @(); $splat = $false
        $els = @($c.CommandElements)
        for ($i = 1; $i -lt $els.Count; $i++) {
            $el = $els[$i]
            if ($el -is [System.Management.Automation.Language.CommandParameterAst]) {
                $params += [string]$el.ParameterName
                $next = $null
                if ($i + 1 -lt $els.Count) { $next = $els[$i + 1] }
                if (-not $el.Argument -and ($null -eq $next -or $next -is [System.Management.Automation.Language.CommandParameterAst])) {
                    $noarg += [string]$el.ParameterName      # nothing after it: fine only for a switch
                }
            }
            elseif ($el -is [System.Management.Automation.Language.VariableExpressionAst] -and $el.Splatted) { $splat = $true }
            elseif ($el -is [System.Management.Automation.Language.StringConstantExpressionAst]) { $argv += [string]$el.Value }
            else { $argv += [string]$el.Extent.Text }
        }
        @{ name = $c.GetCommandName(); invocation = [string]$c.InvocationOperator; params = $params; args = $argv
           noarg = $noarg; splat = $splat }
    })
    @{ errors = $errs; commands = $cmds }
}

function Get-TypeLabel($type) {
    if (-not $type) { return '' }
    if ($type.IsGenericType) {
        return ([string]$type.Name -replace '`\d+$', '') + '[' + ((@($type.GetGenericArguments()) | ForEach-Object { [string]$_.Name }) -join ',') + ']'
    }
    [string]$type.Name
}

function Get-Description($c) {
    $rec = @{ found = $true; name = [string]$c.Name; type = [string]$c.CommandType; module = [string]$c.ModuleName; version = [string]$c.Version }
    $binding = $true
    if ($rec.type -eq 'Function' -or $rec.type -eq 'Filter') { $binding = [bool]$c.CmdletBinding }
    $rec.binding = $binding
    $dynamic = $false
    try {
        if ($rec.type -eq 'Cmdlet' -and $c.ImplementingType) {
            $dynamic = [System.Management.Automation.IDynamicParameters].IsAssignableFrom($c.ImplementingType)
        } elseif ($c.ScriptBlock -and $c.ScriptBlock.Ast -and $c.ScriptBlock.Ast.Body -and $c.ScriptBlock.Ast.Body.DynamicParamBlock) {
            $dynamic = $true
        }
    } catch { }
    $rec.dynamic = $dynamic
    $params = @{}
    try { foreach ($p in $c.Parameters.Values) { $params[[string]$p.Name] = @($p.Aliases | ForEach-Object { [string]$_ }) } } catch { }
    $rec.params = $params
    $sets = @()
    try {
        foreach ($s in $c.ParameterSets) {
            $ps = @(foreach ($p in $s.Parameters) {
                if ($common -contains $p.Name) { continue }
                $vals = @()
                $vs = @($p.Attributes | Where-Object { $_ -is [System.Management.Automation.ValidateSetAttribute] })
                if ($vs.Count) { $vals = @($vs[0].ValidValues | Select-Object -First 16 | ForEach-Object { [string]$_ }) }
                elseif ($p.ParameterType -and $p.ParameterType.IsEnum) { $vals = @([Enum]::GetNames($p.ParameterType) | Select-Object -First 16) }
                @{ n = [string]$p.Name; t = (Get-TypeLabel $p.ParameterType); m = [bool]$p.IsMandatory; pos = [int]$p.Position; v = $vals }
            })
            $sets += ,@{ name = [string]$s.Name; default = [bool]$s.IsDefault; params = $ps }
        }
    } catch { }
    $rec.sets = $sets
    $outs = @()
    try {
        foreach ($o in $c.OutputType) {
            $props = @()
            if ($o.Type) {
                $full = [string]$o.Type.FullName
                if ($o.Type.IsPrimitive -or $full -in 'System.String','System.Object','System.Management.Automation.PSObject','Microsoft.Management.Infrastructure.CimInstance') { continue }
                $props = @($o.Type.GetProperties([Reflection.BindingFlags]'Public,Instance') | ForEach-Object { [string]$_.Name })
                $td = Get-TypeData -TypeName $full
                if ($td) { $props += @($td.Members.Keys | ForEach-Object { [string]$_ }) }
            } elseif ([string]$o.Name -match '#(.+)/([^/]+)$') {
                try { $props = @((Get-CimClass -Namespace $Matches[1] -ClassName $Matches[2] -ErrorAction Stop).CimClassProperties | ForEach-Object { [string]$_.Name }) } catch { }
            }
            if ($props.Count) { $outs += ,@{ type = [string]$o.Name; props = @($props | Select-Object -Unique | Select-Object -First 80) } }
        }
    } catch { }
    $rec.output = $outs
    $rec.synopsis = ''
    try {
        if ($c.HelpFile) {
            $base = $PSHOME
            if ($c.Module) { $base = $c.Module.ModuleBase }
            foreach ($cn in @($userCulture, 'en-US') | Select-Object -Unique) {
                if ($cn -and (Test-Path -LiteralPath (Join-Path (Join-Path $base $cn) $c.HelpFile))) {
                    $h = Get-Help -Name $c.Name -ErrorAction Stop
                    $syn = ([string]$h.Synopsis -replace '\s+', ' ').Trim()
                    if ($syn -and $syn -notmatch '^\S+\s+\[') { $rec.synopsis = $syn }
                    break
                }
            }
        }
    } catch { }
    $rec
}

function Get-Descriptions($names) {
    $out = @{}
    foreach ($n in $names) {
        $c = $null
        try { $c = Get-Command -Name $n -CommandType Alias,Function,Filter,Cmdlet -ErrorAction Stop | Select-Object -First 1 } catch { }
        if ($c -and [string]$c.CommandType -eq 'Alias') {
            $t = $c.ResolvedCommand
            if (-not $t) { try { $t = Get-Command -Name $c.Definition -ErrorAction Stop | Select-Object -First 1 } catch { } }
            $c = $t
        }
        if ($c -and [string]$c.CommandType -ne 'Application' -and [string]$c.CommandType -ne 'ExternalScript') {
            $out[[string]$n] = Get-Description $c
        } else {
            $out[[string]$n] = @{ found = $false }
        }
    }
    @{ commands = $out }
}

while ($true) {
    $line = $reader.ReadLine()
    if ($null -eq $line) { break }
    try {
        $req = ConvertFrom-Json $line
        $op = [string]$req.op
        if ($op -eq 'info') { $answer = Get-Info }
        elseif ($op -eq 'inventory') { $answer = Get-Inventory }
        elseif ($op -eq 'analyze') { $answer = Get-Analysis ([string]$req.text) }
        elseif ($op -eq 'describe') { $answer = Get-Descriptions @($req.names) }
        elseif ($op -eq 'quit') { break }
        else { $answer = @{ error = "unknown op: $op" } }
        Send-Answer $answer
    } catch {
        Send-Answer @{ error = [string]$_.Exception.Message }
    }
}
"""


def valid_exe(path):
    """`path` if it names a PowerShell executable we may run: an absolute path whose file
    name is powershell.exe or pwsh.exe and that exists; else None."""
    if not path or not isinstance(path, str) or "\0" in path:
        return None
    if not os.path.isabs(path) or os.path.basename(path).lower() not in EXE_NAMES:
        return None
    return path if os.path.isfile(path) else None


def default_exe(environ=None):
    environ = os.environ if environ is None else environ
    root = environ.get("SystemRoot") or environ.get("SYSTEMROOT") or r"C:\Windows"
    return os.path.join(root, "System32", "WindowsPowerShell", "v1.0", "powershell.exe")


def resolve_exe(ps_exe=None):
    """The requesting shell's PowerShell when it is a valid one, else Windows PowerShell; None
    when there is none (not Windows)."""
    return valid_exe(ps_exe) or valid_exe(default_exe())


def windows_release(os_version=""):
    """"11" or "10" from a Windows version ("10.0.26200.0"), or this machine's; "" elsewhere."""
    build = 0
    m = re.match(r"^\d+\.\d+\.(\d+)", os_version or "")
    if m:
        build = int(m.group(1))
    elif WINDOWS:
        try:
            build = sys.getwindowsversion().build
        except (AttributeError, OSError):
            build = 0
    if not build:
        return ""
    return "11" if build >= 22000 else "10"


def host_name(info):
    """"Windows PowerShell 5.1 on Windows 11" / "PowerShell 7.4 on Windows 11" for the prompt."""
    if not info:
        return prompts.PS_HOST_DEFAULT
    version = ".".join(str(info.get("version") or "5.1").split(".")[:2])
    release = windows_release(info.get("os") or "")
    where = f" on Windows {release}" if release else " on Windows"
    if info.get("edition") == "Core":
        return f"PowerShell {version}{where}"
    return f"Windows PowerShell {version}{where}"


def _guess_info(exe):
    """What the exe name says, without running it (used for `why` before anything is cached)."""
    if exe and os.path.basename(exe).lower() == "pwsh.exe":
        return {"edition": "Core", "version": "7", "os": ""}
    return {"edition": "Desktop", "version": "5.1", "os": ""}


def _mtime(path):
    try:
        return os.stat(path).st_mtime_ns
    except OSError:
        return 0


def _split_words(name):
    """camelCase / acronym words of a PowerShell name part: NetTCPConnection -> net tcp connection."""
    return [w.lower() for w in re.findall(r"[A-Z]+(?=[A-Z][a-z]|\d|\b)|[A-Z]?[a-z]+|[A-Z]+|\d+", name)]


def _stems(keywords):
    stems = []
    for kw in keywords:
        for w in re.findall(r"[a-z0-9][a-z0-9]*", str(kw).lower()):
            if len(w) >= 3 and w not in _STOPWORDS:
                stems.append(_stem(w))
    return list(dict.fromkeys(stems))


def _score(name, stems):
    words = {_stem(w) for w in _split_words(name)}
    words.add(name.lower())
    return sum(1 for s in stems if _stem_hit(s, words))


# -- the helper process ----------------------------------------------------------------------

class _Worker:
    """One PowerShell helper process. call() sends a request and waits for its answer."""

    def __init__(self, exe, script, cwd=None, env=None):
        self.dead = False
        self.lock = threading.Lock()
        self.lines = queue.Queue()
        argv = [exe, "-NoLogo", "-NoProfile", "-NonInteractive", "-ExecutionPolicy", "Bypass", "-File", script]
        self.proc = subprocess.Popen(
            argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            cwd=cwd if cwd and os.path.isdir(cwd) else None, env=env, creationflags=CREATE_NO_WINDOW)
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            for raw in self.proc.stdout:
                self.lines.put(raw)
        except (OSError, ValueError):
            pass
        self.lines.put(None)

    def __call__(self, request, timeout):
        with self.lock:
            if self.dead:
                return None
            try:
                self.proc.stdin.write(json.dumps(request, ensure_ascii=True).encode("ascii") + b"\n")
                self.proc.stdin.flush()
            except (OSError, ValueError):
                self.kill()
                return None
            deadline = time.monotonic() + timeout
            while True:
                remaining = deadline - time.monotonic()
                try:
                    raw = self.lines.get(timeout=max(0.01, remaining))
                except queue.Empty:
                    self.kill()
                    return None
                if raw is None:
                    self.dead = True
                    return None
                try:
                    data = json.loads(raw.decode("utf-8", "replace"))
                except ValueError:
                    continue            # anything else PowerShell printed
                if isinstance(data, list):
                    data = next((x for x in reversed(data) if isinstance(x, dict)), None)
                if isinstance(data, dict):
                    return data

    def kill(self):
        self.dead = True
        try:
            self.proc.kill()
        except OSError:
            pass
        try:
            self.proc.wait(timeout=2)
        except (OSError, subprocess.SubprocessError):
            pass
        for stream in (self.proc.stdin, self.proc.stdout):
            try:
                stream.close()
            except (OSError, ValueError):
                pass

    def close(self, wait=False):
        """End of input ends the helper's loop. Not waited for (it takes PowerShell ~0.07 s to
        exit); a background thread makes sure it does."""
        if self.dead:
            return
        self.dead = True
        try:
            self.proc.stdin.close()
        except (OSError, ValueError):
            pass
        if wait:
            self._reap()
        else:
            threading.Thread(target=self._reap, daemon=True).start()

    def _reap(self):
        try:
            self.proc.wait(timeout=5.0)
        except subprocess.TimeoutExpired:
            self.kill()
        except (OSError, subprocess.SubprocessError):
            pass
        try:
            self.proc.stdout.close()
        except (OSError, ValueError):
            pass


class Resolved:
    """What a command name runs: kind is cmdlet | function | alias | app | script | path."""
    __slots__ = ("kind", "name", "module", "version", "path")

    def __init__(self, kind, name, module="", version="", path=""):
        self.kind, self.name, self.module, self.version, self.path = kind, name, module, version, path

    def __repr__(self):
        return f"Resolved({self.kind!r}, {self.name!r})"


# What a bash habit is in PowerShell (only used in the model-facing retry text).
BASH_EQUIVALENTS = {
    "grep": "Select-String", "egrep": "Select-String", "head": "Select-Object -First", "tail": "Get-Content -Tail "
    "or Select-Object -Last", "wc": "Measure-Object", "awk": "ForEach-Object", "sed": "the -replace operator",
    "touch": "New-Item", "which": "Get-Command", "du": "Get-ChildItem -Recurse | Measure-Object -Property Length -Sum",
    "df": "Get-PSDrive or Get-Volume", "free": "Get-CimInstance Win32_OperatingSystem", "top": "Get-Process",
    "uptime": "(Get-CimInstance Win32_OperatingSystem).LastBootUpTime", "ifconfig": "Get-NetIPAddress",
    "ip": "Get-NetIPAddress", "ss": "Get-NetTCPConnection", "lsof": "Get-NetTCPConnection", "dig": "Resolve-DnsName",
    "host": "Resolve-DnsName", "xargs": "ForEach-Object", "uniq": "Sort-Object -Unique or Get-Unique",
    "zip": "Compress-Archive", "unzip": "Expand-Archive", "gzip": "Compress-Archive", "chmod": "icacls",
    "chown": "icacls or takeown", "sudo": "an administrator PowerShell", "ln": "New-Item -ItemType SymbolicLink",
    "jq": "ConvertFrom-Json", "basename": "Split-Path -Leaf", "dirname": "Split-Path -Parent", "env": "Get-ChildItem Env:",
    "export": "$env:NAME = 'value'", "pkill": "Stop-Process -Name", "killall": "Stop-Process -Name",
    "pgrep": "Get-Process -Name", "sha256sum": "Get-FileHash", "md5sum": "Get-FileHash -Algorithm MD5",
    "cut": "Select-Object or the -split operator", "tee": "Tee-Object", "nproc": "$env:NUMBER_OF_PROCESSORS",
    "whoami": "whoami.exe or $env:USERNAME", "date": "Get-Date", "crontab": "Get-ScheduledTask",
    "systemctl": "Get-Service / Restart-Service", "service": "Get-Service", "apt": "winget", "apt-get": "winget",
}


class Check:
    """The validation of one command line."""

    def __init__(self, available=True):
        self.available = available     # False: no PowerShell to check with
        self.errors = []               # parse errors (English messages)
        self.missing = []              # command names that do not exist
        self.bad_params = []           # (command, parameter, [valid parameter names])
        self.ambiguous = []            # (command, parameter, [matching parameter names])
        self.duplicates = []           # (command, parameter): given twice
        self.no_value = []             # (command, parameter): a parameter that takes a value, without one
        self.hints = {}                # name or (command, parameter) -> what to use instead (model-facing)
        self.alternatives = []         # cmdlets the hints suggest (their excerpts go with the retry)

    @property
    def problems(self):
        """Problems in the words the model is told (English)."""
        out = []
        for err in self.errors[:2]:
            near = f" (at '{err['text']}')" if err.get("text") and len(err["text"]) < 40 else ""
            out.append(f"PowerShell parse error: {err['message'].rstrip('.')}{near}")
        if self.missing:
            names = [f"{n} ({self.hints[n]})" if self.hints.get(n) else n for n in self.missing]
            out.append("these commands do not exist on this machine (this is PowerShell on Windows, not bash): "
                       + ", ".join(names))
        for cmd, param, valid in self.bad_params:
            listing = f"; its parameters are: {', '.join('-' + v for v in valid[:24])}" if valid else ""
            hint = self.hints.get((cmd, param))
            out.append(f"{cmd} has no parameter -{param}{listing}" + (f" ({hint})" if hint else ""))
        for cmd, param, matches in self.ambiguous:
            out.append(f"the parameter -{param} of {cmd} is ambiguous (it could be "
                       + " or ".join("-" + m for m in matches[:6]) + "); write the full name")
        for cmd, param in self.duplicates:
            out.append(f"the parameter -{param} of {cmd} is given more than once")
        for cmd, param in self.no_value:
            out.append(f"the parameter -{param} of {cmd} needs a value after it (or leave the parameter out "
                       "when the value comes through the pipeline)")
        return out


class PowerShell:
    """The requesting PowerShell: inventory, parser, command descriptions (all cached).

    runner: a callable(request: dict, timeout: float) -> dict or None, used instead of a
    real helper process (tests); exe: the PowerShell executable (validated; default:
    Windows PowerShell); search_path: PATH of the requesting shell."""

    def __init__(self, exe=None, cache_dir=None, runner=None, search_path=None, cwd=None, environ=None):
        self.runner = runner
        self.exe = (exe or default_exe()) if runner is not None else resolve_exe(exe)
        self.cache_dir = cache_dir
        self.search_path = search_path
        self.cwd = cwd
        self.environ = os.environ if environ is None else environ
        self._worker = None
        self._inventory = None
        self._info = None
        self.calls = []                # (op, seconds) of every helper request (for --timing / evals)

    @property
    def available(self):
        return self.runner is not None or bool(self.exe)

    # -- helper process ------------------------------------------------------------------
    def _script_path(self):
        digest = hashlib.sha1(HELPER.encode("utf-8")).hexdigest()[:12]
        folder = self.cache_dir or os.path.join(os.environ.get("TEMP") or os.environ.get("TMP") or ".", "nlsh-ps")
        path = os.path.join(folder, f"helper-{digest}.ps1")
        try:
            with open(path, encoding="utf-8-sig") as fh:
                if fh.read() == HELPER:
                    return path
        except OSError:
            pass
        os.makedirs(folder, exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        with open(tmp, "w", encoding="utf-8-sig", newline="\r\n") as fh:   # BOM: PowerShell 5.1 reads UTF-8
            fh.write(HELPER)
        os.replace(tmp, path)
        return path

    def _env(self):
        env = dict(self.environ)
        if self.search_path:
            env["PATH"] = self.search_path
        return env

    def start(self):
        """Start the helper process in the background (no-op with a runner or without PowerShell)."""
        if self.runner is not None or not self.exe or self._worker is not None:
            return
        try:
            self._worker = _Worker(self.exe, self._script_path(), cwd=self.cwd, env=self._env())
        except (OSError, ValueError, subprocess.SubprocessError):
            self._worker = False

    def close(self, wait=False):
        if self._worker:
            self._worker.close(wait=wait)
        self._worker = None

    def _call(self, request, timeout=None):
        if not self.available:
            return None
        op = request.get("op", "")
        timeout = timeout or TIMEOUTS.get(op, 10.0)
        started = time.monotonic()
        try:
            if self.runner is not None:
                answer = self.runner(request, timeout)
            else:
                if self._worker is None:
                    self.start()
                if not self._worker:
                    return None
                answer = self._worker(request, timeout)
        finally:
            self.calls.append((op, time.monotonic() - started))
        if not isinstance(answer, dict) or answer.get("error"):
            return None
        return answer

    # -- cache files -------------------------------------------------------------------------
    def _path(self, *parts):
        return os.path.join(self.cache_dir, *parts) if self.cache_dir else None

    def _exe_key(self):
        return hashlib.sha1(os.path.normcase(self.exe or "").encode("utf-8")).hexdigest()[:12]

    @staticmethod
    def _read_json(path):
        if not path:
            return None
        try:
            with open(path, encoding="utf-8") as fh:
                data = json.load(fh)
        except (OSError, ValueError):
            return None
        return data if isinstance(data, dict) and data.get("v") == CACHE_VERSION else None

    @staticmethod
    def _write_json(path, data):
        if not path:
            return
        try:
            os.makedirs(os.path.dirname(path), exist_ok=True)
            tmp = f"{path}.{os.getpid()}.{threading.get_ident()}.tmp"
            with open(tmp, "w", encoding="utf-8") as fh:
                json.dump(dict(data, v=CACHE_VERSION), fh, ensure_ascii=False)
            os.replace(tmp, path)
        except OSError:
            pass

    # -- describe(): edition and version --------------------------------------------------
    def describe(self, wait=True):
        """{"edition": "Desktop"|"Core", "version": "5.1.26100.1", "os": "10.0.26200.0"}, cached on
        disk by exe path and mtime. wait=False: only what is cached (else a guess from the name)."""
        if self._info is not None:
            return self._info
        if not self.available:
            return None
        path = self._path(f"info-{self._exe_key()}.json")
        data = self._read_json(path)
        if data and data.get("exe") == self.exe and data.get("mtime") == _mtime(self.exe):
            self._info = data["info"]
            return self._info
        if not wait:
            return _guess_info(self.exe)
        answer = self._call({"op": "info"})
        if answer:
            self._set_info(answer)
        return self._info

    def _set_info(self, answer):
        self._info = {k: str(answer.get(k) or "") for k in ("edition", "version", "os")}
        self._write_json(self._path(f"info-{self._exe_key()}.json"),
                         {"exe": self.exe, "mtime": _mtime(self.exe), "info": self._info})

    def host_name(self, wait=True):
        return host_name(self.describe(wait=wait))

    def edition(self):
        return (self.describe(wait=False) or {}).get("edition") or "Desktop"

    # -- inventory -----------------------------------------------------------------------
    def _module_key(self, modpaths):
        """Changes when a module folder is added, removed or updated in one of the folders of
        PSModulePath (their mtimes and those of the module folders directly inside them)."""
        h = hashlib.sha1(str(self.environ.get("PSModulePath", "")).encode("utf-8"))
        for folder in modpaths:
            h.update(f"\n{folder}={_mtime(folder)}".encode("utf-8"))
            try:
                with os.scandir(folder) as it:
                    for entry in sorted(it, key=lambda e: e.name):
                        if entry.is_dir():
                            h.update(f";{entry.name}={entry.stat().st_mtime_ns}".encode("utf-8"))
            except OSError:
                pass
        return h.hexdigest()

    def inventory(self):
        """{lower-case name: [Name, kind letter A/C/F, module or alias target, version]} of every
        alias, function and cmdlet (one Get-Command), or {} without PowerShell."""
        if self._inventory is not None:
            return self._inventory
        if not self.available:
            self._inventory = {}
            return self._inventory
        path = self._path(f"inventory-{self._exe_key()}.json")
        data = _INVENTORY_MEMO.get(path) if path else None
        if data is None or data.get("_file_mtime") != _mtime(path):
            data = self._read_json(path)
            if data is not None and path:
                data["_file_mtime"] = _mtime(path)
                _INVENTORY_MEMO[path] = data
        fresh = (data is not None and data.get("exe") == self.exe and data.get("mtime") == _mtime(self.exe)
                 and time.time() - float(data.get("created") or 0) < INVENTORY_MAX_AGE
                 and data.get("modkey") == self._module_key(data.get("modpaths") or []))
        if not fresh:
            answer = self._call({"op": "inventory"})
            if not answer:
                self._inventory = {}
                return self._inventory
            self._set_info(answer)
            modpaths = [str(p) for p in answer.get("modpaths") or []]
            data = {"exe": self.exe, "mtime": _mtime(self.exe), "created": time.time(), "modpaths": modpaths,
                    "modkey": self._module_key(modpaths), "commands": answer.get("commands") or []}
            self._write_json(path, data)
            if path:
                _INVENTORY_MEMO.pop(path, None)
        table = {}
        for row in data.get("commands") or []:
            if isinstance(row, list) and len(row) >= 4 and isinstance(row[0], str) and row[0]:
                table.setdefault(row[0].lower(), [str(x) for x in row[:4]])
        self._inventory = table
        return table

    # -- resolving names -------------------------------------------------------------------
    def _pathext(self):
        exts = [e.lower() for e in str(self.environ.get("PATHEXT") or ".COM;.EXE;.BAT;.CMD").split(";") if e]
        return exts + ([".ps1"] if ".ps1" not in exts else [])

    def _find_file(self, base):
        exts = self._pathext()
        if os.path.splitext(base)[1].lower() in exts and os.path.isfile(base):
            return base
        for ext in exts:
            if os.path.isfile(base + ext):
                return base + ext
        return None

    def which(self, name):
        """A program or script on the requesting shell's PATH (PATHEXT and .ps1, like PowerShell)."""
        if not name or any(c in name for c in '\\/:*?"<>|'):
            return None
        search = self.search_path if self.search_path is not None else self.environ.get("PATH", "")
        for folder in str(search).split(os.pathsep):
            folder = folder.strip().strip('"')
            if folder:
                hit = self._find_file(os.path.join(folder, name))
                if hit:
                    return hit
        return None

    def resolve(self, name, cwd=None):
        """What `name` runs in PowerShell (alias, function, cmdlet, then a program or script on
        PATH, then the implicit Get- prefix), or None when nothing by that name exists."""
        name = (name or "").strip()
        if not name:
            return None
        inv = self.inventory()
        qualified = re.match(r"^[A-Za-z][\w.]*\\([A-Za-z][\w-]*)$", name)
        if name.lower() in inv:
            pass                                    # e.g. the function C: (switches the drive)
        elif qualified and qualified.group(1).lower() in inv:
            name = qualified.group(1)
        elif re.search(r"[\\/]", name) or name.startswith((".", "~")) or re.match(r"^[A-Za-z]:", name):
            path = os.path.expanduser(name)
            if not os.path.isabs(path):
                path = os.path.join(cwd or self.cwd or os.getcwd(), path)
            hit = self._find_file(path)
            return Resolved("path", name, path=hit) if hit else None
        entry = inv.get(name.lower())
        depth = 0
        while entry is not None and entry[1] == "A" and depth < 4:
            target = entry[2]
            if not target:
                return Resolved("alias", entry[0])
            nxt = inv.get(target.lower())
            if nxt is None:
                path = self.which(target)
                return Resolved("app", _display(target, path), path=path) if path else Resolved("alias", entry[0])
            entry, depth = nxt, depth + 1
        if entry is not None and entry[1] != "A":
            return Resolved("cmdlet" if entry[1] == "C" else "function", entry[0], entry[2], entry[3])
        path = self.which(name)
        if path:
            kind = "script" if path.lower().endswith(".ps1") else "app"
            return Resolved(kind, _display(name, path), path=path)
        if "-" not in name:
            entry = inv.get("get-" + name.lower())
            if entry is not None and entry[1] != "A":
                return Resolved("cmdlet" if entry[1] == "C" else "function", entry[0], entry[2], entry[3])
        return None

    # -- command descriptions (parameter sets etc.) ----------------------------------------------
    def _meta_path(self, res):
        edition = self.edition()
        if res.module:
            key = f"{edition}|{res.name}|{res.module}|{res.version}"
        else:
            key = f"{edition}|{res.name}|{self.exe}|{_mtime(self.exe)}"
        return self._path("commands", hashlib.sha1(key.lower().encode("utf-8")).hexdigest()[:20] + ".json")

    def metadata(self, resolved):
        """{name: description} for cmdlets/functions (Resolved objects); the uncached ones are
        described in ONE helper request. A description: found, name, type, module, binding,
        dynamic, params {name: [aliases]}, sets [{name, default, params [{n, t, m, pos, v}]}],
        output [{type, props}], synopsis."""
        out, todo = {}, []
        for res in resolved:
            if res.kind not in ("cmdlet", "function") or res.name in out:
                continue
            data = self._read_json(self._meta_path(res))
            if data and isinstance(data.get("meta"), dict):
                out[res.name] = data["meta"]
            elif _NAME_RE.match(res.name):
                todo.append(res)
        if todo:
            answer = self._call({"op": "describe", "names": [r.name for r in todo]})
            commands = (answer or {}).get("commands") or {}
            for res in todo:
                meta = commands.get(res.name)
                if isinstance(meta, dict):
                    out[res.name] = meta
                    self._write_json(self._meta_path(res), {"meta": meta})
        return out

    # -- `/?` of console programs in System32 ------------------------------------------------
    def native_help(self, path):
        """The `/?` text of a console program in %SystemRoot%\\System32 (cached), or ""."""
        if not path or not WINDOWS:
            return ""
        system32 = os.path.normcase(os.path.join(self.environ.get("SystemRoot") or r"C:\Windows", "System32"))
        stem = os.path.splitext(os.path.basename(path))[0].lower()
        if os.path.normcase(os.path.dirname(path)) != system32 or stem in NO_HELP_RUN:
            return ""
        if os.path.splitext(path)[1].lower() not in (".exe", ".com") or _pe_subsystem(path) != 3:
            return ""                     # only console programs: a window program would open
        key = f"{os.path.normcase(path)}|{_mtime(path)}"
        cache = self._path("native", hashlib.sha1(key.encode("utf-8")).hexdigest()[:20] + ".json")
        data = self._read_json(cache)
        if data and data.get("key") == key:
            return data.get("text") or ""
        text = _run_help(path)
        self._write_json(cache, {"key": key, "text": text})
        return text

    # -- grounding ------------------------------------------------------------------------
    def apropos(self, keywords, exclude=(), limit=2):
        """Cmdlets/functions whose Verb-Noun name matches the keywords ("process" ->
        Get-Process), best first: [(name, score)]."""
        stems = _stems(keywords)
        if not stems:
            return []
        excluded = {e.lower() for e in exclude}
        hits = []
        for low, row in self.inventory().items():
            if row[1] == "A" or low in excluded:
                continue
            m = re.match(r"^([A-Za-z]+)-([A-Za-z0-9]+)$", row[0])
            if not m:
                continue
            noun = _score(m.group(2), stems)
            # Most of the noun must be about the request: "port" alone does not make
            # Set-NetworkSwitchEthernetPortIPAddress relevant to "listening port".
            words = _split_words(m.group(2))
            if not noun or sum(1 for w in words if _stem_hit(_stem(w), set(stems))) * 2 < len(words):
                continue
            score = 2 * noun + (1 if _stem(m.group(1).lower()) in stems else 0)
            core = row[2].startswith("Microsoft.PowerShell.")
            hits.append((-score, m.group(1).lower() != "get", not core, len(row[0]), row[0]))
        hits.sort()
        if not hits:
            return []
        floor = max(2, -hits[0][0] - 1)          # a much weaker match is noise (Get-VMComPort for "port")
        return [(h[4], -h[0]) for h in hits[:limit] if -h[0] >= floor]

    def excerpts(self, resolved, keywords, max_chars):
        """{name: excerpt text} for Resolved commands (cmdlet/function descriptions in one
        helper request, `/?` of console programs in parallel)."""
        metas = self.metadata(resolved)
        apps = [r for r in resolved if r.kind == "app" and r.path]
        helps = {}
        if apps:
            with ThreadPoolExecutor(max_workers=min(4, len(apps))) as pool:
                for res, text in zip(apps, pool.map(lambda r: self.native_help(r.path), apps)):
                    helps[res.name] = text
        out = {}
        for res in resolved:
            if res.kind in ("cmdlet", "function"):
                meta = metas.get(res.name)
                out[res.name] = format_command(meta, keywords, max_chars) if meta and meta.get("found") else ""
            elif res.kind == "app":
                out[res.name] = format_native(res, helps.get(res.name, ""), keywords, max_chars)
            elif res.kind in ("script", "path"):
                out[res.name] = f"## {res.name} (script or program: {res.path})"
            else:
                out[res.name] = f"## {res.name} (alias)"
        return out

    # -- validation ----------------------------------------------------------------------
    def analyze(self, command):
        """The parser's view of a command line: {"errors": [...], "commands": [...]} or None."""
        answer = self._call({"op": "analyze", "text": command})
        if not answer:
            return None
        errors = [e for e in _as_dicts(answer.get("errors"))]
        commands = [c for c in _as_dicts(answer.get("commands"))]
        for c in commands:
            c["params"] = [str(p) for p in _as_items(c.get("params"))]
            c["args"] = [str(a) for a in _as_items(c.get("args"))]
            c["noarg"] = [str(p) for p in _as_items(c.get("noarg"))]
        return {"errors": errors, "commands": commands}

    def check(self, command, cwd=None):
        """Check: parse errors, command names that do not exist, unknown or ambiguous parameters."""
        if not self.available:
            return Check(available=False)
        analysis = self.analyze(command)
        if analysis is None:
            return Check(available=False)
        check = Check()
        check.errors = [{"message": str(e.get("message") or "syntax error"), "text": str(e.get("text") or "")}
                        for e in analysis["errors"]]
        if not self.inventory():
            return check                            # no inventory: existence cannot be judged
        found = []
        for c in analysis["commands"]:
            name = c.get("name")
            if not isinstance(name, str) or not name.strip():
                continue                        # & $variable, & { script block }
            res = self.resolve(name, cwd)
            if res is None:
                if name.lower() not in (m.lower() for m in check.missing):
                    check.missing.append(name)
                continue
            found.append((c, res))
        metas = self.metadata([res for _c, res in found])
        for c, res in found:
            meta = metas.get(res.name)
            if meta and meta.get("found") and not c.get("splat") and "--%" not in c["args"]:
                bad, ambiguous, duplicates = check_parameters(meta, c["params"], c["args"])
                for param in bad:
                    check.bad_params.append((res.name, param, valid_parameters(meta)))
                for param, matches in ambiguous:
                    check.ambiguous.append((res.name, param, matches))
                for param in duplicates:
                    check.duplicates.append((res.name, param))
                for param in needs_value(meta, c["noarg"]):
                    check.no_value.append((res.name, param))
        self._hints(check)
        return check

    def similar(self, name, limit=3):
        """Cmdlets/functions whose name is close to `name` or has the same noun (Out-ClipBoard ->
        Get-Clipboard, Set-Clipboard)."""
        inv = self.inventory()
        names = {low: row[0] for low, row in inv.items() if row[1] != "A" and "-" in low}
        low = name.lower()
        noun = low.split("-", 1)[1] if "-" in low else low
        same = sorted((n for k, n in names.items() if k.split("-", 1)[1] == noun and k != low),
                      key=lambda n: (not n.lower().startswith(("get-", "set-")), n))
        close = [names[k] for k in difflib.get_close_matches(low, list(names), n=limit + 2, cutoff=0.75) if k != low]
        return list(dict.fromkeys(same + close))[:limit]

    def _hints(self, check):
        """What to use instead, for the retry: the PowerShell way of a bash tool, cmdlets with a
        similar name, a close parameter name, or a similar cmdlet that has the parameter."""
        for name in check.missing:
            hint = BASH_EQUIVALENTS.get(name.lower())
            if hint:
                check.hints[name] = f"in PowerShell: {hint}"
                first = hint.split()[0]
                if re.match(r"^[A-Z][a-z]+-[A-Za-z]+$", first):
                    check.alternatives.append(first)
            else:
                alike = self.similar(name)
                if alike:
                    check.hints[name] = "similar here: " + ", ".join(alike)
                    check.alternatives.extend(alike[:2])
        others = {}
        for cmd, param, valid in check.bad_params:
            close = difflib.get_close_matches(param.lower(), [v.lower() for v in valid], n=2, cutoff=0.6)
            if close:
                spelled = {v.lower(): v for v in valid}
                check.hints[(cmd, param)] = "did you mean " + " or ".join("-" + spelled[c] for c in close) + "?"
                continue
            others[(cmd, param)] = [self.resolve(n) for n in self.similar(cmd, limit=4)]
        wanted = [r for rs in others.values() for r in rs if r is not None]
        metas = self.metadata(wanted) if wanted else {}
        for (cmd, param), alternatives in others.items():
            having = [r.name for r in alternatives if r is not None and _has_param(metas.get(r.name), param)]
            if having:
                check.hints[(cmd, param)] = " or ".join(having[:2]) + f" has -{param}"
                check.alternatives.append(having[0])
        check.alternatives = list(dict.fromkeys(check.alternatives))[:3]


_INVENTORY_MEMO = {}


def _display(name, path):
    """ping + C:\\Windows\\system32\\PING.EXE -> ping.exe"""
    if os.path.splitext(name)[1]:
        return name
    return name + os.path.splitext(path)[1].lower()


def _as_items(value):
    if value is None:
        return []
    return value if isinstance(value, list) else [value]


def _as_dicts(value):
    return [x for x in _as_items(value) if isinstance(x, dict)]


_PROVIDER_PATH_RE = re.compile(r"^(?:[A-Za-z][A-Za-z0-9]+:|[A-Za-z.]+::)")


def check_parameters(meta, used, args=()):
    """(unknown, ambiguous, duplicates) parameters of one command invocation, with PowerShell's
    rules: a parameter may be abbreviated to any unique prefix of its name or of an alias, and
    may be given only once."""
    if not meta.get("binding", True):
        return [], [], []                       # a simple function: anything goes into $args
    params = meta.get("params") or {}
    if not isinstance(params, dict) or not params:
        return [], [], []
    canonical = {}
    for name, aliases in params.items():
        canonical[name.lower()] = name
        for alias in _as_items(aliases):
            canonical.setdefault(str(alias).lower(), name)
    dynamic = bool(meta.get("dynamic"))
    if dynamic:
        # Provider cmdlets were described in a FileSystem location (their file system parameters
        # are known); for another provider (HKLM:, Env:, Cert: ...) or another kind of dynamic
        # parameters, an unknown name may still be right.
        provider = meta.get("module") == "Microsoft.PowerShell.Management" and \
            not any(_PROVIDER_PATH_RE.match(str(a)) for a in args)
    unknown, ambiguous, duplicates, seen = [], [], [], set()
    for raw in used:
        p = str(raw).lower()
        if not p:
            continue
        if p in canonical:
            target = canonical[p]
        else:
            matches = sorted({target for key, target in canonical.items() if key.startswith(p)})
            if len(matches) == 1:
                target = matches[0]
            elif dynamic and not provider:
                continue
            elif not matches:
                unknown.append(str(raw))
                continue
            else:
                ambiguous.append((str(raw), matches))
                continue
        if target in seen:
            duplicates.append(str(raw))
        seen.add(target)
    return unknown, ambiguous, duplicates


def needs_value(meta, noarg):
    """Of the parameters given with nothing after them, those that are not switches (from the
    parameter sets' types): PowerShell stops with "Missing an argument for parameter"."""
    types = {}
    for s in _as_dicts(meta.get("sets")):
        for p in _as_dicts(s.get("params")):
            types.setdefault(str(p.get("n") or "").lower(), str(p.get("t") or ""))
    if not types or not meta.get("binding", True):
        return []
    keys = {}
    for name, aliases in (meta.get("params") or {}).items():
        keys[name.lower()] = name.lower()
        for alias in _as_items(aliases):
            keys.setdefault(str(alias).lower(), name.lower())
    out = []
    for raw in noarg:
        p = str(raw).lower()
        target = keys.get(p)
        if target is None:
            matches = {t for k, t in keys.items() if k.startswith(p)}
            target = matches.pop() if len(matches) == 1 else None
        t = types.get(target or "")
        if t and t != "SwitchParameter" and str(raw) not in out:
            out.append(str(raw))
    return out


def _has_param(meta, param):
    """Does the described command take -param (a full name, an alias or a unique prefix)?"""
    if not meta or not meta.get("found") or not isinstance(meta.get("params"), dict):
        return False
    p = param.lower()
    keys = {}
    for name, aliases in meta["params"].items():
        keys[name.lower()] = name
        for alias in _as_items(aliases):
            keys.setdefault(str(alias).lower(), name)
    return p in keys or len({t for k, t in keys.items() if k.startswith(p)}) == 1


def valid_parameters(meta):
    """Parameter names of a command without the common ones, in the order of its sets."""
    names = []
    for s in _as_dicts(meta.get("sets")):
        for p in _as_dicts(s.get("params")):
            n = str(p.get("n") or "")
            if n and n not in names:
                names.append(n)
    if not names:
        names = [n for n in (meta.get("params") or {}) if n.lower() not in _COMMON]
    return names


# -- excerpt formatting ------------------------------------------------------------------------

_TYPE_NAMES = {
    "String": "string", "Int32": "int", "Int64": "long", "UInt32": "uint32", "UInt16": "uint16",
    "UInt64": "uint64", "Boolean": "bool", "Double": "double", "Char": "char", "Byte": "byte",
    "Object": "Object", "ScriptBlock": "scriptblock", "Hashtable": "hashtable", "DateTime": "datetime",
    "PSObject": "psobject", "TimeSpan": "timespan", "PSCredential": "pscredential", "Encoding": "Encoding",
}
# Properties worth showing first when no keyword picks them.
_USEFUL_PROPS = ("Name", "Length", "LastWriteTime", "Extension", "FullName", "Id", "ProcessName", "CPU",
                 "WorkingSet64", "WS", "Status", "DisplayName", "StartType", "LocalAddress", "LocalPort",
                 "RemoteAddress", "OwningProcess", "State", "DriveLetter", "SizeRemaining", "Size",
                 "TaskName", "TaskPath", "TimeCreated", "Message", "Hash", "Path", "StartTime", "Mode")


def _type_label(name):
    if not name:
        return ""
    base, arr = (name[:-2], "[]") if name.endswith("[]") else (name, "")
    return _TYPE_NAMES.get(base, base) + arr


def _param_syntax(p):
    name = p.get("n", "")
    t = p.get("t", "")
    pos = p.get("pos", -1)
    positional = isinstance(pos, int) and 0 <= pos < 1000
    head = f"[-{name}]" if positional else f"-{name}"
    if t == "SwitchParameter":
        text = f"-{name}"
    else:
        text = f"{head} <{_type_label(t)}>"
    return text if p.get("m") else f"[{text}]"


def _param_words(p):
    """A parameter's name and its allowed values: "listening" finds -State (Listen, Bound, ...)."""
    return " ".join([str(p.get("n", ""))] + [str(v) for v in _as_items(p.get("v"))][:16])


def _rank(items, stems, key, keep=lambda x: False):
    """Indices of `items` ordered: kept ones, keyword matches (best first), then the rest."""
    scored = []
    for i, item in enumerate(items):
        s = _score(key(item), stems)
        scored.append((0 if keep(item) else 1, -s if s else 0, 1 if not s else 0, i))
    scored.sort()
    return [x[3] for x in scored]


def format_command(meta, keywords=(), max_chars=1200):
    """A Get-Command excerpt for the model: name line, the parameter sets (the first in full,
    trimmed to keyword-relevant parameters when long; the others by the parameters they add),
    the values of keyword-relevant parameters and the output object's properties."""
    stems = _stems(keywords)
    name = str(meta.get("name") or "")
    kind = str(meta.get("type") or "").lower() or "command"
    module = str(meta.get("module") or "")
    lines = [f"## {name} ({kind}{', module ' + module if module else ''})"]
    if meta.get("synopsis"):
        lines.append(str(meta["synopsis"])[:200])
    sets = sorted(_as_dicts(meta.get("sets")), key=lambda s: not s.get("default"))
    used = sum(len(x) + 1 for x in lines)
    seen = set()
    values = []
    budget_sets = max(300, int(max_chars * 0.7))
    for k, s in enumerate(sets[:4]):
        params = _as_dicts(s.get("params"))
        if k > 0:
            params = [p for p in params if p.get("n") not in seen or p.get("m")]
            if not any(p.get("n") not in seen for p in params):
                continue
        order = _rank(params, stems, key=_param_words,
                      keep=lambda p: bool(p.get("m")) or (isinstance(p.get("pos"), int) and 0 <= p.get("pos") < 1000))
        chosen = set()
        room = min(420, budget_sets - used) if k == 0 else min(200, budget_sets - used)
        length = len(name)
        for idx in order:
            piece = _param_syntax(params[idx])
            if length + len(piece) + 1 > room:
                continue
            chosen.add(idx)
            length += len(piece) + 1
        if not chosen and k > 0:
            continue
        parts = [_param_syntax(p) for i, p in enumerate(params) if i in chosen]
        more = " …" if len(chosen) < len(params) or k > 0 else ""
        line = f"{name} {' '.join(parts)}{more}".rstrip()
        if used + len(line) + 1 > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
        for i, p in enumerate(params):
            seen.add(p.get("n"))
            if i in chosen and _as_items(p.get("v")) and (_score(_param_words(p), stems) or p.get("m")):
                values.append(p)
    for p in values[:3]:
        line = f"-{p.get('n')}: " + ", ".join(str(v) for v in _as_items(p.get("v"))[:16])
        if used + len(line) + 1 > max_chars:
            break
        lines.append(line)
        used += len(line) + 1
    outputs = _as_dicts(meta.get("output"))
    noun = name.split("-", 1)[-1].lower()

    def kinship(out):          # Get-Process: System.Diagnostics.Process before ...ProcessModule
        last = re.split(r"[.#/]", str(out.get("type", "")).lower())[-1]
        return 0 if last in (noun, "msft_" + noun) else 1 if noun in last else 2
    outputs.sort(key=kinship)
    for out in outputs[:1]:
        props = [str(x) for x in _as_items(out.get("props")) if x]
        useful = {p.lower(): i for i, p in enumerate(_USEFUL_PROPS)}
        order = _rank(props, stems, key=lambda x: x, keep=lambda x: False)
        relevant = [props[i] for i in order if _score(props[i], stems)][:8]
        common = sorted((p for p in props if p.lower() in useful and p not in relevant), key=lambda p: useful[p.lower()])
        picked = list(dict.fromkeys(relevant + common + props))[:14]
        tname = str(out.get("type", "")).split("#")[-1].split("/")[-1]
        line = f"Output: {tname} with properties " + ", ".join(picked)
        room = max_chars - used - 1
        if room > 60:
            lines.append(line if len(line) <= room else line[:room].rsplit(",", 1)[0])
    return "\n".join(lines)


def format_native(res, text, keywords=(), max_chars=1200):
    head = f"## {res.name} (program: {res.path})"
    lines = [ln.rstrip() for ln in (text or "").splitlines() if ln.strip()]
    if not lines:
        return head
    stems = _stems(keywords)
    budget = max_chars - len(head) - 1
    keep = set(range(min(4, len(lines))))
    order = list(keep) + [i for i in _rank(lines, stems, key=lambda x: x) if i not in keep]
    chosen, used = set(), 0
    for i in order:
        line = re.sub(r"\s{3,}", "  ", lines[i].strip())[:160]
        if used + len(line) + 1 > budget:
            continue
        chosen.add(i)
        used += len(line) + 1
    body = [re.sub(r"\s{3,}", "  ", lines[i].strip())[:160] for i in sorted(chosen)]
    return "\n".join([head] + body)


def _pe_subsystem(path):
    """The PE optional header's Subsystem (2 = window program, 3 = console), or None."""
    try:
        with open(path, "rb") as fh:
            head = fh.read(4096)
            if head[:2] != b"MZ" or len(head) < 0x40:
                return None
            off = int.from_bytes(head[0x3C:0x40], "little")
            if off + 24 + 70 > len(head):
                fh.seek(off)
                head = b"\0" * off + fh.read(24 + 72)
            if head[off:off + 4] != b"PE\0\0":
                return None
            return int.from_bytes(head[off + 24 + 68:off + 24 + 70], "little")
    except OSError:
        return None


def _decode_console(data):
    if not data:
        return ""
    if data[:2] in (b"\xff\xfe", b"\xfe\xff") or (len(data) > 4 and data[1:2] == b"\0" and data[3:4] == b"\0"):
        return data.decode("utf-16", "replace")
    try:
        return data.decode("utf-8")
    except UnicodeDecodeError:
        pass
    cp = 0
    if WINDOWS:
        try:
            import ctypes
            cp = ctypes.windll.kernel32.GetOEMCP()
        except (OSError, AttributeError):
            cp = 0
    try:
        return data.decode(f"cp{cp}" if cp else "cp437", "replace")
    except LookupError:
        return data.decode("latin-1", "replace")


def _run_help(path):
    """`program /?` with no input, no window and a short timeout."""
    try:
        proc = subprocess.run([path, "/?"], stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.STDOUT, timeout=NATIVE_HELP_TIMEOUT, creationflags=CREATE_NO_WINDOW)
    except (OSError, subprocess.SubprocessError):
        return ""
    text = _decode_console(proc.stdout).replace("\r\n", "\n").replace("\r", "\n")
    return text[:6000] if len(text.strip()) > 20 else ""


# -- command line clean-up -------------------------------------------------------------------

def clean_ps_command(value):
    """Normalise what the model put in "command" into one line of PowerShell: fences, a copied
    `PS C:\\>` prompt and comment lines are removed; lines are joined with "; " (Windows
    PowerShell 5.1 has no &&), continuation lines (` at the end, a pipe, an open brace) with a
    space. None of the bash fix-ups (find's \\;) apply."""
    if isinstance(value, list):
        value = "\n".join(str(v).strip() for v in value if str(v).strip())
    if not isinstance(value, str):
        return ""
    text = value.strip()
    fence = re.match(r"^```[A-Za-z0-9]*\s*(.*?)\s*```$", text, re.S)
    if fence:
        text = fence.group(1)
    lines = []
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        lines.append(re.sub(r"^PS(?: [^>]*)?>\s*", "", line))
    if not lines:
        return ""
    joined = lines[0]
    for line in lines[1:]:
        if joined.endswith("`"):
            joined = joined[:-1].rstrip() + " " + line
        elif joined.endswith(("|", "{", "(", ",", ";")) or line.startswith(("|", "}", ")")):
            joined = joined + " " + line
        else:
            joined = joined + "; " + line
    text = joined.strip()
    if len(text) >= 2 and text[0] == "`" and text[-1] == "`" and text.count("`") == 2:
        text = text[1:-1].strip()
    while text.endswith(";"):
        text = text[:-1].rstrip()
    return text


def parse_generation_ps(text):
    """(command, note) from a generator reply."""
    data = parse_json_reply(text)
    if data is None:
        return clean_ps_command(text), ""
    command = clean_ps_command(data.get("command", ""))
    note = data.get("note") or data.get("explanation") or data.get("reason") or ""
    note = re.sub(r"\s+", " ", str(note)).strip()
    return command, note[:200]


# -- the pipeline -----------------------------------------------------------------------------

def _ground(text, plan, cfg, ps, sug, cwd):
    cmds = [c.strip() for c in _as_list(plan.get("commands")) if isinstance(c, str)]
    cmds = [c for c in cmds if _NAME_RE.match(c)][:3]
    keywords = [k.strip() for k in _as_list(plan.get("keywords")) if isinstance(k, str) and k.strip()][:4]
    sug.keywords = keywords
    if not ps.available:
        return ""
    found, missing = [], []
    for c in cmds:
        res = ps.resolve(c, cwd)
        if res is None:
            missing.append(c)
        elif res.name.lower() not in (r.name.lower() for r in found):
            found.append(res)
    lowered = text.lower()
    sug.not_installed = [c for c in missing if len(c) > 2 and c.lower() not in lowered]
    # Verb-Noun matches from the inventory only when the planner's guesses are thin (as in bash).
    if keywords and len(found) < 2 and cfg.max_excerpts > len(found):
        for name, _score_ in ps.apropos(keywords, exclude={r.name for r in found} | set(cmds), limit=2):
            res = ps.resolve(name, cwd)
            if res is not None and len(found) < cfg.max_excerpts:
                found.append(res)
    found = found[:cfg.max_excerpts]
    rank_words = keywords + [r.name for r in found]
    excerpts = ps.excerpts(found, rank_words, cfg.excerpt_chars) if found else {}
    parts, total = [], 0
    for res in found:
        block = excerpts.get(res.name) or f"## {res.name} (exists here; no description)"
        if total + len(block) > cfg.context_chars:
            room = cfg.context_chars - total
            if room < 200:
                break
            block = block[:room].rsplit("\n", 1)[0]
        parts.append(block)
        total += len(block) + 2
        sug.candidates.append(res.name)
    if sug.not_installed:
        parts.append("Not available on this machine (use a PowerShell cmdlet or an installed program instead): "
                     + ", ".join(sug.not_installed))
    reference = "\n\n".join(parts)
    sug.reference_chars = len(reference)
    return reference


def _retry_reference(ps, check, keywords, cfg, cwd):
    """Excerpts of the cmdlets a retry is pointed to (not already shown in the reference)."""
    resolved = []
    for name in check.alternatives:
        res = ps.resolve(name, cwd)
        if res is not None and res.kind in ("cmdlet", "function"):
            resolved.append(res)
    if not resolved:
        return ""
    budget = max(400, cfg.excerpt_chars // 2)
    excerpts = ps.excerpts(resolved, list(keywords) + [r.name for r in resolved], budget)
    return "\n\n".join(excerpts[r.name] for r in resolved if excerpts.get(r.name))


def _warnings(command, check):
    warnings = classify_powershell(command)
    if check is None or not check.available:
        return warnings
    for name in check.missing:
        warnings.append(("caution", _("'{name}' is not installed on this system (or not on PATH).", name=name)))
    for cmd, param, _valid in check.bad_params:
        warnings.append(("caution", _("{name} has no parameter -{parameter}.", name=cmd, parameter=param)))
    for cmd, param, matches in check.ambiguous:
        warnings.append(("caution", _("{name}: the parameter -{parameter} is ambiguous ({matches}).",
                                      name=cmd, parameter=param, matches=", ".join("-" + m for m in matches))))
    for cmd, param in check.duplicates:
        warnings.append(("caution", _("{name}: the parameter -{parameter} is given more than once.",
                                      name=cmd, parameter=param)))
    for cmd, param in check.no_value:
        warnings.append(("caution", _("{name}: the parameter -{parameter} needs a value.", name=cmd, parameter=param)))
    if check.errors:
        warnings.append(("caution", _("The command has a syntax error: {error}", error=check.errors[0]["message"])))
    return warnings


def suggest_powershell(text, cfg, client, cwd=None, ps_exe=None, search_path=None, ps=None, retry=True):
    """A Suggestion with one PowerShell command line. Raises ModelError.
    ps: a PowerShell object to use (tests, evals); retry=False skips the corrective call."""
    sug = Suggestion()
    started = time.monotonic()
    cwd = cwd or os.getcwd()
    own = ps is None
    if own:
        ps = PowerShell(ps_exe, cache_dir=os.path.join(cfg.resolved_cache_dir(), "powershell"),
                        search_path=search_path, cwd=cwd)
    try:
        ps.start()                       # PowerShell starts up while the model plans / generates
        reference = ""
        if cfg.pipeline == "two-call" and ps.available:    # nothing to ground in: no planning call
            t = time.monotonic()
            plan_reply = client.chat(prompts.ps_plan_messages(text), max_tokens=120)
            sug.calls += 1
            sug.timings["plan"] = time.monotonic() - t
            t = time.monotonic()
            reference = _ground(text, parse_json_reply(plan_reply.text) or {}, cfg, ps, sug, cwd)
            sug.timings["ground"] = time.monotonic() - t
        t = time.monotonic()
        host = ps.host_name()
        edition = ps.edition()
        if time.monotonic() - t > 0.01:
            sug.timings["ground"] = sug.timings.get("ground", 0.0) + time.monotonic() - t
        t = time.monotonic()
        messages = prompts.ps_gen_messages(text, reference, host=host, edition=edition)
        reply = client.chat(messages)
        sug.calls += 1
        sug.timings["generate"] = time.monotonic() - t
        command, note = parse_generation_ps(reply.text)
        sug.first_command = command
        check = None
        if command:
            t = time.monotonic()
            check = ps.check(command, cwd)
            sug.timings["check"] = time.monotonic() - t
            if check.problems and retry:
                t = time.monotonic()
                extra = _retry_reference(ps, check, sug.keywords, cfg, cwd)
                sug.timings["check"] += time.monotonic() - t
                t = time.monotonic()
                reply2 = client.chat(prompts.ps_retry_messages(messages, reply.text, check.problems, extra))
                sug.calls += 1
                sug.retried = True
                sug.timings["retry"] = time.monotonic() - t
                command2, note2 = parse_generation_ps(reply2.text)
                if command2:
                    command, note = command2, note2 or note
                    if command != sug.first_command:
                        t = time.monotonic()
                        check = ps.check(command, cwd)
                        sug.timings["check"] += time.monotonic() - t
        sug.command = command
        sug.note = note
        if command:
            sug.missing = list(check.missing) if check else []
            sug.warnings = _warnings(command, check)
    finally:
        if own:
            ps.close()
    sug.timings["total"] = time.monotonic() - started
    return sug


# -- `why` ------------------------------------------------------------------------------------

# Exit code 1 of these means "nothing found / different", not a failure (model-facing text).
_STATUS_1 = {
    "findstr": ("no line matched the pattern", False),
    "find": ("no line contained the string", False),
    "fc": ("the files differ", True),
    "comp": ("the files differ", True),
    "where": ("no file matched (the program is not on PATH or not in that folder)", False),
    "ping": ("no reply came back (the host did not answer, or the name could not be resolved)", True),
}
_NTSTATUS = {
    -1073741510: "0xC000013A: the program was interrupted with Ctrl+C (or the console window was closed)",
    -1073741819: "0xC0000005: the program crashed (access violation)",
    -1073741515: "0xC0000135: a DLL the program needs was not found (a missing runtime or a broken install)",
    -1073740791: "0xC0000409: the program stopped itself after detecting an error (fail fast / stack buffer overrun)",
    -1073741571: "0xC00000FD: the program crashed (stack overflow)",
    -1073741676: "0xC0000094: the program crashed (division by zero)",
    -1073741795: "0xC000001D: the program crashed (illegal instruction)",
    -1073741801: "0xC0000017: not enough memory",
}
_WINDOWS_CODES = {
    9009: "Exit code 9009: cmd.exe did not recognize the command (not installed, or not on PATH).",
    740: "Exit code 740: the program needs administrator rights (run it from an administrator PowerShell).",
    1223: "Exit code 1223: the operation was cancelled by the user (for example the UAC prompt was declined).",
    3010: "Exit code 3010: success; a restart is needed to finish.",
    1603: "Exit code 1603: Windows Installer reported a fatal error during the installation.",
    1060: "Exit code 1060: the service does not exist (no installed service has that name).",
    -1978335212: "Exit code -1978335212 (0x8A150014): winget found no package matching the request.",
    -1978335189: "Exit code -1978335189 (0x8A15002B): winget found no applicable update (already up to date).",
}
# Error-record ids (language independent: they stay English on a Turkish Windows).
_ERROR_NOTES = [
    (r"CommandNotFoundException",
     "PowerShell did not find the command: it is not a cmdlet, function, script or program on PATH "
     "(not installed, or mistyped)."),
    (r"PSSecurityException|about_Execution_Policies",
     "The execution policy blocks running script files (about_Execution_Policies); the script itself was not run."),
    (r"ItemNotFoundException|PathNotFound",
     "The path does not exist (ItemNotFoundException); the cmdlet itself is installed and ran."),
    (r"NoProcessFoundForGivenName",
     "No process with that name is running (NoProcessFoundForGivenName); the cmdlet itself works."),
    (r"NoServiceFoundForGivenName", "There is no service with that name (NoServiceFoundForGivenName)."),
    (r"NamedParameterNotFound",
     "The cmdlet has no parameter with that name (NamedParameterNotFound); the cmdlet itself exists."),
    (r"AmbiguousParameter", "The abbreviated parameter name matches several parameters (AmbiguousParameter)."),
    (r"MissingArgument", "A parameter was given without its value (MissingArgument)."),
    (r"PositionalParameterNotFound",
     "The cmdlet got an extra argument it does not take (PositionalParameterNotFound); a path with spaces "
     "needs quotes."),
    (r"ParameterArgumentValidationError|ParameterArgumentTransformationError|CannotConvertArgument",
     "A parameter value is not valid for that parameter."),
    (r"ParseException|ParserError|MissingEndCurlyBrace|UnexpectedToken|InvalidEndOfLine|MissingExpression",
     "The command line has a PowerShell syntax error, so nothing in it ran."),
    (r"UnauthorizedAccessException|PermissionDenied|UnauthorizedAccess",
     "Access was denied: it needs other permissions or an administrator PowerShell."),
    (r"RemoveFileSystemItemIOError|IOException",
     "Windows could not change the item; often another program has the file open."),
    (r"InvokeMethodOnNull", "A method was called on a $null value (a variable or property is empty)."),
    (r"WebException|HttpResponseException|WebCmdletWebResponseException",
     "The web request failed (see the HTTP status or the network error in the output)."),
]


def status_note_powershell(command, status, output=""):
    """A fact about the status for the model: Windows exit codes that are not failures,
    NTSTATUS crash codes, and what the error record's id means."""
    s = str(status if status is not None else "").strip().lower()
    output = output or ""
    if s in ("error", ""):
        if not output.strip():
            return "" if s == "" else "PowerShell reported an error record; its text is not available."
        for pattern, note in _ERROR_NOTES:
            if re.search(pattern, output):
                return note
        return ""
    try:
        code = int(s, 0) if s.startswith(("0x", "-0x")) else int(s)
    except ValueError:
        return ""
    if code > 0x7FFFFFFF:
        code -= 1 << 32                         # unsigned form of an NTSTATUS (3221225786)
    names = command_names(command)
    last = names[-1] if names else ""
    if code in _NTSTATUS:
        return f"Exit code {code} = {_NTSTATUS[code]}."
    if code in _WINDOWS_CODES:
        return _WINDOWS_CODES[code]
    if "robocopy" in names:
        if 0 <= code <= 7:
            meaning = {0: "there was nothing to copy (everything was up to date)", 1: "files were copied"}.get(code)
            if meaning is None:
                parts = (["files were copied"] if code & 1 else []) + \
                    (["extra files are at the destination"] if code & 2 else []) + \
                    (["some files differ (mismatched)"] if code & 4 else [])
                meaning = ", ".join(parts)
            return (f"Exit code {code}: robocopy finished successfully: {meaning}. That is not an error: robocopy "
                    "exit codes 0 to 7 mean success (0 nothing to copy, 1 files copied, 2 extra files at the "
                    "destination, 4 mismatched files, sums of these); only 8 or more is a failure.")
        return f"Exit code {code}: robocopy exit codes of 8 or more mean some files or folders could not be copied."
    if code == 1 and last in _STATUS_1:
        meaning, with_output = _STATUS_1[last]
        if with_output or not output.strip():
            return (f"Exit code 1: {last} returns 1 when {meaning}. That is an answer, not an error; "
                    f"{last} itself is installed and ran.")
    return ""


_PARAM_ERROR_RE = re.compile(r"NamedParameterNotFound|AmbiguousParameter|MissingArgument|"
                             r"PositionalParameterNotFound|ParameterArgumentValidationError|ParameterBindingException")


def explain_powershell(command, status, output, cfg, client, ps_exe=None, search_path=None, ps=None):
    """Like nlsh.explain.explain for a command that failed in PowerShell: dict(cause, fix,
    command, seconds). status: an exit code, or "error" (a PowerShell error record; output is
    its text). Raises ModelError."""
    from .explain import tail_text
    output = tail_text(output)
    note = status_note_powershell(command, status, output)
    own = ps is None
    if own:
        ps = PowerShell(ps_exe, cache_dir=os.path.join(cfg.resolved_cache_dir(), "powershell"),
                        search_path=search_path)
    try:
        reference = ""
        if _PARAM_ERROR_RE.search(output) and ps.available:
            m = re.search(r"\[([A-Za-z]+-[A-Za-z0-9]+)\]", output) or re.search(r"^([A-Za-z]+-[A-Za-z0-9]+) :", output, re.M)
            name = m.group(1) if m else next((n for n in command_names(command) if "-" in n), "")
            res = ps.resolve(name) if name else None
            if res is not None and res.kind in ("cmdlet", "function"):
                words = re.findall(r"[A-Za-z][A-Za-z-]{3,}", output)[:12]
                reference = ps.excerpts([res], words, min(900, cfg.excerpt_chars)).get(res.name, "")
        host = ps.host_name(wait=False) if ps.available else prompts.PS_HOST_DEFAULT
    finally:
        if own:
            ps.close()
    start = time.monotonic()
    reply = client.chat(prompts.ps_explain_messages(command, status, output, reference, note=note, host=host),
                        max_tokens=220)
    seconds = time.monotonic() - start
    data = parse_json_reply(reply.text) or {}
    cause = re.sub(r"\s+", " ", str(data.get("cause") or "")).strip()
    fix = re.sub(r"\s+", " ", str(data.get("fix") or "")).strip()
    fixed = clean_ps_command(data.get("command") or "")
    if fixed.strip() == command.strip():
        fixed = ""
    if not cause and not fix and reply.text and not data:
        cause = re.sub(r"\s+", " ", reply.text).strip()[:300]
    return {"cause": cause, "fix": fix, "command": fixed, "seconds": seconds}
