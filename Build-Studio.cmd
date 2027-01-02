@echo off
setlocal
cd /d "%~dp0" || exit /b 1
rem Run with requirements.txt and PyInstaller installed in the active Python environment.
for /f "delims=" %%P in ('python -c "import sys; print(sys.executable)"') do set "STUDIO_PY=%%P"
if not defined STUDIO_PY exit /b 1
set "PATH=%SystemRoot%\System32;%SystemRoot%"
"%STUDIO_PY%" -m PyInstaller --clean --noconfirm --workpath "%TEMP%\SB16StudioBuild\work" --distpath "%CD%\..\SB16remote-release" SB16remote.spec
exit /b %errorlevel%
