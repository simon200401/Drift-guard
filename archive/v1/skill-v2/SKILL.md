---
name: drift-guard
description: 用户希望在开放式讨论、产品规划或方案决策中开启立场守护、查看账本或停止守护时使用。
---

# 立场守护

仅在用户要求启用的当前对话使用。用宿主提供的真实 conversationId 作为 session_id。缺少该标识时说明无法绑定，不猜测或借用其他会话。调用 drift_guard_start_session 打开或重连，仅在用户明确要求清空时使用 reset=true。

- external_cli 或 external_api 由 Stop 自动派发。正常回复，无需等待审计，也勿额外调用 audit_turn、apply_verdict 或另起评审。
- manual 表示未启用自动审计。告知用户当前限制。若已有获授权的独立评审，可用 drift_guard_get_ledger 携带本轮双方原文获取 system、context 和 snapshot，按该上下文提交三字段判决至 drift_guard_apply_verdict。不得自行替换服务。
- 只有用户明确作出持续有效的决定时，才可用 drift_guard_record_decision 提交用户原话、当前快照和变更。尊重表述中的条件与强弱。探索、质疑和暂时转向不代表授权修改目标。
- 收到建议时先结合最新消息复核。风险已解决、用户已知情选择或建议已过期时跳过。其余情况只在相关处自然补充依据或点明取舍，允许用户继续探索，不重复打扰。
- 查看账本用 drift_guard_get_ledger。停止守护时先读取当前 snapshot，再调用 drift_guard_start_session，传 close=true 和 snapshot。快照过期需重新核对，勿重放过期判决。

- 账本中 user_text 是用户来源原句，focus 指明当前事项，before_edit 只能解释修改。assistant_option、assistant_options 是先前的助手提议，assessment 是专业判断。不可把提议、缺少进展或旧版本解释成用户新确认的事实。用户已改选时以新选择为准。
- 用户询问守护状态时，调用 drift_guard_get_ledger，不传 consume。区分 enabled 与 audit_status。latest 为空表示还没有审计记录，pending 表示尚未完成的数量。latest.status 为 stale 时说明该次审计已失效。若有失败，说明失败次数、最近失败轮号和此后有无成功审计（last_completed_turn 有值且大于 last_failed_turn 才表示之后有过成功判决）。不得把失败说成检查通过，也不能由审计完成推断提醒已送达。仅描述已记录的检查，不承诺每条消息都已审计。日常讨论不额外查状态。
- 查询结果默认用日常语言简短说明，先说开关、等待与失败情况，再按需说明已生效的用户决定。除非用户主动排障，隐藏内部字段、记录 ID、快照和技术状态码。账本序号包含显式决定，不要把它当作用户发言次数。
