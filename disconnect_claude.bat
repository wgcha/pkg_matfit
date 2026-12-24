@echo off
rem AP PKG MatFit: disconnect Claude Code from this program (one click). Double-click, or run from a terminal.
rem Removes only what connect_claude.bat added in this install folder (backup first): mcpServers.matfit
rem in .mcp.json and the deny rules and matfit approval in .claude\settings.local.json. Your other
rem settings stay as they are. Files this connect made are deleted when nothing else is left in them.
rem Old options --pick, --recent-project and --project are accepted and ignored.
rem connect_claude.bat connects again.
rem Usage: disconnect_claude.bat
rem Messages are in Korean.
setlocal
cd /d "%~dp0"
set "PY=%~dp0.venv\Scripts\python.exe"

rem Installed by the setup file: matfit.exe is next to this file and no Python is needed.
if exist "%~dp0matfit.exe" goto use_exe
if not exist "%PY%" goto need_install
"%PY%" -c "import ap_pkg_matfit" >nul 2>&1
if errorlevel 1 goto need_install

"%PY%" -m ap_pkg_matfit.cli agent disconnect --client claude --workspace "%~dp0." %*
if errorlevel 1 goto fail
echo.
pause
exit /b 0

:use_exe
"%~dp0matfit.exe" agent disconnect --client claude --workspace "%~dp0." %*
if errorlevel 1 goto fail
echo.
pause
exit /b 0

:need_install
echo [error] The program is not installed yet. Run install.bat first, then run this file again.
goto fail

:fail
echo.
pause
exit /b 1
