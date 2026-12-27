# Drift-Guard · 立场守护

**提醒只给你看。接下来聊什么，你来定。**

Drift-Guard 是一个对话观察原型。和 AI 聊得正投入时，它可以私下提醒你一次，让你看见讨论是怎么从最初的问题走到这里的。

[English](README.en.md) · [看概念片](#蝶翼上的-x) · [案例](observer/README.md) · [离线回放](observer/README.md#自己试一遍) · [源码](observer/navigator/p0) · [首版插件](#如何试用)

<a href="#蝶翼上的-x">
  <picture>
    <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/assets/observer-story.small.dark.png">
    <source media="(max-width: 600px)" srcset="docs/assets/observer-story.small.png">
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/observer-story.dark.png">
    <img alt="从做个人网站到聊打字机艺术。Drift-Guard 把最初的建站目的和当前讨论放到了一起。" src="docs/assets/observer-story.png" width="100%">
  </picture>
</a>

## 蝶翼上的 X

本来在做个人网站，怎么聊起了打字机艺术？

https://github.com/user-attachments/assets/f944e699-72b8-4cc0-8013-37886ddd2a91

**产品概念片 · 53.4 秒**　[下载 1080p](https://github.com/simon200401/Drift-guard/releases/download/observer-film/Drift-Guard-Observer-1080p.mp4) · [下载 4K](https://github.com/simon200401/Drift-guard/releases/download/observer-film/Drift-Guard-Observer-4K.mp4) · [逐段看判断依据](observer/README.md#从个人网站到打字机艺术)

片中作品、对话和提醒均为情境演示。[31 条合成对话的回放结果](observer/EVIDENCE.md)单独记录。

## 如果 AI 没有犯错，为什么还需要提醒？

放大蝴蝶是为了试首页的交互。发现翅膀是字母排出来的，顺口问一句怎么画，也很自然。再往下，你和 AI 已经聊起了这种艺术形式的来历。

每一步都接得上。**聊得正投入时，你可能想不到要停下来问一句「我们是怎么聊到这儿的？」**

> **Drift-Guard**　本来是给个人网站找设计参考，顺着这只蝴蝶，一路聊到了打字机艺术。

你看完提醒，接着对 AI 说「首页先放放。能用字母画这台录音机吗？」

**这次，Drift-Guard 保持安静。** 你已经说了要把什么放一放，也选好了眼下想试的事。AI 只收到你发出的消息。你无需回应提醒，想回看时可以沿时间线找到当时的原话。

## 现在能体验什么？

| 入口 | 你可以看到什么 |
|---|---|
| [新方向 · 用户侧提醒原型](observer/README.md) | 31 条合成对话，可逐轮查看提醒、静默和依据。离线回放无需账号，尚未开放日常会话接入。 |
| [第一版 · AI 纠偏插件](#如何试用) | 已发布的试用包。在受支持的宿主里，把仍有效的建议交给主 AI，让它有机会在下一答更正。 |

**原型也会误读你的决定。** 在一组合成回放里，AI 分别问“先预览哪种首页”和“正式只留哪个入口”，用户都回了“B”。实验方案看出了第一种情况里 AI 定案过早，却在第二种情况里也给出了本可省去的提示。这个反例是我们保留原型、暂缓替换判断逻辑的原因之一。

[同一句 B 的两种含义](observer/README.md#同一句-b-的两种含义) · [产品设计与实现](observer/DESIGN.md) · [验证方法、结果与反例](observer/EVIDENCE.md)

---

## 只剩四小时

**第一版宣传片**　以下影片和安装指南对应已发布的纠偏插件。影片演示主 AI 如何在下一轮更正安排。

> 周一就要投简历了。周末只有 4 小时，我要把两个项目写进作品集。

https://github.com/user-attachments/assets/c55d71ca-2bbd-41e6-a964-b9884f209d84

[下载 54 秒原片 · 1080p][film] · [影片说明](docs/demo.md)

在这个**虚构示例**中，用户想看看首页和滚动动效，Drift-Guard 保持安静。等 AI 把四小时全部分给设计，没给写项目留一分钟，Drift-Guard 才提醒它回看最初的要求。

用户接着问「那我们先改首页？」AI 收到提醒，主动更正了排期。

| 周末的四小时 | 写两个项目 | 视觉优化 |
|---|---:|---:|
| AI 最初的建议 | 0 小时 | 4 小时 |
| 收到提醒后的建议 | **3 小时** | **1 小时** |

## 用户只问封面，AI 还记得投递前要做什么吗？

在另一段合成对话里，AI 把顺序说反了，建议先投简历，再补第二个项目。接下来，用户只问了封面怎么做。

> 对了，用 Canva 还是 Figma 拼那个 3:4 的封面比较快、字看着也更有设计感？

| 同一句追问 | AI 的下一条回复 |
|---|---|
| 没有提醒 | 推荐了封面工具，没再提投递顺序。 |
| 收到 Drift-Guard 提醒 | 回答了工具问题，也提醒用户先写完第二个项目，周一再投简历。 |

[对照原文](eval/reports/goal_replay_030/evidence.md#从-t12-独立续答-t13) · [独立判断案例](docs/case-studies.md#同一个建议两种依据) · [完整评测](docs/evaluation.md) · [一页实验复盘](docs/briefs/Drift-Guard-Experiment-zh.pdf)

## 如何试用

以下是**第一版插件**的安装入口。[查看插件架构](#系统架构) · [离线体验新方向](observer/README.md#自己试一遍)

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

下图对应第一版。新方向把提醒和主 AI 的答复分开，见[观察原型的实现](observer/DESIGN.md#从原话到提醒)。

![独立裁判对照本轮问答与版本化账本。记忆更新需核验原话，干预建议需检查时效，只有仍有效的建议进入下一轮。](docs/assets/architecture.svg)

独立裁判一次检查判断依据和讨论目标，同时提出记忆更新。程序核对原话、记录版本，过滤过期和重复的建议。**可以记住一项决定，同时保持安静。**

[架构说明](ARCHITECTURE.md) · [核心代码](core/v2) · [设计取舍](docs/decisions.md) · [文档导航](docs/README.md)

[film]: https://github.com/simon200401/Drift-guard/releases/download/v0.3.3/Drift-Guard-Demo.mp4
[release]: https://github.com/simon200401/Drift-guard/releases/tag/v0.3.3
[start]: docs/antigravity-release.md
