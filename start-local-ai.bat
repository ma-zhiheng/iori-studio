@echo off
setlocal DisableDelayedExpansion
call "%~dp0start.bat" --local-ai %*
if not errorlevel 1 exit /b 0
if "%~1"=="" pause
exit /b 1
