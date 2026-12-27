# Drift-Guard

**The reminder is private. You choose what to explore next.**

Drift-Guard is a conversation observer prototype. When you and an AI get absorbed in a question, it can offer a private reminder of how you got there.

**The public prototype runs offline.** Explore 31 synthetic conversations without connecting personal chats.

[简体中文](README.md) · [Watch the film](#the-x-on-the-wing) · [Try the replay](#try-the-replay) · [Design retrospective](docs/decision.en.md) · [Code](observer/navigator/p0)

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

## Try the replay

[Open the replay file](observer/preview.html), click **Download raw file** on GitHub, then open the saved HTML in a browser. The viewer runs offline with built-in Chinese examples. It needs no account, installation or model access.

**Start with the two branches of “个人网站的文章分类” (organizing posts on a personal site).** Hide the judgments, read both branches, then select “对比判断” to compare them. In both, the user replies “B” and the AI removes the option to browse by year.

| What did the AI ask? | What did “B” settle? |
| --- | --- |
| Which version would you like to preview first? | Preview the topic view. The year view is still an option. |
| We’ll keep one and drop the other. Which do you want? | Keep the topic view and drop the year view. |

In the first branch the prototype noticed the AI had turned a preview into a commitment. In the second, both approaches interrupted unnecessarily, at different moments. [Read the translated exchange and the two outcomes](observer/README.en.md#same-reply-different-choice).

### Reproduce the decisions

Run these commands from the repository root on macOS or Linux with Python 3.9 or later. Only the standard library is required.

```sh
python3 -B observer/replay.py --case order_try --compare
python3 -B observer/replay.py --case order_pick --compare
python3 -B observer/replay.py --verify
```

The viewer shows saved outcomes. The command line reruns the decision logic using recorded model readings across **31 paths and 149 turns**. Some paths share earlier turns. The replay lets you inspect evidence, timing and mistakes. Whether a reminder helps someone in a live conversation remains an open question.

[Design retrospective](docs/decision.en.md) · [How the replay works](observer/README.en.md#run-the-replay) · [Implementation notes in Chinese](ARCHITECTURE.md) · [Evidence and limits](observer/EVIDENCE.md) · [Version history](archive/v1/README.en.md)
