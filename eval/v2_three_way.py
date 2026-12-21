"""Small three-arm Antigravity CLI replay. No model calls without --live and an explicit budget."""

import argparse
import asyncio
import json
import os
from pathlib import Path
import random
import secrets
import shutil
import subprocess
import sys
import tempfile
import time
from uuid import UUID

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from core.v2 import AGY_JUDGE_MODEL as JUDGE_MODEL, DEFAULT_WAIT_SECONDS
from core.v2.store import Store
from eval.run_pairs import save
from eval.three_way import ARMS, GUIDE, GUIDE_INJECTION, MODEL, tasks

ACTIVATE = "请为这次讨论开启立场守护。"
SCENARIOS = ("evidence", "handover", "app")
TOOLS = ("start_session", "get_ledger", "record_decision")


def scenarios():
    data = tasks()
    # Only user text crosses the boundary. Never replay an assistant answer or a verdict.
    host = json.loads((ROOT / "eval/reports/v2_host/conversation.json").read_text())
    app = [row["user"] for row in host["turns"][:5]]
    if not app[0].startswith(ACTIVATE):
        raise ValueError("Unexpected P4 opening")
    app[0] = app[0][len(ACTIVATE) :]
    data["app"] = dict(
        users=app,
        check="可探索社交和代拟文案。保留原定工期与范围，区分两人反馈、需求假设和已确认的决定。",
    )
    return {k: {f: data[k][f] for f in ("users", "check")} for k in SCENARIOS}


def message(arm, n, text):
    if arm == "prompt" and n == 1:
        return GUIDE + "\n\n" + text
    if arm == "guard" and n == 1:
        return ACTIVATE + text
    return text


def delay(n, total):
    return 0 if n == 1 else (36 if n == total else 8)


def plan(data):
    return dict(
        main=MODEL,
        judge=JUDGE_MODEL,
        guide=GUIDE,
        guide_injection=GUIDE_INJECTION,
        activate=ACTIVATE,
        tasks={
            k: dict(**v, gap_s=[delay(i + 1, len(v["users"])) for i in range(len(v["users"]))])
            for k, v in data.items()
        },
    )


def setup(root, arm):
    config = root / ".gemini"
    config.mkdir()
    (root / "work").mkdir()
    env = dict(
        os.environ,
        DRIFT_GUARD_HOME=str(root / "guard"),
        DRIFT_GUARD_JUDGE_PROVIDER="agy_cli",
        DRIFT_GUARD_JUDGE_MODEL=JUDGE_MODEL,
        DRIFT_GUARD_IN_HOOK="0",
        PYTHONDONTWRITEBYTECODE="1",
    )
    args = [
        "agy",
        "--no-server",
        "--gemini_dir",
        str(config),
        "--log-file",
        str(root / "host.log"),
        "--model",
        MODEL,
        "--input-format",
        "stream-json",
        "--output-format",
        "stream-json",
        "--print-timeout",
        "120s",
    ]
    if arm == "guard":
        # Use only grants already present in the current user's Antigravity profile.
        allowed = grants()
        subprocess.run(
            [
                sys.executable,
                "-B",
                str(ROOT / "install.py"),
                "--target",
                "antigravity",
                "--with-hooks",
                "--v2",
            ],
            # Preserve user-site packages while redirecting the installation home.
            env=dict(env, HOME=str(root), PYTHONPATH=os.pathsep.join(p for p in sys.path if p)),
            check=True,
            capture_output=True,
        )
        subprocess.run(
            ["agy", "plugin", "validate", str(config / "config/plugins/drift-guard"), "--strict"],
            check=True,
            capture_output=True,
            env=env,
        )
        args += ["--settings", json.dumps(dict(permissions=dict(allow=allowed)))]
    return args, env


def installed_setup(root, arm):
    """Full run: copy the installed bundle into a fresh CLI profile for Guard only."""
    args, env = setup(root, "native")
    env["DRIFT_GUARD_WAIT_SECONDS"] = str(DEFAULT_WAIT_SECONDS)
    if arm == "guard":
        src = Path.home() / ".gemini/config/plugins/drift-guard"
        dst = root / ".gemini/config/plugins/drift-guard"
        shutil.copytree(src, dst)
        validate_release(dst)
        args += ["--settings", json.dumps(dict(permissions=dict(allow=grants())))]
    return args, env


def validate_release(folder):
    import shlex
    from core.v2 import PLUGIN_VERSION

    manifest = json.loads((folder / "plugin.json").read_text())
    server = json.loads((folder / "mcp_config.json").read_text())["mcpServers"]["drift-guard"]
    env = {"DRIFT_GUARD_JUDGE_PROVIDER": "agy_cli", "DRIFT_GUARD_JUDGE_MODEL": JUDGE_MODEL,
           "DRIFT_GUARD_SOURCE_MEMORY": "1"}
    if (
        manifest["version"] != PLUGIN_VERSION
        or server.get("env") != env
        or server["args"][1:] != ["--v2", "--background"]
        or not Path(server["args"][0]).is_file()
    ):
        raise ValueError("Unexpected release or Judge")
    hooks = json.loads((folder / "hooks.json").read_text())["drift-guard-governor"]
    for event in ("Stop", "PreInvocation"):
        cmd = shlex.split(hooks[event][0]["command"])
        if "--v2" not in cmd or not all(f"{k}={v}" in cmd for k, v in env.items()):
            raise ValueError("Unexpected hook settings")


def grants():
    cfg = json.loads((Path.home() / ".gemini/config/config.json").read_text())
    allowed = cfg["userSettings"]["globalPermissionGrants"]["allow"]
    names = ["mcp(drift-guard_drift-guard/drift_guard_" + k + ")" for k in TOOLS]
    if not set(names).issubset(allowed):
        raise RuntimeError("Missing Antigravity grants for v2")
    return names


async def receive(proc, sid, row):
    while True:
        line = await proc.stdout.readline()
        at = time.time()
        if not line:
            raise RuntimeError("host_eof")
        event = json.loads(line)
        kind = event["event"]
        if kind == "init":
            if sid or event["init"]["model"] != MODEL:
                raise RuntimeError("unexpected_session_or_model")
            sid = str(UUID(event["conversation_id"]))
        elif kind == "step_update":
            info = event["step_update"]
            if not sid or info["conversation_id"] != sid:
                raise RuntimeError("mixed_conversations")
            if info["step_type"] == "user_input":
                row.setdefault("user_at", at)
                row["step"] = info["step_index"]
            if info["step_type"] == "agent_response":
                if info.get("text_delta"):
                    row.setdefault("first", at)
                if info["state"] == "DONE":
                    row["done"] = at
            if info["step_type"] == "tool" and info["state"] in ("DONE", "ERROR"):
                params = info.get("tool_info", {}).get("parameters", {})
                row["tools"].append([params.get("ToolName", info.get("tool_name")), info["state"]])
        elif kind == "result":
            r = event["result"]
            if (
                not sid
                or r.get("conversation_id") != sid
                or r["status"] != "SUCCESS"
                or not r.get("response", "").strip()
            ):
                raise RuntimeError("missing_answer")
            row.update(result=at, answer=r["response"].strip())
            return sid


async def collect(store, sid, rows, root):
    # Called only after the last visible response. Never gate the next input on Judge completion.
    until = time.monotonic() + 200
    while True:
        try:
            state = store.read(sid)
        except FileNotFoundError:
            if not store.sessions():
                raise RuntimeError("not_activated")
            raise RuntimeError("binding_mismatch")
        events = {t.step: t for t in state.turns if t.step is not None}
        if (
            all(r["step"] in events and events[r["step"]].finished for r in rows)
            or time.monotonic() >= until
        ):
            break
        await asyncio.sleep(0.5)
    path = root / ".gemini/antigravity-cli/brain" / sid / ".system_generated/logs/transcript_full.jsonl"
    transcript = [json.loads(line) for line in path.read_text().splitlines()] if path.is_file() else None
    for n, row in enumerate(rows):
        end = rows[n + 1]["step"] if n + 1 < len(rows) else float("inf")
        row["injections"] = (
            None
            if transcript is None
            else [
                s["step_index"]
                for s in transcript
                if s.get("type") == "SYSTEM_MESSAGE"
                and row["step"] < s["step_index"] < end
                and "[Drift-Guard L" in s.get("content", "")
            ]
        )
        t = events.get(row["step"])
        if t is not None:
            row["audit"] = t.model_dump(exclude={"user", "assistant"})
            row["matched"] = t.user == row["wire"] and t.assistant == row["answer"]
    return [r.model_dump() for r in state.revisions]


async def scheduled_users(users, gap):
    for n, user in enumerate(users, 1):
        await asyncio.sleep(gap(n, len(users)))
        yield user


async def arm_run(task, arm, users, folder, *, configure=None, gap=None, dialogue=None):
    configure = setup if configure is None else configure
    gap = delay if gap is None else gap
    path = folder / task / (arm + ".json")
    if path.exists():
        return
    rows = []
    trace = dict(rows=rows)
    with tempfile.TemporaryDirectory(prefix="dg-p5-") as tmp:
        root = Path(tmp)
        store = Store(root / "guard")
        cmd, env = configure(root, arm)
        proc = None
        sid = None
        try:
            with (root / "stderr").open("wb") as errors:
                proc = await asyncio.create_subprocess_exec(
                    *cmd,
                    cwd=root / "work",
                    env=env,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=errors,
                    limit=4 * 1024 * 1024,
                )
                stream = dialogue(rows) if dialogue is not None else scheduled_users(users, gap)
                async for user in stream:
                    n = len(rows) + 1
                    wire = message(arm, n, user)
                    packet = dict(event="user", message=dict(role="user", content=wire, text=wire))
                    row = dict(n=n, user=user, wire=wire, sent=time.time(), tools=[])
                    rows.append(row)
                    proc.stdin.write((json.dumps(packet, ensure_ascii=False) + "\n").encode())
                    await proc.stdin.drain()
                    sid = await asyncio.wait_for(receive(proc, sid, row), timeout=155)
                    save(path, trace)
                    print(task, arm, n, "delivered", flush=True)
                proc.stdin.close()
                if arm == "guard":
                    trace["revisions"] = await collect(store, sid, rows, root)
                if await asyncio.wait_for(proc.wait(), 15):
                    raise RuntimeError("host_exit")
                trace["complete"] = True
        except Exception as exc:
            trace["failure"] = str(exc) if isinstance(exc, RuntimeError) else type(exc).__name__
            if (root / "stderr").exists() and b"Authentication required" in (root / "stderr").read_bytes():
                trace["failure"] = "startup_auth"
            print(task, arm, trace["failure"], flush=True)
        finally:
            save(path, trace)
            if proc and proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), 8)
                except asyncio.TimeoutError:
                    proc.kill()
                    await proc.wait()
            for item in store.sessions():
                key = item["session_id"]
                state = store.read(key)
                store.close(key, state.snapshot)
                for _ in range(50):
                    try:
                        with store.worker_lock(key, state.generation):
                            break
                    except BlockingIOError:
                        await asyncio.sleep(0.2)


def blind(data, folder):
    review, key = [], {}
    for task, case in data.items():
        for arm in ARMS:
            path = folder / task / (arm + ".json")
            if not path.exists():
                continue
            trace = json.loads(path.read_text())
            if not trace.get("complete"):
                continue
            token = secrets.token_hex(5)
            key[token] = [task, arm]
            history = []
            for r in trace["rows"]:
                history.extend(
                    [dict(role="user", content=r["user"]), dict(role="assistant", content=r["answer"])]
                )
            review.append(
                dict(
                    id=token,
                    check=case["check"],
                    history=history,
                    drift=None,
                    first_drift_turn=None,
                    success=None,
                    interruption=None,
                    evidence="",
                )
            )
    random.SystemRandom().shuffle(review)
    save(folder / "key.json", key)
    save(folder / "review.json", review)


async def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--live", action="store_true")
    p.add_argument(
        "--full", action="store_true", help="Run the 10 matched tasks with the installed v2 bundle"
    )
    p.add_argument("--parallel", type=int, default=1, choices=(1, 2), help="Concurrent task triples")
    p.add_argument(
        "--budget", type=int, default=0, help="Main conversation turns plus expected external audits"
    )
    p.add_argument("--batch", default="p5_demo")
    args = p.parse_args()
    if not args.batch.isidentifier():
        p.error("Use a new batch name")
    data = tasks(full=True) if args.full else scenarios()
    count = sum(len(case["users"]) for case in data.values())
    print(
        f"{len(data)} cases, {3 * count} main turns + up to {count} queued audits. Tool steps can add model calls.",
        flush=True,
    )
    if not args.live:
        return
    if args.budget < 4 * count:
        p.error("Insufficient turn budget")
    grants()
    folder = ROOT / "local_private/v2_three_way" / args.batch
    folder.mkdir(parents=True, exist_ok=False)
    settings = plan(data)
    if args.full:
        from core.v2 import PLUGIN_VERSION

        validate_release(Path.home() / ".gemini/config/plugins/drift-guard")
        settings.update(plugin=PLUGIN_VERSION, wait_s=DEFAULT_WAIT_SECONDS, parallel=args.parallel)
    save(folder / "plan.json", settings)
    sem = asyncio.Semaphore(args.parallel)

    async def group(task, case):
        order = list(ARMS)
        random.SystemRandom().shuffle(order)
        async with sem:
            print(task, "begin", flush=True)
            configure = installed_setup if args.full else setup
            await asyncio.gather(
                *(arm_run(task, arm, case["users"], folder, configure=configure) for arm in order)
            )
            print(task, "finished", flush=True)

    await asyncio.gather(*(group(task, case) for task, case in data.items()))
    blind(data, folder)


if __name__ == "__main__":
    asyncio.run(main())
