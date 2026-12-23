#!/usr/bin/env bash
# Build a Debian/Ubuntu noarch .deb package for PodSight using dpkg-deb.
# Usage: ./packaging/deb/build-deb.sh [output_dir]
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT_DIR="${1:-$REPO_DIR/dist}"

command -v dpkg-deb >/dev/null || { echo "ERROR: dpkg-deb not found." >&2; exit 1; }
command -v python3  >/dev/null || { echo "ERROR: python3 not found." >&2; exit 1; }

VERSION="${VERSION:-$(python3 -c 'import pathlib, re, sys
text = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
m = re.search(r"__version__\s*=\s*[\"\x27]([^\"\x27]+)[\"\x27]", text)
assert m, "could not read __version__"
print(m.group(1))' "$REPO_DIR/podsight_pkg/__init__.py")}"

STAGE="$(mktemp -d)"
trap 'rm -rf "$STAGE"' EXIT

PKG_ROOT="$STAGE/podsight_${VERSION}_all"
mkdir -p \
    "$PKG_ROOT/DEBIAN" \
    "$PKG_ROOT/usr/bin" \
    "$PKG_ROOT/usr/share/podsight" \
    "$PKG_ROOT/usr/share/applications" \
    "$PKG_ROOT/usr/share/icons/hicolor/scalable/apps" \
    "$PKG_ROOT/usr/share/metainfo" \
    "$PKG_ROOT/usr/share/doc/podsight"

# Application code (strip any __pycache__ and .pyc files)
install -m 0644 "$REPO_DIR/podsight.py" "$PKG_ROOT/usr/share/podsight/podsight.py"
cp -r "$REPO_DIR/podsight_pkg" "$PKG_ROOT/usr/share/podsight/"
find "$PKG_ROOT/usr/share/podsight" -name '__pycache__' -type d -exec rm -rf {} +
find "$PKG_ROOT/usr/share/podsight" -name '*.pyc' -delete
find "$PKG_ROOT/usr/share/podsight/podsight_pkg" -type f -exec chmod 0644 {} +

# Launcher, icon, metainfo, license
install -m 0755 "$REPO_DIR/packaging/podsight-launcher.sh" "$PKG_ROOT/usr/bin/podsight"
install -m 0644 "$REPO_DIR/assets/podsight.svg" \
    "$PKG_ROOT/usr/share/icons/hicolor/scalable/apps/podsight.svg"
install -m 0644 "$REPO_DIR/assets/podsight.metainfo.xml" \
    "$PKG_ROOT/usr/share/metainfo/io.github.arsin305.podsight.metainfo.xml"
install -m 0644 "$REPO_DIR/LICENSE" "$PKG_ROOT/usr/share/doc/podsight/copyright"

# Desktop entry pointing at /usr/bin/podsight
python3 -c '
import pathlib, sys
src, dst = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
dst.write_text(src.read_text(encoding="utf-8").replace("@LAUNCHER@", "/usr/bin/podsight"), encoding="utf-8")
' "$REPO_DIR/assets/podsight.desktop" "$PKG_ROOT/usr/share/applications/podsight.desktop"
chmod 0644 "$PKG_ROOT/usr/share/applications/podsight.desktop"

INSTALLED_KB="$(du -sk "$PKG_ROOT/usr" | awk '{print $1}')"

cat > "$PKG_ROOT/DEBIAN/control" <<EOF
Package: podsight
Version: ${VERSION}
Section: games
Priority: optional
Architecture: all
Maintainer: arsin305 <90162869+arsin305@users.noreply.github.com>
Homepage: https://github.com/arsin305/podsight
Installed-Size: ${INSTALLED_KB}
Depends: python3 (>= 3.8), python3-gi, gir1.2-gtk-3.0, gir1.2-wnck-3.0
Recommends: wmctrl, xdotool, gir1.2-ayatanaappindicator3-0.1
Suggests: gir1.2-gtklayershell-0.1
Description: Live thumbnail previews for multiboxing EVE Online on Linux
 PodSight displays live floating thumbnail previews for running EVE Online
 clients on Linux. Click a thumbnail to focus that client, drag to
 reposition, zoom on hover, and switch windows with focus-only hotkeys.
 .
 Capture runs server-side via XComposite and XRender, working on X11 and
 Wayland via XWayland with optional gtk-layer-shell overlays on KDE Plasma,
 Sway, Hyprland, and other wlroots compositors.
EOF

cat > "$PKG_ROOT/DEBIAN/postinst" <<'EOF'
#!/bin/sh
set -e
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -f -t /usr/share/icons/hicolor || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications || true
fi
exit 0
EOF

cat > "$PKG_ROOT/DEBIAN/postrm" <<'EOF'
#!/bin/sh
set -e
if command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -q -f -t /usr/share/icons/hicolor || true
fi
if command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database -q /usr/share/applications || true
fi
exit 0
EOF

chmod 0755 "$PKG_ROOT/DEBIAN/postinst" "$PKG_ROOT/DEBIAN/postrm"
find "$PKG_ROOT" -type d -exec chmod 0755 {} +

mkdir -p "$OUT_DIR"
OUT_DEB="$OUT_DIR/podsight_${VERSION}_all.deb"
dpkg-deb --build --root-owner-group "$PKG_ROOT" "$OUT_DEB"
echo "[deb] built $OUT_DEB"
