@echo off
chcp 65001 >nul
cd /d "%~dp0"
if not exist .venv\Scripts\python.exe python -m venv .venv
if errorlevel 1 goto fail
.venv\Scripts\python.exe -m pip install -r requirements.txt
if errorlevel 1 goto fail
.venv\Scripts\python.exe -m playwright install chromium
if errorlevel 1 goto fail
.venv\Scripts\python.exe -m inscript setup
if errorlevel 1 goto fail
echo セットアップが完了しました。
pause
exit /b 0
:fail
echo セットアップに失敗しました。上の表示を確認してください。
pause
exit /b 1
