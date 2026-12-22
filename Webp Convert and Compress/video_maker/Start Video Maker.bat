@echo off
setlocal
cd /d "%~dp0"

set "PY=python"
where python >nul 2>nul
if errorlevel 1 set "PY=py"

%PY% -c "import sys; sys.exit(0 if sys.version_info >= (3, 9) else 1)" >nul 2>nul
if errorlevel 1 (
  echo.
  echo Python 3 was not found on this computer.
  echo Install Python from https://www.python.org/downloads/ and tick "Add python.exe to PATH".
  echo.
  pause
  exit /b 1
)

%PY% -c "import cv2, numpy, PIL" >nul 2>nul
if errorlevel 1 (
  echo.
  echo Installing needed parts. This happens once and needs the internet...
  %PY% -m pip install -r requirements.txt
  if errorlevel 1 (
    echo.
    echo Could not install the needed parts. Check your internet and try again.
    echo.
    pause
    exit /b 1
  )
)

%PY% app.py
if errorlevel 1 pause
