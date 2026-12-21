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
python3 -I -B - "$pkg" <<'PY'
import importlib.metadata as metadata
import json, pathlib, shutil, sys, sysconfig
root = pathlib.Path(sys.argv[1]) / "Notices"
root.mkdir()
stdlib = pathlib.Path(sysconfig.get_path('stdlib'))
shutil.copyfile(stdlib / 'LICENSE.txt', root / 'Python.txt')
for dist in metadata.distributions():
    if not dist.name or dist.name == 'pip':
        continue
    for f in dist.files or ():
        if 'license' in f.name.lower() or 'copying' in f.name.lower():
            src=dist.locate_file(f)
            if src.is_file():
                shutil.copyfile(src,root / (dist.name + "-" + str(f.name)))
# On a conda build the runtime libraries' notices live alongside the packages.
for entry in (pathlib.Path(sys.base_prefix)/'conda-meta').glob('*.json'):
    item=json.loads(entry.read_text())
    if item['name'] in {'bzip2','libexpat','libffi','libzlib','openssl','xz','zstd','mpdecimal','ncurses'}:
        for f in (pathlib.Path(item['link']['source'])/'info/licenses').glob('*'):
            if f.is_file():
                shutil.copyfile(f, root/(item['name']+"-"+f.name))
PY
/usr/bin/codesign --verify --strict "$pkg/$name"
/usr/bin/ditto -c -k --norsrc --keepParent "$pkg" "$work/personal.zip"
/usr/bin/ditto -x -k "$work/personal.zip" "$work/check"
python3 -I -B tools/smoke_personal.py "$work/check/$name"
cp "$pkg/复盘示例.html" "$DIST/复盘示例.html"
cp "$work/personal.zip" "$out"
shasum -a 256 "$out"
