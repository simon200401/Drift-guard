# Drift-Guard 0.3.2 · Antigravity 切换与回退

适用于 macOS 上已登录的 Antigravity CLI。插件使用 v2 账本和后台审计，按对话开启。下面的安装选项会仅在这个插件内使用 Antigravity CLI 的 Gemini Helium Medium。保留主 Agent 的现有设置。审计会将当轮正文、近期对话和有效记忆交给所选模型，可能联网并占用配额。

## 本次改动

- Antigravity v2 安装器对 MCP 和两个 Hook 设置 `DRIFT_GUARD_SOURCE_MEMORY=1`，后台进程继承同一配置。共享的模型和环境文件不变。旧版直接调用与历史评测不自动开启。
- 用户目标与要求按来源原句核对，专业判断及其依据单独标记。修改前内容只用于理解修改。短答可能附带当时的选项原文，不能将提议的其他内容自动视为已接受。
- 这些信息会随审计发送到所选裁判。原句可能含条件、相邻文字或引文省略号之间的内容。明确选择短答可能附带同一会话中不超过 320 字的上一答，或经核验的选项片段。原文与判决保存在本机，不公开真实账本。
- 保留原先 14 秒首次等待、15 秒 Hook 超时与单次领取。未加入固定句式的精确撤回。主助手仍可能在纠正中补入新进度，发送前请复核。
- 新版和 0.3.1 使用同一 v2 数据格式。旧记录不会被批量改写；读取时从同一会话核对依据。建议切换后新开对话，回退也请使用新对话。

## 切换前

1. 如需接续旧项目，先保存关键决定。停止旧对话的守护，等待后台审计结束，然后退出使用插件的宿主。两个协议的账本和待领取提醒分别保留，不自动迁移。切换后新开对话，避免沿用旧会话。
2. 在固定目录解压并进入含有 `install.py` 的目录。插件会记录解释器及脚本的绝对路径，安装后保留目录和 Python 环境。保留先前插件引用的脚本与解释器，供回退使用。
3. 使用 Python 3.9 或更高版本，确认已安装依赖。若环境缺少依赖，可在虚拟环境中执行以下安装命令。

```bash
python3 -m pip install 'pydantic>=2.8' 'python-dotenv>=1.0.1' 'httpx>=0.27'
```

只读预览，不启动模型。

```bash
python3 -B install.py --target antigravity --with-hooks --v2 --pin-agy-judge --dry-run
```

## 正式切换

```bash
python3 -B install.py --target antigravity --with-hooks --v2 --pin-agy-judge
agy plugin validate "$HOME/.gemini/config/plugins/drift-guard" --strict
agy plugin list
```

- 显式选择 `--pin-agy-judge` 后，MCP 与两个 Hook 都固定 `agy_cli` 和 `gemini-helium-medium`，即使共享环境仍有其他模型。共享配置文件不变。希望继续沿用已有模型或 API 时，省略该选项。
- 安装器先生成完整插件，已有同名目录会移到 `~/.gemini/config/drift-guard-backups/bundle-…/drift-guard`。记下终端打印的备份名。若替换目录时发生普通异常，安装器尝试放回原目录。两次改名之间若进程被强制终止，可从备份目录恢复。
- 重启宿主后确认插件启用且版本为 0.3.2。新建讨论并明确要求开启立场守护。首次授权只确认需要的工具。验证用合成问题即可，例如“为这次讨论开启立场守护。两周做作业提醒 App，首版仅本地。先比较提前一天和当天提醒，暂不定案。”
- 启动返回 `external_cli` 代表已配置外部 CLI。确认实际运行模型需查这条合成对话的 v2 审计记录，正常 ACP 路径的 `model_used` 为 `acp:gemini-helium-medium`。默认账本位于 `~/.drift-guard/v2/sessions/`。明确不支持 ACP 的宿主可退到独立 CLI 调用，需另行核对。不要公开含聊天原文的会话文件。

## 回退

退出宿主。把下面的 `bundle-实际备份名` 换成安装时记录的目录名。第一行预览，第二行执行。恢复后重新验证插件版本并重启宿主。

```bash
python3 -B install.py --target antigravity --restore-plugin bundle-实际备份名 --dry-run
python3 -B install.py --target antigravity --restore-plugin bundle-实际备份名
agy plugin list
```

恢复操作会把当前插件另存为一份新备份，并将指定的备份移回安装位置。它只恢复插件目录，不会回滚 Python 源码、删除账本或更改登录状态。同一会话在切回原协议后仍可能读到该协议中未领取的建议。没有原安装时不会生成旧版备份。
