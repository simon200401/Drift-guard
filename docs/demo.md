# Drift-Guard · 只剩四小时

[中文首页](../README.md) · [English](../README.en.md) · [下载 54 秒影片 · MP4 · 1080p][film] · [一页实验复盘](briefs/Drift-Guard-Experiment-zh.pdf)

周一要投简历，周末只有四小时。用户想把两个项目写进作品集，和 AI 聊了几轮首页设计。等到 AI 排好时间，四小时全给了页面和动效。打开项目，正文还是 **0 字**。

[![影片节选。Drift-Guard 找回最初的要求，提醒 AI 重新分配四小时。助手在下一轮给两个项目留出三小时。](assets/desktop-preview.gif)][film]

## 什么时候值得提醒？

- **00:00–00:16　探索设计。** 用户想先看看悬停和滚动效果。Drift-Guard 保持安静，最初的写作目标仍然有效。
- **00:16–00:27　安排时间。** AI 把四小时全部分给视觉优化，漏掉了两个项目的正文。纸带分的是周末的时间预算，用户还没有开始执行计划。
- **00:27–00:46　下一轮纠偏。** Drift-Guard 在后台对照用户原话，发现遗漏。用户接着问「那我们先改首页？」助手收到提醒后主动更正，建议用三小时写项目、一小时做动效。
- **00:46–00:54　开启守护。** 在[已配置并信任项目 Hook 的 Codex 桌面端](codex-personal.md)中，单独发送 `DG 开启`，下一轮开始复核。使用 Antigravity 请看[插件指南](antigravity-release.md)。

## 实际验证到了哪一步？

影片用虚构情境解释[目标守护](product.md)。放大镜、打印机和印章用来表现后台处理。片尾回执摘自本地隔离测试。镜头时长不代表实际等待时间，三小时和一小时也只是片中助手的建议。

在[另一段作品集实验](../eval/reports/goal_replay_030/evidence.md)中，用户问的是封面工具。对同一段历史，无提示的助手只谈了工具，收到提示的助手还主动纠正了投递顺序。可查看[实验方法与局限](../eval/reports/goal_replay_030/README.md)、[Codex 桌面端受控验证](../eval/reports/codex_desktop_once/README.md)和[仍有错误的案例](../eval/reports/final_033/README.md)。

## English viewing notes

[Four Hours Left][film] is a fictional walkthrough in Chinese. A job applicant has four hours to write two portfolio projects. Exploring design ideas is fine. The problem appears when the assistant allocates all four hours to styling. Drift-Guard checks the plan against the original request and passes a reminder to the assistant. When the user asks about the homepage, the assistant corrects the plan and suggests three hours for writing and one for an interaction.

The closing command, `DG 开启`, applies to a configured, trusted Codex project. The [evaluation](evaluation.md) covers separate experiments and their limits.

环境声节选自 Extemporalist 的 [Urban Street on a Rainy Afternoon](https://commons.wikimedia.org/wiki/File:Urban_Street_on_a_Rainy_Afternoon.flac)，使用 [CC0 1.0](https://creativecommons.org/publicdomain/zero/1.0/) 授权。

[film]: https://github.com/simon200401/Drift-guard/releases/download/v0.3.3/Drift-Guard-Demo.mp4
