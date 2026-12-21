"""Opt-in MCP tool definitions and handlers for the three-field protocol."""

from __future__ import annotations

from ..llm_client import strictify_json_schema
from ..store import detect_judge_mode, make_default_judge_client
from . import AGY_JUDGE_MODEL
from .engine import new_turn
from .policy import AXES
from .prompts import audit_system, context
from .schemas import Change, Verdict
from .store import Store, summary
from .worker import background_mode, dispatch


def _tool(name, description, required, **properties):
    return dict(
        name="drift_guard_" + name,
        description=description,
        inputSchema=dict(
            type="object",
            properties=properties,
            required=required,
            additionalProperties=False,
        ),
    )


def _audit_status(state):
    """Read-only coverage of recorded audits. No chat text, verdicts or claims."""
    last = next((t for t in reversed(state.turns) if t.status != "decision"), None)
    completed = next((t.turn for t in reversed(state.turns) if t.verdict is not None), None)
    failed = [t.turn for t in state.turns if t.status == "failed"]
    return {
        "latest": {"turn": last.turn, "status": last.status} if last else None,
        "pending": sum(t.status in ("pending", "running") for t in state.turns),
        "last_completed_turn": completed,
        "failed": len(failed),
        "last_failed_turn": failed[-1] if failed else None,
    }


TEXT = {"type": "string", "minLength": 1}
TURN = dict(session_id=TEXT, user_message=TEXT, assistant_message=TEXT)
DEFER = {
    "type": "boolean",
    "description": "Leave the suggestion for a later Hook or explicit claim.",
}
# Inline the nested definitions so JSON pointers resolve from the tool root.
WIRE = strictify_json_schema(Verdict.model_json_schema())
WIRE["properties"]["updates"]["items"]["required"] = ["op", "evidence"]
TOOLS = [
    _tool(
        "start_session",
        "Open or reconnect. reset=true replaces the session. close=true requires its snapshot and preserves memory.",
        ["session_id"],
        session_id=TEXT,
        reset={"type": "boolean"},
        close={"type": "boolean"},
        snapshot=TEXT,
    ),
    _tool(
        "get_ledger",
        "Read memory and audit status or prepare Judge input. With consume=true and snapshot, claim one suggestion instead.",
        ["session_id"],
        **TURN,
        snapshot=TEXT,
        consume={"type": "boolean"},
        resolved={
            "type": "array",
            "uniqueItems": True,
            "items": {"type": "string", "enum": list(AXES)},
            "description": "Only issues known to be resolved since this snapshot. Never infer from silence.",
        },
    ),
    _tool(
        "audit_turn",
        "Audit a completed turn using the configured external Judge.",
        list(TURN) + ["snapshot"],
        **TURN,
        snapshot=TEXT,
        defer=DEFER,
    ),
    _tool(
        "apply_verdict",
        "Submit an isolated Judge verdict against its original snapshot.",
        list(TURN) + ["snapshot", "verdict"],
        **TURN,
        snapshot=TEXT,
        verdict=WIRE,
        defer=DEFER,
    ),
    _tool(
        "record_decision",
        "Record an explicit user decision with verbatim user evidence.",
        ["session_id", "snapshot", "user_message", "updates"],
        session_id=TEXT,
        snapshot=TEXT,
        user_message=TEXT,
        updates=WIRE["properties"]["updates"],
    ),
    _tool("list_sessions", "List v2 sessions only.", []),
]


class ToolHandler:
    tools = TOOLS

    def __init__(self, store=None, client=None, *, background=False):
        self.background = background
        self.store = store or Store()
        self.client = client

    def _deliver(self, sid, row, defer):
        row["intervention"] = None
        if not defer and row.get("status") == "current" and row.get("level") in ("L1", "L2"):
            receipt = self.store.consume(sid, channel="mcp", snapshot=row["snapshot"])
            if receipt.get("status") == "stale":
                return receipt
            row.update(receipt)
        return row

    def handle_tool(self, name: str, args: dict) -> dict:
        schema = next((s["inputSchema"] for s in TOOLS if s["name"] == name), None)
        if not schema or not isinstance(args, dict):
            raise ValueError("Unknown tool or invalid arguments")
        if set(args) - schema["properties"].keys() or set(schema["required"]) - args.keys():
            raise ValueError("Unexpected or missing tool arguments")
        for field, value in args.items():
            if schema["properties"][field] == TEXT and (not isinstance(value, str) or not value.strip()):
                raise ValueError("Non-empty string required: " + field)
        for flag in ("consume", "defer", "close", "reset"):
            if flag in args and type(args[flag]) is not bool:
                raise ValueError("Expected boolean: " + flag)
        if name == "drift_guard_list_sessions":
            return {"sessions": self.store.sessions()}
        sid = args["session_id"]
        user = args.get("user_message")
        assistant = args.get("assistant_message")
        if name == "drift_guard_start_session":
            reset = args.get("reset", False)
            if args.get("close"):
                if reset or not args.get("snapshot"):
                    raise ValueError("Close requires snapshot and excludes reset")
                return self.store.close(sid, args["snapshot"])
            if "snapshot" in args:
                raise ValueError("Only close accepts snapshot")
            row = self.store.start(sid, reset=reset)
            if self.background:
                generation = row["snapshot"].split(":")[0]
                row.update(
                    background_mode(),
                    worker=dispatch(self.store, sid, generation, warm=True),
                )
            else:
                row.update(detect_judge_mode())
            return row
        if name == "drift_guard_get_ledger":
            if args.get("consume"):
                resolved = args.get("resolved", [])
                if (
                    user
                    or assistant
                    or not isinstance(resolved, list)
                    or any(axis not in AXES for axis in resolved)
                ):
                    raise ValueError("Invalid intervention claim")
                return self.store.consume(
                    sid, channel="mcp", snapshot=args.get("snapshot"), resolved=resolved
                )
            if "resolved" in args or "snapshot" in args:
                raise ValueError("Use consume=true to claim a suggestion")
            state = self.store.read(sid)
            result = summary(state)
            result["audit_status"] = _audit_status(state)
            if user or assistant:
                if not user or not assistant:
                    raise ValueError("Both messages required")
                if any(t.status in ("pending", "running") for t in state.turns):
                    raise ValueError("Earlier audit outstanding")
                result.update(
                    system=audit_system(),
                    context=context(state, new_turn(state, user, assistant)),
                )
            return result
        token = args["snapshot"]
        if name == "drift_guard_apply_verdict":
            row = self.store.apply(sid, token, user, assistant, args["verdict"])
            return self._deliver(sid, row, args.get("defer", False))
        if name == "drift_guard_record_decision":
            if not isinstance(args["updates"], list):
                raise ValueError("Expected decision updates")
            changes = [Change.model_validate(d) for d in args["updates"]]
            return self.store.decide(sid, token, user, changes)
        if self.background and background_mode()["recommended_judge_mode"] == "manual":
            raise ValueError("Configure an external Judge or use apply_verdict")
        if (
            self.client is None
            and detect_judge_mode()["recommended_judge_mode"] == "subagent_recommended"
        ):
            raise ValueError("Configure an external Judge or use apply_verdict")
        job = self.store.enqueue(sid, user, assistant, snapshot=token)
        if job is None:
            return {"status": "stale"}
        generation, number = job
        if self.background:
            worker = dispatch(self.store, sid, generation)
            return dict(
                turn=number,
                status=worker if worker in ("failed", "stale") else "queued",
                worker=worker,
            )
        client = self.client or make_default_judge_client(agy_default=AGY_JUDGE_MODEL)
        self.store.drain(sid, generation, client)
        state = self.store.read(sid)
        if generation != state.generation:
            return {"status": "stale"}
        row = self.store.result(state, state.turns[number - 1])
        return self._deliver(sid, row, args.get("defer", False))
