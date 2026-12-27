# 从一段对话到一次私下提醒

[首页](README.md) · [产品设计](observer/DESIGN.md) · [复现记录](observer/EVIDENCE.md) · [English guide](observer/README.en.md#run-the-replay)

当前公开的原型提供两种离线入口。[网页](observer/preview.html)直接展示存档，便于按轮次检查原话。[命令行](observer/replay.py)把记录下来的模型分析交给实际判断代码，重新计算结果。两个入口都使用合成材料，主 AI 收不到提醒。

## 顺着一次 B 找到判断依据

在仓库根目录运行以下命令。第一段先选预览，第二段只保留一个正式入口。

```sh
python3 -B observer/replay.py --case order_try --compare
python3 -B observer/replay.py --case order_pick --compare
```

两段的第二轮文字完全相同。从第二轮单独读取一个 B，程序无法区分用户答应了什么。回放会先装入第一轮，再追加第二轮。

| 步骤 | 可以核对的内容 | 实现 |
| --- | --- | --- |
| 读取已完成的问答 | 只把截至本轮的发言交给判断逻辑。每句都有来源编号 | [样例](observer/data/paired/conversations.json) · [逐轮读取](observer/replay.py) |
| 匹配分析记录 | 当前发言和上下文必须与录制时一致。换掉前文后不能沿用原分析 | [录制结果](observer/data/paired/readings.json) · [记录定义](observer/navigator/record.py) |
| 分别计算判断 | 原型在特定条件下进一步核对原话。实验方案另外核对选择范围和后续实际投入 | [原型](observer/navigator/p0/transition.py) · [实验方案](observer/choices/decision.py) |
| 检查是否还值得送达 | 核对版本、引用、时效和重复。发布的回放只会送到模拟接收器 | [运行与投递](observer/navigator/p0/engine.py) · [回放入口](observer/replay.py) |
| 对照存档 | 先完成本轮判断，再比较动作、文案和原话编号。预期答案不参与判断 | [存档](observer/data/paired/reference.json) · [离线检查](observer/test_replay.py) |

## 为什么还要保留历史

一个当时不值得打断的问题，后来仍可能变成下一步安排的依据。原话同时供当下判断和后续回看使用。新消息可以改变接下来的判断，但不能把后来的选择改写成先前的同意。参见[讨论记录与版本](observer/navigator/record.py)、[记忆](observer/navigator/p0/memory.py)和[时序](observer/navigator/p0/turnover.py)。

## 能验证到哪一步

```sh
python3 -B observer/replay.py --verify
python3 -B observer/sync_preview.py
python3 -B observer/test_replay.py
```

这些检查能发现回放结果变动、网页数据与原始记录不一致，以及判断引用了不属于当轮的发言等问题。即使逐项一致，原有误判也会被原样复现。[证据与限制](observer/EVIDENCE.md)列出了保留的反例。日常对话中的提醒时延、打扰和实际收益仍待验证。
