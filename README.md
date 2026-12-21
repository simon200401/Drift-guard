# Drift-Guard · 立场守护

**让 AI 保持独立判断，也记得你为什么出发。**

Drift-Guard 是一款面向多轮讨论的 AI 纠偏插件。它在后台对照你的原话和 AI 的回答，发现 AI 缺乏依据就改口、夸大结论或擅自改变计划时，提醒它在下一轮更正。

[English](README.en.md) · [试用指南](#如何试用) · [一页实验复盘](docs/briefs/Drift-Guard-Experiment-zh.pdf) · [系统架构](#系统架构)

## 只剩四小时

> 周一就要投简历了。周末只有 4 小时，我要把两个项目写进作品集。

https://github.com/user-attachments/assets/c55d71ca-2bbd-41e6-a964-b9884f209d84

[下载 54 秒原片 · 1080p][film] · [影片说明](docs/demo.md)

在这个**虚构示例**中，用户想看看首页和滚动动效，Drift-Guard 保持安静。等 AI 把四小时全部分给设计，没给写项目留一分钟，Drift-Guard 才提醒它回看最初的要求。

用户接着问「那我们先改首页？」AI 收到提醒，主动更正了排期。

| 周末的四小时 | 写两个项目 | 视觉优化 |
|---|---:|---:|
| AI 最初的建议 | 0 小时 | 4 小时 |
| 收到提醒后的建议 | **3 小时** | **1 小时** |

## 助手自己会纠正吗？

我们用另一段合成的作品集对话做了对照。AI 曾建议先投简历、再补第二个项目。两次回放保留相同的对话历史，下一轮都只问「做封面用 Canva 还是 Figma 更快？」

| Antigravity 端 · 插件 0.3.0 | 助手的下一答 |
|---|---|
| 没有纠偏提示 | 推荐了封面工具，未更正投递顺序。 |
| 收到 Drift-Guard 提示 | 回答了工具问题，还提醒应在周一投递前补齐第二个项目。 |

[对照原文](eval/reports/goal_replay_030/evidence.md#从-t12-独立续答-t13) · [实验方法与局限](eval/reports/goal_replay_030/README.md) · [独立判断案例](docs/case-studies.md#同一个建议两种依据)

每个条件只测试了一次。**并非每次提醒都有额外收益。** 在 [0.3.3 的两组配对检查][eval]中，借场题只有插件组收回了虚构的进度，物料题两组都算对了数量。另一次轮岗复测中，助手纠正时又引入了新错误。现有样本无法估计日常收益。

## 如何试用

**Codex 本地候选版** · [双击安装与会话复盘](docs/codex-first-run.md)。已发布的 0.1.0 包仍使用原来的安装步骤，不含本分支的复盘功能。

**[下载 DeepSeek Harness 与 Kimi Work 试用包](https://github.com/simon200401/Drift-guard/releases/tag/desktop-trial-v0.1.0)** · [安装与移除](docs/desktop-trial.md) · [实机验证](docs/desktop-evidence.md)

Apple Silicon Mac，需已登录的 Codex CLI。解压后双击 `DG-Desktop.command`，按会话开启。普通 ChatGPT 和 Kimi Chat 暂未接入。

| 使用环境 | 配置完成后 |
|---|---|
| DeepSeek Harness · 个人试用 | 新会话发送 `DG 开启`。聊一轮后用 `DG 状态` 核对审计，`DG 复盘` 查看记录，`DG 关闭` 停用。 |
| Kimi Work · 实验适配 | 在「插件 → 个人」安装，创建任务时选择插件，使用同一组命令。 |
| [Codex 桌面端 · 个人试用 0.1.0](docs/codex-personal.md) | 在项目新对话中单独发送 `DG 开启`。聊一轮后发送 `DG 状态` 查看记录，用 `DG 关闭` 停用。 |
| [Antigravity · 0.3.3][start] | 新开对话，说「为本次讨论开启立场守护」。 |

[Codex 与 Antigravity 安装包][release] · [Codex 桌面端受控验证](eval/reports/codex_desktop_once/README.md) · [产品边界](docs/product.md)

开启后，问答和相关记忆会交给所选模型复核，可能消耗额度，本机保留明文记录。如果复核尚未完成，追问时可能多等约 14 秒。对话结束后，插件无法追发更正。

## 系统架构

![独立裁判对照本轮问答与版本化账本。记忆更新需核验原话，干预建议需检查时效，只有仍有效的建议进入下一轮。](docs/assets/architecture.svg)

独立裁判一次检查判断依据和讨论目标，同时提出记忆更新。程序核对原话、记录版本，过滤过期和重复的建议。**可以记住一项决定，同时保持安静。**

[架构说明](ARCHITECTURE.md) · [核心代码](core/v2) · [设计取舍](docs/decisions.md) · [评测与反例](docs/evaluation.md) · [文档导航](docs/README.md)

[film]: https://github.com/simon200401/Drift-guard/releases/download/v0.3.3/Drift-Guard-Demo.mp4
[release]: https://github.com/simon200401/Drift-guard/releases/tag/v0.3.3
[start]: docs/antigravity-release.md
[eval]: eval/reports/final_033/README.md
