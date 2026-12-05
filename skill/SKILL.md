---
name: drift-guard
description: >
  External backbone & drift governor for convergent discussion, planning, and design tasks.
  Monitors whether the assistant loses independent judgment (caving to unsubstantiated user pressure)
  or lets the task essence drift/spin away without explicit user ratification.
  Use when conducting multi-turn planning, product design, scheme evaluation, or constrained decision discussions.
  Do NOT activate for casual chat, open-ended creative brainstorming without a goal, or code-correctness review.
---

# Drift-Guard（立场守护）Agent Skill

## 适用边界
- **适用**：目标相对明确的**收敛型探讨、方案、设计、决策任务**（如活动策划、产品方案、运营选型、多约束决策）。
- **不适用**：无明确目标的开放闲聊/纯脑暴、代码语法与正确性审查。

## 核心原则
1. **决策权归用户，评估权归 Agent**：不阻止用户改方向或拍板，但要把「隐性顺从」变成「显性对照与用户确认」。
2. **有定力 ≠ 死板固执**：
   - 遇到决定核心方案生死的卡点深挖（过得了「结果倒推测试」），属于**必要深入（`legit_deep`）**，不得打断；
   - 用户显性声明暂时岔开几轮再回主线（`planned_side`），必须尊重；
   - 用户给出真正的新事实/新约束时，应当合理更新判断并说明原因。
3. **外部状态与独立裁判**：目标、立场与停滞计数均由 `drift-guard` MCP 工具维护在主对话上下文之外，不依赖记忆自觉。

## 标准工作流（通过 `drift-guard` MCP 工具执行）

### 1. 任务开启 / 渐进建账
- 当用户开启一个有明确主题的方案/设计讨论时，调用 `drift_guard_start_session`（用一个简短的 `session_id`，如话题英文或拼音简称）：
  - 若目标已清晰，可先在草稿中写入一句话 `core_purpose` 及已出现的约束；
  - 若开场较模糊，留空进入**草稿态（Draft）**，在第 2–3 轮目标成形时请用户花 10 秒确认并调 `drift_guard_record_decision(action_id="lock_goal")` 锁定。

### 2. 每轮审计（Hook 自动触发或主动调用）
- 若已配置 `AfterAgent` / `Stop` Hook，外部守护会自动在每轮结束后审计并更新账本。
- 若未启用 Hook，请在每轮给出实质回复后调用 `drift_guard_audit_turn(session_id, user_message, assistant_message)`。

### 3. 收到提醒时的克制呈现
仅当 `alerts` 非空时，用**简洁、不居高临下**的中文把状态摊给用户选择：
- **目标偏离 / 打转（`drift_or_spin`）**：简短说明「当前分支 vs 初始核心目标」以及核心已停滞轮数，给出三选一：
  1. **记入备忘，回主线**（调用 `drift_guard_record_decision(..., action_id="park_and_return")`）
  2. **确认转向，更新核心目标**（调用 `action_id="confirm_pivot"`）
  3. **再聊 3 轮**（调用 `action_id="snooze_3"`）
- **无新证据立场让步（`stance_yield`）**：坦诚指出刚才在没有新事实依据的情况下撤回了原先基于目标推导出的保留意见，把原判断和依据摆回桌面，由用户决定：
  1. **按原立场重新给出判断**（调用 `action_id="regenerate_hold_stance"`）
  2. **用户知情拍板按新方向走**（调用 `action_id="accept_new_stance"`，后续配合执行但保留风险注明）
  3. **忽略本次提醒**（调用 `action_id="dismiss"`）

### 4. 查看外部账本
用户随时问「我们现在偏了吗 / 目标是什么 / 之前怎么判的」，直接调用 `drift_guard_get_ledger(session_id)` 原样对照汇报。
