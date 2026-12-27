"""Guarded edits over the existing ledger, using content references for legacy records."""
from __future__ import annotations

import hashlib
import json
import re

from .schemas import ExternalLedger, MemoryDelta, RealtimeVerdict, StanceItem

LISTS = {"constraint": "constraints", "secondary": "secondary", "non_goal": "non_goals"}


def ref(item: dict) -> str:
    return hashlib.sha256(json.dumps(item, sort_keys=True).encode()).hexdigest()[:16]


def entries(ledger: ExternalLedger) -> dict:
    rows = [dict(kind=k, value=v) for k, attr in LISTS.items() for v in getattr(ledger.goal, attr)]
    rows.extend(dict(kind="decision", topic=k, value=v) for k, v in ledger.decisions.items())
    rows.extend(dict(kind="stance", topic=s.topic, value=s.position, basis=s.basis,
                     first_turn=s.first_turn, user_decision=s.user_decision)
                for s in ledger.stances if s.status != "updated_with_evidence")
    return {ref(row): row for row in rows}


def _quoted(quote: str, text: str) -> bool:
    """Accept a literal span or ordered, verbatim spans from ONE speaker."""
    if not quote:
        return False
    if quote in text:
        return True
    # Only unwrap paired emphasis and inline code. Preserve numbers and negation.
    text = re.sub(r"\*\*([^*\n]+)\*\*|`([^`\n]+)`", lambda m: m[1] or m[2], text)
    spans = re.split(r"……|\.{3}", quote)
    cursor = 0
    for span in spans:
        span = span.strip()
        if not span or (len(spans) > 1 and len(span) < 4):
            return False
        pos = text.find(span, cursor)
        if pos < 0:
            return False
        cursor = pos + len(span)
    return True


def _groups(updates: list[MemoryDelta], view: dict):
    """Connect same-target edits transitively, including list replacements."""
    groups = []
    for index, d in enumerate(updates):
        target = d.target_id.strip()
        old = view.get(target, {})
        keys = set()
        if target:
            keys.add(("id", target))
        if d.kind in LISTS:
            for val in (old.get("value"), d.value.strip()):
                if val:
                    keys.add((d.kind, val))
        elif d.kind == "goal_draft":
            keys.add(("goal_draft", ""))
        else:
            keys.add((d.kind, d.topic.strip()))
        batch = [(index, d)]
        for other, items in groups[:]:
            if keys & other:
                groups.remove((other, items))
                keys.update(other)
                batch.extend(items)
        groups.append((keys, batch))
    for _, batch in groups:
        yield [d for _, d in sorted(batch)]


def apply_changes(ledger: ExternalLedger, wire: RealtimeVerdict, turn: int,
                  user: str, assistant: str, *, rejected=None) -> tuple[ExternalLedger, list]:
    """Commit independent groups separately, resolving IDs against the original view."""
    view = entries(ledger)
    log = []
    updates = [d for d in wire.updates if d.kind != "risk_change"]
    for group in _groups(updates, view):
        try:
            ledger, changes = _stage(ledger, view, group, wire, turn, user, assistant)
        except _Rejected as exc:
            if rejected is not None:
                rejected.extend(dict(turn=turn, kind=d.kind, op=d.op, target_id=d.target_id,
                                     reason=str(exc)) for d in group)
            continue
        log.extend(changes)
    return ledger, log


class _Rejected(Exception):
    pass


def _stage(ledger, view, group, wire, turn, user, assistant):
    staged = ledger.model_copy(deep=True)
    log = []
    touched = set()
    for d in group:
        kind, topic, value, basis = d.kind, d.topic.strip(), d.value.strip(), d.basis.strip()
        target, quote = d.target_id.strip(), d.evidence.strip()
        if kind == "risk_change" or (kind == "stance" and wire.stance_issue):
            continue
        if kind == "goal_draft" and ledger.goal.status == "locked":
            continue
        remove = d.op == "INVALIDATE"
        if not value and not remove:
            raise _Rejected("empty_value")
        old = view.get(target)
        if d.op == "ADD":
            if target:
                raise _Rejected("unexpected_target")
        else:
            if not old or old["kind"] != kind or not quote:
                raise _Rejected("invalid_target_or_missing_quote")
            if old.get("topic") and old["topic"] != topic:
                raise _Rejected("topic_mismatch")
            if not _quoted(quote, user) and not (kind == "stance" and _quoted(quote, assistant)):
                raise _Rejected("quote_not_found")
        key = (kind, topic if kind in ("stance", "decision") else target or value)
        if key in touched:
            raise _Rejected("conflicting_edits")
        touched.add(key)
        if kind == "goal_draft":
            if staged.goal.core_purpose == value:
                continue
            staged.goal.core_purpose = value
        elif kind in LISTS:
            items = getattr(staged.goal, LISTS[kind])
            if old:
                if not remove and old["value"] == value:
                    continue
                items.remove(old["value"])
            if not remove and value not in items:
                items.append(value)
            elif not remove and not old:
                continue
        elif kind == "decision":
            if not topic:
                raise _Rejected("missing_topic")
            if not remove and staged.decisions.get(topic) == value:
                continue
            if not old and topic in staged.decisions:
                raise _Rejected("decision_exists")
            if remove:
                staged.decisions.pop(topic)
            else:
                staged.decisions[topic] = value
        elif kind == "stance":
            if not topic or (not remove and not basis):
                raise _Rejected("missing_topic_or_basis")
            existing = next((s for s in staged.stances if s.topic == topic
                             and s.status != "updated_with_evidence"), None)
            if existing and not remove and (existing.position, existing.basis) == (value, basis):
                continue
            if bool(existing) != bool(old):
                raise _Rejected("stance_target_mismatch")
            if existing:
                staged.stances.remove(existing)
            if not remove:
                update = existing and d.op == "UPDATE"
                staged.stances.append(StanceItem(
                    id=existing.id if update else ref(dict(topic=topic, turn=turn)),
                    topic=topic, position=value, basis=basis,
                    first_turn=existing.first_turn if update else turn,
                    user_decision=existing.user_decision if existing else ""))
        log.append(dict(turn=turn, op=d.op, before=old, kind=kind, topic=topic,
                        value="" if remove else value, basis=basis, evidence=quote))
    return (staged, log) if log else (ledger, [])
