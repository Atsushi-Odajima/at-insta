@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist ".venv\Scripts\pythonw.exe" goto needs_setup
start "" ".venv\Scripts\pythonw.exe" -m inscript desktop
exit /b
:needs_setup
echo 先に「セットアップ.cmd」を実行してください。
pause
exit /b 1
