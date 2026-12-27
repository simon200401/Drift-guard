# Drift-Guard 文档

**新方向 · 让用户看见讨论怎样变化**　[概念片《蝶翼上的 X》](../README.md#蝶翼上的-x) · [对话原型与离线回放](../observer/README.md) · [产品取舍](../observer/DESIGN.md) · [实验结果及反例](../observer/EVIDENCE.md) · [English](../observer/README.en.md)

## 第一版 · 让主 AI 在下一答更正

[DeepSeek Harness 与 Kimi Work 桌面试用](desktop-trial.md) · [实机记录与证据边界](desktop-evidence.md)

[项目首页](../README.md) · [English](../README.en.md) · [实验单页](briefs/Drift-Guard-Experiment-zh.pdf) · [Codex 个人试用](codex-personal.md) · [Antigravity 试用](antigravity-release.md)

**用 Codex 讨论产品**，先[配置本机项目](codex-personal.md#安装与信任)，只在需要的会话中开启。想看实际效果，先读[桌面端受控案例](../eval/reports/codex_desktop_once/README.md)。

**用 Antigravity**，从[安装和四轮试用](antigravity-release.md)开始，已安装的用户可以直接[检查审计状态](antigravity-release.md#查看状态)。

| 想弄清的问题 | 建议先读 | 继续追查 |
|---|---|---|
| 用户为什么需要独立复核？ | [产品定位与边界](product.md) | [邀请流程案例](case-studies.md#同一个建议两种依据) |
| 一句提示词够不够？什么时候该保持安静？ | [关键取舍](decisions.md) | [用户改选与新冲突](case-studies.md#用户改变方向后还要提醒吗) |
| 记忆、判断、送达怎样协作？ | [系统架构](../ARCHITECTURE.md) | [v2 接口与状态](ledger-v2.md) · [核心源码](../core/v2) |
| 哪次比原生多做了一步？代价如何？ | [案例复盘](case-studies.md) | [0.3.3 回复与反例](../eval/reports/final_033/README.md) |
| 这些结果能说明多少？ | [评测方法与复核](evaluation.md) | [各批次实验记录](evaluation-history.md) |

## 版本与阅读范围

Codex 个人版 **0.1.0** 和 Antigravity **0.3.3** 共用 v2 账本和判决协议，各自接收宿主事件、调用裁判和保存会话。版本号按入口独立计算。旧命令 `install.py --target codex` 使用历史协议，不能启用个人版。参阅[旧协议兼容说明](legacy-architecture.md)。

- [Antigravity 0.3.3 冻结源码](https://github.com/simon200401/Drift-guard/tree/7ed17925377ec607984e7beeae0d12d5aea52f0e)
- [历史资料与已退役工具](archive.md)
