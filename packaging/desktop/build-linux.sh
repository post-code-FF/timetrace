#!/usr/bin/env bash
# Build the Tauri shell locally and freeze the service in the 2.35 container.
set -euo pipefail
cd "$(dirname "$0")/../.."
unset TAURI_CONFIG
mkdir -p packaging/out
export TIMETRACE_BUILD_DIR
TIMETRACE_BUILD_DIR=$(mktemp -d "$PWD/packaging/out/desktop.XXXXXXXX")
d=$TIMETRACE_BUILD_DIR
mkdir -p "$d"/{core,wheels,packages,arch}
npm --prefix web ci
npm --prefix web run build
cargo build --manifest-path src-tauri/Cargo.toml --release --locked
python3 -m pip download --only-binary=:all: --no-deps --python-version 3.14 \
    -d "$d/wheels" cryptography==51.0.1 psutil==7.2.2 Pillow==13.0.0 jeepney==0.9.0 tzdata==2026.6
container=(docker run --rm --network none --user "$(id -u):$(id -g)" -v "$PWD/packaging/desktop:/scripts:ro")
"${container[@]}" -v "$PWD/src:/source:ro" -v "$d/wheels:/wheels:ro" -v "$d/core:/out" \
    timetrace-build-glibc-2.35 bash /scripts/core.sh
bash packaging/desktop/stage.sh
"${container[@]}" -v "$d/stage:/stage:ro" -v "$d/packages:/out" timetrace-fpm bash /scripts/deb-rpm.sh
cp "$d/packages/"*.deb "$d/arch/"
checksum=$(sha256sum "$d/arch/"*.deb | cut -d' ' -f1)
sed "s/^sha256sums=.*/sha256sums=('$checksum')/" packaging/PKGBUILD > "$d/arch/PKGBUILD"
(cd "$d/arch" && PKGDEST="$d/packages" makepkg --nodeps --noconfirm)
(cd "$d/packages" && sha256sum *.deb *.rpm *.pkg.tar.zst > SHA256SUMS)
echo "$d/packages"
