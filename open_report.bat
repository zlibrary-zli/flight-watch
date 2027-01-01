@echo off
cd /d "%~dp0"
title 机票价格离线看板
set "PY_CMD=python"
py -3 -c "import sys; assert sys.version_info >= (3, 10)" >nul 2>nul && set "PY_CMD=py -3"
if "%PY_CMD%"=="python" (
  python -c "import sys; assert sys.version_info >= (3, 10)" >nul 2>nul || (
    echo [错误] 没有找到可用的 Python 3.10 及以上版本（py -3 或 python 均不可用）。
    pause
    exit /b 1
  )
)

if not exist "docs\local.html" (
  echo 首次生成离线看板，正在生成…
  %PY_CMD% watch.py --board
)
start "" "docs\local.html"
exit /b 0
