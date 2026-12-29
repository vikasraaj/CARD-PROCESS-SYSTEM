# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller build spec for Card Process System.

Build:
    build.bat
or:
    python -m PyInstaller --noconfirm --clean CardProcessSystem.spec

Output:
    dist/CardProcessSystem.exe

One-file build: the EXE contains Python, PyQt6, pyscard, the extended ATR
(Identiv SCR3310 V2) library and the vendored keyence_kv package. Copy that
single file to any Windows PC and run it.
"""

a = Analysis(
    ["main.py"],
    pathex=[],
    binaries=[],
    datas=[
        ("assets/techware_logo.jpg", "assets"),
        ("assets/app_icon.ico", "assets"),
        ("assets/devices/*.png", "assets/devices"),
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
        # PLC busy/ready/result bit definitions (future use; not polled yet).
        "app.plc_busy",
        "app.plc_ready",
        "app.plc_results",
        # Vendored SCR3310 V2 contact-reader library, extended ATR
        # (future ATR work); imported lazily, so it must be named for
        # the single-file EXE to include it.
        "app.extended_atr",
        "app.extended_atr.reader",
        "app.extended_atr.transport",
        "app.extended_atr.models",
        "app.extended_atr.constants",
        "app.extended_atr.exceptions",
        "app.extended_atr.cli",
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
    name="CardProcessSystem_v0.9.056",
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
