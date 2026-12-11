@echo off
rem One-command launcher for Tessera Studio (Windows).
rem Finds Python 3.10+, then hands off to studio\launch.py, which checks Node.js and
rem ngspice, installs/builds what is missing, starts the daemon and opens the browser.
rem Usage: tessera-studio.bat [--port 8000] [--no-browser] [--rebuild] [--check] [--slow-sim [SECONDS]]
setlocal
cd /d "%~dp0"

set "PY="
rem Prefer the py launcher (python.org installs), then python on PATH.
py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
if not errorlevel 1 set "PY=py -3"
if not defined PY (
  python -c "import sys; sys.exit(0 if sys.version_info >= (3, 10) else 1)" >nul 2>&1
  if not errorlevel 1 set "PY=python"
)
if not defined PY (
  echo [tessera] ERROR: Python 3.10+ is required but was not found.
  echo [tessera] Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  pause
  exit /b 1
)

%PY% studio\launch.py %*
set "RC=%ERRORLEVEL%"
rem Keep the window open on failure when started by double-click.
if not "%RC%"=="0" pause
exit /b %RC%
