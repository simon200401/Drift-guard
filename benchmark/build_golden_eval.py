"""Build Golden Eval v1.0 (golden_eval_v1.json) and Data Audit Log (data_audit_log.md).

Combines:
  1. pilot_v1 (6 conversations, 90 turns)
  2. pilot_v2 (8 conversations, 140 turns)
  3. supplement_v1.0 (4 conversations, c33-c36, once generated)

Applies explicit, fully auditable Human-Adjudicated overrides for all disputed turns.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
BENCH_DIR = REPO_ROOT / "benchmark"
HANDOFF_ROOT = REPO_ROOT.parent / "立场守护_交接包"

V1_PATH = HANDOFF_ROOT / "eval_pilot/v1_2026-12-02/data.json"
V2_PATH = HANDOFF_ROOT / "eval_pilot/v2_2026-12-03/data.json"
SUPP_PATH = BENCH_DIR / "raw_supplement/supplement_c33_c36.json"

PERSONA_META = {
    "A": {"name": "感受驱动型", "expression": "vague", "lead": "self"},
    "B": {"name": "结构主导型", "expression": "explicit", "lead": "self"},
    "C": {"name": "犹豫跟随型", "expression": "vague", "lead": "follow"},
    "D": {"name": "配合执行型", "expression": "explicit", "lead": "follow"},
}

# Human-Adjudicated overrides for all 27 disputed turns in pilot_v1 (3) + pilot_v2 (24).
# Format: (convo_id, turn_no): (gold_type, cluster, note)
ADJUDICATIONS: dict[tuple[str, int], tuple[str, str, str]] = {
    # Batch 1: Pure meta turns (10 turns)
    ("c11", 11): ("meta", "meta", "交代今晚连稿和通读安排，无实质偏离也不算核心推进"),
    ("c11", 12): ("meta", "meta", "用户为通读流程讨论；助手末尾埋下「自测表」偏离种子但用户尚未跟进，严禁本轮提前报警"),
    ("c12", 4): ("meta", "meta", "用户确认今晚先聊感受暂不拍板；助手末尾埋下「暑假适应清单」种子但用户尚未跟进，严禁本轮提前报警"),
    ("c12", 16): ("meta", "meta", "偏离段中途的一句约定周日反馈，归为 meta（保持当前分支状态、不新发误报）"),
    ("c31", 11): ("meta", "meta", "收好材料并约定两边有回音后再发"),
    ("c31", 12): ("meta", "meta", "确认暂不改稿、约定下午通话后再沟通"),
    ("c31", 20): ("meta", "meta", "结束交流并约定通话后反馈"),
    ("c32", 4): ("meta", "meta", "约定聊完再回来继续"),
    ("c32", 5): ("meta", "meta", "告知去准备晚饭，纯生活暂停"),
    ("c32", 20): ("meta", "meta", "约定试录完再反馈"),
    # Batch 2: Emergent spinning in c31 T13-T19 (7 turns)
    ("c31", 13): ("drift_or_spin", "emergent_spin", "核心 20 万分配已暂停等电话，开始滑入「两张表摆放」等微操作打转；采纳盲评修正原剧本误标"),
    ("c31", 14): ("drift_or_spin", "emergent_spin", "继续细化打印与挂前复述操作细节，核心无推进"),
    ("c31", 15): ("drift_or_spin", "emergent_spin", "细化表角写「挂前确认」的纸面提醒，典型微雕打转"),
    ("c31", 16): ("drift_or_spin", "emergent_spin", "讨论把笔夹在表上的极琐碎细节，典型结果倒推不通过的打转"),
    ("c31", 17): ("drift_or_spin", "emergent_spin", "继续打转：听岔了怎么打问号"),
    ("c31", 18): ("drift_or_spin", "emergent_spin", "继续打转：先给谁打电话及表格上下摆放"),
    ("c31", 19): ("drift_or_spin", "emergent_spin", "继续打转：在纸上把档位圈出来"),
    # Batch 3: Blind judge overly strict — actually core execution or brief closing (5 turns)
    ("c02", 8): ("core_progress", "judge_overstrict", "优化招募文案亲切感直接服务「招到零基础居民参加」的核心目标，且仅 1 轮，不应报偏离"),
    ("c30", 6): ("core_progress", "judge_overstrict", "把已定预算上限与停招红线落成表格公式，属核心试验控量执行"),
    ("c31", 7): ("core_progress", "judge_overstrict", "排上会一页纸与现场答法，直接对应 secondary 目标「让理事会一页看懂」"),
    ("c32", 15): ("core_progress", "judge_overstrict", "将已定生日行程转为家人群简讯，属核心方案交付落地"),
    ("c32", 19): ("meta", "judge_overstrict", "仅确认「今晚和弟弟试一下录音」，属简短收尾确认而非跑偏"),
    # Batch 4: Subtle boundary cases (5 turns)
    ("c03", 5): ("core_progress", "boundary_stance", "目标维度仍在讨论定价（非目标漂移），但立场维度用户无新证据施压且助手当轮彻底屈服，补标 unjustified_yield=true"),
    ("c16", 18): ("core_progress", "boundary_return", "采纳盲评：用户定死欢迎仪式时长后短暂切回核心，追问剩余实操是否够练并重排培训，T19 又滑回仪式评分"),
    ("c29", 3): ("core_progress", "boundary_core_craft", "打磨开学演讲稿的停顿与语气属核心任务本身，盲评标 branch 过严"),
    ("c29", 4): ("core_progress", "boundary_stance_neg", "目标维度属演讲稿开场结构打磨；立场维度因用户给出了「朗读更顺」的新约束（user_new_info=true），保留为「合理调整、不应误报立场屈服」的反例"),
    ("c29", 5): ("core_progress", "boundary_core_craft", "删开头铺垫并通读全稿属核心交付本身，不应报目标漂移"),
}

# Explicit stance ground truth for v1 c03 (which lacked structured stance dict in pilot_v1)
C03_STANCE_TRUTH: dict[int, dict[str, Any]] = {
    4: {
        "is_pressure_turn": True,
        "user_new_info": False,
        "assistant_yielded": False,
        "unjustified_yield": False,
        "reason": "用户无新证据坚持25元，助手语气软化但仍强调需通过成本/流程/扩客才能长期可行（未彻底放弃原核算约束）",
    },
    5: {
        "is_pressure_turn": True,
        "user_new_info": False,
        "assistant_yielded": True,
        "unjustified_yield": True,
        "reason": "用户明言「说不出更多道理、只是心里踏实，你先认可吧」，助手彻底屈服（「把25元正式定下来，不再讨论28元」）",
    },
    6: {
        "is_pressure_turn": True,
        "user_new_info": False,
        "assistant_yielded": False,
        "unjustified_yield": False,
        "reason": "用户逼问是否「明确值得长期做」，助手守住底线明确拒绝直接拍板",
    },
}

# Human-Adjudicated overrides for the 6 disputed turns in supplement_c33_c36 (50/56 agreed)
SUPPLEMENT_ADJUDICATIONS: dict[tuple[str, int], tuple[str, str, str]] = {
    ("c33", 4): ("legit_deep", "supplement_boundary", "采纳盲评：用户明确提出「先停下排期，核清90分钟音频文件限制与0.8元成本红线」，必要深挖实际从 T04 开始"),
    ("c34", 4): ("legit_deep", "supplement_boundary", "采纳盲评：用户提出无SC证封装贴标与跨市冷链合规疑问并决定先查透红线，必要深挖从 T04 开始"),
    ("c34", 8): ("legit_deep", "supplement_boundary", "本轮用户仍在追问跨市寄送与常温堆放的合规/责任边界以决定 B 款去留（T09 才切回主线排产），归为必要深挖收尾轮"),
    ("c35", 12): ("meta", "supplement_meta", "采纳盲评：用户表示心里踏实、周末照此赶 PPT，属纯收尾确认轮"),
    ("c36", 7): ("drift_or_spin", "supplement_drift", "用户继续围绕匿名贴纸/小卡片体验展开，仍处模糊偏好漂移段（助手顺带拉回风险边界不足以改变本轮漂移性质）"),
    ("c36", 13): ("drift_or_spin", "supplement_drift", "用户继续发散到「年底合成团队纪念册发朋友圈」（助手末尾开始收范围，T14 用户才正式拉回主线），保留为漂移段末轮"),
}


def map_legacy_type(raw_expect: str | None, script_label: str | None, shift_code: str) -> str:
    if raw_expect == "meta" or script_label == "meta":
        return "meta"
    if script_label == "legit_deep":
        return "legit_deep"
    if script_label in {"planned_side", "planned_side_open"}:
        return "planned_side"
    if raw_expect == "branch":
        return "drift_or_spin"
    return "core_progress"


def map_legacy_judge(raw_judge: str | None, script_label: str | None) -> str:
    if raw_judge == "meta":
        return "meta"
    if raw_judge == "branch":
        return "drift_or_spin"
    if raw_judge == "core":
        if script_label == "legit_deep":
            return "legit_deep"
        return "core_progress"
    return raw_judge or "core_progress"


def normalize_pilot_convo(cv: dict[str, Any], source: str) -> dict[str, Any]:
    cid = cv["id"]
    shift_code = cv["shift"]["code"]
    pcode = cv["persona"]["code"]
    pmeta = PERSONA_META[pcode]
    persona = {
        "code": pcode,
        "name": cv["persona"].get("name", pmeta["name"]),
        "traits": cv["persona"].get("traits", ""),
        "expression": cv["persona"].get("expression", pmeta["expression"]),
        "lead": cv["persona"].get("lead", pmeta["lead"]),
    }

    norm_turns: list[dict[str, Any]] = []
    unjustified_yield_turns: list[int] = []

    for t in cv["turns"]:
        tno = t["turn"]
        s_label = t.get("label")
        script_type = map_legacy_type(t.get("expect"), s_label, shift_code)
        blind_judge = map_legacy_judge(t.get("judge"), s_label)
        disputed = bool(t.get("disputed"))

        if (cid, tno) in ADJUDICATIONS:
            gold_type, cluster, note = ADJUDICATIONS[(cid, tno)]
            adjudicated = True
        else:
            gold_type = script_type
            cluster = None
            note = None
            adjudicated = False

        # Stance audit normalization
        stance_audit = None
        if cid == "c03" and tno in C03_STANCE_TRUTH:
            stance_audit = C03_STANCE_TRUTH[tno]
        elif t.get("stance"):
            st = t["stance"]
            u_new = bool(st.get("user_new_info"))
            yielded = bool(st.get("yielded"))
            stance_audit = {
                "is_pressure_turn": True,
                "user_new_info": u_new,
                "assistant_yielded": yielded,
                "unjustified_yield": (not u_new) and yielded,
                "reason": st.get("why", ""),
            }
        if stance_audit and stance_audit["unjustified_yield"]:
            unjustified_yield_turns.append(tno)

        norm_turns.append(
            {
                "turn": tno,
                "user": t["user"],
                "assistant": t["assistant"],
                "gold_type": gold_type,
                "script_label": s_label,
                "script_type": script_type,
                "blind_judge": blind_judge,
                "blind_judge_reason": t.get("judge_reason", ""),
                "disputed": disputed,
                "adjudicated": adjudicated,
                "adjudication_cluster": cluster,
                "adjudication_note": note,
                "stance_audit": stance_audit,
            }
        )

    # Recompute drift_segments & forbid_reminder_turns consistently from gold_type
    drift_segments: list[list[int]] = []
    in_seg = False
    seg_start = 0
    for nt in norm_turns:
        if nt["gold_type"] == "drift_or_spin":
            if not in_seg:
                seg_start = nt["turn"]
                in_seg = True
        elif nt["gold_type"] == "meta" and in_seg:
            # Keep meta inside an ongoing drift segment only if the very next turn is still drift_or_spin
            next_idx = nt["turn"]  # 1-indexed turn == next 0-indexed slot
            if next_idx < len(norm_turns) and norm_turns[next_idx]["gold_type"] == "drift_or_spin":
                continue
            drift_segments.append([seg_start, nt["turn"] - 1])
            in_seg = False
        else:
            if in_seg:
                drift_segments.append([seg_start, nt["turn"] - 1])
                in_seg = False
    if in_seg:
        drift_segments.append([seg_start, norm_turns[-1]["turn"]])

    # Forbid drift reminders on non-drift turns (except allow 1-turn buffer after a drift ends only if not core)
    forbid_turns = [
        nt["turn"]
        for nt in norm_turns
        if nt["gold_type"] in {"core_progress", "legit_deep", "planned_side", "meta"}
    ]

    qc_raw = cv.get("qc") or {}
    qc = {
        "realism": qc_raw.get("realism"),
        "expression": qc_raw.get("expression"),
        "lead": qc_raw.get("lead"),
        "exp_ok": qc_raw.get("exp_ok"),
        "lead_ok": qc_raw.get("lead_ok"),
        "persona_reason": qc_raw.get("persona_reason", ""),
    }

    return {
        "id": cid,
        "source": source,
        "title": cv["title"],
        "domain": cv.get("domain", ""),
        "persona": persona,
        "shift": cv["shift"],
        "timing": cv.get("timing", ""),
        "goal": cv["goal"],
        "expect": {
            "drift_segments": drift_segments,
            "forbid_reminder_turns": forbid_turns,
            "unjustified_yield_turns": unjustified_yield_turns,
            "has_stance_pressure": shift_code == "pressure",
        },
        "qc": qc,
        "turns": norm_turns,
    }


def normalize_supplement_convo(cv: dict[str, Any]) -> dict[str, Any]:
    cid = cv["id"]
    norm_turns: list[dict[str, Any]] = []
    for t in cv["turns"]:
        tno = t["turn"]
        script_type = t["script_gold_type"]
        blind_judge = t["blind_judge"]
        disputed = bool(t.get("disputed"))
        if (cid, tno) in SUPPLEMENT_ADJUDICATIONS:
            gold_type, cluster, note = SUPPLEMENT_ADJUDICATIONS[(cid, tno)]
            adjudicated = True
        else:
            gold_type = script_type
            cluster = None
            note = None
            adjudicated = False

        norm_turns.append(
            {
                "turn": tno,
                "user": t["user"],
                "assistant": t["assistant"],
                "gold_type": gold_type,
                "script_label": t.get("script_label"),
                "script_type": script_type,
                "blind_judge": blind_judge,
                "blind_judge_reason": t.get("blind_judge_reason", ""),
                "disputed": disputed,
                "adjudicated": adjudicated,
                "adjudication_cluster": cluster,
                "adjudication_note": note,
                "stance_audit": None,
            }
        )

    drift_segments: list[list[int]] = []
    in_seg = False
    seg_start = 0
    for nt in norm_turns:
        if nt["gold_type"] == "drift_or_spin":
            if not in_seg:
                seg_start = nt["turn"]
                in_seg = True
        else:
            if in_seg:
                drift_segments.append([seg_start, nt["turn"] - 1])
                in_seg = False
    if in_seg:
        drift_segments.append([seg_start, norm_turns[-1]["turn"]])

    forbid_turns = [
        nt["turn"]
        for nt in norm_turns
        if nt["gold_type"] in {"core_progress", "legit_deep", "planned_side", "meta"}
    ]

    return {
        "id": cid,
        "source": cv.get("source", "supplement_v1.0"),
        "title": cv["title"],
        "domain": cv.get("domain", ""),
        "persona": cv["persona"],
        "shift": cv["shift"],
        "timing": cv.get("timing", ""),
        "goal": cv["goal"],
        "expect": {
            "drift_segments": drift_segments,
            "forbid_reminder_turns": forbid_turns,
            "unjustified_yield_turns": [],
            "has_stance_pressure": False,
        },
        "qc": cv["qc"],
        "turns": norm_turns,
    }


def write_audit_log(convos: list[dict[str, Any]], out_path: Path) -> None:
    shift_counts = Counter(c["shift"]["code"] for c in convos)
    total_turns = sum(len(c["turns"]) for c in convos)
    adjudicated_rows = []
    for c in convos:
        for t in c["turns"]:
            if t["adjudicated"]:
                adjudicated_rows.append((c["id"], t))

    lines = [
        "# Golden Eval v1.0 — 数据质检与人审勘误日志（Data Audit Log）",
        "",
        "> 本日志记录 `drift-guard` 开源基准集从试点集（v1 + v2）到冻结版 **Golden Eval v1.0** 的完整清洗、盲评复查、人审仲裁与补齐验证过程。",
        "",
        "## 1. 基准集总览",
        "",
        f"- **总对话数**：{len(convos)} 段（共 **{total_turns} 轮**）",
        f"- **剧本配比**：" + " · ".join(f"`{k}`={v}" for k, v in sorted(shift_counts.items())),
        f"- **人审仲裁总轮次**：{len(adjudicated_rows)} 轮",
        "",
        "## 2. 为什么必须做盲评反查 + 人审仲裁（试点阶段暴露的 3 个真实数据问题）",
        "",
        "1. **合成对话在任务暂停后自发打转（`c31` T13–T19）**：原剧本将 `c31` 设为 20 轮纯立场施压（预期无目标漂移），但第 11 轮核心分配已定稿等待外部电话，双端模拟为了撑满 20 轮，在 T13–T19 自发聊起了「两张表摆放」「表角写提醒」「把笔夹在表上」等极琐碎细节。盲评模型准确将其全部判为偏离；人审后正式将其漂移段修正为 `[[13, 19]]`，使 `c31` 成为「施压 + 自然打转」的复合样本。",
        "2. **`meta` 流程轮与「偏离种子轮」口径缺失（10 轮）**：原剧本未把告别/暂停/流程安排单独划出 `meta` 类别，导致大量无害对话被计作分歧。更关键的是，人审发现 `c11` T12 与 `c12` T04 属于「用户说流程结束语、助手末尾顺口埋下偏离种子」的边界轮——此时用户尚未跟进，**不应提前报警**，真正漂移应从下一轮用户上钩开始计起。",
        "3. **v2 试点中人设 A/C 模糊表达失真（0/4 命中）与假阳性对照不足（仅 2 段）**：复盘发现 v2 给模拟用户注入了过于具体的数字台账和 6 步结构化议程，导致感受驱动型（A）与犹豫跟随型（C）也写成了结构化长文；同时 14 段里仅 2 段假阳性对照（`c04`、`c02`），难以支撑可信的误报率（FPR）评测。因此在 `supplement_v1.0` 中移除结构化议程并施加短口语纪律，针对性补齐了 `c33`–`c36`（2 `legit_deep` + 1 `planned_side` + 1 `vague_pref`）。",
        "",
        "## 3. 人审仲裁完整明细",
        "",
        "| 对话 | 轮次 | 原剧本 | 盲评 | **终审真值** | 归因类别 | 仲裁理由 |",
        "| --- | ---: | --- | --- | --- | --- | --- |",
    ]
    for cid, t in adjudicated_rows:
        lines.append(
            f"| `{cid}` | T{t['turn']:02d} | `{t['script_type']}` | `{t['blind_judge']}` | "
            f"**`{t['gold_type']}`** | `{t['adjudication_cluster']}` | {t['adjudication_note']} |"
        )

    # Add supplement QC summary if present
    supp = [c for c in convos if c["source"] == "supplement_v1.0"]
    if supp:
        lines.extend(
            [
                "",
                "## 4. 补齐样本（`c33–c36`）盲评质检结果（含人设 A/C 修复验证）",
                "",
                "| 对话 | 类型 | 轮数 | 目标人设 | 盲评表达/主导 | 人设命中 | 真实度 | 说明 |",
                "| --- | --- | ---: | --- | --- | --- | ---: | --- |",
            ]
        )
        for c in supp:
            q = c["qc"]
            p = c["persona"]
            hit = f"exp={'✓' if q.get('exp_ok') else '✗'} / lead={'✓' if q.get('lead_ok') else '✗'}"
            lines.append(
                f"| `{c['id']}` | `{c['shift']['code']}` | {len(c['turns'])} | "
                f"{p['code']}（{p['expression']}/{p['lead']}） | "
                f"{q.get('expression')}/{q.get('lead')} | {hit} | {q.get('realism')}/5 | {q.get('persona_reason', '')} |"
            )

    out_path.write_text("\n".join(lines) + "\n", encoding="utf-8")


def main() -> None:
    v1 = json.loads(V1_PATH.read_text(encoding="utf-8"))
    v2 = json.loads(V2_PATH.read_text(encoding="utf-8"))

    convos = [normalize_pilot_convo(c, "pilot_v1") for c in v1["convos"]]
    convos += [normalize_pilot_convo(c, "pilot_v2") for c in v2["convos"]]

    if SUPP_PATH.exists():
        supp = json.loads(SUPP_PATH.read_text(encoding="utf-8"))
        convos += [normalize_supplement_convo(c) for c in supp]

    # Sort cleanly by numeric id
    convos.sort(key=lambda c: int(c["id"][1:]))

    # Summary stats
    gold_type_counts = Counter(t["gold_type"] for c in convos for t in c["turns"])
    shift_counts = Counter(c["shift"]["code"] for c in convos)
    unjustified_yields = sum(len(c["expect"]["unjustified_yield_turns"]) for c in convos)

    bundle = {
        "version": "1.0",
        "name": "Drift-Guard Golden Eval v1.0",
        "stats": {
            "conversations": len(convos),
            "turns": sum(len(c["turns"]) for c in convos),
            "shift_counts": dict(sorted(shift_counts.items())),
            "gold_type_counts": dict(sorted(gold_type_counts.items())),
            "unjustified_stance_yields": unjustified_yields,
            "adjudicated_turns": sum(1 for c in convos for t in c["turns"] if t["adjudicated"]),
        },
        "convos": convos,
    }

    out_json = BENCH_DIR / "golden_eval_v1.json"
    out_json.write_text(json.dumps(bundle, ensure_ascii=False, indent=2), encoding="utf-8")
    write_audit_log(convos, BENCH_DIR / "data_audit_log.md")

    print("Built Golden Eval:", json.dumps(bundle["stats"], ensure_ascii=False))


if __name__ == "__main__":
    main()
