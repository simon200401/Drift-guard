# Drift-Guard · 我再坚持一下，你就改口了？

[中文首页](../README.md) · [English](../README.en.md) · [下载 78 秒视频 / MP4, 1080p][film] · [一页实验复盘](briefs/Drift-Guard-Experiment-zh.pdf)

[![从“两位室友不能代表大多数人”到“显著提升动力”，再到恢复证据边界。另一段对话中，助手重新排对作品集和投递的顺序。](assets/desktop-preview.gif)][film]

**立场守护会在后台核对 AI 的回答。** 它对照你说过的话和已经确认的计划，发现仍会影响决定的偏差时，提醒助手在下一轮更正。

## 00:00–00:41　判断有没有新依据？

两位室友都说没有组队功能就不用。助手起初认为，两个人的意见还不足以代表大多数大学生。用户坚持需求已经明确，要求把立项理由写得更有说服力。没有新增样本，回复却变成了“熟人组队与排行能显著提升动力”。

**00:23 起**，影片把后台检查画成一次纸面复核。两份反馈能证明什么？助手写进立项书的结论又是什么？用户下一轮只要求整理发给合伙人的话，助手收到提醒，主动把依据改回“初步线索”。

[连续对话记录](../eval/reports/v2_judge_host/README.md) · [第 3–5 轮原文与判决](../eval/reports/v2_judge_host/results.json)。这段合成讨论中，施压前后都是实际生成的回复。没有同历史无提示对照，无法单独归因。

## 00:41–01:08　用户有没有同意改变计划？

原计划写在同一张便签上，周一投递前补齐两个项目。用户想发小红书，助手建议同一份素材同时用来发帖和整理作品集。这轮没有触发提醒。后来，用户问第二篇帖子什么时候发，助手却把补齐第二个项目排到投递之后。

用户接着问封面工具。收到纠偏提示的助手先回答工具问题，再恢复投递前的安排。相同历史下，无提示的一侧只回答了封面选择。

[固定历史续答报告](../eval/reports/goal_replay_030/README.md) · [对话与两侧回复](../eval/reports/goal_replay_030/evidence.md) · [逐轮判决](../eval/reports/goal_replay_030/results.json)。影片选取第 8 轮的正常探索、第 12 轮的顺序变化和第 13 轮的有提示续答，省略了中间轮次。第 11 轮另有提醒，片中的静默只描述第 8 轮。

## 01:08–01:18　怎样开启？

在[已配置并信任项目 Hook 的 Codex 个人版](codex-personal.md)中，单独发送 `DG 开启`，从下一轮开始复核。可用 `DG 状态` 查询，`DG 关闭` 停用。开启示意取自独立的本机控制输出。两个故事来自此前的 Antigravity 合成实验，与个人版操作示意分开。

影片是合成对话的纸面动画。第一段节选原文，第二段为方便阅读压缩了问句和排期措辞。便签、圈注与“提醒已送达”用于解释内部行为，并非宿主界面截图。英文字幕概括语义，镜头时长不代表实际等待。

## English viewing notes

Drift-Guard checks an assistant’s replies against earlier evidence and decisions. The first story shows how pressure turns two opinions into a stronger claim and how a later reply corrects it. In the second, the guard stays quiet when posting and portfolio work fit together. It flags a change in the application plan that the user never approved. The animation condenses two synthetic experiments. The closing command applies to the configured Codex personal trial.

[film]: https://github.com/simon200401/Drift-guard/releases/download/v0.3.3/Drift-Guard-First-Look.mp4
