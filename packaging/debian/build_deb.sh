#!/usr/bin/env bash
set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
VERSION="${1:-}"
if [ -z "$VERSION" ]; then
    VERSION="$(sed -n 's/^version[[:space:]]*=[[:space:]]*"\([^"]*\)"/\1/p' "$ROOT_DIR/pyproject.toml" | head -n 1)"
fi
if [ -z "$VERSION" ]; then
    echo "Error: Could not determine package version from pyproject.toml" >&2
    exit 1
fi
DEB_VERSION="$(echo "$VERSION" | sed -E 's/([0-9])(a|b|rc|dev)([0-9]*)$/\1~\2\3/')"

OUT_DIR="$ROOT_DIR/dist"
PKG_NAME="gridcoin-mon"
DEB_FILE="$OUT_DIR/${PKG_NAME}_${DEB_VERSION}_all.deb"

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

APP_DIR="$STAGE/usr/lib/$PKG_NAME"
BIN_DIR="$STAGE/usr/bin"
DESKTOP_DIR="$STAGE/usr/share/applications"
ICON_DIR="$STAGE/usr/share/icons/hicolor/scalable/apps"
DOC_DIR="$STAGE/usr/share/doc/$PKG_NAME"
DEBIAN_DIR="$STAGE/DEBIAN"

mkdir -p "$APP_DIR" "$BIN_DIR" "$DESKTOP_DIR" "$ICON_DIR" "$DOC_DIR" "$DEBIAN_DIR"

cp -f "$ROOT_DIR/gridcoin_gtk.py" "$ROOT_DIR/gridcoin_watch.py" "$APP_DIR/"
for pkg in core gui cli; do
    mkdir -p "$APP_DIR/$pkg"
    (
        cd "$ROOT_DIR/$pkg"
        find . -type d ! -name "__pycache__" -exec mkdir -p "$APP_DIR/$pkg/{}" \;
        find . -type f ! -name "*.pyc" ! -name "*.pyo" ! -path "*/__pycache__/*" \
            -exec cp -f "{}" "$APP_DIR/$pkg/{}" \;
    )
done

chmod 0755 "$APP_DIR/gridcoin_gtk.py" "$APP_DIR/gridcoin_watch.py" "$APP_DIR/core/ssh_askpass.py"
find "$APP_DIR" -type f ! -name "gridcoin_gtk.py" ! -name "gridcoin_watch.py" ! -name "ssh_askpass.py" -exec chmod 0644 {} +
find "$APP_DIR" -type d -exec chmod 0755 {} +

cat > "$BIN_DIR/gridcoin-mon" <<'EOF'
#!/bin/sh
PYTHONPATH=/usr/lib/gridcoin-mon exec python3 -m core.launcher "$@"
EOF

cat > "$BIN_DIR/gridcoin-gtk" <<'EOF'
#!/bin/sh
exec python3 /usr/lib/gridcoin-mon/gridcoin_gtk.py "$@"
EOF

cat > "$BIN_DIR/gridcoin-watch" <<'EOF'
#!/bin/sh
exec python3 /usr/lib/gridcoin-mon/gridcoin_watch.py "$@"
EOF
chmod 0755 "$BIN_DIR/gridcoin-mon" "$BIN_DIR/gridcoin-gtk" "$BIN_DIR/gridcoin-watch"

cat > "$DESKTOP_DIR/org.gridcoin.monitor.desktop" <<'EOF'
[Desktop Entry]
Type=Application
Name=Gridcoin Monitor
Comment=Monitor and control local and remote Gridcoin daemons over encrypted SSH tunnels
Exec=/usr/bin/gridcoin-gtk
Icon=gridcoin-mon
StartupWMClass=org.gridcoin.monitor
Terminal=false
Categories=Finance;Network;System;Monitor;Utility;
Keywords=Gridcoin;GRC;BOINC;Staking;Wallet;Daemon;Monitor;
EOF
chmod 0644 "$DESKTOP_DIR/org.gridcoin.monitor.desktop"

for svg in gridcoin-mon.svg gridcoin-mon-green.svg gridcoin-mon-yellow.svg gridcoin-mon-red.svg; do
    if [ -f "$ROOT_DIR/gui/icons/hicolor/scalable/apps/$svg" ]; then
        cp -f "$ROOT_DIR/gui/icons/hicolor/scalable/apps/$svg" "$ICON_DIR/$svg"
        chmod 0644 "$ICON_DIR/$svg"
    fi
done

if [ -f "$ROOT_DIR/LICENSE" ]; then
    cp -f "$ROOT_DIR/LICENSE" "$DOC_DIR/copyright"
    chmod 0644 "$DOC_DIR/copyright"
fi

INSTALLED_KB="$(du -sk "$STAGE/usr" | awk '{print $1}')"

cat > "$DEBIAN_DIR/control" <<EOF
Package: $PKG_NAME
Version: $DEB_VERSION
Section: utils
Priority: optional
Architecture: all
Maintainer: Tarmo Ilves <https://github.com/TarmoIlves/gridcoin_mon>
Homepage: https://github.com/TarmoIlves/gridcoin_mon
Depends: python3 (>= 3.9), python3-gi, python3-gi-cairo, gir1.2-gtk-4.0
Recommends: openssh-client
Suggests: gridcoinresearchd
Installed-Size: $INSTALLED_KB
Description: GTK 4 desktop and terminal monitor for local and remote Gridcoin daemons
 Gridcoin Monitor (gridcoin_mon) is a fast, zero-pip-dependency GTK 4 desktop
 (gridcoin-gtk) and interactive Terminal TUI (gridcoin-watch) client for
 monitoring and controlling local and remote headless gridcoinresearchd nodes.
 .
 Connects locally over loopback JSON-RPC or remotely over mandatory encrypted
 OpenSSH tunnels (with optional ProxyJump), featuring full Mainnet & Testnet
 support, Wallet & Staking controls, UTXO Coin Control, Address Book & QR codes,
 BOINC Research/MRC/Side-Staking, Polls & Voting, On-Chain Statistics Charts,
 Wallet Safety Alerts, System Tray status dot, and Multi-Node Fleet Overview.
EOF
chmod 0644 "$DEBIAN_DIR/control"

cat > "$DEBIAN_DIR/postinst" <<'EOF'
#!/bin/sh
set -e
if command -v python3 >/dev/null 2>&1; then
    python3 -m compileall -q /usr/lib/gridcoin-mon || true
fi
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications >/dev/null 2>&1 || true
fi
exit 0
EOF

cat > "$DEBIAN_DIR/prerm" <<'EOF'
#!/bin/sh
set -e
case "$1" in
    remove|upgrade|deconfigure)
        if [ -d /usr/lib/gridcoin-mon ]; then
            find /usr/lib/gridcoin-mon -type d -name "__pycache__" -exec rm -rf {} + 2>/dev/null || true
            find /usr/lib/gridcoin-mon -type f \( -name "*.pyc" -o -name "*.pyo" \) -delete 2>/dev/null || true
        fi
        ;;
esac
exit 0
EOF

cat > "$DEBIAN_DIR/postrm" <<'EOF'
#!/bin/sh
set -e
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t /usr/share/icons/hicolor >/dev/null 2>&1 || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications >/dev/null 2>&1 || true
fi
exit 0
EOF

chmod 0755 "$STAGE" "$DEBIAN_DIR" "$DEBIAN_DIR/postinst" "$DEBIAN_DIR/prerm" "$DEBIAN_DIR/postrm"
find "$STAGE/usr" -type d -exec chmod 0755 {} +

mkdir -p "$OUT_DIR"
dpkg-deb --root-owner-group --build "$STAGE" "$DEB_FILE"
echo "Built: $DEB_FILE ($(du -h "$DEB_FILE" | awk '{print $1}'))"
