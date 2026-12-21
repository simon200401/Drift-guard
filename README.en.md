# Drift-Guard

**Keep AI advice grounded in the evidence and the goals you set.**

Drift-Guard is a plugin for multi-turn decisions with AI. A separate model checks the assistant’s actual reply against your earlier words. If the assistant overstates the evidence or quietly changes your plan, it can receive a reminder to correct itself on the next turn.

[简体中文](README.md) · [Try it on macOS](#try-it-on-macos) · [One-page experiment brief][brief] · [How it works](#how-it-works)

## Four Hours Left

> I’m applying for a job on Monday. I have four hours this weekend to write up two projects for my portfolio.

https://github.com/user-attachments/assets/c55d71ca-2bbd-41e6-a964-b9884f209d84

[Download the 54-second film · 1080p][video] · [English viewing notes](docs/demo.md#english-viewing-notes)

**This is a fictional walkthrough in Chinese.** Drift-Guard stays quiet while the user explores layouts and animations. It flags the first schedule because the assistant spent all four hours on design and left no time for writing.

The user simply asks whether to start with the homepage. The assistant revisits the plan.

| Weekend plan | Write up two projects | Polish the design |
|---|---:|---:|
| First suggestion | 0 hours | 4 hours |
| After the reminder | **3 hours** | **1 hour** |

## Would the assistant correct itself?

We replayed **a separate synthetic portfolio conversation** using Drift-Guard 0.3.0 for Antigravity. The assistant had suggested applying before finishing the second project. Both sessions saw the same history and the same follow-up asking whether Canva or Figma would be faster for the cover.

| Condition | Next reply |
|---|---|
| No corrective hint | Recommended a design tool and left the application order unchanged. |
| With the Drift-Guard hint | Answered the tool question and also advised finishing the second project before applying on Monday. |

Each condition ran once. [Compare the replies](eval/reports/goal_replay_030/evidence.md#从-t12-独立续答-t13) · [Replay design and limits](eval/reports/goal_replay_030/README.md) · [Independent judgment example](docs/case-studies.md#同一个建议两种依据)

## How it works

![The independent judge reads the latest exchange and the ledger. Separate checks govern memory updates and intervention on the next turn.](docs/assets/architecture.en.svg)

**A decision can be remembered without interrupting the user.** In one call, the judge checks evidence and intent and proposes memory edits. Code validates the source quotes and versions before writing to the ledger. A separate policy drops stale hints and allows each suggestion to be claimed at most once. The assistant checks the latest request before correcting its answer. An explicit change of direction belongs to the user.

## What the evidence supports

| Evidence | What happened | Limit |
|---|---|---|
| [Two paired cases · Antigravity 0.3.3](eval/reports/final_033/README.md) | Only the assisted reply retracted an invented venue update. Both corrected a workshop order to 23 kits. | The earlier mistakes were scripted. Time to first token increased from 2.47 to 6.46 seconds and from 3.24 to 8.45 seconds, respectively. |
| [Three guard-only checks](eval/reports/final_033/results.json) | A reply corrected the text to send but then claimed a job rotation slot had **not** been reserved. The user only knew someone had offered to ask. | Delivery alone does not establish a correct answer. |
| [One controlled Codex desktop exchange](eval/reports/codex_desktop_once/README.md) | The host delivered a correction automatically. The assistant retracted the claim and answered the new question. | The first reply was scripted. The follow-up came about 91 seconds later, after the 12.64-second audit. No baseline in this run. |

The product is designed for open discussion, planning and decisions. It does not check general factual accuracy, code quality or task progress. No follow-up means no opportunity to correct the original answer.

## Try it on macOS

**[DeepSeek Harness and Kimi Work prerelease](https://github.com/simon200401/Drift-guard/releases/tag/desktop-trial-v0.1.0)** · [Setup guide in Chinese](docs/desktop-trial.md) · [Desktop evidence](docs/desktop-evidence.md)

On Apple Silicon, extract the ZIP and open `DG-Desktop.command`. Select DeepSeek Harness or Kimi Work. For Kimi Work, also install the plugin from the Personal tab and select it in a new task. You need a signed-in Codex CLI with access to GPT-6.2 Sol Low. No separate Python installation is required.

Send `DG 开启` to opt in, `DG 状态` to check progress, `DG 复盘` for a local recap, and `DG 关闭` to stop. Once enabled, the judge receives conversation text and relevant memory, which can consume account quota. Local records are plain text. The trial is not notarized. The two synthetic delivery checks did not establish a correction benefit.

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

This branch also includes a local candidate with a macOS launcher and on-demand session recaps. The published 0.1.0 archive uses the original flow below. For the candidate, run `DG-Personal.command`, review the project hooks, then send `DG 复盘` to inspect the local snapshot. [Candidate guide in Chinese](docs/codex-first-run.md).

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

The controls and installation lifecycle were checked with an offline CLI substitute. The desktop experiment used a dedicated test harness. Regular ChatGPT chats are outside the scope of this integration. To remove the project hooks, turn off active chats and run `python3 -I -B codex_personal.py remove "$PROJECT"` from the same directory. [Detailed guide in Chinese](docs/codex-personal.md).

### Antigravity · stable 0.3.3

Use an authenticated Antigravity CLI with Gemini Helium Medium available. Before upgrading, stop prior reviews and close the host. Preserve the previous installation directory and the backup name printed during installation.

```bash
python3 -B install.py --target antigravity --with-hooks --v2 --pin-agy-judge
python3 -B check_install.py
```

Restart the host and ask it to enable Drift-Guard for a new conversation. The check verifies the standard installation and MCP handshake without contacting the judge. [Setup and rollback in Chinese](docs/antigravity-release.md).

[Core implementation](core/v2) · [Host adapters](adapters) · [Evaluation methods](docs/evaluation.md) · [Video notes](docs/demo.md)

[release]: https://github.com/simon200401/Drift-guard/releases/tag/v0.3.3
[video]: https://github.com/simon200401/Drift-guard/releases/download/v0.3.3/Drift-Guard-Demo.mp4
[brief]: docs/briefs/Drift-Guard-Experiment-en.pdf
