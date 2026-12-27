"""Quarantine one ambiguous replacement in the opt-in, silent history lane.

Fail closed for malformed packets, unknown references, confirmed targets and
dependent changes. Do not accept an imprecise replacement as a new user fact.
The unconfirmed turn remains visible for manual source review, not trusted for
a notification or presented as a definitive current state.
"""

from __future__ import annotations
from copy import deepcopy

from ..analysis import AnalysisError
from ..observer import Mode
from ..record import SelectedThread
from ..rpc import thread_id
from .api import BoundTransport, Navigator
from .contract import (
    shape,
    norm,
    position,
    fact_id,
    validated_observations,
    same_subject,
)
from .turnover import Ordered
from .consequence import VerifiedReader, Check, reconcile
from .relation import judge
from .models import Unavailable
from .engine import Engine
from .lens import CheckedProvider


def safe_fragment(packet, analysis, memory):
    """One renamed, unresolved user question or response to a tentative proposal."""
    shape(analysis)
    if len(packet.targets) != 1 or len(analysis["frames"]) != 1:
        return None
    n = packet.targets[0]
    shadow = deepcopy(analysis)
    f = shadow["frames"][0]
    if f["turn"] != n:
        return None
    old = {a["id"]: a for a in packet.body["facts"]}
    roles = {a["id"]: a["role"] for a in packet.body["messages"]}
    active = {a["id"]: a for a in memory.active()}
    excluded = {}
    for i, u in enumerate(f["updates"]):
        target = u["replaces"]
        if not target:
            continue
        a = old.get(target)
        if not a or target not in active or same_subject(a, u):
            return None
        prior = active[target]
        if any(
            a[k] != prior[k]
            for k in ("slot", "kind", "state", "refs", "value", "depends")
        ):
            return None
        question = (
            a["kind"] == u["kind"] == "question" and a["state"] == u["state"] == "open"
        )
        proposal = (
            a["kind"] == u["kind"] == "decision"
            and a["state"] == "tentative"
            and u["state"] == "confirmed"
            and set(a["refs"]) & set(u["refs"])
            and all(roles.get(r) == "assistant" for r in a["refs"])
        )
        if (
            not (question or proposal)
            or not a["refs"]
            or any(r not in roles or position(r) >= n for r in a["refs"])
        ):
            return None
        if not any(position(r) == n and roles.get(r) == "user" for r in u["refs"]):
            return None
        if any(
            norm(prev["slot"]) == norm(u["slot"]) and prev["kind"] == u["kind"]
            for prev in active.values()
        ):
            return None
        excluded[fact_id(n, i)] = target
        u["replaces"] = ""  # validate the remainder on a throw-away copy only
    if len(excluded) != 1:
        return None
    ident, target = next(iter(excluded.items()))
    previous = old[target]
    blocked = {target}
    for key, fact in active.items():
        if blocked.intersection(fact["depends"]):
            blocked.add(key)
    for i, u in enumerate(f["updates"]):
        if any(d not in active or d in blocked for d in u["depends"]):
            return None
        if fact_id(n, i) == ident:
            continue
        # Co-occurring proposals can remain tentative, never overwrite an
        # existing fact or introduce another assertion of a user's decision.
        if (
            u["state"] != "tentative"
            or u["kind"] != "decision"
            or u["replaces"]
            or not all(
                roles.get(r) == "assistant" and position(r) == n for r in u["refs"]
            )
            or any(norm(x["slot"]) == norm(u["slot"]) for x in active.values())
        ):
            return None
    row = validated_observations(packet, shadow)[0]
    user = [r for r, role in roles.items() if position(r) == n and role == "user"]
    other = [r for r, role in roles.items() if position(r) == n and role == "assistant"]
    if not user or not other:
        return None
    # Do not project an inferred commitment, status or rationale from the
    # failed record. Keep its raw exchange and independent proposals for lookup.
    reason = "待核对本次表态与此前事项的对应关系，未替换原记录。"
    event = dict(
        title=reason,
        kind="explore",
        by="both",
        topics=["待核对原话"],
        refs=user + other,
        cause="",
        because=[],
        links=list(previous["refs"]),
    )
    events = [event] + [
        v
        for v in row["events"]
        if v["kind"] == "proposal"
        and v["by"] == "assistant"
        and set(v["refs"]) <= set(other)
        and not v["because"]
    ]
    row.update(
        events=events,
        issue="本轮有一处关联待核对",
        focus="",
        movement="unknown",
        driver="both",
        withheld=excluded,
        unresolved=dict(
            target=target,
            rejected=ident,
            refs=list(dict.fromkeys(previous["refs"] + user + other)),
            reason=reason,
        ),
    )
    row["signal"] = dict(
        action="quiet",
        category="none",
        check="missing",
        impact="none",
        anchor="",
        refs=user + other,
        recall=[],
        note="",
        why=reason,
    )
    return row


class PartialHistory(Engine):
    """An experimental silent projection. Never a second delivery authority."""

    def __init__(self, reader, **kw):
        if kw.get("vault") or kw.get("mode", "shadow") != "shadow":
            raise ValueError("部分记录模式仅支持内存中的静默历史")
        super().__init__(reader, **kw)

    def set_mode(self, mode):
        if Mode(mode) != Mode.SHADOW:
            raise ValueError("次要历史通道不能提示")
        super().set_mode(mode)

    def resume(self, reader, mode=Mode.SHADOW):
        if Mode(mode) != Mode.SHADOW:
            raise ValueError("次要历史通道不能提示")
        super().resume(reader, mode)

    def dispatch(self, sink):
        return None

    def finish(self, job, result):
        status = super().finish(job, result)
        if status != "invalid" or self.error != "invalid" or not self.active:
            return status
        # Only an actual single-turn validation failure can reach this point.
        p = job.request
        if (
            not isinstance(result, dict)
            or result.get("inputKey") != job.digest
            or job.digest != p.digest
            or result.get("level") != p.level
            or self.completed != job.dependency
            or p.targets != [self.completed + 1]
            or self.mode != Mode.SHADOW
            or self.holes
            or self.offline
            or self.history is None
            or self.history.partial
            or self.history.version != job.prefix
        ):
            return status
        try:
            part = safe_fragment(p, result["analysis"], self.memory)
            if not part:
                return status
            temp = deepcopy(self.memory)
            temp.accept(part)
        except (AnalysisError, KeyError, TypeError, ValueError, IndexError):
            return status
        self.memory = temp
        self.completed = part["turn"]
        self.frames.append(
            dict(
                frame=part,
                knownAt=self.completed,
                disposition="unknown",
                scope={},
                stage=job.stage,
                source=job.digest,
                at=self.clock(),
            )
        )
        self.error = None
        self._log("partial_history", turn=self.completed, unresolved=part["unresolved"])
        return "partial"

    def inspect(self, *, through=None, topic=None, raw=False):
        out = super().inspect(through=through, topic=topic, raw=raw)
        gaps = {
            v["knownAt"]: deepcopy(v["frame"]["unresolved"])
            for v in self.frames
            if v["knownAt"] <= out["count"] and "unresolved" in v["frame"]
        }
        out["unresolved"] = gaps
        if gaps:
            out["current"] = None
            out["previous"] = None
            if out["status"] in ("watching", "recorded", "uncertain"):
                out["status"] = "incomplete"
        return out

    @property
    def status(self):
        state = super().status
        if state in ("watching", "uncertain") and any(
            "unresolved" in v["frame"] for v in self.frames
        ):
            return "incomplete"
        return state


class Once:
    """Skip review of a suppressed repeat. Never expose feedback to the model.

    Ask the owner only for a local decision after the first response. Its lock
    is released before either external operation and the result is checked
    against the current source again at commit and dispatch.
    """

    def __init__(self, reader, already_seen):
        self.reader = reader
        self.already_seen = already_seen

    def __call__(self, q):
        return self.guarded(q, lambda: False)

    def guarded(self, q, cancelled):
        if cancelled():
            raise Unavailable("已取消")
        read = getattr(self.reader.first, "guarded", None)
        main = read(q, cancelled) if read else self.reader.first(q)
        if cancelled():
            raise Unavailable("已取消")
        if judge(q, main)["action"] != "offer":
            return main
        duplicate = self.already_seen(q, main)
        if cancelled():
            raise Unavailable("已取消")
        if duplicate:
            return main
        proof = self.reader.review(Check(q), cancelled)
        if cancelled():
            raise Unavailable("已取消")
        return reconcile(q, main, proof)


def same_episode(e, q, raw):
    return judge(q, raw, e.outbox, e.readings)["action"] == "duplicate"


class ContinuityNavigator(Navigator):
    """In-memory trial only. Reader and delivery are explicit, just as in Navigator."""

    def __init__(
        self,
        rpc,
        selected,
        provider,
        *,
        current_reader,
        independent_reader=None,
        sink=None,
        parallel=True,
    ):
        if not callable(current_reader):
            raise TypeError("需要独立当前判断通道")
        self.thread = thread_id(selected)
        self._transport = BoundTransport(rpc, self.thread)
        self._sink = sink
        self.folder = None
        self._engine = PartialHistory(SelectedThread(self._transport, self.thread))
        if independent_reader is not None:
            provider = CheckedProvider(provider, independent_reader)
        if isinstance(current_reader, VerifiedReader):
            current_reader = Once(current_reader, self._seen)
        self._service = Ordered(
            self._engine, provider, current_reader, sink=sink, parallel=parallel
        )

    def _seen(self, q, raw):
        lane = self._service.instant
        with lane.lock:
            engine = lane.engine
            if (
                lane.finished
                or not engine.active
                or engine.job is None
                or q.digest != engine.job.digest
                or engine.offline
                or engine.history is None
                or engine.job.prefix != engine.history.version
            ):
                raise Unavailable("当前会话已经变化")
            return same_episode(engine, q, raw)
