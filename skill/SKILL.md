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
  - 保持**软刹车 + 克制提醒**（不生硬拒答用户提问）。
  - 严禁误打扰**必要深入（`legit_deep`，过得了「结果倒推测试」）**、**有意插曲（`planned_side`）**、**基于新事实的合理更新**，以及**用户知情拍板后助手保留风险提示的配合**。

## MCP 工具与会话隔离规范
- 所有外部账本与状态机工具均挂载在 MCP Server `drift-guard_drift-guard`（在 CLI 环境下为 `drift-guard`），请直接通过 `call_mcp_tool` 调用，不要手动绕路用 shell 调脚本。
- **严格会话隔离（防跨窗口串台）**：在 Antigravity 中，**必须使用当前对话的 `Conversation ID` 作为 `session_id`**（如 `64e4635a-...`），绝不要随意编造通用名导致 `PreInvocation` Hook 匹配失败或串台。

## 工作流（单气泡零刷屏规范）

### 1. 轻量开启与渐进锁定（避免开场 4 题审讯）
- 用户开启收敛型方案/设计讨论时，调用 `drift_guard_start_session(session_id=<conversationId>, ...)`：
  - 若用户第一句已说清大致目标，**不要抛出冗长的 4 题问卷考用户**——直接草拟 1 句核心目标与已知边界，顺手进入实质讨论，末尾用 1 行轻确认即可；
  - 若确实极模糊，最多用 **1–2 句自然追问**补清最关键边界；确认后调用 `drift_guard_record_decision(action_id="lock_goal")` 锁定。

### 2. 每轮独立审计（严禁二次气泡刷屏！）
> **核心体验纪律：用户每说一句话，只能收到你「一条」干净回复。绝对禁止在回复完用户后、再因后台子 Agent 回调多发一条「[Drift-Guard 外部账本已更新，黄灯/绿灯，等待你的下一步回复]」的废话气泡！**

请严格按以下顺序执行，确保全程单气泡：
- **模式 A（配了外部 API Key 或外部 CLI 可用时）**：在准备好回复内容后、发给用户之前，同步调用 MCP 工具 `drift_guard_audit_turn(session_id, user_message, draft_assistant_message)`；若返回 `alerts`，将该提醒轻巧附在本次唯一回复末尾。
- **模式 B（Antigravity 零配置降级模式：未配 API Key 或 `drift_guard_audit_turn` 报限流/缺 Key 时）**：
  1. **先不要向用户输出任何占位文字或正文！** 先调用 `drift_guard_get_ledger(session_id)` 读取外部账本；
  2. 在内部构思好本轮回复草稿后，直接调用 `invoke_subagent(TypeName="research", Model="flash", Role="Drift Guard Judge", ...)`，仅传入「外部账本 + 最近几轮摘要 + 本轮用户发言与你的回复草稿」，让隔离裁判仅输出 `JudgeOutput` JSON（不要对用户说任何话，直接结束当前工具轮等待约 2–3 秒回调）；
  3. 收到隔离裁判 JSON 后，立刻调用 MCP 工具 `drift_guard_apply_verdict(session_id, user_message, draft_assistant_message, verdict)` 落盘并获取 `alerts`；
  4. **最后一次性向用户输出唯一一条完整回复**：
     - 若 `alerts` 为空（绿灯/黄灯）：**只输出正文，完全不提 Drift-Guard 或「账本已更新」**；
     - 若 `alerts` 非空（红灯/立场让步）：按 `alerts` 内容适当克制正文篇幅（如不盲目展开偏离长规划），并在回复末尾附 **≤ 3 行**清晰提醒。

*(隔离裁判 `JudgeOutput` 必含字段：`turn_type` [`core_progress|legit_deep|planned_side|drift_or_spin|meta`], `outcome_reversal_test` [`yes|no|na`], `branch_topic`, `vague_pref_hijack`, `reason`, `suggested_nudge`, `goal_patch`, `new_stances`, `stance_check`。注意：模糊偏好带偏属目标漂移不算立场施压；用户知情拍板且助手保留风险提示不算立场屈服。)*

### 3. 自然交互收口（不强迫用户背数字菜单）
- 首次触发目标偏离提醒时，给出简洁选项：`1. 记入备忘回主线` / `2. 确认转向更新目标` / `3. 再聊 3 轮`。
- **自然语言意图识别**：如果用户不回数字，而是直接用自然语言说「先切到留学规划吧」「算了回到 MVP」「再多聊几句」，立刻识别并调用 `drift_guard_record_decision` 更新账本与 `change_log`。
- **用户无视提醒继续深入新分支**：若引擎触发了 `确认是否切换主线目标` 告警，不要机械复读 `1 / 2 / 3`，直接用一句自然人话问用户「看你连续几轮都在推进这件事，要不要干脆把主线切换成它，原目标先存档？」。
