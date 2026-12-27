# Drift-Guard 第一版插件 · 历史归档

[返回当前项目](../../README.md) · [English](README.en.md) · [设计决策复盘](../../docs/decision.md) · [历史文档](docs/README.md)

**第一版已冻结。** 这套插件把提醒交给主 AI，让它有机会在下一次回答里更正建议。只想体验用户侧提醒，请打开[对话回放](../../observer/README.md#自己试一遍)，无需安装插件。

本目录保留原来的源码布局、试用说明和实验记录。历史报告里的「仓库根目录」指第一版的根目录。现在从仓库运行旧版脚本，请先执行 `cd archive/v1`。下载试用包的用户仍从各自解压目录操作。

[安装与试用](#如何试用) · [已有安装](#已有安装) · [系统架构](#系统架构) · [核心源码](core/v2) · [实验记录](eval/reports)

## 用户只问封面，AI 还记得投递前要做什么吗？

在一段模拟求职讨论中，AI 建议用户先投简历，再补第二个项目。接下来，用户只问了封面怎么做。

> 对了，用 Canva 还是 Figma 拼那个 3:4 的封面比较快、字看着也更有设计感？

| 同一句追问 | AI 的下一条回复 |
|---|---|
| 没有提醒 | 推荐了封面工具，没再提投递顺序。 |
| 收到 Drift-Guard 提醒 | 回答了工具问题，也提醒用户先写完第二个项目，周一再投简历。 |

[对照原文](eval/reports/goal_replay_030/evidence.md#从-t12-独立续答-t13) · [独立判断案例](docs/case-studies.md#同一个建议两种依据) · [完整评测](docs/evaluation.md) · [一页实验复盘](docs/briefs/Drift-Guard-Experiment-zh.pdf)

## 如何试用

以下是**第一版插件**的安装入口。[查看插件架构](#系统架构) · [当前原型的离线回放](../../observer/README.md#自己试一遍)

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

## 已有安装

下载试用包并在独立目录安装的用户可以保留原目录。归档没有改动任何已发布的安装包。

从 Git 仓库运行安装脚本时，部分宿主会记录脚本的绝对路径。如果仍需使用这套配置，可在更新前保留原工作副本，另开一个目录查看当前项目。[归档前的快照](https://github.com/simon200401/Drift-guard/tree/4be7117072e05a146492069a1eaa664d00928598)保留了原目录布局。更新后需要重新指向脚本时，请按相应宿主的安装与移除说明操作。

## 系统架构

下图对应第一版。新方向把提醒和主 AI 的答复分开，见[观察原型的实现](../../observer/DESIGN.md#从原话到提醒)。

![独立裁判对照本轮问答与版本化账本。记忆更新需核验原话，干预建议需检查时效，只有仍有效的建议进入下一轮。](docs/assets/architecture.svg)

独立裁判一次检查判断依据和讨论目标，同时提出记忆更新。程序核对原话、记录版本，过滤过期和重复的建议。**可以记住一项决定，同时保持安静。**

[架构说明](ARCHITECTURE.md) · [核心代码](core/v2) · [设计取舍](docs/decisions.md) · [文档导航](docs/README.md)

[release]: https://github.com/simon200401/Drift-guard/releases/tag/v0.3.3
[start]: docs/antigravity-release.md
