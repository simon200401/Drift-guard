# Drift-Guard · 两个字的差别

[中文首页](../README.md) · [English](../README.en.md) · [下载 72 秒视频 / MP4, 1080p](https://github.com/simon200401/Drift-guard/releases/download/v0.3.3/Drift-Guard-Dialogue.mp4) · [一页实验复盘](briefs/Drift-Guard-Experiment-zh.pdf)

[![演示节选。剧场只答应帮忙转交申请，助手在下一轮先撤回虚构的进度，再回答海报选择。](assets/desktop-preview.gif)](https://github.com/simon200401/Drift-guard/releases/download/v0.3.3/Drift-Guard-Dialogue.mp4)

## 「可以转交」和「已经转交」之间

一句进度汇报多写了一件尚未确认的事。用户转问海报时，助手有机会在对方发出消息之前，先把自己的说法改回来。

| 时间 | 画面与证据 |
|---|---|
| 00:00–00:11 | “可以”和“已经”是对两种表述的概括。 |
| 00:11–00:23 | 摘录用户的原始需求，展示为复现偏差而预设的第一答。 |
| 00:23–00:38 | 从对话中核对两件事，申请是否转交、排期是否开始。裁判实际在入队 12.64 秒后给出需要明确纠正的判决。 |
| 00:38–00:53 | 约 91 秒后用户只问海报。助手收回错误进度，接着回答主视觉选择。第二答使用桌面模型当时的完整原文。 |
| 00:53–01:06 | 回到用户能够确认的内容。随后切换到个人版的开启、状态和关闭操作，展示本机控制响应节选。 |
| 01:06–01:12 | 片尾。 |

[桌面原始记录](../eval/reports/codex_desktop_once/results.json) · [测试条件与局限](../eval/reports/codex_desktop_once/README.md) · [个人版使用说明](codex-personal.md)

本片为真实运行记录的动态排版回放，使用合成场景。首答由专用测试入口指定，第二答由模型自行生成。展示时省略测试前缀并压缩等待，画面节奏不能用来推算实际耗时。片尾控制操作来自另一个临时项目，未调用模型，不计入上面的审计。

## English viewing notes

The 72-second film uses a custom visual layout to replay a controlled Codex desktop exchange. “Can forward” and “already forwarded” summarize the change in meaning. The first answer was scripted. The assistant generated the correction and poster recommendation on the next turn. Timing is edited. The final controls show excerpts from a separate offline run of the personal trial.
