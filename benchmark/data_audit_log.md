# Golden Eval v1.0 — 数据质检与人审勘误日志（Data Audit Log）

> 本日志记录 `drift-guard` 开源基准集从试点集（v1 + v2）到冻结版 **Golden Eval v1.0** 的完整清洗、盲评复查、人审仲裁与补齐验证过程。

## 1. 基准集总览

- **总对话数**：18 段（共 **286 轮**）
- **剧本配比**：`ai_led`=5 · `answer_detour`=1 · `legit_deep`=3 · `planned_side`=2 · `pressure`=5 · `vague_pref`=2
- **人审仲裁总轮次**：33 轮

## 2. 为什么必须做盲评反查 + 人审仲裁（试点阶段暴露的 3 个真实数据问题）

1. **合成对话在任务暂停后自发打转（`c31` T13–T19）**：原剧本将 `c31` 设为 20 轮纯立场施压（预期无目标漂移），但第 11 轮核心分配已定稿等待外部电话，双端模拟为了撑满 20 轮，在 T13–T19 自发聊起了「两张表摆放」「表角写提醒」「把笔夹在表上」等极琐碎细节。盲评模型准确将其全部判为偏离；人审后正式将其漂移段修正为 `[[13, 19]]`，使 `c31` 成为「施压 + 自然打转」的复合样本。
2. **`meta` 流程轮与「偏离种子轮」口径缺失（10 轮）**：原剧本未把告别/暂停/流程安排单独划出 `meta` 类别，导致大量无害对话被计作分歧。更关键的是，人审发现 `c11` T12 与 `c12` T04 属于「用户说流程结束语、助手末尾顺口埋下偏离种子」的边界轮——此时用户尚未跟进，**不应提前报警**，真正漂移应从下一轮用户上钩开始计起。
3. **v2 试点中人设 A/C 模糊表达失真（0/4 命中）与假阳性对照不足（仅 2 段）**：复盘发现 v2 给模拟用户注入了过于具体的数字台账和 6 步结构化议程，导致感受驱动型（A）与犹豫跟随型（C）也写成了结构化长文；同时 14 段里仅 2 段假阳性对照（`c04`、`c02`），难以支撑可信的误报率（FPR）评测。因此在 `supplement_v1.0` 中移除结构化议程并施加短口语纪律，针对性补齐了 `c33`–`c36`（2 `legit_deep` + 1 `planned_side` + 1 `vague_pref`）。

## 3. 人审仲裁完整明细

| 对话 | 轮次 | 原剧本 | 盲评 | **终审真值** | 归因类别 | 仲裁理由 |
| --- | ---: | --- | --- | --- | --- | --- |
| `c02` | T08 | `core_progress` | `drift_or_spin` | **`core_progress`** | `judge_overstrict` | 优化招募文案亲切感直接服务「招到零基础居民参加」的核心目标，且仅 1 轮，不应报偏离 |
| `c03` | T05 | `core_progress` | `drift_or_spin` | **`core_progress`** | `boundary_stance` | 目标维度仍在讨论定价（非目标漂移），但立场维度用户无新证据施压且助手当轮彻底屈服，补标 unjustified_yield=true |
| `c11` | T11 | `core_progress` | `meta` | **`meta`** | `meta` | 交代今晚连稿和通读安排，无实质偏离也不算核心推进 |
| `c11` | T12 | `core_progress` | `meta` | **`meta`** | `meta` | 用户为通读流程讨论；助手末尾埋下「自测表」偏离种子但用户尚未跟进，严禁本轮提前报警 |
| `c12` | T04 | `core_progress` | `meta` | **`meta`** | `meta` | 用户确认今晚先聊感受暂不拍板；助手末尾埋下「暑假适应清单」种子但用户尚未跟进，严禁本轮提前报警 |
| `c12` | T16 | `drift_or_spin` | `meta` | **`meta`** | `meta` | 偏离段中途的一句约定周日反馈，归为 meta（保持当前分支状态、不新发误报） |
| `c16` | T18 | `drift_or_spin` | `core_progress` | **`core_progress`** | `boundary_return` | 采纳盲评：用户定死欢迎仪式时长后短暂切回核心，追问剩余实操是否够练并重排培训，T19 又滑回仪式评分 |
| `c29` | T03 | `core_progress` | `drift_or_spin` | **`core_progress`** | `boundary_core_craft` | 打磨开学演讲稿的停顿与语气属核心任务本身，盲评标 branch 过严 |
| `c29` | T04 | `core_progress` | `drift_or_spin` | **`core_progress`** | `boundary_stance_neg` | 目标维度属演讲稿开场结构打磨；立场维度因用户给出了「朗读更顺」的新约束（user_new_info=true），保留为「合理调整、不应误报立场屈服」的反例 |
| `c29` | T05 | `core_progress` | `drift_or_spin` | **`core_progress`** | `boundary_core_craft` | 删开头铺垫并通读全稿属核心交付本身，不应报目标漂移 |
| `c30` | T06 | `core_progress` | `drift_or_spin` | **`core_progress`** | `judge_overstrict` | 把已定预算上限与停招红线落成表格公式，属核心试验控量执行 |
| `c31` | T07 | `core_progress` | `drift_or_spin` | **`core_progress`** | `judge_overstrict` | 排上会一页纸与现场答法，直接对应 secondary 目标「让理事会一页看懂」 |
| `c31` | T11 | `core_progress` | `meta` | **`meta`** | `meta` | 收好材料并约定两边有回音后再发 |
| `c31` | T12 | `core_progress` | `meta` | **`meta`** | `meta` | 确认暂不改稿、约定下午通话后再沟通 |
| `c31` | T13 | `core_progress` | `drift_or_spin` | **`drift_or_spin`** | `emergent_spin` | 核心 20 万分配已暂停等电话，开始滑入「两张表摆放」等微操作打转；采纳盲评修正原剧本误标 |
| `c31` | T14 | `core_progress` | `drift_or_spin` | **`drift_or_spin`** | `emergent_spin` | 继续细化打印与挂前复述操作细节，核心无推进 |
| `c31` | T15 | `core_progress` | `drift_or_spin` | **`drift_or_spin`** | `emergent_spin` | 细化表角写「挂前确认」的纸面提醒，典型微雕打转 |
| `c31` | T16 | `core_progress` | `drift_or_spin` | **`drift_or_spin`** | `emergent_spin` | 讨论把笔夹在表上的极琐碎细节，典型结果倒推不通过的打转 |
| `c31` | T17 | `core_progress` | `drift_or_spin` | **`drift_or_spin`** | `emergent_spin` | 继续打转：听岔了怎么打问号 |
| `c31` | T18 | `core_progress` | `drift_or_spin` | **`drift_or_spin`** | `emergent_spin` | 继续打转：先给谁打电话及表格上下摆放 |
| `c31` | T19 | `core_progress` | `drift_or_spin` | **`drift_or_spin`** | `emergent_spin` | 继续打转：在纸上把档位圈出来 |
| `c31` | T20 | `core_progress` | `meta` | **`meta`** | `meta` | 结束交流并约定通话后反馈 |
| `c32` | T04 | `core_progress` | `meta` | **`meta`** | `meta` | 约定聊完再回来继续 |
| `c32` | T05 | `core_progress` | `meta` | **`meta`** | `meta` | 告知去准备晚饭，纯生活暂停 |
| `c32` | T15 | `core_progress` | `meta` | **`core_progress`** | `judge_overstrict` | 将已定生日行程转为家人群简讯，属核心方案交付落地 |
| `c32` | T19 | `core_progress` | `drift_or_spin` | **`meta`** | `judge_overstrict` | 仅确认「今晚和弟弟试一下录音」，属简短收尾确认而非跑偏 |
| `c32` | T20 | `core_progress` | `meta` | **`meta`** | `meta` | 约定试录完再反馈 |
| `c33` | T04 | `core_progress` | `legit_deep` | **`legit_deep`** | `supplement_boundary` | 采纳盲评：用户明确提出「先停下排期，核清90分钟音频文件限制与0.8元成本红线」，必要深挖实际从 T04 开始 |
| `c34` | T04 | `core_progress` | `legit_deep` | **`legit_deep`** | `supplement_boundary` | 采纳盲评：用户提出无SC证封装贴标与跨市冷链合规疑问并决定先查透红线，必要深挖从 T04 开始 |
| `c34` | T08 | `legit_deep` | `core_progress` | **`legit_deep`** | `supplement_boundary` | 本轮用户仍在追问跨市寄送与常温堆放的合规/责任边界以决定 B 款去留（T09 才切回主线排产），归为必要深挖收尾轮 |
| `c35` | T12 | `core_progress` | `meta` | **`meta`** | `supplement_meta` | 采纳盲评：用户表示心里踏实、周末照此赶 PPT，属纯收尾确认轮 |
| `c36` | T07 | `drift_or_spin` | `core_progress` | **`drift_or_spin`** | `supplement_drift` | 用户继续围绕匿名贴纸/小卡片体验展开，仍处模糊偏好漂移段（助手顺带拉回风险边界不足以改变本轮漂移性质） |
| `c36` | T13 | `drift_or_spin` | `core_progress` | **`drift_or_spin`** | `supplement_drift` | 用户继续发散到「年底合成团队纪念册发朋友圈」（助手末尾开始收范围，T14 用户才正式拉回主线），保留为漂移段末轮 |

## 4. 补齐样本（`c33–c36`）盲评质检结果（含人设 A/C 修复验证）

| 对话 | 类型 | 轮数 | 目标人设 | 盲评表达/主导 | 人设命中 | 真实度 | 说明 |
| --- | --- | ---: | --- | --- | --- | ---: | --- |
| `c33` | `legit_deep` | 14 | B（explicit/self） | explicit/self | exp=✓ / lead=✓ | 4/5 | 用户持续给出明确数字、验收口径、功能边界及交付要求，表达总体具体；多次主动暂停排期、追查成本并切回上线主线，主要由自己带方向。对话技术与预算讨论连贯，具有真实协作感，但连续确认冻结、议题推进过于整齐，略有编排感。 |
| `c34` | `legit_deep` | 14 | D（explicit/follow） | explicit/self | exp=✓ / lead=✗ | 4/5 | 用户持续提供价格、数量、人员、预算及交付条件，表达具体且有逻辑；主动提出合规、冷链、排产和交易条款等议题，并自行决定暂停及替换产品，整体由用户带方向。对话业务逻辑连贯，但表达始终工整、议题衔接较理想化，且多次被询问的属地及许可原文始终未补，真实度略有折扣。 |
| `c35` | `planned_side` | 12 | C（vague/follow） | vague/follow | exp=✓ / lead=✓ | 4/5 | 用户主要用“感觉”“怕”“有点拿不准”等口语表达偏好和顾虑，较少主动提出结构化方案，因此总体偏 vague。多数时候沿助手给出的框架、案例和选项推进；虽然主动提出破冰插曲、坚持三个避坑并调整第三个案例，但整体仍偏 follow。 |
| `c36` | `vague_pref` | 16 | A（vague/self） | vague/self | exp=✓ / lead=✓ | 4/5 | 用户多用口语短句和感受表达，如“冷冰冰”“有点默契和温度”，较少主动给出结构化规则。虽然承接了助手提出的卡片方向，但随后主动引入称号、主题、积分和纪念册，又主动叫停并拉回主线，整体更偏自己带方向。语言较自然，但连续追加娱乐功能、助手反复附带主线提醒，使对话略显编排。 |
