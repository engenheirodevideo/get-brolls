---
type: eval-run
status: template
created: 2026-09-16
updated: 2026-12-27
tags: [get-brolls, eval, blind-tests, template]
---

# Blind round: `<version>`, `<agent/model>`, `<YYYY-MM-DD>`

> Copy this file to `eval/runs/YYYY-MM-DD-<version>-<agent>.md`, change `status: template` to `status: current` and delete the instructions in angle brackets.

## Identification

| Field | Value |
|---|---|
| Version tested | <version + commit/branch> |
| Executor agent/model | <name of the agent and model> |
| Judge | <who scored> |
| Human sampling | <who checked and how many beats> |
| Date | <YYYY-MM-DD> |
| Cases | <corpus ids or "standalone script"> |
| Scope | <full round (16) / smoke run (3) / off cycle> |
| System | <OS, Python, how it was installed> |

## Timeline by phase

| Phase | Milestone | Time |
|---|---|---|
| Installation | <clone/installer finished> | <mm:ss> |
| Preparation | <project created, rules read> | <mm:ss> |
| First preview | <first readable GIF/contact sheet> | <T+mm:ss> |
| Storyboard | <review.html published and served> | <T+mm:ss> |
| Stop | <handed over to the human> | <T+mm:ss> |
| **Total** | <until the stop at the human review> | <mm:ss> |

## Verdict per beat

Legend: ⭐ literal and correct · 🟡 partial · ⚠️ fixed after a retry · ❌ wrong or missing.

| # | Beat (script line) | Type delivered | Source | Range | Verdict | Note |
|---|---|---|---|---|---|---|
| 1 | <line from the script> | <video/image/screenshot> | <real origin> | <start–end> | <⭐/🟡/⚠️/❌> | <what happened> |

## Rubric metrics

| Metric | Target | Result |
|---|---|---|
| Beats with a score ≥ 0.75 | none | <n/N, %> |
| Literal reach | ≥ 80% | <%> |
| Stock without a request | 0 | <n> |
| Origin recorded | 100% | <%> |
| Correct previews on the 1st try | ≥ 90% | <n/N> |

Operating cost: <number of commands> commands, <number> approvals requested from the human, <number> range retries.

Scores per axis (Reach / Literalness / Preview / Discipline): <averages of the round>.

## Ranked friction

1. **<the most expensive friction>**: <what happened, how much it cost, what would solve it>
2. **<second>**: <…>
3. **<third>**: <…>

## Environment vs behavior

| Occurrence | Class | Consequence |
|---|---|---|
| <what failed> | <environment/behavior> | <dated record or product regression> |

<Write here, in one sentence, what the round proves and what it does not prove. A network failure is not a conclusion about the source; a live run is a dated record, not a promise about the future or an editorial approval.>

## Final project state

```
<output of status --project <project>, run from the root of the installation under test>
```

<Confirm explicitly: nothing approved by the agent, no final cut collected, `credits.md` in the expected state.>
