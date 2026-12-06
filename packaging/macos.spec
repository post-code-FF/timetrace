# -*- mode: python ; coding: utf-8 -*-
import os
import sys
from pathlib import Path

source = Path(SPECPATH).parent / "src"
sys.path.insert(0, str(source))
from timetrace import __version__

a = Analysis(
    ["entry_point.py"],
    pathex=[str(source)],
    datas=[
        (str(source / "timetrace/assets" / asset), "timetrace/assets")
        for asset in ("macos-icon.png", "application.svg", "macos-tray.svg")
    ],
    excludes=[
        "PySide6.QtDBus", "PySide6.QtPdf", "PySide6.QtWebEngineCore",
        "PySide6.QtWebEngineWidgets", "PySide6.QtWebEngineQuick", "Xlib", "pywayland",
    ],
)
pyz = PYZ(a.pure)
exe = EXE(pyz, a.scripts, exclude_binaries=True, name="TimeTrace",
          console=False, target_arch="arm64")
coll = COLLECT(exe, a.binaries, a.datas, name="TimeTrace")
app = BUNDLE(
    coll,
    name="TimeTrace.app",
    icon=os.environ["TIMETRACE_BUILD_ICON"],
    bundle_identifier="org.timetrace.app",
    version=__version__,
    info_plist={
        "CFBundleDisplayName": "TimeTrace",
        "CFBundleShortVersionString": __version__,
        "CFBundleVersion": __version__,
        "LSMinimumSystemVersion": "12.0",
        "NSLocalNetworkUsageDescription": "TimeTrace синхронизирует историю между вашими устройствами в локальной сети.",
        "NSHighResolutionCapable": True,
    },
)
