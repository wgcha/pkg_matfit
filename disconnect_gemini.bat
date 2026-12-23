@echo off
rem AP PKG MatFit: disconnect Gemini CLI from this program (one click). Double-click, or run from a terminal.
rem Removes only what connect_gemini.bat added to .gemini\settings.json in this install folder (backup first):
rem mcpServers.matfit and the Gemini tools it turned off. Your other settings stay as they are.
rem --project PATH also undoes an old per-project connection of that project (recorded items only).
rem Old options --pick and --recent-project are accepted and ignored. connect_gemini.bat connects again.
rem Usage: disconnect_gemini.bat [--project PATH]
rem Messages are in Korean.
setlocal
cd /d "%~dp0"
set "PY=%~dp0.venv\Scripts\python.exe"

rem Installed by the setup file: matfit.exe is next to this file and no Python is needed.
if exist "%~dp0matfit.exe" goto use_exe
if not exist "%PY%" goto need_install
"%PY%" -c "import ap_pkg_matfit" >nul 2>&1
if errorlevel 1 goto need_install

"%PY%" -m ap_pkg_matfit.cli agent disconnect --client gemini --workspace "%~dp0." %*
if errorlevel 1 goto fail
echo.
pause
exit /b 0

:use_exe
"%~dp0matfit.exe" agent disconnect --client gemini --workspace "%~dp0." %*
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
