#!/usr/bin/env bash
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
BIN_DIR="$HOME/.local/bin"
mkdir -p "$BIN_DIR"

chmod +x "$REPO_DIR/gridcoin_gtk.py" "$REPO_DIR/gridcoin_watch.py" "$REPO_DIR/core/ssh_askpass.py"

cat > "$BIN_DIR/gridcoin-mon" <<EOF
#!/usr/bin/env bash
exec python3 -m core.launcher "\$@"
EOF
sed -i "s|exec python3|PYTHONPATH=\"$REPO_DIR\" exec python3|" "$BIN_DIR/gridcoin-mon"
chmod +x "$BIN_DIR/gridcoin-mon"

ln -sf "$REPO_DIR/gridcoin_gtk.py" "$BIN_DIR/gridcoin-gtk"
ln -sf "$REPO_DIR/gridcoin_watch.py" "$BIN_DIR/gridcoin-watch"

echo "Installed gridcoin-mon, gridcoin-gtk, and gridcoin-watch into $BIN_DIR"
