"""Evidence-first views. Existing revisions and raw verdicts are immutable."""

from __future__ import annotations

import os
import re

from .schemas import Revision, Session

FLAG = "DRIFT_GUARD_SOURCE_MEMORY"
PROPOSAL = "提议原文："


def enabled() -> bool:
    return os.getenv(FLAG) == "1"


def plain(text: str) -> str:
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
        if not partial_number and not text.endswith(
            ("不", "不要", "禁止", "不得"), 0, pos
        ):
            return pos
        pos = text.find(part, pos + 1)
    return -1


def _locate(text: str, quote: str):
    if not quote.strip():
        return None
    start = _span(text, quote, 0)
    if start >= 0:
        return start, start + len(quote)
    parts = [p.strip() for p in re.split(r"……|\.{3}", quote)]
    if len(parts) < 2 or min(map(len, parts)) < 4:
        return None
    end = 0
    for i, part in enumerate(parts):
        pos = _span(text, part, end)
        if pos < 0:
            return None
        if i == 0:
            start = pos
        end = pos + len(part)
    return start, end


def quoted(evidence: str, text: str) -> bool:
    """Accept just the ordered spans visible in the source, as in v2."""
    return _locate(plain(text), plain(evidence.strip())) is not None


def frame(text: str, quote: str) -> str:
    """Restore the quoted sentence(s), including text omitted by the extractor."""
    text = plain(text)
    excerpt = plain(quote.strip())
    found = _locate(text, excerpt)
    if found is None:
        return ""
    start, end = found
    # A repeated excerpt can refer to the proposal and its later rejection.
    # Keep both contexts rather than silently favoring the first occurrence.
    if text.startswith(excerpt, start):
        end = max(end, text.rfind(excerpt) + len(excerpt))
    # Keep qualifications around partial quotations. Do not truncate away
    # the condition of a long sentence or concatenate non-contiguous claims.
    boundaries = "。！？!?\n"
    left = max(text.rfind(c, 0, start) for c in boundaries) + 1
    right = end
    while right < len(text) and text[right - 1] not in boundaries:
        right += 1
    return text[left:right].strip()


def proposal(value: str, assistant: str) -> str:
    """A short reply may refer to one literal proposal, never an invented paraphrase."""
    if not value.startswith(PROPOSAL):
        return ""
    q = value[len(PROPOSAL) :].strip()
    if 4 <= len(q) <= 180 and assistant.count(q) == 1 and quoted(q, assistant):
        return q
    return ""


def user_value(text: str, quote: str, value: str, preceding: str) -> str:
    # Use the exact span checked by memory._revision. A proposal is kept
    # separately typed at read time. It is never evidence of user authorization.
    option = proposal(value, preceding)
    return PROPOSAL + option if option else frame(text, quote)


def _refers_to_choice(quote: str) -> bool:
    # Hints only for fetching a short adjacent reply. Never authorize a
    # decision, invalidate an item or issue an intervention from this match.
    return bool(
        re.search(
            r"第\s*[一二三四五六七八九十两0-9]+\s*[个项种套条组]|"
            r"(?:版本|方案|选项|选|用|按)\s*[A-Za-z0-9甲乙丙丁](?![a-zA-Z0-9])|"
            r"就按(?:这个|那个|它|这套)|(?:option|version)\s+[A-Z0-9]\b",
            quote,
            re.IGNORECASE,
        )
    )


def same_subject(old: Revision, new: Revision) -> bool:
    """Additional duplicate guard when separate items share a source sentence."""
    if new.kind == "stance":
        return True
    if old.evidence != new.evidence:
        return False
    return old.source_turn == new.source_turn or not _refers_to_choice(new.evidence)


def _entry(state: Session, r: Revision, full: bool):
    entry = (
        r.model_dump()
        if full
        else r.model_dump(
            include={"kind", "version", "source_turn", "speaker", "value", "basis"}
        )
    )
    if r.kind == "stance":
        entry["evidence"] = r.evidence
        entry["authority"] = "assessment"
        return entry
    source = r.source_turn
    if not 1 <= source <= len(state.turns) or r.speaker != "user":
        raise ValueError("Missing original user turn")
    text = frame(state.turns[source - 1].user, r.evidence)
    if not text:
        raise ValueError("Unverifiable active user memory")
    entry.update(value=text, authority="user_text")
    if text != r.evidence:
        entry["focus"] = r.evidence
    if source > 1:
        preceding = state.turns[source - 2].assistant
        option = proposal(r.value, preceding)
        if option:
            entry["assistant_option"] = option
        elif _refers_to_choice(r.evidence) and 0 < len(preceding) <= 320:
            # Include the alternatives as a group. Do not infer which one won
            # from list order, or silently import terms of the other options.
            entry["assistant_options"] = preceding
    return entry


def project(state: Session, *, full=False):
    active = state.active()
    result = {key: _entry(state, r, full) for key, r in active.items()}
    # Include the immediately preceding source only for interpreting an edit.
    # Never present it as another currently active requirement.
    needed = {
        key for key, r in active.items() if r.kind != "stance" and r.op == "UPDATE"
    }
    for old in reversed(state.revisions):
        if not needed:
            break
        if old.id in needed and old.version == active[old.id].version - 1:
            needed.remove(old.id)
            if old.op != "INVALIDATE":
                prev = _entry(state, old, False)
                result[old.id]["before_edit"] = dict(
                    source_turn=old.source_turn, value=prev["value"]
                )
    return result
