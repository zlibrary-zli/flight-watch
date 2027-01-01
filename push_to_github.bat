@echo off
setlocal EnableExtensions
chcp 936 >nul
cd /d "%~dp0"
title 飞比 - 推送到你自己的 GitHub 仓库

echo.
echo === 飞比 · 推送到你自己的 GitHub ===
echo.
echo 请先在 https://github.com/new 新建一个空公开仓库（不要勾选初始化 README）。
echo 下方输入仓库地址，例如 https://github.com/你的用户名/flight-watch.git
echo.

set /p REPO_URL=GitHub 仓库地址:
if "%REPO_URL%"=="" goto no_url
echo "%REPO_URL%" | findstr /i "github.com" >nul
if errorlevel 1 (
  echo [拒绝执行] 地址不是有效的 github.com 仓库地址，已取消。
  pause
  exit /b 1
)
where git >nul 2>nul
if errorlevel 1 goto no_git

git add config.json watch.py web_fetch.py app.py scheduled_fetch.py flight_core web docs .github tests README.md DEPLOY.md CHANGELOG.md .gitignore run_watch.bat open_report.bat push_to_github.bat "启动机票监控.bat"
git diff --cached --quiet
if errorlevel 1 git commit -m "chore: update flight-watch config and core"

git remote remove origin >nul 2>nul
git remote add origin "%REPO_URL%"
for /f "delims=" %%b in ('git rev-parse --abbrev-ref HEAD') do set "BR=%%b"
echo.
echo 正在推送到分支 %BR% …首次运行可能弹出 GitHub 登录窗口。
git push -u origin "%BR%"
echo.
if errorlevel 1 (
  echo 推送未成功，请根据上方红色提示处理后重试。
) else (
  echo 推送成功！到 GitHub 仓库开启：
  echo   1) Actions 页启用 workflow
  echo   2) Settings -^> Pages 选择 %BR% /docs 目录
  echo   3) Settings -^> Secrets and variables -^> Actions 添加 PUSHPLUS_TOKEN（可选）
)
echo.
pause
exit /b 0
:no_url
echo 未输入地址，已取消。
pause
exit /b 1
:no_git
echo 未找到 Git，请先安装 Git for Windows 并加入 PATH。
pause
exit /b 1
