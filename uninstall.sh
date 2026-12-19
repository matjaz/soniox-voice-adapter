#!/bin/zsh
set -euo pipefail
PLIST="$HOME/Library/LaunchAgents/com.openbot.soniox-voice-adapter.plist"
launchctl bootout "gui/$(id -u)" "$PLIST" 2>/dev/null || true
rm -f "$PLIST"
echo "Removed."
