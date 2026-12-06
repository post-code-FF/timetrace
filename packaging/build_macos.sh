#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")/.."
root=$PWD
python=${PYTHON:-python3}
"$python" - <<'CHECK'
import platform
import sys

if sys.platform != "darwin" or platform.machine() != "arm64":
    raise SystemExit("Run this build with a native arm64 Python on macOS.")
if not (3, 11) <= sys.version_info[:2] <= (3, 13):
    raise SystemExit("The macOS build requires Python 3.11 through 3.13.")
CHECK
version=$("$python" -c 'import sys; sys.path.insert(0, "src"); from timetrace import __version__; print(__version__)')
output=${1:-"$root/dist"}
mkdir -p "$output"
output="$(cd "$output" && pwd)"
app="$output/TimeTrace.app"
dmg="$output/TimeTrace-$version-macOS-arm64.dmg"
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT

iconset="$tmp/TimeTrace.iconset"
mkdir "$iconset"
icon_source=src/timetrace/assets/macos-icon.png
for size in 16 32 128 256 512; do
    sips -z "$size" "$size" "$icon_source" --out "$iconset/icon_${size}x${size}.png" >/dev/null
    sips -z "$((size * 2))" "$((size * 2))" "$icon_source" --out "$iconset/icon_${size}x${size}@2x.png" >/dev/null
done
iconutil -c icns "$iconset" -o "$tmp/TimeTrace.icns"

export TIMETRACE_BUILD_ICON="$tmp/TimeTrace.icns"
"$python" -m PyInstaller --noconfirm --clean --distpath "$output" --workpath "$tmp/build" packaging/macos.spec
codesign --verify --deep --strict "$app"

mkdir "$tmp/image"
ditto "$app" "$tmp/image/TimeTrace.app"
ln -s /Applications "$tmp/image/Applications"
hdiutil create -ov -format UDZO -fs HFS+ -volname "TimeTrace $version" -srcfolder "$tmp/image" "$dmg"
codesign --sign - "$dmg"
hdiutil verify "$dmg"
