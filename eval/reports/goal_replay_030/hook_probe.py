"""Two isolated, real-clock PreInvocation checks. Simulated arrival, no provider calls."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import os
import sys
import tempfile
import json
import time
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[2]))
from core.v2.store import Store
from core.v2.engine import finish
from core.v2.prompts import context
from core.v2.schemas import Verdict
from adapters.hook_runner import handle_v2_pre_invocation


def probe(budget, delay=10.31):
    sample = json.loads((HERE / "results.json").read_text())["cases"]["portfolio"]
    t = sample["session"]["turns"][-1]
    verdict = Verdict.model_validate(t["verdict"])
    # This probe checks delivery only. It does not replay ledger writes.
    verdict.updates = []
    sid = "probe"
    with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, DRIFT_GUARD_WAIT_SECONDS=str(budget)):
        store = Store(Path(tmp))
        store.start(sid)
        generation, _ = store.enqueue(sid, t["user"], t["assistant"], step=1)
        def deliver():
            time.sleep(delay)
            with store.lock(sid):
                state = store.read(sid)
                job = state.turns[-1]
                finish(state, job, context(state, job), verdict)
                store._save(state)
            return time.monotonic() - start

        with store.worker_lock(sid, generation), ThreadPoolExecutor(1) as pool:
            start = time.monotonic()
            task = pool.submit(deliver)
            answer = handle_v2_pre_invocation({"conversationId": sid, "invocationNum": 0}, store)
            elapsed = time.monotonic() - start
            received = task.result()
            receipt = store.read(sid).turns[-1].receipt
            assert bool(receipt) == bool(answer.get("injectSteps"))
            return dict(budget=budget, simulated_delay=delay, ready_s=round(received,3),
                        hook_s=round(elapsed,3), delivered=bool(receipt))


if __name__ == "__main__":
    print(json.dumps([probe(10), probe(11)], indent=2))
