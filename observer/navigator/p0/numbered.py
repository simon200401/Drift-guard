"""An explicit distinction between transcript locators and displayed excerpts."""

from __future__ import annotations
from dataclasses import dataclass
from ..analysis import AnalysisError, _shape
from ..record import fingerprint
from .context import MAX_CONTEXT
from .criterion_reading import Reading, SCHEMA
from .criterion import resolve_criterion, CriterionLane
from .progress import ProgressService

IDS = "\n格式说明：goal、review、prior、cite 和 refs 内的每一项只能填原话编号，如 2u 或 3a，不能填文字内容。没发生回顾时 review 填空字符串，没有此前局部尝试时 prior 填空字符串。只有 excerpt 放逐字短语。\n"


@dataclass(frozen=True)
class NumberedReading(Reading):
    def text(self):
        return super().text() + IDS

    @property
    def digest(self):
        return fingerprint(
            ["numbered-reading-v1", self.prefix.digest, self.text(), SCHEMA]
        )


def view(q, limit=MAX_CONTEXT):
    v = NumberedReading(q)
    if len(v.text()) > limit:
        raise AnalysisError("原话超出可核实范围")
    return v


def decide(q, v, previous=(), observed=(), *, exact=True):
    if (
        not isinstance(v, dict)
        or v.get("inputKey") != view(q).digest
        or v.get("level") != q.level
    ):
        raise AnalysisError("当前观察与原话不一致")
    _shape(v.get("analysis"), SCHEMA)
    return resolve_criterion(q, v["analysis"], previous, observed, exact=exact)


class NumberedLane(CriterionLane):
    def _handoff_record(self, q, reply):
        return decide(q, reply, self.outbox, self.readings)


class HardCheck(NumberedLane):
    def _handoff_record(self, q, reply):
        return decide(q, reply, self.outbox, self.readings, exact=False)


class NumberedService(ProgressService):
    live_engine = NumberedLane
