"""Single-writer state for one selected thread. Model jobs return data, not actions."""

from __future__ import annotations

from dataclasses import dataclass, field
from copy import deepcopy
from enum import Enum
import re
import time
import uuid

from .analysis import AnalysisError, evidence_key, references, validate
from .record import History
from .rpc import HostError, thread_id


class Mode(str, Enum):
    SHADOW = "shadow"
    DISPLAY = "display"


@dataclass(frozen=True)
class Ticket:
    generation: str
    sequence: int
    digest: str
    level: str
    attempt: str = field(default_factory=lambda: uuid.uuid4().hex)


def public_text(value):
    """Remove parenthetical IDs but keep grammatical subjects in an explanation."""
    value = re.sub(r"[(（][0-9]+[ua][ua0-9、,， \-—–至]*[)）]", "", value)
    value = re.sub(
        r"\s*(\d+)[ua]\d*\s*[至—–-]\s*(\d+)[ua]\d*\s*", r"第 \1–\2 轮", value
    )

    def refer(match):
        n, role = match.groups()
        who = "用户" if role == "u" else "AI"
        before = match.string[: match.start()]
        if before.endswith(("在", "由", "从", "于", "随后", "后续")):
            who = ""
        return f"第 {n} 轮{who}"

    value = re.sub(r"(?<![A-Za-z0-9])\s*(\d+)([ua])\d*(?![A-Za-z0-9])\s*", refer, value)
    return value.replace("；", "。").strip()


def review_reasons(history, report, *, focus_seen=False):
    """The transport may request a second reading even when the observer didn't."""
    reasons = []
    if report["check"] == "review":
        reasons.append("模型提示需复核")
    if report["check"] == "missing":
        return []
    # An older ambiguous answer can be superseded by an explicit clarification.
    msgs = list(references(history).values())
    for prev, cur in zip(msgs, msgs[1:]):
        if cur not in history.turns[-1].messages:
            continue
        if cur.role != "user" or prev.role != "assistant":
            continue
        if re.fullmatch("[a-fA-F][。.!！]?", cur.text.strip()):
            key = cur.text.strip()[0].upper()
            if len(re.findall(r"(?<![a-zA-Z])" + key + r"(?![a-zA-Z])", prev.text)) > 1:
                reasons.append("短答对应多组选项")
    if report["category"] == "premature" and report["decision"] == "offer":
        reasons.append("核对选项与定案范围")
    if (
        report["category"] == "focus"
        and report["decision"] == "offer"
        and not focus_seen
    ):
        reasons.append("核对最近一次全局审视之后的新投入")
    return list(dict.fromkeys(reasons))


class Observer:
    """A single owner calls observe and finish. Every new snapshot invalidates old tickets."""

    def __init__(self, tid, mode=Mode.SHADOW):
        self.tid = thread_id(tid)
        self.mode = Mode(mode)
        self.generation = uuid.uuid4().hex
        self.sequence = 0
        self.enabled = True
        self.history = None
        self.ticket = None
        self.current = None
        self.live = None
        self.candidate = None
        self.episode = None
        self.notified = set()
        self.record = []
        self.failure = None

    def log(self, action, **kw):
        self.record.append(
            dict(action=action, at=time.time(), revision=self.sequence, **kw)
        )

    def pause_delivery(self):
        if self.live:
            self.log("withdraw", category=self.live["category"])
        self.live = None

    def stop(self, *, erase=False):
        self.enabled = False
        self.pause_delivery()
        self.generation = uuid.uuid4().hex
        self.ticket = None
        self.candidate = None
        self.log("stop")
        if erase:
            self.history = self.current = self.failure = self.episode = None
            self.record.clear()
            self.notified.clear()

    def observe(self, h: History):
        """Do not keep serving a previous conclusion while a correction is unresolved."""
        if not self.enabled or h.thread != self.tid:
            raise HostError("会话已停用或不是选定的会话。")
        change, common = h.change_from(self.history)
        if change == "unchanged":
            return False
        self.pause_delivery()
        if change in ("revision", "revert", "switch", "coverage"):
            self.candidate = None
        self.current = None
        self.history = h
        self.sequence += 1
        self.ticket = None
        self.failure = None
        self.log("observe", change=change, common=common, count=len(h.turns))
        return True

    def due(self, level="light"):
        if level not in ("light", "deep"):
            raise ValueError("分析级别无效。")
        if not self.enabled or not self.history or self.history.partial:
            return None
        if self.ticket and self.ticket.level == level:
            return self.ticket
        if not self.history.turns or not all(t.eligible for t in self.history.turns):
            return None
        self.ticket = Ticket(
            self.generation, self.sequence, evidence_key(self.history), level
        )
        return self.ticket

    def fail(self, job, reason):
        if job is not None and self.enabled and job == self.ticket:
            self.ticket = None
            self.current = self.candidate = None
            self.failure = reason
            self.pause_delivery()
            self.log("unavailable", reason=reason)

    def finish(self, job, result, *, hold_review=True):
        if (
            job is None
            or not self.enabled
            or job != self.ticket
            or job.generation != self.generation
            or job.sequence != self.sequence
        ):
            if self.enabled:
                self.log("discard_late")
            return "late"
        if (
            not isinstance(result, dict)
            or result.get("inputKey") != job.digest
            or result.get("level") != job.level
        ):
            self.fail(job, "分析依据或阶段不一致")
            return "unavailable"
        try:
            report = validate(deepcopy(result["analysis"]), self.history)
        except (AnalysisError, KeyError, ValueError, TypeError):
            self.fail(job, "分析结果不完整或无法追溯")
            return "unavailable"
        self.ticket = None
        self.failure = None
        self.current = report
        self.log(
            "analysis", level=job.level, source=job.digest, decision=report["decision"]
        )
        # A settled focus episode cannot produce a second reminder merely by
        # continuing. Keep a full light reading. A new question, correction,
        # decision or explicit request for review still follows the normal path.
        continuing_focus = (
            self.episode is not None
            and (self.episode, "focus") in self.notified
            and report["category"] == "focus"
            and report["attention"] == "sustained"
            and report["check"] == "enough"
            and report["events"][-1]["kind"] in ("explore", "advance")
        )
        reasons = review_reasons(self.history, report, focus_seen=continuing_focus)
        if reasons and job.level == "light" and hold_review:
            self.current = None
            self.candidate = report["category"]
            self.log("review", reasons=reasons)
            return "review"
        if report["check"] != "enough":
            self.candidate = None
            self.log("unresolved")
            return "unresolved"
        if report["decision"] == "quiet":
            self.candidate = None
            if report["attention"] in ("revisited", "chosen") or any(
                e["kind"] == "clarify" for e in report["events"][-1:]
            ):
                self.episode = None
            self.log("quiet")
            return "quiet"
        self.candidate = report["category"]
        if report["decision"] == "watch":
            self.log("watch")
            return "watch"
        # Within one uninterrupted episode we surface a change once. The category
        # and episode start are local to this observer, never part of model input.
        if self.episode is None:
            self.episode = self.history.turns[-1].key
        token = (self.episode, report["category"])
        if token in self.notified:
            self.candidate = None
            self.log("suppressed_duplicate")
            return "duplicate"
        self.notified.add(token)
        self.candidate = None
        self.log(
            "candidate",
            category=report["category"],
            mode=self.mode.value,
            refs=report["sources"],
            why=report["why"],
        )
        if self.mode == Mode.SHADOW:
            return "shadow"
        self.live = dict(
            id=job.digest,
            category=report["category"],
            note=public_text(report["note"]),
            sources=report["sources"],
        )
        self.log("ready", category=report["category"])
        return "display"

    def dismiss(self):
        if self.live:
            self.log("dismiss", key=self.live["id"])
            self.live = None

    def feedback(self, key, value):
        if not self.enabled or not self.live or key != self.live["id"]:
            return False
        if value not in ("helpful", "known", "inaccurate", "interrupt", "undo"):
            return False
        self.log("feedback", key=key, value=value)
        return True

    def cite(self, ids):
        if self.history is None:
            return []
        ref = references(self.history)
        return [
            dict(ref=k, role=ref[k].role, text=ref[k].text) for k in ref if k in ids
        ]
