#!/usr/bin/env bash
set -euo pipefail
export HOME=/tmp/user
mkdir -p "$HOME"
cd /tmp
common=(-s dir -n timetrace -v 1.0.0 --license MIT
    --description 'TimeTrace desktop activity tracker'
    --maintainer 'TimeTrace <noreply@localhost>' -C /stage)
fpm -f "${common[@]}" -t deb --architecture amd64 --deb-compression xz \
    -d 'libc6 (>= 2.35)' -d librsvg2-bin -d libgtk-3-0 -d libwebkit2gtk-4.1-0 -d libsoup-3.0-0 \
    -d libayatana-appindicator3-1 -d libwayland-client0 -d libdbus-1-3 \
    -p /out/timetrace_1.0.0_amd64.deb usr
fpm -f "${common[@]}" -t rpm --architecture x86_64 --rpm-compression xz --rpm-rpmbuild-define "_build_id_links none" \
    -d 'glibc >= 2.35' -d /usr/bin/rsvg-convert -d 'libgtk-3.so.0()(64bit)' -d 'libwebkit2gtk-4.1.so.0()(64bit)' \
    -d 'libsoup-3.0.so.0()(64bit)' -d 'libappindicator3.so.1()(64bit)' \
    -d 'libwayland-client.so.0()(64bit)' -d 'libdbus-1.so.3()(64bit)' \
    -p /out/timetrace-1.0.0-1.x86_64.rpm usr
