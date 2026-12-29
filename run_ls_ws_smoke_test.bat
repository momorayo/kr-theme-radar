@echo off
setlocal EnableExtensions
cd /d "%~dp0"
set "PYTHON=%~dp0.venv\Scripts\python.exe"
if not exist "%PYTHON%" (
  echo [ERROR] P2 virtual environment not found. Run run_project2.bat once first.
  pause
  exit /b 1
)
"%PYTHON%" -c "import websocket" >nul 2>&1
if errorlevel 1 (
  echo [SETUP] Installing websocket-client...
  "%PYTHON%" -m pip install websocket-client
  if errorlevel 1 goto FAIL
)
"%PYTHON%" "%~dp0project2\scripts\ls_ws_smoke_test.py" %*
goto END
:FAIL
echo [ERROR] websocket-client installation failed.
:END
echo.
pause
endlocal
