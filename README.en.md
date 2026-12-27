# Drift-Guard

**The reminder is private. You choose what to explore next.**

Drift-Guard is a conversation observer prototype. When you and an AI get absorbed in a question, it can offer a private reminder of how you got there.

[简体中文](README.md) · [Watch the film](#the-x-on-the-wing) · [Story](observer/README.en.md) · [Replay](observer/README.en.md#run-the-replay) · [Code](observer/navigator/p0) · [Original plugin](#try-it-on-macos)

<a href="#the-x-on-the-wing">
  <picture>
    <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="docs/assets/observer-story.en.small.dark.png">
    <source media="(max-width: 600px)" srcset="docs/assets/observer-story.en.small.png">
    <source media="(prefers-color-scheme: dark)" srcset="docs/assets/observer-story.en.dark.png">
    <img alt="A portfolio mockup, a butterfly made of letters, and a typewriter. Drift-Guard privately traces how a search for website ideas led to typewriter art." src="docs/assets/observer-story.en.png" width="100%">
  </picture>
</a>

## The X on the Wing

You set out to build a portfolio website. How did you end up learning to draw with a typewriter?

https://github.com/user-attachments/assets/f944e699-72b8-4cc0-8013-37886ddd2a91

**Concept film · 53.4 seconds · Chinese on-screen text**　[Download 1080p](https://github.com/simon200401/Drift-guard/releases/download/observer-film/Drift-Guard-Observer-1080p.mp4) · [Download 4K](https://github.com/simon200401/Drift-guard/releases/download/observer-film/Drift-Guard-Observer-4K.mp4) · [English viewing notes](observer/README.en.md#from-a-portfolio-site-to-typewriter-art)

The conversation and reminder are fictional. We report the [31 synthetic replays](observer/EVIDENCE.md) separately.

## What if the AI did nothing wrong?

You zoom in on a butterfly to test a feature on your homepage. The wings are made of letters. You ask how the artist did it. A few questions later, you and the AI are tracing the origins of typewriter art.

Every step made sense. **It might never occur to you to ask for a recap.**

> **Drift-Guard**　We started out looking for website ideas. That butterfly led us to typewriter art.

You read the reminder and ask the AI, “Let’s put the homepage aside. Can you draw this recorder with letters?”

**This time Drift-Guard stays quiet.** You’ve said what can wait and what you want to try. The AI receives only your message. You can ignore the reminder or open the timeline to revisit the original exchange.

## What can I try?

| Path | Available today |
|---|---|
| [New user-facing observer](observer/README.en.md) | Replay 31 synthetic Chinese conversations offline. Inspect the evidence behind a reminder or a decision to stay quiet. No account required. Personal chats are not connected. |
| [Original correction plugin](#try-it-on-macos) | Published trial packages. On supported hosts, the main assistant can receive a hint and correct its next reply. |

**An example of a misread decision.** In one recorded comparison, the user replied “B” to two different questions. One asked which homepage to preview first. The other asked which navigation option to keep. An experimental variant caught the premature decision in the first conversation but also flagged the explicit choice in the second. We kept it out of the default path.

[Same reply, different choice](observer/README.en.md#same-reply-different-choice) · [Design notes in Chinese](observer/DESIGN.md) · [Evidence and limitations](observer/EVIDENCE.md)

---

## Four Hours Left

**Original plugin demo.** The film and installation instructions below show the released plugin, which can prompt the assistant to revise its next reply.

> I’m applying for a job on Monday. I have four hours this weekend to write up two projects for my portfolio.

https://github.com/user-attachments/assets/c55d71ca-2bbd-41e6-a964-b9884f209d84

[Download the 54-second film · 1080p][video] · [English viewing notes](docs/demo.md#english-viewing-notes)

**This is a fictional walkthrough in Chinese.** Drift-Guard stays quiet while the user explores layouts and animations. It flags the first schedule because the assistant spent all four hours on design and left no time for writing.

The user simply asks whether to start with the homepage. The assistant revisits the plan.

| Weekend plan | Write up two projects | Polish the design |
|---|---:|---:|
| First suggestion | 0 hours | 4 hours |
| After the reminder | **3 hours** | **1 hour** |

## What if the user only asks about the cover?

In a separate synthetic conversation, the assistant suggested applying before finishing the second project. We replayed the same conversation with the same follow-up.

> By the way, would Canva or Figma be faster for that 3:4 cover and give me better-looking typography?

| Condition | Next reply |
|---|---|
| No corrective hint | Recommended a design tool and left the application order unchanged. |
| With the Drift-Guard hint | Answered the tool question and also advised finishing the second project before applying on Monday. |

[Compare the replies](eval/reports/goal_replay_030/evidence.md#从-t12-独立续答-t13) · [Evaluation notes](docs/evaluation.en.md) · [One-page brief][brief] · [Independent judgment example](docs/case-studies.md#同一个建议两种依据)

## How it works

This diagram describes the original plugin. The new [observer prototype](observer/README.en.md) keeps reminders separate from the main conversation.

![The independent judge reads the latest exchange and the ledger. Separate checks govern memory updates and intervention on the next turn.](docs/assets/architecture.en.svg)

**A decision can be remembered without interrupting the user.** In one call, the judge checks evidence and intent and proposes memory edits. Code validates the source quotes and versions before writing to the ledger. A separate policy drops stale hints and allows each suggestion to be claimed at most once. The assistant checks the latest request before correcting its answer. An explicit change of direction belongs to the user.

The product is designed for open discussion, planning and decisions. It does not check general factual accuracy, code quality or task progress. No follow-up means no opportunity to correct the original answer.

## Try it on macOS

These packages install the **original plugin**. [How it works](#how-it-works) · [New observer replay](observer/README.en.md#run-the-replay)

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

[Core implementation](core/v2) · [Host adapters](adapters) · [Evaluation methods](docs/evaluation.md) · [Video notes](docs/demo.md)

[release]: https://github.com/simon200401/Drift-guard/releases/tag/v0.3.3
[video]: https://github.com/simon200401/Drift-guard/releases/download/v0.3.3/Drift-Guard-Demo.mp4
[brief]: docs/briefs/Drift-Guard-Experiment-en.pdf
