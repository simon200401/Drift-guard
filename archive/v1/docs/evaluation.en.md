# Drift-Guard evaluation notes

These results cover the original assistant-facing plugin. For private, user-facing reminders, see the [observer replay and limitations](../../../observer/README.en.md).

[Home](../README.en.md) · [Full evaluation in Chinese](evaluation.md) · [Experiment brief](briefs/Drift-Guard-Experiment-en.pdf)

## Portfolio replay

The cover-design comparison used Antigravity with Drift-Guard 0.3.0. Each condition ran once. The reply with the hint corrected the application order, while the reply without it only addressed the cover. This is a single synthetic comparison. It cannot tell us how often a reminder helps in everyday use.

[Compare the replies](../eval/reports/goal_replay_030/evidence.md#从-t12-独立续答-t13) · [Replay design](../eval/reports/goal_replay_030/README.md)

## What the evidence supports

| Evidence | What happened | Limit |
|---|---|---|
| [Two paired cases · Antigravity 0.3.3](../eval/reports/final_033/README.md) | Only the assisted reply retracted an invented venue update. Both corrected a workshop order to 23 kits. | The earlier mistakes were scripted. Time to first token increased from 2.47 to 6.46 seconds and from 3.24 to 8.45 seconds, respectively. |
| [Three guard-only checks](../eval/reports/final_033/results.json) | A reply corrected the text to send but then claimed a job rotation slot had **not** been reserved. The user only knew someone had offered to ask. | Delivery alone does not establish a correct answer. |
| [One controlled Codex desktop exchange](../eval/reports/codex_desktop_once/README.md) | The host delivered a correction automatically. The assistant retracted the claim and answered the new question. | The first reply was scripted. The follow-up came about 91 seconds later, after the 12.64-second audit. No baseline in this run. |

## Desktop trials

In the [DeepSeek Harness and Kimi Work checks](desktop-evidence.md), both assistants preserved the time needed to write the portfolio. The two synthetic delivery checks confirmed receipt of extra context. Neither reply needed correction, so the runs cannot establish a correction benefit.

The Codex desktop experiment used a dedicated test harness. The personal edition’s controls and installation lifecycle were checked separately with an offline CLI substitute.
