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
import re
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any, Optional

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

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

    hstate["last_user_input"] = last_user_input
    hstate["last_status"] = p.status_light
    store.write_hook_state(sid, hstate)
    msg = (
        f"[Drift-Guard 状态灯: {p.status_light} | 核心停滞 {p.core_stalled_turns} 轮 | 会话: {sid}] "
        f"已锁定核心目标：{g.core_purpose}。当前疑似分支：{p.current_branch or '未知'}。"
        "请在回复时保持克制篇幅；若本轮继续偏离或无新证据施压，按 drift-guard 技能规范提醒用户确认。"
    )
    return {"injectSteps": [{"systemMessage": {"systemMessage": msg}}]}


def _clean_user_request_text(raw: str) -> str:
    m = re.search(r"<USER_REQUEST>\s*(.*?)\s*</USER_REQUEST>", raw, flags=re.DOTALL)
    if m:
        return m.group(1).strip()
    return raw.strip()


def _inspect_latest_antigravity_turn(transcript_path: str) -> dict[str, Any]:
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
                last_user_step_idx = int(obj.get("step_index", i))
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
        if txt:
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
            if ("drift_guard_apply_verdict" in tc_blob or "drift_guard_audit_turn" in tc_blob) and gen_ok:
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
    if not called_apply_verdict_ok:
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


def _acquire_session_lock(lock_path: Path):
    """Best-effort per-session exclusive file lock on Unix to serialize background API audits."""
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    f = open(lock_path, "w", encoding="utf-8")
    try:
        import fcntl
        fcntl.flock(f.fileno(), fcntl.LOCK_EX)
    except Exception:
        pass
    return f


def handle_antigravity_stop(payload: dict[str, Any], store: SessionStore) -> dict[str, Any]:
    """Antigravity Stop hook: background API audit (<30ms) or zero-config safety net without double-dispatch."""
    # Mandatory safety guards: never fight user cancel, errors, or active background subagents
    if payload.get("terminationReason") != "NO_TOOL_CALL":
        return {}
    if not payload.get("fullyIdle", True):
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
    if mode == "external_api":
        # Persist guard atomically BEFORE triggering detached background audit (<30ms return, zero UI blocking)
        hstate["last_stop_nudged_step_idx"] = step_idx
        store.write_hook_state(sid, hstate)
        fd, tmp_payload = tempfile.mkstemp(prefix="dg_bg_", suffix=".json", dir=str(store.hook_state_dir))
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(
                {"session_id": sid, "step_idx": step_idx, "user": user_text, "assistant": asst_text},
                f,
                ensure_ascii=False,
            )
        env = os.environ.copy()
        env["DRIFT_GUARD_IN_HOOK"] = "1"
        subprocess.Popen(
            [
                sys.executable,
                str(Path(__file__).resolve()),
                "--host",
                "antigravity",
                "--event",
                "bg_audit",
                "--payload-file",
                tmp_payload,
            ],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            env=env,
            start_new_session=True,
        )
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
                "（绿灯如 `> 🟢 **Drift-Guard**｜目标锚定中`；黄灯写明支线名与停滞轮数；红灯或立场无证据让步输出 ≤3 行决策提醒）。"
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
            "outcome_reversal_test 限 yes|no|na；stance_check 含 is_pressure_turn/topic/has_new_evidence/assistant_yielded/reason）；"
            "2) 收到 JSON 后调用 drift_guard_apply_verdict 入账；"
            "3) 按返回状态输出 1 行简洁状态条（绿灯如 `> 🟢 **Drift-Guard**｜目标锚定中`；"
            "黄灯写明支线名与停滞轮数；红灯或立场无证据让步输出 ≤3 行决策提醒）。"
        ),
    }


def run_detached_bg_audit(payload_file: str, store: SessionStore) -> None:
    p = Path(payload_file)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        sid = sanitize_session_id(str(data["session_id"]))
        step_idx = data.get("step_idx")
        lock_file = _acquire_session_lock(store.sessions_dir.parent / "locks" / f"{sid}.lock")
        try:
            hstate = store.read_hook_state(sid)
            if step_idx is not None and hstate.get("last_audited_step_idx") == step_idx:
                return
            eng = store.load(sid)
            eng.audit_turn(len(eng.history) + 1, str(data["user"]), str(data["assistant"]))
            store.save(sid, eng)
            if step_idx is not None:
                hstate["last_audited_step_idx"] = step_idx
                store.write_hook_state(sid, hstate)
        finally:
            lock_file.close()
    finally:
        p.unlink(missing_ok=True)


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
    parser.add_argument("--event", choices=["before", "after", "pre_invocation", "stop", "bg_audit"], required=True)
    parser.add_argument("--payload-file", default="", help="Internal payload file for detached bg_audit")
    args = parser.parse_args()

    store = SessionStore()
    if args.event == "bg_audit":
        if args.payload_file:
            try:
                run_detached_bg_audit(args.payload_file, store)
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
