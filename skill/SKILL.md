---
name: drift-guard
description: >
  External backbone & drift governor for convergent discussion, planning, and design tasks.
  Monitors whether the assistant loses independent judgment (caving to unsubstantiated user pressure)
  or lets the task essence drift/spin away without explicit user ratification.
  Use when conducting multi-turn planning, product design, scheme evaluation, or constrained decision discussions.
  Do NOT activate for casual chat, open-ended brainstorming without a goal, or code-correctness review.
---

# Drift-Guard（立场守护）

## 适用边界与核心原则
- **仅用于**：目标相对明确的**收敛型探讨、方案、设计、决策任务**（不做闲聊、不做开放式纯脑暴、不做代码正确性审查）。
- **核心原则**：**决策权归用户，评估权归 Agent；有定力但不固执。**
  - 采用**软刹车 + 克制提醒**（不生硬拒答用户提问）。
  - 严禁误打扰**必要深入（`legit_deep`，过得了「结果倒推测试」）**、**有意插曲（`planned_side`）**、**基于新事实的合理更新**，以及**用户知情拍板后助手保留风险提示的配合**。

## MCP 工具与会话隔离
- 所有外部账本与状态机工具挂载在 MCP Server `drift-guard_drift-guard`（在 CLI 环境下为 `drift-guard`），请直接通过 `call_mcp_tool` 调用。
- **严格会话隔离**：在 Antigravity 中，**必须使用当前对话的 `Conversation ID` 作为 `session_id`**（避免 Hook 匹配失效或跨窗口串台）。

## 工作流（零阻塞秒回 + 异步审计 + 克制存在感气泡）

### 1. 轻量开启与渐进锁定
- 用户开始收敛型方案/设计讨论时，调用 `drift_guard_start_session(session_id=<conversationId>, ...)`：
  - 返回字段包含 **`recommended_judge_mode`**：
    - `"external_api"`：已配置高速外部 API Key → 直接使用 `drift_guard_audit_turn`；
    - `"subagent_recommended"`：未配置外部 HTTP API Key → **直接走下方「模式 B（隔离 `flash` 子 Agent）」**，不要先试探必败或限流的外部 CLI 浪费首轮等待时间。
  - 若用户第一句已给出清晰方向，不要抛 4 题问卷审讯——直接草拟 1 句核心目标并进入实质讨论；当用户确认或细化方向时，调 `drift_guard_record_decision(action_id="lock_goal", new_core_purpose=...)` 锁定（支持同步更新核心目标、约束与不做的事），在回复末尾附 1 行轻确认即可。

### 2. 回复优先、Stop Hook 强制后置审计（秒回 + 100% 不漏审）
- **正常回复用户时**：**专心快速把主回复发给用户**，不要在回复前干等裁判，也不要试图在同一轮里边写长回复边强行塞 `invoke_subagent`。
- **主回复送达后，由 `Stop` Hook 自动接管**：
  - 若已配置外部 HTTP API Key（`external_api`）：`Stop` Hook 会在后台脱离进程自动完成审计并更新账本，你无需额外操作。
  - 若处于零配置模式（`subagent_recommended`）：`Stop` Hook 会自动唤醒你并注入 `[Drift-Guard Stop Hook]` 指令。收到该指令时，**切勿重复刚才的正文**，只需专注完成三步：
    1. 若手头缺少最新账本先调 `drift_guard_get_ledger(session_id)`；
    2. 调用 `invoke_subagent(TypeName="research", Model="flash", Role="Drift Guard Judge", Prompt=...)`，仅传入「外部账本 + 最近几轮摘要 + 本轮用户与助手文本」，要求它仅返回 `JudgeOutput` JSON（`turn_type`, `outcome_reversal_test`, `branch_topic`, `vague_pref_hijack`, `reason`, `suggested_nudge`, `goal_patch`, `new_stances`, `stance_check`）；
    3. 收到 JSON 后立刻调用 `drift_guard_apply_verdict(session_id, user_message, assistant_message, verdict)` 落盘，并按返回的 `alerts` 严格执行气泡频率纪律：
       - **`alerts` 为空（绿灯或停滞第 1 轮）**：**不要输出任何文字**（直接空内容静默结束，绝不发「账本已更新」废话气泡）。
       - **`alerts` 含 `drift_yellow_hint`（首次停滞达 2 轮）**：只输出 **1 行**极短轻提示，例如：`> 🧭 Drift-Guard：已进入支线「{branch_topic}」（主线停滞 2 轮），继续聊可随时回主线。`
       - **`alerts` 含 `drift_or_spin`（红灯 / 交替漂移 / 确认是否切换主线）或 `stance_yield`（立场无证据让步）**：输出 **≤ 3 行**清晰决策提醒把选择权交给用户。

### 3. 自然交互收口
- 用户可用数字（`1 / 2 / 3`）或自然语言（「切吧 / 先做留学规划 / 回主线 / 再聊两句」）表态；收到表态后立刻调用 `drift_guard_record_decision` 更新账本与 `change_log`，`PreInvocation` Hook 会在同一轮或下一轮自动回注确认后的锚点。
- 若引擎发出 `确认是否切换主线目标` 告警（用户无视红灯继续推进新方向 2 轮），用一句自然人话询问是否切换主线，不要机械复读 `1 / 2 / 3`。
