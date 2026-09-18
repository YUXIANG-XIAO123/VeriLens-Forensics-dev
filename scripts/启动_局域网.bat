@echo off
chcp 65001 >nul
title VeriLens - 局域网演示服务

echo ============================================
echo   VeriLens 明鉴 - 局域网演示服务
echo ============================================
echo.

cd /d "%~dp0"

echo [1/3] 本机 IP 地址（其他人用这个访问）：
for /f "tokens=2 delims=:" %%a in ('ipconfig ^| findstr /c:"IPv4"') do echo        http://%%a:5000
echo.

echo [2/3] 正在启动服务（监听 0.0.0.0:5000）...
echo.

set VERILENS_HOST=0.0.0.0
set VERILENS_PORT=5000
set PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True

echo [3/3] 服务启动后：
echo        - 你自己访问：http://127.0.0.1:5000
echo        - 同一 WiFi 的其他人：用上面那个 IP 地址
echo.
echo 关闭本窗口即停止服务。
echo ============================================
echo.

F:\_verilens_repro\venv312\Scripts\python.exe -m app.app

pause
