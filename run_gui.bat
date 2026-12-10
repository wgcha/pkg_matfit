@echo off
rem AP PKG MatFit GUI launcher. Double-click, or run from a terminal.
rem If the program is not installed yet, this runs install.bat first.
rem Usage: run_gui.bat [--project PATH] [--profile ID] [--no-worker]
rem Without --project: the current folder if it holds project.json, else the most recent project
rem that still exists, else the current folder; pick or create a project in tab 1.
setlocal
cd /d "%~dp0"
set "PY=%~dp0.venv\Scripts\python.exe"

if not exist "%PY%" goto need_install
"%PY%" -c "import ap_pkg_matfit, PySide6, matplotlib" >nul 2>&1
if not errorlevel 1 goto run

:need_install
echo The program is not installed yet. Running install.bat ...
call "%~dp0install.bat" /nopause
if errorlevel 1 goto fail

:run
"%PY%" -m ap_pkg_matfit.ui %*
if errorlevel 1 (
  echo [error] The program ended with an error. See the message above.
  goto fail
)
exit /b 0

:fail
echo.
pause
exit /b 1
