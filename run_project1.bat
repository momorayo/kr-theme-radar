@echo off
setlocal
chcp 65001 >nul
cd /d "%~dp0"

if not exist ".\project1\scripts\server.py" (
  echo ERROR: project1\scripts\server.py was not found.
  echo Extract the ZIP contents into the kr-theme-radar project root.
  pause
  exit /b 1
)

py -3.12 -c "import requests" >nul 2>&1
if errorlevel 1 (
  echo Installing required Python package: requests
  py -3.12 -m pip install requests
  if errorlevel 1 (
    echo ERROR: Could not install requests.
    pause
    exit /b 1
  )
)

start "KR Theme Data Viewer Server" cmd /k py -3.12 ".\project1\scripts\server.py"
timeout /t 2 /nobreak >nul
start "" "http://127.0.0.1:8765"
exit /b 0
