#!/usr/bin/env bash
# Builds DriveSync-<version>-x86_64.AppImage with a bundled, checksum-verified rclone.
# Usage: scripts/build_appimage.sh            (run from the repository root)
# Needs: python3 with the project + pyinstaller installed, curl, unzip, sha256sum.
set -euo pipefail

# Not RCLONE_*: rclone treats every RCLONE_* environment variable as one of its flags.
RCLONE_PIN="${RCLONE_PIN:-1.69.1}"
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
CACHE="$ROOT/.cache/build"
APPDIR="$ROOT/packaging/appimage/AppDir"
DIST="$ROOT/dist"
VERSION="$(python3 -c 'import drivesync; print(drivesync.__version__)')"
OUT="$DIST/DriveSync-${VERSION}-x86_64.AppImage"

log() { printf '\033[1;34m==>\033[0m %s\n' "$*"; }

mkdir -p "$CACHE" "$DIST"
rm -rf "$APPDIR" "$ROOT/build/pyinstaller"

# --- rclone (pinned, verified) ------------------------------------------------
RCLONE_ZIP="rclone-v${RCLONE_PIN}-linux-amd64.zip"
RCLONE_BASE="https://github.com/rclone/rclone/releases/download/v${RCLONE_PIN}"
if [[ ! -f "$CACHE/$RCLONE_ZIP" ]]; then
  log "Downloading rclone ${RCLONE_PIN}"
  curl -fsSL -o "$CACHE/$RCLONE_ZIP" "$RCLONE_BASE/$RCLONE_ZIP"
fi
curl -fsSL -o "$CACHE/rclone-SHA256SUMS" "$RCLONE_BASE/SHA256SUMS"
(cd "$CACHE" && grep " ${RCLONE_ZIP}\$" rclone-SHA256SUMS | sha256sum -c -) \
  || { echo "rclone checksum mismatch" >&2; exit 1; }
unzip -qo "$CACHE/$RCLONE_ZIP" -d "$CACHE"
RCLONE_BIN="$CACHE/rclone-v${RCLONE_PIN}-linux-amd64/rclone"

# --- appimagetool --------------------------------------------------------------
TOOL="$CACHE/appimagetool-x86_64.AppImage"
if [[ ! -x "$TOOL" ]]; then
  log "Downloading appimagetool"
  curl -fsSL -o "$TOOL" \
    https://github.com/AppImage/appimagetool/releases/download/continuous/appimagetool-x86_64.AppImage
  chmod +x "$TOOL"
fi

# --- freeze the app ---------------------------------------------------------------
log "Freezing DriveSync ${VERSION} with PyInstaller"
python3 -m PyInstaller --noconfirm --clean --log-level WARN \
  --name drivesync \
  --onedir \
  --distpath "$ROOT/build/pyinstaller/dist" \
  --workpath "$ROOT/build/pyinstaller/work" \
  --specpath "$ROOT/build/pyinstaller" \
  --add-data "$ROOT/src/drivesync/resources:drivesync/resources" \
  --add-binary "$RCLONE_BIN:." \
  --exclude-module tkinter \
  "$ROOT/packaging/entry.py"

# --- assemble AppDir ----------------------------------------------------------------
log "Assembling AppDir"
mkdir -p "$APPDIR/usr/lib" "$APPDIR/usr/bin" "$APPDIR/usr/share/applications" \
  "$APPDIR/usr/share/icons/hicolor/scalable/apps"
cp -a "$ROOT/build/pyinstaller/dist/drivesync" "$APPDIR/usr/lib/drivesync"
# Use the desktop's own font stack: a bundled (older) fontconfig cannot parse newer
# /etc/fonts configs and prints warnings; freetype/expat must match it, so they go too.
# These libraries are present on every Linux desktop (AppImage "excludelist").
find "$APPDIR/usr/lib/drivesync" \( -name 'libfontconfig.so*' -o -name 'libfreetype.so*' \
  -o -name 'libexpat.so*' \) -print -delete
cp "$RCLONE_BIN" "$APPDIR/usr/bin/rclone"
cp "$ROOT/packaging/appimage/AppRun" "$APPDIR/AppRun"
cp "$ROOT/packaging/appimage/drivesync.desktop" "$APPDIR/drivesync.desktop"
cp "$ROOT/packaging/appimage/drivesync.desktop" "$APPDIR/usr/share/applications/"
cp "$ROOT/src/drivesync/resources/drivesync.svg" "$APPDIR/drivesync.svg"
cp "$ROOT/src/drivesync/resources/drivesync.svg" \
  "$APPDIR/usr/share/icons/hicolor/scalable/apps/drivesync.svg"
QT_QPA_PLATFORM=offscreen python3 - "$ROOT/src/drivesync/resources/drivesync.svg" \
  "$APPDIR/drivesync.png" <<'PY'
import sys
from PySide6.QtGui import QGuiApplication, QIcon
app = QGuiApplication([])
QIcon(sys.argv[1]).pixmap(256, 256).save(sys.argv[2])
PY
ln -sf drivesync.png "$APPDIR/.DirIcon"
chmod +x "$APPDIR/AppRun"

# --- build the AppImage ---------------------------------------------------------------
log "Building $OUT"
ARCH=x86_64 "$TOOL" --appimage-extract-and-run --no-appstream "$APPDIR" "$OUT" >/dev/null
(cd "$DIST" && sha256sum "$(basename "$OUT")" > SHA256SUMS)
log "Done: $OUT"
cat "$DIST/SHA256SUMS"
