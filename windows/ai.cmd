@echo off
rem nlsh launcher (source tree): runs bin\nlsh from this folder with the Python launcher
rem (py -3) or python. To install nlsh for your user (commands on PATH, PowerShell profile,
rem Start-menu shortcut):  powershell -ExecutionPolicy Bypass -File windows\install.ps1
rem   windows\ai.cmd doctor
rem   windows\ai.cmd setup
rem   windows\ai.cmd voice setup
setlocal
set "NLSH_ROOT=%~dp0.."
where py >nul 2>nul
if %ERRORLEVEL%==0 (
    py -3 -X utf8 "%NLSH_ROOT%\bin\nlsh" %*
) else (
    python -X utf8 "%NLSH_ROOT%\bin\nlsh" %*
)
exit /b %ERRORLEVEL%
