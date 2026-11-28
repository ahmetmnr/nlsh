# nlsh - natural language as a layer of the shell, level 1 (PowerShell integration, 0.7.0)
# Dot-sourced from the PowerShell profile (windows\install.ps1 adds the line):
#   . '<nlsh folder>\shell\nlsh.ps1'
# Windows PowerShell 5.1 and PowerShell 7, interactive console sessions only.
#
# How it works (user-facing text comes from the helper's message catalogue, through
# `nlsh shell-env --shell powershell`: one line of ASCII JSON, in the user's UI language):
#  * Enter is wrapped while it is PSReadLine's own AcceptLine (a custom Enter binding is
#    left alone). It looks at the line first: a sentence (two or more words, the first
#    one not a command, alias, function, program or keyword, nothing that is clearly
#    code) is not run; the helper turns it into a PowerShell command, which appears on a
#    new prompt line below the sentence. Enter runs it. PowerShell never parses the
#    sentence, so apostrophes (Turkish "Firefox'u kapat") and > need no quoting. A bare
#    sentence only ever becomes a command, never a desktop action.
#  * The hotkeys (powershell_hotkey, default Alt+Enter and Ctrl+Alt+Enter; a chord that
#    is already bound is left alone) do the same for any line.
#  * `nlsh <request>` / `ai <request>` first ask the desktop action selector
#    (auto_action). A command goes to a pending file and the helper queues a private key
#    chord (Ctrl+Shift+F24) in this console's input; at the next prompt PSReadLine reads
#    it and the chord's handler puts the pending command on the line.
#  * The prompt function is wrapped (the user's own prompt keeps its output and still
#    sees the right $? and $LASTEXITCODE). After a command fails it remembers the error
#    record or the exit code: for a command nlsh put on the line that reported an error,
#    the explanation comes at once (auto_explain); otherwise one dim hint line.
#    `why` (Turkish: `neden`) explains the last failure.
#  * Without PSReadLine, or with prefill = "read", there is no Enter wrapper and no
#    hotkey; `ai <request>` types the command into the console's own line editor (no
#    PSReadLine) or shows it and asks (prefill = "read").
# Nothing ever runs before Enter (or an explicit yes). The helper always gets the request
# in an environment variable (Windows PowerShell 5.1 mangles double quotes in native
# arguments). The settings JSON is cached (shell-env.cache in the runtime folder) under a
# key made of everything it depends on: nlsh's own files, both config files, the NLSH_*
# and locale variables and the display language; any change runs the helper again.
# This file is ASCII only: Windows PowerShell reads a file without a byte order mark in
# the ANSI code page.

if ($Host.Name -ne 'ConsoleHost') { return }
if ($PSVersionTable.PSVersion -lt [version]'5.1') { return }
if ([Console]::IsInputRedirected -or [Console]::IsOutputRedirected) { return }

# Interactive by its command line: not -NonInteractive, and no -Command / -File /
# -EncodedCommand (or bare command text) without -NoExit.
$__nlsh_interactive = & {
    $a = [Environment]::GetCommandLineArgs()
    if ($a.Count -le 1) { return $true }
    $noexit = $false
    for ($i = 1; $i -lt $a.Count; $i++) {
        $x = [string]$a[$i]
        if (-not ($x.StartsWith('-') -or $x.StartsWith('/'))) { return $noexit }
        $n = $x.TrimStart('-', '/').ToLowerInvariant()
        if ($n -eq '') { return $false }
        if ($n.Length -ge 4 -and 'noninteractive'.StartsWith($n)) { return $false }
        if ($n.Length -ge 3 -and 'noexit'.StartsWith($n)) { $noexit = $true; continue }
        if ($n -eq 'ea' -or ($n.Length -ge 8 -and 'encodedarguments'.StartsWith($n))) { $i++; continue }
        if ($n -eq 'cwa' -or 'command'.StartsWith($n) -or 'file'.StartsWith($n) -or $n -eq 'ec' -or
            'encodedcommand'.StartsWith($n) -or ($n.Length -ge 8 -and 'commandwithargs'.StartsWith($n))) {
            return $noexit
        }
        if ($n -eq 'ep' -or $n -eq 'if' -or $n -eq 'of' -or $n -eq 'wd' -or
            ($n.Length -ge 2 -and 'executionpolicy'.StartsWith($n)) -or 'windowstyle'.StartsWith($n) -or
            ($n.Length -ge 2 -and 'inputformat'.StartsWith($n)) -or 'outputformat'.StartsWith($n) -or
            ($n.Length -ge 6 -and 'configurationname'.StartsWith($n)) -or
            ($n.Length -ge 3 -and 'psconsolefile'.StartsWith($n)) -or 'version'.StartsWith($n) -or
            ($n.Length -ge 8 -and 'settingsfile'.StartsWith($n)) -or
            ($n.Length -ge 2 -and 'workingdirectory'.StartsWith($n)) -or
            ($n.Length -ge 3 -and 'custompipename'.StartsWith($n))) {
            $i++
        }
    }
    return $true
}
if (-not $__nlsh_interactive) { Remove-Variable -Name __nlsh_interactive; return }
Remove-Variable -Name __nlsh_interactive

# --- shared helpers (global: PSReadLine key handlers and the prompt call them) ---------

# printf-style "%s" placeholders, filled in order.
function global:__nlsh_fmt {
    $parts = ([string]$args[0]) -split '%s'
    $out = $parts[0]
    for ($i = 1; $i -lt $parts.Count; $i++) {
        $v = ''
        if ($i -lt $args.Count) { $v = [string]$args[$i] }
        $out += $v + $parts[$i]
    }
    return $out.Replace('%%', '%')
}

function global:__nlsh_color {
    return ($Host.UI.SupportsVirtualTerminal -and -not $env:NO_COLOR)
}

# One message line: __nlsh_say FORMAT [ARG...] (dim where the console shows colours).
function global:__nlsh_say {
    $msg = __nlsh_fmt @args
    $e = [char]27
    if (__nlsh_color) { $Host.UI.WriteLine("$e[2mnlsh: $msg$e[0m") }
    else { $Host.UI.WriteLine("nlsh: $msg") }
}

# Error records our own code added since $mark (the newest record before it) go again,
# so that $Error and the failure detection only see the user's commands.
function global:__nlsh_err_trim($mark) {
    for ($i = 0; $i -lt 32 -and $global:Error.Count -gt 0; $i++) {
        if ($null -ne $mark -and [object]::ReferenceEquals($global:Error[0], $mark)) { break }
        $global:Error.RemoveAt(0)
    }
}

function global:__nlsh_err_mark {
    if ($global:Error.Count -gt 0) { return $global:Error[0] }
    return $null
}

# One argument for a Windows command line (CommandLineToArgvW rules).
function global:__nlsh_quote([string]$a) {
    if ($a.Length -gt 0 -and $a.IndexOfAny([char[]]@([char]' ', [char]"`t", [char]'"')) -lt 0) { return $a }
    $b = [System.Text.StringBuilder]::new()
    [void]$b.Append('"')
    $n = 0
    foreach ($c in $a.ToCharArray()) {
        if ($c -eq [char]'\') { $n++; continue }
        if ($c -eq [char]'"') { [void]$b.Append([char]'\', 2 * $n + 1); [void]$b.Append('"'); $n = 0; continue }
        if ($n -gt 0) { [void]$b.Append([char]'\', $n); $n = 0 }
        [void]$b.Append($c)
    }
    if ($n -gt 0) { [void]$b.Append([char]'\', 2 * $n) }
    [void]$b.Append('"')
    return $b.ToString()
}

# python [-3] -X utf8 <root>\bin\nlsh ARGS..., as one command line.
function global:__nlsh_cmdline([string[]]$hargs) {
    $s = $global:__nlsh
    $parts = [System.Collections.Generic.List[string]]::new()
    for ($i = 1; $i -lt $s.py.Count; $i++) { $parts.Add((__nlsh_quote $s.py[$i])) }
    $parts.Add('-X'); $parts.Add('utf8'); $parts.Add((__nlsh_quote $s.helper))
    foreach ($x in $hargs) { $parts.Add((__nlsh_quote ([string]$x))) }
    return ($parts -join ' ')
}

# The PowerShell that asks (suggestions are grounded in it): --ps-exe.
function global:__nlsh_psexe {
    $s = $global:__nlsh
    if (-not $s.psexe) {
        try { $s.psexe = [Diagnostics.Process]::GetCurrentProcess().MainModule.FileName } catch { $s.psexe = $null }
        if (-not $s.psexe) {
            $name = 'powershell.exe'
            if ($PSVersionTable.PSEdition -eq 'Core') { $name = 'pwsh.exe' }
            $s.psexe = [IO.Path]::Combine($PSHOME, $name)
        }
    }
    return $s.psexe
}

# The helper on this console, nothing redirected (Python writes its own Unicode output;
# inside a PSReadLine key handler or the prompt, `& program` would lose its stderr).
# Returns the exit code. $envs: extra environment variables for the helper only.
# Ctrl+C: on Windows it does not interrupt Python while it waits for the model's answer
# (a blocking socket read), so this script ends the helper itself:
#  * $keys (inside a PSReadLine key handler): Ctrl+C is read as a key while the helper
#    works; other keys are dropped, as the helper drops keys typed while it thinks;
#  * otherwise Ctrl+C stops this function (PowerShell stops the pipeline) and the
#    finally block ends the helper.
function global:__nlsh_exec([string[]]$hargs, [hashtable]$envs, [bool]$keys = $false) {
    $s = $global:__nlsh
    $psi = [System.Diagnostics.ProcessStartInfo]::new()
    $psi.FileName = $s.py[0]
    $psi.Arguments = __nlsh_cmdline $hargs
    $psi.UseShellExecute = $false
    $loc = $ExecutionContext.SessionState.Path.CurrentFileSystemLocation
    if ($loc -and $loc.ProviderPath -and [IO.Directory]::Exists($loc.ProviderPath)) { $psi.WorkingDirectory = $loc.ProviderPath }
    $tcai = $null
    $rc = 1
    $p = $null
    try {
        if ($keys) { $tcai = [Console]::TreatControlCAsInput; [Console]::TreatControlCAsInput = $true }
        # The child inherits this process's environment: set for the start only. (Not
        # ProcessStartInfo.Environment: with two variables that differ only in case it fails.)
        $saved = @{}
        try {
            if ($envs) {
                foreach ($k in $envs.Keys) {
                    $saved[$k] = [Environment]::GetEnvironmentVariable($k)
                    [Environment]::SetEnvironmentVariable($k, [string]$envs[$k])
                }
            }
            $p = [System.Diagnostics.Process]::Start($psi)
        } finally {
            foreach ($k in $saved.Keys) { [Environment]::SetEnvironmentVariable($k, $saved[$k]) }
        }
        :wait while (-not $p.WaitForExit(50)) {
            if (-not $keys) { continue }
            while ([Console]::KeyAvailable) {
                $k = [Console]::ReadKey($true)
                if ($k.Key -eq [ConsoleKey]::C -and ($k.Modifiers -band [ConsoleModifiers]::Control)) { break wait }
            }
        }
        if ($p.HasExited) { $p.WaitForExit(); $rc = $p.ExitCode }
    } finally {
        if ($p -and -not $p.HasExited) {
            try { $p.Kill(); [void]$p.WaitForExit(2000) } catch { }
            $rc = 130
            # (the helper's transient "thinking" line)
            if (__nlsh_color) { [Console]::Write("`r$([char]27)[K") } else { [Console]::Write("`r" + (' ' * ([Console]::WindowWidth - 1)) + "`r") }
        }
        if ($null -ne $tcai) { try { [Console]::TreatControlCAsInput = $tcai } catch { } }
        if ($p) { $p.Dispose() }
    }
    return $rc
}

# The helper as an ordinary native command (& program): its output can be piped or
# captured like any program's (decoded as UTF-8), and $LASTEXITCODE is its exit code.
function global:__nlsh_invoke([string[]]$hargs, [hashtable]$envs) {
    $s = $global:__nlsh
    $saved = @{}
    if ($envs) {
        foreach ($k in $envs.Keys) {
            $saved[$k] = [Environment]::GetEnvironmentVariable($k)
            [Environment]::SetEnvironmentVariable($k, [string]$envs[$k])
        }
    }
    $enc = $null
    try {
        try { $enc = [Console]::OutputEncoding; [Console]::OutputEncoding = [System.Text.UTF8Encoding]::new($false) } catch { $enc = $null }
        $exe = $s.py[0]
        $pre = @()
        if ($s.py.Count -gt 1) { $pre = $s.py[1..($s.py.Count - 1)] }
        & $exe @pre -X utf8 $s.helper @hargs
    } finally {
        if ($null -ne $enc) { try { [Console]::OutputEncoding = $enc } catch { } }
        foreach ($k in $saved.Keys) { [Environment]::SetEnvironmentVariable($k, $saved[$k]) }
    }
}

function global:__nlsh_take_pending {
    $p = $global:__nlsh.pending
    if (-not [IO.File]::Exists($p)) { return $null }
    $t = [IO.File]::ReadAllText($p, [Text.Encoding]::UTF8)
    [IO.File]::Delete($p)
    return $t.TrimEnd([char[]]@([char]"`r", [char]"`n"))
}

# --- is this line a sentence? ---------------------------------------------------------
# Conservative: one line; two or more words, the second not an option; nothing that
# is clearly code (variables, pipes, &, ;, braces, parentheses, brackets, assignments,
# here-strings, strings with $ inside); the first word a plain word that is no alias,
# function, cmdlet, program or script (also with PowerShell's implicit Get- prefix) and
# no Verb-Noun. A keyword or a number first counts only when PowerShell cannot parse the
# line anyway ("switch to dark mode", "5 largest files"), as does an apostrophe right in
# the first word ("Firefox'u kapat").
function global:__nlsh_is_sentence([string]$line) {
    $s = $global:__nlsh
    if ($env:NLSH_DISABLE) { return $false }
    if ($line.IndexOf("`n") -ge 0) { return $false }
    if ($null -eq $s.word_rx) {
        $s.word_rx = [regex]::new("^\s*([\p{L}\p{N}_]+(?:-[\p{L}\p{N}_]+)*)('[\p{L}\p{N}]+)?\s+[^\s-]")
        $s.code_kinds = @{}
        foreach ($k in 'Variable', 'SplattedVariable', 'Pipe', 'AndAnd', 'OrOr', 'Ampersand', 'Semi', 'LCurly', 'RCurly',
                       'AtCurly', 'LParen', 'RParen', 'DollarParen', 'AtParen', 'LBracket', 'RBracket',
                       'HereStringExpandable', 'HereStringLiteral', 'LineContinuation') { $s.code_kinds[$k] = 1 }
        $s.keyword_flag = [int][System.Management.Automation.Language.TokenFlags]::Keyword
        $s.assign_flag = [int][System.Management.Automation.Language.TokenFlags]::AssignmentOperator
    }
    $m = $s.word_rx.Match($line)
    if (-not $m.Success) { return $false }
    $word = $m.Groups[1].Value
    $tokens = $null; $errors = $null
    [void][System.Management.Automation.Language.Parser]::ParseInput($line, [ref]$tokens, [ref]$errors)
    foreach ($t in $tokens) {
        if ($s.code_kinds.ContainsKey([string]$t.Kind)) { return $false }
        if (([int]$t.TokenFlags -band $s.assign_flag) -ne 0) { return $false }
        if ($t.Kind -eq 'StringExpandable' -and $t.NestedTokens) { return $false }
    }
    $first = $tokens[0]
    $kind = [string]$first.Kind
    if ($kind -eq 'Number' -or ([int]$first.TokenFlags -band $s.keyword_flag) -ne 0) {
        return ($null -ne $errors -and $errors.Count -gt 0)
    }
    if ($kind -ne 'Identifier' -and $kind -ne 'Generic') { return $false }
    if ($m.Groups[2].Success) { return $true }
    if (Get-Command -Name $word -ErrorAction Ignore) { return $false }
    if ($word.Contains('-')) {
        # A Verb-Noun that does not exist is a mistyped command: PowerShell's own error.
        if ($null -eq $s.verbs) {
            $s.verbs = @{}
            foreach ($v in @(Get-Verb)) { $s.verbs[[string]$v.Verb] = 1 }
        }
        return -not $s.verbs.ContainsKey($word.Split('-')[0])
    }
    if (Get-Command -Name "Get-$word" -ErrorAction Ignore) { return $false }
    return $true
}

# --- inside PSReadLine key handlers -------------------------------------------------------

# PSReadLine 2.1+ draws predictions after the cursor; they are switched off while the
# helper's lines and the new prompt are drawn (returns the source to restore).
function global:__nlsh_pred_off([string]$line) {
    $o = Get-PSReadLineOption
    if (-not $o.PSObject.Properties['PredictionSource']) { return $null }
    $src = [string]$o.PredictionSource
    if ($src -eq 'None' -or $src -eq '') { return $null }
    Set-PSReadLineOption -PredictionSource None
    [Microsoft.PowerShell.PSConsoleReadLine]::Replace(0, $line.Length, $line)
    return $src
}

# The sentence path (Enter on a sentence, or a hotkey): the helper's lines appear under
# the typed line, then a new prompt is drawn below them with the command on it.
function global:__nlsh_rewrite([string]$text, [bool]$accepted) {
    $s = $global:__nlsh
    $rl = [Microsoft.PowerShell.PSConsoleReadLine]
    $pred = $null
    $cmd = $null
    $drawn = $false
    try {
        try { $pred = __nlsh_pred_off $text } catch { $pred = $null }
        if ($accepted) { $rl::AddToHistory($text) }
        $rl::SetCursorPosition($text.Length)
        [Console]::Write("`n")
        if ([IO.File]::Exists($s.pending)) { [IO.File]::Delete($s.pending) }
        $null = __nlsh_exec @('suggest', '--shell', 'powershell', '--hotkey', '--pending', $s.pending,
                              '--text-env', 'NLSH_REQUEST', '--ps-exe', (__nlsh_psexe)) @{ NLSH_REQUEST = $text } $true
        $cmd = __nlsh_take_pending
        if ([Console]::CursorLeft -ne 0) { [Console]::Write("`n") }
        $s.in_handler = $true
        try { $rl::InvokePrompt($null, [Console]::CursorTop) } finally { $s.in_handler = $false }
        $drawn = $true
        $line = $null; $cur = 0
        $rl::GetBufferState([ref]$line, [ref]$cur)
        if ($cmd) {
            $rl::Replace(0, $line.Length, $cmd)
            $s.prefilled = $cmd
        } elseif ($accepted) {
            $rl::Replace(0, $line.Length, '')
        }
    } finally {
        if (-not $drawn) {
            $s.in_handler = $true
            try { $rl::InvokePrompt($null, [Console]::CursorTop) } catch { } finally { $s.in_handler = $false }
        }
        if ($pred) { try { Set-PSReadLineOption -PredictionSource $pred } catch { } }
    }
}

# Enter: a sentence is rewritten, anything else accepted as usual by the bound handler.
function global:__nlsh_enter_key {
    Set-StrictMode -Off
    $mark = __nlsh_err_mark
    try {
        $null = __nlsh_heal
        $line = $null; $cur = 0
        [Microsoft.PowerShell.PSConsoleReadLine]::GetBufferState([ref]$line, [ref]$cur)
        if (-not (__nlsh_is_sentence $line)) { return $false }
    } catch {
        __nlsh_err_trim $mark
        return $false
    }
    try { $null = __nlsh_rewrite $line $true } catch { } finally { __nlsh_err_trim $mark }
    return $true
}

function global:__nlsh_hotkey_key {
    Set-StrictMode -Off
    $mark = __nlsh_err_mark
    try {
        $line = $null; $cur = 0
        [Microsoft.PowerShell.PSConsoleReadLine]::GetBufferState([ref]$line, [ref]$cur)
        if ($line.Trim()) { $null = __nlsh_rewrite $line $false }
    } catch { } finally { __nlsh_err_trim $mark }
}

# The private chord queued by `ai`: the pending command becomes the line.
function global:__nlsh_prefill_key {
    Set-StrictMode -Off
    $mark = __nlsh_err_mark
    try {
        $cmd = __nlsh_take_pending
        if ($cmd) {
            $line = $null; $cur = 0
            [Microsoft.PowerShell.PSConsoleReadLine]::GetBufferState([ref]$line, [ref]$cur)
            [Microsoft.PowerShell.PSConsoleReadLine]::Replace(0, $line.Length, $cmd)
            $global:__nlsh.prefilled = $cmd
        }
    } catch { } finally { __nlsh_err_trim $mark }
}

# A chord as a comparable key: "Shift+Ctrl+F24" = "Ctrl+Shift+F24"; vi command-mode
# chords are listed as <...>.
function global:__nlsh_chord_key([string]$chord) {
    $c = $chord.Trim()
    $vi = ''
    if ($c.Length -gt 2 -and $c.StartsWith('<') -and $c.EndsWith('>')) { $vi = '<'; $c = $c.Substring(1, $c.Length - 2) }
    $seqs = [System.Collections.Generic.List[string]]::new()
    foreach ($seq in $c.Split(',')) {
        $p = $seq.Trim().ToLowerInvariant()
        $i = $p.LastIndexOf('+', [Math]::Max(0, $p.Length - 2))
        if ($i -gt 0) {
            $mods = $p.Substring(0, $i).Split('+')
            [Array]::Sort($mods)
            $seqs.Add((($mods -join '+') + '+' + $p.Substring($i + 1)))
        } else {
            $seqs.Add($p)
        }
    }
    if ($vi) { return '<' + ($seqs -join ',') + '>' }
    return ($seqs -join ',')
}

# The last key of a chord, for a quick first look at the bound chords.
function global:__nlsh_chord_tail([string]$chord) {
    $c = $chord.Trim().Trim('<', '>').ToLowerInvariant()
    $i = $c.LastIndexOf('+', [Math]::Max(0, $c.Length - 2))
    if ($i -ge 0) { return $c.Substring($i + 1) }
    return $c
}

# Key bindings: the prefill chord, Enter (only while it is PSReadLine's own accept
# function), the hotkeys (only chords nothing else uses). Run again when the edit mode
# changes (Set-PSReadLineOption -EditMode resets every binding).
function global:__nlsh_bind([object[]]$handlers) {
    $s = $global:__nlsh
    if ($s.mode -ne 'psrl') { return }
    $s.editmode = [string](Get-PSReadLineOption).EditMode
    if ($null -eq $handlers) { $handlers = @(Get-PSReadLineKeyHandler -Bound) }
    $tails = [System.Collections.Generic.List[string]]::new()
    foreach ($c in @('Enter', $s.chord) + @($s.hotkey)) { if ($c) { $tails.Add((__nlsh_chord_tail $c)) } }
    $bound = @{}
    foreach ($h in $handlers) {
        $k = ([string]$h.Key).TrimEnd('>')
        foreach ($t in $tails) {
            if ($k.EndsWith($t, [StringComparison]::OrdinalIgnoreCase)) { $bound[(__nlsh_chord_key ([string]$h.Key))] = [string]$h.Function; break }
        }
    }
    $m = $s.m
    $f = $bound[(__nlsh_chord_key $s.chord)]
    $s.chord_ok = $false
    if (-not $f -or $f -eq 'NlshPrefill') {
        try {
            Set-PSReadLineKeyHandler -Chord $s.chord -BriefDescription NlshPrefill -Description $m.key_prefill -ScriptBlock {
                param($key, $arg)
                __nlsh_prefill_key
            }
            $s.chord_ok = $true
        } catch { }
    }
    $slots = @(@{ key = 'enter'; vi = '' })
    if ($s.editmode -eq 'Vi') { $slots = @(@{ key = 'enter'; vi = 'Insert' }, @{ key = '<enter>'; vi = 'Command' }) }
    $s.enter = @()
    foreach ($slot in $slots) {
        $f = [string]$bound[$slot.key]
        $orig = $null
        if ($f -eq 'AcceptLine' -or $f -eq 'ValidateAndAcceptLine' -or $f -eq 'ViAcceptLine') { $orig = $f }
        elseif ($f -like 'Nlsh*AcceptLine') { $orig = $f.Substring(4) }
        if (-not $orig) { continue }
        $sb = [scriptblock]::Create(@"
param(`$key, `$arg)
`$done = `$false
try { `$done = (__nlsh_enter_key) -eq `$true } catch { }
if (-not `$done) { [Microsoft.PowerShell.PSConsoleReadLine]::$orig(`$key, `$arg) }
"@)
        $p = @{ Chord = 'Enter'; BriefDescription = "Nlsh$orig"; Description = $m.key_enter; ScriptBlock = $sb }
        if ($slot.vi) { $p.ViMode = $slot.vi }
        try { Set-PSReadLineKeyHandler @p; $s.enter += $slot.key } catch { }
    }
    $free = @(foreach ($c in @($s.hotkey)) {
        if (-not $c) { continue }
        $f = $bound[(__nlsh_chord_key $c)]
        if (-not $f -or $f -eq 'NlshRewriteLine') { $c }
    })
    $sb = { param($key, $arg) __nlsh_hotkey_key }
    if ($free.Count -gt 0) {
        try {
            Set-PSReadLineKeyHandler -Chord $free -BriefDescription NlshRewriteLine -Description $m.key_hotkey -ScriptBlock $sb
        } catch {
            foreach ($c in $free) {     # one bad chord in the setting must not cost the others
                try { Set-PSReadLineKeyHandler -Chord $c -BriefDescription NlshRewriteLine -Description $m.key_hotkey -ScriptBlock $sb } catch { }
            }
        }
    }
}

# Put the prompt wrapper back if a later line of the profile (oh-my-posh, starship...)
# replaced the prompt function; never wraps twice.
function global:__nlsh_heal {
    $s = $global:__nlsh
    $cur = ${function:prompt}
    if ($cur -and $cur.ToString().Contains('__nlsh_precmd')) { return }
    $s.prompt_orig = $cur
    Set-Item -Path function:global:prompt -Value $s.prompt_sb
}

# --- names ---------------------------------------------------------------------------------
# A module can provide ai / why / neden / nlsh without being imported yet (PowerShell
# imports it at the first use of the name). Looking for that costs ~40 ms per name, so it
# is done at the first use instead of at load: if a module has the name, nlsh's function
# goes away and the module's command runs, now and from then on.
function global:__nlsh_yield([string]$name) {
    $s = $global:__nlsh
    if ($s.checked.ContainsKey($name)) { return $false }
    $s.checked[$name] = 1
    $mine = Get-Item -Path "Function:\$name" -ErrorAction Ignore
    if (-not $mine) { return $false }
    $sb = $mine.ScriptBlock
    Remove-Item -Path "Function:\$name" -ErrorAction Ignore
    $other = @(Get-Command -Name $name -CommandType Alias, Function, Filter, Cmdlet -ErrorAction Ignore)
    if ($other.Count -gt 0) {
        [void]$s.own.Remove($name)
        __nlsh_set_why_cmd
        return $true
    }
    Set-Item -Path "function:global:$name" -Value $sb
    return $false
}

# The hint names `why` in English and `neden` in Turkish, whichever nlsh defined.
function global:__nlsh_set_why_cmd {
    $s = $global:__nlsh
    $s.why_cmd = 'nlsh why'
    foreach ($n in @([string]$s.cfg.why, 'why', 'neden')) {
        if ($s.own.ContainsKey($n)) { $s.why_cmd = $n; return }
    }
    if (-not $s.own.ContainsKey('nlsh') -and $s.own.ContainsKey('ai')) { $s.why_cmd = 'ai why' }
}

function global:__nlsh_is_own([string]$line) {
    $s = $global:__nlsh
    $w = $line.Trim()
    $i = $w.IndexOfAny([char[]]@([char]' ', [char]"`t"))
    if ($i -ge 0) { $w = $w.Substring(0, $i) }
    return $s.own.ContainsKey($w)
}

# --- after every command: failures, hints, auto-explain -----------------------------------

function global:__nlsh_error_text($err) {
    $t = ($err | Out-String -Width 400).Trim()
    $id = [string]$err.FullyQualifiedErrorId
    if ($id -and $t.IndexOf($id) -lt 0) {
        $t += "`n    + CategoryInfo          : " + [string]$err.CategoryInfo + "`n    + FullyQualifiedErrorId : " + $id
    }
    return $t
}

function global:__nlsh_explain_error([string]$cmd, $err) {
    $s = $global:__nlsh
    $tmp = [IO.Path]::Combine($s.rundir, "error.$PID")
    [IO.File]::WriteAllText($tmp, (__nlsh_error_text $err), [System.Text.UTF8Encoding]::new($false))
    try {
        $null = __nlsh_exec @('explain', '--shell', 'powershell', '--cmd-env', 'NLSH_CMD', '--status', 'error',
                              '--output-file', $tmp, '--ps-exe', (__nlsh_psexe)) @{ NLSH_CMD = $cmd }
    } finally {
        [IO.File]::Delete($tmp)
    }
}

function global:__nlsh_hint([string]$status) {
    $s = $global:__nlsh
    if (-not $s.cfg.failure_hint) { return }
    if ($status -eq 'error') { __nlsh_say $s.m.hint_error $s.why_cmd }
    else { __nlsh_say $s.m.hint $status $s.why_cmd }
}

function global:__nlsh_precmd_body([bool]$ok, [bool]$had, $code) {
    $s = $global:__nlsh
    if ($s.mode -eq 'psrl' -and [string](Get-PSReadLineOption).EditMode -ne $s.editmode) { $null = __nlsh_bind }
    $h = Get-History -Count 1
    $hid = 0
    if ($h) { $hid = $h.Id }
    if ($null -eq $s.seen_hid) { $s.seen_hid = $hid; return }
    # A pending command whose chord never arrived (another command ran since).
    if ($null -ne $s.inject_hid) {
        if (-not [IO.File]::Exists($s.pending)) { $s.inject_hid = $null }
        elseif ($hid -gt $s.inject_hid + 1) {
            $s.inject_hid = $null
            $lost = __nlsh_take_pending
            if ($lost) { __nlsh_say $s.m.not_placed $lost }
        }
    }
    if ($hid -eq $s.seen_hid) { return }      # nothing new ran (an empty line, Ctrl+C at the prompt)
    $s.seen_hid = $hid
    $pre = $s.prefilled
    $s.prefilled = $null
    if ($ok) { return }
    $err = $null
    if ($global:Error.Count -gt 0 -and -not [object]::ReferenceEquals($global:Error[0], $s.err_seen)) { $err = $global:Error[0] }
    $line = [string]$h.CommandLine
    if (__nlsh_is_own $line) { return }
    if ($null -ne $err) {
        $ex = $err.Exception
        if ($ex -is [System.Management.Automation.PipelineStoppedException] -or
            $ex -is [System.Management.Automation.CommandNotFoundException]) { return }    # Ctrl+C, a typo
        $status = 'error'
    } elseif ($had -and $null -ne $code -and [string]$code -ne '0' -and [string]$code -ne '-1073741510') {
        $status = [string]$code                                                          # (Ctrl+C: 0xC000013A)
    } else {
        return
    }
    $s.fail = @{ cmd = $line; status = $status; err = $err }
    if ($status -eq 'error' -and $s.cfg.auto_explain -and $pre -and $pre.Trim() -eq $line.Trim()) {
        __nlsh_explain_error $line $err
        return
    }
    __nlsh_hint $status
}

# Called first thing by the prompt wrapper; returns the $? the user's prompt should see.
function global:__nlsh_precmd([bool]$ok) {
    Set-StrictMode -Off
    $s = $global:__nlsh
    $v = Get-Variable -Name LASTEXITCODE -Scope Global -ErrorAction Ignore
    $had = $null -ne $v
    $code = $null
    if ($had) { $code = $v.Value }
    if ($s.in_handler) { return [bool]$s.last_ok }      # redrawn by our own key handler
    $mark = __nlsh_err_mark
    try {
        $null = __nlsh_precmd_body $ok $had $code
    } catch {
    } finally {
        __nlsh_err_trim $mark
        if ($had) { $global:LASTEXITCODE = $code }
        elseif (Test-Path -Path variable:global:LASTEXITCODE) { Remove-Variable -Name LASTEXITCODE -Scope Global -ErrorAction Ignore }
        $s.err_seen = __nlsh_err_mark
        $s.last_ok = $ok
    }
    return $ok
}

# --- why / neden ---------------------------------------------------------------------------

function global:__nlsh_why {
    Set-StrictMode -Off
    $s = $global:__nlsh
    $m = $s.m
    $f = $s.fail
    if (-not $f) { __nlsh_say $m.nothing; return }
    if ($f.status -eq 'error') { __nlsh_explain_error $f.cmd $f.err; return }
    __nlsh_say $m.last $f.status
    $Host.UI.WriteLine('    ' + $f.cmd)
    $null = __nlsh_exec @('check', '--shell', 'powershell', '--cmd-env', 'NLSH_CMD') @{ NLSH_CMD = $f.cmd }
    if (__nlsh_ask $m.rerun) {
        $out = [IO.Path]::Combine($s.rundir, "output.$PID")
        $lines = [System.Collections.Generic.List[string]]::new()
        $global:LASTEXITCODE = 0
        try {
            Invoke-Expression -Command $f.cmd 2>&1 | ForEach-Object {
                if ($_ -is [System.Management.Automation.ErrorRecord]) { $lines.Add([string]$_) }
                else { $lines.Add(($_ | Out-String -Width 300).TrimEnd()) }
                $_
            } | Out-Host
        } catch {
            $lines.Add([string]$_)
            $Host.UI.WriteErrorLine([string]$_)
        }
        $rc = [string]$global:LASTEXITCODE
        [IO.File]::WriteAllText($out, (($lines -join "`n") + "`n"), [System.Text.UTF8Encoding]::new($false))
        try {
            $null = __nlsh_exec @('explain', '--shell', 'powershell', '--cmd-env', 'NLSH_CMD', '--status', $rc,
                                  '--output-file', $out, '--ps-exe', (__nlsh_psexe)) @{ NLSH_CMD = $f.cmd }
        } finally {
            [IO.File]::Delete($out)
        }
    } else {
        $null = __nlsh_exec @('explain', '--shell', 'powershell', '--cmd-env', 'NLSH_CMD', '--status', $f.status,
                              '--no-output', '--ps-exe', (__nlsh_psexe)) @{ NLSH_CMD = $f.cmd }
    }
}

# y/N on the console (yes words of every UI language, from the helper).
function global:__nlsh_ask([string]$question) {
    $e = [char]27
    if (__nlsh_color) { $Host.UI.Write("$e[2mnlsh: $e[0m$e[1m$question$e[0m") }
    else { $Host.UI.Write("nlsh: $question") }
    $ans = $Host.UI.ReadLine()
    if ($null -eq $ans) { return $false }
    return $global:__nlsh.yes -contains $ans.Trim().ToLowerInvariant()
}

# --- no PSReadLine / prefill = "read": the command is offered, run only after a yes -------
function global:__nlsh_offer([string]$cmd) {
    $s = $global:__nlsh
    __nlsh_say $s.m.offer $cmd
    if (-not (__nlsh_ask $s.m.run_it)) { return }
    $t0 = [DateTime]::Now
    $mark = __nlsh_err_mark
    # (Inside this function: what the command does to the location, the environment and
    # files stays; variables it assigns do not. PowerShell has no way to run it at the
    # top level from here.)
    $global:LASTEXITCODE = 0
    $ok = $true
    try { Invoke-Expression -Command $cmd | Out-Host; $ok = $? } catch { $ok = $false; $Host.UI.WriteErrorLine([string]$_) }
    Add-History -InputObject ([pscustomobject]@{ CommandLine = $cmd; ExecutionStatus = 'Completed';
                                                 StartExecutionTime = $t0; EndExecutionTime = [DateTime]::Now })
    $rc = [string]$global:LASTEXITCODE
    $err = __nlsh_err_mark
    if ([object]::ReferenceEquals($err, $mark)) { $err = $null }
    if ($rc -ne '0') { $s.fail = @{ cmd = $cmd; status = $rc; err = $null } }
    elseif (-not $ok -and $err) { $s.fail = @{ cmd = $cmd; status = 'error'; err = $err } }
    else { return }
    if ($s.fail.status -eq 'error' -and $s.cfg.auto_explain) { __nlsh_explain_error $cmd $err }
    else { __nlsh_hint $s.fail.status }
}

# --- nlsh / ai ------------------------------------------------------------------------------
# `nlsh <request>` / `ai <request>`: a desktop action if the request is one (auto_action),
# otherwise a PowerShell command on the next prompt line. Subcommands go to the helper as
# they are (the word lists come from the helper itself: is_subcommand() in nlsh/cli.py).
function global:__nlsh_entry([string]$name, [object[]]$words, $inv) {
    Set-StrictMode -Off
    $s = $global:__nlsh
    $w = $s.words
    $a = @(foreach ($x in @($words)) { if ($null -ne $x) { [string]$x } })
    $first = ''
    if ($a.Count -gt 0) { $first = $a[0] }
    # (Set-PSReadLineOption -EditMode, even the same mode again, resets every key binding.)
    if ($s.mode -eq 'psrl') { $null = __nlsh_heal; $null = __nlsh_bind }
    if ($a.Count -eq 1 -and ($first -ceq 'why' -or $first -ceq 'neden')) { __nlsh_why; return }
    $sub = $false
    $voice = $false
    if ($first -eq '' -or $first.StartsWith('-') -or $w.always -ccontains $first) { $sub = $true }
    elseif ($w.conditional -ccontains $first) {
        if ($a.Count -eq 1 -or $a[1].StartsWith('-')) { $sub = $true; $voice = $w.voice -ccontains $first }
        elseif ($first -ceq 'shortcut' -and $w.shortcut_ops -ccontains $a[1]) { $sub = $true }
        elseif ($w.voice -ccontains $first -and $w.voice_ops -ccontains $a[1]) { $sub = $true }
    }
    $line = ''
    if ($inv -and $inv.Line) { $line = [string]$inv.Line }
    $iname = $name
    if ($inv -and $inv.InvocationName) { $iname = [string]$inv.InvocationName }
    $t = $line.Trim()
    $alone = $t -eq $iname -or $t.StartsWith($iname + ' ', [StringComparison]::OrdinalIgnoreCase) -or
             $t.StartsWith($iname + "`t", [StringComparison]::OrdinalIgnoreCase)
    # Typed at the prompt as a command of its own: the result goes to the next prompt line;
    # in a script, a pipeline or an assignment it is printed instead.
    $interactive = $inv -and [string]$inv.CommandOrigin -eq 'Runspace' -and $inv.PipelineLength -le 1 -and $alone
    $envs = @{ NLSH_PS_EXE = (__nlsh_psexe) }
    if ($sub) {
        if ($voice -and $interactive) {
            $rest = @()
            if ($a.Count -gt 1) { $rest = $a[1..($a.Count - 1)] }
            if ([IO.File]::Exists($s.pending)) { [IO.File]::Delete($s.pending) }
            $how = @(__nlsh_prefill_args)
            if ($how -contains '--inject') { $s.inject_hid = __nlsh_last_hid }
            __nlsh_invoke (@($first, '--pending', $s.pending) + $how + $rest) $envs
            __nlsh_after_pending
            return
        }
        __nlsh_invoke $a $envs
        return
    }
    # A sentence: the line as typed keeps what PowerShell would turn into something else
    # (10MB -> 10485760, $HOME -> its value); with quotes in it, the words are the text.
    $text = ($a -join ' ')
    if ($alone -and $t.Length -gt $iname.Length) {
        $raw = $t.Substring($iname.Length).Trim()
        if ($raw -and $raw -notmatch '[;|&(){}$@`"''#\r\n]') { $text = $raw }
    }
    $envs.NLSH_REQUEST = $text
    if (-not $interactive) {
        __nlsh_invoke @('suggest', '--print', '--auto', '--shell', 'powershell', '--text-env', 'NLSH_REQUEST',
                        '--ps-exe', (__nlsh_psexe)) $envs
        return
    }
    if ([IO.File]::Exists($s.pending)) { [IO.File]::Delete($s.pending) }
    $how = @(__nlsh_prefill_args)
    if ($how -contains '--inject') { $s.inject_hid = __nlsh_last_hid }
    $global:LASTEXITCODE = __nlsh_exec (@('suggest', '--auto', '--shell', 'powershell', '--pending', $s.pending) + $how +
                                        @('--text-env', 'NLSH_REQUEST', '--ps-exe', (__nlsh_psexe))) $envs
    __nlsh_after_pending
}

# How the pending command reaches the next prompt: the chord (PSReadLine), typed keys
# (the console's own line editor), or nothing (it is offered and asked about).
function global:__nlsh_prefill_args {
    $s = $global:__nlsh
    if ($s.mode -eq 'psrl' -and $s.chord_ok) { return @('--inject') }
    if ($s.mode -eq 'type') { return @('--inject-text') }
    return @()
}

function global:__nlsh_after_pending {
    $s = $global:__nlsh
    if ($s.mode -eq 'psrl' -and $s.chord_ok) { return }
    $s.inject_hid = $null
    $cmd = __nlsh_take_pending
    if ($cmd) { __nlsh_offer $cmd }
}

function global:__nlsh_last_hid {
    $h = Get-History -Count 1
    if ($h) { return $h.Id }
    return 0
}

# --- load --------------------------------------------------------------------------------
& {
    Set-StrictMode -Off
    $ErrorActionPreference = 'Continue'
    $mark = __nlsh_err_mark
    $root = [IO.Path]::GetDirectoryName([IO.Path]::GetDirectoryName($args[0]))     # <root>\shell\nlsh.ps1
    $old = $ExecutionContext.SessionState.PSVariable.GetValue('__nlsh')
    $reload = $old -is [hashtable]
    $helper = [IO.Path]::Combine($root, 'bin\nlsh')

    # Python: NLSH_PYTHON, the installer's nlsh-python.txt, the py launcher, python.exe.
    $py = $null
    if ($env:NLSH_PYTHON) { $py = @($env:NLSH_PYTHON) }
    if (-not $py) {
        $f = [IO.Path]::Combine($root, 'nlsh-python.txt')
        if ([IO.File]::Exists($f)) {
            $l = @([IO.File]::ReadAllLines($f, [Text.Encoding]::UTF8))
            if ($l.Count -gt 0) {
                $p = $l[0].Trim().Trim('"')
                if ($p -and [IO.File]::Exists($p)) { $py = @($p) }
            }
        }
    }
    if (-not $py) {
        $c = @(Get-Command -Name py.exe -CommandType Application -ErrorAction Ignore)
        if ($c.Count -gt 0) { $py = @($c[0].Source, '-3') }
    }
    if (-not $py) {
        foreach ($c in @(Get-Command -Name python.exe -CommandType Application -All -ErrorAction Ignore)) {
            if ($c.Source -notmatch '\\WindowsApps\\') { $py = @($c.Source); break }
        }
    }

    # Runtime files: pending command, error text for explanations, the settings cache.
    if ($env:XDG_RUNTIME_DIR -and [IO.Directory]::Exists($env:XDG_RUNTIME_DIR)) { $dir = [IO.Path]::Combine($env:XDG_RUNTIME_DIR, 'nlsh') }
    elseif ($env:LOCALAPPDATA) { $dir = [IO.Path]::Combine($env:LOCALAPPDATA, 'nlsh\run') }
    else { $dir = [IO.Path]::Combine([IO.Path]::GetTempPath(), 'nlsh') }
    try { [void][IO.Directory]::CreateDirectory($dir) } catch { }
    if (-not [IO.Directory]::Exists($dir)) { $dir = [IO.Path]::GetTempPath() }

    # Settings and messages: from the cache when nothing they depend on changed, else from
    # the helper, which then works while this script goes on.
    $key = $null
    $cache = [IO.Path]::Combine($dir, 'shell-env.cache')
    if ($py) {
        try {
            $kb = [System.Text.StringBuilder]::new()
            [void]$kb.Append('nlsh-ps 1|').Append(($py -join ' ')).Append('|').Append($helper).Append('|')
            [void]$kb.Append([Globalization.CultureInfo]::CurrentUICulture.Name)
            $pkg = [IO.Path]::Combine($root, 'nlsh')
            $files = [System.Collections.Generic.List[string]]::new()
            foreach ($n in '__init__.py', 'cli.py', 'config.py', 'console.py', 'i18n.py') { $files.Add([IO.Path]::Combine($pkg, $n)) }
            foreach ($n in [IO.Directory]::GetFiles($pkg, 'lang_*.py')) { $files.Add($n) }
            $user = $env:NLSH_CONFIG
            if (-not $user) {
                if ($env:XDG_CONFIG_HOME) { $user = [IO.Path]::Combine($env:XDG_CONFIG_HOME, 'nlsh\config.toml') }
                elseif ($env:APPDATA) { $user = [IO.Path]::Combine($env:APPDATA, 'nlsh\config.toml') }
            }
            $system = $env:NLSH_SYSTEM_CONFIG
            if (-not $system -and $env:PROGRAMDATA) { $system = [IO.Path]::Combine($env:PROGRAMDATA, 'nlsh\config.toml') }
            $usable = $true
            foreach ($n in @($user, $system)) {
                if (-not $n -or $n.Contains('~') -or $n.Contains('%')) { $usable = $false } else { $files.Add($n) }
            }
            foreach ($n in $files) {
                $fi = [IO.FileInfo]::new($n)
                [void]$kb.Append('|').Append($n).Append('=')
                if ($fi.Exists) { [void]$kb.Append($fi.Length).Append('@').Append($fi.LastWriteTimeUtc.Ticks) }
            }
            $vars = [Environment]::GetEnvironmentVariables()
            $names = [System.Collections.Generic.List[string]]::new()
            foreach ($n in $vars.Keys) {
                $n = [string]$n
                if ($n.StartsWith('NLSH_', [StringComparison]::OrdinalIgnoreCase) -or
                    @('LC_ALL', 'LC_MESSAGES', 'LANG', 'XDG_CONFIG_HOME', 'APPDATA', 'PROGRAMDATA') -contains $n) { $names.Add($n.ToUpperInvariant() + '=' + $vars[$n]) }
            }
            $names.Sort([StringComparer]::Ordinal)
            foreach ($n in $names) { [void]$kb.Append('|').Append($n) }
            if ($usable) { $key = $kb.ToString().Replace("`r", '\r').Replace("`n", '\n') }
        } catch { $key = $null }
    }
    # The cache: the key, then one line per value ("kind TAB name TAB value", lists joined
    # with U+001F), read back with plain string splits.
    $valid = { param($c) $c -and $c.messages -and $c.messages['hint'] -and $c.words -and $c.words.Count -gt 0 -and $c.chord }
    $cfg = $null
    if ($key -and [IO.File]::Exists($cache)) {
        try {
            $l = [IO.File]::ReadAllLines($cache, [Text.Encoding]::UTF8)
            if ($l.Count -gt 1 -and $l[0] -ceq $key) {
                $t = @{ messages = @{}; words = @{} }
                $us = [char]0x1f
                for ($i = 1; $i -lt $l.Count; $i++) {
                    $p = $l[$i].Split([char]"`t", 3)
                    if ($p.Count -ne 3) { continue }
                    $list = @()
                    if ($p[2]) { $list = $p[2].Split($us) }
                    if ($p[0] -eq 'm') { $t.messages[$p[1]] = $p[2] }
                    elseif ($p[0] -eq 'w') { $t.words[$p[1]] = $list }
                    elseif ($p[0] -eq 'a') { $t[$p[1]] = $list }
                    elseif ($p[0] -eq 'b') { $t[$p[1]] = $p[2] -eq '1' }
                    else { $t[$p[1]] = $p[2] }
                }
                if (& $valid $t) { $cfg = $t }
            }
        } catch { $cfg = $null }
    }
    $proc = $null
    if (-not $cfg -and $py -and [IO.File]::Exists($helper)) {
        try {
            $psi = [System.Diagnostics.ProcessStartInfo]::new()
            $psi.FileName = $py[0]
            $q = [System.Collections.Generic.List[string]]::new()
            for ($i = 1; $i -lt $py.Count; $i++) { $q.Add((__nlsh_quote $py[$i])) }
            foreach ($n in '-X', 'utf8', $helper, 'shell-env', '--shell', 'powershell') { $q.Add((__nlsh_quote $n)) }
            $psi.Arguments = $q -join ' '
            $psi.UseShellExecute = $false
            $psi.RedirectStandardOutput = $true
            $psi.StandardOutputEncoding = [System.Text.UTF8Encoding]::new($false)
            $proc = [System.Diagnostics.Process]::Start($psi)
            $reading = $proc.StandardOutput.ReadToEndAsync()
        } catch { $proc = $null }
    }

    # Meanwhile: old runtime files, PSReadLine and its key bindings, which names are free.
    if (-not $reload) {
        try {
            $limit = [DateTime]::Now.AddDays(-1)
            foreach ($x in [IO.Directory]::GetFiles($dir)) {
                $n = [IO.Path]::GetFileName($x)
                if (-not ($n.StartsWith('pending.') -or $n.StartsWith('error.') -or $n.StartsWith('output.') -or $n.StartsWith('.pending.'))) { continue }
                if ($n.EndsWith(".$PID") -or [IO.File]::GetLastWriteTime($x) -lt $limit) { [IO.File]::Delete($x) }
            }
        } catch { }
    }
    $psrl = $null -ne (Get-Module -Name PSReadLine)
    $bound = $null
    if ($psrl) { $bound = @(Get-PSReadLineKeyHandler -Bound) }
    # Aliases and functions (provider lookups), programs and scripts on PATH; for ai/why/
    # neden a program of that name counts unless it is nlsh's own launcher.
    $taken = @{
        nlsh = @(${alias:nlsh}, ${function:nlsh}); ai = @(${alias:ai}, ${function:ai})
        why = @(${alias:why}, ${function:why}); neden = @(${alias:neden}, ${function:neden})
    }
    $apps = @{}
    $exts = @{ '.ps1' = 1 }
    foreach ($e in ([string]$env:PATHEXT).Split(';')) { if ($e) { $exts[$e.ToLowerInvariant()] = 1 } }
    foreach ($d in ([string]$env:PATH).Split(';')) {
        $d = $d.Trim().Trim('"')
        if (-not $d) { continue }
        try {
            if (-not [IO.Directory]::Exists($d)) { continue }
            foreach ($n in 'ai', 'why', 'neden') {
                if ($apps.ContainsKey($n)) { continue }
                foreach ($f in [IO.Directory]::EnumerateFiles($d, "$n.*")) {
                    if ($exts.ContainsKey([IO.Path]::GetExtension($f).ToLowerInvariant())) { $apps[$n] = $f; break }
                }
            }
        } catch { }
    }

    if ($proc) {
        $json = $null
        try {
            # (a helper that hangs must not hang the shell's start)
            if ($reading.Wait(10000) -and $proc.WaitForExit(2000) -and $proc.ExitCode -eq 0) { $json = $reading.Result.Trim() }
            elseif (-not $proc.HasExited) { $proc.Kill() }
        } catch { $json = $null }
        if ($json) {
            try {
                $o = $json | ConvertFrom-Json
                $t = @{ messages = @{}; words = @{} }
                foreach ($p in $o.PSObject.Properties) {
                    $v = $p.Value
                    if ($p.Name -eq 'messages') { foreach ($q in $v.PSObject.Properties) { $t.messages[$q.Name] = [string]$q.Value } }
                    elseif ($p.Name -eq 'words') { foreach ($q in $v.PSObject.Properties) { $t.words[$q.Name] = @(foreach ($x in $q.Value) { [string]$x }) } }
                    elseif ($v -is [array]) { $t[$p.Name] = @(foreach ($x in $v) { [string]$x }) }
                    else { $t[$p.Name] = $v }
                }
                $cfg = $t
            } catch { $cfg = $null }
        }
    }
    if (-not (& $valid $cfg)) {
        # Without the helper nothing would work; this one line cannot come from its catalogue.
        $where = $helper
        if ($py) { $where = ($py -join ' ') + ' ' + $helper }
        $lang = [string]$env:NLSH_LANG
        if ($lang -ne 'en' -and $lang -ne 'tr') { $lang = [Globalization.CultureInfo]::CurrentUICulture.TwoLetterISOLanguageName }
        if ($lang -eq 'tr') {
            $i = [char]0x131
            $msg = "nlsh: yard${i}mc$i program " + [char]0xE7 + "al$i" + [char]0x15F + "mad$i ($where); PowerShell entegrasyonu y" +
                   [char]0xFC + 'klenmedi.'
        } else {
            $msg = "nlsh: the helper did not run ($where); PowerShell integration not loaded."
        }
        $Host.UI.WriteErrorLine($msg)
        __nlsh_err_trim $mark
        return
    }
    if ($proc -and $key) {
        try {
            $us = [string][char]0x1f
            $out = [System.Collections.Generic.List[string]]::new()
            $out.Add($key)
            foreach ($k in $cfg.Keys) {
                $v = $cfg[$k]
                if ($k -eq 'messages') { foreach ($q in $v.Keys) { $out.Add("m`t$q`t" + $v[$q]) } }
                elseif ($k -eq 'words') { foreach ($q in $v.Keys) { $out.Add("w`t$q`t" + ($v[$q] -join $us)) } }
                elseif ($v -is [bool]) { $out.Add("b`t$k`t" + [int]$v) }
                elseif ($v -is [array]) { $out.Add("a`t$k`t" + ($v -join $us)) }
                else { $out.Add("s`t$k`t" + [string]$v) }
            }
            # (A value with a tab or a line break in it is not cached.)
            if (-not (@($out | Select-Object -Skip 1) -match "`t.*`t.*[`t`r`n]")) {
                $tmp = "$cache.$PID"
                [IO.File]::WriteAllLines($tmp, $out, [System.Text.UTF8Encoding]::new($false))
                if ([IO.File]::Exists($cache)) { [IO.File]::Delete($cache) }
                [IO.File]::Move($tmp, $cache)
            }
        } catch { try { [IO.File]::Delete("$cache.$PID") } catch { } }
    }

    $s = @{}
    if ($reload) { foreach ($k in $old.Keys) { $s[$k] = $old[$k] } }
    $s.root = $root; $s.helper = $helper; $s.py = $py; $s.cfg = $cfg
    $s.m = $cfg.messages; $s.words = $cfg.words; $s.yes = @($cfg.yes); $s.chord = [string]$cfg.chord
    $s.hotkey = @($cfg.hotkey)
    $s.rundir = $dir
    $s.pending = [IO.Path]::Combine($dir, "pending.$PID")
    $s.word_rx = $null          # (the sentence test sets itself up at its first use)
    foreach ($k in 'verbs', 'prefilled', 'fail', 'seen_hid', 'inject_hid', 'err_seen', 'psexe', 'chord_ok', 'prompt_orig') {
        if (-not $s.ContainsKey($k)) { $s[$k] = $null }
    }
    if ($null -eq $s.last_ok) { $s.last_ok = $true }
    $s.in_handler = $false
    $s.checked = @{}
    if (-not $reload) { $s.err_seen = $mark }

    # How a pending command reaches the prompt.
    if ([string]$cfg.prefill -eq 'read') { $s.mode = 'offer' }
    elseif ($psrl) { $s.mode = 'psrl' }
    else { $s.mode = 'type' }

    # Names: nlsh unless an alias or a function that is not nlsh's has it; ai, why, neden
    # only if free (no alias, function, program or script other than nlsh's launcher).
    $isLauncher = {
        param($path)
        try {
            $full = [IO.Path]::GetFullPath($path)
            if ($full.StartsWith([IO.Path]::GetFullPath($root) + '\', [StringComparison]::OrdinalIgnoreCase)) { return $true }
            if (([IO.FileInfo]::new($full)).Length -gt 8192) { return $false }
            $text = [IO.File]::ReadAllText($full)
            return ($text -match '(?im)^\s*(rem|#|::)\s*nlsh launcher' -or $text -match '(?i)\\bin\\nlsh\b')
        } catch { return $false }
    }
    $free = {
        param($n)
        $alias, $fn = $taken[$n]
        if ($null -ne $alias) { return $false }
        if ($null -ne $fn -and -not $fn.ToString().Contains('__nlsh_')) { return $false }
        if ($apps.ContainsKey($n) -and -not (& $isLauncher $apps[$n])) { return $false }
        return $true
    }
    $s.own = @{}
    if (& $free 'nlsh') {
        function global:nlsh { if (__nlsh_yield 'nlsh') { & nlsh @args; return }; __nlsh_entry 'nlsh' $args $MyInvocation }
        $s.own['nlsh'] = 1
    }
    if (& $free 'ai') {
        function global:ai { if (__nlsh_yield 'ai') { & ai @args; return }; __nlsh_entry 'ai' $args $MyInvocation }
        $s.own['ai'] = 1
    }
    if (& $free 'why') {
        function global:why { if (__nlsh_yield 'why') { & why @args; return }; __nlsh_why }
        $s.own['why'] = 1
    }
    if (& $free 'neden') {
        function global:neden { if (__nlsh_yield 'neden') { & neden @args; return }; __nlsh_why }
        $s.own['neden'] = 1
    }

    $global:__nlsh = $s
    __nlsh_set_why_cmd

    # The prompt wrapper: its first statement takes $?; the user's prompt gets the same $?
    # (the last statement before the call sets it: an assignment is true, an ignored
    # Write-Error false; neither touches $Error or $LASTEXITCODE).
    $cur = ${function:prompt}
    if (-not ($cur -and $cur.ToString().Contains('__nlsh_precmd'))) { $s.prompt_orig = $cur }
    function global:prompt {
        $__nlsh_ok = $?
        $__nlsh_ok = __nlsh_precmd $__nlsh_ok
        $__nlsh_p = $global:__nlsh.prompt_orig
        if (-not $__nlsh_p) { $__nlsh_p = { "PS $($ExecutionContext.SessionState.Path.CurrentLocation)$('>' * ($NestedPromptLevel + 1)) " } }
        if ($__nlsh_ok) { $null = 0 } else { Write-Error -Message 'nlsh' -ErrorAction Ignore }
        & $__nlsh_p
        $global:__nlsh.err_seen = __nlsh_err_mark
    }
    $s.prompt_sb = ${function:prompt}
    if ($s.mode -eq 'psrl') { $null = __nlsh_bind $bound }
    __nlsh_err_trim $mark
} $PSCommandPath
