"""Translate host events into the existing session-paired, single-worker protocol."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import sys
import time
from uuid import uuid4

from adapters.codex_personal import (
    CLOSE,
    COMMANDS,
    OPEN,
    digest,
    process,
    session_key,
)
from codex_personal import save, encode

PLUGIN = "drift-guard-personal"
HOSTS = ("deepseek", "kimi")
# Kimi Work 3.2.34 envelope. Never remove an arbitrary XML tag or text mention.
META = re.compile(
    r'^<meta awareness="(?:low|medium|high)" timestamp="\d{4}-\d\d-\d\d \d\d:\d\d" />\r?\n'
)
REFERENCE = "\ue3a0extension\ue3a2usePlugin://" + PLUGIN + "\ue3a8"


def kimi_text(parts):
    if isinstance(parts, list):
        if any(not isinstance(p, dict) or p.get("type") != "text" for p in parts):
            return ""
        parts = "".join(p.get("text", "") for p in parts)
    if not isinstance(parts, str):
        return ""
    text = META.sub("", parts, count=1)
    if text.startswith(REFERENCE):
        text = text[len(REFERENCE) :]
    return text.strip()


def kimi_pair(packet, file, forward):
    """Work submit lacks a turn id. Never match a late Stop against a superseding input."""
    kind = packet["hook_event_name"]
    row = json.loads(file.read_text()) if file.exists() else {}
    if kind == "UserPromptSubmit":
        key = uuid4().hex
        prompt = packet["prompt"]
        if packet.get("is_steer") or row.get("pending") or not prompt:
            # Ambiguous turn: invalidate the old pair and skip the overlapping prompt.
            if row.get("pending"):
                forward(
                    dict(packet, hook_event_name="Interrupt", turn_id=row["pending"])
                )
            save(file, encode({"last": row.get("last"), "skip": True}))
            if prompt not in COMMANDS:
                return {}
        else:
            save(
                file,
                encode(
                    {
                        "last": row.get("last"),
                        "pending": key,
                        "control": prompt in COMMANDS,
                    }
                ),
            )
        return forward(dict(packet, turn_id=key))
    if kind not in ("Stop", "StopFailure", "Interrupt"):
        return {}
    turn = packet.get("turn_id")
    if isinstance(turn, str) and turn.isdecimal():
        turn = int(turn)
    if type(turn) is not int or turn < 0:
        turn = None
    last = row.get("last")
    if turn is not None and last is not None and turn <= last:
        return {}
    save(file, encode({"last": turn if turn is not None else last}))
    if not row.get("pending") or row.get("control"):
        return {}
    ok = (
        kind == "Stop"
        and turn is not None
        and packet.get("stop_hook_active") is False
        and (last is None or turn == last + 1)
    )
    return forward(
        dict(
            packet,
            hook_event_name="Stop" if ok else "Interrupt",
            turn_id=row["pending"],
            last_assistant_message=packet.get("response_text"),
        )
    )


def handle(host, packet, data, dispatch, deadline):
    if (
        host not in HOSTS
        or os.getenv("DRIFT_GUARD_IN_HOOK") == "1"
        or not (data / "installed").is_file()
        or packet.get("agent_id")
        or packet.get("agent_type")
    ):
        return {}
    session = packet.get("session_id")
    if not isinstance(session, str) or not session.strip():
        return {}
    packet = dict(packet, cwd=str(data))
    kind = packet.get("hook_event_name")
    if kind == "UserPromptSubmit" and host == "kimi":
        packet["prompt"] = kimi_text(packet.get("prompt"))
    cmd = packet.get("prompt", "").strip() if kind == "UserPromptSubmit" else ""
    key = digest(session)
    flag = data / "enabled" / key
    if cmd not in COMMANDS and not flag.is_file():
        return {}
    meta = json.loads((data / "installed").read_text())
    if meta["host"] != host:
        return {}
    cli = Path(meta["cli"])
    os.environ.update(
        DRIFT_GUARD_HOME=str(data),
        DRIFT_GUARD_CODEX_PERSONAL="1",
        DRIFT_GUARD_SOURCE_MEMORY="1",
        DRIFT_GUARD_CODEX_BINARY=str(cli),
        PATH=str(cli.parent) + os.pathsep + os.environ.get("PATH", ""),
    )
    from core.v2.store import Store

    store = Store(data)

    def forward(event):
        return process(
            event,
            data,
            store,
            dispatch,
            deadline=deadline,
            available=cli.is_file() and os.access(cli, os.X_OK),
        )

    with store.files.lock(key + "-incoming"):
        if not (data / "installed").is_file():
            return {}
        if cmd == CLOSE:
            flag.unlink(missing_ok=True)
        if host == "kimi":
            file = store.files.hook_state_dir / (key + ".work")
            reply = kimi_pair(packet, file, forward)
        else:
            reply = forward(packet)
        if cmd == OPEN and store.files.exists(digest(session_key(data, session))):
            if store.read(session_key(data, session)).enabled:
                save(flag, b"")
        if not (data / "installed").exists():
            return {}
        return reply


def hook(host):
    started = time.monotonic()
    data = Path(sys.executable).resolve().parent.parent
    try:
        packet = json.load(sys.stdin)

        def dispatch(*args):
            from adapters.codex_sol import dispatch as launch

            return launch(*args)

        reply = handle(host, packet, data, dispatch, started + 13)
    except Exception as exc:
        print("Drift-Guard: " + type(exc).__name__, file=sys.stderr)
        reply = {}
    print(json.dumps(reply, ensure_ascii=False))
