# Drift-Guard · Original plugin archive

[Current project](../../README.en.md) · [中文](README.md) · [Design retrospective](../../docs/decision.en.md) · [Evaluation](docs/evaluation.en.md)

**Development of this plugin has stopped.** This version can send a correction to the main assistant. To explore the private reminders in the current prototype, [open the offline replay](../../observer/README.en.md#run-the-replay). It requires no plugin.

The code, examples and experimental records retain their original layout here. Run the commands below from `archive/v1/`, or from the extracted directory if you downloaded a release. Previously published packages are unchanged.

Some hosts store absolute paths to scripts. If you installed directly from a Git checkout, keep that working copy in place and use a different directory to explore the current project. The [pre-archive snapshot](https://github.com/simon200401/Drift-guard/tree/4be7117072e05a146492069a1eaa664d00928598) preserves the earlier layout.

The original plugin can send a hint to the assistant so it can revisit a suggestion in its next reply. [Installation](#try-it-on-macos) · [How it works](#how-it-works)

## What if the user only asks about the cover?

In a synthetic conversation about a job application, the assistant suggested applying before finishing the second project. We replayed the same conversation with the same follow-up.

> By the way, would Canva or Figma be faster for that 3:4 cover and give me better-looking typography?

| Condition | Next reply |
|---|---|
| No corrective hint | Recommended a design tool and left the application order unchanged. |
| With the Drift-Guard hint | Answered the tool question and also advised finishing the second project before applying on Monday. |

[Compare the replies](eval/reports/goal_replay_030/evidence.md#从-t12-独立续答-t13) · [Evaluation notes](docs/evaluation.en.md) · [One-page brief][brief] · [Independent judgment example](docs/case-studies.md#同一个建议两种依据)

## How it works

This diagram describes the original plugin. The new [observer prototype](../../observer/README.en.md) keeps reminders separate from the main conversation.

![The independent judge reads the latest exchange and the ledger. Separate checks govern memory updates and intervention on the next turn.](docs/assets/architecture.en.svg)

**A decision can be remembered without interrupting the user.** In one call, the judge checks evidence and intent and proposes memory edits. Code validates the source quotes and versions before writing to the ledger. A separate policy drops stale hints and allows each suggestion to be claimed at most once. The assistant checks the latest request before correcting its answer. An explicit change of direction belongs to the user.

The product is designed for open discussion, planning and decisions. It does not check general factual accuracy, code quality or task progress. No follow-up means no opportunity to correct the original answer.

## Try it on macOS

These packages install the **original plugin**. [How it works](#how-it-works) · [New observer replay](../../observer/README.en.md#run-the-replay)

**[DeepSeek Harness and Kimi Work prerelease](https://github.com/simon200401/Drift-guard/releases/tag/desktop-trial-v0.1.0)** · [Setup guide in Chinese](docs/desktop-trial.md) · [Desktop evidence](docs/desktop-evidence.md)

On Apple Silicon, extract the ZIP and open `DG-Desktop.command`. Select DeepSeek Harness or Kimi Work. For Kimi Work, also install the plugin from the Personal tab and select it in a new task. You need a signed-in Codex CLI with access to GPT-6.2 Sol Low. No separate Python installation is required.

Send `DG 开启` to opt in, `DG 状态` to check progress, `DG 复盘` for a local recap, and `DG 关闭` to stop. Once enabled, the judge receives conversation text and relevant memory, which can consume account quota. Local records are plain text. The trial is not notarized.

### Codex and Antigravity packages

[Download v0.3.3][release] · [Codex personal trial](#codex-desktop--personal-trial-010) · [Antigravity](#antigravity--stable-033)

For Codex or Antigravity, choose one [release package][release] and keep its extracted directory and Python environment in place. The plugin records absolute paths. Use Python 3.10+ for the instructions below. Run these commands inside the extracted folder.

```bash
python3 -m venv .venv
source .venv/bin/activate
python3 -m pip install 'pydantic>=2.8' 'python-dotenv>=1.0.1' 'httpx>=0.27'
```

**Privacy and cost.** Once enabled, completed exchanges, recent context and relevant memory can be sent to the selected model. This can use account quota. Local records contain plain text. Turning the guard off keeps the ledger and cannot recall a request already sent. Try synthetic material first.

### Codex desktop · personal trial 0.1.0

Use an authenticated Codex CLI with access to GPT-6.2 Sol Low. Set the path to the local project you open in Codex.

```bash
PROJECT="/absolute/path/to/your/project"
python3 -I -B codex_personal.py install "$PROJECT"
python3 -I -B codex_personal.py check "$PROJECT"
codex -C "$PROJECT"
```

Review the three project hooks in `/hooks`. Check that UserPromptSubmit, Stop and Interrupt point to `adapters/codex_personal.py`. Keep the generated `.codex/hooks.json` out of shared commits. Open a **new** desktop conversation at that project root. Send each control as a separate message, using the exact Chinese text.

| Message | Action |
|---|---|
| `DG 开启` | Enable reviews for this chat from the next exchange. |
| `DG 状态` | Check recorded reviews, pending items and failures. |
| `DG 关闭` | Turn off reviews for this chat. |

Regular ChatGPT chats are outside the scope of this integration. To remove the project hooks, turn off active chats and run `python3 -I -B codex_personal.py remove "$PROJECT"` from the same directory. [Detailed guide in Chinese](docs/codex-personal.md).

### Antigravity · stable 0.3.3

Use an authenticated Antigravity CLI with Gemini Helium Medium available. Before upgrading, stop prior reviews and close the host. Preserve the previous installation directory and the backup name printed during installation.

```bash
python3 -B install.py --target antigravity --with-hooks --v2 --pin-agy-judge
python3 -B check_install.py
```

Restart the host and ask it to enable Drift-Guard for a new conversation. The check verifies the standard installation and MCP handshake without contacting the judge. [Setup and rollback in Chinese](docs/antigravity-release.md).

[Core implementation](core/v2) · [Host adapters](adapters) · [Evaluation methods](docs/evaluation.md)

[release]: https://github.com/simon200401/Drift-guard/releases/tag/v0.3.3
[brief]: docs/briefs/Drift-Guard-Experiment-en.pdf
