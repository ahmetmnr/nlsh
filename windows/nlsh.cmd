@echo off
rem nlsh launcher (source tree): the same as ai.cmd (nlsh's long name).
call "%~dp0ai.cmd" %*
exit /b %ERRORLEVEL%
