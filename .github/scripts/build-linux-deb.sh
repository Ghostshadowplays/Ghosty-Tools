#!/usr/bin/env bash
set -euo pipefail

binary=$1
version=$2
output=$3
if ! [[ "$version" =~ ^v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)$ ]]; then
    echo "Invalid release version: $version" >&2
    exit 1
fi
version="${version#v}"
dpkg --validate-version "$version"

package=$(mktemp -d)
trap 'rm -rf -- "$package"' EXIT
install -Dm755 "$binary" "$package/usr/bin/ghostytools"
install -Dm644 images/logo.png "$package/usr/share/pixmaps/ghostytools.png"
mkdir -p "$package/DEBIAN" "$package/usr/share/applications"
cat > "$package/DEBIAN/control" <<EOF
Package: ghostytools
Version: $version
Section: utils
Priority: optional
Architecture: amd64
Maintainer: Ghostshadow <ghosty@ghostyware.com>
Depends: libegl1, libgl1, libxkbcommon-x11-0, libxcb-cursor0
Recommends: xclip | xsel
Description: Ghosty Tools system workspace
 Desktop tools for system monitoring, diagnostics and maintenance.
EOF
cat > "$package/usr/share/applications/ghostytools.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Ghosty Tools
Comment=Monitor and maintain your system
Exec=ghostytools
Icon=ghostytools
Terminal=false
Categories=System;Utility;
EOF
dpkg-deb --root-owner-group --build "$package" "$output"
dpkg-deb --contents "$output"
