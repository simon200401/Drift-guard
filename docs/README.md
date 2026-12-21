# Drift-Guard 文档

[项目首页](../README.md) · Antigravity 0.3.3 · [冻结版本源码](https://github.com/simon200401/Drift-guard/tree/7ed17925377ec607984e7beeae0d12d5aea52f0e)

**第一次试用**，从[安装与四轮试用](antigravity-release.md)开始。已经在用的读者可以直接看[如何判断审计有没有完成](antigravity-release.md#查看状态)。

| 想弄清的问题 | 建议先读 | 继续追查 |
|---|---|---|
| 用户为什么需要独立复核？ | [产品定位与边界](product.md) | [邀请流程案例](case-studies.md#同一个建议两种依据) |
| 一句提示词够不够？什么时候该保持安静？ | [关键取舍](decisions.md) | [用户改选与新冲突](case-studies.md#用户改变方向后还要提醒吗) |
| 记忆、判断、送达怎样协作？ | [系统架构](../ARCHITECTURE.md) | [v2 接口与状态](ledger-v2.md) · [核心源码](../core/v2) |
| 哪次比原生多做了一步？代价如何？ | [案例复盘](case-studies.md) | [0.3.3 回复与反例](../eval/reports/final_033/README.md) |
| 这些结果能说明多少？ | [评测方法与复核](evaluation.md) | [各批次实验记录](evaluation-history.md) |

## 版本与阅读范围

**0.3.3** 是 Antigravity 插件版本。**v2** 是它使用的账本与审计协议。未带 `--v2` 的旧入口、其他宿主和早期实验有不同的判决格式与时序。遇到不同说法时，先核对报告标注的版本和调用方式。

<details>
<summary>历史设计和实现记录</summary>

- [六字段协议与其他宿主](legacy-architecture.md) · [旧架构审查](architecture-review.md)
- [设计讨论原始记录](design_rationale.md) · [Antigravity 接入草案](antigravity-reference-design.md)
- [v2 目标架构](target-architecture.md) · [阶段验收清单](refactor-checklist.md) · [早期问题与时序记录](backlog.md)

</details>
