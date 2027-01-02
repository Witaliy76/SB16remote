# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path
from PyInstaller.utils.hooks import collect_data_files
from PyInstaller.utils.hooks import collect_dynamic_libs
from PyInstaller.utils.hooks import copy_metadata

datas = [(str(Path(SPECPATH) / 'ui'), 'ui')]
binaries = []
datas += collect_data_files('webview')
datas += copy_metadata('pywebview')
binaries += collect_dynamic_libs('webview')


a = Analysis(
    [str(Path(SPECPATH) / 'studio_entry.py')],
    pathex=[],
    binaries=binaries,
    datas=datas,
    hiddenimports=['webview.platforms.winforms', 'webview.platforms.edgechromium', 'serial.tools.list_ports_windows'],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=['webview.__pyinstaller'],
    noarchive=False,
    optimize=0,
)
# Windows 10 and 11 supply the system CRT, regardless of build host PATH.
def is_system_crt(entry):
    name = Path(entry[0]).name.lower()
    return name == "ucrtbase.dll" or (name.startswith("api-ms-win-") and name.endswith(".dll"))


a.binaries = [item for item in a.binaries if not is_system_crt(item)]
a.datas = [item for item in a.datas if not is_system_crt(item)]
pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name='SB16remote',
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    upx_exclude=[],
    runtime_tmpdir=None,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
