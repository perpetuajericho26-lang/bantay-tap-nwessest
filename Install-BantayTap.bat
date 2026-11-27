@echo off
rem Makes Bantay Tap open like an app (no black window) from this folder.
rem Needs Python from python.org. Run this once; run it again if you move the folder.
cd /d "%~dp0"
title Install Bantay Tap
where python >nul 2>nul
if errorlevel 1 (
  echo Python is not installed on this computer.
  echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  pause
  exit /b 1
)
echo Stopping Bantay Tap if it is running...
python run.py --stop >nul 2>nul
echo Installing the part that reads COM-port scanners and the SMS modem...
python -m pip install --quiet --disable-pip-version-check pyserial segno >nul 2>nul
echo.
choice /c YN /m "Start Bantay Tap automatically when Windows starts (recommended for the gate computer)"
if errorlevel 2 (set "BOOT=no") else (set "BOOT=yes")
powershell -NoProfile -ExecutionPolicy Bypass -File "installer\shortcuts.ps1" -Mode install -Startup %BOOT%
if errorlevel 1 (
  pause
  exit /b 1
)
echo.
echo Opening Bantay Tap...
start "" pythonw run.py
echo You can close this window. From now on, open Bantay Tap from its icon.
echo To stop it: Start menu ^> Bantay Tap ^> Stop Bantay Tap, or Dashboard ^> Settings ^> Stop Bantay Tap.
pause
