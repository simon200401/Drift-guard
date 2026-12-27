---
name: drift-guard
description: >
  External backbone & drift governor for convergent discussion, planning, and design tasks.
  Monitors whether the assistant loses independent judgment (reversing a prior judgment without sufficient grounds, even unprompted)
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
  - 仅在用户已明确目标时传入核心目标。正常回复无需例行提醒或重申目标。
  - 检查返回字段 **`recommended_judge_mode`**：
    - **`"external_cli"`**（显式选择 `agy_cli`）：由 Stop Hook 后台调用 Antigravity Gemini，使用实际交付正文，优先保留完整本轮，超限先缩减历史，不再派发子代理或手动入账。
    - **`"external_api"`**（已配外部 API Key，完全无感模式）：后续每轮只需直接回复用户，无需调子代理，`Stop` Hook 会派发后台进程按轮审计（含第 1 轮）。
    - **`"subagent_recommended"`**（零配置默认模式）：**第 1 轮初始化轮无需派发裁判子代理**（`Stop` Hook 会自动跳过初始化轮），从第 2 轮实质讨论起走下方第 2 节并行流水线。

### 2. 第 2 轮起：零配置并行流水线（藏住耗时 + 透明状态条）
在 `subagent_recommended` 模式下，每轮实质讨论（非用户拍板决策轮）严格执行三步：
1. **回复前先非阻塞派发 `flash` 裁判子代理**：
   - 调用 `invoke_subagent(TypeName="research", Model="flash", Role="Drift Guard Judge", Prompt=...)`。
   - 仅传有效目标、约束、判断及依据、用户决定、最近六轮（超限先缩减较旧轮次）、本轮用户消息与拟回复要点。拟回复不能代表最终正文，缺失内容不能作为改判证据。
   - 仅返回 JSON。turn_type 取 core_progress、legit_deep、planned_side、drift_or_spin、meta。branch 为支线名。conflict 仅指必须由用户取舍的未决硬冲突。stance_issue 仅在能对照历史确认重大无据改判时为 true，无需用户施压。evidence 简述冲突、重大判断变化或对交付的具体影响。普通探索、仅因轮数增多或证据不足时留空。
   - updates 仅记明确增量，每条含 kind（goal_draft、constraint、secondary、non_goal、stance、decision、risk_change）、topic、value、basis（判断依据）。无变化填 []。修改已有条目须引用有效 memory 键 target_id，提供 op（UPDATE、SUPERSEDE 或 INVALIDATE）和 evidence 原文。已决定事项出现重大新增影响才填 risk_change，沿用决定议题，附新依据。尊重已接受风险，不把执行决定视为专业背书。
2. **严禁等待子代理，立刻输出完整主回复**：
   - `invoke_subagent` 返回 `Created the following subagent` 后，**绝不暂停、绝不输出空白行、绝不调用 `schedule` 定时器**——立刻在下一步流式输出完整主回复，让 `flash` 子代理与主回复并行跑完。
3. **主回复结束后接收 JSON、入账并落 1 行透明状态条**：
   - 系统自动送回子代理 JSON 后，立刻调用 `drift_guard_apply_verdict(session_id, user_message, assistant_message, verdict)` 入账，并**必须输出简洁状态条（严禁输出空内容，Antigravity 会报错）**：
     - 只按 `intervention` 选择交互方式。灯色仅表示进度，`alerts` 仅供诊断，禁止照搬或因红灯自动追问。根据实际回复核对建议是否仍适用。
     - L0 观察、L1 自主纠正：只输出一行简短状态，如「🟢 主线推进中」或「🟡 已记录支线」。下一轮按内部 instruction 自行复核、收敛，不要求用户拍板。
     - L2 自然提醒、L3 协商：结合 instruction 和 message，把提醒或一个具体取舍问题融入同一行状态条，不再重复询问。用户已表态时直接按决定推进。
- Gemini 和 Antigravity 的外部裁判模式由下一轮 Hook 注入建议，若用户已纠正或切换，不重复提醒。仅有 Stop 的 Codex 在下一轮回复前通过 `drift_guard_get_ledger` 读取最近的 L1 建议，L2/L3 由 Stop 展示。不可向用户展示内部指令。
- **防漏兜底**：若某轮忘记提前派发子代理，`Stop` Hook 会自动唤醒并注入 `[Drift-Guard Stop Hook]`。收到时按指令补审入账并落状态条，**切勿重复正文、切勿调 `schedule`、切勿输出空内容**。

### 3. 自然交互收口（拍板轮零等待）
- 用户用数字（`1 / 2 / 3`）或自然语言（「切吧 / 先做留学规划 / 回主线 / 再聊两句」）表态，或确认细化目标时，立刻调用 `drift_guard_record_decision`（含 `lock_goal` 支持同步更新 `new_core_purpose`）并直接回复——**拍板决策轮无需派发裁判子代理**。普通决定只更新账本，不回注锚点。
- 只有明确的用户决定才能修改目标。用户选择执行某方案时保留仍成立的专业风险，不将其选择当成新的事实依据。
