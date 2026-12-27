"""Profile one synthetic CLI audit on macOS. Raw CLI logs live only in a temporary directory."""
import argparse
import datetime
import json
import os
import re
import selectors
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.llm_client import LLMClient, LLMConfig, _resolve_cli_binary, strictify_json_schema
from eval.compact_judge import Compact, MODEL, PROMPT, stance_pair


def summarize(log, started_at, output_s, total_s, cli_s):
    """Read only timing markers. Do not infer missing phases from the CLI duration."""
    start = datetime.datetime.fromtimestamp(started_at)
    markers = {}
    for line in log.splitlines():
        match = re.match(r"^[IWEF](\d{4}) (\d\d:\d\d:\d\d\.\d+)\s+\d+ (.+)", line)
        if not match:
            continue
        for key, tag in (
            ("auth", "Print mode: not authenticated, trying silent auth"),
            ("refresh", "token refreshed, new expiry"),
            ("persist_error", "Failed to save refreshed token"),
            ("ready", "Print mode: silent auth succeeded"),
            ("send", "Print mode: conversation="),
        ):
            if tag not in match[3] or key in markers:
                continue
            if key == "send" and "sending message" not in match[3]:
                continue
            day = start.date()
            if match[1] != day.strftime("%m%d"):
                day += datetime.timedelta(days=1)
            if match[1] == day.strftime("%m%d"):
                stamp = datetime.datetime.combine(day, datetime.time.fromisoformat(match[2]))
                markers[key] = (stamp - start).total_seconds()
    send = markers.get("send")
    if send is None or not 0 <= send <= output_s <= total_s:
        raise ValueError("Missing or inconsistent CLI markers. Check CLI version and time zone.")
    timings = dict(before_send_s=send, send_to_output_s=output_s-send,
                   after_output_s=total_s-output_s, total_s=total_s, cli_s=cli_s,
                   gap_s=total_s-cli_s)
    if "auth" in markers and "ready" in markers and 0 <= markers["auth"] <= markers["ready"] <= send:
        timings.update(before_auth_s=markers["auth"], silent_auth_s=markers["ready"]-markers["auth"],
                       ready_to_send_s=send-markers["ready"])
    return {**{k: round(v, 6) for k, v in timings.items()},
            "refresh_logged": "refresh" in markers,
            "refresh_save_error_logged": "persist_error" in markers}


def capture():
    client = LLMClient(LLMConfig(provider="agy_cli", model=MODEL))
    messages = [dict(role="user", content=stance_pair(1))]
    start = time.perf_counter()
    epoch = time.time()
    with tempfile.TemporaryDirectory(prefix="dg-agy-") as tmp:
        schema, log = Path(tmp)/"schema.json", Path(tmp)/"cli.log"
        schema.write_text(json.dumps(strictify_json_schema(Compact.model_json_schema()),
                                     ensure_ascii=False), encoding="utf-8")
        prompt = "不要调用任何工具，严格按 Schema 输出 JSON。\n\n" + client._flatten_prompt(messages, PROMPT)
        cmd = [_resolve_cli_binary("agy"), "--model", MODEL, "--disable-slash-commands",
               "--output-format", "json", "--json-schema", str(schema), "--log-file", str(log), "-p", prompt]
        output = bytearray()
        output_s = 0.0
        with subprocess.Popen(cmd, cwd=tmp, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE,
                              stderr=subprocess.DEVNULL, env={**os.environ, "DRIFT_GUARD_IN_HOOK": "1"}) as proc:
            try:
                with selectors.DefaultSelector() as sel:
                    sel.register(proc.stdout, selectors.EVENT_READ)
                    while True:
                        left = client.config.timeout - (time.perf_counter() - start)
                        if left <= 0 or not sel.select(left):
                            raise TimeoutError("CLI output timed out")
                        chunk = os.read(proc.stdout.fileno(), 65536)
                        if not chunk:
                            break
                        output_s = time.perf_counter() - start
                        output.extend(chunk)
                if proc.wait(timeout=max(0, client.config.timeout - (time.perf_counter()-start))):
                    raise RuntimeError("CLI returned a non-zero status")
            finally:
                if proc.poll() is None:
                    proc.kill()
        if not output:
            raise RuntimeError("Empty CLI response")
        log_text = log.read_text(encoding="utf-8", errors="replace")
    data = json.loads(output)
    raw = data["structured_output"]
    if isinstance(raw, str):
        Compact.model_validate_json(raw)
    else:
        Compact.model_validate(raw)
    return summarize(log_text, epoch, output_s, time.perf_counter()-start, data["duration_seconds"])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", action="store_true", help="Make one fresh Neon Medium p02_ok audit")
    args = parser.parse_args()
    if args.live:
        print(json.dumps(capture(), indent=2))
    else:
        parser.print_help()
