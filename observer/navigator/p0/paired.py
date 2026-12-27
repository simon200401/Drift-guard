"""Opt-in, selected-thread implementation of the targeted transition check.

The caller supplies all readers. This library neither enrolls a provider nor
sends anything on import. Both readers see only their source-bound question.
No question, feedback or response from one reader passes to the other.
"""

from __future__ import annotations
from concurrent.futures import ThreadPoolExecutor
from copy import deepcopy
from threading import Event
from ..record import SelectedThread
from ..rpc import thread_id
from .api import Navigator, BoundTransport
from .continuity import PartialHistory
from .models import Unavailable
from .numbered import view
from .transition import TransitionLane, current, anticipate, trigger
from .turnover import Ordered, HandoffScheduler


def prepare(rows, previous, policy):
    if policy == "never" or not anticipate(rows, previous):
        return False
    if policy == "eligible":
        return True
    if policy != "until_draft":
        raise ValueError("预读策略不受支持")
    # If the provisional suggestion became the first concrete example,
    # stop treating that proposal as a reason to pay for every later read.
    root = rows[-1]["anchor"]
    for r in reversed(rows):
        if r.get("anchor") != root:
            continue
        if r["action"] == "watch" and r["kind"] == "first" and r["result"] == "watch":
            return True
        if r["action"] == "quiet" and r["kind"] == "first" and r["result"] == "plain":
            return False
    return False


def _call(fn, item, stopped):
    if stopped():
        raise Unavailable("读取已取消")
    run = getattr(fn, "guarded", None)
    query = deepcopy(item)
    return run(query, stopped) if run else fn(query)


class PairedReader:
    def __init__(self, first, confirm, *, policy="never"):
        if not callable(first) or not callable(confirm):
            raise TypeError("请提供两种可验证的读取")
        if policy not in ("never", "eligible", "until_draft"):
            raise ValueError("预读策略不受支持")
        self.first, self.confirm, self.policy = first, confirm, policy
        self.owner = None
        self.closed = Event()
        self.pool = ThreadPoolExecutor(
            max_workers=1, thread_name_prefix="dg-local-check"
        )

    def attach(self, owner):
        if (
            self.owner
            or owner.provider is not self
            or not isinstance(owner.engine, TransitionLane)
        ):
            raise ValueError("读取只能绑定一次")
        self.owner = owner
        return self

    def _state(self, q):
        owner = self.owner
        if owner is None or self.closed.is_set():
            raise Unavailable("未启用")
        with owner.lock:
            engine = owner.engine
            job = engine.job
            if (
                not engine.active
                or owner.finished
                or engine.offline
                or engine.history is None
                or not job
            ):
                raise Unavailable("当前观察失效")
            if (
                job.digest != q.digest
                or engine.generation != job.revision
                or job.prefix != engine.history.version
            ):
                raise Unavailable("当前会话已更新")
            # The controller receives status and references, never the user's
            # optional feedback or texts from other conversations.
            previous = [
                {k: d[k] for k in ("anchor", "turn", "status", "category")}
                for d in engine.outbox
            ]
            rows = [
                {
                    k: d[k]
                    for k in (
                        "anchor",
                        "turn",
                        "kind",
                        "result",
                        "action",
                        "review",
                        "refs",
                    )
                }
                for d in engine.readings
            ]
            return job.key, previous, rows

    def guarded(self, q, cancelled):
        key, previous, rows = self._state(q)
        early = prepare(rows, previous, self.policy)

        def stop():
            return self.closed.is_set() or cancelled()

        revoke = Event()

        def check_stop():
            return revoke.is_set() or stop()

        ahead = None
        if early:
            ahead = self.pool.submit(_call, self.confirm, view(q), check_stop)
        try:
            first = dict(_call(self.first, q, stop))
            first.pop("follow", None)
            if stop():
                raise Unavailable("已停止")
            # An already-completed silent reading can safely hand off strictly
            # as silent historical evidence on a simple append. No new request
            # may start once it is no longer the active job.
            d = current(q, first, previous, rows)
            required = trigger(d, rows)
            if not required:
                return first
            latest, _, _ = self._state(q)
            if latest != key or stop():
                raise Unavailable("当前观察失效")
            check = (
                ahead.result() if ahead else _call(self.confirm, view(q), check_stop)
            )
            if stop():
                raise Unavailable("已停止")
            return dict(first, follow=check)
        finally:
            revoke.set()
            if ahead is not None:
                ahead.cancel()

    def __call__(self, q):
        return self.guarded(q, lambda: False)

    def close(self, wait=True):
        self.closed.set()
        self.pool.shutdown(wait=wait, cancel_futures=True)


class PairedScheduler(HandoffScheduler):
    """For tests and integrations needing only the latest selected evidence."""

    def __init__(
        self, source, first, confirm, *, policy="never", sink=None, mode="shadow"
    ):
        reader = PairedReader(first, confirm, policy=policy)
        super().__init__(
            TransitionLane(source, mode=mode), reader, sink=sink, parallel=False
        )
        reader.attach(self)

    def close(self, wait=True):
        super().close(wait=wait)
        self.provider.close(wait=wait)


class PairedService(Ordered):
    live_engine = TransitionLane

    def __init__(self, history, provider, first, confirm, *, policy="never", sink=None):
        reader = PairedReader(first, confirm, policy=policy)
        super().__init__(history, provider, reader, sink=sink, parallel=False)
        reader.attach(self.instant)

    def close(self, wait=True):
        super().close(wait=wait)
        self.instant.provider.close(wait=wait)


class PairedNavigator(Navigator):
    """In-memory bridge. An explicit receiver and a separate user action
    are still required before any delivery. The history lane stays silent.
    """

    def __init__(
        self,
        rpc,
        selected,
        history_reader,
        *,
        first,
        confirm,
        policy="never",
        sink=None,
    ):
        self.thread = thread_id(selected)
        self._transport = BoundTransport(rpc, self.thread)
        self._sink = sink
        self.folder = None
        self._engine = PartialHistory(SelectedThread(self._transport, self.thread))
        self._service = PairedService(
            self._engine, history_reader, first, confirm, policy=policy, sink=sink
        )
