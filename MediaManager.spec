# -*- mode: python ; coding: utf-8 -*-
from pathlib import Path

ROOT = Path(SPECPATH).resolve()
script = ROOT / "MediaManager.pyw"
icon = ROOT / "AppIcon.ico"
assets = ROOT / "assets"

if not script.is_file():
    raise FileNotFoundError(f"Missing application entry point: {script}")
if not icon.is_file():
    raise FileNotFoundError(f"Missing application icon: {icon}")

datas = []
if assets.is_dir():
    # PyInstaller accepts a directory tree here; an empty/missing assets folder is OK.
    datas.append((str(assets), "assets"))

a = Analysis(
    [str(script)],
    pathex=[str(ROOT)],
    binaries=[],
    datas=datas,
    hiddenimports=["vlc", "yt_dlp", "PIL", "customtkinter"],
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=[],
    noarchive=False,
)
pyz = PYZ(a.pure, a.zipped_data)
exe = EXE(
    pyz, a.scripts, a.binaries, a.zipfiles, a.datas, [],
    name="Media Manager",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
    icon=str(icon),
)
