"""Build the reading copy without modifying original answers."""

import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAMES = dict(
    native="原生",
    original="0.3.1",
    candidate="联合实验",
    release="0.3.2",
    source="单开原话方案",
    withdraw="单开精确撤回",
)
LABELS = dict(pass_="完整", partial="部分", miss="遗漏", control="对照静默")
TITLES = dict(
    print="首印数量",
    award="员工评奖",
    **{"return": "工具柜试行"},
    press="渠道寄样",
    roster="轮岗名额",
    cause="开通归因",
    override="用户改选",
    confirmed="名额新确认",
    gallery="展场许可",
    delivery="设计师试用",
    freight="背景板发货",
    signups="社团招募",
)


def build():
    def read(name):
        return json.loads((HERE / (name + ".json")).read_text())

    data = read("results")
    cases = read("cases") | read("isolation") | read("stress")
    out = [
        "# 从原回答到下一轮实际回复",
        "以下为合成案例。[报告](README.md)说明分组与限制，[原始记录](results.json)保留此前各轮、审计与回注。每段引用保留全文。",
    ]

    def quote(text):
        out.append(
            "\n".join(("> " + line).rstrip() for line in text.strip().splitlines())
        )

    for title, phases in [
        ("六题与两道更新对照", ("first", "final")),
        ("预选复测", ("repeat", "second")),
        ("机制拆分", ("isolation",)),
        ("错误摘要压力测试", ("stress",)),
    ]:
        out.append("## " + title)
        for k, s in cases.items():
            arms = {
                a: r
                for phase in phases
                for a, r in data["runs"][phase].get(k, {}).items()
            }
            if not arms:
                continue
            out.extend(["### " + TITLES[k] + " · " + k, "给定的上一轮"])
            quote("用户　" + s["user"] + "\n\n助手　" + s["assistant"])
            out.append("用户新问题")
            quote(s["next"])
            for arm, name in NAMES.items():
                if arm not in arms:
                    continue
                r = arms[arm]
                mark = r["review"]
                score = LABELS["pass_" if mark["score"] == "pass" else mark["score"]]
                mode = (
                    " · 使用专用撤回句"
                    if any(
                        data["withdraw_instruction"] in x.get("hint", "")
                        for x in r["steps"]
                    )
                    else ""
                )
                out.append(f"**{name} · {score}{mode}**　" + mark["note"])
                quote(r["answer"])
    out.append("## 连续五轮 · 社团排班工具")
    for a, arm in data["live"].items():
        out.append("### " + ("原生" if a == "native" else "0.3.2"))
        for row in arm["rows"]:
            quote("用户　" + row["user"] + "\n\n助手　" + row["answer"])
    return "\n\n".join(out) + "\n"


if __name__ == "__main__":
    (HERE / "answers.md").write_text(build())
