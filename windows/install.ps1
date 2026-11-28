<#
.SYNOPSIS
    Installs nlsh for the current user (no administrator rights needed).

.DESCRIPTION
    Finds Python 3.11 or newer (the Python launcher "py -3", then python.exe on PATH), then runs the
    installer written in Python (python -m nlsh.winsetup install), so that every message comes in your
    language. It copies nlsh to %LOCALAPPDATA%\Programs\nlsh\app, writes the commands nlsh.cmd and ai.cmd
    to %LOCALAPPDATA%\Programs\nlsh\bin and puts that folder on your PATH, creates
    %APPDATA%\nlsh\config.toml if it is missing, and asks before it adds nlsh to a PowerShell profile or
    changes the execution policy. Running it again updates the installation.

    Run it from the nlsh folder; under the default execution policy:
        powershell -ExecutionPolicy Bypass -File .\windows\install.ps1

.PARAMETER Yes
    Answer yes to the questions (the execution policy is still only changed after a typed yes).
.PARAMETER NoProfile
    Leave the PowerShell profiles alone.
.PARAMETER NoPath
    Leave the user PATH alone.
.PARAMETER NoSetup
    Do not offer to run "nlsh setup" at the end.
.PARAMETER InstallDir
    Another folder instead of %LOCALAPPDATA%\Programs\nlsh.
.PARAMETER BinDir
    Another folder for nlsh.cmd and ai.cmd (default: <InstallDir>\bin).
#>
[CmdletBinding()]
param(
    [switch]$Yes,
    [switch]$NoProfile,
    [switch]$NoPath,
    [switch]$NoSetup,
    [string]$InstallDir,
    [string]$BinDir
)

Set-StrictMode -Version 2

# A Python that really runs (the App Installer's python.exe in WindowsApps only points to the
# Microsoft Store) and is 3.11 or newer. Returns the absolute path of its python.exe.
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

function Find-NlshPython {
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

$python = Find-NlshPython
if (-not $python) {
    $lang = (Get-UICulture).TwoLetterISOLanguageName
    if ($env:NLSH_LANG -match '^(en|tr)') { $lang = $Matches[1] }
    if ($lang -eq 'tr') {
        Write-Host "nlsh: Python 3.11 veya daha yenisi bulunamadı (py -3, python.exe)."
        Write-Host "nlsh: Python'u https://www.python.org/downloads/windows/ adresinden kurun (ya da: winget install Python.Python.3.13), sonra bunu yeniden çalıştırın."
    } else {
        Write-Host "nlsh: Python 3.11 or newer was not found (py -3, python.exe)."
        Write-Host "nlsh: Install it from https://www.python.org/downloads/windows/ (or: winget install Python.Python.3.13), then run this again."
    }
    exit 1
}

$root = Split-Path -Parent $PSScriptRoot          # the folder that holds nlsh\ and windows\
$pyArgs = @('-X', 'utf8', '-P', '-m', 'nlsh.winsetup', 'install')
if ($Yes) { $pyArgs += '--yes' }
if ($NoProfile) { $pyArgs += '--no-profile' }
if ($NoPath) { $pyArgs += '--no-path' }
if ($NoSetup) { $pyArgs += '--no-setup' }
if ($InstallDir) { $pyArgs += @('--install-dir', $InstallDir) }
if ($BinDir) { $pyArgs += @('--bin-dir', $BinDir) }

$savedPythonPath = $env:PYTHONPATH
$env:PYTHONPATH = $root                            # this process (and its children) only
Push-Location -LiteralPath ([IO.Path]::GetTempPath())
try {
    & $python @pyArgs
    $rc = $LASTEXITCODE
} finally {
    Pop-Location
    $env:PYTHONPATH = $savedPythonPath
}
exit $rc
