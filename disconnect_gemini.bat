@echo off
rem AP PKG MatFit: disconnect Gemini CLI from a project (one click). Double-click, or run from a terminal.
rem Removes only what connect_gemini.bat added to PROJECT\.gemini\settings.json (backup first):
rem mcpServers.matfit and the Gemini tools it turned off. Your other settings stay as they are.
rem run_gemini.bat connects the most recent project again, so do not run it on this project afterwards.
rem Usage: disconnect_gemini.bat [--project PATH]
rem A folder dialog opens at --project, else at the most recent project. Messages are in Korean.
setlocal
cd /d "%~dp0"
set "PY=%~dp0.venv\Scripts\python.exe"

if not exist "%PY%" goto need_install
"%PY%" -c "import ap_pkg_matfit" >nul 2>&1
if errorlevel 1 goto need_install

"%PY%" -m ap_pkg_matfit.cli agent disconnect --client gemini --pick-project %*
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
