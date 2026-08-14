@echo off
rem ===========================================================
rem  kidscraw launcher for Windows -- just double-click this.
rem
rem  IMPORTANT: keep this file ASCII-only and never call chcp here.
rem  cmd.exe reads a batch file by byte offset while running it, so a
rem  code-page switch mid-file makes it lose its place and start
rem  executing fragments of its own source. All Korean text lives in
rem  the Python side (kidscraw menu), which handles UTF-8 properly.
rem ===========================================================
setlocal

rem pushd (not cd) so this also works from a network path
pushd "%~dp0" 2>nul || (
    echo Could not open the kidscraw folder.
    pause
    exit /b 1
)

set "PYTHONUTF8=1"
set "PYTHONIOENCODING=utf-8"
set "VENV_PY=.venv\Scripts\python.exe"

where python >nul 2>nul
if errorlevel 1 (
    echo.
    echo   Python is not installed.
    echo.
    echo   Download it here:  https://www.python.org/downloads/
    echo   During setup, tick "Add python.exe to PATH".
    echo.
    pause
    popd
    exit /b 1
)

if not exist "%VENV_PY%" (
    echo.
    echo   First run - setting things up. This takes a minute...
    echo.
    python -m venv .venv
    if errorlevel 1 (
        echo   Failed to create the virtual environment.
        pause
        popd
        exit /b 1
    )
    "%VENV_PY%" -m pip install --upgrade pip --quiet
    "%VENV_PY%" -m pip install -e ".[pdf]" --quiet --no-cache-dir
    if errorlevel 1 (
        echo   Install failed. See the messages above.
        pause
        popd
        exit /b 1
    )
    echo   Ready.
)

"%VENV_PY%" -m kidscraw menu

popd
endlocal
