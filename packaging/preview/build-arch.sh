#!/usr/bin/env bash
# Native Arch preview only. Use the project's venv with PyInstaller and desktop dependencies.
set -euo pipefail
cd "$(dirname "$0")/../.."
export PATH="$PWD/.venv/bin:$PATH"
export TIMETRACE_BUILD_DIR="$PWD/.superpowers/preview"
export TIMETRACE_PREVIEW_VERSION=1.1.0-preview.1
export TAURI_CONFIG="{\"identifier\":\"org.timetrace.preview\",\"productName\":\"TimeTrace Preview\",\"version\":\"$TIMETRACE_PREVIEW_VERSION\"}"
d=$TIMETRACE_BUILD_DIR
mkdir -p "$d"/{core,arch,packages}
npm --prefix web run build
cargo build --manifest-path src-tauri/Cargo.toml --release --locked
bash packaging/preview/core.sh --native
bash packaging/preview/stage.sh
cp packaging/preview/PKGBUILD "$d/arch/"
(cd "$d/arch" && PKGDEST="$d/packages" makepkg --noconfirm --clean)
