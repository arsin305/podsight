#!/usr/bin/env bash
# PodSight uninstaller (removes everything install.sh created).
# Settings and logs are kept; the commands to remove those too are printed at
# the end.
set -euo pipefail

DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
CONFIG_HOME="${XDG_CONFIG_HOME:-$HOME/.config}"
STATE_HOME="${XDG_STATE_HOME:-$HOME/.local/state}"

say() { printf '[podsight-uninstall] %s\n' "$*"; }

rm -rf "$DATA_HOME/podsight"
rm -f  "$HOME/.local/bin/podsight"
rm -f  "$DATA_HOME/applications/podsight.desktop"
rm -f  "$DATA_HOME/icons/hicolor/scalable/apps/podsight.svg"

gtk-update-icon-cache -f -t "$DATA_HOME/icons/hicolor" 2>/dev/null || true
update-desktop-database "$DATA_HOME/applications" 2>/dev/null || true
kbuildsycoca6 2>/dev/null || kbuildsycoca5 2>/dev/null || true

say "Removed application, launcher, icon, and menu entry."
say "Kept your settings and logs. To remove those as well:"
say "  rm -rf $CONFIG_HOME/podsight $STATE_HOME/podsight"
