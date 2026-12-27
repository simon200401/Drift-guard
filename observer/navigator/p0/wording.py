"""Project an already grounded finding, with no new inference or truncation."""

from __future__ import annotations

import re
from .policy import PLACEHOLDER
from ..observer import public_text

_IDENT = re.compile(r"(?<![a-zA-Z0-9])\d+[ua]\d*(?![a-zA-Z0-9])|第\s*\d+\s*轮")
_HEAVY = re.compile(
    r"[\r\n<>\x60{}]|https?://|应当|请你|务必|别忘|赶紧|忽视了|忘了|显然|你没有意识到|推进为|进行推进"
)
_PARTS = (
    re.compile(
        r"暂|临时|这次|这回|这轮|本[次轮周月年期]|先试|试行|试用|限于|当次|短期|期间|这两天"
    ),
    re.compile(
        r"长期|今后|以后|常[设规]|所有|全部|每[周年月次]|往后|一直|整个|永久|从此|持续"
    ),
    re.compile(
        r"没[有定]|未[定决明选]|[不无][再做含改用纳算看参]|取消|保留|原样|照旧|暂缓|另议|不变"
    ),
    re.compile(
        r"探[索讨]|询问|了解|研究|试[试看验]|参考|比较|打听|调研|收集|反馈|尝试|建议|想法"
    ),
)


def _clause(text):
    return text.strip().rstrip("。！.!，,；; ")


def _acceptable(value):
    return bool(
        value
        and len(value) < 150
        and not (
            PLACEHOLDER.search(value) or _IDENT.search(value) or _HEAVY.search(value)
        )
    )


def _preserves(original, value):
    # Veto candidates which drop a scope marker or a number. This never
    # changes whether a notice is warranted.
    numbers = set(re.findall(r"\d+(?:\.\d+)?", original))
    if numbers - set(re.findall(r"\d+(?:\.\d+)?", value)):
        return False
    return not any(p.search(original) and not p.search(value) for p in _PARTS)


def _phrase(frame):
    s = frame["signal"]
    refs = set(s["refs"])
    check = frame.get("consideration", {})
    evidence = check.get("evidence", {})
    if (
        check.get("status") in ("wider", "sustained")
        and evidence.get("origin") in refs
        and evidence.get("origin") == s.get("anchor")
        and evidence.get("move") in refs
    ):
        a = _clause(evidence.get("prior", ""))
        b = _clause(evidence.get("current", ""))
        if a.startswith("你") and b.startswith(
            ("AI", "现在", "目前", "双方", "讨论", "助手", "你们")
        ):
            return a, b, "review"
    # Per-turn event titles may omit an earlier condition. Use only the
    # ordinary contrast or a review explicitly anchored to both sides.
    return None


def _plain(original):
    # Syntax edits only. Never decide on scope by parsing the prose.
    if re.search("[《“「‘]", original):
        return original
    text = re.sub(r"^(你)(?:原本|最初)(?:的目标是|希望)", "你原本想", original)
    text = re.sub(r"^(?:最初|原先)的目标是", "最初想", text)
    text = re.sub(r"原本(?:的)?核心标准是", "原本看的是", text)
    text = re.sub(r"(?:目前|当前|现在)(?:的)?(?:回复|回答)(?:已经|已)", "AI 已", text)
    text = re.sub(r"(?<=。)目前讨论(?:的重心)?已(?:经)?", "现在讨论", text)
    text = re.sub(r"(?:当前|目前)(?:的)?讨论已(?:经)?(?=从)", "现在讨论", text)
    text = re.sub(
        r"(?<=[，。])(?:而|但)?(?:助手|主 AI)(?=已|正|将|把|开始|直接)", "AI ", text
    )
    text = re.sub(
        r"(?<=[，。])(?:而|但)?AI (?:现在|目前|已经|已直接|接下来直接)", "AI 已", text
    )
    text = re.sub(
        r"[，；](?:而|但)?(?=AI |现在讨论|现在已|目前已|目前讨论|助手已)", "。", text
    )
    text = re.sub(r"你刚才也?只是", "你只", text)
    text = re.sub(r"现(?:在|阶段)的下一步安排", "下一步", text)
    text = re.sub(r"  +", " ", text)
    return text if _acceptable(text) and len(text) <= len(original) + 1 else original


def present(frame):
    """Expose a contrast and a reason. Keep direct quotations on demand only."""
    s = frame["signal"]
    original = public_text(s["note"])
    basis = public_text(s["why"])
    out = dict(note=original, why=basis, source="original")
    if s["action"] != "offer" or not original:
        return out
    simpler = _plain(original)
    if simpler != original and _preserves(original, simpler):
        out.update(note=simpler, source="plain")
    proposal = _phrase(frame)
    if proposal is None:
        return out
    a, b, origin = proposal
    if not _acceptable(a) or not _acceptable(b):
        return out
    draft = a + ("。" if "，" in a else "，") + b + "。"
    if len(draft) >= len(out["note"]) or not _preserves(original, draft):
        return out
    effect = frame.get("consideration", {}).get("evidence", {}).get("effect", "")
    if origin == "review" and _acceptable(effect):
        basis = _clause(effect) + "。"
    else:
        basis = simpler
    return dict(note=draft, why=basis, source=origin)
