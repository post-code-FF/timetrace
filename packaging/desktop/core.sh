#!/usr/bin/env bash
# Run in the private Linux runtime builder, with read-only inputs.
set -euo pipefail
export HOME=/tmp/build-user
mkdir -p "$HOME" /tmp/project
cd /tmp/project
cp -R /source/timetrace .
uv pip install --offline --no-deps --target /tmp/deps /wheels/*.whl
export PYTHONPATH=/tmp/project:/tmp/deps
cp /scripts/core_entry.py entry.py
python -c 'from timetrace import paths; assert paths.APP_SLUG=="timetrace"; from timetrace.service import Core; import cryptography,psutil,jeepney,PIL,pywayland'
pyinstaller -y --name timetrace-core --distpath /out --onedir --paths /tmp/project --paths /tmp/deps \
    --collect-data timetrace.assets --collect-all tzdata --hidden-import Xlib.ext.screensaver --hidden-import _cffi_backend \
    --exclude-module PySide6 --exclude-module shiboken6 --exclude-module pytest --exclude-module tkinter entry.py
grep -q 'org.timetrace.App' /out/timetrace-core/_internal/timetrace/assets/kwin_script/contents/code/main.js
