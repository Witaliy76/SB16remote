@echo off
setlocal
cd /d "%~dp0" || exit /b 1
rem Run with requirements.txt and PyInstaller installed in the active Python environment.
python -m PyInstaller --noconfirm --onefile --windowed --name SB16remote --add-data "%CD%\ui:ui" --collect-data webview --collect-binaries webview --copy-metadata pywebview --hidden-import webview.platforms.winforms --hidden-import webview.platforms.edgechromium --exclude-module webview.__pyinstaller --hidden-import serial.tools.list_ports_windows --workpath "%TEMP%\SB16StudioBuild\work" --specpath "%TEMP%\SB16StudioBuild" --distpath "%CD%\..\SB16remote-release" studio_entry.py
exit /b %errorlevel%
