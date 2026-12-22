@echo off
setlocal DisableDelayedExpansion
pushd "%~dp0" || exit /b 1
if exist ".venv\Scripts\python.exe" (
    ".venv\Scripts\python.exe" -I bootstrap.py %*
    goto done
)
for %%V in (3.13 3.12 3.11) do (
    py -%%V -I -c "import sys" >nul 2>&1
    if not errorlevel 1 (
        py -%%V -I bootstrap.py %*
        goto done
    )
)
python -I -c "import sys" >nul 2>&1
if errorlevel 1 (
    echo Iori Studio needs Python 3.11, 3.12 or 3.13. See docs\install.md.
    goto failed
)
python -I bootstrap.py %*
:done
if errorlevel 1 goto failed
popd
exit /b 0
:failed
echo Launch failed. Please check the messages above and docs\install.md.
if "%~1"=="" pause
popd
exit /b 1
