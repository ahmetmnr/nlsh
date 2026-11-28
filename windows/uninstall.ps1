<#
.SYNOPSIS
    Removes the per-user nlsh installation.

.DESCRIPTION
    Runs the uninstaller written in Python (python -m nlsh.winsetup uninstall): it removes
    %LOCALAPPDATA%\Programs\nlsh (the program and the commands), its PATH entry, the nlsh blocks in the
    PowerShell profiles (nothing else in those files), the Start-menu shortcut, the pending reminders
    (after a question), a running keep-awake helper and the cache. The configuration (%APPDATA%\nlsh)
    and the state stay unless -Purge; the voice engine (%LOCALAPPDATA%\nlsh-voice) only goes with -Purge
    and after its own question.

        powershell -ExecutionPolicy Bypass -File .\windows\uninstall.ps1

.PARAMETER Yes
    Answer yes to the questions (not to deleting the voice engine).
.PARAMETER Purge
    Also delete the configuration and the state (undo journal, reminders).
.PARAMETER InstallDir
    The folder given to install.ps1 -InstallDir.
.PARAMETER BinDir
    The folder given to install.ps1 -BinDir.
#>
[CmdletBinding()]
param(
    [switch]$Yes,
    [switch]$Purge,
    [string]$InstallDir,
    [string]$BinDir
)

Set-StrictMode -Version 2

function Test-NlshPython([string]$Exe, [string[]]$Pre) {
    $ErrorActionPreference = 'Continue'
    try {
        $out = @(& $Exe @Pre -c "import sys; print(sys.executable); print('%d.%d' % sys.version_info[:2])" 2>$null)
    } catch {
        return $null
    }
    if ($LASTEXITCODE -ne 0 -or $out.Count -lt 2) { return $null }
    try { $ver = [version]([string]$out[-1]).Trim() } catch { return $null }
    if ($ver -lt [version]'3.11') { return $null }
    $path = ([string]$out[-2]).Trim()
    if (-not $path -or -not (Test-Path -LiteralPath $path -PathType Leaf)) { return $null }
    return $path
}

function Find-NlshPython([string]$Recorded) {
    if ($Recorded -and (Test-Path -LiteralPath $Recorded -PathType Leaf)) {
        $p = Test-NlshPython $Recorded @()
        if ($p) { return $p }
    }
    $py = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    if ($py) {
        foreach ($v in @('-3', '-3.14', '-3.13', '-3.12', '-3.11')) {
            $p = Test-NlshPython $py.Source @($v)
            if ($p) { return $p }
        }
    }
    foreach ($name in @('python.exe', 'python3.exe')) {
        foreach ($c in @(Get-Command $name -CommandType Application -All -ErrorAction SilentlyContinue)) {
            $p = Test-NlshPython $c.Source @()
            if ($p) { return $p }
        }
    }
    return $null
}

$base = if ($InstallDir) { $InstallDir } else { Join-Path $env:LOCALAPPDATA 'Programs\nlsh' }
$recorded = $null
$record = Join-Path $base 'app\nlsh-python.txt'
if (Test-Path -LiteralPath $record) {
    $recorded = (Get-Content -LiteralPath $record -TotalCount 1 -Encoding UTF8 -ErrorAction SilentlyContinue)
    if ($recorded) { $recorded = ([string]$recorded).Trim() }
}
$python = Find-NlshPython $recorded
if (-not $python) {
    $lang = (Get-UICulture).TwoLetterISOLanguageName
    if ($env:NLSH_LANG -match '^(en|tr)') { $lang = $Matches[1] }
    if ($lang -eq 'tr') {
        Write-Host "nlsh: Python 3.11 veya daha yenisi bulunamadı; kaldırma için de Python gerekir."
        Write-Host "nlsh: Python'u https://www.python.org/downloads/windows/ adresinden kurun ya da $base klasörünü ve PATH'teki girdisini elle silin."
    } else {
        Write-Host "nlsh: Python 3.11 or newer was not found; the uninstaller needs it too."
        Write-Host "nlsh: Install it from https://www.python.org/downloads/windows/, or delete $base and its PATH entry by hand."
    }
    exit 1
}

$root = Split-Path -Parent $PSScriptRoot
$pyArgs = @('-X', 'utf8', '-P', '-m', 'nlsh.winsetup', 'uninstall')
if ($Yes) { $pyArgs += '--yes' }
if ($Purge) { $pyArgs += '--purge' }
if ($InstallDir) { $pyArgs += @('--install-dir', $InstallDir) }
if ($BinDir) { $pyArgs += @('--bin-dir', $BinDir) }

$savedPythonPath = $env:PYTHONPATH
$env:PYTHONPATH = $root
# Not from inside the folder that is removed (a process's current folder cannot be deleted).
Push-Location -LiteralPath ([IO.Path]::GetTempPath())
try {
    & $python @pyArgs
    $rc = $LASTEXITCODE
} finally {
    Pop-Location -ErrorAction SilentlyContinue
    $env:PYTHONPATH = $savedPythonPath
}
exit $rc
