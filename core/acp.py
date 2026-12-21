"""Isolated Antigravity transport for the v2 background Judge."""

from __future__ import annotations

import json
import os
from pathlib import Path
import queue
import re
import subprocess
import tempfile
import threading
import time

from .llm_client import (
    AGY_MODEL,
    LLMClient,
    LLMCallResult,
    _resolve_cli_binary,
    strictify_json_schema,
)


def options(result):
    return {row["id"]: row["currentValue"] for row in result["configOptions"]}


class Cancelled(RuntimeError):
    """The owner was closed or replaced before completion."""


class ACPDisconnected(RuntimeError):
    """The child closed the protocol stream."""


class ACPInvalidMessage(RuntimeError):
    """The transport received malformed data or a mismatched response."""


class ACPRemoteError(RuntimeError):
    """RPC failed. Never include remote error data in persisted diagnostics."""


class ACPUnexpectedRequest(RuntimeError):
    """The isolated Judge tried to use a tool or asked the client for permission."""


class ACPConfigurationChanged(RuntimeError):
    """The session no longer uses the requested settings."""


class ACPInterruptedReply(RuntimeError):
    """The model stopped before a complete answer."""


class Connection:
    """Serial stdio connection. Start a fresh session and directory per audit."""

    model = AGY_MODEL
    timeout = 120
    cancelled = None

    def __init__(self, directory, model=AGY_MODEL, timeout=120):
        self.model = model
        self.timeout = timeout
        self.directory = directory
        self.inbox = queue.Queue()
        self.sequence = 0
        self.seen = set()
        self.proc = subprocess.Popen(
            [
                _resolve_cli_binary("agy"),
                "acp",
                "--stdio",
                "--log-file",
                str(directory / "acp.log"),
            ],
            cwd=directory,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            text=True,
            encoding="utf-8",
            env={**os.environ, "DRIFT_GUARD_IN_HOOK": "1"},
        )
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()

    def _read(self):
        try:
            for line in self.proc.stdout:
                self.inbox.put(json.loads(line))
        except ValueError:
            self.inbox.put(ACPInvalidMessage("Invalid ACP output"))
        except OSError:
            pass
        finally:
            self.inbox.put(None)

    def close(self):
        try:
            self.proc.stdin.close()
        except OSError:
            pass
        finally:
            try:
                self.proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                self.proc.terminate()
                try:
                    self.proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    self.proc.kill()
                    self.proc.wait()
            self.reader.join(timeout=2)
            self.proc.stdout.close()

    def _send(self, **message):
        self.proc.stdin.write(json.dumps(dict(jsonrpc="2.0", **message), ensure_ascii=False) + "\n")
        self.proc.stdin.flush()

    def call(self, method, params, notice=None):
        # Bound a blocked pipe write as well as a missing reply.
        guard = threading.Timer(self.timeout, self.proc.kill)
        guard.daemon = True
        guard.start()
        try:
            return self._rpc(method, params, notice)
        finally:
            guard.cancel()

    def _rpc(self, method, params, notice):
        if self.cancelled and self.cancelled():
            raise Cancelled()
        self.sequence += 1
        self._send(id=self.sequence, method=method, params=params)
        deadline = time.monotonic() + self.timeout
        while True:
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                raise TimeoutError(method)
            try:
                msg = self.inbox.get(timeout=min(remaining, 0.5))
            except queue.Empty:
                if self.cancelled and self.cancelled():
                    self.proc.kill()
                    raise Cancelled()
                continue
            if msg is None:
                raise ACPDisconnected("ACP process ended")
            if isinstance(msg, ACPInvalidMessage):
                raise msg
            if not isinstance(msg, dict):
                raise ACPInvalidMessage("Invalid ACP message")
            if "method" in msg:
                if "id" in msg:
                    if msg["method"] == "session/request_permission":
                        self._send(id=msg["id"], result={"outcome": {"outcome": "cancelled"}})
                    else:
                        self._send(
                            id=msg["id"],
                            error={"code": -32601, "message": "unsupported"},
                        )
                    raise ACPUnexpectedRequest("Unexpected client request during isolated audit")
                if msg["method"] == "session/update":
                    if msg["params"]["update"]["sessionUpdate"] in ("tool_call", "tool_call_update"):
                        raise ACPUnexpectedRequest("Unexpected tool call")
                    if notice:
                        notice(msg["params"])
                continue
            if msg.get("id") != self.sequence:
                raise ACPInvalidMessage("Unexpected ACP response id")
            if "error" in msg:
                raise ACPRemoteError(f"ACP call failed: {method}")
            if not isinstance(msg.get("result"), dict):
                raise ACPInvalidMessage("Missing ACP result")
            return msg["result"]

    @property
    def expected(self):
        name, _, effort = self.model.rpartition("-")
        if effort in {"low", "medium", "high"}:
            return {"model": name, "thought_level": effort}
        return {"model": self.model}

    def new_session(self):
        work = self.directory / f"session-{len(self.seen)}"
        work.mkdir()
        session = self.call("session/new", dict(cwd=str(work), mcpServers=[]))
        sid = session["sessionId"]
        if not sid or sid in self.seen:
            raise RuntimeError("Expected a fresh session")
        self.seen.add(sid)
        if self.model not in {m["modelId"] for m in session["models"]["availableModels"]}:
            raise RuntimeError("Configured model unavailable")
        cfg = options(session)
        for k, v in self.expected.items():
            if cfg.get(k) != v:
                cfg = options(
                    self.call(
                        "session/set_config_option",
                        dict(sessionId=sid, configId=k, value=v),
                    )
                )
        if not self.expected.items() <= cfg.items():
            raise RuntimeError("Unexpected session configuration")
        return sid

    def prompt(self, sid, text):
        chunks = []

        def notice(params):
            if params["sessionId"] != sid:
                raise ACPInvalidMessage("Unexpected session ID")
            update = params["update"]
            kind = update["sessionUpdate"]
            if kind == "agent_message_chunk":
                chunks.append(update["content"]["text"])
            if kind in ("tool_call", "tool_call_update"):
                raise ACPUnexpectedRequest("Unexpected tool call")
            if kind == "config_option_update":
                if any(k in self.expected and self.expected[k] != v for k, v in options(update).items()):
                    raise ACPConfigurationChanged("Model configuration changed")

        reply = self.call(
            "session/prompt",
            dict(sessionId=sid, prompt=[dict(type="text", text=text)]),
            notice,
        )
        if reply.get("stopReason") != "end_turn":
            raise ACPInterruptedReply("Incomplete response")
        return "".join(chunks).strip()


def explicitly_unsupported() -> bool:
    """Only a positive unsupported-command result allows the agy -p compatibility path."""
    check = subprocess.run(
        [_resolve_cli_binary("agy"), "acp", "--help"],
        env={**os.environ, "DRIFT_GUARD_IN_HOOK": "1"},
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        timeout=5,
        text=True,
        errors="replace",
    )
    return bool(
        check.returncode
        and re.search(
            r"""(?:unknown|unrecognized|unsupported|invalid) (?:sub)?command[: ]+['"\x60]?acp\b""",
            check.stdout,
            re.I,
        )
    )


class ACPJudge(LLMClient):
    """Owned by a single conversation worker. No prompt is ever replayed."""

    def __init__(self, config, *, cancelled=None):
        self.cancelled = cancelled
        super().__init__(config)
        if config.provider != "agy_cli":
            raise ValueError("ACP requires agy_cli")
        self.connection = None
        self.tmp = None
        self.ready_sid = None
        self.compatible_cli = None
        self.warm_failed = False
        self.stage = "idle"

    def close(self):
        self.ready_sid = None
        connection, self.connection = self.connection, None
        tmp, self.tmp = self.tmp, None
        try:
            if connection is not None:
                connection.close()
        finally:
            if tmp is not None:
                tmp.cleanup()

    def _session(self):
        if self.cancelled and self.cancelled():
            raise Cancelled()
        if self.compatible_cli is None:
            self.compatible_cli = explicitly_unsupported()
        if self.compatible_cli:
            return None
        if self.connection is None:
            self.tmp = tempfile.TemporaryDirectory(prefix="dg-acp-")
            self.connection = Connection(Path(self.tmp.name), self.config.model, self.config.timeout)
            self.connection.cancelled = self.cancelled
            self.connection.call(
                "initialize",
                dict(
                    protocolVersion=1,
                    clientCapabilities={},
                    clientInfo=dict(name="drift-guard", version="2"),
                ),
            )
        return self.connection.new_session()

    def prewarm(self):
        """Keep at most one empty, model-checked session. Never send a prompt here."""
        if self.ready_sid is not None or self.warm_failed or self.compatible_cli:
            return
        try:
            self.ready_sid = self._session()
        except Exception:
            self.warm_failed = True
            self.close()

    def prepare_next(self, *, recover=False):
        # Only the live, idle owner may replace a lost transport. No old prompt
        # is available here. A failed prewarm consumes a pre-send attempt.
        if self.connection is not None or (recover and self.stage == "acp_prompt"):
            self.prewarm()

    def _take_session(self):
        sid, self.ready_sid = self.ready_sid, None
        if sid is None:
            return self._session()
        if self.cancelled and self.cancelled():
            raise Cancelled()
        if self.connection.proc.poll() is not None:
            raise BrokenPipeError("Prewarmed ACP exited before send")
        return sid

    def generate_structured(self, messages, schema_cls, system_prompt=""):
        start = time.monotonic()
        self.stage = "acp_init"
        attempts = 1 if self.warm_failed else 2
        self.warm_failed = False
        for remaining in reversed(range(attempts)):
            try:
                sid = self._take_session()
                break
            except Cancelled:
                self.close()
                raise
            except Exception:
                self.close()
                if not remaining:
                    raise
        if sid is None:
            self.stage = "cli"
            return super().generate_structured(
                messages=messages, schema_cls=schema_cls, system_prompt=system_prompt
            )
        schema = json.dumps(
            strictify_json_schema(schema_cls.model_json_schema()),
            ensure_ascii=False,
            separators=(",", ":"),
        )
        text = (
            "不要调用任何工具。严格按 Schema 输出一个 JSON 对象，无 Markdown。\n"
            + self._flatten_prompt(messages, system_prompt)
            + "\nSchema：\n"
            + schema
        )
        # From here a partial write is indistinguishable from a sent request.
        self.stage = "acp_prompt"
        try:
            raw = self.connection.prompt(sid, text)
        except Exception:
            self.close()
            raise
        self.stage = "validation"
        parsed = schema_cls.model_validate_json(raw)
        return LLMCallResult(
            text=raw,
            parsed=parsed,
            model_used="acp:" + self.config.model,
            latency_ms=round((time.monotonic() - start) * 1000),
        )
