#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")/../.."
work="${TIMETRACE_BUILD_DIR:-$PWD/packaging/out/desktop}"
stage=$(mktemp -d "$work/payload.XXXXXXXX")
mkdir -p "$stage/usr/bin" "$stage/usr/lib" "$stage/usr/share/applications" "$stage/usr/share/pixmaps"
cp -a "$work/core/timetrace-core" "$stage/usr/lib/timetrace"
install -m755 src-tauri/target/release/timetrace "$stage/usr/lib/timetrace/timetrace"
ln -s ../lib/timetrace/timetrace "$stage/usr/bin/timetrace"
install -m644 src/timetrace/assets/icon.png "$stage/usr/share/pixmaps/timetrace.png"
install -m644 packaging/timetrace.desktop "$stage/usr/share/applications/"
desktop-file-validate "$stage/usr/share/applications/timetrace.desktop"
python3 packaging/desktop/test_payload.py "$stage"
if [[ -d "$work/stage" ]]; then mv "$work/stage" "$work/stage.$(date +%s%N)"; fi
mv "$stage" "$work/stage"
