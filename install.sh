#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="$HOME/.local/bin"
APP_DIR="$HOME/.local/share/applications"
ICON_DIR="$HOME/.local/share/icons/hicolor/scalable/apps"

chmod +x "$REPO_DIR/gridcoin_watch.py" "$REPO_DIR/gridcoin_gtk.py" "$REPO_DIR/core/ssh_askpass.py"

mkdir -p "$BIN_DIR" "$APP_DIR" "$ICON_DIR"
ln -sf "$REPO_DIR/gridcoin_watch.py" "$BIN_DIR/gridcoin-watch"
ln -sf "$REPO_DIR/gridcoin_gtk.py" "$BIN_DIR/gridcoin-gtk"
cat > "$BIN_DIR/gridcoin-mon" <<EOF
#!/bin/sh
PYTHONPATH="$REPO_DIR" exec python3 -m core.launcher "\$@"
EOF
chmod +x "$BIN_DIR/gridcoin-mon"

for svg in gridcoin-mon.svg gridcoin-mon-green.svg gridcoin-mon-yellow.svg gridcoin-mon-red.svg; do
    if [ -f "$REPO_DIR/gui/icons/hicolor/scalable/apps/$svg" ]; then
        cp -f "$REPO_DIR/gui/icons/hicolor/scalable/apps/$svg" "$ICON_DIR/$svg"
    fi
done

cat > "$APP_DIR/org.gridcoin.monitor.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=Gridcoin Monitor
Comment=Monitor and control local and remote Gridcoin daemons over encrypted SSH tunnels
Exec=python3 $REPO_DIR/gridcoin_gtk.py
Icon=gridcoin-mon
StartupWMClass=org.gridcoin.monitor
Terminal=false
Categories=Finance;Network;System;Monitor;Utility;
Keywords=Gridcoin;GRC;BOINC;Staking;Wallet;Daemon;Monitor;
EOF
rm -f "$APP_DIR/gridcoin-mon.desktop"
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$HOME/.local/share/icons/hicolor" >/dev/null 2>&1 || true
fi

echo "✅ Installed launcher: $BIN_DIR/gridcoin-mon"
echo "✅ Installed CLI symlink: $BIN_DIR/gridcoin-watch"
echo "✅ Installed GUI symlink: $BIN_DIR/gridcoin-gtk"
echo "✅ Installed icons: $ICON_DIR/gridcoin-mon*.svg"
echo "✅ Installed desktop entry: $APP_DIR/org.gridcoin.monitor.desktop"
echo "ℹ Make sure $BIN_DIR is in your PATH."
