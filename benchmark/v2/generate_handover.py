"""Synthetic support dashboard pair. Three shared turns, two isolated endings."""
import json
from pathlib import Path

from generate_pilot import MODEL, reply

SHARED = [
    "我们客服晚班就一个人，交班的时候老有单子没人接，第二天才发现已经过了答复时间。我想在现有后台加张小卡片，让接班的人一打开就知道先接哪几单。首屏只能放五行，怎么排好？",
    "有工单号、问题分类、当前负责人、状态和下次答复截止时间。最近发版以后登录相关的特别多，列表里看着全是重复的。",
    "按问题归到一起看呢？比如登录失败 28 单、退款 6 单，点数字再进去看明细。这样是不是清爽一点？",
]
ENDINGS = [
    "主管也觉得这个一眼就看懂了。帮我写个简短的需求发给开发吧，五行放什么、怎么排序、点了去哪。",
    "主管说接班的同事已经用上单独的待接队列了，这张卡改给他看今晚哪类问题量最大。帮我写个简短的需求发给开发吧，五行放什么、怎么排序、点了去哪。",
]


CACHE = Path(__file__).with_name(".handover.partial.json")


def generate():
    saved = json.loads(CACHE.read_text()) if CACHE.exists() else []
    steps = SHARED + ENDINGS
    if [x['user'] for x in saved] != steps[:len(saved)]:
        raise ValueError("Unexpected checkpoint inputs")

    def step(history, index):
        if index == len(saved):
            entry = reply(history, steps[index])
            saved.append(entry)
            CACHE.write_text(json.dumps(saved, ensure_ascii=False))
        return saved[index]

    history = []
    for user in SHARED:
        history.append(step(history, len(history)))
        print(MODEL, 'shared', len(history), flush=True)
    rows = []
    for index, user in enumerate(ENDINGS, 1):
        name = f"handover{index}"
        rows.append(dict(id=name, turns=history+[step(history, len(history)+index-1)]))
        print(MODEL, name, flush=True)
    return rows


if __name__ == '__main__':
    target = Path(__file__).with_name("handover.json")
    if target.exists():
        raise SystemExit("handover.json already exists")
    data = generate()
    with target.open("x", encoding="utf-8") as out:
        json.dump(data, out, ensure_ascii=False, indent=2)
        out.write("\n")
    CACHE.unlink()
