@echo off
rem AP PKG MatFit: connect Codex CLI to this program and run it (one click, everyday use).
rem Double-click, or run from a terminal. There is no project or folder to pick: Codex CLI works in
rem this install folder and the matfit server starts without a project. Ask it to open a project,
rem for example the most recent one. It finds it in the GUI recent list (project_recent) and opens it
rem (project_open). The GUI recent list is not changed.
rem It writes .codex\config.toml in this folder (backup first) with the matfit server [mcp_servers.matfit]
rem and turns off the Codex shell tools in this folder (read-only sandbox, shell_tool off). In that file
rem you may add only other MCP servers and per-tool approval settings of the matfit tools. If it has
rem anything else, or it is a file you wrote yourself, it changes nothing, shows the lines to paste and
rem does not start codex.
rem The connect record is kept in the user settings folder. Your global settings are not changed.
rem When the settings change (first connect, other mode, program moved or reinstalled) it shows what was
rem added, starts the matfit server once to check it and tells how to undo. --check always checks.
rem Then it runs codex in this window in this folder. The window closes when codex ends.
rem The first time, Codex asks whether to trust this folder: choose Trust and continue, or Codex does
rem not read .codex\config.toml and has no matfit tools.
rem Without --mode or --allow-shell it keeps the mode saved by the last connect (else operate).
rem Usage: connect_codex.bat [--mode read_only, assist or operate] [--allow-shell] [--check]
rem Old options --pick, --recent-project and --project are accepted and ignored.
rem Messages are in Korean. Undo with disconnect_codex.bat. There is no approve command.
setlocal
cd /d "%~dp0"
set "PY=%~dp0.venv\Scripts\python.exe"

rem Installed by the setup file: matfit.exe is next to this file and no Python is needed.
if exist "%~dp0matfit.exe" goto use_exe
if not exist "%PY%" goto need_install
"%PY%" -c "import ap_pkg_matfit, mcp" >nul 2>&1
if errorlevel 1 goto need_install

"%PY%" -m ap_pkg_matfit.cli agent connect --client codex --workspace "%~dp0." --keep-mode --quiet --check-if-changed --require-client --run-client %*
if errorlevel 1 goto fail
exit /b 0

:use_exe
"%~dp0matfit.exe" agent connect --client codex --workspace "%~dp0." --keep-mode --quiet --check-if-changed --require-client --run-client %*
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
