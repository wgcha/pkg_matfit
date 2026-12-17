@echo off
rem AP PKG MatFit: connect Gemini CLI to your most recent project and run it (one click, everyday use).
rem Double-click, or run from a terminal. First-time setup and full check: connect_gemini.bat.
rem Project: the most recent project of the GUI recent list. If there is none, or it was moved or is not
rem a project, a folder dialog opens. --pick always opens the dialog, --project PATH uses that folder.
rem It quietly refreshes PROJECT\.gemini\settings.json (no folder dialog, no server check, nothing else
rem is written to the project folder), then runs gemini in this window with the project as its folder.
rem Without --mode or --allow-shell it keeps the mode saved by the last connect (else operate).
rem Usage: run_gemini.bat [--pick] [--project PATH] [--mode read_only, assist or operate] [--allow-shell]
rem Messages are in Korean. Undo with disconnect_gemini.bat. There is no approve command.
setlocal
cd /d "%~dp0"
set "PY=%~dp0.venv\Scripts\python.exe"

if not exist "%PY%" goto need_install
"%PY%" -c "import ap_pkg_matfit, mcp" >nul 2>&1
if errorlevel 1 goto need_install

"%PY%" -m ap_pkg_matfit.cli agent connect --client gemini --recent-project --keep-mode --quiet --require-client --run-client %*
if errorlevel 1 goto fail
exit /b 0

:need_install
echo [error] The program or its agent (MCP) packages are not installed yet.
echo         Run install.bat first, then run this file again.
goto fail

:fail
echo.
pause
exit /b 1
