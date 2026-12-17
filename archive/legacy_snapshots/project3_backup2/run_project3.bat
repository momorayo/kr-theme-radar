@echo off
chcp 65001 >nul
setlocal
cd /d "%~dp0.."
echo ========================================
echo KR Theme Catalyst Analyzer - Project 3
echo ========================================
python -m pip install -r "%~dp0requirements.txt"
if errorlevel 1 (
  echo [ERROR] requests 설치에 실패했습니다.
  pause
  exit /b 1
)
python "%~dp0scripts\server.py"
if errorlevel 1 (
  echo [ERROR] P3 실행 중 오류가 발생했습니다.
  pause
)
endlocal
