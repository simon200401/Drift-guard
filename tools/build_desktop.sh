#!/bin/bash
# macOS arm64. Reuse the release dependency notice generator and build flags.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${DIST:?Choose a distribution folder outside the source tree}"
mkdir -p "$DIST"
DIST=$(cd "$DIST" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
pkg="$work/Drift-Guard-Desktop"
python3 -I -B -m PyInstaller --clean --noconfirm --onedir --name DG-Desktop \
  --paths "$PWD" --distpath "$work/bin" --workpath "$work/build" --specpath "$work" \
  --exclude-module tkinter --exclude-module unittest --exclude-module pydoc \
  --exclude-module readline --exclude-module pytest --exclude-module numpy \
  --exclude-module IPython tools/desktop_main.py
mv "$work/bin/DG-Desktop" "$pkg"
cp DG-Desktop.command desktop/deepseek.mjs "$pkg/"
cp docs/desktop-trial.md "$pkg/使用指南.txt"
python3 -I -B tools/dependency_notices.py "$pkg"
/usr/bin/codesign --verify --strict "$pkg/DG-Desktop"
/usr/bin/ditto -c -k --norsrc --keepParent "$pkg" "$work/desktop.zip"
/usr/bin/ditto -x -k "$work/desktop.zip" "$work/unpacked"
python3 -I -B tools/smoke_desktop.py "$work/unpacked/Drift-Guard-Desktop"
out="$DIST/Drift-Guard-Desktop-macOS-$(uname -m).zip"
cp "$work/desktop.zip" "$out"
shasum -a 256 "$out"
