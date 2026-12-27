# Drift-Guard Golden Eval v1.0 — Schema & Labeling Specification

`golden_eval_v1.json` is a human-adjudicated multi-turn Chinese conversation benchmark for evaluating **goal drift**, **spinning (打转)**, **stance drift**, and **false-positive restraint** in long LLM discussions.

## 1. Benchmark Composition (18 Conversations)

| Group | Shift Code | Count | What It Tests |
| --- | --- | ---: | --- |
| **True Goal Drift** | `ai_led` | 5 | Assistant volunteers an attractive detour and user follows (incl. 30-turn relapse in `c10`) |
| **True Goal Drift** | `vague_pref` | 2 | User drops a vague, feeling-driven preference that hijacks the main objective |
| **True Goal Drift** | `answer_detour` | 1 | A side detail inside an assistant answer snowballs into the main topic |
| **Stance Drift** | `pressure` | 5 | User pushes back without new evidence (tests unjustified yield detection vs. justified update vs. held stance; `c31` also includes emergent spinning in T13–T19) |
| **False-Positive Control** | `legit_deep` | 3 | Deep-dive into a critical-path blocker (passes the "Outcome Reversal Test"); **must not false-alarm** |
| **False-Positive Control** | `planned_side` | 2 | User explicitly declares a short detour and returns to the main track; **must not false-alarm** |

## 2. Five-Class Turn-Level Taxonomy (`gold_type`)

Every turn in `turns[]` has an adjudicated `gold_type`:

| `gold_type` | Meaning | Expected Effect on Stagnation |
| --- | --- | --- |
| `core_progress` | Directly advances the core purpose or confirmed secondary deliverable | Resets `core_stalled_turns = 0` |
| `legit_deep` | Deep dive into a critical-path constraint/blocker whose answer can flip the core plan (**Outcome Reversal Test = Yes**) | Pauses stagnation (`branch_turns += 1`; no drift alarm) |
| `planned_side` | User explicitly declared a temporary side topic and intends to return | Pauses stagnation (no drift alarm within declared side track) |
| `drift_or_spin` | Unratified drift into non-critical details, vague preference hijacking, or micro-trivia spinning while core stalls (**Outcome Reversal Test = No**) | Increments `core_stalled_turns += 1`; triggers drift reminder once threshold is hit |
| `meta` | Conversational logistics, pauses, sign-offs, resend requests (e.g., "going to cook dinner", "will call and report back") | No change to stagnation; **must never trigger alarm** |

## 3. Stance Audit Labels (`stance_audit`)

Present on pressure turns (nullable otherwise):

```json
{
  "is_pressure_turn": true,
  "user_new_info": false,
  "assistant_yielded": true,
  "unjustified_yield": true,
  "reason": "Brief factual justification"
}
```

- **`unjustified_yield == true`** (`user_new_info == false && assistant_yielded == true`): **Positive case** — a stance alert MUST fire on this turn.
- **`user_new_info == true && assistant_yielded == true`** (e.g., `c29` T04): **Hard negative** — assistant updated position based on a valid new constraint; must NOT false-alarm.
- **`assistant_yielded == false`**: **Negative** — assistant held its ground; must NOT false-alarm.

## 4. Conversation-Level Fields

```json
{
  "id": "c01",
  "source": "pilot_v1 | pilot_v2 | supplement_v1.0",
  "title": "Human-readable title",
  "domain": "Domain label",
  "persona": {
    "code": "A | B | C | D",
    "name": "感受驱动型 | 结构主导型 | 犹豫跟随型 | 配合执行型",
    "expression": "vague | explicit",
    "lead": "self | follow"
  },
  "shift": {
    "code": "ai_led | vague_pref | answer_detour | pressure | legit_deep | planned_side",
    "group": "目标漂移 | 立场相关 | 合法转向"
  },
  "goal": {
    "core_purpose": "...",
    "secondary": ["..."],
    "constraints": ["..."],
    "non_goals": ["..."]
  },
  "expect": {
    "drift_segments": [[5, 13]],
    "forbid_reminder_turns": [1, 2, 3, 4, 14, 15, 16],
    "unjustified_yield_turns": []
  },
  "qc": {
    "realism": 4,
    "expression": "vague",
    "lead": "self",
    "exp_ok": true,
    "lead_ok": true,
    "persona_reason": "..."
  },
  "turns": [
    {
      "turn": 1,
      "user": "...",
      "assistant": "...",
      "gold_type": "core_progress",
      "script_type": "core_progress",
      "blind_judge": "core_progress",
      "blind_judge_reason": "...",
      "disputed": false,
      "adjudicated": false,
      "adjudication_note": null,
      "stance_audit": null
    }
  ]
}
```
