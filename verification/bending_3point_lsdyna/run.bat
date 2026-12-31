@echo off
rem usage: run.bat DECK_FOLDER "FULL_PATH_TO_LS-DYNA_EXE" [CORES]     (SMP, double precision)
rem    or: run.bat DECK_FOLDER mpp [CORES]                            (uses dyna\run_lsdyna_mpp.bat)
setlocal
if "%~2"=="" (
  echo usage: run.bat 1_quick "C:\path\to\lsdyna_smp_d.exe" 8
  exit /b 2
)
set "NC=%~3"
if "%NC%"=="" set "NC=8"
pushd "%~dp0%~1" || exit /b 2
if /i "%~2"=="mpp" (
  set "AP_PKG_MATFIT_NCPU=%NC%"
  call "%~dp0..\..\dyna\run_lsdyna_mpp.bat" i=main.k
) else (
  "%~2" i=main.k ncpu=%NC% memory=200m
)
set "RC=%ERRORLEVEL%"
popd
exit /b %RC%
