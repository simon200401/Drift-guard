"""Opt-in immediate decisions on one immutable, fully visible prefix.

The normal engine still owns the timeline. This lane never overwrites a fact,
feeds its suggestion to an LLM or writes to a chat. Only this lane can deliver
when selected. No second install, account, raw history file or automatic RPC.
"""

from __future__ import annotations
from copy import deepcopy
from .engine import Engine, Job
from .service import Scheduler
from .relation import judge, request, watches
from .models import RateLimited
from ..analysis import AnalysisError
from ..rpc import HostError
from ..observer import Mode


class Immediate(Engine):
    """Latest-only original-text reader using the same stop and delivery guards."""

    def __init__(self, reader, *, mode=Mode.SHADOW, **options):
        if options.get("vault") is not None or options.get("layered"):
            raise ValueError("即时判断只支持内存和原始对照表达")
        super().__init__(reader, mode=mode, **options)
        self.readings = []

    def _trim(self, common):
        self.readings = [r for r in self.readings if r["turn"] <= common]
        self.outbox = [r for r in self.outbox if r["turn"] <= common]
        self.completed = min(self.completed, common)
        self.holes = {n: v for n, v in self.holes.items() if n <= common}
        self.error = None

    def sync(self):
        changed = super().sync()
        if changed and self.job and self.history.version != self.job.prefix:
            self._log("superseded", turn=self.job.request.turn)
            self.job = None
        return changed

    def _missing(self, n, why):
        self.readings.append(
            dict(
                turn=n,
                action="unknown",
                why=why,
                anchor="",
                refs=[],
                result="unknown",
                review="",
                earlier="",
                note="",
                kind="other",
            )
        )
        self.completed = n
        self._log("uncertain", turn=n, reason=why)

    def next_job(self):
        if not self.active:
            return
        self.sync()
        if self.job or self.error or self.offline or not self.history:
            return
        h = self.history
        n = len(h.turns)
        if n <= self.completed or n == 0 or h.turns[-1].pending:
            return
        if n <= self.barrier:
            self.completed = n  # no historical intervention, even after reconnect
            return
        try:
            q = request(h, self.context_limit)
        except AnalysisError as exc:
            self._missing(n, str(exc))
            return
        self.job = Job(
            q,
            q.digest,
            h.version,
            self.completed,
            "current",
            self.clock(),
            self.mode == Mode.SHADOW,
            self.generation,
        )
        return self.job

    def fail(self, job, error):
        self.sync()
        if not self._match(job):
            return "late"
        self.job = None
        self._log_call(job, None, "failure")
        if isinstance(error, RateLimited):
            self.error = "quota"
        self._missing(job.request.turn, "本次分析未完成")
        return "unknown"

    def finish(self, job, reply):
        if not self._match(job):
            return "late"
        self.sync()
        if not self._match(job) or self.offline or self.history.version != job.prefix:
            return "late"
        self.job = None
        n = job.request.turn
        try:
            q = request(self.history, self.context_limit)
            if job.digest != q.digest or reply.get("level") != q.level:
                raise AnalysisError("原文或请求级别不同")
            d = judge(q, reply, self.outbox, self.readings)
        except (AnalysisError, AttributeError, KeyError, TypeError, ValueError) as exc:
            self._missing(
                n, str(exc) if isinstance(exc, AnalysisError) else "返回不完整"
            )
            self._log_call(job, reply, "invalid")
            return "unknown"
        self.completed = n
        if d["action"] == "offer":
            if n <= self.barrier:
                d["action"] = "history"
            else:
                status = "shadow" if job.quiet or self.mode == Mode.SHADOW else "ready"
                seen = d["review"]
                row = dict(
                    frame=dict(turn=n, signal=d),
                    scope=dict(epoch=seen, anchor=d["anchor"], category=d["result"]),
                    at=self.clock(),
                )
                self._record_offer(row, job, status)
                d["action"] = status
        self.readings.append(d)
        self._log_call(job, reply, d["action"])
        return d["action"]

    def erase(self):
        self.readings.clear()
        super().erase()

    @property
    def status(self):
        state = super().status
        if (
            state == "watching"
            and self.readings
            and self.readings[-1]["action"] == "unknown"
        ):
            return "uncertain"
        return state

    def inspect(self, *, through=None, topic=None, raw=False):
        view = super().inspect(through=through, topic=topic, raw=raw)
        items = [d for d in self.readings if d["turn"] <= view["count"]]
        view.update(
            decisions=deepcopy(items),
            pending=watches(items),
            analyzedThrough=items[-1]["turn"] if items else 0,
        )
        if through is not None:
            view["status"] = (
                "recorded"
                if items
                and items[-1]["turn"] == through
                and items[-1]["action"] != "unknown"
                else "unknown"
            )
        return view


class _Snapshot:
    """Share only the raw selected source, including immediate revisions."""

    def __init__(self, owner):
        self.owner = owner
        self.selected = owner.tid
        self.stopped = False

    def poll(self):
        e = self.owner
        if self.stopped or not e.active:
            raise HostError("会话不可用")
        e.sync()
        if e.offline or not e.history or e.error in ("quota", "storage", "analysis"):
            raise HostError("当前材料不可用")
        return e.history

    def stop(self):
        self.stopped = True


class Combined(Scheduler):
    """One caller-owned service. Timeline enrichment is silent and may lag."""

    def __init__(self, engine, provider, reader, *, sink=None, parallel=True):
        if engine.vault is not None:
            raise ValueError("实验通道只允许会话内存")
        super().__init__(engine, provider, parallel=parallel)
        self.instant = Scheduler(
            Immediate(_Snapshot(engine)), reader, sink=sink, parallel=False
        )
        self.instant.wake = self.wake

    def tick(self):
        with self.lock:
            if self.finished:
                return
            self.instant.tick()
            super().tick()

    def idle(self):
        with self.lock:
            return super().idle() and self.instant.idle()

    def control(self, operation, *args, **kwargs):
        with self.lock:
            if self.finished:
                raise HostError("观察服务已关闭")
            if operation in ("acknowledge", "reminder_detail", "set_mode"):
                return self.instant.control(operation, *args, **kwargs)
            if operation == "inspect":
                if self.instant.engine.active:
                    self.instant.engine.sync()
                main = super().control(operation, *args, **kwargs)
                fast = self.instant.control(operation, *args, **kwargs)
                # Distinguish the retrospective decisions from the live channel.
                main["historicalAnalysis"] = main["decisions"]
                main["historicalPending"] = main["pending"]
                for k in ("reminders", "decisions", "pending", "mode"):
                    main[k] = fast[k]
                main["currentReadStatus"] = fast["status"]
                main["currentReadThrough"] = fast["analyzedThrough"]
                return main
            if operation in ("stop", "erase"):
                self.instant.control(operation)
            result = super().control(operation, *args, **kwargs)
            if operation in ("resume", "replace_reader"):
                self.instant.control(operation, _Snapshot(self.engine))
            if operation == "retry":
                self.instant.control(operation)
            return result

    def close(self, wait=True):
        with self.lock:
            if self.finished:
                return
            self.instant.close(wait=False)
        super().close(wait=wait)
        if wait:
            self.instant.pool.shutdown(wait=True, cancel_futures=True)
