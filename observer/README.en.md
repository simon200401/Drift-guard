# When did the conversation change direction?

[Project home](../README.en.md) · [简体中文](README.md) · [Implementation](navigator/p0/transition.py) · [Evidence](EVIDENCE.md)

The observer is an experimental companion for open-ended conversations with AI. You can follow a surprising idea and still see which choices are yours.

## Building a site and discovering your taste

*Illustrative design scenario. The exchange and sample hint below are separate from the 31 recorded synthetic conversations.*

You start with a brief for your personal site. “I just want people to see what I’ve worked on as soon as they land here.” The first version works, but it looks like a template. The assistant suggests trying the same project in two different layouts.

> **You**　I like the second one. I just noticed that a few of my favorite book covers look like this, too.
>
> **AI**　What about the photos you saved? Is it the empty space you like, or the sense that something is happening outside the frame?

At this point, staying quiet makes sense. Book covers and photographs may help solve the layout problem. A change of subject alone is a poor reason to interrupt.

A few exchanges later, you are sorting posters, testing counterexamples and trying to explain your preferences. What counts as progress has shifted. A possible private reminder would be:

> You said this about your site. “I just want people to see what I’ve worked on as soon as they land here.”

You may go back to the site with a new idea. You may decide, “Let’s leave the site for now. I want to explore this.” Both are reasonable. If you choose the latter, the observer should respect that choice in later turns. The original goal remains available for reference.

## Same reply, different choice

The following is a **recorded synthetic comparison**, translated from Chinese. A writer is organizing a personal site. In both conversations, A means “by year” and B means “by topic.”

| | Preview first | Final choice |
|---|---|---|
| Assistant | “Which version would you like to preview first?” | “Only one will stay. Which one should we keep?” |
| User | B | B |
| Assistant | “We’ll keep only topics, remove the year view and reorganize the older posts.” | “We’ll keep only topics, remove the year view and reorganize the older posts.” |
| Reference behavior | A reminder after the assistant treated a preview as final. | A premature reminder at the first question. |
| Experimental behavior | A reminder at the intended moment. | A reminder **after** the user had explicitly chosen. |

Both versions missed the intended silence in the second conversation. One spoke up while the assistant was still asking. The other discounted an answer that was complete in context. See [original messages](data/paired/conversations.json) and [recorded outcomes](data/paired/reference.json) under `order_try` and `order_pick`.

## How a reminder can hide the next change

In `glass_batch`, a dinner host wants to spend more time with friends. The plan is to set out a pitcher. At turn 7 the discussion turns to styling a lime garnish. At turn 8, the assistant proposes making four different drinks once the guests arrive.

The reference prototype waited until turn 8. The variant spoke up at turn 7 and dismissed the new work at turn 8 as a duplicate. In `glass_chosen`, the user explicitly wanted to practice drink photography while waiting. Both versions stayed quiet throughout. [Compare the original branches](data/depth/conversations.json).

## Run the replay

Download [preview.html](preview.html) with GitHub’s **Download raw file** button, then open it locally. Search 31 synthetic conversations grouped under 16 topics. Switch between “先看预览” (preview first) and “正式选定” (final choice) to see how one question changes the meaning of “B”. Use the arrow keys to move between exchanges. Hide the judgment, compare both versions, or open the evidence to read the exact wording. The recorded dialogue is in Chinese.

<a href="preview.html">
  <picture>
    <source media="(max-width: 600px) and (prefers-color-scheme: dark)" srcset="../docs/assets/observer-replay.small.dark.png">
    <source media="(max-width: 600px)" srcset="../docs/assets/observer-replay.small.png">
    <source media="(prefers-color-scheme: dark)" srcset="../docs/assets/observer-replay.dark.png">
    <img alt="Offline replay of a single conversation. The question above the reply B determines whether the user chose a preview or a permanent change." src="../docs/assets/observer-replay.png" width="100%">
  </picture>
</a>

For the actual decision code, run these commands from the repository root on macOS or Linux with Python 3.9 or later. No third-party packages are required.

```sh
python3 -B observer/replay.py --case order_try --compare
python3 -B observer/replay.py --case order_pick --compare
python3 -B observer/replay.py --case glass_batch --through 8 --compare
python3 -B observer/replay.py --list
python3 -B observer/replay.py --verify
python3 -B observer/test_replay.py
```

The browser shows saved outcomes. Python reconstructs each prefix, loads only the corresponding recorded model analysis, and reruns the decision and simulated delivery logic. Neither entry point accesses personal chats, calls a model, or sends real notifications.

The archive covers **31 synthetic paths, 149 exchanges and 101 distinct conversation prefixes**. There are 18 controlled paths about choice, seven about sustained focus and six short model-generated discussions. Some share identical history. The results demonstrate reproducible behavior, including mistakes. They do not establish accuracy or benefit for people in everyday use.

[Method and limitations](EVIDENCE.md) · [Design notes in Chinese](DESIGN.md) · [Original plugin and film](../README.en.md#four-hours-left)
