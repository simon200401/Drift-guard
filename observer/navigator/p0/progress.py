"""Decision rules for one currently relevant relationship.

An invitation is not a draft. A draft is not proof of repeated polishing.
A new commitment to rework a finished whole can matter immediately.
An assistant's reminder is not a user review, and only the same matter can
reopen after a real review. An earlier interrupted result is neither positive
nor negative evidence. No wall clock or fixed turn counter controls this.
"""

from __future__ import annotations

from ..analysis import AnalysisError
from ..observer import public_text, Mode
from .policy import PLACEHOLDER
from .contract import position
from .relation import request
from .progress_reading import receipt
from .turnover import Adjacent, Ordered

CHANGE = {"bind": "premature", "switch": "question", "filter": "standard"}


def _proof(q, a):
    roles = {r["id"]: r["role"] for r in q.lines}
    n = q.turn
    root, review, prior = a["goal"], a["review"], a["prior"]
    if not all(isinstance(x, str) and x in roles for x in a["refs"]):
        raise AnalysisError("找不到引用的原话")
    refs = list(dict.fromkeys(a["refs"]))
    if (
        not a["why"].strip()
        or not refs
        or not root
        or any(x and x not in refs for x in (root, review, prior))
    ):
        raise AnalysisError("原话依据不足")
    if any(roles[x] != "user" for x in (root, review) if x):
        raise AnalysisError("助手的话不能代表用户表态")
    if review and position(review) < position(root):
        raise AnalysisError("先后依据矛盾")
    if prior and position(prior) >= n:
        raise AnalysisError("先前尝试必须早于这次")
    if {roles[x] for x in refs if position(x) == n} != {"user", "assistant"}:
        raise AnalysisError("当前双方的话不全")
    return refs


def _repeat(previous, observed, root, category, review, n):
    # No coupling between new decision premises and an older immersion notice.
    for x in reversed(previous):
        if x["anchor"] != root or x.get("status") in ("failed", "revoked"):
            continue
        if (
            review
            and x["turn"] < position(review) < n
            and any(
                r["turn"] == position(review)
                and r["anchor"] == root
                and r["action"] == "closed"
                and r["review"] == review
                and r.get("basis") in ("chosen", "reviewed")
                for r in observed
            )
        ):
            break
        if x["category"] == category:
            return True
    return False


def decide(q, reply, previous=(), observed=()):
    return resolve(q, receipt(q, reply), previous, observed)


def resolve(q, a, previous=(), observed=(), *, scope_change=False):
    refs = _proof(q, a)
    root, review, prior = a["goal"], a["review"], a["prior"]
    step, scope, before = a["step"], a["scope"], a["before"]
    n = q.turn
    t = position(prior) if prior else 0
    last = next((x for x in reversed(observed) if x["turn"] == t), None)
    action, result, basis = "quiet", "plain", "ordinary"

    def choose(value, cause):
        return ("offer", value, cause)

    if "unknown" in (step, scope):
        action, result, basis = "unknown", "unknown", "uncertain"
    elif step == "execution":
        action, result, basis = "out_of_scope", "execution", "outside"
    elif step == "review" and review and position(review) == n:
        action, result, basis = "closed", "closed", "reviewed"
    elif scope == "chosen":
        action, result, basis = "closed", "within", "chosen"
    elif scope == "covered":
        action, result, basis = "closed", "closed", "already_shown"
    elif step == "use":
        result, basis = "using", "original_test"
    elif step in CHANGE and scope == "open":
        action, result, basis = choose(CHANGE[step], "new_constraint")
    elif step in ("polish", "expand"):
        action, result, basis = "watch", "watch", "initial"
        if scope == "open":
            if (
                not prior
                or before == "none"
                or (before == "idea" and not (step == "expand" and scope_change))
            ):
                basis = "no_result"
            elif review and position(review) == n:
                basis = "review_now"
            elif step == "expand":
                # A prior usable result, not necessarily any earlier polishing.
                if (
                    not scope_change
                    and last
                    and last.get("step") == "suggest"
                    and before == "worked"
                ):
                    basis = "only_suggested"
                else:
                    action, result, basis = choose("focus", "new_round")
            elif t <= max(position(root), position(review) if review else 0):
                basis = "before_review"
            elif before != "worked":
                basis = "first_refinement"
            elif last and (
                last.get("step") not in ("polish", "expand")
                or last["anchor"] != root
                or last["action"] in ("closed", "unknown", "quiet", "out_of_scope")
            ):
                basis = "earlier_not_established"
            else:
                action, result, basis = choose("focus", "another_refinement")
    elif step in ("make", "suggest"):
        basis = "first_version" if step == "make" else "suggestion"
    elif scope == "optional":
        basis = "optional"
    note = ""
    if action == "offer":
        note = public_text(a["note"])
        if not note or PLACEHOLDER.search(note):
            raise AnalysisError("提示依据未写完整")
        if _repeat(previous, observed, root, result, review, n):
            action, note = "duplicate", ""
    return dict(
        turn=n,
        action=action,
        anchor=root,
        review=review,
        earlier=prior,
        refs=refs,
        note=note,
        why=public_text(a["why"]),
        step=step,
        scope=scope,
        before=before,
        basis=basis,
        result=result,
        kind=(
            "binding"
            if step in CHANGE
            else "local" if step in ("polish", "expand") else "other"
        ),
    )


class ProgressLane(Adjacent):
    """The same source, scheduling, transport and display guards as the control.
    Only the provider contract, reduction and recorded fields differ.
    """

    def _handoff_record(self, q, reply):
        return decide(q, reply, self.outbox, self.readings)

    def finish(self, job, reply):
        if self._match(job):
            self.sync()
        if not self._match(job) or self.offline or self.history.version != job.prefix:
            if self._prior is job:
                self.sync()
                self.pass_on(job, reply)
            return "late"
        self.job = None
        n = job.request.turn
        try:
            q = request(self.history, self.context_limit)
            if job.digest != q.digest:
                raise AnalysisError("观察对应的原话已发生变化")
            d = self._handoff_record(q, reply)
        except (
            AnalysisError,
            KeyError,
            AttributeError,
            TypeError,
            ValueError,
            IndexError,
        ) as exc:
            self._missing(
                n, str(exc) if isinstance(exc, AnalysisError) else "返回不完整"
            )
            self._log_call(job, reply, "invalid")
            return "unknown"
        self.completed = n
        if d["action"] == "offer":
            if n <= self.barrier:
                d["action"] = "history"
            else:
                status = "shadow" if job.quiet or self.mode == Mode.SHADOW else "ready"
                row = dict(
                    frame=dict(turn=n, signal=d),
                    scope=dict(
                        epoch=d["review"], anchor=d["anchor"], category=d["result"]
                    ),
                    at=self.clock(),
                )
                self._record_offer(row, job, status)
                d["action"] = status
        self.readings.append(d)
        self._log_call(job, reply, d["action"])
        return d["action"]


class ProgressService(Ordered):
    live_engine = ProgressLane
