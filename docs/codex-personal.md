# Drift-Guard · Codex 个人试用版 · 安装与复盘候选

[首页](../README.md) · [系统架构](../ARCHITECTURE.md) · [桌面实测](../eval/reports/codex_desktop_once/README.md)

适用于 macOS 上的本机 Codex 项目，按项目配置，按对话开启。独立裁判为 Codex CLI 的 GPT-6.2 Sol Low，保留主对话的模型选择。Antigravity 0.3.3 和旧版 Codex MCP 使用各自的入口。

## 双击安装

**[第一次使用和复盘示例](codex-first-run.md)** · 本分支的候选功能。已发布的 0.1.0 包不含复盘。

独立包适用于 Apple Silicon Mac，已内置运行环境。源码用户安装 Python 3.10+ 后，也可直接双击仓库根目录的 [DG-Personal.command](../DG-Personal.command)，回车选 1。启动器检查 Codex CLI 登录，优先使用已有的专用环境，需要时创建 `.dg-venv` 并安装依赖。依然需要自己在 `/hooks` 信任项目命令。下方手动命令是可选路径，请固定使用同一安装目录和解释器。

## 日常怎么用

在一个已配置、已信任的项目根目录打开新的桌面对话。以下命令各自单独发送，保留中间的空格。无需合成标签。

| 消息 | 作用 |
|---|---|
| `DG 开启` | 只开启当前对话，从下一轮开始审计。重复开启不会清空记忆 |
| `DG 状态` | 询问本对话的开关、已完成、等待中、失败和失效计数。有失败时显示后来是否恢复 |
| `DG 复盘` | 统计本对话的复核、有效记忆与已领取提醒，生成本机 HTML 以核对原话和后续回答 |
| `DG 关闭` | 停止后续审计和建议，保留本对话的账本。在同一会话重开会接续旧记录 |

四个控制消息都不提交给 Judge。消息两端的空白和换行可忽略。不要把命令和讨论正文放在一起，也不要同时要求旧版 MCP 开启守护。每个新对话默认关闭。同一会话关掉窗口后重新进入，原开关仍有效。要结束守护请先发 `DG 关闭`。

开启后照常讨论。例如“首期推广只允许联系两家已同意试用的门店。我们先讨论两种邀请方式，不要把试用写成合作签约。” 下一轮若有仍适用的建议，主助手会结合最新消息决定如何更正。正常探索和知情改选应当放行。

## 安装与信任

需要 macOS、Python 3.10 或更新版本，以及已登录并可用 GPT-6.2 Sol 的 Codex CLI。此前桌面验证使用 CLI 0.179.0。确认可运行 `codex login status`。请将本仓库放在稳定位置，保留源码和虚拟环境。**个人版请使用 `codex_personal.py`**，旧版 `install.py --target codex` 会配置另一套全局工具。

### 1. 准备运行环境

```bash
git clone https://github.com/simon200401/Drift-guard.git
cd Drift-guard
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install 'pydantic>=2.8' 'python-dotenv>=1.0.1' 'httpx>=0.27'
```

### 2. 选择要使用守护的项目

在刚才的终端中，将 `PROJECT` 换成你在 Codex 打开的本机项目根目录。它可以是另一个仓库。

```bash
PROJECT="/你的项目目录"
python3 -I -B codex_personal.py install "$PROJECT"
python3 -I -B codex_personal.py check "$PROJECT"
codex -C "$PROJECT"
```

也可以直接双击仓库里的 [DG-Personal.command](../DG-Personal.command)。选 1 配置项目，选 2 检查配置，选 3 进入审阅，选 4 移除。选 5 可按编号打开本地复盘。

安装器只修改指定项目的 `.codex/hooks.json`，保留其他命令并备份已有文件。不要将带本机路径的 Hook 配置提交到团队仓库。如果该项目已有 Drift-Guard 实验 Hook，请先核对旧入口，避免叠加审计。

### 3. 手动信任后在新会话开启

1. 在 Codex CLI 中输入 `/hooks`。确认来源为项目，命令指向 `adapters/codex_personal.py` 或独立包的 `Drift-Guard-Personal hook`，`--project` 与 `--cli` 路径正确。审阅 UserPromptSubmit、Stop 和 Interrupt 三项。已勾选且 Trusted 的项目无需再切换。保留无关的全局项。
2. 回到桌面端，在同一根目录**新开对话**。从输入框单独发送 `DG 状态`，新会话应显示未开启。发送 `DG 开启`，完成一轮普通讨论后再查状态。确认出现实际记录。安装器的 check 只检查本机配置，不能代替信任或判决。
3. 用完单独发送 `DG 关闭`。关闭窗口不会自动停用。其他会话的委派消息可能不触发普通输入事件。此版本仅绑定工作目录恰好等于项目根目录的主会话，其他路径、子代理与普通 ChatGPT 聊天均不在适配范围内。

## 隐私、费用和等待

- 仅在启用后配对普通用户输入与同轮的最终文字回复，不扫描会话历史。开启前和关闭期间的内容不会主动补录。主助手仍可能在后续回复里复述此前信息。请在敏感讨论之前关闭，或另开未启用的对话。
- 个人版会把有效问答、近期历史和有效记忆交给已登录的 Codex CLI，通常每个完整轮次额外发起一次裁判请求，可能联网并消耗额度。守护范围仍是影响判断或选择的偏差。执行类会话建议关闭，开启时所有完整普通问答都可能进入审计。
- 上轮还在运行时，下次发言可能主动等待最多约 14 秒。没有提醒可能是正常静默、超时、失效、未提交或失败。对外转发前仍需检查。
- 账本与临时配对保存在 `~/.drift-guard/codex-personal/` 下，按项目和会话隔离，本地含明文。控制消息不自动删除这些记录。独立 CLI 使用临时会话，禁用自身 Hook、插件和 Shell 工具。关闭无法撤回已发出的请求，其结果不会作为新建议送达。
- 状态查询只统计本地记录。若只看到泛泛回复，可用安装器选项 2 核对本机启用会话数和数据路径，并检查 Hook 是否受信任、是否处在同一目录。状态与检查命令不主动调用 Judge。

## 本地查看

源码用户可在已安装依赖的环境中运行下面的命令。第一条只列出本项目的会话编号及记录数。第二条按编号生成单份含原文的本地报告，不领取建议、不向模型发出请求。

```bash
python3 -I -B codex_personal.py review "$PROJECT"
python3 -I -B codex_personal.py review "$PROJECT" --session "复盘编号"
```

## 移除与验证边界

先关闭已启用的对话。在个人版目录使用安装器选项 4，或执行 `python3 -I -B codex_personal.py remove "$PROJECT"`。保留原有其他 Hook 和本地数据。重装使用新的隔离目录，不会自动启用以前的会话。若移动过目录或手工修改过命令，请先核对原始路径和备份。

[此前受控的桌面测试](../eval/reports/codex_desktop_once/README.md)验证过一次自动审计、建议送达与主动纠偏。个人版的启停和安装流程仅做[离线检查](../tests/test_codex_personal.py)，未增加真实模型案例，不能据此推断长期稳定性。

## 本地构建与检查

在干净的构建用 Python 虚拟环境中，安装本项目依赖和 PyInstaller 6.22.3。macOS 下运行以下命令。独立包采用构建机对应的架构。打包脚本先解压到临时目录，用模拟 Codex 执行一次完整流程，再生成 ZIP。

```bash
DIST="$HOME/Downloads/dg-build" bash tools/build_personal.sh
python3 -B -m unittest discover -s tests -p 'test_personal_review.py'
```

首次体验测试覆盖登录检查失败、重复配置、项目内命令、模拟审计、复盘不消耗提醒、下一次普通提问领取一次、关闭与移除。它不验证 Apple 公证、Finder 安全对话框、真实 Hook 信任或模型效果。
