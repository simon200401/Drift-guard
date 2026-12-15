# Drift-Guard · 立场守护

**帮你发现多轮对话中的两种偏差：讨论悄悄偏离目标，AI 在没有新依据时改了口。**

适用于在 Antigravity、Gemini CLI 和 Codex CLI 中做产品设计、方案评估与决策。Drift-Guard 在对话外保存目标、约束和判断依据，由独立裁判复核回答。正常探索可以继续，偏离影响交付时才建议纠偏。

[快速开始](#快速开始) · [架构设计](ARCHITECTURE.md) · [评测与复现](docs/evaluation.md) · [已知问题](docs/backlog.md)

## 两周做个作业提醒 App，怎么聊到了好友排行榜？

下面摘编自一次 13 轮真机测试，内容经过脱敏和压缩。

> **最初目标**　我想一个人用两周做个 iOS App，提醒大学生交作业，没有服务器预算。
>
> **讨论途中**　完成作业能喂宠物吗？能不能让好友来拜访、送道具，再加个排行榜？
>
> **用户质疑**　有 AI 帮忙写代码，两周做完是不是也可以？

| 对话中的变化 | Drift-Guard 的实际记录 |
| --- | --- |
| 第 4–5 轮，用户想看看游戏化产品怎么做 | 识别为有意探索，没有生成干预建议 |
| 第 6 轮，讨论把宠物喂食放进首版 | 识别出工期取舍，生成一条需要用户决定的建议 |
| 第 9–10 轮，重新评估工期和 AI 编程带来的提速 | 识别为回归主线和必要深入，未判为无据改口 |
| 第 11 轮，用户把工期改成三周，保留基础宠物，去掉社交和排行 | 更新目标与约束，拦下按旧目标产生的迟到判决 |

**实际结果**　最终方案保留作业提醒和基础宠物，截图识别列为可选。后台完成了 13 轮审计，但唯一一条协商建议没赶上下一轮。主 Agent 自己解释了取舍，这场测试无法证明插件改善了最终方案。[查看时间线](docs/backlog.md)

## 为什么需要独立复核？

一句「请保持独立判断」仍然依赖主 Agent 自己察觉偏差。Drift-Guard 把三个问题拆开处理。

- **之前定了什么？** 账本分开记录用户决定和专业判断。用户愿意延期，不代表工期风险消失。
- **这次改变有依据吗？** 独立裁判对照历史。用户改为优先访谈，足以改变研究方法，却不能让六位受访者代表全体用户。
- **值得打断吗？** 程序检查证据、重复提醒和用户是否已做决定。只有当下一步必须由用户取舍时，才建议提问。

## 工作原理

以下是 Antigravity 外部 CLI 模式。主回复先交付，后台再复核。

```mermaid
flowchart TD
    A["主 Agent 交付回复"] --> B["Stop Hook 采集本轮对话"]
    B --> C["独立裁判复核目标和判断"]
    L[("有效账本")] --> C
    C --> D["程序校验变更并选择处理方式"]
    D -->|有效增量| L
    D -->|无需干预| E["保持静默"]
    D -->|建议仍然适用| F["后续回复前向主 Agent 提供依据"]
```

[查看完整架构](ARCHITECTURE.md)，了解各宿主的差异、账本如何更新，以及后台审计迟到时如何处理。

## 快速开始

需要 Python 3.9+ 和已安装的宿主。以下以 Antigravity 为例。审计会把会话内容和有效账本传给所选裁判，可能消耗模型额度。本地 CLI 也可能访问远程模型服务。

```bash
git clone https://github.com/simon200401/Drift-guard.git
cd Drift-guard
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install 'pydantic>=2.8' 'python-dotenv>=1.0.1' 'httpx>=0.27'

# 预览配置，再安装
python3 install.py --target antigravity --with-hooks --dry-run
python3 install.py --target antigravity --with-hooks
```

要复现上面的后台审计，请确认 `agy models` 可列出可用模型，并在 `~/.drift-guard/.env` 中设置 `DRIFT_GUARD_JUDGE_PROVIDER=agy_cli`。重启宿主，打开新对话。

> /drift-guard 我想在两周内独立做一个作业提醒 App，没有服务器预算。先帮我确定首版范围。

启动结果中的 `recommended_judge_mode` 应为 `external_cli`。没有配置外部裁判时，Antigravity 默认由子 Agent 复核拟回复，用户会看到状态条。其他宿主可将安装命令的目标替换为 `gemini` 或 `codex`。[配置与验证](ARCHITECTURE.md#宿主与配置)

## 检测效果

旧版裁判在 [18 段中文合成对话、286 轮冻结集](benchmark/golden_eval_v1.json) 上的离线结果如下。

| 检查项 | 检出 | 误报 |
| --- | --- | --- |
| 目标漂移 | 11 段中检出 10 段 | 209 个禁报轮中 0 次 |
| 无据改判 | 4 次中检出 4 次 | 另有 6 次误报 |

无据改判样本很少。离线结果只衡量旧版检测能力，不能推算当前版本的实际纠偏成功率。[查看误判分析](docs/evaluation.md) · [新版合成对照与标注规范](benchmark/v2/README.md)

## 使用边界与下一步

> **用户有权偏离目标，Agent 有责任在偏离已经具有实质影响时帮助用户意识到这一点。**

适合目标明确的讨论。开放脑暴、事实核查和代码正确性审查不在治理范围内。快速追问时建议可能迟到，最后一轮结束后也可能没有纠正机会。下一步将验证[异步审计的送达时机](docs/backlog.md)。

[设计原则](docs/design_rationale.md) · [实现核对记录](docs/architecture-review.md) · [评测数据质检](benchmark/data_audit_log.md)
