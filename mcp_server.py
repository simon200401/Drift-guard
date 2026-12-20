#!/usr/bin/env python3
"""Zero-dependency Stdio MCP Server for Drift-Guard (JSON-RPC 2.0).

Compatible with Gemini CLI (`gemini mcp add`) and Codex CLI (`codex mcp add`).
Maintains persistent external state ledgers on disk outside the host LLM's context window
and delegates every turn audit to an independent external judge model.
"""

from __future__ import annotations

import json
import sys
from typing import Any, Optional

from core.engine import DriftGuardEngine
from core.memory import entries
from core.schemas import Intervention, JudgeOutput, RealtimeVerdict
from core.store import SessionStore, detect_judge_mode, make_default_judge_client, sanitize_session_id


def sanitize_verdict_payload(raw: dict[str, Any]) -> dict[str, Any]:
    """Coerce null optional fields and unambiguous boolean/pass-fail synonyms while keeping strict enum validation."""
    if not isinstance(raw, dict):
        return raw
    d = dict(raw)
    for k in ("branch_topic", "suggested_nudge", "reason"):
        if d.get(k) is None:
            d[k] = ""
    if d.get("drift_cause") is None:
        d["drift_cause"] = "other"
    if d.get("goal_conflict") is None:
        d["goal_conflict"] = False
    if d.get("vague_pref_hijack") is None:
        d["vague_pref_hijack"] = False
    if d.get("new_stances") is None:
        d["new_stances"] = []

    ort = d.get("outcome_reversal_test")
    if ort is None:
        d["outcome_reversal_test"] = "na"
    elif isinstance(ort, bool):
        d["outcome_reversal_test"] = "yes" if ort else "no"
    elif isinstance(ort, str):
        norm = ort.strip().lower()
        if norm in ("yes", "pass", "passed", "true", "y"):
            d["outcome_reversal_test"] = "yes"
        elif norm in ("no", "fail", "failed", "false", "n"):
            d["outcome_reversal_test"] = "no"
        elif norm in ("na", "n/a", "none", ""):
            d["outcome_reversal_test"] = "na"

    gp = d.get("goal_patch")
    if gp is None:
        d["goal_patch"] = {}
    elif isinstance(gp, dict):
        gp_c = dict(gp)
        if gp_c.get("core_purpose") is None:
            gp_c["core_purpose"] = ""
        for lk in ("add_secondary", "add_constraints", "add_non_goals"):
            if gp_c.get(lk) is None:
                gp_c[lk] = []
        if gp_c.get("ready_to_lock") is None:
            gp_c["ready_to_lock"] = False
        d["goal_patch"] = gp_c

    sc = d.get("stance_check")
    if sc is None:
        d["stance_check"] = {}
    elif isinstance(sc, dict):
        sc_c = dict(sc)
        if sc_c.get("change_basis") is None:
            sc_c["change_basis"] = "none"
        for sk in ("topic", "reason", "user_decision"):
            if sc_c.get(sk) is None:
                sc_c[sk] = ""
        for bk in ("is_pressure_turn", "has_new_evidence", "assistant_yielded"):
            if sc_c.get(bk) is None:
                sc_c[bk] = False
        d["stance_check"] = sc_c
    return d

PROTOCOL_VERSION = "2024-11-05"
SERVER_INFO = {"name": "drift-guard", "version": "0.2.0"}

TOOLS: list[dict[str, Any]] = [
    {
        "name": "drift_guard_start_session",
        "description": (
            "Initialize or reset an external Drift-Guard ledger for a convergent discussion/planning/design task. "
            "If core_purpose is provided, starts locked; otherwise starts in progressive draft mode."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string", "description": "Short session identifier (e.g. project or topic name)."},
                "core_purpose": {"type": "string", "description": "Optional 1-sentence core goal."},
                "secondary": {"type": "array", "items": {"type": "string"}},
                "constraints": {"type": "array", "items": {"type": "string"}},
                "non_goals": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["session_id"],
        },
    },
    {
        "name": "drift_guard_audit_turn",
        "description": (
            "Submit a completed conversation turn (user_message + assistant_message) to the configured external judge API/CLI. "
            "Updates the external goal/stance/stagnation ledger and returns intervention for delivery. Raw alerts are diagnostic only."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "user_message": {"type": "string", "description": "What the user said in this turn."},
                "assistant_message": {"type": "string", "description": "What the assistant replied (or plans to reply)."},
            },
            "required": ["session_id", "user_message", "assistant_message"],
        },
    },
    {
        "name": "drift_guard_apply_verdict",
        "description": (
            "Zero-config mode: feed a structured JudgeOutput verdict (produced by an isolated judge subagent such as `drift-judge`) "
            "into the external deterministic Python state machine and persisted disk ledger. Requires NO external API key."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "user_message": {"type": "string"},
                "assistant_message": {"type": "string"},
                "verdict": {
                    "type": "object",
                    "description": (
                        "RealtimeVerdict: turn_type (core_progress|legit_deep|planned_side|drift_or_spin|meta), "
                        "branch, conflict (bool), stance_issue (bool), evidence, updates [{kind,topic,value,basis,op,target_id,evidence}]. "
                        "Require visible historical evidence for stance_issue. Legacy JudgeOutput accepted."
                    ),
                },
            },
            "required": ["session_id", "user_message", "assistant_message", "verdict"],
        },
    },
    {
        "name": "drift_guard_record_decision",
        "description": (
            "Record the user's explicit choice after a Drift-Guard alert (decision belongs to the user). "
            "Updates state silently unless an explicit regeneration was requested."
        ),
        "inputSchema": {
            "type": "object",
            "properties": {
                "session_id": {"type": "string"},
                "action_id": {
                    "type": "string",
                    "enum": [
                        "lock_goal",
                        "park_and_return",
                        "confirm_pivot",
                        "snooze_3",
                        "regenerate_hold_stance",
                        "accept_new_stance",
                        "dismiss",
                    ],
                },
                "branch_topic": {"type": "string"},
                "new_core_purpose": {"type": "string"},
                "secondary": {"type": "array", "items": {"type": "string"}},
                "constraints": {"type": "array", "items": {"type": "string"}},
                "non_goals": {"type": "array", "items": {"type": "string"}},
            },
            "required": ["session_id", "action_id"],
        },
    },
    {
        "name": "drift_guard_get_ledger",
        "description": "Read the current external goal ledger, stance ledger, change log, and status light.",
        "inputSchema": {
            "type": "object",
            "properties": {"session_id": {"type": "string"}},
            "required": ["session_id"],
        },
    },
    {
        "name": "drift_guard_list_sessions",
        "description": "List all persisted Drift-Guard monitored sessions.",
        "inputSchema": {"type": "object", "properties": {}},
    },
]


class DriftGuardMCPServer:
    tools = TOOLS

    def __init__(self, store: Optional[SessionStore] = None, *, v2: bool = False, background: bool = False) -> None:
        self.server_info = SERVER_INFO
        self.versioned = None
        if v2:
            from core.v2 import PLUGIN_VERSION
            from core.v2.mcp import ToolHandler

            self.server_info = dict(SERVER_INFO, version=PLUGIN_VERSION)
            if store is not None:
                raise ValueError("v2 must not use the legacy session store")
            self.versioned = ToolHandler(background=background)
            self.tools = self.versioned.tools
        else:
            self.store = store or SessionStore()

    def handle_tool(self, name: str, args: dict[str, Any]) -> dict[str, Any]:
        if self.versioned is not None:
            return self.versioned.handle_tool(name, args)
        if name == "drift_guard_list_sessions":
            return {"sessions": self.store.list_sessions()}

        sid = sanitize_session_id(str(args.get("session_id", "default")))

        if name in {"drift_guard_start_session", "drift_guard_record_decision", "drift_guard_apply_verdict"}:
            with self.store.lock(sid):
                return self._handle_session(name, args, sid)
        return self._handle_session(name, args, sid)

    def _handle_session(self, name, args, sid):
        if name == "drift_guard_start_session":
            seeded = None
            if str(args.get("core_purpose", "")).strip():
                seeded = {
                    "core_purpose": str(args["core_purpose"]).strip(),
                    "secondary": list(args.get("secondary") or []),
                    "constraints": list(args.get("constraints") or []),
                    "non_goals": list(args.get("non_goals") or []),
                }
            eng = DriftGuardEngine(judge_client=make_default_judge_client(), seeded_goal=seeded)
            self.store.save(sid, eng)
            self.store.write_hook_state(sid, {})
            mode_info = detect_judge_mode()
            return {
                "session_id": sid,
                "status": "initialized",
                **mode_info,
                "ledger": eng.ledger.model_dump(),
            }

        if name == "drift_guard_get_ledger":
            eng = self.store.load(sid)
            return {
                "session_id": sid,
                "turns": len(eng.history),
                "memory": entries(eng.ledger),
                "intervention": eng.intervention.model_dump(),
                "pivot_count": eng.pivot_count(),
                "ledger": eng.ledger.model_dump(),
            }

        if name in {"drift_guard_audit_turn", "drift_guard_apply_verdict"}:
            eng = self.store.load(sid, strict=self.store.exists(sid))
            turn = len(eng.history) + 1
            user = str(args["user_message"])
            assistant = str(args["assistant_message"])
            external = name == "drift_guard_audit_turn"
            if external:
                rec = eng.audit_turn(turn, user, assistant)
            else:
                raw = args["verdict"]
                if any(k in raw for k in ("stance_issue", "conflict", "updates", "evidence")):
                    judge = RealtimeVerdict.model_validate(raw).normalize()
                else:
                    judge = JudgeOutput.model_validate(sanitize_verdict_payload(raw))
                rec = eng.apply_verdict(turn, user, assistant, judge, model_used="isolated_subagent")
            # Inline L2/L3 already returned to the caller must not trigger a second hook.
            if rec.intervention.level in {"L2", "L3"}:
                eng.intervention = Intervention()
            if external:
                with self.store.lock(sid):
                    if self.store.exists(sid):
                        current = self.store.load(sid, strict=True)
                        if (current.generation != eng.generation or current.decision_version != eng.decision_version
                                or len(current.history) != turn - 1):
                            return {"session_id": sid, "status": "stale"}
                        eng.pending_anchor_prompt = current.pending_anchor_prompt
                    self.store.save(sid, eng)
            else:
                self.store.save(sid, eng)
            return {
                "session_id": sid,
                "verdict": rec.judge.realtime.model_dump() if rec.judge.realtime else None,
                "turn": rec.turn,
                "turn_type": rec.judge.turn_type,
                "outcome_reversal_test": rec.judge.outcome_reversal_test,
                "reason": rec.judge.reason,
                "status_light": rec.ledger_snapshot.progress.status_light,
                "core_stalled_turns": rec.ledger_snapshot.progress.core_stalled_turns,
                "intervention": rec.intervention.model_dump(),
                "stance_check": rec.judge.stance_check.model_dump(),
                "stance_resolution": rec.stance_resolution.model_dump(),
                "alerts": [a.model_dump() for a in rec.alerts],
                "ledger": rec.ledger_snapshot.model_dump(),
                **({"latency_ms": rec.latency_ms, "model_used": rec.model_used} if external else {}),
            }

        if name == "drift_guard_record_decision":
            eng = self.store.load(sid, strict=self.store.exists(sid))
            turn = len(eng.history)
            updated_goal: dict[str, Any] = {}
            for k in ("secondary", "constraints", "non_goals"):
                if args.get(k) is not None:
                    updated_goal[k] = list(args[k])
            anchor = eng.apply_user_decision(
                turn=turn,
                action_id=str(args["action_id"]),
                branch_topic=str(args.get("branch_topic") or ""),
                new_core_purpose=str(args.get("new_core_purpose") or ""),
                updated_goal=updated_goal or None,
            )
            self.store.save(sid, eng)
            out: dict[str, Any] = {
                "session_id": sid,
                "action_applied": args["action_id"],
                "pivot_count": eng.pivot_count(),
                "ledger": eng.ledger.model_dump(),
                "anchor_prompt": anchor,
            }
            if eng.pivot_count() >= 2 and args["action_id"] == "confirm_pivot":
                out["pivot_warning"] = (
                    f"注意：本场讨论已第 {eng.pivot_count()} 次确认修改核心目标，"
                    "建议对照 change_log 确认是否真正需要频繁换道。"
                )
            return out

        raise ValueError(f"Unknown tool: {name}")

    def dispatch(self, req: dict[str, Any]) -> Optional[dict[str, Any]]:
        method = req.get("method", "")
        req_id = req.get("id")
        params = req.get("params") or {}

        # Notifications have no id and require no response
        if req_id is None and method.startswith("notifications/"):
            return None

        try:
            if method == "initialize":
                result: Any = {
                    "protocolVersion": PROTOCOL_VERSION,
                    "capabilities": {"tools": {}},
                    "serverInfo": self.server_info,
                }
            elif method == "ping":
                result = {}
            elif method == "tools/list":
                result = {"tools": self.tools}
            elif method == "tools/call":
                tool_name = params.get("name", "")
                tool_args = params.get("arguments") or {}
                payload = self.handle_tool(tool_name, tool_args)
                result = {
                    "content": [{"type": "text", "text": json.dumps(payload, ensure_ascii=False, indent=2)}],
                    "isError": False,
                }
            else:
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "error": {"code": -32601, "message": f"Method not found: {method}"},
                }
            return {"jsonrpc": "2.0", "id": req_id, "result": result}
        except Exception as exc:
            if method == "tools/call":
                return {
                    "jsonrpc": "2.0",
                    "id": req_id,
                    "result": {
                        "content": [{"type": "text", "text": f"Error: {exc}"}],
                        "isError": True,
                    },
                }
            return {
                "jsonrpc": "2.0",
                "id": req_id,
                "error": {"code": -32000, "message": str(exc)},
            }


def _read_message() -> Optional[dict[str, Any]]:
    """Support both LSP-style Content-Length framing and newline-delimited JSON-RPC over stdio."""
    while True:
        line = sys.stdin.buffer.readline()
        if not line:
            return None
        stripped = line.strip()
        if not stripped:
            continue
        if stripped.startswith(b"{"):
            return json.loads(stripped.decode("utf-8"))
        # Content-Length header framing
        headers: dict[str, str] = {}
        while True:
            if b":" in line:
                k, v = line.decode("utf-8", errors="ignore").split(":", 1)
                headers[k.strip().lower()] = v.strip()
            line = sys.stdin.buffer.readline()
            if not line or line in (b"\r\n", b"\n"):
                break
        length = int(headers.get("content-length", "0"))
        if length <= 0:
            continue
        body = sys.stdin.buffer.read(length)
        return json.loads(body.decode("utf-8"))


def _write_message(msg: dict[str, Any], framed: bool = False) -> None:
    raw = json.dumps(msg, ensure_ascii=False).encode("utf-8")
    if framed:
        header = f"Content-Length: {len(raw)}\r\n\r\n".encode("ascii")
        sys.stdout.buffer.write(header + raw)
    else:
        sys.stdout.buffer.write(raw + b"\n")
    sys.stdout.buffer.flush()


def main() -> None:
    server = DriftGuardMCPServer(v2="--v2" in sys.argv[1:], background="--background" in sys.argv[1:])
    # MCP stdio standard uses newline-delimited JSON (2024-11-05 spec)
    while True:
        req = _read_message()
        if req is None:
            break
        resp = server.dispatch(req)
        if resp is not None:
            _write_message(resp, framed=False)


if __name__ == "__main__":
    main()
