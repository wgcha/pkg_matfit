@echo off
rem LS-DYNA R16.1 MPP (Intel MPI, ANSYS v252) launcher used by the local_dyna_mpp profile.
rem (ASCII only on purpose: cmd.exe misreads UTF-8 text under the CP949 code page.)
rem
rem The app runs it as:  cmd /c <this file> i=main.k   (working dir = job folder attempt-NNNN)
rem Args : passed to the solver as-is (e.g. i=main.k)
rem Env  : AP_PKG_MATFIT_NCPU = number of MPI processes (set by the app from the profile ncpu; default 2)
rem Memory is fixed below (memory=230m). Edit the paths if ANSYS is installed elsewhere.
setlocal

call "C:\Program Files\ANSYS Inc\v252\ansys\bin\winx64\lsprepost413\LS-Run\lsdynaintelvar.bat"

if errorlevel 1 (
    echo E r r o r: Failed to initialize the Intel MPI environment.
    exit /b 1
)

set "MPIEXEC=C:\Program Files\ANSYS Inc\v252\tp\MPI\Intel\2018.3.210\winx64\bin\mpiexec.exe"
set "LSDYNA=C:\Program Files\ANSYS Inc\v252\ansys\bin\winx64\ls-dyna_mpp_d_R16.1_183-g871414095a_winx64_ifort190_sse2_impi2019\ls-dyna_mpp_d_R16.1_183-g871414095a_winx64_ifort190_sse2_impi2019.exe"

if not defined AP_PKG_MATFIT_NCPU set "AP_PKG_MATFIT_NCPU=2"
"%MPIEXEC%" -localonly -np %AP_PKG_MATFIT_NCPU% "%LSDYNA%" %* memory=230m
set "DYNA_EXIT_CODE=%ERRORLEVEL%"

if not "%DYNA_EXIT_CODE%"=="0" (
    echo E r r o r: LS-DYNA MPP exited with code %DYNA_EXIT_CODE%.
)

exit /b %DYNA_EXIT_CODE%
