"""Project-local Codex hooks. No transcript scanning, MCP calls or automatic opt-in."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys
import time

STARTED = time.monotonic()
ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

OPEN = "DG 开启"
CLOSE = "DG 关闭"
STATUS = "DG 状态"
REVIEW = "DG 复盘"
COMMANDS = {OPEN, CLOSE, STATUS, REVIEW}
EVENTS = {"UserPromptSubmit": 15, "Stop": 5, "Interrupt": 3}
CONTROL = "这是当前会话的 DG 控制命令，已由本机 Hook 处理。请仅转述下面的状态，不调用工具或旧版立场守护技能。\n"


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()


def extra(text):
    return {
        "hookSpecificOutput": {
            "hookEventName": "UserPromptSubmit",
            "additionalContext": text,
        }
    }


def session_key(project, session):
    return "personal-" + digest(str(project) + "\0" + session)


def status(state):
    if not state:
        return "DG 未开启。本对话还没有守护记录。单独发送 DG 开启 可启用。"
    jobs = [t for t in state.turns if t.status != "decision"]
    completed = [t.turn for t in jobs if t.verdict is not None]
    failures = [t.turn for t in jobs if t.status == "failed"]
    waiting = sum(t.status in ("running", "pending") for t in jobs)
    stale = sum(t.status == "stale" for t in jobs)
    info = "DG 已开启" if state.enabled else "DG 已关闭"
    info += f"（本对话，GPT-6.2 Sol Low）。已记录 {len(jobs)} 轮审计，完成 {len(completed)}，等待 {waiting}，失败 {len(failures)}，失效 {stale}。"
    if failures:
        info += f"最近失败在第 {failures[-1]} 条记录，"
        info += (
            "此后已有新判决。"
            if completed and completed[-1] > failures[-1]
            else "此后尚无成功判决。"
        )
    elif not jobs:
        info += "尚未验证实际模型请求。"
    if state.enabled:
        info += "单独发送 DG 关闭 可停用。"
    return info + " 发送 DG 复盘 查看本机记录。"


def close(store, sid):
    # The caller holds the pair lock. Only an existing worker can advance the snapshot.
    while True:
        state = store.read(sid)
        if (
            not state.enabled
            or store.close(sid, state.snapshot).get("status") != "stale"
        ):
            return


def process(packet, project, store, dispatch, *, deadline, available=True):
    from core.store import _atomic_write_json
    from core.v2.policy import render

    event = packet.get("hook_event_name")
    session, turn, cwd = (packet.get(k) for k in ("session_id", "turn_id", "cwd"))
    if (
        event not in EVENTS
        or packet.get("agent_id")
        or packet.get("agent_type")
        or not all(isinstance(v, str) and v.strip() for v in (session, turn, cwd))
        or not Path(cwd).is_absolute()
        or Path(cwd).resolve() != project
    ):
        return {}
    sid = session_key(project, session)
    key = digest(turn)
    text = packet.get("prompt")
    cmd = text.strip() if event == "UserPromptSubmit" and isinstance(text, str) else ""
    # Inactive ordinary turns have no per-thread filesystem writes.
    if not store.files.exists(digest(sid)) and cmd not in COMMANDS:
        return {}
    # A recap reads one atomically published snapshot, never waits on the Judge
    # and never joins the pairing or one-shot claim paths.
    if cmd == REVIEW:
        from adapters.personal_review import reply

        try:
            snapshot = store.read(sid)
        except FileNotFoundError:
            snapshot = None
        return extra(CONTROL + reply(snapshot, store.files.sessions_dir.parent.parent))
    pair = store.files.hook_state_dir / (sid + ".pair")
    with store.files.lock(sid + "-pair"):
        try:
            state = store.read(sid)
        except FileNotFoundError:
            state = None
        if cmd == STATUS:
            return extra(CONTROL + status(state))
        record = json.loads(pair.read_text()) if pair.exists() else {}
        seen = record.get("seen", [])
        if event == "UserPromptSubmit":
            if cmd == CLOSE:
                if state and state.enabled:
                    close(store, sid)
                if pair.exists():
                    _atomic_write_json(pair, dict(seen=seen))
                return extra(
                    CONTROL + "DG 已关闭。已保存的账本保留，之前已发出的请求无法撤回。"
                )
            if key in seen:
                return {}
            if cmd == OPEN:
                if not available:
                    return extra(
                        CONTROL
                        + "检测不到安装时的 Codex CLI，无法开启新审计。请检查安装和登录状态。"
                    )
                if state and state.enabled:
                    return extra(CONTROL + status(state))
                _atomic_write_json(pair, dict(seen=seen + [key]))
                store.start(sid)
                return extra(
                    CONTROL
                    + "DG 已为本对话开启。从下一轮起，问答、近期历史和有效记忆将交给 Codex CLI 的 GPT-6.2 Sol Low 复核，消耗账号额度并在本机保存。发送 DG 状态 查看进度，DG 复盘 在本机生成含对话原文的报告，DG 关闭 停用。"
                )
            if not state or not state.enabled:
                return {}
            # Superseding input invalidates an unfinished pair. Commands are never audited.
            if not cmd:
                _atomic_write_json(pair, dict(seen=seen))
                return {}
            _atomic_write_json(
                pair,
                dict(
                    seen=seen + [key],
                    key=key,
                    user=text.strip(),
                    generation=state.generation,
                    step=len(state.turns) + 1,
                ),
            )
        else:
            if (
                not state
                or not state.enabled
                or record.get("key") != key
                or record.get("generation") != state.generation
            ):
                return {}
            answer = packet.get("last_assistant_message")
            if (
                event == "Interrupt"
                or packet.get("stop_hook_active") is not False
                or not isinstance(answer, str)
                or not answer.strip()
            ):
                _atomic_write_json(pair, dict(seen=seen))
                return {}
            job = store.enqueue(
                sid,
                record["user"],
                answer.strip(),
                step=record["step"],
                generation=state.generation,
            )
            _atomic_write_json(pair, dict(seen=seen))
            if job:
                dispatch(store, sid, state.generation)
            return {}
    # Never hold the pairing lock while the previous audit runs. Recheck on delivery.
    plan = store.before_reply(sid, deadline)
    if not plan:
        return {}
    with store.files.lock(sid + "-pair"):
        current = store.read(sid)
        if (
            not current.enabled
            or current.generation != state.generation
            or not pair.exists()
            or json.loads(pair.read_text()).get("key") != key
        ):
            return {}
        return extra(render(plan))


def main():
    os.umask(0o077)
    parser = argparse.ArgumentParser()
    parser.add_argument("--project", required=True, type=Path)
    parser.add_argument("--data", required=True, type=Path)
    parser.add_argument("--cli", required=True, type=Path)
    opts = parser.parse_args()
    data = opts.data
    if os.getenv("DRIFT_GUARD_IN_HOOK") == "1" or not (data / "installed").is_file():
        return {}
    packet = json.load(sys.stdin)
    if packet.get("hook_event_name") not in EVENTS:
        return {}
    # Skip the worker imports and avoid all ledger creation until a command
    # or a previously opened session needs attention.
    session = packet.get("session_id")
    if not isinstance(session, str) or not session.strip():
        return {}
    text = packet.get("prompt")
    control = (
        packet.get("hook_event_name") == "UserPromptSubmit"
        and isinstance(text, str)
        and text.strip() in COMMANDS
    )
    file = (
        data
        / "v2"
        / "sessions"
        / (digest(session_key(opts.project, session)) + ".json")
    )
    if not control and not file.is_file():
        return {}
    os.environ.update(
        DRIFT_GUARD_HOME=str(data),
        DRIFT_GUARD_CODEX_PERSONAL="1",
        DRIFT_GUARD_SOURCE_MEMORY="1",
        DRIFT_GUARD_CODEX_BINARY=str(opts.cli),
        PATH=str(opts.cli.parent) + os.pathsep + os.environ.get("PATH", ""),
    )
    from core.v2 import DEFAULT_WAIT_SECONDS
    from core.v2.store import Store
    from adapters.codex_sol import dispatch

    return process(
        packet,
        opts.project,
        Store(data),
        dispatch,
        deadline=STARTED + min(14, DEFAULT_WAIT_SECONDS),
        available=opts.cli.is_file() and os.access(opts.cli, os.X_OK),
    )


def run_hook():
    try:
        result = main()
    except Exception as exc:
        print("DG personal hook failed: " + type(exc).__name__, file=sys.stderr)
        result = {
            "systemMessage": "DG 本次处理失败，守护状态未确认。请检查安装或暂停项目守护。"
        }
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    run_hook()
