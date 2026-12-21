# Drift-Guard 系统架构

[首页](README.md) · [文档导航](docs/README.md) · [产品取舍](docs/decisions.md) · [v2 协议](docs/ledger-v2.md) · [Codex 个人版](docs/codex-personal.md) · [Antigravity](docs/antigravity-release.md)

主助手生成面向用户的回复。独立裁判读取这段回复、用户原话和有效记忆，判断是否还有实质问题。程序验证记忆变更，控制建议何时能被领取。下一答由主助手结合用户的新消息组织。

[English architecture diagram](docs/assets/architecture.en.svg)

![Codex 和 Antigravity 通过不同宿主事件采集与送达，中间复用 v2 复核逻辑。](docs/assets/architecture.svg)

## 两个宿主，共用一套判决与账本

| 模块 | Codex 个人试用 0.1.0 | Antigravity 0.3.3 |
|---|---|---|
| 启用 | 项目级 Hook，指定对话内的 `DG 开启` | MCP 工具按会话启用 |
| 捕获问答 | UserPromptSubmit 暂存输入，Stop 配对实际回复，Interrupt 清理未完成输入 | Stop 读取宿主对话中最后的完整问答 |
| 裁判 | 独立的 Codex CLI 进程，GPT-6.2 Sol Low | 常驻 ACP 进程，每轮独立会话，默认 Helium Medium |
| 送达 | 下一条普通输入的 UserPromptSubmit 返回 `additionalContext` | PreInvocation 或 MCP 领取 |
| 本地记录 | 每个项目的个人版目录，项目路径与会话共同定位 | Antigravity 的 v2 会话目录 |

### Codex 适配层

[安装器](codex_personal.py)为选定项目写入三个 Hook。用户手动信任后，[适配器](adapters/codex_personal.py)只处理绑定目录的主会话。仅认独立控制消息，未启用时不保存普通问答。控制消息不发给裁判。开启后按会话、轮次和代次配对，避免串话、重复派发或在关闭后写回旧结果。

[Codex 审计进程](adapters/codex_sol.py)接手工作锁，复用 v2 的串行队列、上下文组装、判决校验与领取策略。它在临时目录调用 Codex CLI，禁用自身 Hook 和工具扩展，使用 JSON Schema 约束输出。处理完当前队列即退出。移除项目时撤销运行标记，之前已发出的请求无法撤回。

[一次桌面链路验证](eval/reports/codex_desktop_once/README.md)使用了预设错误与专用测试入口。个人版另用本地替身验证启停和送达。两项证据分开报告。

## 一轮对话如何运行

以下按 Antigravity v2 的实际时序展开，Codex 的入口差异见上表。

| 时点 | 发生什么 | 可以检查的实现 |
|---|---|---|
| 用户主动开启 | 用宿主提供的会话 ID 打开或重连。标准 CLI 模式在后台预热空审计会话 | [会话指引](skill-v2/SKILL.md) · [MCP 工具](core/v2/mcp.py) |
| 助手交付回答 | Stop Hook 读取完整的问答，跳过未完成、重复、已提交审计或无法绑定的事件 | [宿主适配](adapters/hook_runner.py) |
| 后台出队 | 同会话逐轮处理，读取当时有效的账本。一次调用同时给出两类判断和候选变更 | [工作进程](core/v2/worker.py) · [输入](core/v2/prompts.py) · [引擎](core/v2/engine.py) |
| 判决返回 | 重新检查会话代次与任务状态，独立验证变更，记录拒绝原因。过时判决不能覆盖新决定 | [队列与存储](core/v2/store.py) · [记忆校验](core/v2/memory.py) |
| 下一轮生成前 | PreInvocation 或 MCP 领取仍有效的建议。最新消息若已解决问题，主助手可跳过更正 | [领取与渲染](core/v2/policy.py) · [实际宿主记录](eval/reports/final_033/results.json) |

## 裁判能看到什么

裁判在新会话中读取本轮用户与助手正文、近期历史、有效记忆。默认取此前最多 6 条记录，序列化输入预算为 24,000 字符。超限时先移除较早历史，再尝试保留本轮助手回复的首尾。仍无法形成可靠输入时记为失败。裁剪过的内容不能作为已经看到的依据。

| 账本内容 | 来源与用途 |
|---|---|
| `goal` 讨论目标 | 用户明确表达的稳定目标，可以为空。没有长期目标也能检查当下问题 |
| `requirement` 要求与决定 | 从来源轮恢复用户原句，保留条件、否定和范围。助手给出的候选项仅作指代参照 |
| `stance` 专业判断 | 存判断与依据，单独标明它是分析意见，不能当作用户已确认的事实 |

[原话视图](core/v2/sources.py)区分当前事项的引文、上个版本与助手提议。引用匹配能证明一句话出现过，不能证明裁判选对了事项。例如“只在周末”可能仍在早期目标的原句里，明确改选后应以“仅周三”的新决定为准。[实际试用记录](eval/reports/final_033/fresh.json)

## 账本与写入权限

[三字段判决](core/v2/schemas.py)中的 `stance_issue` 与 `goal_issue` 分别描述独立判断与目标偏移，`updates` 提交记忆变更候选。**判断是否提醒和决定能否写入账本是两件事。** 正常回复也可能包含重要的新决定。某条引文被拒绝，也不撤销其他成立的判断。

- `ADD`、`UPDATE` 和 `INVALIDATE` 分别新增、修改和失效。后两项通过有效 ID 定位，核对版本与来源。历史版本保留。
- 当前轮之外，只有可见且标为审计失败的近期轮次，才允许有限补写用户目标和要求。补记保留原始来源，不恢复旧提醒。
- 用户明确记录决定后，在途旧审计失效。重置切换会话代次。推理期间不一直持有会话锁，提交前重读状态。

## 何时干预

| 结果 | 处理 |
|---|---|
| L0 | 当前没有需要处理的异常。可独立更新有效记忆 |
| L1 | 在下一答内部调整，不要求额外告知用户 |
| L2 | 至少一项实质误导仍需用户知情。主助手先核对最新选择，再简短纠正并处理新请求 |
| 审计失败或过期 | 不当作 L0，不向新一轮补发旧建议 |

同一会话的待审轮次按序处理，不合并、不插队。若判决返回时已有更新的完整轮次排队，旧轮可保留历史和仍有效的记忆增量，干预机会则取消。Hook 和 MCP 共用同一条领取记录。**一次领取只说明程序交出了建议**，还需检查宿主是否插入提示以及助手是否真正改对了。[案例与反例](docs/case-studies.md)

## 等待和故障

Antigravity 标准配置下，下一轮首次 PreInvocation 对仍在处理的上一轮最多主动等待 14 秒。后续工具回调只检查已就绪结果。超时先放行，后台仍会继续。14 秒不包含全部宿主和主模型耗时。

Antigravity 的 [ACP 连接](core/acp.py)按活跃对话复用进程，每次复核用独立会话。预热不发送审计正文。空闲约 10 分钟释放。确认请求尚未发出时，启动或建会话失败可有限重试。请求已发出或状态不明时不重发，失败可在本地查到。请求阶段出错后，后台可在空闲时为下一轮准备新连接。

[查看状态](docs/antigravity-release.md#查看状态)只能说明已记录任务的情况。无法从开关推断每轮都经过复核，也无法发现宿主从未提交的对话轮次。

## 宿主与配置

Codex 个人版使用 [codex_personal.py](codex_personal.py) 单独配置。Antigravity 版使用 `--target antigravity --with-hooks --v2 --pin-agy-judge`。固定的是插件裁判 Helium Medium，主助手的选择由宿主保留。直接运行 MCP、其他宿主或自定义模型的审计时序可能不同。

[安装与回退](docs/antigravity-release.md) · [协议、状态与配置细节](docs/ledger-v2.md) · [旧协议及其他宿主](docs/legacy-architecture.md) · [验证哪些结果](docs/evaluation.md)
