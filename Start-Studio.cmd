@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if /i "%~1"=="--check" (
  python app.py --v1 --help
  exit /b
)
python app.py --v1
if errorlevel 1 pause
