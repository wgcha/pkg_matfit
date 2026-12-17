@echo off
rem AP PKG MatFit: connect Gemini CLI to a project (one click). Double-click, or run from a terminal.
rem Adds the matfit MCP server to PROJECT\.gemini\settings.json (only mcpServers.matfit, backup first),
rem turns off Gemini's own shell and file-write tools in that folder, starts the server once to check it,
rem then offers to open Gemini CLI in the project folder. Undo with disconnect_gemini.bat.
rem This is the first-time setup and full check. The project you pick becomes the most recent project:
rem from then on, double-click run_gemini.bat (next to this file) to connect and run Gemini CLI at once.
rem Run this file again after moving or reinstalling the program, or to change the mode.
rem Usage: connect_gemini.bat [--project PATH] [--mode read_only, assist or operate] [--allow-shell]
rem A folder dialog opens at --project, else at the most recent project. Messages are in Korean.
rem There is no approve command: approvals are made in the GUI only.
setlocal
cd /d "%~dp0"
set "PY=%~dp0.venv\Scripts\python.exe"

if not exist "%PY%" goto need_install
"%PY%" -c "import ap_pkg_matfit, mcp" >nul 2>&1
if errorlevel 1 goto need_install

"%PY%" -m ap_pkg_matfit.cli agent connect --client gemini --pick-project --check --open-client %*
if errorlevel 1 goto fail
echo.
pause
exit /b 0

:need_install
echo [error] The program or its agent (MCP) packages are not installed yet.
echo         Run install.bat first, then run this file again.
goto fail

:fail
echo.
pause
exit /b 1
