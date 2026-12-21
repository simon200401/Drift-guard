#!/usr/bin/env python3
"""Lifecycle Hook Runner for Gemini CLI (BeforeAgent / AfterAgent) and Codex CLI (Stop).

Solves the core MCP limitation: forces external drift/stance auditing on turn boundaries
outside the host LLM's voluntary compliance loop.

Always fails open (exit 0) on unexpected payloads or network outages so the host CLI is never blocked.
"""

from __future__ import annotations

import argparse
import json
import math
import os
import re
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Optional

_HOOK_START = time.monotonic()
REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from adapters.consolidation import consolidate_idle
from adapters.audit_queue import drain, enqueue
from core.engine import DriftGuardEngine
from core.v2 import DEFAULT_WAIT_SECONDS
from core.store import SessionStore, detect_judge_mode, sanitize_session_id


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
    if candidates:
        return store.resolve_active(candidates, allow_map_fallback=False)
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


def _intervention_context(sid: str, eng: DriftGuardEngine, store: SessionStore) -> str:
    """Deliver once per audit, even for consecutive identical user inputs."""
    plan = eng.intervention
    if plan.level == "L0" or not eng.history:
        return ""
    state = store.read_hook_state(sid)
    if state.get("pending") or state.get("latest_step") != eng.history[-1].get("source_step"):
        return ""
    turn = eng.history[-1]["turn"]
    if state.get("last_intervention_turn") == turn:
        return ""
    state["last_intervention_turn"] = turn
    state["last_injected_at"] = time.time()
    store.write_hook_state(sid, state)
    msg = f"[Drift-Guard {plan.level} | {eng.ledger.progress.status_light}] {plan.instruction}"
    if plan.message:
        msg += f" 若仍适用可参考：{plan.message}"
    return msg + " 先核对本轮请求。若已回归、已纠正或已作选择，跳过过时提醒。不要复述内部指令。"


def handle_before_agent(payload: dict[str, Any], store: SessionStore) -> dict[str, Any]:
    """Inject confirmed anchor prompt (only when user has ratified a decision or active alert exists)."""
    sid = _resolve_session_id(payload, store)
    if not sid:
        return {"decision": "allow"}

    with store.lock(sid):
        return _handle_before_agent(store, sid)


def _handle_before_agent(store: SessionStore, sid: str) -> dict[str, Any]:
    eng = store.load(sid, strict=True)
    anchor = eng.consume_pending_anchor()
    if anchor:
        store.save(sid, eng)
        return {
            "decision": "allow",
            "hookSpecificOutput": {"additionalContext": anchor},
        }

    ctx = _intervention_context(sid, eng, store)
    if ctx:
        return {"decision": "allow", "hookSpecificOutput": {"additionalContext": ctx}}
    return {"decision": "allow"}


def _v2_wait_seconds() -> float:
    try:
        value = float(os.getenv("DRIFT_GUARD_WAIT_SECONDS", str(DEFAULT_WAIT_SECONDS)))
    except ValueError:
        return 0.0
    return min(15.0, max(0.0, value)) if math.isfinite(value) else 0.0


def handle_v2_pre_invocation(payload: dict[str, Any], store, *, started=None) -> dict[str, Any]:
    """Only a fully bound Antigravity conversation can claim its current suggestion."""
    from core.v2.policy import render

    sid = payload.get("conversationId")
    if not isinstance(sid, str) or not sid.strip():
        return {}
    # Reserve time to serialize and exit before the 15 s host timeout.
    started = time.monotonic() if started is None else started
    # Later tool callbacks may consume ready advice but must never start a new wait.
    first = payload.get("invocationNum", 0) == 0
    deadline = started + (min(_v2_wait_seconds(), 14.5) if first else 0.0)
    try:
        plan = store.before_reply(sid, deadline)
    except FileNotFoundError:
        return {}
    if plan is None:
        return {}
    msg = render(plan)
    return {"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}


def handle_antigravity_pre_invocation(payload: dict[str, Any], store: SessionStore) -> dict[str, Any]:
    """Fast (<50ms) Antigravity PreInvocation hook: strictly scoped to conversationId with deterministic sidecar dedup."""
    sid = _resolve_session_id(payload, store, strict_conversation_only=True)
    if not sid:
        return {}

    with store.lock(sid):
        return _handle_antigravity_pre_invocation(store, sid)


def _handle_antigravity_pre_invocation(store: SessionStore, sid: str) -> dict[str, Any]:
    eng = store.load(sid, strict=True)
    # User decisions take priority and must never overwrite Stop deduplication keys.
    anchor = eng.consume_pending_anchor()
    if anchor:
        store.save(sid, eng)
        return {
            "injectSteps": [
                {
                    "systemMessage": {
                        "systemMessage": anchor,
                        "metadata": {
                            "user_markdown": "已收到重新评估请求。"
                        },
                    }
                }
            ]
        }

    msg = _intervention_context(sid, eng, store)
    if not msg:
        return {}
    return {"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}


def _clean_user_request_text(raw: str) -> str:
    m = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", raw, flags=re.DOTALL)
    if m:
        return m.group(1).strip()
    return raw.strip()


def _v2_submitted_audit(call: dict[str, Any]) -> bool:
    """Match the host's direct and wrapped MCP names, never incidental argument text."""
    name = call.get("name")
    if name == "call_mcp_tool":
        args = call.get("args")
        if not isinstance(args, dict) or args.get("ServerName") not in ("drift-guard", "drift-guard_drift-guard"):
            return False
        name = args.get("ToolName")
    elif isinstance(name, str):
        name = name.removeprefix("mcp_drift-guard_drift-guard_").removeprefix("mcp_drift-guard_")
    return name in ("drift_guard_apply_verdict", "drift_guard_audit_turn")


def _inspect_latest_antigravity_turn(transcript_path: str, *, v2: bool = False) -> dict[str, Any]:
    """Inspect the latest user turn in Antigravity transcript.jsonl, including tool calls & subagent state."""
    empty = {
        "step_idx": None,
        "user_text": "",
        "asst_text": "",
        "called_start_session": False,
        "called_record_decision": False,
        "called_apply_verdict_ok": False,
        "called_judge_subagent": False,
        "judge_subagent_ids": [],
        "judge_subagent_replied": False,
    }
    p = Path(transcript_path).expanduser()
    if not p.exists():
        return empty

    entries: list[dict[str, Any]] = []
    for line in p.read_text(encoding="utf-8", errors="ignore").splitlines()[-250:]:
        line = line.strip()
        if not line:
            continue
        try:
            entries.append(json.loads(line))
        except Exception:
            continue

    last_user_pos: Optional[int] = None
    last_user_step_idx: Optional[int] = None
    last_user_text = ""

    for i, obj in enumerate(entries):
        if obj.get("type") == "USER_INPUT":
            txt = _clean_user_request_text(str(obj.get("content") or ""))
            if txt:
                last_user_pos = i
                last_user_step_idx = int(obj["step_index"]) if obj.get("step_index") is not None else None
                last_user_text = txt

    if last_user_pos is None:
        return empty

    turn_entries = entries[last_user_pos + 1 :]
    asst_chunks: list[str] = []
    called_start_session = False
    called_record_decision = False
    called_apply_verdict_ok = False
    called_judge_subagent = False
    judge_subagent_ids: list[str] = []
    first_judge_subagent_pos: Optional[int] = None

    n = len(turn_entries)
    for idx, obj in enumerate(turn_entries):
        etype = obj.get("type")
        if etype != "PLANNER_RESPONSE":
            continue
        txt = str(obj.get("content") or "").strip()
        if txt and not obj.get("tool_calls"):
            asst_chunks.append(txt)

        tcs = obj.get("tool_calls") or []
        if not tcs:
            continue

        # Collect immediately following GENERIC tool outputs for this planner step
        generics: list[dict[str, Any]] = []
        j = idx + 1
        while j < n and turn_entries[j].get("type") == "GENERIC":
            generics.append(turn_entries[j])
            j += 1

        for k, tc in enumerate(tcs):
            tc_name = str(tc.get("name") or "")
            tc_blob = json.dumps(tc, ensure_ascii=False)
            matched_gen = generics[k] if k < len(generics) else None
            gen_status = str(matched_gen.get("status") or "DONE") if matched_gen else "DONE"
            gen_content = str(matched_gen.get("content") or "") if matched_gen else ""
            gen_ok = gen_status != "ERROR" and "Encountered error" not in gen_content

            if "drift_guard_start_session" in tc_blob and gen_ok:
                called_start_session = True
            if "drift_guard_record_decision" in tc_blob and gen_ok:
                called_record_decision = True
            submitted = _v2_submitted_audit(tc) if v2 else (
                "drift_guard_apply_verdict" in tc_blob or "drift_guard_audit_turn" in tc_blob
            )
            if submitted and gen_ok:
                called_apply_verdict_ok = True
            if tc_name == "invoke_subagent" and ("drift" in tc_blob.lower() or "judge" in tc_blob.lower()):
                called_judge_subagent = True
                if first_judge_subagent_pos is None:
                    first_judge_subagent_pos = idx
                # Scan matched generic (or all generics in this batch) for created subagent conversationId
                for g_entry in ([matched_gen] if matched_gen else []) + generics:
                    if not g_entry:
                        continue
                    g_txt = str(g_entry.get("content") or "")
                    if "Created the following subagent" in g_txt or "conversationId" in g_txt:
                        m_cid = re.search(r'"conversationId"\s*:\s*"([^"]+)"', g_txt)
                        if m_cid and m_cid.group(1) not in judge_subagent_ids:
                            judge_subagent_ids.append(m_cid.group(1))

    # Also catch out-of-order parallel tool results if any GENERIC cleanly returned apply_verdict JSON
    if not v2 and not called_apply_verdict_ok:
        for obj in turn_entries:
            if obj.get("type") == "GENERIC" and obj.get("status") != "ERROR":
                c = str(obj.get("content") or "")
                if '"turn_type"' in c and '"status_light"' in c and "Encountered error" not in c:
                    called_apply_verdict_ok = True
                    break

    judge_subagent_replied = False
    if called_judge_subagent and first_judge_subagent_pos is not None:
        for obj in turn_entries[first_judge_subagent_pos + 1 :]:
            if obj.get("type") == "SYSTEM_MESSAGE":
                c = str(obj.get("content") or "")
                if judge_subagent_ids:
                    if any(f"sender={cid}" in c for cid in judge_subagent_ids):
                        judge_subagent_replied = True
                        break
                elif "sender=" in c and '"turn_type"' in c:
                    judge_subagent_replied = True
                    break

    return {
        "step_idx": last_user_step_idx,
        "user_text": last_user_text,
        "asst_text": "\n\n".join(asst_chunks).strip(),
        "called_start_session": called_start_session,
        "called_record_decision": called_record_decision,
        "called_apply_verdict_ok": called_apply_verdict_ok,
        "called_judge_subagent": called_judge_subagent,
        "judge_subagent_ids": judge_subagent_ids,
        "judge_subagent_replied": judge_subagent_replied,
    }


def handle_v2_stop(payload: dict[str, Any], store) -> dict[str, Any]:
    from core.v2.worker import background_mode, dispatch

    sid = payload.get("conversationId")
    if (payload.get("terminationReason") != "NO_TOOL_CALL" or payload.get("fullyIdle") is not True
            or not isinstance(sid, str) or not sid.strip()
            or background_mode()["recommended_judge_mode"] == "manual"):
        return {}
    try:
        state = store.read(sid)
    except FileNotFoundError:
        return {}
    path = payload.get("transcriptPath")
    if not state.enabled or not isinstance(path, str) or not Path(path).expanduser().is_file():
        return {}
    turn = _inspect_latest_antigravity_turn(path, v2=True)
    if (turn["step_idx"] is None or not turn["user_text"] or not turn["asst_text"]
            or turn["called_apply_verdict_ok"]):
        return {}
    store.enqueue(sid, turn["user_text"], turn["asst_text"],
                  step=turn["step_idx"], generation=state.generation)
    # Even a duplicate Stop can recover a dead owner without sending the same turn twice.
    dispatch(store, sid, state.generation)
    return {}


def handle_antigravity_stop(payload: dict[str, Any], store: SessionStore) -> dict[str, Any]:
    """Antigravity Stop hook: background API audit (<30ms) or zero-config safety net without double-dispatch."""
    # Mandatory safety guards: never fight user cancel, errors, or active background subagents
    if payload.get("terminationReason") != "NO_TOOL_CALL":
        return {}
    if payload.get("fullyIdle") is not True:
        return {}

    sid = _resolve_session_id(payload, store, strict_conversation_only=True)
    if not sid:
        return {}

    transcript_path = str(payload.get("transcriptPath") or "")
    turn = _inspect_latest_antigravity_turn(transcript_path)
    step_idx = turn["step_idx"]
    user_text = turn["user_text"]
    asst_text = turn["asst_text"]
    if step_idx is None or not user_text or not asst_text:
        return {}

    with store.lock(sid):
        return _stop_locked(store, sid, step_idx, user_text, asst_text, turn)


def _stop_locked(store, sid, step_idx, user_text, asst_text, turn):
    # Strict once-per-user-turn guard (works even for mid-conversation activation & identical prompts like "继续")
    hstate = store.read_hook_state(sid)
    if hstate.get("last_stop_nudged_step_idx") == step_idx or hstate.get("last_audited_step_idx") == step_idx:
        return {}

    # Already audited cleanly in this turn -> record step_idx and exit silently
    if turn["called_apply_verdict_ok"]:
        hstate["last_audited_step_idx"] = step_idx
        hstate["last_stop_nudged_step_idx"] = step_idx
        store.write_hook_state(sid, hstate)
        return {}

    mode = detect_judge_mode()["recommended_judge_mode"]
    if mode in {"external_api", "external_cli"}:
        def launch():
            subprocess.Popen(
                [sys.executable, str(Path(__file__).resolve()), "--host", "antigravity",
                 "--event", "bg_audit", "--session-id", sid],
                stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                env={**os.environ, "DRIFT_GUARD_IN_HOOK": "1"}, start_new_session=True,
            )
        enqueue(store, sid, hstate, step_idx, user_text, asst_text, launch)
        return {}

    # Zero-config mode: skip init turn (start_session) and explicit user-decision turn (record_decision) -> 0s tail wait
    if turn["called_start_session"] or turn["called_record_decision"]:
        hstate["last_stop_nudged_step_idx"] = step_idx
        store.write_hook_state(sid, hstate)
        return {}

    # Prevent double-dispatch race if parallel judge subagent was ALREADY launched in this turn
    if turn["called_judge_subagent"]:
        if not turn["judge_subagent_replied"]:
            return {}
        hstate["last_stop_nudged_step_idx"] = step_idx
        store.write_hook_state(sid, hstate)
        return {
            "decision": "continue",
            "reason": (
                f"[Drift-Guard Stop Hook] 你已收到 Drift Guard Judge 的评判 JSON 但尚未入账（session_id='{sid}'）。"
                "严禁重复派发子代理、严禁调用 schedule、严禁重复刚才的正文、严禁输出空内容："
                "请直接调用 drift_guard_apply_verdict 入账，并按返回状态输出 1 行简洁状态条"
                "（按 intervention 执行，L0/L1 不追问，L2 自然提醒，L3 只问一次，勿复述 alerts）。"
            ),
        }

    # Zero-config safety net: main agent skipped parallel subagent -> run one clean post-reply audit
    hstate["last_stop_nudged_step_idx"] = step_idx
    store.write_hook_state(sid, hstate)
    return {
        "decision": "continue",
        "reason": (
            f"[Drift-Guard Stop Hook] 本轮主回复已送达用户但尚未入账审计（session_id='{sid}'）。"
            "切勿重复刚才的正文、严禁调用 schedule 定时器、严禁输出空内容，请只执行三步："
            "1) 调用 invoke_subagent(TypeName='research', Model='flash', Role='Drift Guard Judge') 隔离评判本轮对话，"
            "要求仅返回合法 JSON（turn_type 限 core_progress|legit_deep|planned_side|drift_or_spin|meta；"
            "另填 branch、conflict、stance_issue、evidence、updates。只有可见历史支持的无据改判才报，"
            "不能从截断推断风险消失。updates 按技能记录明确增量）；"
            "2) 收到 JSON 后调用 drift_guard_apply_verdict 入账；"
            "3) 输出 1 行状态条。仅按 intervention 执行，L0/L1 不追问，L2 自然提醒，L3 只问一次，勿复述 alerts。"
        ),
    }


def handle_after_turn(payload: dict[str, Any], store: SessionStore, host: str) -> dict[str, Any]:
    """Run external judge audit after an agent turn completes (Gemini AfterAgent / Codex Stop)."""
    sid = _resolve_session_id(payload, store)
    if not sid:
        return {"decision": "allow"}

    user_msg, asst_msg = _extract_turn(payload)
    if not user_msg or not asst_msg:
        return {"decision": "allow"}

    eng = store.load(sid, strict=True)
    next_turn = len(eng.history) + 1
    rec = eng.audit_turn(next_turn, user_msg, asst_msg)
    with store.lock(sid):
        latest = store.load(sid, strict=True)
        if (latest.generation != eng.generation or latest.decision_version != eng.decision_version
                or len(latest.history) != next_turn - 1):
            return {"decision": "allow"}
        eng.pending_anchor_prompt = latest.pending_anchor_prompt
        store.save(sid, eng)

    # Gemini gets private instructions via BeforeAgent. Codex only has Stop:
    # leave L1 on the ledger for the skill, never print a private instruction.
    if host == "codex" and rec.intervention.message:
        return {"continue": True, "systemMessage": rec.intervention.message}
    return {"decision": "allow"}


def main() -> None:
    parser = argparse.ArgumentParser(description="Drift-Guard CLI lifecycle hook runner")
    parser.add_argument("--host", choices=["gemini", "codex", "antigravity"], required=True)
    parser.add_argument("--event", choices=["before", "after", "pre_invocation", "stop", "bg_audit"], required=True)
    parser.add_argument("--v2", action="store_true", help="Opt-in v2 Antigravity hooks")
    parser.add_argument("--session-id", default="", help="Conversation queue for background auditing")
    args = parser.parse_args()

    if args.v2:
        if args.host != "antigravity" or args.event not in ("pre_invocation", "stop"):
            parser.error("--v2 requires antigravity pre_invocation or stop")
        out = {}
        if os.getenv("DRIFT_GUARD_IN_HOOK") != "1":
            try:
                from core.v2.store import Store
                payload = _read_stdin_json()
                if args.event == "stop":
                    out = handle_v2_stop(payload, Store())
                else:
                    out = handle_v2_pre_invocation(payload, Store(), started=_HOOK_START)
            except Exception as exc:
                sys.stderr.write(f"[drift-guard v2] {type(exc).__name__}\n")
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
        return

    store = SessionStore()
    if args.event == "bg_audit":
        if args.session_id:
            try:
                sid = sanitize_session_id(args.session_id)
                drain(store, sid)
                consolidate_idle(store, sid)
            except Exception as exc:
                sys.stderr.write(f"[drift-guard bg_audit warning] {exc}\n")
        return

    fallback = {} if args.host == "antigravity" else {"decision": "allow"}
    if os.getenv("DRIFT_GUARD_IN_HOOK") == "1":
        sys.stdout.write(json.dumps(fallback) + "\n")
        return
    os.environ["DRIFT_GUARD_IN_HOOK"] = "1"

    payload = _read_stdin_json()
    try:
        if args.event == "stop" and args.host == "antigravity":
            out = handle_antigravity_stop(payload, store)
        elif args.host == "antigravity" or args.event == "pre_invocation":
            out = handle_antigravity_pre_invocation(payload, store)
        elif args.event == "before":
            out = handle_before_agent(payload, store)
        else:
            out = handle_after_turn(payload, store, args.host)
        sys.stdout.write(json.dumps(out, ensure_ascii=False) + "\n")
    except Exception as exc:
        # Fail open so we never break the user's CLI/IDE session
        sys.stderr.write(f"[drift-guard hook warning] {exc}\n")
        sys.stdout.write(json.dumps(fallback) + "\n")


if __name__ == "__main__":
    main()
