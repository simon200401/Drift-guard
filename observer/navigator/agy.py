"""Isolated structured analysis restricted to the hand-crafted test corpus."""

from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import time

from .analysis import REPORT, prompt, validate, evidence_key, AnalysisError
from .examples import CASES, synthetic

LIGHT = "gemini-helium-low"
DEEP = "gemini-4-neon-low"
DENY = [
    "read_file(*)",
    "write_file(*)",
    "command(*)",
    "read_url(*)",
    "execute_url(*)",
    "mcp(*)",
]
ALLOWED = frozenset(
    evidence_key(synthetic(case).prefix(i))
    for case, pairs in CASES.items()
    for i in range(1, len(pairs) + 1)
)


def infer(history, level="light", *, timeout=100):
    if level not in ("light", "deep"):
        raise AnalysisError("未知模型路径。")
    if evidence_key(history) not in ALLOWED:
        raise AnalysisError("仅允许发送内置的合成片段。")
    output = _structured(
        prompt(history, review=level == "deep"), REPORT, level, timeout=timeout
    )
    output["analysis"] = validate(output["analysis"], history)
    return dict(**output, inputKey=evidence_key(history))


def _structured(text, schema_body, level, *, timeout=100, cancelled=None):
    """Low-level transport. Callers are responsible for enforcing input scope."""
    if level not in ("light", "deep", "evaluation"):
        raise AnalysisError("未知模型路径。")
    model = {"light": LIGHT, "deep": DEEP, "evaluation": "gemini-helium-medium"}[level]
    binary = shutil.which("agy") or str(Path.home() / ".local/bin/agy")
    with tempfile.TemporaryDirectory(prefix="dg-analysis-") as base:
        root = Path(base)
        work = root / "empty"
        gd = root / "profile"
        work.mkdir()
        gd.mkdir()
        schema = root / "shape.json"
        schema.write_text(json.dumps(schema_body))
        args = [
            binary,
            "--no-server",
            "--gemini_dir",
            str(gd),
            "--disable-slash-commands",
            "--mode",
            "plan",
            "--settings",
            json.dumps(dict(permissions=dict(deny=DENY))),
            "--log-file",
            str(root / "agy.log"),
            "--model",
            model,
            "--print-timeout",
            str(timeout) + "s",
            "--json-schema",
            str(schema),
            "--output-format",
            "stream-json",
            "--input-format",
            "stream-json",
        ]
        env = {
            k: os.environ[k]
            for k in ["HOME", "PATH", "TMPDIR", "USER", "LANG", "LOGNAME"]
            if k in os.environ
        }
        env["DRIFT_GUARD_IN_HOOK"] = "1"
        data = dict(event="user", message=dict(role="user", content=text, text=text))
        start = time.monotonic()
        if cancelled and cancelled():
            raise AnalysisError("观察已停用，取消发送。")
        proc = subprocess.Popen(
            args,
            cwd=work,
            env=env,
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            start_new_session=True,
        )
        try:
            out, _ = proc.communicate(
                (json.dumps(data, ensure_ascii=False) + "\n").encode(),
                timeout=timeout + 10,
            )
        except subprocess.TimeoutExpired:
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.communicate()
            raise AnalysisError("独立分析超时。") from None
        elapsed = round(time.monotonic() - start, 3)
        events = []
        for line in out.splitlines():
            try:
                events.append(json.loads(line))
            except ValueError:
                continue
        headers = [e for e in events if e.get("event") == "init"]
        raw = [e["result"] for e in events if e.get("event") == "result"]
        if proc.returncode or len(raw) != 1 or len(headers) != 1:
            raise AnalysisError("模型调用失败或返回不完整。")
        sid = headers[0].get("conversation_id")
        result = raw[0]
        if (
            not sid
            or result.get("conversation_id") != sid
            or headers[0].get("init", {}).get("model") != model
        ):
            raise AnalysisError("模型或会话与请求不符。")
        if result.get("status") != "SUCCESS" or result.get("num_turns") != 1:
            # Record only categories and counts, never service IDs or raw text.
            ok = result.get("status") == "SUCCESS"
            count = result.get("num_turns")
            raise AnalysisError(
                f"模型未返回单次有效响应。成功={ok}，轮次={count if type(count) is int else '未知'}"
            )
        step_types = set()
        for e in events:
            if e.get("event") == "step_update":
                info = e.get("step_update", {})
                if info.get("conversation_id") != sid:
                    raise AnalysisError("模型步骤的会话不一致。")
                if info.get("step_type") in (
                    "tool",
                    "tool_call",
                    "tool_result",
                    "tool_use",
                ) or info.get("tool_info"):
                    raise AnalysisError("拒收带有工具活动的结果。")
                step_types.add(str(info.get("step_type", "unknown")))
            elif e.get("event") not in ("result", "init"):
                raise AnalysisError("意外的外部调用事件。")
        report = result.get("structured_output")
        if isinstance(report, str):
            report = json.loads(report)
        if not step_types or not step_types <= {
            "user_input",
            "agent_response",
            "finish",
        }:
            raise AnalysisError("外部分析步骤不在允许范围。")
        usage = {
            k: int((result.get("usage") or {}).get(k, 0))
            for k in (
                "input_tokens",
                "output_tokens",
                "thinking_tokens",
                "cache_read_tokens",
                "total_tokens",
            )
        }
        return dict(
            model=model,
            level=level,
            elapsed=elapsed,
            usage=usage,
            analysis=report,
            stepTypes=sorted(step_types),
            cliTurns=result.get("num_turns"),
        )
