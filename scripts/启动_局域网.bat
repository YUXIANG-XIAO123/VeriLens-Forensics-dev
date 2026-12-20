@echo off
cd /d "%~dp0.."
title VeriLens - LAN Demo

echo ============================================
echo    VeriLens - LAN Demo Server
echo ============================================
echo.
echo    After startup, look for the lines below:
echo      your machine   http://127.0.0.1:5000
echo      other people   http://[YOUR-IP]:5000
echo    (others must be on the SAME WiFi / LAN)
echo.
echo    Close this window to stop the server.
echo ============================================
echo.

set VERILENS_FRONTEND=revamp
set VERILENS_COVER=1
set VERILENS_HOST=0.0.0.0
set VERILENS_PORT=5000
set PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True

rem Resolve the Python interpreter. First hit wins:
rem   1. VERILENS_PYTHON environment variable
rem   2. python.exe of the active conda environment
rem   3. repo-local .venv
rem   4. repo-local venv
rem   5. legacy local venv (optional fallback)
rem   6. first python.exe found on PATH
set "PY="
if defined VERILENS_PYTHON if exist "%VERILENS_PYTHON%" set "PY=%VERILENS_PYTHON%"
if not defined PY if defined CONDA_PREFIX if exist "%CONDA_PREFIX%\python.exe" set "PY=%CONDA_PREFIX%\python.exe"
if not defined PY if exist ".venv\Scripts\python.exe" set "PY=.venv\Scripts\python.exe"
if not defined PY if exist "venv\Scripts\python.exe" set "PY=venv\Scripts\python.exe"
if not defined PY if exist "F:\_verilens_repro\venv312\Scripts\python.exe" set "PY=F:\_verilens_repro\venv312\Scripts\python.exe"
if not defined PY for /f "delims=" %%I in ('where python 2^>nul') do if not defined PY set "PY=%%I"

if not defined PY goto nopy
if not exist "%PY%" goto nopy

echo Python: %PY%
echo.
echo Starting... watch for "Running on http://10.x.x.x:5000"
echo Tell other people that address.
echo.

"%PY%" -m app.app

echo.
echo ============================================
echo  [server stopped]  exit code = %errorlevel%
echo ============================================
echo.
echo If this was unexpected, copy the output above
echo when reporting the issue.
echo.
pause
exit /b 0

:nopy
echo [ERROR] No Python interpreter found.
echo.
echo Activate a conda/venv environment, create a repo .venv,
echo or set VERILENS_PYTHON to a python.exe path, then retry.
echo.
pause
exit /b 1
