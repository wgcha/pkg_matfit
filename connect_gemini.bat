@echo off
rem AP PKG MatFit: connect Gemini CLI to your most recent project and run it (one click, everyday use).
rem Double-click, or run from a terminal. There is no folder to pick: the project is the most recent
rem project of the GUI recent list. If there is none, or it was moved or is not a project, a folder
rem dialog opens. --pick always opens the dialog, --project PATH uses that folder. The project used
rem becomes the most recent project, so disconnect_gemini.bat undoes the same project.
rem It refreshes PROJECT\.gemini\settings.json (only mcpServers.matfit, backup first) and turns off
rem Gemini's own shell and file-write tools in that folder. Nothing else is written to the project folder.
rem When the settings change (first connect, other mode, program moved or reinstalled) it shows what was
rem added, starts the matfit server once to check it and tells how to undo. --check always checks.
rem Then it runs gemini in this window with the project as its folder. The window closes when gemini ends.
rem Without --mode or --allow-shell it keeps the mode saved by the last connect (else operate).
rem Usage: connect_gemini.bat [--pick] [--project PATH] [--mode read_only, assist or operate] [--allow-shell]
rem Messages are in Korean. Undo with disconnect_gemini.bat. There is no approve command.
setlocal
cd /d "%~dp0"
set "PY=%~dp0.venv\Scripts\python.exe"

if not exist "%PY%" goto need_install
"%PY%" -c "import ap_pkg_matfit, mcp" >nul 2>&1
if errorlevel 1 goto need_install

"%PY%" -m ap_pkg_matfit.cli agent connect --client gemini --recent-project --keep-mode --quiet --check-if-changed --require-client --run-client %*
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
