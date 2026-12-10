@echo off
rem AP PKG MatFit GUI launcher.
rem Runs the GUI with the repository virtual environment (.venv).
rem Usage: run_gui.bat [--project PATH] [--profile ID] [--no-worker]
rem Without --project the current folder is opened as the project.
setlocal
set "PY=%~dp0.venv\Scripts\python.exe"
if not exist "%PY%" (
  echo .venv not found: %PY%
  echo Create it first: py -3.11 -m venv .venv ^&^& .venv\Scripts\pip install -e .[ui]
  exit /b 1
)
"%PY%" -m ap_pkg_matfit.ui %*
exit /b %ERRORLEVEL%
