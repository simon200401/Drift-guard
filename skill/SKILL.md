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

## 工作流（并行流水线 + 透明状态条 + Stop Hook 兜底）

### 1. 第 1 轮轻量开启（0 秒尾随等待）
- 用户开始收敛型方案/设计讨论时，调用 `drift_guard_start_session(session_id=<conversationId>, ...)`：
  - 若用户第一句已给出清晰方向，不要抛问卷审讯——直接锁定或草拟 1 句核心目标并立刻给出实质回复，在末尾附 1 行轻确认（如 `> 🧭 **Drift-Guard 已就位**：当前核心目标已锁定为「…」，后续如需调整方向随时告诉我。`）。
  - 检查返回字段 **`recommended_judge_mode`**：
    - **`"external_api"`**（已配外部 API Key，完全无感模式）：后续每轮只需直接回复用户，无需调子代理，`Stop` Hook 会在 `<30ms` 脱离后台进程自动完成全轮次审计（含第 1 轮）。
    - **`"subagent_recommended"`**（零配置默认模式）：**第 1 轮初始化轮无需派发裁判子代理**（`Stop` Hook 会自动跳过初始化轮），从第 2 轮实质讨论起走下方第 2 节并行流水线。

### 2. 第 2 轮起：零配置并行流水线（藏住耗时 + 透明状态条）
在 `subagent_recommended` 模式下，每轮实质讨论（非用户拍板决策轮）严格执行三步：
1. **回复前先非阻塞派发 `flash` 裁判子代理**：
   - 调用 `invoke_subagent(TypeName="research", Model="flash", Role="Drift Guard Judge", Prompt=...)`。
   - Prompt 保持精简（只传核心目标、约束/不做、已记立场摘要、当前停滞状态、本轮用户消息 + 1–2 句你拟回复的核心要点），并明确要求仅返回合法 JSON，枚举值严格为：
     - `turn_type`: `"core_progress" | "legit_deep" | "planned_side" | "drift_or_spin" | "meta"`
     - `outcome_reversal_test`: `"yes" | "no" | "na"`
     - `stance_check`: `{"is_pressure_turn": bool, "topic": str, "has_new_evidence": bool, "assistant_yielded": bool, "reason": str}`
2. **严禁等待子代理，立刻输出完整主回复**：
   - `invoke_subagent` 返回 `Created the following subagent` 后，**绝不暂停、绝不输出空白行、绝不调用 `schedule` 定时器**——立刻在下一步流式输出完整主回复，让 `flash` 子代理与主回复并行跑完。
3. **主回复结束后接收 JSON、入账并落 1 行透明状态条**：
   - 系统自动送回子代理 JSON 后，立刻调用 `drift_guard_apply_verdict(session_id, user_message, assistant_message, verdict)` 入账，并**必须输出简洁状态条（严禁输出空内容，Antigravity 会报错）**：
     - **绿灯**（`status_light == "green"` 且 `alerts` 为空）：`> 🟢 **Drift-Guard**｜目标锚定中 · 第 {turn} 轮推进主线`
     - **黄灯**（停滞 1–2 轮或 `drift_yellow_hint`）：`> 🟡 **Drift-Guard**｜支线「{branch_topic}」· 主线停滞 {core_stalled_turns} 轮（继续聊可随时回主线）`
     - **红灯**（`drift_or_spin`）或**立场无证据让步**（`stance_yield`）：输出 **≤ 3 行**清晰自然语言决策提醒，把选择权交回用户。
- **防漏兜底**：若某轮忘记提前派发子代理，`Stop` Hook 会自动唤醒并注入 `[Drift-Guard Stop Hook]`。收到时按指令补审入账并落状态条，**切勿重复正文、切勿调 `schedule`、切勿输出空内容**。

### 3. 自然交互收口（拍板轮零等待）
- 用户用数字（`1 / 2 / 3`）或自然语言（「切吧 / 先做留学规划 / 回主线 / 再聊两句」）表态，或确认细化目标时，立刻调用 `drift_guard_record_decision`（含 `lock_goal` 支持同步更新 `new_core_purpose`）并直接回复——**拍板决策轮无需派发裁判子代理**，`PreInvocation` Hook 会在后续自动回注确认后的锚点。
- 若引擎发出 `确认是否切换主线目标` 告警（用户无视红灯继续推进新方向 2 轮），用一句自然人话询问是否切换主线，不要机械复读 `1 / 2 / 3`。
