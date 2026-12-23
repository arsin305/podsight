#!/usr/bin/env bash
# PodSight system launcher (installed as /usr/bin/podsight by native packages).
set -e

APP_PY="/usr/share/podsight/podsight.py"

for arg in "$@"; do
    case "$arg" in
        -h|--help|-V|--version)
            exec python3 "$APP_PY" "$@"
            ;;
    esac
done

# Interactive terminal runs print directly so --stats and --debug stay visible.
if [ -t 1 ]; then
    exec python3 "$APP_PY" "$@"
fi

# Desktop menu launches log to $XDG_STATE_HOME/podsight/podsight.log (~1 MB cap).
LOG_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/podsight"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/podsight.log"
if [ -f "$LOG" ] && [ "$(stat -c%s "$LOG" 2>/dev/null || echo 0)" -gt 1048576 ]; then
    mv -f "$LOG" "$LOG.old"
fi
exec python3 "$APP_PY" "$@" >>"$LOG" 2>&1
