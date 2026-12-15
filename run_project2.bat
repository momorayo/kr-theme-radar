@echo off
setlocal
cd /d "%~dp0"
where py >nul 2>&1
if errorlevel 1 (
  echo Python launcher not found. Install Python 3.12 and try again.
  pause
  exit /b 1
)
py -3.12 -c "import sys; print(sys.version)" >nul 2>&1
if errorlevel 1 (
  echo Python 3.12 was not found.
  pause
  exit /b 1
)
if not exist ".\project2\scripts\server.py" (
  echo Project 2 files are missing. Extract the ZIP into the project root.
  pause
  exit /b 1
)
start "" http://127.0.0.1:8766
py -3.12 ".\project2\scripts\server.py"
pause
