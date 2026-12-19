#!/usr/bin/env bash
set -euo pipefail
test "$(uname -m)" = arm64
mkdir -p build/native dist
python -m PyInstaller --clean --noconfirm --onefile --console --name timetrace-core \
  --specpath build/native --paths src --collect-data timetrace.assets --collect-data tzdata \
  --hidden-import timetrace.backends.macos --hidden-import AppKit --hidden-import Quartz \
  packaging/desktop/core_entry.py
app=build/native/image/TimeTrace.app
mkdir -p "$app/Contents/MacOS" "$app/Contents/Resources"
install -m755 src-tauri/target/release/timetrace "$app/Contents/MacOS/TimeTrace"
install -m755 dist/timetrace-core "$app/Contents/MacOS/timetrace-core"
install -m644 packaging/desktop/TimeTrace.icns "$app/Contents/Resources/TimeTrace.icns"
python - "$app" <<'PY'
import plistlib, sys
from timetrace import __version__
from pathlib import Path
info = dict(CFBundleExecutable="TimeTrace", CFBundleName="TimeTrace",
            CFBundleIdentifier="org.timetrace.app", CFBundleIconFile="TimeTrace.icns",
            CFBundlePackageType="APPL", CFBundleVersion=__version__,
            CFBundleShortVersionString=__version__, LSMinimumSystemVersion="12.0",
            NSHighResolutionCapable=True,
            NSLocalNetworkUsageDescription="TimeTrace синхронизирует историю устройств в локальной сети.")
(Path(sys.argv[1]) / "Contents/Info.plist").write_bytes(plistlib.dumps(info))
PY
plutil -lint "$app/Contents/Info.plist"
file "$app/Contents/MacOS/"*
codesign --force --sign - "$app/Contents/MacOS/timetrace-core"
codesign --force --sign - "$app"
codesign --verify --deep --strict "$app"
"$app/Contents/MacOS/TimeTrace" --check-webview
python packaging/desktop/build_dmg.py "$app" dist
