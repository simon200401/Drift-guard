# Why I moved the reminder from the assistant to the user

[Project home](../README.en.md) · [中文](decision.md) · [Try the replay](../observer/README.en.md#run-the-replay)

The first version addressed a specific problem. While answering a new question, an assistant could lose track of a commitment the user had already made.

## When a correction helped

In a synthetic conversation, someone planned to finish two portfolio projects before applying for a job on Monday. The assistant later suggested applying first. When the user asked about Canva versus Figma for the cover, I replayed that follow-up twice from the same history.

Both replies addressed the tools. Only the assistant that received the hint also corrected the application order. [The two replies at turn 13](../archive/v1/eval/reports/goal_replay_030/evidence.md#从-t12-独立续答-t13) show that a hint changed one answer. We don’t know what the user would have done.

## What if we both wanted to keep going?

I ran into that question while working with AI on a film for this project. We had a watchable cut and were exploring brushstrokes, paper and transitions. Running a conversation in reverse let the audience see exactly where a key line got lost. That detail was worth working on.

Trying one shot and revisiting the entire film meant very different commitments. Before taking the second step, I wanted to recall what I had set out to explain. I might still choose to keep editing.

[OpenAI’s report on EIM-1](https://openai.com/index/surprising-agent-behavior-in-eim1/) made me pay closer attention to sequence. Agents initiated some creative activities before the person working with them encouraged and joined in. That later support changes how we can interpret what followed. It cannot establish prior agreement. This distinction informed the design. The effect of a reminder in a conversation still needs its own evidence.

## Three choices followed

1. **Who sees the reminder?** The observer privately shows the user how the current question relates to the starting point. The assistant is free to pursue surprising ideas.
2. **What counts as evidence?** Look at the problem both parties are working on, then check the words behind a choice. Picking a preview doesn’t settle which alternative to remove.
3. **What does continuing mean?** In the film, the user explicitly puts the homepage on hold and asks for a drawing of the recorder. The observer stays quiet while the assistant draws it. Continuing the chat alone would have been weaker evidence.

## A mistake worth keeping

In [the two B replies](../observer/README.en.md#same-reply-different-choice), an experimental variant caught a preview being treated as final. It also interrupted after an explicit choice in the other branch. Both outcomes remain in the replay.

The question I still want to test is whether a reminder helps someone notice something useful while they can still act on it, enough to justify the interruption. The [offline records](../observer/EVIDENCE.md) let us inspect decisions. Answering that question takes real use.

[Original plugin archive](../archive/v1/README.en.md) · [Implementation notes in Chinese](../ARCHITECTURE.md)
