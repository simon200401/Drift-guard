"""Event-sourced working understanding, topic views and historical projections."""

from __future__ import annotations
from collections import Counter, defaultdict
from copy import deepcopy
import re
from ..analysis import references, AnalysisError
from .contract import position, norm, fact_id, same_subject

RETURN = {"review", "return", "chosen"}
LOCAL = {"enter", "deepen", "expand"}


class DependencyConflict(AnalysisError):
    """The proposed change would rely on a previously withdrawn interpretation."""


def user_anchor(frame):
    """A stage change must have evidence of what the user actually did."""
    t = frame["turn"]
    if frame["movement"] not in RETURN:
        return None
    for event in frame["events"]:
        if event["by"] == "assistant":
            continue
        if event["kind"] not in (
            "review",
            "return",
            "decision",
            "clarify",
            "revise",
            "change",
            "defer",
        ):
            continue
        for r in event["refs"]:
            if position(r) == t and "u" in r:
                return r
    return None


def topic_key(label):
    return norm(label)


class Understanding:
    """Derived entirely from ordered, committed frames on one source path."""

    def __init__(self, frames=()):
        self.origin = None
        self.events = []
        self.phases = []
        self.topics = defaultdict(list)
        self.facts = {}
        self.pending = {}
        self.corrections = []
        self.issues = []
        self.attention = []
        self.epoch = 0
        self.last_review = None
        self.chosen = None
        self.explicit_scope = None
        self.focus_facts = set()
        self.last_turn = 0
        self.by_ref = defaultdict(list)
        for frame in frames:
            self.accept(frame)

    def _end(self, identifier, turn, reason, via):
        """Invalidate downstream interpretations only, never unrelated facts."""
        queue = [(identifier, reason)]
        while queue:
            old, why = queue.pop()
            item = self.facts[old]
            if item["until"] is not None:
                continue
            item.update(until=turn, ended=why)
            self.corrections.append(dict(turn=turn, previous=old, cause=why, by=via))
            queue.extend(
                (x["id"], "dependency")
                for x in self.facts.values()
                if x["until"] is None and old in x["depends"]
            )

    def _update(self, item, n, i):
        identifier = fact_id(n, i)
        target = item["replaces"]
        explicit = item["state"] != "tentative"
        same = [
            x
            for x in self.active()
            if x["kind"] == item["kind"] and norm(x["slot"]) == norm(item["slot"])
        ]
        if target:
            before = self.facts.get(target)
            if (
                not before
                or before["until"] is not None
                or not same_subject(before, item)
            ):
                raise DependencyConflict("更新依赖的解释已过期")
            if not explicit and before["state"] != "tentative":
                raise AnalysisError("推断不得取代用户表态")
            # Purpose is a historical reference. A later goal can change without
            # retroactively changing that first statement.
            if same and before["id"] not in {x["id"] for x in same}:
                raise DependencyConflict("同一事项有相互矛盾的更新目标")
        else:
            candidates = [x for x in same if explicit or x["state"] == "tentative"]
            if len(candidates) > 1:
                raise DependencyConflict("存在多个可替代事项")
            if candidates:
                target = candidates[0]["id"]
        if target:
            prior = self.facts[target]
            if explicit and prior["state"] != "tentative" and not prior["refs"]:
                raise AnalysisError("旧决定没有依据")
            self._end(
                target,
                n,
                "answered" if prior["kind"] != item["kind"] else "superseded",
                identifier,
            )
        if explicit:
            for old in same:
                if old["state"] == "tentative" and old["id"] != target:
                    self._end(old["id"], n, "clarified", identifier)
        if any(
            k not in self.facts or self.facts[k]["until"] is not None
            for k in item["depends"]
        ):
            raise DependencyConflict("不能继续依赖已失效的旧判断")
        data = dict(
            deepcopy(item), id=identifier, turn=n, until=None, ended="", replaces=target
        )
        self.facts[identifier] = data
        if (
            self.origin is None
            and data["kind"] == "purpose"
            and data["state"] == "confirmed"
        ):
            self.origin = identifier

    def active(self):
        return [x for x in self.facts.values() if x["until"] is None]

    def current(self):
        facts = deepcopy(self.active())
        # Keep a separately identified assistant elaboration out of the
        # user's commitment. The original combined interpretation survives
        # in the fact history for verification.
        for f in facts:
            if f["state"] == "confirmed":
                parts = re.fullmatch(
                    r"(.+?)[（(]((?:AI|助手)[^（）()]*)[）)]", f["value"]
                )
                if parts:
                    f.update(value=parts[1], assistantDetail=parts[2])
        chosen = [x for x in facts if x["state"] == "confirmed"]
        past_scope = [
            x
            for x in chosen
            if x["id"] in self.focus_facts
            and (not self.chosen or self.chosen not in x["refs"])
        ]
        decisions = [
            x for x in chosen if x["kind"] == "decision" and x not in past_scope
        ]
        settled = {norm(v["slot"]): v["turn"] for v in decisions}
        return deepcopy(
            dict(
                original=self.facts.get(self.origin),
                goals=[x for x in chosen if x["kind"] in ("purpose", "goal")],
                standards=[x for x in chosen if x["kind"] == "criterion"],
                decisions=decisions,
                previousStageChoices=past_scope,
                questions=[x for x in chosen if x["kind"] == "question"],
                open=[
                    x
                    for x in facts
                    if x["state"] in ("open", "paused")
                    and not (
                        x["kind"] == "question"
                        and settled.get(norm(x["slot"]), 0) >= x["turn"]
                    )
                ],
                tentative=[x for x in facts if x["state"] == "tentative"],
                issue=self.issues[-1] if self.issues else None,
                lastUserReview=self.last_review,
                chosenFocus=self.chosen,
            )
        )

    def accept(self, frame):
        n = frame["turn"]
        if n <= self.last_turn:
            raise AnalysisError("不能乱序更新讨论记忆")
        for i, item in enumerate(frame["updates"]):
            if fact_id(n, i) not in frame.get("withheld", {}):
                self._update(item, n, i)
        anchor = user_anchor(frame)
        if frame.get("endScope"):
            self.explicit_scope = self.chosen = None
        if anchor:
            self.explicit_scope = frame.get("explicitScope")
            for i, item in enumerate(frame["updates"]):
                if (
                    item["kind"] == "decision"
                    and item["state"] == "confirmed"
                    and anchor in item["refs"]
                    and (
                        re.search(r"专门|专心|专注|本阶段|这一阶段", item["value"])
                        or (
                            self.explicit_scope
                            and self.explicit_scope["label"] in item["value"]
                        )
                    )
                ):
                    self.focus_facts.add(fact_id(n, i))
            self.epoch = n
            if frame["movement"] in ("review", "return"):
                self.last_review = anchor
                self.chosen = anchor if self.explicit_scope else None
            else:
                self.chosen = anchor
            self.pending.clear()
        self.last_turn = n
        self.issues.append(dict(turn=n, text=frame["issue"]))
        movement = frame["movement"]
        if movement in RETURN and not anchor:
            movement = "continue"
        phase = self.phases[-1] if self.phases else None
        # Split on meaning, not elapsed turns. Keep an exploration and its
        # refinement in the same stage unless the question actually changed.
        if anchor:
            stage = "choice" if movement == "chosen" else "return"
        elif movement in LOCAL:
            stage = "local"
        elif movement == "execution":
            stage = "execution"
        elif movement in ("continue", "unknown") and phase:
            stage = phase["kind"]
        else:
            stage = "global"
        if any(
            e["kind"] in ("advance", "defer", "change") for e in frame["events"]
        ) and frame["signal"]["category"] in ("standard", "question"):
            stage = "shift"
        if not phase or phase["kind"] != stage or (anchor and phase["start"] < n):
            phase = dict(
                index=len(self.phases) + 1,
                kind=stage,
                start=n,
                end=n,
                title=frame["issue"],
                events=[],
            )
            self.phases.append(phase)
        phase["end"] = n
        # Only one event is stored even if it answers two different questions.
        unique = {}
        for source in frame["events"]:
            key = (source["kind"], source["title"], tuple(sorted(set(source["refs"]))))
            if key in unique:
                e = unique[key]
                e["topics"] = list(dict.fromkeys(e["topics"] + source["topics"]))
            else:
                unique[key] = deepcopy(source)
        for idx, e in enumerate(unique.values(), 1):
            key = f"E{n}.{idx}"
            e.update(id=key, turn=n, phase=phase["index"])
            e["refs"] = list(dict.fromkeys(e["refs"]))
            e["topics"] = list(dict.fromkeys(e["topics"]))
            e["related"] = list(
                dict.fromkeys(
                    i
                    for r in e["links"]
                    for i in self.by_ref.get(r, [])
                    if position(r) < n
                )
            )
            if not e["cause"].strip():
                e.update(cause="", because=[])
            phase["events"].append(key)
            self.events.append(e)
            for topic in set(topic_key(t) for t in e["topics"]):
                self.topics[topic].append(key)
            for ref in e["refs"]:
                if position(ref) == n:
                    self.by_ref[ref].append(key)
        evidence = list(
            dict.fromkeys(
                r for e in frame["events"] for r in e["refs"] if position(r) == n
            )
        )
        self.attention.append(
            dict(
                turn=n,
                issue=frame["issue"],
                focus=frame["focus"],
                movement=movement,
                driver=frame["driver"],
                refs=evidence,
                epoch=self.epoch,
            )
        )
        s = frame["signal"]
        if s["action"] == "watch":
            k = s["category"]
            self.pending.setdefault(
                k, dict(since=n, refs=[], why="", anchor=s["anchor"])
            )
            w = self.pending[k]
            w.update(
                refs=list(dict.fromkeys(w["refs"] + s["refs"])), why=s["why"], through=n
            )
        elif s["action"] == "offer":
            self.pending.pop(s["category"], None)
        elif any(
            e["kind"] in ("clarify", "reject", "revise") and e["by"] != "assistant"
            for e in frame["events"]
        ):
            self.pending = {
                k: v for k, v in self.pending.items() if k == "focus" and not anchor
            }

    def span(self):
        current = [e for e in self.attention if e["turn"] > self.epoch]
        return dict(
            since=self.epoch,
            revisited=self.last_review,
            selected=self.chosen,
            movements=dict(Counter(e["movement"] for e in current)),
            drivers=dict(Counter(e["driver"] for e in current)),
            firstLocal=next((e for e in current if e["movement"] in LOCAL), None),
            latest=current[-1] if current else None,
        )

    def timeline(self, topic=None, history=None):
        topics = deepcopy(self.topics)
        full = deepcopy(self.events)
        if history:
            # A model may name only the broad topic. Index an explicitly
            # coordinated user requirement by both stated purposes. Never
            # infer a second purpose from a keyword hit.
            lines = references(history)
            used = set()
            for ev in full:
                if ev["by"] == "assistant":
                    continue
                for r in ev["refs"]:
                    if r in used or "u" not in r or position(r) != ev["turn"]:
                        continue
                    match = re.search(
                        r"既(?:要|能)?([^，,。！？]{2,18})[，,]?(?:又|也)(?:要|能)?([^，,。！？]{2,18})[，,。！？]?$",
                        lines[r].text.strip(),
                    )
                    if not match:
                        continue
                    used.add(r)
                    ev["purposes"] = [dict(text=s, source=r) for s in match.groups()]
                    for s in match.groups():
                        label = topic_key(s)
                        if label and ev["id"] not in topics[label]:
                            topics[label].append(ev["id"])
                            ev["topics"].append(s)
        chosen = set(topics.get(topic_key(topic), [])) if topic else None
        if chosen:
            # Only direct, evidence-backed links. Never merge entire topics by a keyword.
            matched = set(chosen)
            for event in full:
                if event["id"] in matched:
                    chosen.update(event["related"])
                elif matched.intersection(event["related"]):
                    chosen.add(event["id"])
        events = [e for e in full if chosen is None or e["id"] in chosen]
        ids = {e["id"] for e in events}
        phases = [
            dict(p, events=[k for k in p["events"] if k in ids])
            for p in self.phases
            if ids.intersection(p["events"])
        ]
        return deepcopy(
            dict(
                events=events,
                phases=phases,
                corrections=self.corrections,
                topics=dict(topics),
                attention=self.attention,
            )
        )

    def explain(self, event_id, history):
        event = next(
            (
                x
                for x in self.timeline(history=history)["events"]
                if x["id"] == event_id
            ),
            None,
        )
        if not event:
            return None
        lines = references(history)
        keys = set(event["refs"] + event["because"] + event["links"])
        context = set()
        ordered = list(lines)
        for i, k in enumerate(ordered):
            if k not in keys:
                continue
            if (
                i
                and lines[k].role == "assistant"
                and lines[ordered[i - 1]].role == "user"
                and len(lines[ordered[i - 1]].text.strip()) <= 6
            ):
                context.add(ordered[i - 1])
            if i and lines[k].role == "user" and len(lines[k].text.strip()) <= 6:
                context.add(ordered[i - 1])
        for k in list(context):
            i = ordered.index(k)
            if (
                i
                and lines[k].role == "user"
                and lines[ordered[i - 1]].role == "assistant"
            ):
                context.add(ordered[i - 1])
        return dict(
            event=deepcopy(event),
            lines=[
                dict(
                    ref=k, role=lines[k].role, text=lines[k].text, context=k not in keys
                )
                for k in ordered
                if k in keys | context and position(k) <= event["turn"]
            ],
        )
