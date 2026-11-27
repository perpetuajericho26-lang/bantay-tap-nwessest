@echo off
rem Makes the Windows installer dist\BantayTap-Setup-0.6.0.exe
rem Double-click it on a Windows 10 or 11 PC with internet. It installs what it needs.
cd /d "%~dp0"
title Building the Bantay Tap installer
where python >nul 2>nul
if errorlevel 1 (
  echo Python is needed to build the installer ^(not to use Bantay Tap^). Installing it now...
  winget install -e --id Python.Python.3.12 --scope user --accept-package-agreements --accept-source-agreements
  if errorlevel 1 (
    echo Could not install Python automatically. Install it from https://www.python.org/downloads/
    echo and tick "Add python.exe to PATH", then run this file again.
    pause
    exit /b 1
  )
  echo.
  echo Python is installed. Close this window and double-click Build-Installer.bat again.
  pause
  exit /b 0
)
set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%ProgramFiles%\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
if not exist "%ISCC%" (
  echo Installing Inno Setup, the free tool that makes the installer...
  winget install -e --id JRSoftware.InnoSetup --accept-package-agreements --accept-source-agreements
  set "ISCC=%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe"
  if not exist "%ProgramFiles(x86)%\Inno Setup 6\ISCC.exe" set "ISCC=%LOCALAPPDATA%\Programs\Inno Setup 6\ISCC.exe"
)
if not exist "%ISCC%" (
  echo Could not install Inno Setup automatically. Get it free from https://jrsoftware.org/isdl.php
  echo then run this file again.
  pause
  exit /b 1
)
call Build-Windows-App.bat nopause
if errorlevel 1 exit /b 1
"%ISCC%" installer\BantayTap.iss
if errorlevel 1 (
  echo The installer could not be built. Copy the messages above and send them for help.
  pause
  exit /b 1
)
echo.
echo Done. The installer is: dist\BantayTap-Setup-0.6.0.exe
echo Give that one file to schools. It does not need Python.
explorer dist
pause
