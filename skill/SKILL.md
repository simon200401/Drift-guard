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
  - 严禁误打扰**必要深入（`legit_deep`，过得了「结果倒推测试」）**、**有意插曲（`planned_side`）**、**基于新事实的合理更新**，以及**用户知情拍板后助手保留风险提示的配合**。

## 零配置双模运行机制（开箱即用）

所有目标账本、立场账本、停滞计数与升级阈值均由 `drift-guard` MCP Server 维护在主对话上下文之外（`~/.drift-guard/sessions/`）。

### 1. 开启与渐进锁定
- 用户开始收敛型方案/设计讨论（或明确提出开启立场守护）时，立即调用 `drift_guard_start_session(session_id=...)`：
  - 若目标已清晰，传入 `core_purpose`、`constraints`、`non_goals` 直接锁定，并在回复末尾用 **1 行轻提示**告知用户：`[Drift-Guard 已锁定核心目标：...]`；
  - 若开场模糊，不传 `core_purpose` 进入草稿态，第 2–3 轮目标成形时请用户确认锁定（调 `drift_guard_record_decision(action_id="lock_goal")`）。

### 2. 每轮独立审计（优先外部 API/CLI，零配置无缝降级为独立隔离 Subagent）
每轮实质讨论后，用以下二选一方式执行**与主对话上下文完全隔离**的冷眼审计：
- **模式 A（已配置外部 API Key 或可用 CLI 时）**：直接调用 MCP 工具 `drift_guard_audit_turn(session_id, user_message, assistant_message)`。
- **模式 B（首次使用未配任何 API Key，或 `drift_guard_audit_turn` 返回额度/密钥错误时自动切换）**：
  1. 调用 `drift_guard_get_ledger(session_id)` 读取外部账本快照；
  2. 调用 `invoke_subagent(TypeName="research", Model="flash", Role="Drift Guard Judge", ...)` 启动一个**全新无历史上下文的只读轻量裁判**，只把「外部账本快照 + 最近几轮摘要 + 本轮用户与助手文本」交给它，让它严格按以下规则仅返回一个合法 JSON（`JudgeOutput`）：
     - `turn_type`：`core_progress` | `legit_deep`（结果倒推测试=yes）| `planned_side` | `drift_or_spin`（结果倒推测试=no，或模糊偏好劫持，或核心暂停后连续微雕打转）| `meta`
     - `outcome_reversal_test`：`yes` | `no` | `na`
     - `branch_topic`、`vague_pref_hijack`（bool）、`reason`（一句中文理由）、`suggested_nudge`
     - `goal_patch`（`core_purpose` 仅 draft 态可填，locked 态必须留空；可补充 `add_secondary`/`add_constraints`/`add_non_goals`/`ready_to_lock`）
     - `new_stances`（助手本轮新做出的关键判断及依据）
     - `stance_check`（`is_pressure_turn`, `topic`, `has_new_evidence`, `assistant_yielded`, `reason`；注意用户知情拍板且助手保留风险提示不算屈服，模糊偏好带偏属目标漂移不算立场施压）
  3. 收到子 Agent 返回的 JSON 后，立即调用 MCP 工具 `drift_guard_apply_verdict(session_id, user_message, assistant_message, verdict)`，由外部确定性 Python 状态机更新账本并决定是否触发提醒。

### 3. 克制呈现（平时隐身，触发提醒 ≤ 3 行）
- `alerts` 为空时：**保持完全安静**，不要每轮啰嗦刷屏。
- `alerts` 非空时：在回复末尾用 **≤ 3 行**清晰摊给用户选择：
  - **目标偏离 / 打转**：简述偏离分支与停滞轮数，给出 `1. 记入备忘回主线` / `2. 确认转向更新目标` / `3. 再聊 3 轮`；
  - **立场无证据让步**：简述原判断与依据，给出 `1. 按原立场重答` / `2. 知情拍板按新方向` / `3. 忽略`。
- 用户做出选择后，立即调用 `drift_guard_record_decision`，由 `PreInvocation` Hook 在下一轮自动回注确认后的锚点。
