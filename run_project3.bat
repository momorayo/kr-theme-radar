@echo off
setlocal
chcp 65001 >nul

echo ========================================
echo KR Theme Catalyst Analyzer - Project 3
echo ========================================

REM Move from the root folder into Project 3.
pushd "%~dp0project3"
if errorlevel 1 goto path_error

REM Use the installed Python 3.12 launcher.
where py >nul 2>nul
if errorlevel 1 goto python_error

py -3.12 -m pip install -r requirements.txt
if errorlevel 1 goto install_error

py -3.12 scripts\server.py
if errorlevel 1 goto server_error

goto success

:path_error
echo [ERROR] Could not find or enter the project3 folder.
goto finish_no_popd

:python_error
echo [ERROR] Python launcher (py) was not found.
echo Please check that Python 3.12 is installed.
goto finish

:install_error
echo [ERROR] Dependency installation failed.
echo Check the requirements.txt file and your internet connection.
goto finish

:server_error
echo [ERROR] Project 3 server stopped with an error.
goto finish

:success
echo Project 3 server has stopped.

:finish
popd

:finish_no_popd
echo.
pause
endlocal
