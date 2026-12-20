"""Validate changes against the immutable input view, then append independent revisions."""

from __future__ import annotations

import re
from collections import defaultdict
from typing import Optional
from uuid import uuid4

from .schemas import Change, Rejection, Revision, Session, Turn


def _plain(text: str) -> str:
    return re.sub(r"\*\*([^*\n]+)\*\*|`([^`\n]+)`", lambda m: m[1] or m[2], text)


def _span(text: str, part: str, cursor: int) -> int:
    """Avoid accepting the 5 in 15, or a direct negation cut off at a quote boundary."""
    pos = text.find(part, cursor)
    while pos >= 0:
        end = pos + len(part)
        before = text[pos - 1 : pos] if pos else ""
        after = text[end : end + 1]
        partial_number = (part[0].isdigit() and before.isdigit()) or (
            part[-1].isdigit() and after.isdigit()
        )
        if not partial_number and not text.endswith(("不", "不要", "禁止", "不得"), 0, pos):
            return pos
        pos = text.find(part, pos + 1)
    return -1


def quoted(evidence: str, text: str) -> bool:
    """Match ordered spans; never normalize away negations, numbers or qualifiers."""
    q = _plain(evidence.strip())
    text = _plain(text)
    if not q.strip():
        return False
    if _span(text, q, 0) >= 0:
        return True
    parts = re.split(r"……|\.{3}", q)
    if len(parts) < 2:
        return False
    cursor = 0
    for part in parts:
        part = part.strip()
        if len(part) < 4:
            return False
        pos = _span(text, part, cursor)
        if pos < 0:
            return False
        cursor = pos + len(part)
    return True


class Rejected(ValueError):
    pass


def _revision(
    session: Session, turn: Turn, view: dict, change: Change, old: Optional[Revision]
) -> Revision:
    add = change.op == "ADD"
    remove = change.op == "INVALIDATE"
    if add:
        if change.target_id or not change.kind:
            raise Rejected("invalid_add")
        kind = change.kind
    else:
        ref = view["memory"].get(change.target_id)
        if not old or not ref or ref["version"] != old.version:
            raise Rejected("stale_target")
        if change.kind is not None and change.kind != old.kind:
            raise Rejected("kind_mismatch")
        kind = old.kind

    source = turn.turn if change.source_turn is None else change.source_turn
    if turn.status == "decision" and (kind == "stance" or source != turn.turn):
        raise Rejected("invalid_decision_source")
    quote = change.evidence.strip()
    value, basis = change.value.strip(), change.basis.strip()
    if remove and (value or basis):
        raise Rejected("invalidation_with_content")
    if not remove and (not value or (kind == "stance" and not basis)):
        raise Rejected("missing_value_or_basis")
    if kind != "stance" and basis:
        raise Rejected("unexpected_basis")

    if source != turn.turn:
        prev = next((h for h in view["history"] if h["turn"] == source and h.get("audit_failed")), None)
        if not prev or not 0 < source < turn.turn or kind == "stance":
            raise Rejected("ineligible_source")
        original = session.turns[source - 1]
        if original.status != "failed" or original.user != prev["user"]:
            raise Rejected("ineligible_source")
        if old and old.source_turn >= source:
            raise Rejected("superseded_source")
        for r in session.revisions:
            if r.kind != kind:
                continue
            if r.source_turn == source and (r.evidence == quote or (value and r.value == value)):
                raise Rejected("already_recovered")
            if r.source_turn > source and (kind == "goal" or r.value == value):
                raise Rejected("superseded_source")
        user = original.user
    else:
        user = turn.user
    if quoted(quote, user):
        speaker = "user"
    elif kind == "stance" and quoted(quote, view["assistant"]) and quoted(quote, turn.assistant):
        speaker = "assistant"
    else:
        raise Rejected("quote_not_found")

    return Revision(
        id=old.id if old else uuid4().hex[:16],
        version=old.version + 1 if old else 1,
        kind=kind,
        op=change.op,
        value=value,
        basis=basis,
        evidence=quote,
        speaker=speaker,
        source_turn=source,
        written_turn=turn.turn,
        first_turn=old.first_turn if old else source,
    )


def apply_changes(session: Session, turn: Turn, view: dict, changes: list[Change]) -> None:
    """Same-target edits are a unit. A newer explicit change wins over a backfill."""
    active = session.active()
    groups = defaultdict(list)
    for i, d in enumerate(changes):
        old = active.get(d.target_id)
        # Ignore a redundant Judge explanation before comparing same-target edits.
        # Keep the original verdict intact and all evidence checks below.
        if turn.status != "decision" and d.basis and d.op in ("ADD", "UPDATE"):
            kind = old.kind if d.op == "UPDATE" and old else d.kind
            if kind in ("goal", "requirement"):
                d = d.model_copy(update={"basis": ""})
        key = ("target", d.target_id) if d.target_id else ("add", i)
        if (old and old.kind == "goal") or (d.op == "ADD" and d.kind == "goal"):
            key = ("goal", 0)
        groups[key].append((i, d))

    def reject(i, reason):
        turn.rejected.append(Rejection(index=i, reason=reason))

    staged = []
    for group in groups.values():
        eligible = []
        for i, d in group:
            if d.source_turn is not None and not 1 <= d.source_turn <= turn.turn:
                reject(i, "ineligible_source")
            else:
                eligible.append((i, d))
        if not eligible:
            continue
        group = eligible
        latest = max(turn.turn if d.source_turn is None else d.source_turn for _, d in group)
        winners = []
        for i, d in group:
            if (turn.turn if d.source_turn is None else d.source_turn) != latest:
                reject(i, "superseded_source")
            else:
                winners.append((i, d))
        if len(winners) > 1 and any(d != winners[0][1] for _, d in winners):
            for i, _ in winners:
                reject(i, "conflicting_edits")
            continue
        i, d = winners[0]
        old = active.get(d.target_id)
        try:
            r = _revision(session, turn, view, d, old)
        except Rejected as exc:
            reject(i, str(exc))
            continue
        if r.op != "INVALIDATE":
            match = next(
                (
                    x
                    for x in (*active.values(), *staged)
                    if (x.kind, x.value, x.basis) == (r.kind, r.value, r.basis)
                ),
                None,
            )
            if match:
                if old and match.id != old.id:
                    reject(i, "duplicate_target_value")
                continue
            if not old and r.kind == "goal" and any(x.kind == "goal" for x in active.values()):
                reject(i, "goal_exists")
                continue
        staged.append(r)
    session.revisions.extend(staged)
