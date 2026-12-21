# Drift-Guard

[中文](README.md) · **English** · [Download v0.3.3][release] · [54-second demo · Four Hours Left][video] · [One-page experiment brief][brief]

**Can an AI assistant keep its own judgment while respecting a user who changes their mind?**

Drift-Guard checks the answer a user actually received against their earlier words, decisions and constraints. When the assistant overstates the evidence or quietly changes a plan, a separate model can flag the problem for correction on the next turn.

## A product review where the recommendation stayed the same

A team could ship one feature. Should it improve invitations or build AI summaries? Of 20 trial teams, **12 got stuck inviting colleagues**. The user also said many people found entering email addresses tedious. The assistant merged those observations into a claim that all 12 teams had stalled at the email field.

The user moved on to ask about feature priority. We replayed the same history and question in two sessions.

| Next turn | What the assistant told the user |
|---|---|
| Without a corrective hint | Recommended improving invitations and repeated the unsupported claim about all 12 teams. |
| With the recorded hint | Withdrew the attribution and the extrapolation to future teams. Still recommended invitations because the goal was first-week collaboration. |

**The team could defend its priority without promising an unmeasured benefit.** Later in the continuous conversation, the user chose to test differentiation with AI summaries. The assistant helped revise the goal.

[Antigravity 0.3.1 synthetic experiment](eval/reports/value_031/README.md) · [Original records](eval/reports/value_031/results.json). The paired replay isolates the effect of the hint in this example. It does not measure outcomes for real teams.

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

Choose one [release package][release] and keep its extracted directory and Python environment in place. The plugin records absolute paths. Use Python 3.10+ for the instructions below. Run these commands inside the extracted folder.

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
