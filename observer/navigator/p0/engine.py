"""One selected conversation. All state transitions happen on the owning thread.

Analysis workers only hold a limited Packet. They never receive host access,
delivery handles, feedback, writable state or a reference to this object.
"""

from __future__ import annotations

from copy import deepcopy
from dataclasses import dataclass, field
from time import time
import uuid

from ..analysis import AnalysisError
from ..observer import Mode, public_text
from ..record import History
from ..rpc import HostError, thread_id
from .context import packet, batch_end, MAX_CONTEXT, MAX_BATCH
from .contract import (
    Packet,
    ProposalConflict,
    validate,
    validated_observations,
    position,
    SCHEMA_VERSION,
)
from .memory import Understanding, DependencyConflict
from .lens import adjudicate
from .models import RateLimited
from .policy import escalation, disposition, scope, qualify_focus
from .store import StoreError


@dataclass(frozen=True)
class Job:
    request: Packet
    digest: str
    prefix: str
    dependency: int
    stage: str
    started: float
    quiet: bool
    revision: str
    key: str = field(default_factory=lambda: uuid.uuid4().hex)


class Engine:
    def __init__(
        self,
        reader,
        *,
        mode=Mode.SHADOW,
        vault=None,
        clock=time,
        max_batch=MAX_BATCH,
        context_limit=MAX_CONTEXT,
        layered=False,
    ):
        self.reader = reader
        self.tid = thread_id(reader.selected)
        self.vault = vault
        self.clock = clock
        self.max_batch = max(1, min(MAX_BATCH, max_batch))
        self.context_limit = context_limit
        self.layered = layered
        self.mode = Mode(mode)
        self.enabled = True
        self.erased = False
        self.closed = False
        self.generation = uuid.uuid4().hex
        self.history = None
        self.completed = 0
        self.barrier = 0
        self.frames = []
        self.memory = Understanding()
        self.holes = {}
        self.outbox = []
        self.traces = []
        self.calls = []
        self.job = None
        self.again = None
        self.split_until = 0
        self.error = None
        self.restoring = True
        self.offline = False
        self._last_revision = 0
        if vault:
            data = vault.load()
            if data is not None:
                self._restore(data)

    def _restore(self, data):
        if data["tid"] != self.tid or data["schema"] != SCHEMA_VERSION:
            raise StoreError("存档属于另一会话或数据版本")
        self.history = History.from_dict(data["history"]) if data["history"] else None
        if self.history and self.history.thread != self.tid:
            raise StoreError("存档会话不匹配")
        for field_name in (
            "frames",
            "outbox",
            "calls",
            "traces",
            "completed",
            "enabled",
            "error",
        ):
            setattr(self, field_name, data[field_name])
        self.holes = {int(k): v for k, v in data["holes"].items()}
        self.memory = Understanding(x["frame"] for x in self.frames)
        self.mode = Mode(data["mode"])
        self.barrier = self._historical_end(self.history)
        self._withdraw("restart")
        if not self.enabled:
            self.reader.stop()
        self._log("restore", enabled=self.enabled)
        self._save()

    def _save(self):
        if self.erased or self.closed:
            return
        if self.vault:
            try:
                self.vault.save(
                    dict(
                        schema=SCHEMA_VERSION,
                        tid=self.tid,
                        history=self.history.to_dict() if self.history else None,
                        mode=self.mode.value,
                        enabled=self.enabled,
                        completed=self.completed,
                        frames=self.frames,
                        holes=self.holes,
                        outbox=self.outbox,
                        error=self.error,
                        traces=self.traces,
                        calls=self.calls,
                    )
                )
            except StoreError:
                self.error = "storage"
                self._invalidate("storage")
                raise

    def _log(self, event, **params):
        if not self.erased and not self.closed:
            self.traces.append(dict(event=event, at=self.clock(), **params))

    def _withdraw(self, reason):
        for item in self.outbox:
            if not item["closed"]:
                item.update(closed=reason, closedAt=self.clock())
                if item["status"] == "reserved":
                    item["status"] = "unknown"
                elif item["status"] == "ready":
                    item["status"] = "revoked"
                self._log("withdraw", turn=item["turn"], reason=reason)

    def _invalidate(self, reason):
        self._withdraw(reason)
        if self.job:
            self._log("cancel", atTurn=self.job.request.targets[-1], reason=reason)
        self.job = self.again = None
        self.generation = uuid.uuid4().hex

    def _trim(self, common):
        # Batch interpretations are indivisible across a rewind.
        keep = [r for r in self.frames if r["knownAt"] <= common]
        self.holes = {n: v for n, v in self.holes.items() if n <= common}
        self.completed = max([0, *self.holes, *(x["frame"]["turn"] for x in keep)])
        self.frames = keep
        self.outbox = [r for r in self.outbox if r["turn"] <= self.completed]
        self.memory = Understanding(x["frame"] for x in keep)
        self.split_until = 0
        self.error = None

    @property
    def active(self):
        return self.enabled and not self.closed and not self.erased

    @staticmethod
    def _historical_end(h):
        if not h or not h.turns:
            return 0
        return len(h.turns) - int(h.turns[-1].pending)

    def sync(self):
        """Check for new text, even while a worker is waiting on inference."""
        if not self.active:
            return False
        try:
            h = self.reader.poll()
            if (
                h is self.history
                and h is not None
                and not self.restoring
                and not self.offline
            ):
                return False
            if h.thread != self.tid or len(h.sources()) != sum(
                len(t.messages) for t in h.turns
            ):
                raise HostError("会话或消息标识异常")
        except (HostError, OSError, KeyError, ValueError, AttributeError, TypeError):
            if not self.offline:
                self.offline = True
                self.restoring = True
                self._invalidate("disconnected")
                self._log("disconnected")
                self._save()
            return False
        change, common = h.change_from(self.history)
        if self.history and h.gaps != self.history.gaps:
            change = "coverage"
        if (
            change == "coverage"
            and self.history
            and not self.history.turns
            and self.history.gaps == ("尚无可核对的内容",)
            and h.turns
            and not h.gaps
        ):
            change = "append"
        reset = change in ("switch", "revision", "revert", "coverage")
        if reset:
            self._invalidate("branch_changed")
            self._trim(0 if change in ("switch", "coverage") else common)
        changed = change != "unchanged"
        if self.restoring or self.offline or reset:
            self.barrier = self._historical_end(h)
            self.offline = self.restoring = False
            self._log("recovered", through=self.barrier)
            changed = True
        if not changed:
            return False
        self._withdraw("source_changed")
        self.history = h
        self._last_revision += 1
        self._log("source", change=change, common=common, count=len(h.turns))
        self._save()
        return True

    def _make(self, start, end, stage, force=()):
        p = packet(
            self.history,
            self.memory,
            start,
            end,
            level="deep" if stage == "review" else "light",
            force=force,
            omit=self.holes,
            limit=self.context_limit,
            independent=stage == "review",
        )
        self.job = Job(
            p,
            p.digest,
            self.history.prefix(end).version,
            self.completed,
            stage,
            self.clock(),
            self.mode == Mode.SHADOW or end <= self.barrier,
            self.generation,
        )
        self._log("begin", stage=stage, targets=p.targets, key=p.digest)
        return self.job

    def next_job(self):
        if not self.active:
            return None
        self.sync()
        if self.job or self.offline or self.error or not self.history:
            return None
        h = self.history
        while self.completed < len(h.turns):
            start = self.completed + 1
            t = h.turns[start - 1]
            if t.eligible:
                break
            if t.pending and start == len(h.turns):
                return None
            self.holes[start] = list(t.gaps) or [t.status]
            self.completed = start
            self._log("gap", turn=start, reason=t.status)
            self._save()
        if self.completed >= len(h.turns):
            return None
        start = self.completed + 1
        end = start
        stage = "light"
        force = ()
        if self.again:
            stage, end, force = self.again
            self.again = None
        elif start > self.split_until:
            end = batch_end(h, start, self.max_batch, self.context_limit)
            # Never fold fresh messages into a restoration snapshot.
            if start <= self.barrier:
                end = min(end, self.barrier)
        try:
            return self._make(start, end, stage, force)
        except AnalysisError as exc:
            if end > start:
                self.split_until = end
                return self.next_job()
            self.error = "evidence"
            self._log("incomplete", turn=start, detail=str(exc))
            self._save()
            return None

    def _match(self, job):
        return bool(
            job
            and self.active
            and self.job
            and self.job.key == job.key
            and job.revision == self.generation
            and job.dependency == self.completed
            and self.history
            and self.history.prefix(job.request.targets[-1]).version == job.prefix
        )

    def _log_call(self, job, result, status):
        result = result if isinstance(result, dict) else {}
        end = self.clock()
        self.calls.append(
            dict(
                stage=job.stage,
                key=job.digest,
                targets=job.request.targets,
                started=job.started,
                ended=end,
                status=status,
                mode="replay" if result.get("replayed") else "provider",
                elapsed=result.get("elapsed"),
                model=result.get("model"),
                tokens=(
                    result["usage"].get("total_tokens")
                    if isinstance(result.get("usage"), dict)
                    else None
                ),
            )
        )

    def fail(self, job, error):
        if not self._match(job):
            return "late"
        self._log_call(job, None, "failure")
        self.error = "quota" if isinstance(error, RateLimited) else "analysis"
        self._log("failed", turn=job.request.targets[-1], code=self.error)
        self._invalidate(self.error)
        self._save()
        return "failed"

    def finish(self, job, result):
        if not self._match(job):
            return "late"
        self.sync()
        if not self._match(job):
            if self.active:
                self._log_call(job, result, "late")
                self._save()
            return "late"
        p = job.request
        end = p.targets[-1]
        old = end != len(self.history.turns)
        try:
            if (
                not isinstance(result, dict)
                or job.digest != p.digest
                or result.get("inputKey") != job.digest
                or result.get("level") != p.level
            ):
                raise AnalysisError("请求来源或级别不匹配")
            frames = validated_observations(p, result["analysis"])
            for row in frames:
                if row.get("withheld"):
                    self._log(
                        "withheld_proposal", turn=row["turn"], targets=row["withheld"]
                    )
            qualify_focus(self.history, frames, self.memory)
            if job.stage == "review" and "independent" in result:
                adjudicate(p, result, frames[-1])
            if job.stage != "review":
                plan = escalation(
                    self.history,
                    frames,
                    self.memory,
                    p,
                    self.outbox,
                    supplemented=job.stage == "recall",
                )
                if plan.action == "unresolved":
                    frames[-1]["signal"].update(
                        check="missing", action="quiet", note=""
                    )
                if plan.action in ("split", "recall", "review"):
                    self._log_call(job, result, plan.action)
                    self.job = None
                    self._log(
                        plan.action,
                        turn=end,
                        reasons=list(plan.reasons),
                        refs=list(plan.refs),
                    )
                    if plan.action == "split":
                        self.split_until = max(self.split_until, end)
                    else:
                        self.again = (plan.action, end, plan.refs)
                    self._save()
                    return plan.action
            # Validate dependency closure on a scratch projection before commit.
            temp = deepcopy(self.memory)
            entries = []
            for frame in frames:
                status = disposition(self.history, frame, temp, self.outbox)
                scoped = scope(temp, frame)
                if status == "watch" and frame["signal"]["action"] == "offer":
                    frame["signal"].update(action="watch", note="")
                    evidence = frame.get("consideration", {}).get("evidence", {})
                    if evidence.get("restraint"):
                        frame["signal"]["why"] = evidence["restraint"]
                if frame.get("coveredBy"):
                    self._log(
                        "conscious_focus",
                        turn=frame["turn"],
                        ref=frame["coveredBy"]["ref"],
                    )
                temp.accept(frame)
                entries.append(
                    dict(
                        frame=frame,
                        knownAt=end,
                        disposition=status,
                        scope=scoped,
                        stage=job.stage,
                        source=job.digest,
                        at=self.clock(),
                    )
                )
        except (TypeError, ValueError, KeyError, AnalysisError, IndexError) as exc:
            self._log_call(job, result, "invalid")
            self.job = None
            if len(p.targets) > 1:
                self.split_until = max(self.split_until, end)
                self._log("split", turn=end, reasons=["invalid_batch"])
                self._save()
                return "split"
            if isinstance(exc, ProposalConflict) and p.level == "light":
                # The independent reader never sees the rejected updates. A
                # second inconsistent result remains an error, without retry.
                self.again = ("review", end, exc.refs)
                self._log(
                    "review",
                    turn=end,
                    reasons=["proposal_conflict"],
                    refs=list(exc.refs),
                )
                self._save()
                return "review"
            if isinstance(exc, DependencyConflict) and p.level == "light":
                # Rebuild the affected issues from raw sources. Do not expose
                # the first interpretation as facts, or allow recursive reviews.
                active = {x["id"]: x for x in p.body["facts"]}
                refs = set()
                for update in frames[-1]["updates"]:
                    refs.update(update["refs"])
                    for previous in (*update["depends"], update["replaces"]):
                        if previous in active:
                            refs.update(active[previous]["refs"])
                self.again = ("review", end, tuple(sorted(refs)))
                self._log(
                    "review",
                    turn=end,
                    reasons=["dependency_conflict"],
                    refs=sorted(refs),
                )
                self._save()
                return "review"
            self.error = "invalid"
            self._invalidate("invalid")
            self._log(
                "failed",
                turn=end,
                code="invalid",
                detail=str(exc) if isinstance(exc, AnalysisError) else "模型返回不完整",
            )
            self._save()
            return "invalid"
        self._log_call(job, result, "historical" if old else "accepted")
        self.completed = end
        self.memory = temp
        self.job = None
        self.frames.extend(entries)
        for row in entries:
            t = row["frame"]["turn"]
            if row["disposition"] == "offer":
                if (t < end or old) and t <= self.barrier:
                    row["disposition"] = "history"
                elif t < end or old:
                    row["disposition"] = "missed"
                elif not self._sufficient_sources(row):
                    row["disposition"] = "incomplete"
                else:
                    status = (
                        "history"
                        if end <= self.barrier
                        else (
                            "shadow"
                            if job.quiet or self.mode == Mode.SHADOW
                            else "ready"
                        )
                    )
                    row["disposition"] = status
                    self._record_offer(row, job, status)
            priority = next(
                (x for x in self.outbox if x.get("priority") and x["turn"] == t), None
            )
            if priority:
                signal = row["frame"]["signal"]
                if (
                    signal["action"] == "offer"
                    and signal["category"] == priority["category"]
                ):
                    row["disposition"] = "already_checked"
                    priority["confirmedByTimeline"] = True
                else:
                    priority["confirmedByTimeline"] = False
                    if not priority["closed"]:
                        priority.update(closed="reinterpreted", closedAt=self.clock())
                    self._log("priority_disagreement", turn=t)
            self._log(
                "decision",
                turn=t,
                decision=row["disposition"],
                historical=old or t <= self.barrier,
            )
        self._save()
        return entries[-1]["disposition"]

    def _sufficient_sources(self, row):
        """Don't bridge a gap by guessing. A later, independent matter may
        be judged only from a new user statement and a complete local chain.
        Never drop the gap from the timeline or treat the missing turn as quiet.
        """
        if self.history.gaps:
            return False
        if not self.holes:
            return True
        if row["stage"] != "review":
            return False
        last = max(self.holes)
        s = row["frame"]["signal"]
        if not s["anchor"] or position(s["anchor"]) <= last or "u" not in s["anchor"]:
            return False
        if any(position(k) <= last for k in s["refs"]):
            return False
        if s["category"] == "focus" and not any(
            a["turn"] > last
            and a["turn"] < row["frame"]["turn"]
            and a["movement"] in ("enter", "expand", "deepen")
            for a in self.memory.attention
        ):
            return False
        return any(
            f["kind"] in ("goal", "purpose", "criterion", "question")
            and f["state"] in ("open", "confirmed")
            and not f["depends"]
            and s["anchor"] in f["refs"]
            and all(position(x) > last for x in f["refs"])
            for f in self.memory.active()
        )

    def _record_offer(self, row, job, status, priority=False):
        s = row["frame"]["signal"]
        # The timing decision is final at this point. Both views refer to
        # the very same candidate. Do not alter the source frame for display.
        copy_fields = dict(note=public_text(s["note"]), why=public_text(s["why"]))
        if self.layered:
            from .wording import present

            view = present(row["frame"])
            copy_fields.update(
                note=view["note"], why=view["why"], wording=view["source"]
            )
        self.outbox.append(
            dict(
                id=uuid.uuid4().hex,
                turn=row["frame"]["turn"],
                source=job.prefix,
                **row["scope"],
                status=status,
                at=row["at"],
                priority=priority,
                afterGap=max(self.holes, default=None),
                **copy_fields,
                refs=list(dict.fromkeys(s["refs"])),
                closed=None,
                closedAt=None,
                submitted=None,
                shown=None,
                seen=None,
                feedback=[],
            )
        )

    def priority_result(self, job, result):
        """Early notice on an independently read *complete* source only.
        This path never commits a memory update over an unfinished prefix.
        """
        if not self.active or job.revision != self.generation:
            return "late"
        self.sync()
        n = job.request.targets[-1]
        if (
            self.offline
            or self.error
            or self.history is None
            or self.history.version != job.prefix
            or self.completed != job.dependency
            or n != len(self.history.turns)
            or n <= self.barrier
            or self.history.partial
            or self.holes
            or not self.job
            or self.job.request.targets[-1] >= n
        ):
            return "stale"
        try:
            p = job.request
            if (
                job.stage != "priority"
                or p.level != "deep"
                or p.targets != [n]
                or p.digest != job.digest
                or result.get("inputKey") != job.digest
                or result.get("level") != "deep"
            ):
                raise AnalysisError("无法核对优先任务")
            # Reconstruct the whole independent evidence pack. Do not trust a
            # partial summary or a changed set of stored dependencies.
            from ..analysis import references

            raw = references(self.history)
            fresh = packet(
                self.history,
                self.memory,
                n,
                n,
                level="deep",
                force=tuple(raw),
                limit=self.context_limit,
                independent=True,
            )
            if fresh.digest != p.digest:
                raise AnalysisError("原文依赖发生变化")
            reading = deepcopy(validate(p, result["analysis"]))
            qualify_focus(self.history, reading, self.memory)
            focus = reading[0]
            if "independent" in result:
                adjudicate(p, result, focus)
            verdict = disposition(self.history, focus, self.memory, self.outbox)
            if any(x["turn"] == n for x in self.outbox):
                verdict = "duplicate"
            if verdict == "offer":
                kind = "shadow" if job.quiet or self.mode == Mode.SHADOW else "ready"
                self._record_offer(
                    dict(frame=focus, scope=scope(self.memory, focus), at=self.clock()),
                    job,
                    kind,
                    priority=True,
                )
                verdict = kind
        except (AnalysisError, KeyError, ValueError, TypeError, AttributeError):
            verdict = "invalid"
        self._log_call(job, result, verdict)
        self._log("priority_checked", turn=n, decision=verdict)
        self._save()
        return verdict

    def retry(self):
        if not self.active:
            return False
        self.error = None
        self.restoring = True
        self._invalidate("retry")
        self.sync()
        return not self.offline

    def replace_reader(self, reader):
        if not self.active or reader.selected != self.tid:
            raise HostError("必须重新连接同一会话")
        self.reader.stop()
        self.reader = reader
        return self.retry()

    def set_mode(self, mode):
        if not self.active:
            raise HostError("观察尚未开启")
        self.mode = Mode(mode)
        # A new mode takes effect for future turns only.
        self.sync()
        if self.history:
            self.barrier = max(self.barrier, self._historical_end(self.history))
        if self.mode == Mode.SHADOW:
            self._withdraw("shadow_mode")
        self._save()

    def stop(self):
        if not self.active:
            return
        self.enabled = False
        self._invalidate("stopped")
        self.reader.stop()
        self._log("stop")
        self._save()

    def resume(self, reader, mode=Mode.SHADOW):
        if self.active or self.closed or self.erased or reader.selected != self.tid:
            raise HostError("只能恢复原先停用的一段会话")
        self.reader = reader
        self.mode = Mode(mode)
        self.enabled = True
        self._log("resume")
        self.retry()

    def erase(self):
        if self.closed:
            raise StoreError("对象已释放")
        if self.active:
            self.reader.stop()
        self.enabled = False
        self._invalidate("erased")
        self.erased = True
        self.history = None
        self.completed = self.barrier = self.split_until = 0
        self.memory = Understanding()
        self.frames.clear()
        self.traces.clear()
        self.calls.clear()
        self.outbox.clear()
        self.holes.clear()
        self.error = None
        if self.vault:
            self.vault.erase()

    def close(self):
        """Graceful shutdown preserves the selected enabled/stopped preference."""
        if self.closed:
            return
        if self.active:
            self.reader.stop()
        self._invalidate("shutdown")
        try:
            self._save()
        finally:
            self.closed = True
            if self.vault:
                self.vault.close()

    def _ticket(self, key):
        return next((x for x in self.outbox if x["id"] == key), None)

    def dispatch(self, sink):
        """At most one send. Record intent durably before invoking any user endpoint.

        The sink reports 'submitted', 'shown', 'simulated' or 'failed'. Never
        infer attention or benefit from transport success.
        """
        if not self.active or self.mode != Mode.DISPLAY:
            return None
        self.sync()
        if self.error or self.offline or not self.history:
            return None
        for item in reversed(self.outbox):
            if item["closed"] or item["status"] != "ready":
                continue
            if (
                item["turn"] != len(self.history.turns)
                or item["source"] != self.history.version
                or item["turn"] <= self.barrier
            ):
                self._withdraw("expired")
                self._save()
                return None
            item.update(status="reserved", submitted=self.clock())
            self._save()
            # Re-read after the persistence barrier: corrections during the
            # save window must win too.
            self.sync()
            if (
                item["closed"]
                or not self.active
                or self.offline
                or self.mode != Mode.DISPLAY
            ):
                item["status"] = "revoked"
                self._save()
                return None
            payload = deepcopy(
                {k: item[k] for k in ("id", "turn", "category", "note", "refs")}
            )
            try:
                status = sink(payload)
            except Exception:
                status = "unknown"
            if status not in ("submitted", "shown", "simulated", "failed"):
                status = "unknown"
            item["status"] = status
            if status == "shown":
                item["shown"] = self.clock()
            self._log("dispatch", turn=item["turn"], status=status)
            self._save()
            return deepcopy(item)
        return None

    def acknowledge(self, key, action, *, value=True):
        if not self.active or action not in (
            "shown",
            "read",
            "dismiss",
            "expired",
            "helpful",
            "known",
            "interrupt",
            "inaccurate",
        ):
            return False
        self.sync()
        entry = self._ticket(key)
        if (
            not entry
            or entry["closed"]
            or entry["status"] not in ("submitted", "shown", "simulated")
        ):
            return False
        if action == "shown":
            if entry["shown"] is not None or entry["status"] == "simulated":
                return False
            entry.update(shown=self.clock(), status="shown")
        elif action == "read":
            entry["seen"] = self.clock()
        elif action in ("dismiss", "expired"):
            entry.update(closed=action, closedAt=self.clock())
        elif value and action not in entry["feedback"]:
            entry["feedback"].append(action)
        elif not value and action in entry["feedback"]:
            entry["feedback"].remove(action)
        self._log("response", turn=entry["turn"], action=action, value=value)
        self._save()
        return True

    @property
    def status(self):
        if self.erased:
            return "erased"
        if self.closed:
            return "closed"
        if not self.enabled:
            return "stopped"
        if self.offline:
            return "disconnected"
        if self.error:
            return self.error
        if self.restoring or self.completed < self.barrier:
            return "restoring"
        if self.job:
            return self.job.stage
        if self.history and self.history.turns and self.history.turns[-1].pending:
            return "pending"
        if not self.history or self.history.partial or self.holes:
            return "incomplete"
        if self.completed < len(self.history.turns):
            return "queued"
        if self.frames and self.frames[-1]["disposition"] == "unknown":
            return "uncertain"
        return "watching"

    def inspect(self, *, through=None, topic=None, raw=False):
        """Turn-local historical view. Batch summaries only become knowable at the end of their input."""
        total = len(self.history.turns) if self.history else 0
        n = total if through is None else through
        if n < 0 or n > total:
            raise IndexError("该轮不在当前路径")
        rows = [x for x in self.frames if x["knownAt"] <= n]
        filled = max([0] + [x["frame"]["turn"] for x in rows])
        mem = self.memory if n == total else Understanding(x["frame"] for x in rows)
        now = (
            mem.current()
            if filled
            and filled == n
            and (n < total or not (self.error or self.offline or self.restoring))
            else None
        )
        notices = [deepcopy(e) for e in self.outbox if e["turn"] <= n]
        if through is not None:
            # A later interaction or withdrawal must never change a prior reading.
            notices = [
                {k: e[k] for k in ("turn", "note", "refs", "category", "at")}
                for e in notices
            ]
        out = dict(
            status=self.status
            if through is None
            else ("recorded" if now else "unknown"),
            mode=self.mode.value if through is None else None,
            count=n,
            analyzedThrough=filled,
            holes={k: v for k, v in self.holes.items() if k <= n},
            current=now,
            previous=None if now is not None else (mem.current() if filled else None),
            timeline=mem.timeline(
                topic, self.history.prefix(n) if self.history else None
            ),
            attention=mem.span(),
            pending=deepcopy(mem.pending),
            reminders=notices,
            decisions=[
                {k: x[k] for k in ("knownAt", "disposition", "stage", "at")}
                | {"turn": x["frame"]["turn"], "signal": x["frame"]["signal"]}
                | (
                    {"consideration": x["frame"]["consideration"]}
                    if "consideration" in x["frame"]
                    else {}
                )
                for x in rows
            ],
        )
        if raw and self.history:
            from ..timeline import transcript

            out["raw"] = transcript(self.history.prefix(n))
        return deepcopy(out)

    def reminder_detail(self, key, *, include_context=False):
        """On demand only. Never read a changed branch or a different thread."""
        if not self.active or self.erased:
            return None
        self.sync()
        item = self._ticket(key)
        if (
            not item
            or self.offline
            or not self.history
            or item["status"] not in ("simulated", "shown", "submitted", "shadow")
        ):
            return None
        n = item["turn"]
        if (
            n > len(self.history.turns)
            or self.history.prefix(n).version != item["source"]
        ):
            return None
        lines = self.cite(item["refs"], through=n)
        if {r["ref"] for r in lines} != set(item["refs"]):
            return None
        detail = dict(
            note=item["note"],
            why=item["why"],
            lines=lines,
            turn=n,
            closed=bool(item["closed"]),
        )
        if include_context is True:
            # The optional larger context is explicitly requested. Never
            # include a future line, feedback or an item from a different revision.
            from ..timeline import transcript

            detail["context"] = transcript(self.history.prefix(n))
        return detail

    def cite(self, ids, *, through=None):
        if not self.history:
            return []
        h = self.history
        if through is not None:
            if through < 0 or through > len(h.turns):
                raise IndexError("轮次越界")
            h = h.prefix(through)
        from ..timeline import transcript

        keys = set(ids)
        return [r for r in transcript(h) if r["ref"] in keys]

    def explain(self, key, *, through=None):
        if not self.history:
            return None
        h = self.history
        if through is not None:
            if through < 0 or through > len(h.turns):
                raise IndexError("轮次越界")
            mem = Understanding(
                r["frame"] for r in self.frames if r["knownAt"] <= through
            )
            h = h.prefix(through)
        else:
            mem = self.memory
        return mem.explain(key, h)
