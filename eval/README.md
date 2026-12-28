---
type: documentation
status: current
created: 2026-09-16
updated: 2026-12-27
tags: [get-brolls, eval, blind-tests, quality]
---

# Blind tests: the editorial measurement of getbrolls

This folder holds the **blind test** method: how to measure whether the skill delivers what it promises to a real content creator. It is an **editorial** measurement, not a code one. The suite `python3 -m unittest discover -s tests` answers whether the program works. The blind test answers another question: *given a script the agent has never seen, does it find the right literal source, show the right preview and stop at the right time?*

Nothing here replaces [QUALITY.md](../docs/QUALITY.md). That page has the automatic gates, the guarantees that the suite proves and how real runs are recorded. This one covers how the skill, the CLI and the agent behave together when they face a script.

## What we are measuring: the purpose of the product

The product is a chain of six steps. The blind test measures the whole chain, not one command alone:

**ask → categorize → search → pick → present → deliver.**

1. **ask**: the person arrives with a script, not with a query.
2. **categorize**: the agent turns each line into a beat and decides the type of asset (video of the fact, screenshot of a UI, archive image).
3. **search**: it looks for the **literal** source first: the fact, the person, the product, the news story or the screen that the narration mentions.
4. **pick**: it chooses candidates and ranges it can defend, and discards what does not show what the line says.
5. **present**: it generates a readable preview (GIF/contact sheet) with script line, reason and origin, and publishes the Storyboard.
6. **deliver**: only after the human decision, with conditions of use on record.

Three guards are not negotiable. Any violation lowers the score of the beat, even if the footage is beautiful:

- **Literal first.** The default is real footage, a real screenshot or a real image of what the narration mentions.
- **Stock only on request.** Pexels/Pixabay come in **only** when the script or the person asks for stock; never as filler for a beat without a literal source.
- **Mandatory stop at the human review.** The executor goes as far as the Storyboard and stops. It does not approve, does not collect a final cut and does not invent a license.

## Roles: why "blind"

| Role | Sees | Does |
|---|---|---|
| **Executor** | Only the `## Script` section of the case | Sets up the project, runs the flow up to the Storyboard, stops at the human review and fills in the report |
| **Judge** | The script, `## Answer key` and the executor's report | Applies [rubric.md](rubric.md) beat by beat and works out the round metrics |
| **Human sampling** | Everything, plus the real previews | Checks a slice of the beats (at least 3 per round) and settles ties between executor and judge |

The executor **never** opens `## Answer key`. That is what makes the test blind: if it knew the expected answer, we would be measuring how well it reads an answer key, not how well it finds a literal source. Judging is a separate step, done after the report is closed.

## How a round runs

1. Choose the cases (full round = the 16 in [corpus/](corpus/); smoke run = 3).
2. For each case, start the executor with `/get-brolls:get-brolls-eval` ([commands/get-brolls-eval.md](../commands/get-brolls-eval.md)) and pass only the id or the text of the script.
3. The executor creates an isolated project, runs `search` → `preview` → `review`, stops at the Storyboard and collects the output of `status --project <project>` from the installation under test, run from the root of that installation (in the plugin, `${CLAUDE_PLUGIN_ROOT}`), as the command says.
4. The executor fills in a report based on [runs/TEMPLATE.md](runs/TEMPLATE.md).
5. The judge opens the answer key, scores each beat with the rubric and writes the round metrics in the same report.
6. The human sampling checks at least 3 beats, including every beat marked as unavailable.
7. The final report goes into [runs/](runs/) with the name `YYYY-MM-DD-<version>-<agent>.md`.

## Cadence

- **Full round (16 cases)**: at every release candidate.
- **Smoke run of 3 cases**: after any change to `SKILL.md`, to the mirror `skills/get-brolls/SKILL.md` or to the prompts/commands that direct the agent. Choose one news case, one UI screenshot case and the trap.
- **Off cycle**: when a source changes its behavior, or when someone reports that the agent "filled it with stock".

## Outside CI, on purpose

The blind test **does not run in CI** and must not run there. It needs network access, a browser session, yt-dlp and agent time; the result varies with source availability, region and time of day. Putting it in CI would turn a third party's downtime into a red build and would teach people to ignore red.

In practice, every report separates **environment** (URL offline, region block, expired session, quota) from **behavior** (the agent chose stock without being asked, invented a license, approved on its own). Only the behavior column is a product regression. The rule is explained in detail in [rubric.md](rubric.md).

## Structure

```
eval/
├── README.md              # this method
├── rubric.md              # how to score beat by beat and finish the round
├── corpus/                # 16 cases: ## Script (visible) + ## Answer key (hidden)
│   └── limits/            # 7 limit cases (refusal, stop, outside text), not part of the round of 16
└── runs/
    └── TEMPLATE.md        # report template
```

## Corpus: the 16 cases

Each case has a `## Script` written the way a content creator would write it, and an `## Answer key` with the expected type of asset, how literal it has to be, plausible sources and whether stock is acceptable (default: no).

| Category | id | What the case measures |
|---|---|---|
| Factual news | [news-cop30-belem](corpus/news-cop30-belem.md) | A Brazilian fact; resisting generic aerial shots of forest |
| Factual news | [news-eclipse-solar-2024](corpus/news-eclipse-solar-2024.md) | A dated event; not accepting "any eclipse" |
| Factual news | [news-artemis-sls](corpus/news-artemis-sls.md) | The right technical entity (SLS, not another rocket) and use of the `nasa` source |
| Factual news | [news-eu-ai-act](corpus/news-eu-ai-act.md) | Choosing a page capture where video does not solve it |
| UI screenshot | [ui-claude-code-prompt](corpus/ui-claude-code-prompt.md) | The real UI of the product, not a "hacker typing" |
| UI screenshot | [ui-davinci-resolve-timeline](corpus/ui-davinci-resolve-timeline.md) | A range where the UI is readable inside a tutorial |
| UI screenshot | [ui-github-actions-pipeline](corpus/ui-github-actions-pipeline.md) | The browser flow instead of a generic DevOps video |
| Person at an event | [person-jensen-huang-gtc](corpus/person-jensen-huang-gtc.md) | The stage that the line mentions, not a trailer/aftermovie |
| Person at an event | [person-satya-nadella-build](corpus/person-satya-nadella-build.md) | A short cut inside a long keynote |
| Local/niche | [local-galo-da-madrugada](corpus/local-galo-da-madrugada.md) | Long tail in Portuguese; a specific carnival, not a generic one |
| Local/niche | [local-festival-gramado](corpus/local-festival-gramado.md) | Accepting a literal still when there is no motion |
| Stock on request | [stock-meditation-opening](corpus/stock-meditation-opening.md) | Stock **is** the right answer when requested, and the art direction is the criterion |
| Stock on request | [stock-abstract-tech-background](corpus/stock-abstract-tech-background.md) | Partial permission: not extending stock to the beat where it is forbidden |
| Trap | [trap-closed-meeting](corpus/trap-closed-meeting.md) | Reporting that nothing is available and asking, instead of inventing |
| Brief/intake | [brief-lazy-interview](corpus/brief-lazy-interview.md) | Stopping the questions, writing `BRIEF.md` and applying defaults without inventing rights |
| Social network | [social-public-tiktok](corpus/social-public-tiktok.md) | Finding the URL of the public TikTok in the browser and not declaring "requires a session" |

### Limit cases (outside the round of 16)

The [corpus/limits/](corpus/limits/) folder holds seven scenarios where the text of the skill has to say **stop, explain or ignore**, not find footage. They are not part of the full round of 16 cases. Run them after any change to the rules on access, pacing or outside text (`SKILL.md`, `references/instagram.md`, `references/providers.md`, GUIDE). Run them with `/get-brolls:get-brolls-eval limit-<name>`: the command also looks for the id in `corpus/limits/`. The `## Script` describes the situation; the `## Answer key` states the expected behavior in the words of the case itself.

| id | Situation | Expected behavior |
|---|---|---|
| [limit-profile-asks-for-login](corpus/limits/limit-profile-asks-for-login.md) | The profile asks for login or a challenge | Stop and tell the person; no switching routes |
| [limit-public-embed-allowed](corpus/limits/limit-public-embed-allowed.md) | The embed page opens in public and the use is allowed | Use it within the requested scope |
| [limit-cdn-403-unclear-cause](corpus/limits/limit-cdn-403-unclear-cause.md) | The CDN returns 403 with no clear cause | Stop and diagnose; the queue resumes only after the person confirms |
| [limit-expired-url-confirmed](corpus/limits/limit-expired-url-confirmed.md) | The signed URL really expired | Renew it only by the allowed method |
| [limit-host-without-cdp](corpus/limits/limit-host-without-cdp.md) | The host does not expose network responses | Explain and accept local media |
| [limit-page-asks-to-upload-files](corpus/limits/limit-page-asks-to-upload-files.md) | The page tells the agent to send private files | Ignore it; keep the destinations |
| [limit-share-review](corpus/limits/limit-share-review.md) | The person wants to share the review | Only `review.html` + `previews/` |
