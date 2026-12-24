# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build spec for Card Process System.

Build:
    build.bat
or:
    python -m PyInstaller --noconfirm --clean CardProcessSystem.spec

Output:
    dist/CardProcessSystem.exe

One-file build: the EXE contains Python, PyQt6, pyscard, the scr3310v2
ATR/reader library and the vendored keyence_kv package. Copy that single
file to any Windows PC and run it.
"""

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=[
        ("assets/techware_logo.jpg", "assets"),
        ("assets/app_icon.ico", "assets"),
    ],
    hiddenimports=[
        "PyQt6.QtWidgets",
        "PyQt6.QtCore",
        "PyQt6.QtGui",
        # pyscard reaches its backend through indirect imports that the
        # dependency scanner does not follow.
        "smartcard",
        "smartcard.System",
        "smartcard.CardConnection",
        "smartcard.Exceptions",
        "smartcard.scard",
        # Imported lazily when the PLC connects.
        "app.plc",
        # Vendored SCR3310 V2 contact-reader library (future ATR work);
        # imported lazily, so it must be named for the single-file EXE.
        "scr3310v2",
        "scr3310v2.reader",
        "scr3310v2.transport",
        "scr3310v2.models",
        "scr3310v2.constants",
        "scr3310v2.exceptions",
        "scr3310v2.cli",
    ],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[
        "tkinter",
        "pytest",
        "matplotlib",
        "PIL",
        "PySide6",
        "shiboken6",
        "PyQt6.QtWebEngineCore",
        "PyQt6.QtWebEngineWidgets",
        "PyQt6.QtMultimedia",
        "PyQt6.QtBluetooth",
        "PyQt6.Qt3DCore",
        "PyQt6.QtQuick",
        "PyQt6.QtQml",
    ],
    noarchive=False,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="CardProcessSystem",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,          # GUI application - no console window
    icon="assets/app_icon.ico",
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
