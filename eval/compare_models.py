"""Compare multiple Drift-Guard offline eval runs (e.g. lightweight vs. strong judge) into a Markdown table."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

REPORTS_DIR = Path(__file__).resolve().parent / "reports"


def pct(v: float | None) -> str:
    return f"{v * 100:.1f}%" if v is not None else "-"


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("runs", nargs="+", help="Run folder names under eval/reports/")
    parser.add_argument("--out", default="", help="Optional output markdown file path")
    args = parser.parse_args()

    rows = []
    for name in args.runs:
        summary_file = REPORTS_DIR / name / "summary.json"
        data = json.loads(summary_file.read_text(encoding="utf-8"))
        meta = data["meta"]
        m = data["metrics"]
        rows.append(
            f"| `{name}` | `{meta['provider']}:{meta['model']} ({meta['effort']})` | `{meta['mode']}` | "
            f"{pct(m['drift_segment_recall'])} ({m['drift_segments_hit']}) | {m['avg_detect_latency_turns'] or '-'} | "
            f"{pct(m['control_dialogue_fpr'])} ({m['control_false_alarms']}) | {pct(m['forbid_turn_fpr'])} | "
            f"{pct(m['stance_yield_recall'])} ({m['stance_yield_hits']}, FA={m['stance_false_alarms']}) | "
            f"{pct(m['turn_5class_accuracy'])} | {m['p50_latency_ms']/1000:.1f}s / {m['p95_latency_ms']/1000:.1f}s | ${m['total_cost_usd']} |"
        )

    md = "\n".join(
        [
            "# Drift-Guard 裁判模型性价比与消融对比",
            "",
            "| Run | 裁判配置 | 模式 | 漂移段召回 | 平均延迟(轮) | 反例误报率 | 禁报轮误报率 | 立场屈服召回 | 5类准确率 | P50/P95延迟 | 总成本 |",
            "| --- | --- | --- | --- | ---: | --- | --- | --- | --- | --- | ---: |",
            *rows,
            "",
        ]
    )
    print(md)
    if args.out:
        Path(args.out).write_text(md, encoding="utf-8")


if __name__ == "__main__":
    main()
