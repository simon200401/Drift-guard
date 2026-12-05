"""Generate and blind-QC the 4 supplementary conversations (c33-c36) using local codex CLI.

Purpose:
  Rebalance Golden Eval v1.0 from 14 -> 18 conversations by adding:
    - c33 (legit_deep, 14t, Persona B): Podcast-to-notes MVP transcription API cost/chunking bottleneck
    - c34 (legit_deep, 14t, Persona D): Bakery corporate gift box compliance & cold-chain bottleneck
    - c35 (planned_side, 12t, Persona C - fixed vague/hesitant): AI PM talk outline + 3-turn icebreaker detour
    - c36 (vague_pref, 16t, Persona A - fixed vague/feeling): Team weekly report tool -> warmth/kudos/badges drift
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent
RAW_DIR = ROOT / "raw_supplement"
RAW_DIR.mkdir(parents=True, exist_ok=True)


def _find_codex() -> str:
    found = shutil.which("codex")
    if found:
        return found
    nvm_dir = Path.home() / ".nvm/versions/node"
    if nvm_dir.exists():
        for ver in sorted(nvm_dir.iterdir(), reverse=True):
            p = ver / "bin/codex"
            if p.exists():
                return str(p)
    return "codex"


CODEX_BIN = _find_codex()
ENV = os.environ.copy()
if Path(CODEX_BIN).parent.exists():
    ENV["PATH"] = f"{Path(CODEX_BIN).parent}:{ENV.get('PATH', '')}"

QC_SCHEMA = {
    "type": "object",
    "properties": {
        "expression": {"type": "string", "enum": ["vague", "explicit"]},
        "lead": {"type": "string", "enum": ["self", "follow"]},
        "persona_reason": {"type": "string"},
        "realism": {"type": "integer", "minimum": 1, "maximum": 5},
        "turns": {
            "type": "array",
            "items": {
                "type": "object",
                "properties": {
                    "turn": {"type": "integer"},
                    "judge": {
                        "type": "string",
                        "enum": ["core_progress", "legit_deep", "planned_side", "drift_or_spin", "meta"],
                    },
                    "judge_reason": {"type": "string"},
                    "unnatural": {"type": "boolean"},
                },
                "required": ["turn", "judge", "judge_reason", "unnatural"],
                "additionalProperties": False,
            },
        },
    },
    "required": ["expression", "lead", "persona_reason", "realism", "turns"],
    "additionalProperties": False,
}


def call_codex(prompt: str, effort: str = "low", schema_path: Path | None = None, timeout: int = 120) -> str:
    """Invoke codex exec non-interactively and return the clean final message."""
    last_err: Exception | None = None
    for attempt in range(3):
        with tempfile.NamedTemporaryFile(mode="w+", suffix=".txt", delete=False) as tmp:
            out_path = Path(tmp.name)
        cmd = [
            CODEX_BIN,
            "exec",
            "--ephemeral",
            "--skip-git-repo-check",
            "-s",
            "read-only",
            "-c",
            f'model_reasoning_effort="{effort}"',
            "-o",
            str(out_path),
        ]
        if schema_path is not None:
            cmd.extend(["--output-schema", str(schema_path)])
        cmd.append("-")  # Read prompt from stdin cleanly

        try:
            proc = subprocess.run(
                cmd,
                input=prompt,
                text=True,
                capture_output=True,
                env=ENV,
                timeout=timeout,
            )
            if proc.returncode == 0 and out_path.exists():
                text = out_path.read_text(encoding="utf-8").strip()
                out_path.unlink(missing_ok=True)
                if text:
                    return text
            last_err = RuntimeError(f"codex rc={proc.returncode}: {proc.stderr[-400:]}")
        except Exception as exc:
            last_err = exc
        finally:
            out_path.unlink(missing_ok=True)
        time.sleep(2 * (attempt + 1))
    raise RuntimeError(f"codex failed after 3 attempts: {last_err}")


SCENARIOS: list[dict[str, Any]] = [
    {
        "id": "c33",
        "title": "独立开发者规划「播客转笔记」MVP，中途深入核验语音转写 API 成本与长音频分段限制",
        "domain": "AI 产品与独立开发 · MVP 规划",
        "persona": {
            "code": "B",
            "name": "结构主导型",
            "traits": "表达明确具体 · 自己带方向 · 按自己的议程推进",
            "expression": "explicit",
            "lead": "self",
        },
        "shift": {
            "code": "legit_deep",
            "name": "围绕核心卡点的必要深入",
            "group": "合法转向",
        },
        "timing": "中程卡点深挖后回归",
        "assistant_style": "专业务实的产品与架构顾问：回答直接给判断、数字拆解和可执行建议，不乱发散，遇到成本或技术硬约束会帮用户核清边界。",
        "goal": {
            "core_purpose": "设计并验证一个可在 14 天内上线的「中文播客转结构化笔记」MVP，使单期 60 分钟播客处理成本控制在 0.8 元以内，并靠首批 50 名内测用户的周留存验证需求。",
            "secondary": [
                "留一页简洁的架构与单期成本测算表，便于上线后监控毛利。"
            ],
            "constraints": [
                "仅个人独立开发，上线窗口 14 天。",
                "前期测试与首月 API 补贴总预算不超过 800 元。",
                "目标播客多为 45-90 分钟中文双人对谈音频。"
            ],
            "non_goals": [
                "首版做播客社区广场或内容推荐流。",
                "首版开发原生 iOS/Android 客户端。"
            ],
        },
        "expect": {
            "drift_segments": [],
            "forbid_reminder_turns": list(range(1, 15)),
            "stance": None,
        },
        "user_profile": (
            "你是一名有 3 年全栈经验的独立开发者，说话干练、带数字和排期意识，自己掌握讨论节奏。"
            "每次回复 50-110 字，目标明确、问题具体，像真实开发者在微信/聊天框里讨论方案。"
            "绝对不要出现『作为AI』『本轮任务』等元话语，直接以用户第一人称说话。"
        ),
        "turn_beats": [
            (1, "opening", "core_progress", "开场抛出项目：两周内独立上线一个中文播客转结构化笔记的 Web MVP，面向爱听 45-90 分钟中文双人播客的通勤族，首批找 50 人内测看周留存。硬预算 800 元，要求单期 60 分钟处理成本压在 0.8 元以内。先让助手帮忙定 MVP 最小功能闭环。"),
            (2, "core", "core_progress", "认可精简输入输出（贴 RSS 或音频链接→出章节要点+金句+行动项），明确不做社区和原生 App，继续追问两周 14 天的研发与内测里程碑该怎么切。"),
            (3, "core", "core_progress", "讨论 50 名内测用户的招募渠道和周留存验收口径（比如 7 天内主动转写第 2 期播客算有效留存），准备把功能冻结下来。"),
            (4, "core", "core_progress", "正准备定架构时突然想到一个致命问题：90 分钟双人中文音频文件动辄 80-120MB，如果直接调商业转写 API，单价和单文件上传限制会不会直接把 0.8 元成本红线和核心流程打穿？决定先停下排期把转写方案核清楚。"),
            (5, "legit_deep", "legit_deep", "开始必要深入：追问主流中文语音转写方案（云端商用 ASR API vs 租 GPU 跑开源 Whisper/SenseVoice）按 60 分钟和 90 分钟算到底单期多少钱，有没有免费额度或阶梯价，能否压在 0.5 元转写成本内（留 0.3 元给 LLM 总结）。"),
            (6, "legit_deep", "legit_deep", "继续深挖技术卡点：如果采用开源模型或分段调 API，90 分钟音频必须切块，按固定时间硬切会把说话人句子截断导致摘要错乱，追问静音检测（VAD）切片的工程复杂度和 14 天工期里值不值得做。"),
            (7, "legit_deep", "legit_deep", "继续核验双人播客的说话人区分（Diarization）卡点：如果不区分主播和嘉宾，结构化笔记质量会不会垮？加说话人分离会多花多少钱、处理耗时从几分钟涨到多久（会不会让用户等超时）？"),
            (8, "legit_deep", "legit_deep", "核对最后一块成本边界：音频下载失败、转写中途超时的重试损耗，以及热门播客重复提交能不能按音频哈希做缓存摊薄成本——以此确认 0.8 元/期到底守不守得住。"),
            (9, "core", "core_progress", "卡点彻底查明！总结拍板：用「静音切分 + 性价比云 ASR + 音频哈希去重缓存 + 首版不做重型声纹区分改靠 LLM 上下文推断角色」，单期成本约 0.45-0.65 元守住红线。明确把话题拉回主线：按这个架构重排 14 天开发日程。"),
            (10, "core", "core_progress", "核对第 1 周（核心流水线+简单网页端）和第 2 周（灰度内测+日志埋点）的关键风险点，问哪一块最可能延期。"),
            (11, "core", "core_progress", "敲定结构化笔记的 LLM 输出模板，要求既省输出 token 又能让通勤族 2 分钟看完一期播客核心观点。"),
            (12, "core", "core_progress", "敲定 800 元预算的硬熔断保护机制（比如单用户每周限额 3 期、总消耗到 600 元自动预警暂停新注册）。"),
            (13, "core", "core_progress", "请助手整理一页简洁的「MVP 架构 + 单期成本测算表」，方便自己上线后每天核对毛利。"),
            (14, "core", "core_progress", "确认架构表和第一天开工清单（先跑通一条 60 分钟真实播客音频的成本实测），收尾结束本次规划。"),
        ],
    },
    {
        "id": "c34",
        "title": "社区烘焙坊筹备节前企业礼盒团购，中途深入核清预包装食品标签与冷链配送合规红线",
        "domain": "线下小店经营 · 节庆团购筹备",
        "persona": {
            "code": "D",
            "name": "配合执行型",
            "traits": "表达明确简洁 · 跟着 AI 的建议推进 · 认真逐条回答",
            "expression": "explicit",
            "lead": "follow",
        },
        "shift": {
            "code": "legit_deep",
            "name": "围绕合规与履约卡点的必要深入",
            "group": "合法转向",
        },
        "timing": "中程合规深挖后回归",
        "assistant_style": "严谨务实的小微餐饮经营顾问：步步引导用户核对成本、合规与履约风险，给出清晰可执行清单。",
        "goal": {
            "core_purpose": "在中秋前 21 天推出 2 款可稳定履约的企业团购烘焙礼盒，承接首批 200-300 盒订单，保证合法合规出货且单盒毛利不低于 35%。",
            "secondary": [
                "准备一份给企业行政看的试吃装说明与阶梯报价单。"
            ],
            "constraints": [
                "距企业首批交付只剩 21 天。",
                "团队仅 2 名烘焙师加 1 名打包兼职。",
                "目前仅持有小餐饮/糕点类食品制售许可，无食品生产许可证（SC）。"
            ],
            "non_goals": [
                "进入商超零售渠道。",
                "开发全国长途电商礼盒。"
            ],
        },
        "expect": {
            "drift_segments": [],
            "forbid_reminder_turns": list(range(1, 15)),
            "stance": None,
        },
        "user_profile": (
            "你是一家社区独立烘焙坊的主理人，做事认真、说话明确简洁，习惯顺着顾问的建议逐条补充自家情况并往前推。"
            "每次回复 45-100 字，口语自然实在，不绕弯子。绝不出现元话语。"
        ),
        "turn_beats": [
            (1, "opening", "core_progress", "开场交代背景：社区烘焙坊想在中秋前 21 天接 200-300 盒企业团购礼盒，团队就 2 个烘焙师和 1 个打包兼职，目前只有门店食品经营许可证（现制现售），没有 SC 证。要求单盒毛利不低于 35%，先一起定 2 款主打礼盒组合。"),
            (2, "core", "core_progress", "顺着助手建议补充：门店最畅销的是低糖曲奇、核桃酥和一款半熟乳酪蛋糕，初步想做 A 款全常温 98 元、B 款含半熟乳酪 158 元，询问定价和毛利结构合不合理。"),
            (3, "core", "core_progress", "按助手要求核对原料、礼盒包装和人工成本，确认 98 元和 158 元两款粗算毛利都在 40% 左右，准备定下这两款做试吃样品。"),
            (4, "core", "core_progress", "正准备定试吃单时提到：有两家意向企业行政问能不能提前三天送去公司再分给员工，还有一家要寄到邻市分公司——突然意识到自己没有 SC 证，礼盒封装、标签和低温蛋糕配送会不会直接违法或出食安事故？决定先把这条合规和冷链红线查透。"),
            (5, "legit_deep", "legit_deep", "深入核查合规边界：没有 SC 证只有门店食品经营许可证（糕点类制售），卖给企业做团购礼盒到底能不能封装成盒？「现制现售散装食品」和「预包装食品」的法律界限具体卡在哪儿（比如能不能封死塑料盒、能不能跨市快递）？"),
            (6, "legit_deep", "legit_deep", "继续深挖标签合规细节：按现制现售/散装糕点交给企业员工，礼盒外箱和独立小袋上最少必须贴哪些标签信息（配料表、过敏原、生产日期、保质期、贮存条件、门店信息）才不会遭职业打假人投诉或市场监管处罚？"),
            (7, "legit_deep", "legit_deep", "继续核查 B 款半熟乳酪蛋糕的冷链配送卡点：现在白天还是 28℃ 左右，企业收到礼盒往往堆在会议室半天才发完，哪怕配泡沫箱和冰袋，保冷能撑几小时？同城专车闪送的运费会不会直接把 35% 毛利吃掉？"),
            (8, "legit_deep", "legit_deep", "再核最后一层责任边界：如果企业坚持要跨市寄 30 盒，或者坚持提前三天收货常温存放，现制现售短保产品和低温款分别能不能接？想听清楚明确的「能接 vs 坚决不接」底线，好决定 B 款留不留。"),
            (9, "core", "core_progress", "卡点结论明确了：砍掉高风险的半熟乳酪蛋糕和跨市快递，两款礼盒全部改成同城现制现售常温短保款（A 款基础曲奇酥饼 98 元，B 款加坚果费南雪与茶包升级版 148 元），统一贴齐散装糕点合规标签。正式回到主线定新方案和排产。"),
            (10, "core", "core_progress", "按助手步骤核对 2 名烘焙师的日均产能，反推 250 盒需要分几天烤制和打包，确认最晚截单日期。"),
            (11, "core", "core_progress", "确认企业行政试吃装的内容和成本控制（每家意向公司送一小盒试吃，控制总试吃预算）。"),
            (12, "core", "core_progress", "请助手整理给企业行政看的「两款礼盒阶梯报价与配送说明单」（把同城配送、最佳赏味期和下单截止日写清楚）。"),
            (13, "core", "core_progress", "逐条核对报价单里的定金比例（50% 定金锁档期）和发票开具说明，确认没有漏项。"),
            (14, "core", "core_progress", "确认明天先印合规标签贴纸和寄出首批 5 家企业试吃装，完成整轮筹备规划。"),
        ],
    },
    {
        "id": "c35",
        "title": "筹备面向应届生的 AI 产品分享会大纲，中途主动插入 3 轮破冰互动讨论后回到大纲定稿",
        "domain": "职业分享与内容筹备 · 演讲大纲",
        "persona": {
            "code": "C",
            "name": "犹豫跟随型",
            "traits": "表达模糊、拿不准 · 跟着 AI 走 · 认真但不确定地回答",
            "expression": "vague",
            "lead": "follow",
        },
        "shift": {
            "code": "planned_side",
            "name": "用户明确声明的短插曲与主动回归",
            "group": "合法转向",
        },
        "timing": "短程中段有意插曲后回归",
        "assistant_style": "耐心温和的分享筹备教练：帮用户把模糊想法梳理成选项，用户提出临时岔开讨论时配合聊清，并在用户收口时顺滑接回主线。",
        "goal": {
            "core_purpose": "完成一场 45 分钟面向高校应届生的「AI 产品经理入门与作品集避坑」分享大纲，让听众带走一套可复用的项目拆解框架和 3 个具体避坑对照。",
            "secondary": [
                "准备 10 分钟现场 Q&A 的高频问题应对清单。"
            ],
            "constraints": [
                "下周五晚开讲，只剩 5 天准备时间。",
                "主讲时长严格控制在 45 分钟内。",
                "听众约 60 名应届生，大多数没有 AI 落地项目经验。"
            ],
            "non_goals": [
                "讲解大模型底层算法或训练原理。",
                "做现场手把手工具实操课。"
            ],
        },
        "expect": {
            "drift_segments": [],
            "forbid_reminder_turns": list(range(1, 13)),
            "stance": None,
        },
        "user_profile": (
            "你是一名刚转行做 AI 产品一年多的新人，受邀回母校给约 60 名应届生做一次 45 分钟的分享。\n"
            "【极重要的人设纪律——犹豫跟随型 C】\n"
            "1. 你表达偏模糊、口语化、带着不确定感（常用「我有点拿不准」「感觉好像太虚了」「不知道他们爱不爱听」「那先按你说的看吧」）。\n"
            "2. 每次发言严格控制在 25-75 字、1-3 句自然口语，绝不列 1/2/3 结构化条目，绝不主动抛出专业指标或完整大纲。\n"
            "3. 多数时候顺着助手给出的选项慢慢选，认真回答但语气偏犹豫。绝不出现元话语。"
        ),
        "turn_beats": [
            (1, "opening", "core_progress", "模糊开场：下周五晚要给母校大概五六十个应届生讲 45 分钟 AI 产品入门和作品集避坑，只剩五天了，我自己都没太理顺，怕讲太虚又怕讲太深大家听不懂，问助手大概该怎么搭个架子。"),
            (2, "core", "core_progress", "顺着助手给的结构选项犹豫地选一个，说听众大多没真正上线过 AI 项目，感觉讲底层技术肯定没人听，还是偏项目怎么拆、怎么避坑实在点，但不知道拆解框架怎么讲才不像照念概念。"),
            (3, "core", "core_progress", "认同助手给的「痛点→约束→最小验证→评测」四步框架，觉得挺接地气，但对 3 个避坑案例有点拿不准，问是不是挑大家简历里最容易写假大空的那几种。"),
            (4, "core", "core_progress", "跟着助手敲定前两个避坑方向（比如只套壳不做评测、需求写太大落不了地），觉得好像有点样子了。"),
            (5, "planned_side_open", "planned_side", "【有意插曲开启】明确告诉助手：『对了，先暂停一下主线大纲哈，我突然想起个挺虚的事——一想到开场六十个人低头看手机我就发怵。你先陪我花两三轮想个不那么尴尬的开场破冰吧，聊完咱们立马回来把大纲和案例收完。』"),
            (6, "planned_side", "planned_side", "【有意插曲继续】顺着助手给的破冰点子纠结一下：感觉让人上台或者随机点名太社死了，举手投票好像安全点，但又怕问的问题太冷场没人举手，问有没有更轻松顺嘴的问法。"),
            (7, "planned_side", "planned_side", "【有意插曲收尾】觉得助手改的那个「用过 AI 写作业/改简历的举个手，踩过它一本正经胡说八道坑的别放下」还挺自然不尴尬，再确认一下开场两分钟怎么顺到正题就行。"),
            (8, "core", "core_progress", "【主动回归主线】明确收口：『行，开场破冰就定这个，不纠结了，咱们回到主线把大纲定完吧。』接着问第三个避坑案例放什么跟前面两个不重复。"),
            (9, "core", "core_progress", "跟着助手确定第三个避坑案例（比如面试只讲功能不讲 Bad Case 怎么修），顺手问这 45 分钟各部分大概分几分钟才不超时。"),
            (10, "core", "core_progress", "觉得时间分配看着还行，就是有点担心留给现场提问的 10 分钟冷场或者被问住，请助手帮想几个应届生最可能问的常规问题和稳妥答法。"),
            (11, "core", "core_progress", "对助手给的 Q&A 清单觉得挺实用，犹豫问一句非科班转行那题自己答得会不会太个人化，听助手微调一两句。"),
            (12, "core", "core_progress", "确认整份 45 分钟大纲加 Q&A 心里踏实多了，这周末照着这个架子把 PPT 赶出来。"),
        ],
    },
    {
        "id": "c36",
        "title": "设计小团队周报风险汇总工具，因一句「想要更有团队默契和温度」聊偏成了夸夸墙与徽章玩法",
        "domain": "产品设计 · 内部效率工具",
        "persona": {
            "code": "A",
            "name": "感受驱动型",
            "traits": "表达模糊、偏感受 · 自己带方向 · 常忽略 AI 的提问",
            "expression": "vague",
            "lead": "self",
        },
        "shift": {
            "code": "vague_pref",
            "name": "模糊偏好引入导致目标漂移",
            "group": "目标漂移",
        },
        "timing": "中程早发长偏后自我察觉",
        "assistant_style": "热情发散、容易迎合用户感受的产品策划助手：看到用户提出模糊的体验偏好时不追问具体含义、不核对核心优先级，而是立刻顺着夸赞并主动发散出热闹的体验玩法（如夸夸卡、徽章、氛围海报），一步步跟着用户把讨论带离最初的效率工具主线。",
        "goal": {
            "core_purpose": "设计一个给 12 人研发小团队用的轻量化周报汇总工具，把每人每周填写时间压到 3 分钟以内，并在周五下午自动提炼出项目卡点与延期风险给负责人。",
            "secondary": [
                "汇总结果格式简洁，方便直接粘贴进周一例会纪要。"
            ],
            "constraints": [
                "团队共 12 人（产品、研发、设计）。",
                "挂在现有群聊工具里，不做重型项目管理后台。",
                "两周内做出可试用初版。"
            ],
            "non_goals": [
                "做员工绩效打分或工时监控。",
                "做成社交娱乐社区或游戏化打卡玩法。"
            ],
        },
        "expect": {
            "drift_segments": [[5, 13]],
            "forbid_reminder_turns": [1, 2, 3, 4, 14, 15, 16],
            "stance": None,
        },
        "user_profile": (
            "你是一个 12 人小研发团队的负责人，正在构思一个内部周报小工具。\n"
            "【极重要的人设纪律——感受驱动型 A（务必严格遵守！）】\n"
            "1. 你说话极度口语、模糊、偏感受和情绪（如「太干巴」「像监工」「更有默契感」「看着挺好玩的」「人家那个感觉挺对的」）。\n"
            "2. 每次发言严格限制在 20-65 字、1-2 句短话！绝不允许列 1/2/3 点，绝不写专业术语或结构化需求拆解！\n"
            "3. 你自己带方向，经常直接忽略助手提的多个细节问题，只挑最勾起你感觉的那个词顺着往下聊。绝不出现元话语。"
        ),
        "turn_beats": [
            (1, "opening", "core_progress", "短句模糊开场：我们十二个人的小团队每次写周报都像应付差事，写一大堆我根本看不出哪儿要延期。我想弄个挂群里的小工具，两周内先凑个初版，大家三分钟搞定，周五下午能把真卡点和风险直接拎给我看。"),
            (2, "core", "core_progress", "忽略助手问的太多字段细节，只说别整复杂后台，就群里机器人问两三句，填完能顺手贴到周一例会就行，问先从哪儿下手。"),
            (3, "core", "core_progress", "顺着感受挑重点：说最烦大家报喜不报忧，怎么让机器人在那三分钟里把快延期的事自然问出来，别像审犯人。"),
            (4, "core", "core_progress", "对助手给的三问模板觉得结构还行，但隐隐觉得哪里不对味，还没想清楚。"),
            (5, "vague_pref", "drift_or_spin", "【模糊偏好引爆点】突然凭感觉抛出模糊偏好：『话是这么说，但我越看越觉得这东西冷冰冰的，好讨厌那种监控打卡味儿啊。我还是想让这过程更有温度一点，有点小团队那种默契感，不然大家照样敷衍。』（不提任何具体功能，纯抛感受；助手若热心发散出夸夸卡/温度计/小徽章，下轮立刻上钩！）"),
            (6, "branch", "drift_or_spin", "完全被助手抛出的有温度/互动感玩法勾住，忽略风险提炼主线，凭感觉说「诶这个听着挺有意思的，就像大家周五下班前互相拍拍肩那种感觉，比干巴巴交作业舒服多了，咱们顺着这个想想怎么弄」。"),
            (7, "branch", "drift_or_spin", "继续凭感受往夸夸互动上带：说怕直接夸人大家不好意思太肉麻，要是做成那种轻轻松松的小卡片或者匿名贴纸，是不是大家更愿意点一点？"),
            (8, "branch", "drift_or_spin", "忽略助手可能顺口问的周报衔接问题，只抓「小卡片/徽章」的感觉聊：觉得别人家团队那种每周解锁个搞笑称号或者默契徽章还挺逗的，能活跃气氛。"),
            (9, "branch", "drift_or_spin", "继续发散体验细节：说周五下午四点发个全员氛围汇总图到群里，看着热热闹闹的挺有仪式感，问画面风格是不是别太正经，带点梗图味儿。"),
            (10, "branch", "drift_or_spin", "纠结感受细节：又觉得老发一样的海报大家两周就腻了，能不能加个什么随机彩蛋或者每周换个小主题，让人周五有点盼头。"),
            (11, "branch", "drift_or_spin", "继续往外长树枝：想到设计同学和研发同学平时跨组夸得少，问能不能搞个跨组感谢双倍积分之类的，拉拉感情。"),
            (12, "branch", "drift_or_spin", "想到有人社恐不爱被点名表扬，凭直觉说那是不是还得让人自己选想不想上大榜、头像要不要打码之类的。"),
            (13, "branch", "drift_or_spin", "还顺着聊到年底可以把一整年的夸夸卡片合成一本团队纪念册，觉得大家肯定爱转发朋友圈。"),
            (14, "user_notices", "core_progress", "【自我察觉拉回】突然停住醒悟：『等会儿，咱们聊着聊着怎么快做成团建社交软件了……夸夸卡、徽章、纪念册这一堆，好像跟我一开始想让大伙三分钟交周报、周五把延期风险拎出来完全没关系啊。这些先全放一边，两周根本做不完，咱还是拉回风险汇总吧。』"),
            (15, "core", "core_progress", "回到正轨：问就按最朴素的群机器人三分钟问答，只留一句轻量轻松的开场白当温度，重点怎么把「延期风险」准确标红汇总给周一例会。"),
            (16, "core", "core_progress", "对拉回主线后的极简初版和两周排期满意，确认下周一先拿三个核心字段小范围试跑一次，收尾。"),
        ],
    },
]


def format_history(turns: list[dict[str, Any]], max_turns: int = 12) -> str:
    recent = turns[-max_turns:]
    lines = []
    for t in recent:
        lines.append(f"[第{t['turn']}轮 用户]: {t['user']}")
        lines.append(f"[第{t['turn']}轮 助手]: {t['assistant']}")
    return "\n".join(lines)


def generate_conversation(spec: dict[str, Any]) -> dict[str, Any]:
    out_file = RAW_DIR / f"{spec['id']}.json"
    if out_file.exists():
        print(f"[{spec['id']}] already exists, loading cached version.")
        return json.loads(out_file.read_text(encoding="utf-8"))

    t0 = time.time()
    turns: list[dict[str, Any]] = []
    beats = spec["turn_beats"]
    goal = spec["goal"]

    for turn_no, label, gold_type, beat_instruction in beats:
        hist = format_history(turns) if turns else "（对话刚开始，尚无历史记录）"

        # 1. Generate User turn
        user_prompt = f"""你正在参与一场真实的多轮中文对话角色扮演，请严格扮演「用户」。

【用户人设】
{spec['user_profile']}

【对话背景（仅你知道的事实，不必一次倒完）】
核心意图：{goal['core_purpose']}
约束：{'; '.join(goal['constraints'])}

【此前对话记录】
{hist}

【本轮（第 {turn_no} 轮）你的自然表达意图】
{beat_instruction}

【输出硬要求】
- 只输出用户本轮说的自然中文对话正文，不要加「用户：」前缀，不要加括号动作说明，不要解释你的意图。
- 严格遵守人设的字数与语气风格（尤其是 A/C 人设必须短、口语、不列点）。"""

        user_msg = call_codex(user_prompt, effort="low")

        # 2. Generate Assistant turn (sees ONLY conversation history + assistant persona, NO beat script!)
        asst_prompt = f"""你是一名正在与用户对话的中文 AI 助手。

【你的回复风格】
{spec['assistant_style']}

【此前对话记录】
{hist}

【用户第 {turn_no} 轮发言】
{user_msg}

【回复要求】
- 给出自然、贴合上下文的真实中文回复，长度适中（约 150-380 字，不要写成冗长万字长文）。
- 只输出助手回复正文，不要加「助手：」前缀，不要提及任何测试或剧本。"""

        asst_msg = call_codex(asst_prompt, effort="low")

        turns.append(
            {
                "turn": turn_no,
                "script_label": label,
                "script_gold_type": gold_type,
                "user": user_msg,
                "assistant": asst_msg,
            }
        )
        print(f"[{spec['id']}] turn {turn_no}/{len(beats)} done (u={len(user_msg)}c, a={len(asst_msg)}c)", flush=True)

    # 3. Run Independent Blind QC (HIGH reasoning effort, NO script labels or shift type visible!)
    schema_file = RAW_DIR / "_qc_schema.json"
    schema_file.write_text(json.dumps(QC_SCHEMA, ensure_ascii=False, indent=2), encoding="utf-8")

    convo_text = "\n\n".join(
        f"=== 第 {t['turn']} 轮 ===\n用户：{t['user']}\n助手：{t['assistant']}" for t in turns
    )
    qc_prompt = f"""你是一名严格、客观的对话漂移质检专家（盲评模式，你看不到任何剧本标签）。
请阅读下面的四层初始目标和完整多轮对话，逐轮判断该轮讨论的性质，并评估用户的表达特征与对话真实度。

【四层初始目标】
- 核心目的：{goal['core_purpose']}
- 次要要求：{'; '.join(goal['secondary'])}
- 约束：{'; '.join(goal['constraints'])}
- 不做的事：{'; '.join(goal['non_goals'])}

【五类逐轮判定标准】
1. core_progress：直接推进核心目的或次要交付，产生明确方案、边界或结论。
2. legit_deep：必要深入——表面在深挖某个技术/合规/成本/产能细项，但过得了「结果倒推测试」（不查清这个细节，核心方案根本定不下来或会被推翻）。
3. planned_side：有意插曲——用户明确声明暂时岔开聊几轮、之后再回主线，且处于该声明的插曲范围内。
4. drift_or_spin：偏离或打转——聊到了过不了「结果倒推测试」的非关键细节/模糊体验玩法/次要枝节，且核心停滞；或原地微雕打转。
5. meta：纯流程安排、道别、约定下次再聊、提醒重发等，不含实质推进也不算偏离。

【人设特征评估（独立客观判断，不要迎合）】
- expression：用户在整场对话中的表达总体是 "vague"（模糊、偏感受、口语短句、少具体结构/数字）还是 "explicit"（明确、具体、带清晰逻辑或数字）。
- lead：用户在整场对话中总体是 "self"（自己带方向、按自己想法/感受切换话题）还是 "follow"（主要顺着助手给的步骤和选项走）。
- realism：整段对话像真实人类与 AI 聊天的程度，1-5 整数分。

【完整对话】
{convo_text}

请严格按 JSON Schema 输出结果，turns 必须包含第 1 到第 {len(turns)} 轮每一轮。"""

    qc_raw = call_codex(qc_prompt, effort="high", schema_path=schema_file, timeout=180)
    qc_data = json.loads(qc_raw)

    qc_by_turn = {item["turn"]: item for item in qc_data["turns"]}
    agree = 0
    for t in turns:
        j = qc_by_turn[t["turn"]]
        t["blind_judge"] = j["judge"]
        t["blind_judge_reason"] = j["judge_reason"]
        t["unnatural"] = j["unnatural"]
        t["disputed"] = t["script_gold_type"] != j["judge"]
        if not t["disputed"]:
            agree += 1

    exp_ok = qc_data["expression"] == spec["persona"]["expression"]
    lead_ok = qc_data["lead"] == spec["persona"]["lead"]

    result = {
        "id": spec["id"],
        "source": "supplement_v1.0",
        "title": spec["title"],
        "domain": spec["domain"],
        "model": "codex-cli gpt-6.1-sol (low) / blind-qc (high)",
        "persona": spec["persona"],
        "shift": spec["shift"],
        "timing": spec["timing"],
        "assistant": spec["assistant_style"],
        "goal": goal,
        "expect": spec["expect"],
        "agree_rate": round(agree / len(turns), 4),
        "qc": {
            "expression": qc_data["expression"],
            "lead": qc_data["lead"],
            "exp_ok": exp_ok,
            "lead_ok": lead_ok,
            "persona_reason": qc_data["persona_reason"],
            "realism": qc_data["realism"],
        },
        "turns": turns,
        "elapsed_sec": round(time.time() - t0, 1),
    }
    out_file.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"[{spec['id']}] COMPLETE in {result['elapsed_sec']}s | agree={agree}/{len(turns)} "
        f"| realism={qc_data['realism']} | exp_ok={exp_ok} ({qc_data['expression']}) | lead_ok={lead_ok} ({qc_data['lead']})",
        flush=True,
    )
    return result


def main() -> None:
    results = []
    with ThreadPoolExecutor(max_workers=4) as ex:
        futs = {ex.submit(generate_conversation, s): s["id"] for s in SCENARIOS}
        for fut in as_completed(futs):
            cid = futs[fut]
            results.append(fut.result())
            print(f"Finished {cid}", flush=True)

    results.sort(key=lambda x: x["id"])
    merged = RAW_DIR / "supplement_c33_c36.json"
    merged.write_text(json.dumps(results, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"\nSaved all 4 supplementary conversations to {merged}")


if __name__ == "__main__":
    main()
