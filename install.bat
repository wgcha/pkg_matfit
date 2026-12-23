@echo off
rem AP PKG MatFit one-click installer. Double-click, or run from a terminal.
rem Creates .venv next to this file and installs the program with its GUI and agent (MCP) packages.
rem If the agent packages cannot be installed (e.g. not in the wheels folder), the GUI is installed without them.
rem Needs Python 3.11 or newer (x64). Safe to run again: it repairs or updates the install.
rem Offline / no internet: put the wheel files in a "wheels" folder next to this file.
rem Behind a proxy: set PIP_INDEX_URL or HTTPS_PROXY before running.
rem Options: install.bat /nopause   (do not wait for a key at the end)
rem          install.bat /dev       (also install pytest, to run the test suite)
rem          install.bat /nodesktop (shortcut only in this folder, not on the desktop)
setlocal
cd /d "%~dp0"
set "NOPAUSE="
set "NODESKTOP="
set "EXTRAS=ui,agent"
set "BASEEXTRAS=ui"
for %%A in (%*) do (
  if /i "%%~A"=="/nopause" set "NOPAUSE=1"
  if /i "%%~A"=="/dev" set "EXTRAS=ui,agent,dev"
  if /i "%%~A"=="/dev" set "BASEEXTRAS=ui,dev"
  if /i "%%~A"=="/nodesktop" set "NODESKTOP=-NoDesktop"
)
set "PY=%~dp0.venv\Scripts\python.exe"

if exist "%PY%" goto have_venv
echo [1/4] Creating .venv ...
set "BASEPY="
py -3.11 -c "import sys" >nul 2>&1 && set "BASEPY=py -3.11"
if not defined BASEPY py -3 -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1 && set "BASEPY=py -3"
if not defined BASEPY python -c "import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)" >nul 2>&1 && set "BASEPY=python"
if not defined BASEPY (
  echo [error] Python 3.11 or newer was not found.
  echo         Install Python 3.11 x64 from python.org ^(tick "Add python.exe to PATH"^) and run this again.
  goto fail
)
%BASEPY% -m venv "%~dp0.venv"
if errorlevel 1 (
  echo [error] Could not create .venv.
  goto fail
)
goto install

:have_venv
echo [1/4] .venv already exists. Reusing it.

:install
echo [2/4] Installing the program, GUI and agent (MCP) packages ...
set "PIPARGS="
if exist "%~dp0wheels\" (
  echo        Using local wheel folder: %~dp0wheels
  set "PIPARGS=--no-index --find-links "%~dp0wheels""
)
"%PY%" -m pip install %PIPARGS% -e "%~dp0.[%EXTRAS%]"
if not errorlevel 1 goto installed
echo [warn] Installing the agent (MCP) packages failed. Retrying without them ...
"%PY%" -m pip install %PIPARGS% -e "%~dp0.[%BASEEXTRAS%]"
if errorlevel 1 (
  echo [error] pip install failed.
  echo         No internet: copy the wheel files into a "wheels" folder next to this file.
  echo         Proxy or internal mirror: run these first, then run this file again:
  echo             set PIP_INDEX_URL=http://your-mirror/simple
  echo             set HTTPS_PROXY=http://proxy:port
  goto fail
)
echo [warn] The GUI works, but connect_gemini.bat, connect_codex.bat and connect_claude.bat need the agent
echo        packages: run install.bat again later.

:installed
echo [3/4] Checking the install ...
"%PY%" -c "import ap_pkg_matfit, PySide6, matplotlib, numpy; print('       OK - Python', __import__('sys').version.split()[0])"
if errorlevel 1 (
  echo [error] The install check failed.
  goto fail
)
echo [4/4] Creating the "AP PKG MatFit" shortcut (app icon, no console window) ...
powershell -NoProfile -ExecutionPolicy Bypass -File "%~dp0tools\create_shortcut.ps1" -Root "%~dp0." %NODESKTOP%
if errorlevel 1 echo [warn] Could not create the shortcut. run_gui.bat still works.
echo.
echo Done. Start the program with the "AP PKG MatFit" shortcut, or run_gui.bat
if not defined NOPAUSE pause
exit /b 0

:fail
echo.
if not defined NOPAUSE pause
exit /b 1
