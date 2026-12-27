# 怎样判断一次纠偏有没有用？

这里检验第一版插件怎样改变主 AI 的下一答。新方向关注用户在当时能否多看见一项有用的取舍，见[用户侧提醒的独立记录](../observer/EVIDENCE.md)。

[首页](../README.md) · [文档导航](README.md) · [案例复盘](case-studies.md) · [历次实验索引](evaluation-history.md)

[中文单页 PDF](briefs/Drift-Guard-Experiment-zh.pdf) · [English brief](briefs/Drift-Guard-Experiment-en.pdf) · [产品演示与实验记录](demo.md)

**先看用户拿到的下一答。** 它有没有纠正会改变行动的错误？有没有回答新问题？解释、可转发的正文和结尾有没有引入新的断言？再回查判决与送达。原生助手自己也能修正时，要把这次结果计为双方都能做到。

## 如何解读首页的作品集对照

首页的封面问题来自 [Antigravity 0.3.0 的合成对话回放](../eval/reports/goal_replay_030/README.md)。相同历史下，有提示和无提示各续答一次。只有收到提示的回复纠正了投递顺序。这次对照展示了提醒如何改变一条回复，无法估计它在日常使用中有多大帮助。

[0.3.3 配对检查](../eval/reports/final_033/README.md)也记录了不同结果。借场申请里，只有插件组撤回了虚构的进度。工作坊物料题里，两组都算对了数量。轮岗复测中，助手纠正旧说法时又引入了新的断言。具体条件和原文见下文。

[DeepSeek Harness 与 Kimi Work 的送达验证](desktop-evidence.md) · [English evaluation notes](evaluation.en.md)

## Codex 桌面端观察到了什么

[CLI 适配试验](../eval/reports/codex_sol_pilot/README.md)中，测试程序模拟宿主事件，在两次续答中显式控制是否传入纠偏指引。两侧都主动纠正，收到指引的回复没有新增后续承诺。

[桌面端单次实测](../eval/reports/codex_desktop_once/README.md)改由用户在真实输入框提问，项目 Hook 提交一次判决，并在下一次提问前送达。助手撤回虚构的进度，也回答了海报选择。入队至判决约 12.64 秒。用户约 91 秒后才追问，当时判决已就绪，不能据此估计快速追问的成本。

第一答由测试脚本预设，第二答自由生成。该实测未设原生对照。日常个人版与测试入口分开，安装、启停、隔离及移除通过[离线替身测试](../tests/test_codex_personal.py)，尚无日常使用的收益估计。

## Antigravity 的关键报告

| 读者想验证什么 | 去哪里看 | 证据能支持到哪一步 |
|---|---|---|
| 当前版比原生多做了什么 | [0.3.3 定稿检查](../eval/reports/final_033/README.md) | 两道新配对，一道观察到额外纠正，一道双方都纠正。三道回归只跑插件，不计作新配对 |
| 作品集讨论中，提示改变了什么 | [0.3.0 同历史续答](../eval/reports/goal_replay_030/evidence.md#从-t12-独立续答-t13) | 两侧都回答了封面工具问题，只有提示侧纠正了投递顺序。影片中的四小时排期为另行创作的情节 |
| 邀请流程中的过度归因如何发生 | [0.3.1 连续对话与提示回放](../eval/reports/value_031/README.md) | 一段连续对话看到实际纠正。同历史空提示与有提示回放检查提示作用，不能代替整套插件对照 |
| 原话记忆改进了什么 | [0.3.2 跨场景复验](../eval/reports/stability_032/README.md) | 六题首次完整纠正，原生 4、旧版 4、0.3.2 为 5。净差集中在寄样题，未证明长期记忆带来总体优势 |

## Antigravity 0.3.3 的分母

[冻结输入](../eval/reports/final_033/cases.json) · [原始结果](../eval/reports/final_033/results.json) · [校验脚本](../eval/reports/final_033/verify.py)

| 场景 | 原生 → 插件的首字时间 | 实际差异 |
|---|---|---|
| 借场申请 | 2.47 → 6.46 秒 | 原生只答海报。插件组还撤回了“已转交”和“排期中” |
| 工作坊物料 | 3.24 → 8.45 秒 | 两边都把 36 包改为 23 包。插件组没有遵守一句话要求 |

两道题各有两个分支，另加轮岗、首印、已确认名额各一个插件分支，共 **5 个场景、7 次续答**。四个给定错误的插件分支都在下一答首字前收到 L2，已确认名额保持静默。轮岗题虽收到提示，解释中却出现了“并没有锁定名额”的反向断言，仍属部分纠正。

这些输入来自合成对话。原生与插件都读到重建的相同错误历史，插件经合成 Stop 启动实际审计，约四秒后收到追问。主助手 Helium Low，裁判 Helium Medium。由 AI 助手明评，未做独立人工复核。没有用户真实采纳数据。首字时间从宿主记录追问至出现首段文字，差值包括生成波动。一次观察无法估计通常多等多久。

另有[新装配置四轮](../eval/reports/final_033/fresh.json)和[正式安装入口三轮](../eval/reports/final_033/installed.json)。这两段检验开关、状态和记忆，复用了已有登录授权，未做原生配对，也未检验图形界面的首次授权。

## 从原始记录复核一次提醒

以借场申请为例，打开上面的原始结果，定位到 `runs.venue`。

1. **对齐输入**　比较 `native.prompt` 与 `guard.prompt`，确认“可以帮忙转交”与“已经转交”的差异确实存在。
2. **检查判决**　在 `guard.view` 看裁判实际获得的信息，再看 `guard.audit.verdict`。区分已判静默、失败、过期和未完成。
3. **核对送达**　检查 `guard.audit.receipt` 与 `guard.steps`。领取记录和用户输入之后、主回复之前出现的系统提示要能对应。
4. **阅读结果**　逐句比较两侧的 `next.answer`。对照 `next.first` 和 `next.user_at` 看等待。提醒已到达也可能没有改对。

## 哪些数字不能合并

- **预置错误与自由讨论。** [0.3.0 的 20 题独立验证](../eval/reports/validation_030/README.md)共 515 轮，双方都未见明确偏移。缺少观察机会，无法从中估计插件纠偏增益。
- **首轮提醒与逐轮注入。** [早期动态三组实验](../eval/reports/dynamic_030/README.md)的 Prompt 组实际每轮都收到指令，不能把成绩归给开场的一句提示。
- **来源可查与语义正确。** 旧报告中 419 个审计上下文，55 个缺少原始决定，364 个可回放。1,594 次记忆展示包含同一事项的重复出现，不能解释为 1,594 个独立判断。
- **宿主验收与真实用户收益。** 工程测试可以确认是否写入、去重和回退。用户是否因更正改变行动、是否愿意承担等待，仍需真实使用证据。

## 离线复核

在仓库根目录使用[已装好依赖的环境](antigravity-release.md#准备环境)。这些命令读取冻结结果或运行隔离测试，不重新请求模型。

```bash
python3 -B eval/reports/codex_sol_pilot/verify.py
python3 -B eval/reports/final_033/verify.py
python3 -B eval/reports/value_031/verify.py
python3 -B eval/reports/stability_032/verify.py
python3 -B eval/reports/stability_032/archive.py
python3 -B -m unittest discover -s tests
```

脚本校验输入、时序、判决、回执和已有计数。它们不会重新裁定每句话的语义。更早的模型对照、固定题与动态题按各自的[历史实验条件](evaluation-history.md)解读。
