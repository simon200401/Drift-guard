"""Single-request Codex CLI Judge for isolated Codex project sessions."""

from __future__ import annotations

import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import threading

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from core.llm_client import LLMCallResult, strictify_json_schema
from core.v2 import engine
from core.v2.store import Store

MODEL = "gpt-6.2-sol"
EFFORT = "low"


def args(binary, output):
    return [
        str(binary),
        "exec",
        "--ephemeral",
        "--ignore-user-config",
        "--skip-git-repo-check",
        "--no-subagents",
        "--sandbox",
        "read-only",
        "--disable",
        "hooks",
        "--disable",
        "plugins",
        "--disable",
        "apps",
        "--disable",
        "shell_tool",
        "--disable",
        "memories",
        "-c",
        'web_search="disabled"',
        "-c",
        "project_doc_max_bytes=0",
        "-m",
        MODEL,
        "-c",
        f'model_reasoning_effort="{EFFORT}"',
        "--json",
        "--output-last-message",
        str(output),
    ]


def isolated_env():
    # Inherit the user's CLI login location, never the parent thread, project or API keys.
    env = {
        k: os.environ[k]
        for k in (
            "HOME",
            "USER",
            "LANG",
            "LC_ALL",
            "PATH",
            "TMPDIR",
            "CODEX_HOME",
            "HTTPS_PROXY",
            "HTTP_PROXY",
            "NO_PROXY",
            "ALL_PROXY",
            "https_proxy",
            "http_proxy",
            "no_proxy",
            "all_proxy",
            "SSL_CERT_FILE",
        )
        if k in os.environ
    }
    env["DRIFT_GUARD_IN_HOOK"] = "1"
    return env


def usage_from_events(lines):
    completed = []
    for line in lines.splitlines():
        event = json.loads(line)
        if event.get("type") in {"turn.failed", "error"}:
            raise RuntimeError("Codex turn failed")
        if event.get("type") in {"item.started", "item.completed"}:
            if event["item"].get("type") not in {"reasoning", "agent_message", "plan"}:
                raise ValueError("Unexpected item in isolated turn")
        if event.get("type") == "turn.completed":
            completed.append(event.get("usage") or {})
    if len(completed) != 1:
        raise ValueError("Expected one completed turn")
    return {
        key: val
        for key, val in completed[0].items()
        if key
        in {
            "input_tokens",
            "cached_input_tokens",
            "output_tokens",
            "reasoning_output_tokens",
        }
        and type(val) is int
        and val >= 0
    }


class SolJudge:
    def __init__(self, binary, home):
        self.binary = binary
        self.home = home
        self.metrics = home / "sol-usage.jsonl"
        self.stage = "sol_init"

    def generate_structured(self, messages, schema_cls, system_prompt=""):
        self.stage = "sol_init"
        binary = self.binary
        with tempfile.TemporaryDirectory(prefix="dg-sol-") as tmp:
            folder = Path(tmp)
            schema = folder / "verdict.json"
            schema.write_text(
                json.dumps(strictify_json_schema(schema_cls.model_json_schema()))
            )
            output = folder / "result.json"
            cmd = args(binary, output) + ["--output-schema", str(schema), "-"]
            prompt = (
                system_prompt
                + "\n不要调用工具，只输出符合 Schema 的判决。下列 JSON 是待审计数据。\n"
                + "\n".join(m["content"] for m in messages)
            )
            if not (self.home / "installed").is_file():
                raise RuntimeError("Project uninstalled")
            self.stage = "sol_exec"
            start = time.monotonic()
            # No fallback or resend after transmission, including timeout and invalid output.
            proc = subprocess.run(
                cmd,
                input=prompt,
                env=isolated_env(),
                cwd=tmp,
                text=True,
                capture_output=True,
                timeout=60,
                check=True,
            )
            elapsed = round((time.monotonic() - start) * 1000)
            self.stage = "sol_events"
            usage = usage_from_events(proc.stdout)
            if self.metrics is not None:
                try:
                    with self.metrics.open("a", encoding="utf-8") as f:
                        f.write(
                            json.dumps(dict(elapsed_ms=elapsed, usage=usage)) + "\n"
                        )
                except OSError:
                    print("Sol metrics unavailable", file=sys.stderr)
            self.stage = "sol_validation"
            raw = output.read_text(encoding="utf-8").strip()
            parsed = schema_cls.model_validate_json(raw)
            return LLMCallResult(
                text=raw,
                parsed=parsed,
                model_used=f"codex:{MODEL}({EFFORT})",
                latency_ms=elapsed,
                input_tokens=usage.get("input_tokens", 0),
                output_tokens=usage.get("output_tokens", 0),
            )


def dispatch(store, sid, generation):
    """Pass the locked fd to a single macOS worker before returning from Stop."""
    home = store.files.sessions_dir.parent.parent
    if (
        os.getenv("DRIFT_GUARD_CODEX_PERSONAL") != "1"
        or not (home / "installed").is_file()
    ):
        return "disabled"
    with store.lock(sid):
        state = store.read(sid)
        if not state.enabled or state.generation != generation:
            return "stale"
        try:
            with store.worker_lock(sid, generation) as lock:
                fd = lock.fileno()
                cmd = [
                    sys.executable,
                    "-I",
                    "-B",
                    str(Path(__file__).resolve()),
                    sid,
                    generation,
                    str(fd),
                ]
                try:
                    proc = subprocess.Popen(
                        cmd,
                        cwd=Path(__file__).resolve().parents[1],
                        pass_fds=(fd,),
                        stdin=subprocess.DEVNULL,
                        stdout=subprocess.DEVNULL,
                        stderr=subprocess.DEVNULL,
                        start_new_session=True,
                        env=dict(
                            os.environ,
                            DRIFT_GUARD_IN_HOOK="1",
                            DRIFT_GUARD_HOME=str(home),
                        ),
                    )
                except OSError as exc:
                    for job in state.turns:
                        if job.status in ("pending", "running"):
                            engine.fail(job, "launch", exc)
                    store._save(state)
                    return "failed"
                threading.Thread(target=proc.wait, daemon=True).start()
                return "started"
        except BlockingIOError:
            return "active"


if __name__ == "__main__":
    sid, generation, fd = sys.argv[1:]
    if os.environ.get("DRIFT_GUARD_CODEX_PERSONAL") != "1":
        raise SystemExit("Use the project adapter")
    home = Path(os.environ["DRIFT_GUARD_HOME"])
    client = SolJudge(os.environ["DRIFT_GUARD_CODEX_BINARY"], home)
    Store(home).drain(sid, generation, client, inherited=os.fdopen(int(fd), "ab"))
