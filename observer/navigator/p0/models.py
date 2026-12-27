"""Providers work on immutable, limited evidence packages and cannot write to the host."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Protocol
from ..analysis import AnalysisError, references
from ..agy import _structured, LIGHT, DEEP
from .contract import Packet, RESPONSE, position
from .corpus import CASES, history


class Provider(Protocol):
    def __call__(self, packet: Packet) -> dict: ...


class Unavailable(AnalysisError):
    pass


class RateLimited(Unavailable):
    pass


class Replay:
    """Content-addressed replay. Exact request, schema and model path only."""

    def __init__(self, folder=None):
        self.folder = (
            Path(folder)
            if folder
            else Path(__file__).resolve().parents[2] / "samples" / "p0"
        )

    def __call__(self, packet):
        try:
            item = json.loads((self.folder / (packet.digest + ".json")).read_text())
        except (FileNotFoundError, ValueError) as e:
            raise Unavailable("未录制该分析请求") from e
        if item.get("inputKey") != packet.digest or item.get("level") != packet.level:
            raise AnalysisError("回放输入不匹配")
        return dict(item, replayed=True)


def corpus_only(packet):
    """Reject mixed conversations, new source lines and arbitrary user text."""
    if not packet.targets:
        return False
    end = max(packet.targets)
    actual = packet.body["messages"]
    for name, rows in CASES.items():
        if len(rows) < end:
            continue
        all_refs = references(history(name, end))
        if not all(
            x["id"] in all_refs
            and x
            == dict(
                id=x["id"], role=all_refs[x["id"]].role, text=all_refs[x["id"]].text
            )
            for x in actual
        ):
            continue
        if {r for r in all_refs if position(r) in packet.targets} <= {
            x["id"] for x in actual
        }:
            return True
    return False


class SyntheticCLI:
    """Development adapter. An explicit production grant is outside this run."""

    def __init__(self, *, before=None, timeout=95):
        self.before = before
        self.timeout = timeout

    def __call__(self, packet):
        if not corpus_only(packet):
            raise AnalysisError("测试模型只接受已登记的合成问答")
        if self.before:
            self.before()
        result = _structured(
            packet.text(), RESPONSE, packet.level, timeout=self.timeout
        )
        if result["model"] != dict(light=LIGHT, deep=DEEP)[packet.level]:
            raise AnalysisError("返回型号不一致")
        return dict(result, inputKey=packet.digest, replayed=False)
