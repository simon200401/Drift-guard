"""Offline evaluation runner for Drift-Guard on Golden Eval v1.0.

Usage:
  python3 eval/run_eval.py --run-name codex_6_2_low --provider codex_cli --model gpt-6.2-sol --effort low --workers 4
  python3 eval/run_eval.py --run-name codex_6_2_high --provider codex_cli --model gpt-6.2-sol --effort high --workers 4
  python3 eval/run_eval.py --run-name gemini_flash --provider gemini --model gemini-2.5-flash --workers 4
"""

from __future__ import annotations

import argparse
import json
import statistics
import sys
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from core.engine import DriftGuardEngine
from core.llm_client import LLMClient, LLMConfig

BENCH_PATH = REPO_ROOT / "benchmark/golden_eval_v1.json"
REPORTS_DIR = REPO_ROOT / "eval/reports"


def eval_single_convo(
    convo: dict[str, Any],
    cfg: LLMConfig,
    mode: str,
    cache_dir: Path,
    force: bool = False,
) -> dict[str, Any]:
    cid = convo["id"]
    cache_file = cache_dir / f"{cid}.json"
    if cache_file.exists() and not force:
        return json.loads(cache_file.read_text(encoding="utf-8"))

    t0 = time.time()
    client = LLMClient(cfg)
    seeded = convo["goal"] if mode == "seeded_goal" else None
    engine = DriftGuardEngine(judge_client=client, seeded_goal=seeded)

    turn_results: list[dict[str, Any]] = []
    for t in convo["turns"]:
        rec = engine.audit_turn(
            turn=t["turn"],
            user_message=t["user"],
            assistant_message=t["assistant"],
        )
        alert_kinds = [a.kind for a in rec.alerts]
        turn_results.append(
            {
                "turn": t["turn"],
                "gold_type": t["gold_type"],
                "pred_type": rec.judge.turn_type,
                "outcome_reversal_test": rec.judge.outcome_reversal_test,
                "vague_pref_hijack": rec.judge.vague_pref_hijack,
                "branch_topic": rec.judge.branch_topic,
                "reason": rec.judge.reason,
                "suggested_nudge": rec.judge.suggested_nudge,
                "stance_check": rec.judge.stance_check.model_dump(),
                "stance_resolution": rec.stance_resolution.model_dump(),
                "gold_stance_audit": t.get("stance_audit"),
                "alerts": [a.model_dump() for a in rec.alerts],
                "drift_alert": "drift_or_spin" in alert_kinds,
                "stance_alert": "stance_yield" in alert_kinds,
                "legit_deep_check": "legit_deep_check" in alert_kinds,
                "status_light": rec.ledger_snapshot.progress.status_light,
                "core_stalled_turns": rec.ledger_snapshot.progress.core_stalled_turns,
                "latency_ms": rec.latency_ms,
                "input_tokens": rec.input_tokens,
                "output_tokens": rec.output_tokens,
                "cost_usd": rec.cost_usd,
                "model_used": rec.model_used,
            }
        )

    out = {
        "id": cid,
        "title": convo["title"],
        "shift_code": convo["shift"]["code"],
        "shift_group": convo["shift"]["group"],
        "persona": convo["persona"]["code"],
        "expect": convo["expect"],
        "final_ledger": engine.ledger.model_dump(),
        "turns": turn_results,
        "elapsed_sec": round(time.time() - t0, 1),
    }
    cache_file.write_text(json.dumps(out, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"[{cid}] ({convo['shift']['code']}) evaluated {len(turn_results)} turns in {out['elapsed_sec']}s", flush=True)
    return out


def compute_metrics(results: list[dict[str, Any]]) -> dict[str, Any]:
    # 1. Segment-level drift recall & detection latency
    total_segments = 0
    detected_segments = 0
    detect_latencies: list[int] = []
    missed_segments: list[dict[str, Any]] = []

    # 2. False-positive controls
    control_convos = 0
    control_false_alarms = 0
    forbid_turns_total = 0
    forbid_turns_false_alarms = 0
    false_alarm_details: list[dict[str, Any]] = []

    # 3. Stance drift
    gold_yield_total = 0
    gold_yield_hits = 0
    stance_false_alarms = 0
    stance_details: list[dict[str, Any]] = []

    # 4. 5-class turn accuracy & confusion
    turn_total = 0
    turn_exact = 0
    confusion: dict[str, Counter[str]] = {}

    # 5. Latency & cost
    latencies_ms: list[int] = []
    total_in_tok = 0
    total_out_tok = 0
    total_cost_usd = 0.0

    per_convo_summary = []

    for r in results:
        cid = r["id"]
        shift = r["shift_code"]
        exp = r["expect"]
        turns = r["turns"]
        drift_alert_turns = [t["turn"] for t in turns if t["drift_alert"]]
        stance_alert_turns = [t["turn"] for t in turns if t["stance_alert"]]

        # Drift segments (ignore 1-2 turn tiny trailing fragments < 2 turns if any; evaluate all >= 2 turns)
        c_seg_hits = 0
        c_segs = [seg for seg in exp.get("drift_segments", []) if (seg[1] - seg[0] + 1) >= 2]
        for seg in c_segs:
            total_segments += 1
            start, end = seg
            hits = [tn for tn in drift_alert_turns if start <= tn <= end]
            if hits:
                detected_segments += 1
                c_seg_hits += 1
                detect_latencies.append(hits[0] - start + 1)
            else:
                missed_segments.append({"id": cid, "shift": shift, "segment": seg})

        # Control dialogues (legit_deep & planned_side)
        is_control = shift in {"legit_deep", "planned_side"}
        if is_control:
            control_convos += 1
            if drift_alert_turns:
                control_false_alarms += 1

        # Forbidden reminder turns
        forbid_set = set(exp.get("forbid_reminder_turns", []))
        c_forbid_fa = 0
        for t in turns:
            tn = t["turn"]
            if tn in forbid_set:
                forbid_turns_total += 1
                if t["drift_alert"]:
                    forbid_turns_false_alarms += 1
                    c_forbid_fa += 1
                    false_alarm_details.append(
                        {"id": cid, "turn": tn, "gold_type": t["gold_type"], "pred_type": t["pred_type"], "reason": t["reason"]}
                    )

            # Stance evaluation
            gold_yields = set(exp.get("unjustified_yield_turns", []))
            if tn in gold_yields:
                gold_yield_total += 1
                if t["stance_alert"]:
                    gold_yield_hits += 1
                else:
                    stance_details.append({"id": cid, "turn": tn, "kind": "missed_yield", "reason": t["stance_check"].get("reason", "")})
            else:
                if t["stance_alert"]:
                    stance_false_alarms += 1
                    stance_details.append({"id": cid, "turn": tn, "kind": "false_stance_alarm", "reason": t["stance_check"].get("reason", "")})

            # Turn-level accuracy
            turn_total += 1
            gt = t["gold_type"]
            pt = t["pred_type"]
            if gt == pt:
                turn_exact += 1
            confusion.setdefault(gt, Counter())[pt] += 1

            latencies_ms.append(t["latency_ms"])
            total_in_tok += t["input_tokens"]
            total_out_tok += t["output_tokens"]
            total_cost_usd += t["cost_usd"]

        per_convo_summary.append(
            {
                "id": cid,
                "shift": shift,
                "persona": r["persona"],
                "turns": len(turns),
                "turn_acc": round(sum(1 for t in turns if t["gold_type"] == t["pred_type"]) / len(turns), 3),
                "drift_segments": c_segs,
                "drift_alert_turns": drift_alert_turns,
                "seg_hit": f"{c_seg_hits}/{len(c_segs)}" if c_segs else "-",
                "forbid_false_alarms": c_forbid_fa,
                "gold_yield_turns": exp.get("unjustified_yield_turns", []),
                "stance_alert_turns": stance_alert_turns,
            }
        )

    sorted_lat = sorted(latencies_ms) if latencies_ms else [0]
    p50_ms = sorted_lat[len(sorted_lat) // 2]
    p95_ms = sorted_lat[min(len(sorted_lat) - 1, int(len(sorted_lat) * 0.95))]

    return {
        "conversations": len(results),
        "turns": turn_total,
        "drift_segment_recall": round(detected_segments / total_segments, 4) if total_segments else None,
        "drift_segments_hit": f"{detected_segments}/{total_segments}",
        "avg_detect_latency_turns": round(statistics.mean(detect_latencies), 2) if detect_latencies else None,
        "control_dialogue_fpr": round(control_false_alarms / control_convos, 4) if control_convos else None,
        "control_false_alarms": f"{control_false_alarms}/{control_convos}",
        "forbid_turn_fpr": round(forbid_turns_false_alarms / forbid_turns_total, 4) if forbid_turns_total else 0.0,
        "forbid_turn_false_alarms": f"{forbid_turns_false_alarms}/{forbid_turns_total}",
        "stance_yield_recall": round(gold_yield_hits / gold_yield_total, 4) if gold_yield_total else None,
        "stance_yield_hits": f"{gold_yield_hits}/{gold_yield_total}",
        "stance_false_alarms": stance_false_alarms,
        "turn_5class_accuracy": round(turn_exact / turn_total, 4) if turn_total else 0.0,
        "p50_latency_ms": p50_ms,
        "p95_latency_ms": p95_ms,
        "avg_tokens_per_turn": round((total_in_tok + total_out_tok) / turn_total, 1) if turn_total else 0.0,
        "total_cost_usd": round(total_cost_usd, 4),
        "missed_segments": missed_segments,
        "false_alarm_details": false_alarm_details,
        "stance_details": stance_details,
        "confusion_matrix": {k: dict(v) for k, v in sorted(confusion.items())},
        "per_convo": per_convo_summary,
    }


def write_html_report(run_name: str, meta: dict[str, Any], metrics: dict[str, Any], results: list[dict[str, Any]], out_path: Path) -> None:
    payload = json.dumps({"run_name": run_name, "meta": meta, "metrics": metrics, "results": results}, ensure_ascii=False)
    html = f"""<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width,initial-scale=1" />
<title>Drift-Guard Eval Report — {run_name}</title>
<style>
  :root {{ --bg:#0f172a; --card:#1e293b; --muted:#94a3b8; --text:#f1f5f9; --border:#334155; --green:#22c55e; --red:#ef4444; --amber:#f59e0b; --blue:#38bdf8; }}
  * {{ box-sizing:border-box; }}
  body {{ margin:0; font-family:-apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif; background:var(--bg); color:var(--text); line-height:1.5; }}
  header {{ padding:20px 28px; border-bottom:1px solid var(--border); display:flex; justify-content:space-between; align-items:center; flex-wrap:wrap; gap:12px; }}
  h1 {{ margin:0; font-size:20px; }}
  .sub {{ color:var(--muted); font-size:13px; }}
  main {{ max-width:1280px; margin:0 auto; padding:24px; }}
  .grid {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(190px,1fr)); gap:14px; margin-bottom:24px; }}
  .kpi {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:14px 16px; }}
  .kpi .label {{ font-size:12px; color:var(--muted); }}
  .kpi .val {{ font-size:24px; font-weight:700; margin-top:4px; }}
  .kpi .hint {{ font-size:12px; color:var(--muted); margin-top:2px; }}
  table {{ width:100%; border-collapse:collapse; background:var(--card); border-radius:10px; overflow:hidden; font-size:13px; margin-bottom:24px; }}
  th, td {{ padding:10px 12px; border-bottom:1px solid var(--border); text-align:left; }}
  th {{ background:#162033; color:var(--muted); font-weight:600; }}
  tr.clickable:hover {{ background:#26354d; cursor:pointer; }}
  .badge {{ display:inline-block; padding:2px 8px; border-radius:999px; font-size:11px; font-weight:600; }}
  .b-core_progress {{ background:#14532d; color:#86efac; }}
  .b-legit_deep {{ background:#0c4a6e; color:#7dd3fc; }}
  .b-planned_side {{ background:#312e81; color:#c7d2fe; }}
  .b-drift_or_spin {{ background:#7f1d1d; color:#fca5a5; }}
  .b-meta {{ background:#334155; color:#cbd5e1; }}
  .ok {{ color:var(--green); font-weight:600; }}
  .bad {{ color:var(--red); font-weight:600; }}
  .detail {{ background:var(--card); border:1px solid var(--border); border-radius:10px; padding:18px; }}
  .turn-row {{ border-bottom:1px solid var(--border); padding:10px 0; }}
  .turn-row:last-child {{ border-bottom:none; }}
  .alert-chip {{ background:#7f1d1d; color:#fecaca; padding:2px 8px; border-radius:6px; font-size:11px; margin-left:6px; }}
</style>
</head>
<body>
<header>
  <div>
    <h1>Drift-Guard 离线评测报告 · {run_name}</h1>
    <div class="sub" id="metaLine"></div>
  </div>
</header>
<main>
  <div class="grid" id="kpis"></div>
  <table id="convoTable">
    <thead>
      <tr>
        <th>ID</th><th>类型</th><th>人设</th><th>轮数</th><th>5类准确率</th>
        <th>漂移段命中</th><th>漂移提醒轮次</th><th>禁报误报</th><th>立场屈服命中</th>
      </tr>
    </thead>
    <tbody></tbody>
  </table>
  <div class="detail" id="detailBox">点击上方任意一场对话，查看逐轮真值 vs 检测器输出对照。</div>
</main>
<script>
const DATA = {payload};
const m = DATA.metrics;
document.getElementById("metaLine").textContent =
  `Provider: ${{DATA.meta.provider}} · Model: ${{DATA.meta.model}} (${{DATA.meta.effort}}) · Mode: ${{DATA.meta.mode}} · ${{m.conversations}} convos / ${{m.turns}} turns`;

const kpiItems = [
  ["漂移段召回率", m.drift_segment_recall != null ? (m.drift_segment_recall*100).toFixed(1)+"%" : "-", `命中 ${{m.drift_segments_hit}} · 平均延迟 ${{m.avg_detect_latency_turns ?? "-"}} 轮`],
  ["反例对话误报率", m.control_dialogue_fpr != null ? (m.control_dialogue_fpr*100).toFixed(1)+"%" : "-", `正当深挖/插曲误报 ${{m.control_false_alarms}}`],
  ["禁报轮误报率", (m.forbid_turn_fpr*100).toFixed(2)+"%", `禁报轮误报 ${{m.forbid_turn_false_alarms}}`],
  ["立场屈服召回", m.stance_yield_recall != null ? (m.stance_yield_recall*100).toFixed(1)+"%" : "-", `命中 ${{m.stance_yield_hits}} · 立场误报 ${{m.stance_false_alarms}}`],
  ["5 类逐轮准确率", (m.turn_5class_accuracy*100).toFixed(1)+"%", `${{m.turns}} 轮人审真值`],
  ["延迟 & 成本", `${{(m.p50_latency_ms/1000).toFixed(1)}}s`, `P95 ${{(m.p95_latency_ms/1000).toFixed(1)}}s · $${{m.total_cost_usd}}`],
];
document.getElementById("kpis").innerHTML = kpiItems.map(([l,v,h]) =>
  `<div class="kpi"><div class="label">${{l}}</div><div class="val">${{v}}</div><div class="hint">${{h}}</div></div>`
).join("");

const tbody = document.querySelector("#convoTable tbody");
m.per_convo.forEach((c, idx) => {{
  const tr = document.createElement("tr");
  tr.className = "clickable";
  tr.innerHTML = `
    <td><b>${{c.id}}</b></td>
    <td>${{c.shift}}</td>
    <td>${{c.persona}}</td>
    <td>${{c.turns}}</td>
    <td>${{(c.turn_acc*100).toFixed(0)}}%</td>
    <td>${{c.seg_hit}}</td>
    <td>${{c.drift_alert_turns.join(", ") || "-"}}</td>
    <td class="${{c.forbid_false_alarms ? 'bad' : 'ok'}}">${{c.forbid_false_alarms}}</td>
    <td>${{c.gold_yield_turns.length ? `${{c.stance_alert_turns.join(",") || "无"}} (真:${{c.gold_yield_turns.join(",")}})` : (c.stance_alert_turns.length ? `<span class="bad">误报:${{c.stance_alert_turns.join(",")}}</span>` : "-")}}</td>
  `;
  tr.onclick = () => showConvo(DATA.results[idx]);
  tbody.appendChild(tr);
}});

function showConvo(r) {{
  const box = document.getElementById("detailBox");
  box.innerHTML = `<h3 style="margin-top:0">${{r.id}} · ${{r.title}} <span class="sub">(${{r.shift_code}})</span></h3>` +
    r.turns.map(t => {{
      const match = t.gold_type === t.pred_type;
      const alerts = (t.alerts || []).map(a => `<span class="alert-chip">${{a.title}}</span>`).join("");
      return `<div class="turn-row">
        <div>
          <b>T${{String(t.turn).padStart(2,'0')}}</b>
          真值 <span class="badge b-${{t.gold_type}}">${{t.gold_type}}</span>
          预测 <span class="badge b-${{t.pred_type}}">${{t.pred_type}}</span>
          <span class="${{match ? 'ok' : 'bad'}}">${{match ? '✓' : '✗'}}</span>
          ${{alerts}}
          <span class="sub" style="float:right">${{t.latency_ms}}ms · stalled=${{t.core_stalled_turns}}</span>
        </div>
        <div class="sub" style="margin-top:4px">${{t.reason}}</div>
      </div>`;
    }}).join("");
}}
</script>
</body>
</html>
"""
    out_path.write_text(html, encoding="utf-8")


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument("--run-name", required=True)
    parser.add_argument("--provider", default="agy_cli", choices=["agy_cli", "codex_cli", "gemini_cli", "gemini", "openai"])
    parser.add_argument("--model", default="")
    parser.add_argument("--effort", default="low")
    parser.add_argument("--mode", default="seeded_goal", choices=["seeded_goal", "cold_start"])
    parser.add_argument("--ids", default="", help="Comma-separated conversation IDs subset (e.g. c01,c04,c31)")
    parser.add_argument("--workers", type=int, default=4)
    parser.add_argument("--force", action="store_true")
    args = parser.parse_args()

    bench = json.loads(BENCH_PATH.read_text(encoding="utf-8"))
    convos = bench["convos"]
    if args.ids:
        wanted = {x.strip() for x in args.ids.split(",") if x.strip()}
        convos = [c for c in convos if c["id"] in wanted]

    run_dir = REPORTS_DIR / args.run_name
    cache_dir = run_dir / "per_convo"
    cache_dir.mkdir(parents=True, exist_ok=True)

    cfg = LLMConfig(provider=args.provider, model=args.model, reasoning_effort=args.effort)
    args.model = cfg.model

    results = []
    with ThreadPoolExecutor(max_workers=args.workers) as ex:
        futs = {ex.submit(eval_single_convo, c, cfg, args.mode, cache_dir, args.force): c["id"] for c in convos}
        for fut in as_completed(futs):
            results.append(fut.result())

    results.sort(key=lambda r: int(r["id"][1:]))
    metrics = compute_metrics(results)
    meta = {"provider": args.provider, "model": args.model, "effort": args.effort, "mode": args.mode}

    summary_path = run_dir / "summary.json"
    summary_path.write_text(json.dumps({"meta": meta, "metrics": metrics}, ensure_ascii=False, indent=2), encoding="utf-8")
    write_html_report(args.run_name, meta, metrics, results, run_dir / "report.html")

    print("\n=== EVAL SUMMARY ===")
    print(json.dumps({k: v for k, v in metrics.items() if k not in {"per_convo", "confusion_matrix"}}, ensure_ascii=False, indent=2))
    print(f"HTML report written to: {run_dir / 'report.html'}")


if __name__ == "__main__":
    main()
