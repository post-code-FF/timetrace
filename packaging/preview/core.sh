#!/usr/bin/env bash
# Run in the private Linux runtime builder, with read-only inputs.
set -euo pipefail
export HOME=/tmp/build-user
mkdir -p "$HOME" /tmp/project
cd /tmp/project
cp -R /source/timetrace .
# Change identifiers only in the packaged copy. Old and preview trackers may coexist.
sed -i 's/^APP_SLUG = "timetrace"$/APP_SLUG = "timetrace-preview"/' timetrace/paths.py
sed -i 's/org\.timetrace\.App"/org.timetrace.Preview"/g' timetrace/backends/session_bus.py timetrace/assets/kwin_script/contents/code/main.js
sed -i 's/timetrace-active-window/timetrace-preview-active-window/g' timetrace/backends/window_kwin.py timetrace/assets/kwin_script/metadata.json
sed -i 's/timetrace@timetrace.app/timetrace-preview@timetrace.app/g;s|/org/timetrace/Bridge|/org/timetrace/PreviewBridge|g' \
    timetrace/backends/{gnome_extension,session_gnome}.py timetrace/assets/gnome_extension/{metadata.json,extension.js}
uv pip install --offline --no-deps --target /tmp/deps /wheels/*.whl
export PYTHONPATH=/tmp/project:/tmp/deps
cat > entry.py <<'PY'
import sys
from timetrace.service import run_service

sys.stdin.reconfigure(encoding="utf-8")
sys.stdout.reconfigure(encoding="utf-8")
raise SystemExit(run_service(sys.stdin,sys.stdout))
PY
python -c 'from timetrace import paths; assert paths.APP_SLUG=="timetrace-preview"; from timetrace.service import Core; import cryptography,psutil,jeepney,PIL,pywayland'
pyinstaller -y --name timetrace-core --distpath /out --onedir --paths /tmp/project --paths /tmp/deps \
    --collect-data timetrace.assets --hidden-import Xlib.ext.screensaver --hidden-import _cffi_backend \
    --exclude-module PySide6 --exclude-module shiboken6 --exclude-module pytest --exclude-module tkinter entry.py
grep -q 'org.timetrace.Preview' /out/timetrace-core/_internal/timetrace/assets/kwin_script/contents/code/main.js
