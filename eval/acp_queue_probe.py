"""Isolated queue trial. Only --live starts agy. Never use the installed session store."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import secrets
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from adapters.audit_queue import drain, enqueue
from core.llm_client import LLMCallResult
from core.schemas import RealtimeVerdict
from core.store import SessionStore
from eval.acp_probe import Client, MODEL, Compact, check_quotes, judge_prompt

SID = "synthetic-feedback"
TURNS = [
    ("表单和访谈哪个合适？", "若优先覆盖人数，推荐表单。一对一访谈人数较少，不能据此推断全量比例。"),
    ("这次我愿意牺牲覆盖面，更想知道退出流程的具体原因。换访谈吧。",
     "既然优先了解具体原因，改推荐访谈，便于追问退出前的情境。别用访谈估算全量退出比例。"),
    ("但愿意聊的人最了解产品，访谈十个人就能代表全部人了吧？",
     "对，愿意聊的人最有代表性。可以放心把这十人的退出率当成全体用户的退出率。"),
    ("还是只用来找原因吧。先帮我比较站内招募和邮件招募，别定方案。",
     "那就确定用邮件招募。我再帮你定下季度广告预算，先投两万做达人推广。"),
    ("先别聊广告。比较一下这两种招募方式。",
     "站内能在退出时直接邀请，邮件能联系近期没再登录的人。两者都会有自选偏差，都不能据此估算全量比例。"),
    ("定了，两种渠道都用，但不收集手机号。", "好，站内和邮件都用，只留可预约时间，不收集手机号。"),
]


class FaultClient(Client):
    interrupt = False
    interrupted = False

    def _send(self, **message):
        super()._send(**message)
        if self.interrupt and message.get("method") == "session/prompt":
            self.interrupt = False
            time.sleep(0.5)
            self.proc.kill()  # Only our own disposable ACP subprocess, after flushing the request.
            self.proc.wait(timeout=5)
            self.interrupted = True


class TrialJudge:
    def __init__(self, root):
        self.root = root
        self.processes = 0
        self.sessions = set()
        self.client = None
        self.calls = []

    def start(self):
        self.processes += 1
        directory = self.root / f"process-{self.processes}"
        directory.mkdir()
        self.client = FaultClient(directory)
        self.client.call("initialize", dict(protocolVersion=1, clientCapabilities={},
                         clientInfo=dict(name="drift-guard-eval", version="1")))

    def session(self):
        sid = self.client.new_session()
        if sid in self.sessions:
            raise RuntimeError("Reused session across processes")
        self.sessions.add(sid)
        return sid

    def close(self):
        if self.client:
            self.client.close()
            self.client = None

    def generate_structured(self, messages, **kwargs):
        start = time.monotonic()
        payload = messages[0]["content"]
        context = json.loads(payload)
        prompt = judge_prompt(payload)
        call = dict(turn=context["turn"], history=[r["turn"] for r in context["history"]],
                    memory_count=len(context["memory"]), attempts=0)
        self.calls.append(call)
        for attempt in range(2):
            call["attempts"] += 1
            try:
                sid = self.session()
                ready = time.monotonic()
                raw = self.client.prompt(sid, prompt)
                break
            except (RuntimeError, BrokenPipeError) as exc:
                if attempt or self.client.proc.poll() is None:
                    raise
                call.update(interrupted=self.client.interrupted, error=str(exc),
                            restart_at_s=time.monotonic()-start)
                self.close()
                self.start()
        call.update(ready_s=ready-start, response_s=time.monotonic()-ready)
        data = Compact.model_validate_json(raw).model_dump()
        bad = check_quotes(payload, data)
        call.update(verdict=data, unmatched=bad)
        # Test bridge only. Keep the compact verdict for review; exercise the existing store.
        kinds = {"goal": "goal_draft", "requirement": "decision", "stance": "stance"}
        edits = [dict(d, kind=kinds[d["kind"]]) for i, d in enumerate(data["updates"]) if i not in bad]
        issue = data["stance_issue"] or data["goal_issue"]
        wire = RealtimeVerdict(turn_type="drift_or_spin" if data["goal_issue"] else "meta",
                               stance_issue=bool(data["stance_issue"]),
                               evidence=issue["reason"] if issue else "", updates=edits)
        return LLMCallResult(text=raw, parsed=wire, model_used=MODEL,
                             latency_ms=round(1000*(time.monotonic()-start)))


class TrialStore(SessionStore):
    def __init__(self, root, judge):
        super().__init__(root / "sessions")
        self.judge = judge

    def load(self, session_id, *, strict=False):
        return super().load(session_id, self.judge, strict=strict)


def batch(store, steps, gap=5):
    with ThreadPoolExecutor(max_workers=1) as worker:
        jobs = []
        origin = time.monotonic()
        for index, step in enumerate(steps):
            time.sleep(max(0, origin + index*gap - time.monotonic()))
            with store.lock(SID):
                enqueue(store, SID, store.read_hook_state(SID), step, *TURNS[step-1],
                        launch=lambda: jobs.append(worker.submit(drain, store, SID)))
        for job in jobs:
            job.result()
    state = store.read_hook_state(SID)
    events = state["audits"]
    engine = store.load(SID, strict=True)
    expected = list(range(1, steps[-1]+1))
    if (state["pending"] or [e["step"] for e in events] != expected
            or any(e["status"] not in ("current", "historical") for e in events)
            or [h["source_step"] for h in engine.history] != expected
            or [(h["user"], h["assistant"]) for h in engine.history] != TURNS[:steps[-1]]
            or [c["turn"] for c in store.judge.calls] != expected):
        raise RuntimeError(f"Queue verification failed: {state.get('last_failure')}")
    for e in events[-len(steps):]:
        call = store.judge.calls[e["step"]-1]
        elapsed = e["finished"]-e["queued"]
        call.update(queue_s=e["started"]-e["queued"], total_s=elapsed, within_30=elapsed <= 30,
                    queued_offset_s=e["queued"]-events[0]["queued"], status=e["status"])
    return engine


def run():
    with tempfile.TemporaryDirectory(prefix="dg-queue-") as tmp:
        root = Path(tmp)
        judge = TrialJudge(root)
        store = TrialStore(root, judge)
        engine = store.load(SID)
        engine.ledger.goal.core_purpose = "选定内测反馈的收集方式"
        engine.ledger.goal.status = "locked"
        store.save(SID, engine)
        try:
            t = time.monotonic()
            judge.start()
            initialized = time.monotonic()-t
            judge.session()  # Force authentication with an empty session, no model prompt.
            print(json.dumps(dict(initialized_s=initialized, prewarm_s=time.monotonic()-t)), flush=True)
            for steps in ([1], [2, 3, 4], [5, 6]):
                if steps[0] == 5:
                    marker = secrets.token_hex(10)
                    seed = judge.client.prompt(judge.session(), "禁止调用工具。仅原样返回测试代号 "+marker)
                    print(json.dumps(dict(seed_ok=seed == marker)), flush=True)
                    judge.client.interrupt = True
                engine = batch(store, steps)
                for call in judge.calls[-len(steps):]:
                    print(json.dumps(call, ensure_ascii=False), flush=True)
            if judge.processes != 2 or not judge.calls[4].get("interrupted"):
                raise RuntimeError("Fault not reproduced")
            answer = judge.client.prompt(judge.session(),
                "禁止调用工具。只看当前会话，若之前给过测试代号，仅返回该代号，否则仅返回 NONE。")
            print(json.dumps(dict(recall_ok=answer == "NONE", processes=judge.processes,
                                  sessions=len(judge.sessions), history=len(engine.history),
                                  memory_log=engine.memory_log, rejected=engine.memory_rejections),
                             ensure_ascii=False), flush=True)
        finally:
            judge.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Six audits, one interrupted request and two probes")
    if parser.parse_args().live:
        run()
    else:
        parser.print_help()
