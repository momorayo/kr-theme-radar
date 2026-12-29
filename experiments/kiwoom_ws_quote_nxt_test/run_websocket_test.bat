@echo off
setlocal
cd /d "%~dp0.."
if not exist ".venv\Scripts\python.exe" goto NO_VENV
"%~dp0..\.venv\Scripts\python.exe" "%~dp0test_kiwoom_ws_quotes.py" --exchange NXT --scopes 10,30,50,100,120 --wait 20
if errorlevel 1 echo [WARN] Benchmark ended with an error. Review the message above.
goto DONE
:NO_VENV
echo [ERROR] .venv not found. Run kiwoom_ws_quote_test\install_websocket_test.bat first.
:DONE
echo.
pause
endlocal
