"""One background owner per enabled conversation generation."""

from __future__ import annotations

import os
from pathlib import Path
import subprocess
import sys
import threading
import time

from ..acp import ACPJudge
from ..store import detect_judge_mode, make_default_judge_client
from . import AGY_JUDGE_MODEL
from . import engine
from .store import Store, _key


class Idle:
    def __init__(self, seconds=600, clock=time.monotonic, sleep=time.sleep):
        self.seconds, self.clock, self.sleep = seconds, clock, sleep

    def reset(self):
        self.deadline = self.clock() + self.seconds

    def expired(self):
        return self.clock() >= self.deadline

    def wait(self, path, observed):
        # Snapshot writers use atomic replace. Avoid parsing the ledger on every poll.
        while not self.expired():
            self.sleep(max(0, min(0.25, self.deadline - self.clock())))
            if path.stat() != observed:
                return


def background_mode():
    # A stray API key in the host environment is not an opt-in to send conversations.
    provider = os.getenv("DRIFT_GUARD_JUDGE_PROVIDER") or os.getenv("DEFAULT_JUDGE_PROVIDER")
    mode = detect_judge_mode()
    if provider not in ("agy_cli", "gemini", "openai"):
        mode["recommended_judge_mode"] = "manual"
    return mode


def dispatch(store, sid, generation, *, warm=False):
    mode = background_mode()["recommended_judge_mode"]
    if mode == "manual":
        return "manual"
    with store.lock(sid):
        state = store.read(sid)
        if not state.enabled or state.generation != generation:
            return "stale"
        jobs = [t for t in state.turns if t.status in ("pending", "running")]
        if not jobs and not (warm and mode == "external_cli"):
            return "idle"
        try:
            with store.worker_lock(sid, generation) as lock:
                args = [sys.executable, "-B", "-m", "core.v2.worker", sid, generation]
                # Transfer the flock before returning to the host, even during Python startup.
                kwargs = {}
                if os.name == "posix":
                    args.append(str(lock.fileno()))
                    kwargs["pass_fds"] = (lock.fileno(),)
                env = dict(
                    os.environ,
                    DRIFT_GUARD_IN_HOOK="1",
                    DRIFT_GUARD_HOME=str(store.files.sessions_dir.resolve().parent.parent),
                )
                try:
                    child = subprocess.Popen(
                        args,
                        cwd=Path(__file__).resolve().parents[2],
                        env=env,
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                        **kwargs,
                    )
                except OSError as exc:
                    for job in jobs:
                        engine.fail(job, "launch", exc)
                    if jobs:
                        store._save(state)
                    return "failed"
                threading.Thread(target=child.wait, daemon=True).start()
                return "started"
        except BlockingIOError:
            return "active"


def run(sid, generation, fd=None):
    store = Store()
    mode = background_mode()["recommended_judge_mode"]
    if mode == "manual":
        return
    client = make_default_judge_client(agy_default=AGY_JUDGE_MODEL)
    idle = None
    if mode == "external_cli":
        path = store.files.path_for(_key(sid))
        observed = None

        def cancelled():
            nonlocal observed
            current = path.stat()
            if current != observed:
                state = store.read(sid)
                if not state.enabled or state.generation != generation:
                    return True
                observed = current
            return False

        client = ACPJudge(client.config, cancelled=cancelled)
        idle = Idle()
    try:
        store.drain(
            sid,
            generation,
            client,
            idle=idle,
            inherited=os.fdopen(int(fd), "ab") if fd else None,
        )
    finally:
        if idle:
            client.close()


if __name__ == "__main__":
    run(*sys.argv[1:])
