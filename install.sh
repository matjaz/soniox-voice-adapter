#!/bin/zsh
# Install (or reinstall) the adapter as a login service.
# Usage: ./install.sh /path/to/file/with/SONIOX_API_KEY
set -euo pipefail
KEY_FILE="${1:?Usage: ./install.sh /path/to/soniox-key-file}"
[[ -r "$KEY_FILE" ]] || { echo "Key file not readable: $KEY_FILE" >&2; exit 1; }
DIR="$(cd "$(dirname "$0")" && pwd)"
UV="$(command -v uv || echo "$HOME/.local/bin/uv")"
[[ -x "$UV" ]] || { echo "uv not found: https://docs.astral.sh/uv/" >&2; exit 1; }
LABEL=com.openbot.soniox-voice-adapter
PLIST="$HOME/Library/LaunchAgents/$LABEL.plist"
sed -e "s|__UV__|$UV|g" -e "s|__DIR__|$DIR|g" -e "s|__KEY_FILE__|$KEY_FILE|g" -e "s|__HOME__|$HOME|g" \
  "$DIR/launchd/$LABEL.plist.template" > "$PLIST"
plutil -lint "$PLIST" >/dev/null
launchctl bootout "gui/$(id -u)" "$PLIST" 2>/dev/null || true
launchctl bootstrap "gui/$(id -u)" "$PLIST"
for i in {1..30}; do curl -sf http://127.0.0.1:8790/ >/dev/null && { echo "Running on http://127.0.0.1:8790/v1"; exit 0; }; sleep 1; done
echo "Did not start, see ~/Library/Logs/soniox-voice-adapter.log" >&2; exit 1
