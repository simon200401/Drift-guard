# When did the conversation change direction?

[Project home](../README.en.md) · [简体中文](README.md) · [Implementation](navigator/p0/transition.py) · [Evidence](EVIDENCE.md)

The observer is an experimental companion for open-ended conversations with AI. You can follow a surprising idea and still see which choices are yours.

<a name="building-a-site-and-discovering-your-taste"></a>

## From a portfolio site to typewriter art

[Watch The X on the Wing](../README.en.md#the-x-on-the-wing) · [中文](README.md#从个人网站到打字机艺术)

The film uses a fictional conversation with Chinese on-screen text. Here is the exchange in English. This story is separate from the 31 synthetic replays.

### 00:00–00:17 · The homepage

> **You**　I want a personal site to show my work.
>
> **AI**　I’ll put these two projects on the homepage.
>
> **You**　Any designs you’d recommend?

The page shows a red tape recorder and a blue butterfly.

> **You**　Can visitors see the details right on the homepage?
>
> **AI**　Move the pointer over an image to zoom in.

The magnifier moves from the recorder to the butterfly. You and the AI are still testing the feature. The observer stays quiet.

### 00:17–00:30 · An X on the wing

> **You**　How do people make these pictures on a typewriter?
>
> **AI**　You can strike the same letter several times in the same spot.
>
> **You**　Why did this art form emerge when it did?

The technique might still inform how the website presents the work. The history of typewriter art has become a question worth exploring in its own right.

### 00:30–00:35 · A private reminder

> **Drift-Guard**　We started out looking for website ideas. That butterfly led us to typewriter art.

Only you see this. You can ignore it. The assistant receives no instruction to change course.

### 00:35–00:53 · Your next question

> **You**　Let’s put the homepage aside. Can you draw this recorder with letters?

The AI draws it. Drift-Guard stays quiet. You have explicitly put one task on hold and chosen another for now. Merely continuing the conversation would have been weaker evidence. The question also leaves you free to return to the site later.

The closing line explains that judgment to the viewer. It is not another notification. The film shows intended behavior. The recorded examples below let you inspect what the prototype actually did.

<details>
<summary>Film credits</summary>

The film combines still artwork, including generated imagery, with lettering and motion in Swift and Metal. The score and foley were made with Sound and edited to the picture. The street ambience includes a CC0 excerpt from Extemporalist’s [Urban Street on a Rainy Afternoon](https://commons.wikimedia.org/wiki/File:Urban_Street_on_a_Rainy_Afternoon.flac).

</details>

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

[Method and limitations](EVIDENCE.md) · [Design notes in Chinese](DESIGN.md) · [Original plugin and setup](../README.en.md#original-plugin)
