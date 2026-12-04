@echo off
chcp 65001 >nul
cd /d "%~dp0"
echo 信頼できるLAN内だけで使用してください。HTTPSの設定はREADMEを確認してください。
.venv\Scripts\python.exe -m inscript serve --host 0.0.0.0
pause
