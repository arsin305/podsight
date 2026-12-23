#!/usr/bin/env bash
# PodSight installer (per-user, no sudo required).
# Installs to ~/.local (XDG paths). Run from the cloned repository:
#   ./install.sh
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"
STATE_HOME="${XDG_STATE_HOME:-$HOME/.local/state}"
APP_DIR="$DATA_HOME/podsight"
BIN_DIR="$HOME/.local/bin"
ICON_DIR="$DATA_HOME/icons/hicolor/scalable/apps"
DESKTOP_DIR="$DATA_HOME/applications"
LAUNCHER="$BIN_DIR/podsight"

say()  { printf '[podsight-install] %s\n' "$*"; }
fail() { printf '[podsight-install] ERROR: %s\n' "$*" >&2; exit 1; }

detect_distro() {
    local tokens=""
    if [ -r /etc/os-release ]; then
        # shellcheck disable=SC1091
        . /etc/os-release
        tokens="${ID:-} ${ID_LIKE:-}"
    fi
    local tok
    for tok in $tokens; do
        case "${tok,,}" in
            fedora|rhel|centos|rocky|almalinux|nobara|bazzite) echo "fedora"; return ;;
            ubuntu|debian|pop|linuxmint|elementary|zorin)      echo "debian"; return ;;
            arch|endeavouros|cachyos|manjaro|steamos|garuda)   echo "arch";   return ;;
        esac
    done
    echo "unknown"
}

detect_atomic_fedora() {
    if [ -e /run/ostree-booted ]; then
        echo "1"
        return
    fi
    local tokens=""
    if [ -r /etc/os-release ]; then
        # shellcheck disable=SC1091
        . /etc/os-release
        tokens="${ID:-} ${VARIANT_ID:-}"
    fi
    local tok
    for tok in $tokens; do
        case "${tok,,}" in
            bazzite|silverblue|kinoite|sericea|onyx|sway-atomic|aurora|bluefin)
                echo "1"; return ;;
        esac
    done
    echo "0"
}

DISTRO="$(detect_distro)"
FEDORA_INSTALL_CMD="sudo dnf install"
if [ "$DISTRO" = "fedora" ] && [ "$(detect_atomic_fedora)" = "1" ]; then
    FEDORA_INSTALL_CMD="rpm-ostree install"
fi

# --- sanity checks ----------------------------------------------------------
[ -f "$REPO_DIR/podsight.py" ] || fail "podsight.py not found; run this from the cloned repo."
[ -d "$REPO_DIR/podsight_pkg" ] || fail "podsight_pkg/ not found; run this from the cloned repo."
command -v python3 >/dev/null || fail "python3 not found."

# Required GTK introspection stack
if ! python3 -c 'import gi; gi.require_version("Gtk","3.0"); gi.require_version("Wnck","3.0")' 2>/dev/null; then
    say "Missing required system packages. Install them, then re-run:"
    case "$DISTRO" in
        fedora) say "  $FEDORA_INSTALL_CMD python3 python3-gobject gtk3 libwnck3" ;;
        debian) say "  sudo apt install python3 python3-gi gir1.2-gtk-3.0 gir1.2-wnck-3.0" ;;
        arch)   say "  sudo pacman -S python python-gobject gtk3 libwnck3" ;;
        *)
            say "  Fedora:        sudo dnf install python3 python3-gobject gtk3 libwnck3"
            say "  Ubuntu/Debian: sudo apt install python3 python3-gi gir1.2-gtk-3.0 gir1.2-wnck-3.0"
            say "  Arch:          sudo pacman -S python python-gobject gtk3 libwnck3"
            ;;
    esac
    exit 1
fi

# --- copy application files --------------------------------------------------
say "Installing application to $APP_DIR"
mkdir -p "$APP_DIR"
cp "$REPO_DIR/podsight.py" "$APP_DIR/"
rm -rf "$APP_DIR/podsight_pkg"
cp -r "$REPO_DIR/podsight_pkg" "$APP_DIR/"
find "$APP_DIR" -name '__pycache__' -type d -exec rm -rf {} + 2>/dev/null || true

# --- launcher wrapper --------------------------------------------------------
say "Creating launcher $LAUNCHER"
mkdir -p "$BIN_DIR"
cat > "$LAUNCHER" <<'EOF'
#!/usr/bin/env bash
# PodSight launcher: logs to ~/.local/state/podsight/podsight.log
APP_PY="${XDG_DATA_HOME:-$HOME/.local/share}/podsight/podsight.py"
for arg in "$@"; do
    case "$arg" in
        -h|--help|-V|--version)
            exec python3 "$APP_PY" "$@"
            ;;
    esac
done
LOG_DIR="${XDG_STATE_HOME:-$HOME/.local/state}/podsight"
mkdir -p "$LOG_DIR"
LOG="$LOG_DIR/podsight.log"
# Simple rotation: keep one previous log once it passes ~1 MB
if [ -f "$LOG" ] && [ "$(stat -c%s "$LOG" 2>/dev/null || echo 0)" -gt 1048576 ]; then
    mv -f "$LOG" "$LOG.old"
fi
exec python3 "$APP_PY" "$@" >>"$LOG" 2>&1
EOF
chmod +x "$LAUNCHER"

# --- icon + desktop entry ----------------------------------------------------
say "Installing icon and desktop entry"
mkdir -p "$ICON_DIR" "$DESKTOP_DIR"
cp "$REPO_DIR/assets/podsight.svg" "$ICON_DIR/podsight.svg"
# .desktop Exec does not expand ~ or $HOME; substitute the absolute path safely.
python3 -c '
import pathlib, sys
src, dst, launcher = sys.argv[1], sys.argv[2], sys.argv[3]
text = pathlib.Path(src).read_text(encoding="utf-8")
pathlib.Path(dst).write_text(text.replace("@LAUNCHER@", launcher), encoding="utf-8")
' "$REPO_DIR/assets/podsight.desktop" "$DESKTOP_DIR/podsight.desktop" "$LAUNCHER"

# --- refresh menu/icon caches (best effort; harmless if tools missing) -------
gtk-update-icon-cache -f -t "$DATA_HOME/icons/hicolor" 2>/dev/null || true
update-desktop-database "$DESKTOP_DIR" 2>/dev/null || true
kbuildsycoca6 2>/dev/null || kbuildsycoca5 2>/dev/null || true

# --- optional dependency report ----------------------------------------------
missing=()
command -v wmctrl  >/dev/null || missing+=(wmctrl)
command -v xdotool >/dev/null || missing+=(xdotool)

# Only recommend gtk-layer-shell on Wayland compositors that support it
# (KDE Plasma, Sway, Hyprland, wlroots). GNOME Mutter does not implement
# zwlr_layer_shell_v1, so skip recommending it on GNOME.
is_wayland=0
if [ -n "${WAYLAND_DISPLAY:-}" ] || [ "${XDG_SESSION_TYPE:-}" = "wayland" ]; then
    is_wayland=1
fi
is_gnome=0
case "${XDG_CURRENT_DESKTOP:-}" in
    *GNOME*|*gnome*) is_gnome=1 ;;
esac

if [ "$is_wayland" -eq 1 ] && [ "$is_gnome" -eq 0 ]; then
    ls_status="$(python3 -c '
import os, gi
os.environ["GDK_BACKEND"] = "wayland"
gi.require_version("Gtk", "3.0")
gi.require_version("GtkLayerShell", "0.1")
from gi.repository import Gtk, GtkLayerShell
Gtk.init([])
print("supported" if GtkLayerShell.is_supported() else "unsupported")
' 2>/dev/null || echo "missing")"
    if [ "$ls_status" = "missing" ]; then
        missing+=(gtk-layer-shell)
    fi
fi

python3 -c 'import gi; gi.require_version("AyatanaAppIndicator3","0.1")' 2>/dev/null \
    || missing+=(libayatana-appindicator-gtk3)

if [ "${#missing[@]}" -gt 0 ]; then
    declare -A DEB_NAME=(
        [wmctrl]=wmctrl
        [xdotool]=xdotool
        [gtk-layer-shell]=gir1.2-gtklayershell-0.1
        [libayatana-appindicator-gtk3]=gir1.2-ayatanaappindicator3-0.1
    )
    declare -A ARCH_NAME=(
        [wmctrl]=wmctrl
        [xdotool]=xdotool
        [gtk-layer-shell]=gtk-layer-shell
        [libayatana-appindicator-gtk3]=libayatana-appindicator
    )
    deb_pkgs=()
    arch_pkgs=()
    for pkg in "${missing[@]}"; do
        deb_pkgs+=("${DEB_NAME[$pkg]:-$pkg}")
        arch_pkgs+=("${ARCH_NAME[$pkg]:-$pkg}")
    done
    say "Optional (recommended) packages not found: ${missing[*]}"
    case "$DISTRO" in
        fedora) say "  $FEDORA_INSTALL_CMD ${missing[*]}" ;;
        debian) say "  sudo apt install ${deb_pkgs[*]}" ;;
        arch)   say "  sudo pacman -S ${arch_pkgs[*]}" ;;
        *)
            say "  Fedora:        sudo dnf install ${missing[*]}"
            say "  Ubuntu/Debian: sudo apt install ${deb_pkgs[*]}"
            say "  Arch:          sudo pacman -S ${arch_pkgs[*]}"
            ;;
    esac
fi

case ":$PATH:" in
    *":$BIN_DIR:"*) : ;;
    *) say "NOTE: $BIN_DIR is not in your PATH; the menu entry still works." ;;
esac

say "Done. Launch 'PodSight' from your application menu, or run: podsight"
say "Logs: $STATE_HOME/podsight/podsight.log"
