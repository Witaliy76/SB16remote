@echo off
setlocal
cd /d "%~dp0" || exit /b 1
if /i "%~1"=="--check" (
  python app.py --demo --v1 --volume-on-subscribe --help
  exit /b
)
python app.py --demo --v1 --volume-on-subscribe
if errorlevel 1 pause
