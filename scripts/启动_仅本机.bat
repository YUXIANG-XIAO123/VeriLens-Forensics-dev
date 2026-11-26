@echo off
cd /d "%~dp0.."
title VeriLens - Local Demo

echo ============================================
echo    VeriLens - Local Demo Server
echo ============================================
echo.
echo    Open in browser:  http://127.0.0.1:5000
echo    (only THIS machine. For LAN, use the LAN bat.)
echo.
echo    Close this window to stop the server.
echo ============================================
echo.

set VERILENS_FRONTEND=revamp
set VERILENS_COVER=1
set VERILENS_HOST=127.0.0.1
set VERILENS_PORT=5000
set PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True

set PY=F:\_verilens_repro\venv312\Scripts\python.exe

if not exist "%PY%" goto nopy

echo Starting... wait for "Running on http://127.0.0.1:5000"
echo.

"%PY%" -m app.app

echo.
echo ============================================
echo  [server stopped]  exit code = %errorlevel%
echo ============================================
echo.
echo If this was unexpected, screenshot everything
echo above and send it to the Owner.
echo.
pause
exit /b 0

:nopy
echo [ERROR] Python not found at:
echo         %PY%
echo.
echo Please tell the Owner - the run environment
echo was moved or removed.
echo.
pause
exit /b 1
