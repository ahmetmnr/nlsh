@echo off
rem Double-click launcher for sanal-makine-kur.ps1 (same folder).
rem The script asks for administrator rights itself (UAC prompt) and continues in an
rem elevated window. "-ExecutionPolicy Bypass" applies to this PowerShell process only;
rem the machine's execution policy is not changed. Messages are English, or Turkish when
rem the Windows display language is Turkish. Extra arguments are passed through:
rem   sanal-makine-kur.cmd -Remove
rem   sanal-makine-kur.cmd -IsoPath "D:\iso\ubuntu-24.04.5.1-desktop-amd64.iso"
rem (default ISO: ubuntu-24.04.5.1-desktop-amd64.iso in your own Downloads folder)
"%SystemRoot%\System32\WindowsPowerShell\v1.0\powershell.exe" -NoLogo -NoProfile -ExecutionPolicy Bypass -File "%~dp0sanal-makine-kur.ps1" -KeepOpen %*
exit /b %ERRORLEVEL%
