---
type: brief
status: template
created: 2026-09-17
updated: 2026-09-17
tags: [get-brolls, brief, intake]
---

# Video brief

Copy this file into the project with the `init-brief --project ./video-01` command of getbrolls, or let the agent fill it in through the `/get-brolls:get-brolls-brief` interview. Edit only the JSON block below: the CLI reads it and executes no code. `RULES.md` keeps your permanent rules; this file keeps **this** video. After you edit it, run `brief --validate --project ...`.

```json
{
  "version": 1,
  "video": {
    "title": "Replace with the real name of the video",
    "objective": "What this video has to prove to whoever watches it",
    "audience": null,
    "delivery": {
      "format": "native",
      "duration_s": null,
      "platform": null
    }
  },
  "rights": {
    "posture": "per_item_evidence",
    "stock_allowed": false,
    "notes": null
  },
  "defaults": {
    "allowed_sources": ["youtube", "commons", "nasa"],
    "intent": "literal",
    "duration_hint_s": 4,
    "stock": false
  },
  "beats": [
    {
      "id": "opening",
      "narration": "Paste the exact line for this beat here, or leave null.",
      "target": "What must appear on screen in this beat",
      "queries": [],
      "notes": null,
      "blocked_reason": null
    }
  ]
}
```

## What you decide

- `video.title` and `video.objective`: required. They are the first question of the interview and the criterion for judging every beat.
- `video.delivery.format`: `native`, `reels` (9:16) or `horizontal` (16:9). If it differs from `video_format` in RULES.md, `brief` says so in `conflicts`. It is not a fatal error, but someone has to choose before collecting.
- `rights.posture`: `per_item_evidence` (you check source by source) or `user_declaration`. The second one needs a name and a declaration already filled in in RULES.md; without them, `brief` refuses.
- `rights.stock_allowed`: whether a generic stock library (Pexels/Pixabay) can be used in this video. The default is `false`: literal footage first.
- `defaults`: what applies to every beat that does not say otherwise: `allowed_sources`, `intent`, `duration_hint_s` and `stock`.
- `beats[]`: one for each moment that needs B-roll, in the order of the video.
  - `id`: 1 to 40 characters, in lowercase letters, numbers and hyphens. It becomes the `--shot` of the candidate, and it is what links the beat to its footage. Unique in the file.
  - `narration`: the exact line for the beat, or `null`. The whole text goes to `preview --narration`.
  - `target`: required. What must appear on screen.
  - `intent`: `literal` (a named entity) or `illustrative` (a generic idea).
  - `allowed_sources`: a subset of `youtube`, `instagram`, `tiktok`, `pexels`, `pixabay`, `commons`, `nasa`, `local`.
  - `stock`: `true` needs at least one stock library in `allowed_sources`; `false` does not allow `pexels`/`pixabay` in the list. Both mismatches are errors, not warnings.
  - `duration_hint_s`: between 0.5 and 120 seconds, or `null`. It is a suggested duration, not an automatic cut.
  - `queries`: searches that already worked for this beat; the first one becomes the query of the suggested `search`.
  - `blocked_reason`: text or `null`. Filled in when the beat depends on a fact that only the person has (the company, the date, the link of the page, a file of theirs). A blocked beat leaves both counts: it is neither `covered` nor `missing`, it shows in `blocked`, and `status.summary.do` becomes a question for the person, with `blocking_human: true`. While it is filled in, the skill does not look for footage for this beat: choosing an approximate image there would be filling a hole, which is exactly what the skill does not do. Delete the key (or set it back to `null`) when the answer arrives.
- The `coverage` of `brief` (and the `summary.brief` of `status`) adds up as `covered + missing + blocked = beats`. `covered` counts only beats with at least one candidate that is **not rejected**: when all the candidates of a beat are rejected, it goes back to `missing`.
- Unknown keys are ignored: you can write any note you like without breaking the file.

## How the brief becomes commands

`brief --project ...` returns `summary` first (one line, the problems and the next step). Then it returns each beat with `resolved` (the defaults already applied), `commands` (`search`, `resolve` and `preview` ready to run, with `--shot`, `--intent` and `--narration`) and `candidates` (what is already recorded with that `--shot`).

When `target` or `notes` asks for a photo, a print or another still image, the `search` asks for images. A photo that they refuse (`no photos`, `photos are not allowed`) is not a request for one, and does not go into the query. `Video only` keeps the search on video even when the beat names a photo. The same words work in Portuguese.

A beat that accepts only Instagram, TikTok or your own material has no API search. In place of `search` there is a `note` that says to find the URL in the browser and use `resolve`. `status` stops at the `brief-resolve` step, with `resolve --url PUBLIC_URL --shot <beat>` (or `--file FILE`) ready for the person to bring the link or the file.

When the suggested `search --shot` finds nothing, or only shots that you already rejected, the project keeps that (`empty_searches` in `manifest.json`). The next command, in `brief` and in `status`, moves to the next allowed source (it skips one with a missing API key) and then to the next search in `queries`. A new search counts whether you add it at the start or at the end of the list. When all of them are empty, the `commands` of the beat lose `search` and the `note` explains what happened. `status` first takes the approved items all the way to the delivery. Then it stops at the `brief-exhausted` step (with no command) and asks the person whether to widen the search (`queries`) or the sources (`allowed_sources`), bring their own material or remove the beat. It never repeats a command that already found nothing. If the beat also accepts a source with no API search, the sentence says “every source that I can search” and shows the `resolve --url`/`--file` for it. If only sources without an API key are left, the step is `brief-unavailable`, which says which key to set.

`--beat ID` shows a single beat. `--validate` only checks the file. When something is left to solve, the summary lists it instead of saying that the brief is valid.

No other command requires BRIEF.md: it guides the collection, it does not block it. The only restriction applies to a search linked to a beat: `search --shot <beat.id>` queries only the `allowed_sources` of that beat. A `--provider` outside the list is refused with the right list, and `--provider auto` stays inside it. A `--shot` that is not a beat of the brief, a missing brief or an invalid brief goes on without this check.

`GB_BRIEF_FILE` points to another file when the brief is not in the project folder.
