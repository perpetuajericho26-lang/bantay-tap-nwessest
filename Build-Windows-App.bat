@echo off
rem Builds dist\BantayTap\BantayTap.exe so a school computer does not need Python.
rem Run this once on your own Windows PC, with internet, after installing Python 3.10 or newer.
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo Python is not installed. Install it from https://www.python.org/downloads/ first.
  pause
  exit /b 1
)
python -m pip install --upgrade pyinstaller pyserial segno
if errorlevel 1 (
  echo Could not install the build tools. Check your internet connection.
  pause
  exit /b 1
)
python -m PyInstaller --noconfirm --clean --onedir --windowed --name BantayTap ^
  --icon installer\bantaytap.ico ^
  --add-data "bantaytap\web;bantaytap\web" ^
  --add-data "bantaytap\templates;bantaytap\templates" ^
  --hidden-import serial --hidden-import serial.tools.list_ports --hidden-import segno run.py
if errorlevel 1 (
  echo The build failed. Copy the messages above and send them for help.
  pause
  exit /b 1
)
echo.
echo Done. The app is in the folder dist\BantayTap
echo To make an installer, run Build-Installer.bat next.
if not "%1"=="nopause" pause
