#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
work="${TIMETRACE_BUILD_DIR:-$PWD/.superpowers/preview}"
stage=$(mktemp -d "$work/payload.XXXXXXXX")
mkdir -p "$stage/usr/bin" "$stage/usr/lib" "$stage/usr/share/applications" "$stage/usr/share/pixmaps"
cp -a "$work/core/timetrace-core" "$stage/usr/lib/timetrace-preview"
install -m755 src-tauri/target/release/timetrace "$stage/usr/lib/timetrace-preview/timetrace-preview"
ln -s ../lib/timetrace-preview/timetrace-preview "$stage/usr/bin/timetrace-preview"
install -m644 src/timetrace/assets/icon.png "$stage/usr/share/pixmaps/timetrace-preview.png"
install -m644 packaging/preview/timetrace-preview.desktop "$stage/usr/share/applications/"
desktop-file-validate "$stage/usr/share/applications/timetrace-preview.desktop"
python3 packaging/preview/test_payload.py "$stage"
if [[ -d "$work/stage" ]]; then mv "$work/stage" "$work/stage.$(date +%s%N)"; fi
mv "$stage" "$work/stage"
