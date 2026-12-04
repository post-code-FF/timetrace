#!/usr/bin/env bash
set -euo pipefail

project="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
sdk="${ANDROID_HOME:-${ANDROID_SDK_ROOT:-}}"
if [[ -z "$sdk" ]]; then
    echo "Set ANDROID_HOME to an Android SDK with platform 35 and Build Tools 35.0.0." >&2
    exit 1
fi
tools="${TIMETRACE_ANDROID_BUILD_TOOLS:-$sdk/build-tools/35.0.0}"
platform="$sdk/platforms/android-35/android.jar"
out="${TIMETRACE_ANDROID_OUT:-$project/out}"
mkdir -p "$out"
work="$(mktemp -d)"
trap 'rm -rf "$work"' EXIT
mkdir -p "$work/res/drawable" "$work/classes" "$work/dex"
cp "$project/../src/timetrace/assets/icon.png" "$work/res/drawable/timetrace.png"

"$tools/aapt2" compile --dir "$work/res" -o "$work/resources.zip"
"$tools/aapt2" link -I "$platform" --manifest "$project/AndroidManifest.xml" \
    -o "$work/resources.apk" "$work/resources.zip"
mapfile -d '' sources < <(find "$project/src" -name '*.java' -print0)
javac --release 8 -classpath "$platform" -d "$work/classes" "${sources[@]}"
jar cf "$work/classes.jar" -C "$work/classes" .
"$tools/d8" --min-api 26 --lib "$platform" --output "$work/dex" "$work/classes.jar"
jar ufM "$work/resources.apk" -C "$work/dex" classes.dex
"$tools/zipalign" -f 4 "$work/resources.apk" "$work/aligned.apk"

signing_dir="${XDG_DATA_HOME:-$HOME/.local/share}/timetrace"
keystore="$signing_dir/android-debug.keystore"
if [[ ! -f "$keystore" ]]; then
    mkdir -p "$signing_dir"
    (umask 077 && keytool -genkeypair -keystore "$keystore" -storepass android \
        -alias androiddebugkey -keypass android -keyalg RSA -keysize 2048 -validity 10000 \
        -dname "CN=TimeTrace Debug, O=TimeTrace, C=US")
fi
"$tools/apksigner" sign --ks "$keystore" --ks-key-alias androiddebugkey \
    --ks-pass pass:android --key-pass pass:android --out "$work/TimeTrace.apk" "$work/aligned.apk"
"$tools/apksigner" verify --verbose "$work/TimeTrace.apk"
cp "$work/TimeTrace.apk" "$out/TimeTrace.apk"
printf 'APK: %s\n' "$out/TimeTrace.apk"
