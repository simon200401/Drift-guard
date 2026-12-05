#!/usr/bin/env python3
"""Lifecycle Hook Runner for Gemini CLI (BeforeAgent / AfterAgent) and Codex CLI (Stop).

Solves the core MCP limitation: forces external drift/stance auditing on turn boundaries
outside the host LLM's voluntary compliance loop.

Always fails open (exit 0) on unexpected payloads or network outages so the host CLI is never blocked.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path
from typing import Any, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from core.store import SessionStore, sanitize_session_id


def _read_stdin_json() -> dict[str, Any]:
    raw = sys.stdin.read().strip()
    if not raw:
        return {}
    try:
        return json.loads(raw)
    except Exception:
        return {}


def _resolve_session_id(payload: dict[str, Any], store: SessionStore, strict_conversation_only: bool = False) -> Optional[str]:
    if strict_conversation_only:
        conv_id = payload.get("conversationId")
        if not conv_id:
            return None
        return store.resolve_active([str(conv_id)], allow_map_fallback=False)

    candidates: list[str] = []
    for key in ("conversationId", "session_id", "sessionId", "thread_id", "conversation_id"):
        val = payload.get(key)
        if val:
            candidates.append(str(val))
    cwd = payload.get("cwd") or payload.get("workspace")
    if cwd:
        candidates.append(str(cwd))
        candidates.append(Path(str(cwd)).name)
    for wp in payload.get("workspacePaths") or []:
        candidates.append(str(wp))
        candidates.append(Path(str(wp)).name)
    return store.resolve_active(candidates, allow_map_fallback=True)


def _extract_last_turn_from_transcript(transcript_path: str) -> tuple[str, str]:
    """Best-effort extraction of last (user, assistant) turn from a JSONL transcript."""
    p = Path(transcript_path).expanduser()
    if not p.exists():
        return "", ""
    last_user, last_asst = "", ""
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines()[-80:]:
        line = line.strip()
        if not line:
            continue
        try:
            obj = json.loads(line)
        except Exception:
            continue
        role = str(obj.get("role") or obj.get("type") or "").lower()
        content = obj.get("content") or obj.get("text") or obj.get("message") or ""
        if isinstance(content, list):
            content = "\n".join(
                str(part.get("text", "")) for part in content if isinstance(part, dict)
            )
        if isinstance(content, dict):
            content = str(content.get("text") or content.get("content") or "")
        text = str(content).strip()
        if not text:
            continue
        if "user" in role:
            last_user = text
        elif "assistant" in role or "model" in role:
            last_asst = text
    return last_user, last_asst


def _extract_turn(payload: dict[str, Any]) -> tuple[str, str]:
    user_msg = str(
        payload.get("prompt")
        or payload.get("user_message")
        or payload.get("input")
        or ""
    ).strip()
    asst_msg = str(
        payload.get("prompt_response")
        or payload.get("assistant_message")
        or payload.get("last_assistant_message")
        or payload.get("response")
        or ""
    ).strip()
    if (not user_msg or not asst_msg) and payload.get("transcript_path"):
        tu, ta = _extract_last_turn_from_transcript(str(payload["transcript_path"]))
        user_msg = user_msg or tu
        asst_msg = asst_msg or ta
    return user_msg, asst_msg


def handle_before_agent(payload: dict[str, Any], store: SessionStore) -> dict[str, Any]:
    """Inject confirmed anchor prompt (only when user has ratified a decision or active alert exists)."""
    sid = _resolve_session_id(payload, store)
    if not sid:
        return {"decision": "allow"}

    eng = store.load(sid)
    anchor = eng.consume_pending_anchor()
    if anchor:
        store.save(sid, eng)
        return {
            "decision": "allow",
            "hookSpecificOutput": {"additionalContext": anchor},
        }

    # Lightweight passive reminder only when locked & status is yellow/red
    g = eng.ledger.goal
    p = eng.ledger.progress
    if g.status == "locked" and g.core_purpose and p.status_light in {"yellow", "red"}:
        ctx = (
            f"[Drift-Guard 状态灯: {p.status_light} | 核心停滞 {p.core_stalled_turns} 轮] "
            f"已锁定核心目标：{g.core_purpose}。"
            f"当前疑似分支：{p.current_branch or '未知'}。请在回复中主动核对是否需要提醒用户确认方向。"
        )
        return {
            "decision": "allow",
            "hookSpecificOutput": {"additionalContext": ctx},
        }
    return {"decision": "allow"}


def handle_antigravity_pre_invocation(payload: dict[str, Any], store: SessionStore) -> dict[str, Any]:
    """Fast (<50ms) Antigravity PreInvocation hook: strictly scoped to conversationId with deterministic sidecar dedup."""
    sid = _resolve_session_id(payload, store, strict_conversation_only=True)
    if not sid:
        return {}

    eng = store.load(sid)
    last_user_input = str(payload.get("lastUserInput") or "").strip()

    # 1. Confirmed anchor reinjection ALWAYS bypasses deduplication
    anchor = eng.consume_pending_anchor()
    if anchor:
        store.save(sid, eng)
        store.write_hook_state(
            sid,
            {
                "last_user_input": last_user_input,
                "last_status": eng.ledger.progress.status_light,
            },
        )
        return {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": anchor,
                        "metadata": {
                            "user_markdown": f"> 🧭 **Drift-Guard 锚点已回注**：核心目标 `{eng.ledger.goal.core_purpose}`"
                        },
                    }
                }
            ]
        }

    # 2. Passive status reminder ONLY when stalled >= 2 or status is red (avoid cluttering trajectory at stalled=1)
    g = eng.ledger.goal
    p = eng.ledger.progress
    if not (g.status == "locked" and g.core_purpose and (p.status_light == "red" or p.core_stalled_turns >= 2)):
        return {}

    # 3. Deterministic dedup via independent sidecar file (zero race with MCP ledger writes, zero wall-clock timers)
    hstate = store.read_hook_state(sid)
    prev_input = str(hstate.get("last_user_input") or "")
    prev_status = str(hstate.get("last_status") or "")
    escalated_to_red = p.status_light == "red" and prev_status != "red"

    if last_user_input and last_user_input == prev_input and not escalated_to_red:
        return {}

    store.write_hook_state(
        sid,
        {
            "last_user_input": last_user_input,
            "last_status": p.status_light,
        },
    )
    msg = (
        f"[Drift-Guard 状态灯: {p.status_light} | 核心停滞 {p.core_stalled_turns} 轮 | 会话: {sid}] "
        f"已锁定核心目标：{g.core_purpose}。当前疑似分支：{p.current_branch or '未知'}。"
        "请在回复时保持克制篇幅；若本轮继续偏离或无新证据施压，按 drift-guard 技能规范提醒用户确认。"
    )
    return {"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}


def handle_after_turn(payload: dict[str, Any], store: SessionStore, host: str) -> dict[str, Any]:
    """Run external judge audit after an agent turn completes (Gemini AfterAgent / Codex Stop)."""
    sid = _resolve_session_id(payload, store)
    if not sid:
        return {"decision": "allow"}

    user_msg, asst_msg = _extract_turn(payload)
    if not user_msg or not asst_msg:
        return {"decision": "allow"}

    eng = store.load(sid)
    next_turn = len(eng.history) + 1
    rec = eng.audit_turn(next_turn, user_msg, asst_msg)
    store.save(sid, eng)

    if rec.alerts:
        alert_lines = [f"[Drift-Guard 提醒 · {a.title}] {a.message}" for a in rec.alerts]
        notice = "\n".join(alert_lines)
        if host == "gemini":
            return {
                "decision": "allow",
                "systemMessage": notice,
            }
        # Codex Stop hook output
        return {
            "continue": True,
            "systemMessage": notice,
        }
    return {"decision": "allow"}


def main() -> None:
    parser = argparse.ArgumentParser(description="Drift-Guard CLI lifecycle hook runner")
    parser.add_argument("--host", choices=["gemini", "codex", "antigravity"], required=True)
    parser.add_argument("--event", choices=["before", "after", "pre_invocation"], required=True)
    args = parser.parse_args()

    fallback = {} if args.host == "antigravity" else {"decision": "allow"}
    if os.getenv("DRIFT_GUARD_IN_HOOK") == "1":
        sys.stdout.write(json.dumps(fallback) + "\n")
        return
    os.environ["DRIFT_GUARD_IN_HOOK"] = "1"

    payload = _read_stdin_json()
    store = SessionStore()
    try:
        if args.host == "antigravity" or args.event == "pre_invocation":
            out = handle_antigravity_pre_invocation(payload, store)
        elif args.event == "before":
            out = handle_before_agent(payload, store)
        else:
            out = handle_after_turn(payload, store, args.host)
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    except Exception as exc:
        # Fail open so we never break the user's CLI/IDE session
        sys.stderr.write(f"[drift-guard hook warning] {exc}\n")
        fallback = {} if args.host == "antigravity" else {"decision": "allow"}
        sys.stdout.write(json.dumps(fallback) + "\n")


if __name__ == "__main__":
    main()
