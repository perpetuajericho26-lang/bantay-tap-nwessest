@echo off
rem Starts Bantay Tap from the source files. Needs Python 3.10 or newer from python.org.
cd /d "%~dp0"
where python >nul 2>nul
if errorlevel 1 (
  echo Python is not installed on this computer.
  echo Install it from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  pause
  exit /b 1
)
title Bantay Tap - keep this window open
python run.py
pause
