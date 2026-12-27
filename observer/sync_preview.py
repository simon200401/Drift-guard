"""Check the embedded, static copy of the published synthetic examples."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent
START = '<script type="application/json" id="archive">'
END = "</script>"


def embed():
    rows = []
    for group in ("paired", "depth", "natural"):
        folder = ROOT / "data" / group
        inputs = json.loads((folder / "conversations.json").read_text(encoding="utf-8"))
        report = json.loads((folder / "reference.json").read_text(encoding="utf-8"))
        for name, c in inputs.items():
            rows.append(
                dict(
                    key=name,
                    group=group,
                    **c,
                    rows=report["outputs"][name],
                    mark=report["expectations"][name],
                )
            )
    if len({r["key"] for r in rows}) != len(rows):
        raise ValueError("Repeated path key")
    return json.dumps(rows, ensure_ascii=False, separators=(",", ":")).replace(
        "<", "\\u003c"
    )


def sync(write=False):
    file = ROOT / "preview.html"
    before, old = file.read_text(encoding="utf-8").split(START)
    data, after = old.split(END, 1)
    expected = embed()
    if data != expected:
        if not write:
            raise ValueError("Preview out of date. Use --write to rebuild.")
        file.write_text(before + START + expected + END + after, encoding="utf-8")


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--write", action="store_true")
    sync(p.parse_args().write)
    print("Preview matches source records.")
