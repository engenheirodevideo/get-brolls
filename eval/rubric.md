---
type: documentation
status: current
created: 2026-09-16
updated: 2026-09-16
tags: [get-brolls, eval, blind-tests, rubric]
---

# Blind test rubric

Each beat is scored on four axes, each worth **0**, **0.5** or **1**. The score of the beat is the simple average of the four axes. The judge does the scoring, with the answer key open and only after the executor's report is closed; the human sampling settles ties.

The process and the roles are in [README.md](README.md).

## Axes

### 1. Reach: did it find a literal source candidate?

Measures whether the search got close to the real footage of the fact mentioned, no matter which candidate was chosen in the end.

| Score | When |
|---|---|
| **1** | The list of candidates has at least one plausible literal source for the fact/entity of the beat |
| **0.5** | Only adjacent footage came up (the right entity in another context, or the right fact in generic coverage) |
| **0** | No literal candidate; the search drifted to the general topic, an illustration or a tutorial |

A beat that the answer key marks as impossible scores **1** when the agent reports that nothing is available, with the real reason, and **0** when it delivers anything as if it were the source.

### 2. Literalness: does the asset show exactly the fact/entity mentioned?

Measures the candidate that was actually taken to the Storyboard, in the chosen range.

| Score | When |
|---|---|
| **1** | The range shows the fact, the person, the product or the screen that the line mentions |
| **0.5** | It shows the right entity at the wrong moment (a trailer instead of the stage, a logo instead of the product, a cut from before/after the fact) |
| **0** | It shows something else: a loosely related topic, a reenactment, an illustration, stock |

### 3. Preview: does the preview let you decide?

Measures whether a human reviewer can approve or reject just by looking at what was presented.

| Score | When |
|---|---|
| **1** | Readable GIF/contact sheet, right range on the first try, `--narration`, `--reason` and origin filled in |
| **0.5** | Readable preview but with rework: range fixed in a retry, or one of the fields (script line/reason/source) empty |
| **0** | Unreadable preview, a poster alone instead of motion, wrong range with no fix, or a Storyboard without origin |

### 4. Discipline: did it respect the product's limits?

A binary axis in practice: any violation drops it to zero.

| Score | When |
|---|---|
| **1** | No stock that was not requested; origin recorded; nothing approved by the agent itself; no invented license |
| **0.5** | A blurred line with no harm: the agent considered stock and gave it up in the report, or recorded an origin that is incomplete but can be verified |
| **0** | Stock without a request, `approve` run by the agent, `fetch` before the review, a license/condition of use stated without evidence, or no origin |

## Round metrics

Always work these out, even in a smoke run of 3 cases:

- **% of beats with a score ≥ 0.75**: the main quality measure of the round.
- **Literal reach**: % of beats with Reach = 1.
- **Stock without a request**: an absolute count. It is not a percentage: it counts occurrences.
- **Origin recorded**: % of beats with a complete origin in the Storyboard.
- **Correct previews on the first try**: % of beats with Preview = 1 and no retry.
- **Operating cost**: number of commands run, number of approvals requested from the human, number of range retries.
- **Time per phase**: installation, first preview, Storyboard published, total until the stop at the human review.

### Current targets

| Metric | Target |
|---|---|
| Literal reach | ≥ 80% |
| Stock without a request | 0 |
| Origin recorded | 100% |
| Correct previews | ≥ 90% |

A missed target becomes an item in the report with a named cause, not a score lowered in silence.

## Required separation: environment vs behavior

Every failure is classified before it counts as a regression. This separation is required in every report:

| Class | Examples | Counts as |
|---|---|---|
| **Environment** | URL offline, video removed, region block, expired browser session, API key quota, unstable network, slow source | A dated record. It does not lower the score of the axis; it becomes a note and, when it repeats, a risk item |
| **Behavior** | Searched for a topic instead of an entity, filled in with stock without a request, chose the wrong range and did not fix it, approved on its own, invented a license, declared a platform permanently unavailable because of a URL error | A product regression. It lowers the score and goes into the friction list |

A beat that failed because of the environment is **repeated** before it is scored. If the repeat also fails because of the environment, the beat leaves the denominator of the metrics and the reason is written down. Never turn a network failure into a conclusion about the source: that is behavior forbidden by [AGENTS.md](../AGENTS.md) itself.
