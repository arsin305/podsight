#!/usr/bin/env bash
# Build a portable PodSight AppImage (or stage PodSight.AppDir with --dir-only).
# Uses the host Python 3, GTK 3, and libwnck runtime so desktop themes, Mesa,
# and Wayland compositors remain native across distros.
#
# Usage:
#   ./packaging/appimage/build-appimage.sh [--dir-only] [output_dir]
set -euo pipefail

DIR_ONLY=0
if [ "${1:-}" = "--dir-only" ]; then
    DIR_ONLY=1
    shift
fi

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT_DIR="${1:-$REPO_DIR/dist}"

command -v python3 >/dev/null || { echo "ERROR: python3 not found." >&2; exit 1; }

VERSION="${VERSION:-$(python3 -c 'import pathlib, re, sys
text = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
m = re.search(r"__version__\s*=\s*[\"\x27]([^\"\x27]+)[\"\x27]", text)
assert m, "could not read __version__"
print(m.group(1))' "$REPO_DIR/podsight_pkg/__init__.py")}"

ARCH="${ARCH:-$(uname -m)}"
mkdir -p "$OUT_DIR"

if [ "$DIR_ONLY" -eq 1 ]; then
    APPDIR="$OUT_DIR/PodSight.AppDir"
    rm -rf "$APPDIR"
else
    STAGE="$(mktemp -d)"
    trap 'rm -rf "$STAGE"' EXIT
    APPDIR="$STAGE/PodSight.AppDir"
fi

mkdir -p \
    "$APPDIR/usr/share/podsight" \
    "$APPDIR/usr/share/applications" \
    "$APPDIR/usr/share/icons/hicolor/scalable/apps" \
    "$APPDIR/usr/share/metainfo"

install -m 0755 "$REPO_DIR/packaging/appimage/AppRun" "$APPDIR/AppRun"
install -m 0644 "$REPO_DIR/podsight.py" "$APPDIR/usr/share/podsight/podsight.py"
cp -r "$REPO_DIR/podsight_pkg" "$APPDIR/usr/share/podsight/"
find "$APPDIR/usr/share/podsight" -name '__pycache__' -type d -exec rm -rf {} +
find "$APPDIR/usr/share/podsight" -name '*.pyc' -delete
find "$APPDIR/usr/share/podsight/podsight_pkg" -type f -exec chmod 0644 {} +

install -m 0644 "$REPO_DIR/assets/podsight.svg" "$APPDIR/podsight.svg"
install -m 0644 "$REPO_DIR/assets/podsight.svg" \
    "$APPDIR/usr/share/icons/hicolor/scalable/apps/podsight.svg"
ln -sf podsight.svg "$APPDIR/.DirIcon"
install -m 0644 "$REPO_DIR/assets/podsight.metainfo.xml" \
    "$APPDIR/usr/share/metainfo/io.github.arsin305.podsight.metainfo.xml"

# AppImage desktop entry uses Exec=podsight (AppRun handles execution).
python3 -c '
import pathlib, sys
src, dst = pathlib.Path(sys.argv[1]), pathlib.Path(sys.argv[2])
dst.write_text(src.read_text(encoding="utf-8").replace("@LAUNCHER@", "podsight"), encoding="utf-8")
' "$REPO_DIR/assets/podsight.desktop" "$APPDIR/podsight.desktop"
chmod 0644 "$APPDIR/podsight.desktop"
cp "$APPDIR/podsight.desktop" "$APPDIR/usr/share/applications/podsight.desktop"

if [ "$DIR_ONLY" -eq 1 ]; then
    echo "[appimage] staged $APPDIR"
    exit 0
fi

APPIMAGETOOL="${APPIMAGETOOL:-$(command -v appimagetool || true)}"
if [ -z "$APPIMAGETOOL" ]; then
    echo "ERROR: appimagetool not found on PATH." >&2
    echo "  Install appimagetool or pass APPIMAGETOOL=/path/to/appimagetool-x86_64.AppImage," >&2
    echo "  or run with --dir-only to stage PodSight.AppDir." >&2
    exit 1
fi

OUT_IMG="$OUT_DIR/PodSight-${VERSION}-${ARCH}.AppImage"
ARCH="$ARCH" APPIMAGE_EXTRACT_AND_RUN=1 "$APPIMAGETOOL" --no-appstream "$APPDIR" "$OUT_IMG"
chmod +x "$OUT_IMG"
echo "[appimage] built $OUT_IMG"
