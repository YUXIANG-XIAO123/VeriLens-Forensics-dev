@echo off
chcp 65001 >nul
title VeriLens - 本机演示服务

echo ============================================
echo   VeriLens 明鉴 - 本机演示服务
echo ============================================
echo.

cd /d "%~dp0"

set VERILENS_HOST=127.0.0.1
set VERILENS_PORT=5000
set PYTORCH_CUDA_ALLOC_CONF=expandable_segments:True

echo 服务地址：http://127.0.0.1:5000
echo （仅本机可访问；要让别人访问请用 启动_局域网.bat）
echo 关闭本窗口即停止服务。
echo ============================================
echo.

F:\_verilens_repro\venv312\Scripts\python.exe -m app.app

pause
