"""Per-conversation Antigravity queue. State transactions never wait on inference."""

from __future__ import annotations

import time
from contextlib import ExitStack
from typing import Callable

from core.schemas import Intervention
from core.store import SessionStore


def enqueue(store: SessionStore, sid: str, state: dict, step: int, user: str, assistant: str,
            launch: Callable[[], None]) -> None:
    """Called inside the short session lock. Host steps need not be consecutive."""
    queue = state.setdefault("pending", [])
    if (step <= state.get("claimed_step", -1)
            or step <= state.get("last_audited_step_idx", -1)
            or any(x["step"] == step for x in queue)):
        return
    eng = store.load(sid, strict=True)
    job = dict(step=step, generation=eng.generation, version=eng.decision_version,
               user=user, assistant=assistant, queued=time.time())
    queue.append(job)
    queue.sort(key=lambda item: item["step"])
    state.update(latest_step=max(step, state.get("latest_step", -1)), last_stop_nudged_step_idx=step)
    store.write_hook_state(sid, state)
    try:
        launch()
    except OSError as exc:
        queue.remove(job)
        state["last_failure"] = {"step": step, "error": type(exc).__name__}
        state.pop("last_stop_nudged_step_idx", None)
        store.write_hook_state(sid, state)


def drain(store: SessionStore, sid: str) -> None:
    """One drainer per session. Release ownership under the state lock to avoid lost wakeups."""
    with ExitStack() as worker:
        with store.lock(sid):
            try:
                worker.enter_context(store.lock(sid, worker=True))
            except BlockingIOError:
                return
        while True:
            with store.lock(sid):
                state = store.read_hook_state(sid)
                queue = state.get("pending", [])
                if not queue:
                    worker.close()
                    return
                job = queue[0]
                eng = store.load(sid, strict=True)
                step = job["step"]
                state["claimed_step"] = step
                store.write_hook_state(sid, state)
                version = job["version"]
                start = time.time()
                offset = len(eng.history)
                before = (eng.last_question, eng.drift_notified, eng.last_correction)
            result = None
            error = ""
            if (job["generation"] == eng.generation and version == eng.decision_version
                    and not (eng.history and eng.history[-1].get("source_step") == step)):
                try:
                    result = eng.audit_turn(offset + 1, job["user"], job["assistant"])
                except Exception as exc:
                    error = type(exc).__name__
            with store.lock(sid):
                state = store.read_hook_state(sid)
                queue = state.get("pending", [])
                if not queue or queue[0] != job:
                    continue  # The session was restarted.
                latest = store.load(sid, strict=True)
                queue.pop(0)
                status = "stale"
                if error:
                    status = "failed"
                    state["last_failure"] = {"step": step, "error": error}
                elif (result is not None and latest.generation == job["generation"]
                      and latest.decision_version == version and len(latest.history) == offset):
                    status = "historical" if state["latest_step"] != step else "current"
                    eng.pending_anchor_prompt = latest.pending_anchor_prompt
                    eng.history[-1]["source_step"] = step
                    if status == "historical":
                        # A historical suggestion was never shown. Do not consume its reminder budget.
                        eng.intervention = Intervention()
                        eng.last_question, eng.drift_notified, eng.last_correction = before
                        if result.judge.turn_type == "core_progress":
                            eng.drift_notified = False
                            if not result.judge.goal_conflict:
                                eng.last_question = ()
                    store.save(sid, eng)
                    state["last_audited_step_idx"] = step
                if (latest.generation == job["generation"] and len(latest.history) == offset
                        and (error or latest.decision_version != version)):
                    # Preserve the actual conversation, never the superseded assessment.
                    latest.intervention = Intervention()
                    latest.history.append(dict(turn=offset+1, source_step=step, user=job["user"],
                                               assistant=job["assistant"], turn_type="meta"))
                    store.save(sid, latest)
                event = dict(step=step, status=status, version=version, queued=job["queued"],
                             started=start, finished=time.time(), lag=len(queue))
                if result is not None:
                    event.update(level=result.intervention.level, turn_type=result.judge.turn_type,
                                 stance=result.stance_resolution.outcome, latency_ms=result.latency_ms)
                state["audits"] = (state.get("audits", []) + [event])[-64:]
                store.write_hook_state(sid, state)
