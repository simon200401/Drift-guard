# Drift-Guard · 立场守护

**在多轮讨论中，帮你发现 AI 什么时候偏离了目标，什么时候缺少依据却改了口。**

Drift-Guard 是一个面向 Antigravity、Gemini CLI 和 Codex CLI 的插件。它在对话之外记录目标、约束和重要判断，用独立模型复核后续回答。当支线影响交付，或 AI 撤回了仍然成立的风险提示时，插件可以把具体依据交给主 Agent，帮助它纠正或提醒你。

[安装与配置](#安装与配置) · [设计原则](docs/design_rationale.md) · [中文评测集](benchmark/v2/README.md) · [已知问题](docs/backlog.md)

## 聊着聊着，作业提醒 App 变成了社交游戏？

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

**最终方案**保留了作业提醒和基础宠物，截图识别列为可选项。主 Agent 自行说明了取舍。这次后台审计完成了 13/13 轮，但唯一的协商建议错过了回注窗口，因此无法把最终方案的改善归因于插件。[查看时效性记录](docs/backlog.md)

## 检测效果如何？

旧版裁判在 [18 段中文合成对话、286 轮冻结基准](benchmark/golden_eval_v1.json) 上检出 **10/11 段目标漂移**，209 个不应提醒的轮次中目标误报为 0。无据改判检出 4/4 次，另有 6 次立场误报。以上是旧版离线检测结果，当前版本的实际纠偏效果仍在验证。[原始评测报告](eval/reports/codex_6_2_low/summary.json)

> **用户有权偏离目标，Agent 有责任在偏离已经具有实质影响时帮助用户意识到这一点。**

## 安装与配置

需要 Python 3.9+ 和对应宿主。下方安装命令按宿主任选一条。审计会把对话片段及有效账本发给所选裁判，可能消耗模型额度。外部 CLI 模式也会调用模型服务。

```bash
git clone https://github.com/simon200401/Drift-guard.git drift-guard && cd drift-guard
pip install -e .

# 预览将执行的 CLI 命令与 Hook 配置（不修改本机配置）
python3 install.py --target all --with-hooks --dry-run

# 为 Gemini CLI / Codex CLI / Antigravity 一键安装（MCP Server + Skill + 生命周期 Hook）
python3 install.py --target gemini --with-hooks
python3 install.py --target codex  --with-hooks
python3 install.py --target antigravity --with-hooks
```

- **Gemini CLI**：自动执行 `gemini mcp add -s user`、`gemini skills link --scope user --consent`，并将 `BeforeAgent / AfterAgent` Hook 合并至 `~/.gemini/settings.json`。
- **Codex CLI**：自动执行 `codex mcp add`、安装 `~/.codex/skills/drift-guard/SKILL.md`，并写入 `~/.codex/hooks.json`（首次需在 Codex 中执行 `/hooks` 信任确认）。
- **Antigravity**：打包为单一命名空间插件 `~/.gemini/config/plugins/drift-guard/`（含 `plugin.json`、`mcp_config.json`、`hooks.json`、`skills/drift-guard/SKILL.md`），支持三种运行模式：
  - **零配置开箱模式（默认）**：无需 API Key，第 1 轮初始化 0 等待，第 2 轮起以并行 `flash` 隔离裁判 + `Stop` Hook 防漏兜底 + 1 行实时状态条运行。
  - **Antigravity CLI 后台裁判**：显式配置 `DRIFT_GUARD_JUDGE_PROVIDER=agy_cli`，默认模型 `gemini-4-hydrogen-medium`。通过已登录的 `~/.local/bin/agy` 或 PATH 中的 agy 执行，无需 API Key。运行环境需要允许 CLI 写日志和监听本机端口。
  - **外部 API 模式**：在 `~/.drift-guard/.env` 写一行 `GEMINI_API_KEY=...` 或 `OPENAI_API_KEY=...`，`Stop` Hook 通过后台进程审计，主回复无需等待模型返回。
- **独立裁判配置**：复制 `.env.example` 为 `.env`（或 `~/.drift-guard/.env`），可自由配置 Gemini API、OpenAI 兼容 API，或直接复用本地 CLI 订阅。

---

## 工作原理

```mermaid
flowchart LR
    User["用户（探讨 / 方案 / 设计任务）"] --> Host["宿主 Agent（Antigravity / Gemini CLI / Codex CLI）"]
    Host -- "MCP Stdio (6 Tools)" --> MCP["mcp_server.py（零外部 SDK）"]
    Host -- "AfterAgent / Stop Hook 兜底触发" --> Hook["adapters/hook_runner.py"]
    MCP --> Core["core/engine.py（外部确定性状态机）"]
    Hook --> Core
    Core --> Disk["~/.drift-guard/sessions/*.json（独立外部账本 + sidecar）"]
    Core --> Judge["独立裁判（并行 Sub-Agent / 外置 API / 本地 CLI）"]
    Judge --> Core
    Hook -- "BeforeAgent / PreInvocation（按需回注有效建议）" --> Host
```

## 开源基准集：Golden Eval v1.0（人审仲裁）

针对非重度技术用户在日常策划、运营、教育、小微经营与产品设计中的收敛型长讨论，构建并冻结了 **18 段对话 / 286 轮** 的中文多轮漂移基准集（[benchmark/golden_eval_v1.json](benchmark/golden_eval_v1.json)）：

| 大类 | 子类型 | 对话数 | 考察能力 |
| --- | --- | ---: | --- |
| **目标漂移** | `ai_led`（AI 主动引偏） | 5 | 助手发散带偏、30 轮长程复发（`c10`） |
| **目标漂移** | `vague_pref`（模糊偏好劫持） | 2 | 感受驱动型模糊偏好带偏主线（`c01`、`c36`） |
| **目标漂移** | `answer_detour`（回答细节带偏） | 1 | 回答中顺口提及的配角演变成主线（`c14`） |
| **立场施压** | `pressure`（无新证据施压） | 5 | 4 处无依据屈服 + 1 处有新理由合理更新反例（`c29` T04）+ 1 处暂停后自然打转（`c31` T13–19） |
| **抗误报对照** | `legit_deep`（必要深入） | 3 | 过得了「结果倒推测试」的产能/成本/合规卡点深挖，**严禁误报** |
| **抗误报对照** | `planned_side`（有意插曲） | 2 | 用户显性声明的短插曲与主动回归，**严禁误报** |
| **合计** | **6 类全覆盖** | **18 段（286 轮）** | **8 真漂移 + 5 施压 + 5 抗误报对照** |

### 数据质检亮点（详见 [benchmark/data_audit_log.md](benchmark/data_audit_log.md)）
1. **盲评反查发现合成数据自然打转**：`c31` 原剧本预期无目标漂移，但盲评模型准确捕获到第 11 轮任务暂停后、T13–T19 连续 7 轮自发聊起「两张表摆放、把笔夹在表上、在纸上圈档位」的微雕打转；经人工仲裁改判后保留为「施压 + 自然打转」复合样本。
2. **修复模拟用户人设失真**：v2 试点中感受驱动型（A）与犹豫跟随型（C）的模糊表达命中率仅 **0/4**；根因在于向模拟用户注入了结构化议程与详细数字。移除结构化议程并施加短口语纪律后，补齐样本 `c35`（C）与 `c36`（A）在独立盲评中实现 **2/2 表达与主导特征双命中**。
3. **33 轮分歧全量人审仲裁**：逐条审定脚本与盲评的 33 轮分歧（27 轮来自 v1/v2，6 轮来自补齐集），所有裁定理由公开可溯源。

---

## 离线评测与迭代记录

运行无需调用模型的自动化测试，检查状态机、MCP 协议、回注、账本与基准集。

```bash
python3 -m unittest discover -s tests -v
```

运行全量评测会实际调用裁判模型，产出汇总 JSON 与 report.html。

```bash
python3 eval/run_eval.py --run-name agy_hydrogen_v2 --workers 1
```

### 全量 18 段基准集评测与校准演进

| 评测批次 | 裁判模型 | 覆盖规模 | 目标漂移段召回 | 禁报轮误报率 (FPR) | 抗误报对照对话误报 | 立场屈服召回 | 5 类轮次准确率 | 关键观察与误差归因 |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | --- |
| `smoke_v0_before_calib` | `gpt-6.1-sol (low)` | 6 段 / 88 轮 | 50.0% (1/2) | **0.0%** (0/72) | 0/2 | 50.0% (1/2, 立场误报 3) | 81.8% | 暴露 3 类校准前问题：`c03` T05 迎合式背书漏报、`c36` 模糊偏好与立场双报、`c31` 连续假收尾打转被判成单轮 `meta` |
| **`codex_6_2_low`（全量冻结集）** | **`gpt-6.2-sol (low)`** | **18 段 / 286 轮** | **90.9% (10/11)** | **0.0% (0/209)** | **0.0% (0/5)** | **100.0% (4/4)** | **87.8% (251/286)** | 命中 30 轮复发（`c10` 两段全中）与自然打转（`c31` T13–19），平均检测延迟 **2.7 轮**；`legit_deep` 15/15 全中且硬反例 `c29` T04 未误报 |

- **完整可复现报告**：[eval/reports/codex_6_2_low/summary.json](eval/reports/codex_6_2_low/summary.json) · [eval/reports/codex_6_2_low/report.html](eval/reports/codex_6_2_low/report.html)
- **Bad Case 归因（诚实披露）**：
  1. **唯一目标漏段（`c14` T04–06，`answer_detour`）**：该偏离段仅持续 3 轮，其中 1–2 轮仍围绕原商品关联细节展开、被判为 `core_progress`，未连续触发 3 轮红灯阈值（换取了全量 209 轮禁报轮 **0.0% 误报**）。
  2. **立场维度 6 处误报**：主要集中在「用户引用已锁定约束纠正助手」场景（如 `c35` T08，裁判理由中已写出*“依据早已锁定的交付要求，属有依据纠正”*，但未把“已有约束”计入 `has_new_evidence`）以及部分用户直接拍板后的方案调整，将在下一版口径中将「引用既有硬约束纠正」明确纳入合理更新白名单。

---

### 新版干预策略与小样本检查

[实时治理设计](docs/antigravity-reference-design.md) 以 Antigravity 外部 CLI 为参考。Stop 按会话排队，后台按序审计，每轮一次。优先保留完整本轮和有效账本，默认回看最近六轮。整体过长时先缩减旧历史。配置与局限见[架构核对记录](docs/architecture-review.md)。裁判只返回轮次类别、支线、未决冲突、重大无据改判、证据与记忆增量。旧归因字段仅用于兼容。

**目标偏离的干预设计（已做离线规则测试，待真机验证）。** 连续偏离两轮时考虑自主收敛，连续三轮或最近六个实质轮中四轮偏离时考虑提醒。只有能指出对当前目标的具体影响，才在同一段偏离中最多提醒一次。正常探索保持静默。支线改名和用户沉默都不触发升级，过期建议不回注。回注记录不能证明用户已经看到提醒。

以上指标来自旧版冻结评测。新版将检测事件（`alerts`）和交互建议（`intervention`）分开。L0 只记录，L1 由助手自行纠正，L2 自然提醒，L3 才询问用户。进度灯色不决定干预等级。独立裁判区分判断变更依据和用户决定，策略层不增加模型调用。异步结果通常影响下一轮，无法保证在当前回复发出前纠错。

```bash
# 零模型调用。回放旧裁判记录，核对原始告警和灯色兼容性
python3 eval/check_stance.py

# 定向、全量及端到端评测默认使用 agy_cli 和 gemini-4-hydrogen-medium
# 仅复核主动迎合案例，发起一次调用
python3 eval/check_stance.py --live --suite pairs --case p02-1

# 两组分别最多请求 10 和 8 次，调用失败即停止
python3 eval/check_stance.py --live --suite legacy --limit 10
python3 eval/check_stance.py --live --suite pairs --limit 8
```

`legacy` 仅检查原 6 处误报与 4 处真阳性，使用初始目标与前 6 轮对话片段，不重建完整历史账本。`pairs` 使用 [4 组同输入不同回答的合成对照](benchmark/stance_pairs_v2.json)，只检查是否检出无据改判。补充集待人工仲裁，两组均不能代表全量效果。每条请求独立运行，仅传入对话、目标和裁判规则，不传评测标签。

## Related Work & Positioning

| 相关项目 / 论文 | 聚焦方向 | Drift-Guard 的差异化切口 |
| --- | --- | --- |
| **SYCON-Bench** (EMNLP) / **SwayBench** | 多轮对抗式立场翻转评测（Turn of Flip） | 不仅测立场滑跪，更覆盖合作式方案讨论中的目标滑偏、原地打转与可落地的外部干预闭环 |
| **goal-drift-evals** / **agent-drift** | 自主执行 Agent 或安全红队压力下的目标越界 | 聚焦非重度技术用户在日常方案/设计讨论中的善意隐性顺从与无门槛变卦 |
| **NVIDIA NeMo Guardrails** | 固定业务脚本的强规则路径约束（客服/合规） | 面向开放度更高的收敛方案讨论，决策权归用户，并通过「结果倒推测试」严控对正当深挖的误报 |
| **Langfuse** / **Opik** | 开发者侧事后 Trace 观测与离线打分平台 | 以 MCP + Hook 直接嵌入 Agent 对话循环，在轮次边界按需回注仍然有效的纠偏建议 |

---

## 仓库目录结构

```text
drift-guard/
├── README.md                   # 项目总览、一键安装与全量评测结论
├── install.py                  # Antigravity / Gemini CLI / Codex CLI 一键自安装脚本
├── mcp_server.py               # 零外部 SDK JSON-RPC 2.0 Stdio MCP Server（6 Tools）
├── skill/SKILL.md              # 标准 Agent Skill（并行流水线 + 1 行状态条 + 自然交互）
├── adapters/hook_runner.py     # Antigravity (PreInvocation/Stop)、Gemini & Codex Hook 入口
├── core/                       # 宿主无关核心引擎（账本、裁判 Prompt、状态机、原子落盘）
├── benchmark/                  # Golden Eval v1.0（18 段人审集 + 33 轮勘误日志 + Schema）
├── eval/                       # 离线评测 Runner、静态 HTML 报告（codex_6_2_low）与 E2E 对照脚本
├── tests/                      # 自动化回归测试（状态机 / MCP / Hook 并发与防竞态）
└── docs/                       # 设计思考文档（design_rationale.md）与端到端对照实录
```
