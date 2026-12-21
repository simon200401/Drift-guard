"""Versioned session snapshots. The queue and audit history share one atomic file."""

from __future__ import annotations

from contextlib import ExitStack
import hashlib
import os
from pathlib import Path
import time
from uuid import uuid4
from typing import Collection, Optional

from ..store import SessionStore, _atomic_write_json
from . import engine, sources
from .prompts import context
from .policy import claim, claimable_turn
from .schemas import Axis, Channel, Change, Session, Turn


def _key(sid: str) -> str:
    if not isinstance(sid, str) or not sid.strip():
        raise ValueError("session_id required")
    # The legacy sanitizer truncates and replaces non-ASCII. Keep identities distinct.
    return hashlib.sha256(sid.encode()).hexdigest()


def summary(state: Session) -> dict:
    return dict(
        session_id=state.session_id,
        schema_version=state.schema_version,
        enabled=state.enabled,
        snapshot=state.snapshot,
        turns=len(state.turns),
        memory=sources.project(state, full=True) if sources.enabled() else {
            k: r.model_dump() for k, r in state.active().items()
        },
    )


class Store:
    def __init__(self, home: Optional[Path] = None):
        root = home or Path(os.getenv("DRIFT_GUARD_HOME", str(Path.home() / ".drift-guard")))
        self.files = SessionStore(root / "v2" / "sessions")

    def lock(self, sid: str):
        return self.files.lock(_key(sid))

    def read(self, sid: str) -> Session:
        path = self.files.path_for(_key(sid))
        state = Session.model_validate_json(path.read_bytes())
        if state.session_id != sid:
            raise ValueError("Session identity mismatch")
        return state

    def _save(self, state: Session, *, receipt_only: bool = False) -> None:
        # Claiming a suggestion never changes what the Judge or user decided.
        if not receipt_only:
            state.sequence += 1
        _atomic_write_json(self.files.path_for(_key(state.session_id)), state.model_dump())

    def start(self, sid: str, *, reset=False) -> dict:
        with self.lock(sid):
            if self.files.exists(_key(sid)) and not reset:
                state = self.read(sid)
                if not state.enabled:
                    state.enabled = True
                    self._save(state)
                return summary(state)
            state = Session(schema_version=2, session_id=sid)
            self._save(state)
            return summary(state)

    def close(self, sid: str, snapshot: str) -> dict:
        with self.lock(sid):
            state = self.read(sid)
            if state.snapshot != snapshot:
                return {"status": "stale"}
            if state.enabled:
                state.enabled = False
                state.generation = uuid4().hex
                for turn in state.turns:
                    if turn.status in ("pending", "running"):
                        turn.status, turn.finished = "stale", time.time()
                    elif turn.status == "current":
                        turn.status = "historical"
                self._save(state)
            return summary(state)

    def sessions(self) -> list[dict]:
        items = []
        for path in self.files.sessions_dir.glob("*.json"):
            if path.name.startswith("."):
                continue
            try:
                state = Session.model_validate_json(path.read_bytes())
            except (ValueError, OSError):
                continue
            if _key(state.session_id) == path.stem:
                items.append(dict(session_id=state.session_id, turns=len(state.turns)))
        return items

    def apply(self, sid: str, snapshot: str, user: str, assistant: str, verdict: dict) -> dict:
        with self.lock(sid):
            state = self.read(sid)
            if not state.enabled or state.snapshot != snapshot:
                return {"status": "stale"}
            turn = engine.submit(state, user, assistant, verdict)
            self._save(state)
            return self.result(state, turn)

    def decide(self, sid: str, snapshot: str, user: str, changes: list[Change]) -> dict:
        with self.lock(sid):
            state = self.read(sid)
            if not state.enabled or state.snapshot != snapshot:
                return {"status": "stale"}
            turn = engine.decide(state, user, changes)
            self._save(state)
            return self.result(state, turn)

    @staticmethod
    def result(state: Session, turn: Turn) -> dict:
        # A synchronous caller can resume after another turn has already finished.
        superseded = turn.status == "current" and turn.turn != len(state.turns)
        return dict(
            **summary(state),
            turn=turn.turn,
            status="historical" if superseded else turn.status,
            error=turn.error,
            level=None if superseded else turn.level,
            verdict=turn.verdict.model_dump() if turn.verdict else None,
            rejected=[r.model_dump() for r in turn.rejected],
        )

    def consume(
        self,
        sid: str,
        *,
        channel: Channel,
        snapshot: Optional[str] = None,
        resolved: Collection[Axis] = (),
    ) -> dict:
        """One atomic delivery path shared by MCP and PreInvocation."""
        if (channel == "mcp" or resolved) and not snapshot:
            raise ValueError("Consumption requires the observed snapshot")
        if not self.files.exists(_key(sid)):
            raise FileNotFoundError("No v2 session")
        with self.lock(sid):
            state = self.read(sid)
            if not state.enabled or (snapshot is not None and state.snapshot != snapshot):
                return {"status": "stale", "intervention": None}
            plan = self._claim_locked(state, channel, resolved)
            return dict(snapshot=state.snapshot, intervention=plan.model_dump() if plan else None)

    def _claim_locked(self, state, channel, resolved=()):
        plan = claim(state, channel, resolved)
        if plan is not None:
            self._save(state, receipt_only=True)
        return plan if plan and plan.level != "L0" else None

    def _has_worker(self, sid, generation):
        try:
            with self.worker_lock(sid, generation):
                return False
        except BlockingIOError:
            return True

    def before_reply(self, sid: str, deadline: float, *, clock=time.monotonic, sleep=time.sleep):
        """Wait once per completed host turn. Waiting never owns the state or worker lock."""
        key = _key(sid)
        path = self.files.path_for(key)
        if not path.is_file():
            return None
        target = None
        retries = 3
        while True:
            with ExitStack() as locks:
                try:
                    locks.enter_context(self.files.lock(key, blocking=False))
                except BlockingIOError:
                    # An atomic replace can be visible before the publisher unlocks.
                    # At entry only pin a published suggestion, never a pending job.
                    # Delivery still requires a fresh read under the lock below.
                    if not retries or deadline <= clock():
                        return None
                    if target is None:
                        published = self.read(sid)
                        ready = claimable_turn(published)
                        if not published.enabled or ready is None or ready.step is None:
                            return None
                        target = [published.generation, ready.turn]
                    remaining = deadline - clock()
                    if remaining <= 0:
                        return None
                    retries -= 1
                    sleep(min(0.01, remaining))
                    continue
                state = self.read(sid)
                if not state.enabled or not state.turns:
                    return None
                job = state.turns[-1]
                identity = [state.generation, job.turn]
                if target is not None and target != identity:
                    return None  # Replaced during wait. Never claim another job's advice.
                if job.status not in ("pending", "running"):
                    return self._claim_locked(state, "hook")
                if job.step is None or clock() >= deadline:
                    return None
                if target is None:
                    # All tool callbacks before the next Stop share this audit identity.
                    marker = self.files.read_hook_state(key)
                    if marker.get("waited") == identity or not self._has_worker(sid, state.generation):
                        return None
                    target = identity
                    self.files.write_hook_state(key, dict(marker, waited=target))
                observed = path.stat()
            # Only reload the snapshot after an atomic replace. Poll worker liveness
            # as well, so a crashed process cannot consume the entire wait budget.
            while True:
                remaining = deadline - clock()
                if remaining <= 0:
                    return None
                sleep(min(0.1, remaining))
                if path.stat() != observed:
                    break
                if not self._has_worker(sid, target[0]):
                    if path.stat() == observed:
                        return None
                    break

    def enqueue(
        self,
        sid: str,
        user: str,
        assistant: str,
        *,
        step: Optional[int] = None,
        generation: Optional[str] = None,
        snapshot: Optional[str] = None,
    ) -> Optional[tuple[str, int]]:
        with self.lock(sid):
            state = self.read(sid)
            if not state.enabled or (snapshot is not None and state.snapshot != snapshot):
                return None
            if generation is not None and generation != state.generation:
                return None
            if step is not None and any(t.step is not None and t.step >= step for t in state.turns):
                return None
            turn = engine.new_turn(state, user, assistant, step)
            self._save(state)
            return state.generation, turn.turn

    def worker_lock(self, sid: str, generation: str):
        return self.files.lock(_key(sid + ":" + generation), worker=True)

    def drain(self, sid: str, generation: str, client, *, idle=None, inherited=None) -> None:
        """Serialize inference without holding the user-decision lock. Call after enqueue."""
        with ExitStack() as worker:
            with self.lock(sid):
                try:
                    if inherited is not None:
                        worker.enter_context(inherited)
                    else:
                        worker.enter_context(self.worker_lock(sid, generation))
                except BlockingIOError:
                    return
                state = self.read(sid)
                if not state.enabled or state.generation != generation:
                    return
            if idle:
                client.prewarm()
                idle.reset()
            replenish = recover = False
            while True:
                with self.lock(sid):
                    state = self.read(sid)
                    if not state.enabled or state.generation != generation:
                        return
                    job = next(
                        (t for t in state.turns if t.status in ("pending", "running")),
                        None,
                    )
                    if job is None:
                        if not idle or idle.expired():
                            worker.close()  # Atomic handoff with enqueue.
                            return
                        path = self.files.path_for(_key(sid))
                        observed = path.stat()
                    elif job.status == "running":
                        # A previous worker died after claiming; transmission is uncertain.
                        engine.fail(job, "interrupted", RuntimeError())
                        self._save(state)
                        continue
                    else:
                        job.status = "running"
                        job.started = time.time()
                        self._save(state)
                if job is None:
                    if replenish:
                        client.prepare_next(recover=recover)
                        replenish = recover = False
                    idle.wait(path, observed)
                    continue
                stage = "context"
                failure = None
                try:
                    view = context(state, job)
                    stage = "judge"
                    verdict, model_used = engine.judge(client, view)
                except Exception as exc:
                    failure = exc
                    detail = getattr(client, "stage", None)
                    if stage == "judge" and isinstance(detail, str):
                        stage = detail
                if idle:
                    idle.reset()
                    replenish = True
                    # Only warm a new connection after a failed prompt, never
                    # after exhausting the pre-send initialization attempts.
                    recover = failure is not None and stage == "acp_prompt"
                with self.lock(sid):
                    latest = self.read(sid)
                    if latest.generation != generation:
                        worker.close()
                        return
                    current = latest.turns[job.turn - 1]
                    if current.status != "running":
                        continue
                    if failure is not None:
                        engine.fail(current, stage, failure)
                    else:
                        current.model_used = model_used
                        engine.finish(latest, current, view, verdict)
                    self._save(latest)
