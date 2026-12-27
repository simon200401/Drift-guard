"""Nonblocking sidecar loop. Host collection never waits for model calls.

A single owner executes every state transition, including user controls. Early
reviews may run independently on a complete prefix; they cannot commit until
the light reading, scope and request dependencies have been checked.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
import threading
import time

from ..analysis import AnalysisError, references
from ..rpc import HostError
from .context import packet, sensitive
from .engine import Job
from .policy import flags
from .models import Provider


class Scheduler:
    def __init__(self, engine, provider: Provider, *, sink=None, parallel=True):
        self.engine = engine
        self.provider = provider
        self.sink = sink
        self.parallel = parallel
        self.pool = ThreadPoolExecutor(
            2 if parallel else 1, thread_name_prefix="dg-reading"
        )
        self.lock = threading.RLock()
        self.task = None
        self.early = None
        self.priority = None
        self.last_priority = None
        self.finished = False
        self.wake = threading.Event()
        self.thread = None
        self.failure = None
        self.metrics = []
        self._abort = {}

    def _submit(self, request):
        copy = deepcopy(request)
        start = time.monotonic()
        revoke = threading.Event()
        guarded = getattr(self.provider, "guarded", None)
        if guarded is None:
            future = self.pool.submit(self.provider, copy)
        else:
            future = self.pool.submit(guarded, copy, revoke.is_set)
        self._abort[future] = revoke

        def signal(f):
            self._abort.pop(f, None)
            self.wake.set()

        future.add_done_callback(signal)
        return (future, start)

    def _cancel(self, f):
        token = self._abort.get(f)
        if token:
            token.set()
        return f.cancel()

    def _drop_early(self, reason):
        if self.early:
            _, _, _, future, start = self.early
            canceled = self._cancel(future)
            self.metrics.append(
                dict(
                    operation="unused_review",
                    reason=reason,
                    canceled=canceled,
                    wall=time.monotonic() - start,
                )
            )
            self.early = None

    def _prefetch(self, job):
        e = self.engine
        if (
            not self.parallel
            or job.stage != "light"
            or len(job.request.targets) != 1
            or e.holes
        ):
            return
        n = job.request.targets[0]
        if n <= e.barrier or n != len(e.history.turns) or e.history.partial:
            return
        if len(job.request.body["messages"]) != len(references(e.history)):
            return
        cues = flags(
            e.history, dict(turn=n, signal={"action": "quiet"}, events=[]), e.memory
        )
        reasons = set(cues) & {
            "multiple_questions",
            "short_answer_then_commitment",
            "agenda_displaced",
            "new_gate",
            "scope_widened",
        }
        if not reasons:
            return
        try:
            review = packet(
                e.history,
                e.memory,
                n,
                n,
                level="deep",
                limit=e.context_limit,
                independent=True,
            )
        except AnalysisError:
            return
        future, start = self._submit(review)
        self.early = job.revision, job.prefix, review.digest, future, start
        self.metrics.append(
            dict(
                operation="early_review",
                turn=n,
                reasons=sorted(reasons),
                key=review.digest,
            )
        )

    def _schedule(self, job):
        if self.early and self.early[:3] == (job.revision, job.prefix, job.digest):
            *_, future, start = self.early
            self.early = None
            self.metrics.append(dict(operation="joined", key=job.digest))
        else:
            self._drop_early("dependencies")
            future, start = self._submit(job.request)
            self._prefetch(job)
        self.task = job, future, start

    def _discard(self):
        if self.priority:
            self._cancel(self.priority[1])
            self.priority = None
        if self.task:
            _, f, _ = self.task
            self._cancel(f)
            self.task = None
        self._drop_early("invalidated")

    def _check_latest(self):
        """Use a spare lane for a material, fully visible turn behind a slow job."""
        e = self.engine
        if (
            not self.parallel
            or not e.job
            or e.error
            or e.offline
            or self.early
            or not e.history
        ):
            return
        h = e.history
        n = len(h.turns)
        if self.priority:
            job, future, _ = self.priority
            if (
                job.revision != e.generation
                or job.prefix != h.version
                or job.dependency != e.completed
            ):
                self._cancel(future)
                self.priority = None
                self.metrics.append(
                    dict(operation="priority_stale", turn=job.request.targets[-1])
                )
            elif future.done():
                self.priority = None
                try:
                    result = future.result()
                except Exception:
                    result = {}
                verdict = e.priority_result(job, result)
                self.metrics.append(
                    dict(
                        operation="priority_finished",
                        turn=job.request.targets[-1],
                        decision=verdict,
                    )
                )
                if self.sink and verdict == "ready":
                    e.dispatch(self.sink)
                return
            else:
                return
        if (
            n <= e.job.request.targets[-1]
            or n <= e.barrier
            or h.partial
            or e.holes
            or not all(t.eligible for t in h.turns)
            or self.last_priority == h.version
            or any(sensitive(t) for t in h.turns[e.completed : n - 1])
        ):
            return
        cues = flags(h, dict(turn=n, signal={"action": "quiet"}, events=[]), e.memory)
        if not set(cues) & {
            "short_answer_then_commitment",
            "agenda_displaced",
            "new_gate",
            "scope_widened",
        }:
            return
        self.last_priority = h.version
        try:
            p = packet(
                h,
                e.memory,
                n,
                n,
                level="deep",
                force=tuple(references(h)),
                limit=e.context_limit,
                independent=True,
            )
        except AnalysisError:
            self.metrics.append(dict(operation="incomplete_priority", turn=n))
            return
        job = Job(
            p,
            p.digest,
            h.version,
            e.completed,
            "priority",
            e.clock(),
            e.mode.value == "shadow",
            e.generation,
        )
        future, start = self._submit(p)
        self.priority = job, future, start
        self.metrics.append(dict(operation="priority_started", turn=n))

    def tick(self):
        """One poll and at most one completion. No provider waits on this thread."""
        with self.lock:
            e = self.engine
            if self.finished or not e.active:
                self._discard()
                return
            e.sync()
            if self.task and not self.task[1].done():
                self._check_latest()
            if self.task:
                job, future, start = self.task
                if not e.job or e.job.key != job.key:
                    self._discard()
                elif future.done():
                    self.task = None
                    try:
                        response = future.result()
                    except Exception as exc:
                        outcome = e.fail(job, exc)
                    else:
                        outcome = e.finish(job, response)
                    self.metrics.append(
                        dict(
                            operation="completed",
                            stage=job.stage,
                            turn=job.request.targets[-1],
                            wall=time.monotonic() - start,
                            outcome=outcome,
                        )
                    )
            if self.task is None:
                if self.priority:
                    self._cancel(self.priority[1])
                    self.priority = None
                if self.sink:
                    e.dispatch(self.sink)
                job = e.next_job()
                if job:
                    self._schedule(job)
                else:
                    self._drop_early("not_needed")

    def idle(self):
        with self.lock:
            return (
                not self.task
                and not self.early
                and not self.engine.job
                and not self.engine.again
            )

    def wait_while_busy(self, timeout=180):
        """Drain work known now. An idle service never requests another opinion."""
        limit = time.monotonic() + timeout
        while True:
            self.wake.clear()
            self.tick()
            if self.idle():
                return self.engine.status
            if time.monotonic() >= limit:
                raise TimeoutError("仍有分析未结束")
            self.wake.wait(min(0.1, max(0, limit - time.monotonic())))

    def start(self, poll_seconds=0.35):
        with self.lock:
            if self.finished or self.thread:
                raise RuntimeError("观察循环不可重复启动")

            def loop():
                try:
                    while not self.finished:
                        self.wake.clear()
                        self.tick()
                        if not self.finished:
                            self.wake.wait(
                                max(0.02, poll_seconds) if self.engine.active else None
                            )
                except Exception as exc:
                    self.failure = type(exc).__name__

            self.thread = threading.Thread(target=loop, name="dg-source", daemon=True)
            self.thread.start()

    def control(self, operation, *args, **kwargs):
        controls = {
            "inspect",
            "reminder_detail",
            "explain",
            "cite",
            "acknowledge",
            "stop",
            "resume",
            "retry",
            "set_mode",
            "erase",
            "replace_reader",
        }
        if operation not in controls:
            raise HostError("未知观察操作")
        with self.lock:
            if self.finished:
                raise HostError("观察服务已关闭")
            try:
                return getattr(self.engine, operation)(*args, **kwargs)
            finally:
                if not self.engine.active or self.engine.job is None:
                    self._discard()
                if operation == "erase":
                    self.metrics.clear()
                    self.last_priority = None
                if operation not in ("inspect", "explain", "cite", "reminder_detail"):
                    self.wake.set()

    def close(self, wait=True):
        with self.lock:
            if self.finished:
                return
            self.finished = True
            self._discard()
            self.engine.close()
            self.wake.set()
        if self.thread:
            self.thread.join(timeout=5)
        self.pool.shutdown(wait=wait, cancel_futures=True)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.close()
