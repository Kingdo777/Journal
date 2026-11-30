@echo off
setlocal
pushd "%~dp0"
set "PYTHONUTF8=1"
if exist "runtime\python.exe" (
  "runtime\python.exe" -B "server.py" --open %*
  goto finish
)
if exist "%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" (
  "%USERPROFILE%\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe" -B "server.py" --open %*
  goto finish
)
where py.exe >nul 2>nul
if not errorlevel 1 (
  py.exe -3 "server.py" --open %*
  goto finish
)
python.exe "server.py" --open %*
:finish
set "journalExitCode=%errorlevel%"
popd
endlocal & exit /b %journalExitCode%
