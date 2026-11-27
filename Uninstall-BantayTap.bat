@echo off
rem Removes the Bantay Tap icons made by Install-BantayTap.bat. The data folder is kept.
cd /d "%~dp0"
python run.py --stop >nul 2>nul
powershell -NoProfile -ExecutionPolicy Bypass -File "installer\shortcuts.ps1" -Mode remove
pause
