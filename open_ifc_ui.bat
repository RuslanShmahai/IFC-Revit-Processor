@echo off
setlocal
cd /d "%~dp0"

set "LOCAL_VENV=%~dp0.venv\Scripts\pythonw.exe"
set "LOCAL_PY=%~dp0.venv\Scripts\python.exe"
set "CODEX_PY=C:\Users\Ruslan\.cache\codex-runtimes\codex-primary-runtime\dependencies\python\python.exe"

if exist "%LOCAL_VENV%" (
  "%LOCAL_VENV%" "%~dp0process_ifc_qt.py"
  goto :eof
)

if exist "%LOCAL_PY%" (
  "%LOCAL_PY%" "%~dp0process_ifc_qt.py"
  goto :eof
)

if exist "%CODEX_PY%" (
  "%CODEX_PY%" "%~dp0process_ifc_qt.py"
  goto :eof
)

where py >nul 2>nul
if %errorlevel%==0 (
  py "%~dp0process_ifc_qt.py"
  goto :eof
)

where python >nul 2>nul
if %errorlevel%==0 (
  python "%~dp0process_ifc_qt.py"
  goto :eof
)

echo Python was not found.
pause
