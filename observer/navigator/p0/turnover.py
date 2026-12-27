"""Preserve already-finished, silent readings when the next exchange arrives.

The live lane checks its source before consuming a worker result. An append
invalidates delivery even if a result is already waiting. Keep only the
independently verified interpretation of that prefix, before starting a new
job. Never wait, re-read the model, replay a notice or revive a stale worker.
"""

from __future__ import annotations

from ..analysis import AnalysisError
from .current import Combined, Immediate, _Snapshot
from .relation import judge, request, watches
from .service import Scheduler


class Adjacent(Immediate):
    """A single handoff to the next decision, restricted to unchanged text."""

    def __init__(self, *args, **kw):
        super().__init__(*args, **kw)
        self._prior = None
        self.interrupted = {}

    def erase(self):
        super().erase()
        self.interrupted.clear()

    def _invalidate(self, reason):
        self._prior = None
        super()._invalidate(reason)

    def _trim(self, common):
        super()._trim(common)
        self.interrupted = {
            turn: at for turn, at in self.interrupted.items() if at <= common
        }
        self.readings = [
            r for r in self.readings if r.get("knownAt", r["turn"]) <= common
        ]

    def sync(self):
        old = self.job
        changed = super().sync()
        if changed and old and self.job is None and old.revision == self.generation:
            self._prior = old
        return changed

    def _same_source(self, job):
        h = self.history
        return (
            job is not None
            and self._prior is job
            and self.active
            and not self.offline
            and not self.error
            and self.job is None
            and self.generation == job.revision
            and self.completed == job.dependency
            and h is not None
            and h.thread == self.tid
            and not h.partial
            and max(self.completed, self.barrier) < job.request.turn < len(h.turns)
            and h.prefix(job.request.turn).version == job.prefix
        )

    def _no_reading(self, n, now):
        # A worker was superseded, not a separate observation against the
        # relationship. The new reader still has the original exchange.
        self.interrupted[n] = now
        self._log("unread_at_handoff", turn=n, knownAt=now)

    def _handoff_record(self, q, reply):
        if not isinstance(reply, dict) or reply.get("level") != q.level:
            raise AnalysisError("没有完整的同源结果")
        return judge(q, reply, self.outbox, self.readings)

    def pass_on(self, job, reply):
        # The service calls this only after a source check and before a new job.
        if not self._same_source(job):
            return False
        self._prior = None
        n = job.request.turn
        now = len(self.history.turns)
        try:
            q = request(self.history.prefix(n), self.context_limit)
            if q.digest != job.digest:
                raise AnalysisError("原始观察已变化")
            row = self._handoff_record(q, reply)
        except (AnalysisError, KeyError, TypeError, ValueError, AttributeError):
            self._no_reading(n, now)
            return False
        if row["action"] not in ("quiet", "closed", "unknown", "out_of_scope", "watch"):
            self._log("not_delivered", turn=n)
            return False
        self.readings.append(dict(row, note="", knownAt=now))
        self.completed = n
        self._log("silent_history", turn=n, knownAt=now)
        return True

    def next_job(self):
        if self.job is not None or self._prior is not None:
            self.sync()
        if self._prior is not None:
            self.pass_on(self._prior, None)
            self._prior = None
        return super().next_job()

    def finish(self, job, reply):
        result = super().finish(job, reply)
        if result == "late" and self._prior is job:
            self.sync()
            self.pass_on(job, reply)
        return result

    def inspect(self, *, through=None, topic=None, raw=False):
        view = super().inspect(through=through, topic=topic, raw=raw)
        # A later interpretation is unavailable when inspecting the old turn.
        if through is not None:
            items = [
                d for d in view["decisions"] if d.get("knownAt", d["turn"]) <= through
            ]
            if len(items) < len(view["decisions"]):
                view.update(
                    decisions=items,
                    pending=watches(items),
                    analyzedThrough=items[-1]["turn"] if items else 0,
                    status="unknown",
                )
        view["interrupted"] = {
            n: t for n, t in self.interrupted.items() if t <= view["count"]
        }
        return view


class HandoffScheduler(Scheduler):
    def _discard(self):
        if self.task and not self.finished:
            job, future, _ = self.task
            if self.engine._same_source(job):
                # While the host is still producing the next answer, there is
                # no eligible live job. A running, source-bound read may finish
                # in this interval. Do not start queued work or extend the wait
                # beyond the next completed exchange. Revisions always cancel.
                h = self.engine.history
                if (
                    len(h.turns) == job.request.turn + 1
                    and h.turns[-1].pending
                    and future.running()
                ):
                    return
                value = None
                if (
                    future.done()
                    and not future.cancelled()
                    and future.exception() is None
                ):
                    value = future.result()
                self.engine.pass_on(job, value)
        super()._discard()


class Ordered(Combined):
    """Keep the existing background lane and exactly one live delivery authority."""

    live_engine = Adjacent

    def __init__(self, engine, provider, reader, *, sink=None, parallel=True):
        if engine.vault is not None:
            raise ValueError("仅限内存中的合成验证")
        Scheduler.__init__(self, engine, provider, parallel=parallel)
        self.instant = HandoffScheduler(
            self.live_engine(_Snapshot(engine)), reader, sink=sink, parallel=False
        )
        self.instant.wake = self.wake

    def control(self, operation, *args, **kwargs):
        with self.lock:
            view = super().control(operation, *args, **kwargs)
            if operation == "inspect":
                view["currentReadGaps"] = {
                    n: t
                    for n, t in self.instant.engine.interrupted.items()
                    if t <= view["count"]
                }
            return view
