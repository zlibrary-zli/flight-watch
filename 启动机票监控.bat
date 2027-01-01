@echo off
cd /d "%~dp0"
title 票价雷达 - 机票监控控制台（本地服务，请勿关闭）
set "PY_CMD=python"
py -3 -c "import sys; assert sys.version_info >= (3, 10)" >nul 2>nul && set "PY_CMD=py -3"
if "%PY_CMD%"=="python" (
  python -c "import sys; assert sys.version_info >= (3, 10)" >nul 2>nul || (
    echo [错误] 没有找到可用的 Python 3.10 及以上版本（py -3 或 python 均不可用）。
    pause
    exit /b 1
  )
)

echo ============================================================
echo   票价雷达 · 机票价格监控控制台
echo   正在启动本地服务并打开应用窗口（不依赖 Tkinter）…
echo   提示：本窗口是本地后台服务，运行期间请勿关闭。
echo         不需要时直接关闭本窗口即可停止监控服务。
echo ============================================================
echo.

%PY_CMD% app.py
if errorlevel 1 (
  echo.
  echo [错误] 程序异常退出（错误码 %errorlevel%），请截图上方报错信息。
  pause
)
