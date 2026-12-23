@echo off
rem AP PKG MatFit: disconnect Codex CLI from this program (one click). Double-click, or run from a terminal.
rem Removes only what connect_codex.bat added to .codex\config.toml in this install folder (backup first):
rem [mcp_servers.matfit] and the shell limits it set. Your other settings stay (comments only in the
rem backup) and the file is deleted when nothing else is left. If you changed the matfit values
rem yourself, the file is left as it is.
rem Old options --pick, --recent-project and --project are accepted and ignored.
rem connect_codex.bat connects again. If your own settings stayed in the file, it shows the lines to paste.
rem Usage: disconnect_codex.bat
rem Messages are in Korean.
setlocal
cd /d "%~dp0"
set "PY=%~dp0.venv\Scripts\python.exe"

rem Installed by the setup file: matfit.exe is next to this file and no Python is needed.
if exist "%~dp0matfit.exe" goto use_exe
if not exist "%PY%" goto need_install
"%PY%" -c "import ap_pkg_matfit" >nul 2>&1
if errorlevel 1 goto need_install

"%PY%" -m ap_pkg_matfit.cli agent disconnect --client codex --workspace "%~dp0." %*
if errorlevel 1 goto fail
echo.
pause
exit /b 0

:use_exe
"%~dp0matfit.exe" agent disconnect --client codex --workspace "%~dp0." %*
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
