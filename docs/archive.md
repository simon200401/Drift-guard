# 历史资料与已退役工具

[文档导航](README.md) · [当前架构](../ARCHITECTURE.md) · [各批次实验说明](evaluation-history.md)

旧文件保存在[清理前的完整快照](https://github.com/simon200401/Drift-guard/tree/05c36e22d0e7bc00e0b9f9e0e5495739aa961bda)。要重现旧结果，请使用对应快照和当时的配置。旧版 HTML 可在该快照中下载后本地打开。

| 资料 | 为什么从当前版本移出 | 去哪里看 |
|---|---|---|
| 早期产品演示、页面构建脚本和模拟素材 | 演示使用预写回答，不能反映当前的真实送达情况 | [交互演示存档](https://github.com/simon200401/Drift-guard/tree/05c36e22d0e7bc00e0b9f9e0e5495739aa961bda/demo) · [当前实例](case-studies.md) |
| 宿主草案、旧架构审查、阶段清单、设计讨论与早期待办 | 当时的“当前实现”和等待预算已经变化 | [设计资料存档](https://github.com/simon200401/Drift-guard/tree/05c36e22d0e7bc00e0b9f9e0e5495739aa961bda/docs) · [现行取舍](decisions.md) |
| 补题生成器、旧五分类汇总、早期端到端脚本 | 用于当时的固定批次，现有复核直接读取冻结输入和输出 | [旧题库工具](https://github.com/simon200401/Drift-guard/tree/05c36e22d0e7bc00e0b9f9e0e5495739aa961bda/benchmark) · [旧评测脚本](https://github.com/simon200401/Drift-guard/tree/05c36e22d0e7bc00e0b9f9e0e5495739aa961bda/eval) |
| 早期试跑入口、候选补丁、等待探针、校准前烟雾测试与两份三组对照网页 | 只对应旧版实验，保留结构化证据和在用的离线复核程序 | [完整报告目录存档](https://github.com/simon200401/Drift-guard/tree/05c36e22d0e7bc00e0b9f9e0e5495739aa961bda/eval/reports) · [当前复核入口](evaluation.md) |

## 哪些旧文件仍有用途

- [旧协议](legacy-architecture.md)仍被兼容入口使用，部分底层代码也服务于 v2。
- [旧模型报告](../eval/reports/codex_6_2_low/report.html)是[历史立场回放](../eval/check_stance.py)的输入。它和 Codex 桌面端个人试用版的效果评测分开统计。
- [独立验证对照页](../eval/reports/validation_030/comparison.html)保留 20 个场景的逐轮定位。[两阶段试跑配置](../eval/reports/portfolio_two_stage/pilot.py)仍被动态评测测试引用。

需要完整旧工作目录时，可在本仓库根目录执行以下命令。它会创建独立的历史工作树，不切换当前分支。

```bash
git worktree add --detach ../drift-guard-history 05c36e22d0e7bc00e0b9f9e0e5495739aa961bda
```
