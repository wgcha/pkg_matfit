@echo off
rem AP PKG MatFit: connect Claude Code to this program and run it (one click, everyday use).
rem Double-click, or run from a terminal. There is no project or folder to pick: Claude Code works in
rem this install folder and the matfit server starts without a project. Ask it to open a project,
rem for example the most recent one. It finds it in the GUI recent list (project_recent) and opens it
rem (project_open). The GUI recent list is not changed.
rem It adds only mcpServers.matfit to .mcp.json in this folder and, in .claude\settings.local.json, the
rem matfit approval (enabledMcpjsonServers) and the deny rules below (backup first, other entries kept),
rem turning off the Claude Code shell and file-write tools in this folder (Bash, PowerShell, Edit,
rem Write, NotebookEdit).
rem The connect record is kept in the user settings folder. Your global settings are not changed.
rem When the settings change (first connect, other mode, program moved or reinstalled) it shows what was
rem added, starts the matfit server once to check it and tells how to undo. --check always checks.
rem Then it runs claude in this window in this folder. The window closes when claude ends.
rem The first time, Claude Code asks whether to trust this folder and whether to use the matfit server
rem from .mcp.json: allow both.
rem Without --mode or --allow-shell it keeps the mode saved by the last connect (else operate).
rem Usage: connect_claude.bat [--mode read_only, assist or operate] [--allow-shell] [--check]
rem Old options --pick, --recent-project and --project are accepted and ignored.
rem Messages are in Korean. Undo with disconnect_claude.bat. There is no approve command.
setlocal
cd /d "%~dp0"
set "PY=%~dp0.venv\Scripts\python.exe"

rem Installed by the setup file: matfit.exe is next to this file and no Python is needed.
if exist "%~dp0matfit.exe" goto use_exe
if not exist "%PY%" goto need_install
"%PY%" -c "import ap_pkg_matfit, mcp" >nul 2>&1
if errorlevel 1 goto need_install

"%PY%" -m ap_pkg_matfit.cli agent connect --client claude --workspace "%~dp0." --keep-mode --quiet --check-if-changed --require-client --run-client %*
if errorlevel 1 goto fail
exit /b 0

:use_exe
"%~dp0matfit.exe" agent connect --client claude --workspace "%~dp0." --keep-mode --quiet --check-if-changed --require-client --run-client %*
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
