#!/bin/sh
# Install the 6-hourly probe+publish job and the weekly retest (and optionally the local server) for THIS checkout. Usage: registry/install-launchd.sh [--with-local-server]
set -eu
REPO="$(cd "$(dirname "$0")/.." && pwd)"
PI_DIR="$(dirname "$(command -v pi 2>/dev/null || echo "$HOME/.nvm/versions/node/v22.22.0/bin/pi")")"
OC_DIR="$HOME/.opencode/bin"
DEST="$HOME/Library/LaunchAgents"
install_one() {
  name="$1"
  sed -e "s#__REPO__#$REPO#g" -e "s#/Users/urirozen_m4/.nvm/versions/node/v22.22.0/bin#$PI_DIR#g" -e "s#/Users/urirozen_m4/.opencode/bin#$OC_DIR#g" \
    "$REPO/registry/launchd/$name.plist" > "$DEST/$name.plist"
  launchctl bootout "gui/$(id -u)/$name" 2>/dev/null || true
  launchctl bootstrap "gui/$(id -u)" "$DEST/$name.plist"
  echo "installed $name"
}
mkdir -p "$DEST"
install_one com.standup-os.free-models-probe
install_one com.standup-os.free-models-retest
[ "${1:-}" = "--with-local-server" ] && install_one com.standup-os.free-models
true
