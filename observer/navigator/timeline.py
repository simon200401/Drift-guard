"""Read models for one accepted revision. No future text, inferred motives or UI input."""

from __future__ import annotations

import re
from .analysis import references, validate
from .observer import public_text


def transcript(history):
    """The only text returned to the inspector comes directly from visible messages."""
    if history is None:
        return []
    return [
        dict(ref=ref, role=m.role, text=m.text, turn=turn_of(ref), phase=m.phase)
        for ref, m in references(history).items()
    ]


def turn_of(ref):
    return int(re.match(r"\d+", ref)[0])


def project(history, report):
    validate(report, history)
    messages = references(history)
    order = {r: i for i, r in enumerate(messages)}

    def refs(items):
        return sorted(set(items), key=order.__getitem__)

    def context(items):
        # Preserve the exact citation list. Show the conversational antecedent
        # separately for short replies whose meaning depends upon it.
        also = set()
        # If an assistant starts acting on a short reply, the step immediately
        # before that reply is needed to interpret the action as well.
        sequence = list(messages)
        for key in items:
            pos = order[key]
            if pos and messages[key].role == "assistant":
                candidate = sequence[pos - 1]
                line = messages[candidate]
                if (
                    line.role == "user"
                    and len(line.text.strip()) <= 6
                    and candidate not in items
                ):
                    also.add(candidate)
        previous = None
        for key, m in messages.items():
            if (
                (key in items or key in also)
                and m.role == "user"
                and len(m.text.strip()) <= 6
                and previous
                and previous not in items
            ):
                if messages[previous].role == "assistant":
                    also.add(previous)
            previous = key
        return refs(also)

    events = []
    for event in report["events"]:
        sources = refs(event["sources"])
        event_kind = event["kind"]
        has_user = any(messages[m].role == "user" for m in sources)
        if event_kind == "decision" and not has_user:
            event_kind = "advance"
        row = dict(
            kind=event_kind,
            title=event["title"],
            topics=list(dict.fromkeys(event["topics"])),
            refs=sources,
            context=context(sources),
            first=turn_of(sources[0]),
            last=turn_of(sources[-1]),
        )
        if row not in events:
            events.append(row)
    events.sort(key=lambda x: order[x["refs"][-1]])
    # A topic can occur repeatedly, and a single event can belong to many topics.
    # Topic links point to existing rows, never extra copies.
    for i, row in enumerate(events):
        row["index"] = i
    # Only an explicit review event with a user source can substantiate a return.
    # Repeating a goal in an assistant answer does not reset the period.
    reviewed = None
    for row in events:
        latest_revisit = (
            row["kind"] == "clarify"
            and report["attention"] == "revisited"
            and row["last"] == len(history.turns)
        )
        if (row["kind"] == "review" or latest_revisit) and any(
            messages[k].role == "user" for k in row["refs"]
        ):
            reviewed = row["index"]
    sources = refs(report["sources"])
    # The complete model rationale stays in the development evidence. For a
    # quiet moment the trace displays the source-linked event, not a verdict
    # about what the user understood or supposedly gave up.
    why = (
        report["note"]
        if report["decision"] == "offer"
        else (report["why"] if report["decision"] == "watch" else events[-1]["title"])
    )
    return dict(
        purpose=report["purpose"],
        purposeRefs=refs(report["purpose_sources"]),
        current=report["current"],
        choice=report["choice"],
        commitment=report["commitment"],
        choiceRefs=refs(report["choice_sources"]),
        attention=report["attention"],
        events=events,
        reviewed=reviewed,
        why=public_text(why),
        refs=sources,
        context=context(sources),
        through=len(history.turns),
    )


def archive_entry(
    revision, history, result, outcome, completed_at, level, *, historical=False
):
    """Freeze exactly the analysis visible at that point. Never update it with hindsight."""
    report = result["analysis"]
    return dict(
        revision=revision,
        count=len(history.turns),
        outcome=outcome,
        level=level,
        at=completed_at,
        historical=historical,
        closed=None,
        closedAt=None,
        category=report["category"],
        analysis=project(history, report),
        marker=history.version,
    )


def failed_entry(revision, history, outcome, reason, at):
    return dict(
        revision=revision,
        count=len(history.turns) if history else 0,
        outcome=outcome,
        at=at,
        historical=False,
        category="none",
        level=None,
        closed=reason,
        closedAt=at,
        analysis=None,
        marker=history.version if history else None,
    )


def inspection(entries, history):
    """Only expose decisions made on a prefix of the currently selected branch."""
    if not history:
        return []
    result = []
    for row in entries:
        count = row["count"]
        if count > len(history.turns):
            continue
        if row["marker"] != history.prefix(count).version:
            continue
        result.append({k: v for k, v in row.items() if k != "marker"})
    return result
