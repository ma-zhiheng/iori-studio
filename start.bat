@echo off
setlocal
cd /d "%~dp0"
if not exist ".venv\Scripts\python.exe" (
    python -m venv .venv || goto fail
)
if not exist ".venv\iori-ready" (
    .venv\Scripts\python -m pip install -r requirements.txt || goto fail
    echo installed> .venv\iori-ready
)
.venv\Scripts\python -m iori
if errorlevel 1 goto fail
exit /b 0
:fail
echo Iori Studio requires Python 3.11-3.13 and the dependencies in requirements.txt.
pause
exit /b 1
