@echo off
cd /d "%~dp0"
set "PY_CMD=python"
py -3 -c "import sys; assert sys.version_info >= (3, 10)" >nul 2>nul && set "PY_CMD=py -3"
if "%PY_CMD%"=="python" (
  python -c "import sys; assert sys.version_info >= (3, 10)" >nul 2>nul || (
    echo [错误] 没有找到可用的 Python 3.10 及以上版本（py -3 或 python 均不可用）。
    pause
    exit /b 1
  )
)
%PY_CMD% watch.py %*
if errorlevel 1 pause
