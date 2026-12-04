@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe goto needs_setup
.venv\Scripts\python.exe -m inscript setup
set "setup_exit=%errorlevel%"
pause
exit /b %setup_exit%
:needs_setup
echo 先に「セットアップ.cmd」を実行してください。
pause
exit /b 1
