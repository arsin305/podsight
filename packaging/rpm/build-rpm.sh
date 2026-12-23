#!/usr/bin/env bash
# Build a Fedora/RHEL noarch RPM for PodSight from the current repo checkout.
# Usage: ./packaging/rpm/build-rpm.sh [output_dir]
set -euo pipefail

REPO_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
OUT_DIR="${1:-$REPO_DIR/dist}"

command -v rpmbuild >/dev/null || { echo "ERROR: rpmbuild not found (install rpm-build)." >&2; exit 1; }
command -v python3  >/dev/null || { echo "ERROR: python3 not found." >&2; exit 1; }

VERSION="${VERSION:-$(python3 -c 'import pathlib, re, sys
text = pathlib.Path(sys.argv[1]).read_text(encoding="utf-8")
m = re.search(r"__version__\s*=\s*[\"\x27]([^\"\x27]+)[\"\x27]", text)
assert m, "could not read __version__"
print(m.group(1))' "$REPO_DIR/podsight_pkg/__init__.py")}"

TOPDIR="$(mktemp -d)"
trap 'rm -rf "$TOPDIR"' EXIT

mkdir -p "$TOPDIR"/{BUILD,RPMS,SOURCES,SPECS,SRPMS}

SRC_STAGE="$TOPDIR/podsight-${VERSION}"
mkdir -p "$SRC_STAGE"
cp -a \
    "$REPO_DIR/podsight.py" \
    "$REPO_DIR/podsight_pkg" \
    "$REPO_DIR/assets" \
    "$REPO_DIR/packaging" \
    "$REPO_DIR/LICENSE" \
    "$REPO_DIR/README.md" \
    "$SRC_STAGE/"
find "$SRC_STAGE" -name '__pycache__' -type d -exec rm -rf {} +
find "$SRC_STAGE" -name '*.pyc' -delete

tar -C "$TOPDIR" -czf "$TOPDIR/SOURCES/podsight-${VERSION}.tar.gz" "podsight-${VERSION}"
cp "$REPO_DIR/packaging/rpm/podsight.spec" "$TOPDIR/SPECS/podsight.spec"

rpmbuild -bb \
    --define "_topdir $TOPDIR" \
    --define "pkg_version $VERSION" \
    "$TOPDIR/SPECS/podsight.spec"

mkdir -p "$OUT_DIR"
cp "$TOPDIR"/RPMS/noarch/podsight-*.rpm "$OUT_DIR/"
echo "[rpm] built:"
ls -1 "$OUT_DIR"/podsight-*.rpm
