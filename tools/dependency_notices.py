import importlib.metadata as metadata
import json
import pathlib
import shutil
import sys
import sysconfig

root = pathlib.Path(sys.argv[1]) / "Notices"
root.mkdir()
stdlib = pathlib.Path(sysconfig.get_path("stdlib"))
shutil.copyfile(stdlib / "LICENSE.txt", root / "Python.txt")
for dist in metadata.distributions():
    if not dist.name or dist.name == "pip":
        continue
    for f in dist.files or ():
        if "license" in f.name.lower() or "copying" in f.name.lower():
            src = dist.locate_file(f)
            if src.is_file():
                shutil.copyfile(src, root / (dist.name + "-" + str(f.name)))
# On a conda build the runtime libraries' notices live alongside the packages.
for entry in (pathlib.Path(sys.base_prefix) / "conda-meta").glob("*.json"):
    item = json.loads(entry.read_text())
    if item["name"] in {
        "bzip2",
        "libexpat",
        "libffi",
        "libzlib",
        "openssl",
        "xz",
        "zstd",
        "mpdecimal",
        "ncurses",
    }:
        for f in (pathlib.Path(item["link"]["source"]) / "info/licenses").glob("*"):
            if f.is_file():
                shutil.copyfile(f, root / (item["name"] + "-" + f.name))
