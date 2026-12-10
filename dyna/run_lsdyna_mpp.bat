@echo off
rem LS-DYNA MPP (Intel MPI) placeholder example. NOT verified on this PC.
rem (ASCII only on purpose: cmd.exe misreads UTF-8 text under the CP949 code page.)
rem
rem Link it to the local_dyna_mpp profile in the machine profile JSON
rem (the file AP_PKG_MATFIT_MACHINE_PROFILE points to):
rem   {"execution": {"local_dyna_mpp": {
rem       "solver_command": ["cmd", "/c", "<repo>\\dyna\\run_lsdyna_mpp.bat", "{input}", "{memory}"],
rem       "ncpu": 2}}}
rem
rem Args : %1 = input deck (main.k), %2 = memory value (e.g. 200m)
rem Env  : NCPU = number of MPI processes (default 2)
rem        LSDYNA_MPP = full path of the MPP solver executable
rem The working directory is the job folder (attempt-NNNN) set by the runner.
if "%NCPU%"=="" set NCPU=2
if "%LSDYNA_MPP%"=="" (
  echo Set the LSDYNA_MPP environment variable to the MPP solver path. 1>&2
  exit /b 2
)
mpiexec -np %NCPU% "%LSDYNA_MPP%" i=%1 memory=%2
exit /b %ERRORLEVEL%
