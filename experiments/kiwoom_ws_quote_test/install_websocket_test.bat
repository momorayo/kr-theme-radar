@echo off
setlocal
cd /d "%~dp0.."
where py >nul 2>&1
if errorlevel 1 goto NO_PY
if not exist ".venv\Scripts\python.exe" goto CREATE_VENV
"%~dp0..\.venv\Scripts\python.exe" -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 goto FAIL
goto DONE
:CREATE_VENV
py -3.12 -m venv ".venv"
if errorlevel 1 goto FAIL
"%~dp0..\.venv\Scripts\python.exe" -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 goto FAIL
goto DONE
:NO_PY
echo [ERROR] Python Launcher (py) was not found.
goto FAIL
:FAIL
echo [ERROR] WebSocket test dependency setup failed.
:DONE
echo.
pause
endlocal
