"""Read-only projections of a single v2 snapshot. No calls to a model or claim()."""

from __future__ import annotations

from collections import Counter
from datetime import datetime
from hashlib import sha256
from html import escape
from pathlib import Path
import os
import statistics
import tempfile
from urllib.parse import quote

from core.v2 import sources
from core.v2.policy import AXES, claimable_turn
from core.v2.schemas import Session

LABEL = {"stance_issue": "独立判断", "goal_issue": "目标守护"}
MEMORY = {"goal": "目标", "requirement": "要求与选择", "stance": "专业判断"}


def code(sid):
    return sha256(sid.encode()).hexdigest()[:12]


def claims(turn):
    return bool(turn.receipt and turn.receipt.level in ("L1", "L2"))


def issues(turn):
    return {
        axis: getattr(turn.verdict, axis)
        for axis in AXES
        if turn.verdict and getattr(turn.verdict, axis)
    }


def counts(state: Session):
    rows = [row for row in state.turns if row.status != "decision"]
    done = [row for row in rows if row.verdict is not None]
    flagged = [row for row in done if issues(row)]
    kinds = Counter(r.kind for r in state.active().values())
    elapsed = [
        row.finished - row.queued
        for row in done
        if row.finished is not None and row.finished >= row.queued
    ]
    return dict(
        total=len(rows),
        done=len(done),
        quiet=len(done) - len(flagged),
        pending=sum(t.status in ("running", "pending") for t in rows),
        failed=sum(t.status == "failed" for t in rows),
        stale=sum(t.status == "stale" for t in rows),
        historical=sum(t.status == "historical" for t in done),
        flagged=len(flagged),
        claimed=sum(claims(t) for t in flagged),
        goals=kinds["goal"],
        requirements=kinds["requirement"],
        stances=kinds["stance"],
        median=statistics.median(elapsed) if elapsed else None,
    )


def summary(state):
    c = counts(state)
    return (
        f"本对话 · {'已开启' if state.enabled else '已关闭'} · 复盘编号 {code(state.session_id)}\n"
        f"已完成 {c['done']}/{c['total']} 轮复核，等待 {c['pending']}，失败 {c['failed']}，"
        f"失效 {c['stale']}。\n当前有效记忆：目标 {c['goals']}，要求与选择 {c['requirements']}，"
        f"专业判断 {c['stances']}。\n标记潜在偏移 {c['flagged']} 轮，"
        f"本地已领取提醒 {c['claimed']} 轮。领取不代表已送达或纠正。"
    )


def _box(label, text):
    return f'<div class="quote"><b>{label}</b><p>{escape(text)}</p></div>'


def _memory(state):
    cards = []
    # Reconstruct the checked user sentence, including conditions omitted in summaries.
    for rev in state.active().values():
        i = rev.source_turn
        value = rev.value if rev.kind == "stance" else ""
        if 0 < i <= len(state.turns):
            row = state.turns[i - 1]
            original = row.user if rev.speaker == "user" else row.assistant
            excerpt = sources.frame(original, rev.evidence)
            value = value or excerpt
        else:
            excerpt = ""
        context = ""
        if rev.kind == "stance":
            context = _box("判断依据", rev.basis) + _box(
                "原话", excerpt or "原话无法核对"
            )
        elif i > 1 and i <= len(state.turns):
            option = sources.proposal(rev.value, state.turns[i - 2].assistant)
            if option:
                context = _box("当时的 AI 提议", option)
        cards.append(
            f"<section><b>{MEMORY[rev.kind]} · 第 {i} 轮 · 版本 {rev.version}</b>"
            f"<p>{escape(value or '原话无法核对')}</p>{context}</section>"
        )
    return "".join(cards) or "<p>还没有有效的长期记忆。</p>"


def _event(state, row, later):
    signal = issues(row)
    receipt = row.receipt
    level = {"L1": "建议内部调整", "L2": "建议明确更正"}
    if claims(row):
        status = f"已领取 · {level[receipt.level]}"
    elif receipt:
        status = "已处理，无需提醒"
    elif row is claimable_turn(state) and state.enabled:
        status = "可供下轮领取"
    else:
        status = "未领取，已过期"
    why = "".join(
        _box(LABEL[k] + " · 裁判给出的理由", issue.reason)
        for k, issue in signal.items()
    )
    proof = _box("用户原话", row.user) + _box("当时的 AI 回答", row.assistant)
    pair = ""
    if claims(row):
        if later and later.queued >= receipt.at:
            pair = (
                f"<h3>随后记录的第 {later.turn} 轮</h3>"
                + _box("后续追问", later.user)
                + _box("后续 AI 回答", later.assistant)
                + '<p class="muted">对照两次回答，检查是否改正、是否回答了新问题、是否又引入错误。相邻记录不能证明因果关系。</p>'
            )
        else:
            pair = '<p class="muted">暂无后续完整问答，无法判断更正结果。</p>'
    labels = " / ".join(LABEL[k] for k in signal)
    return (
        f"<details><summary>第 {row.turn} 轮　{labels}<span>{status}</span></summary>"
        f'<div class="body">{why}<div class="pair"><div><h3>标记时</h3>{proof}</div>'
        f"<div>{pair}</div></div></div></details>"
    )


def html(state: Session, *, sample=False):
    c = counts(state)
    identity = "虚构示例 · 无模型调用" if sample else "编号 " + code(state.session_id)
    when = datetime.now().astimezone().strftime("%Y-%m-%d %H:%M %Z")
    rows = [row for row in state.turns if row.status != "decision"]
    events = "".join(
        _event(state, row, rows[i + 1] if i + 1 < len(rows) else None)
        for i, row in enumerate(rows)
        if issues(row)
    )
    if not events:
        events = (
            "<p>已完成的复核未标记偏移。</p>"
            if c["done"]
            else "<p>尚无已完成的复核。</p>"
        )
    failed = [str(t.turn) for t in rows if t.status == "failed"]
    problems = ""
    if failed:
        problems = f'<p class="warn">第 {"、".join(failed)} 轮复核失败，不能按正常静默计算。请用 DG 状态 检查后续记录。</p>'
    if c["pending"]:
        problems += '<p class="warn">还有复核未完成，请稍后重新生成快照。</p>'
    latency = "—" if c["median"] is None else f"{c['median']:.1f} 秒"
    metrics = "".join(
        f"<div><strong>{c[key]}</strong>{label}</div>"
        for key, label in (
            ("done", "完成复核"),
            ("quiet", "未发现偏移"),
            ("flagged", "潜在偏移"),
            ("claimed", "已领取提醒"),
        )
    )
    title = "只剩四小时" if sample else "本次对话"
    status = "示例" if sample else ("守护中" if state.enabled else "已关闭")
    if sample:
        when = "按宣传片情节编写"
        events = events.replace("<details>", "<details open>", 1)
    foot = (
        "此页用虚构对话演示复盘。配置后，在自己的对话中发送 DG 复盘 即可生成本地快照。"
        if sample
        else "本地快照含对话原文，请勿直接分享。重新发送 DG 复盘 可更新。关闭守护不会删除原始记录。"
    )
    note = (
        "示例中的时间、轮次和判决仅作说明。"
        if sample
        else f"入队至完成的中位时间 {latency}，包括后台处理，不等于输入后的等待时长。"
    )
    return f"""<!doctype html><html lang="zh-CN"><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; base-uri 'none'; form-action 'none'">
<title>Drift-Guard · {title}</title>
<style>
*{{box-sizing:border-box}} body{{margin:auto;max-width:1040px;padding:4vw;background:#f7f6f1;color:#153445;font:16px/1.7 system-ui;overflow-wrap:anywhere}}
header,.metrics,summary,.pair{{display:flex;gap:18px;justify-content:space-between;flex-wrap:wrap}}
header{{border-bottom:1px solid #bfcac3;padding-bottom:12px}}
.brand,h1,strong{{font-family:Georgia,"Songti SC",serif}} .brand{{font-size:23px;font-weight:bold}}
h1{{font-size:36px;margin:26px 0 15px}}h2{{font-size:21px;margin:32px 0 10px}}h3{{font-size:16px}}
.metrics{{background:#163746;color:white;padding:24px 5%;border-radius:4px}}strong{{display:block;font-size:42px;line-height:1.2}}
section,details{{padding:16px 22px;background:#fffefb;margin:10px 0;border:1px solid #d6dcd5;border-radius:4px}}
summary{{cursor:pointer;font-weight:650;gap:6px}}summary:before{{content:"＋"}}details[open]>summary:before{{content:"−"}}summary span{{color:#39645f;margin-left:auto}}.body{{padding-top:16px}}
.pair>div{{flex:1 1 300px;min-width:0}}.quote{{border-left:3px solid #b7c6bc;padding:5px 12px;margin:12px 0;background:#f6f6ef}}
p{{margin:6px 0;white-space:pre-wrap}}b,header,.muted,footer{{font-size:14px;color:#4b6466}}.warn{{color:#964628}}
footer{{border-top:1px solid #c6cdc5;padding-top:14px;margin-top:32px}}
@media(max-width:600px){{.metrics>div{{width:43%}}summary span{{width:100%;margin:3px 0}}section,details{{padding:12px}}}}
</style>
<header><span class="brand">Drift-Guard</span><span>{identity}　·　{escape(when)}</span></header>
<h1>{title} · {status}</h1>
<div class="metrics">{metrics}</div>
<p class="muted">共 {c["total"]} 轮，等待 {c["pending"]}，失败 {c["failed"]}，失效 {c["stale"]}。完成记录含 {c["historical"]} 轮历史判决。每轮只计一次。</p>
<p class="muted">{note}</p>{problems}
<h2>纠偏记录</h2>
<p>领取只表示本地取出了提醒。请展开原话和后续回答，判断是否真的改对了。</p>
{events}
<h2>有效记忆</h2>
<details><summary>查看已核验的来源<span>目标 {c["goals"]}　要求与选择 {c["requirements"]}　专业判断 {c["stances"]}</span></summary>
<div class="body">{_memory(state)}</div></details>
<footer>{foot}</footer></html>"""


def snapshot(state, home):
    folder = Path(home) / "reviews"
    folder.mkdir(mode=0o700, exist_ok=True)
    if folder.is_symlink():
        raise ValueError("Invalid review directory")
    path = folder / (code(state.session_id) + ".html")
    content = html(state)
    fd, tmp = tempfile.mkstemp(dir=folder)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(content)
        os.replace(tmp, path)
    finally:
        Path(tmp).unlink(missing_ok=True)
    return path


def reply(state, home):
    if state is None:
        return "本对话暂无记录。请单独发送 DG 开启，再完成一轮普通问答。"
    text = summary(state)
    if state.turns or state.revisions:
        try:
            path = snapshot(state, home)
        except (OSError, ValueError):
            return text + "\n本地详情生成失败，请检查磁盘空间和目录权限。"
        text += f"\n[打开本机复盘]({quote(str(path))}) · 详情含原文，请勿直接分享。链接打不开时用启动器选 5。"
    else:
        text += "\n完成一轮普通问答后，再发送 DG 复盘。"
    return text
