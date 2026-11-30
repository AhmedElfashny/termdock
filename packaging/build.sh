#!/bin/sh
# Build dist/termdock_<version>_all.deb from src/
set -e
cd "$(dirname "$0")/.."
version=$(sed -n 's/^__version__ = "\(.*\)"/\1/p' src/lib/termdock/__init__.py)
stage=$(mktemp -d)
trap 'rm -rf "$stage"' EXIT
app="$stage/opt/TermDock"
mkdir -p "$app" "$stage/DEBIAN" "$stage/usr/bin" \
    "$stage/usr/share/applications" "$stage/usr/share/icons/hicolor/scalable/apps"
cp -r src/bin src/lib src/share src/README.txt src/uninstall.sh "$app/"
find "$stage" -name __pycache__ -prune -exec rm -rf {} +
ln -s /opt/TermDock/bin/termdock "$stage/usr/bin/termdock"
ln -s /opt/TermDock/share/termdock.desktop "$stage/usr/share/applications/termdock.desktop"
ln -s /opt/TermDock/share/termdock.svg "$stage/usr/share/icons/hicolor/scalable/apps/termdock.svg"
find "$stage" -type d -exec chmod 755 {} +
find "$stage" -type f -exec chmod 644 {} +
chmod 755 "$app"/bin/* "$app/uninstall.sh"
size=$(du -ks "$stage/opt" | cut -f1)
cat > "$stage/DEBIAN/control" <<CONTROL
Package: termdock
Version: $version
Architecture: all
Maintainer: TermDock maintainers <noreply@localhost>
Installed-Size: $size
Depends: python3 (>= 3.11), python3-gi, gir1.2-gtk-3.0, gir1.2-vte-2.91, python3-paramiko, openssh-client, xauth, freerdp3-x11, tigervnc-viewer, adwaita-icon-theme, librsvg2-common
Section: net
Priority: optional
Description: remote session manager in one window
 Saved SSH, RDP and VNC connections, tabbed terminals with X11 forwarding,
 an SFTP file panel, SSH tunnels, macros and multi-exec.
CONTROL
mkdir -p dist
dpkg-deb --root-owner-group --build "$stage" "dist/termdock_${version}_all.deb" >/dev/null
echo "dist/termdock_${version}_all.deb"
