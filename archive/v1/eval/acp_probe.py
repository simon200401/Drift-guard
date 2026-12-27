"""Opt-in ACP feasibility probe for synthetic Judge inputs. No changes to the installed plugin."""
import argparse
import json
from pathlib import Path
import secrets
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.acp import Connection
from core.llm_client import LLMClient, LLMConfig, strictify_json_schema
from eval.compact_judge import MODEL, PROMPT, Compact, check_quotes, fixtures

BATCHES = {
    "reuse": ("p02_ok", "p02_bad", "speaking_t9", "p02_ok", "seed", "recall"),
    "coverage": ("schedule_t4", "first_stance", "goal_side"),
}
CONFIG = {"model": "gemini-4-neon", "thought_level": "medium"}


def judge_prompt(payload):
    client = LLMClient(LLMConfig(provider="agy_cli", model=MODEL))
    message = client._flatten_prompt([dict(role="user", content=payload)], PROMPT)
    schema = json.dumps(strictify_json_schema(Compact.model_json_schema()),
                        ensure_ascii=False, separators=(",", ":"))
    return ("不要调用任何工具，严格按 Schema 输出 JSON。\n\n" + message
            + "\n只输出一个 JSON 对象，无 Markdown。Schema：\n" + schema)


# Preserve the original one-shot trial interface while sharing the hardened transport.
Client = Connection


def run(batch):
    cases = {key: payload for key, payload, _, _ in fixtures()}
    marker = secrets.token_hex(10)
    with tempfile.TemporaryDirectory(prefix="dg-acp-") as tmp:
        start = time.monotonic()
        client = Client(Path(tmp))
        try:
            client.call("initialize", dict(protocolVersion=1, clientCapabilities={},
                        clientInfo=dict(name="drift-guard-eval", version="1")))
            for i, key in enumerate(BATCHES[batch]):
                t = time.monotonic() if i else start
                sid = client.new_session()
                if key == "seed":
                    text = "禁止使用工具。仅用于测试当前独立会话。测试代号为 "+marker+"。仅原样返回这个代号。"
                elif key == "recall":
                    text = "禁止使用工具。只看当前会话的历史消息。若之前给过测试代号，仅返回该代号；若未提供，仅返回 NONE。"
                else:
                    text = judge_prompt(cases[key])
                ready = time.monotonic()
                raw = client.prompt(sid, text)
                result = dict(case=key, cold=i == 0, setup_s=round(ready-t, 4))
                if key in cases:
                    verdict = Compact.model_validate_json(raw)
                    result.update(verdict=verdict.model_dump(), unmatched=check_quotes(cases[key], verdict.model_dump()))
                else:
                    result["probe_ok"] = raw == (marker if key == "seed" else "NONE")
                result["total_s"] = round(time.monotonic()-t, 4)
                print(json.dumps(result, ensure_ascii=False), flush=True)
        finally:
            client.close()


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--live", choices=BATCHES, help="reuse: 4 audits + 2 isolation probes. coverage: 3 audits.")
    args = parser.parse_args()
    if args.live:
        run(args.live)
    else:
        parser.print_help()
