#!/bin/bash
# Run from a clean build venv with PyInstaller and the personal dependencies.
set -euo pipefail
cd "$(dirname "$0")/.."
: "${DIST:?set DIST to an output directory outside the repository}"
mkdir -p "$DIST"
DIST=$(cd "$DIST" && pwd)
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT
name="Drift-Guard-Personal"
out="$DIST/$name-macOS-$(uname -m).zip"
pkg="$work/bin/$name"
python3 -I -B -m PyInstaller --clean --noconfirm --onedir --name "$name" \
  --paths "$PWD" --distpath "$work/bin" --workpath "$work/build" --specpath "$work" \
  --exclude-module tkinter --exclude-module unittest --exclude-module pydoc \
  --exclude-module readline --exclude-module pytest --exclude-module numpy \
  --exclude-module IPython tools/personal_main.py
cp DG-Personal.command "$pkg/"
cp docs/codex-first-run.md "$pkg/使用指南.txt"
python3 -I -B tools/personal_example.py "$pkg/复盘示例.html"
# Include dependency notices available from this build's Python installation.
python3 -I -B tools/dependency_notices.py "$pkg"
/usr/bin/codesign --verify --strict "$pkg/$name"
/usr/bin/ditto -c -k --norsrc --keepParent "$pkg" "$work/personal.zip"
/usr/bin/ditto -x -k "$work/personal.zip" "$work/check"
python3 -I -B tools/smoke_personal.py "$work/check/$name"
cp "$pkg/复盘示例.html" "$DIST/复盘示例.html"
cp "$work/personal.zip" "$out"
shasum -a 256 "$out"
