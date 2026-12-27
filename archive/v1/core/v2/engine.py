"""Three-field audit execution; transport never owns or mutates the ledger."""

from __future__ import annotations

import time
from typing import Optional

from .memory import apply_changes
from .policy import select
from .prompts import audit_system, context, encode
from .schemas import Change, Session, Turn, Verdict


def judge(client, view: dict) -> tuple[Verdict, str]:
    result = client.generate_structured(
        messages=[{"role": "user", "content": encode(view)}], system_prompt=audit_system(), schema_cls=Verdict
    )
    return Verdict.model_validate(result.parsed), getattr(result, "model_used", "")


def fail(turn: Turn, stage: str, error: Exception) -> None:
    turn.status = "failed"
    turn.error = f"{stage}:{type(error).__name__}"
    turn.finished = time.time()


def finish(session: Session, turn: Turn, view: dict, verdict: Verdict) -> None:
    apply_changes(session, turn, view, verdict.updates)
    turn.verdict = verdict
    turn.status = "historical" if len(session.turns) > turn.turn else "current"
    if turn.status == "current":
        turn.level = select(verdict).level
    turn.finished = time.time()


def submit(session: Session, user: str, assistant: str, raw: dict) -> Turn:
    """Apply a current, precomputed verdict. Invalid wire format fails the whole audit."""
    if any(t.status in ("pending", "running") for t in session.turns):
        raise ValueError("An earlier audit is outstanding")
    turn = new_turn(session, user, assistant)
    turn.started = time.time()
    try:
        view = context(session, turn)
        verdict = Verdict.model_validate(raw)
    except ValueError as exc:
        fail(turn, "validation", exc)
    else:
        finish(session, turn, view, verdict)
    return turn


def new_turn(session: Session, user: str, assistant: str, step: Optional[int] = None) -> Turn:
    if not user.strip() or not assistant.strip():
        raise ValueError("A completed user/assistant turn is required")
    turn = Turn(turn=len(session.turns) + 1, user=user, assistant=assistant, step=step, queued=time.time())
    session.turns.append(turn)
    return turn


def decide(session: Session, user: str, changes: list[Change]) -> Turn:
    """An explicit user action overrides in-flight work; it is not a Judge verdict."""
    if not user.strip() or not changes:
        raise ValueError("Explicit user message and changes required")
    now = time.time()
    turn = Turn(
        turn=len(session.turns) + 1,
        user=user,
        assistant="",
        queued=now,
        status="decision",
        started=now,
        finished=now,
    )
    active = session.active()
    before = len(session.revisions)
    view = {"memory": {k: {"version": r.version} for k, r in active.items()}, "history": []}
    apply_changes(session, turn, view, changes)
    if len(session.revisions) > before:
        for pending in session.turns:
            if pending.status in ("pending", "running"):
                pending.status = "stale"
                pending.finished = now
    session.turns.append(turn)
    return turn
