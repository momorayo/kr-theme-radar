@echo off
setlocal EnableExtensions
cd /d "%~dp0"
title KR Theme Radar P2
echo.
echo ================================================
echo KR THEME RADAR - PROJECT 2
echo ================================================
echo.
where py >nul 2>&1
if errorlevel 1 goto NO_PY
py -3.12 -c "import sys" >nul 2>&1
if errorlevel 1 goto NO_PY312
if not exist ".venv\Scripts\python.exe" goto CREATE_VENV
goto CHECK_PIP
:CREATE_VENV
echo [SETUP] Creating Python virtual environment...
py -3.12 -m venv ".venv"
if errorlevel 1 goto FAIL
:CHECK_PIP
set "PYTHON=%~dp0.venv\Scripts\python.exe"
"%PYTHON%" -c "import requests" >nul 2>&1
if errorlevel 1 goto INSTALL_REQ
goto CHECK_FILES
:INSTALL_REQ
echo [SETUP] Installing required packages...
"%PYTHON%" -m pip install -r "%~dp0requirements-p2.txt"
if errorlevel 1 goto FAIL
:CHECK_FILES
if not exist "%~dp0project2\scripts\server.py" goto NO_SERVER
echo.
echo [START] Starting P2 server...
echo Keep this window open while using the application.
echo Browser URL: http://127.0.0.1:8766
echo Stop with Ctrl+C.
echo.
"%PYTHON%" "%~dp0project2\scripts\server.py"
echo.
echo [STOP] Server process ended. Exit code: %ERRORLEVEL%
goto END
:NO_PY
echo [ERROR] Python Launcher was not found. Install Python 3.12.
goto FAIL
:NO_PY312
echo [ERROR] Python 3.12 was not found. Install Python 3.12.
goto FAIL
:NO_SERVER
echo [ERROR] project2\scripts\server.py is missing.
goto FAIL
:FAIL
echo.
echo [ERROR] Startup failed. Read the messages above.
:END
echo.
echo Press any key to close this window.
pause >nul
endlocal
