---
type: reference
status: current
created: 2026-09-17
updated: 2026-09-17
tags: [get-brolls, brief, interview, onboarding]
---

# Brief interview: 7 questions, one at a time

For when the project has no `BRIEF.md` yet and someone asked for B-roll. The goal is to come out with a valid brief, not with a completed form. **One question per message**, with a limit of seven in total. Nobody has to answer everything: with questions 1, 3 and 7 answered, you can already write the file.

## The questions, in order

1. **What is the video, and what does it have to prove?** → `video.title`, `video.objective`. Required.
2. **Who is it for, and where will it be published?** → `video.audience`, `video.delivery.platform`, `video.delivery.format`.
3. **Paste the narration, or tell me the moments in order.** → `beats[].narration`. Required. Divide it yourself and confirm the division **once** ("that gives 6 parts, starting at X and ending at Y. Does that work?"), without asking for approval beat by beat.
4. **In this part here, what has to appear?** → `beats[].target`. Only for the beats where the target does not come out of the line on its own. If the narration says "the NASA rocket lifting off", the target is obvious: do not ask.
5. **Do you have your own footage, or links that you already want to use?** → adds `local` to the beat's `allowed_sources` and later becomes `resolve --file` or `resolve --url`.
6. **When there is no real footage of what the line mentions, can stock footage (Pexels/Pixabay) go in?** → `rights.stock_allowed`, and `stock` in the beats. A **global** question, asked only once for the whole video.
7. **Who takes responsibility for the use of this material?** → `rights.posture`. Required. `per_item_evidence` = the person checks source by source; `user_declaration` = someone declares it and takes responsibility, and then RULES.md needs a name and a sentence (`init-rules --mode user_declaration --responsible "NAME" --declaration "sentence" --force`).

## When to stop

- Stop as soon as **1, 3 and 7** are answered, even if there are questions left on the list.
- Stop at the limit of **seven questions**, always.
- **Two answers in a row like "whatever" / "just do it" / "I trust you"**: stop asking, apply the defaults, write the file and **show what you assumed** in three to five lines, asking only for corrections. Do not repeat the question in other words.

## If there is already a getbrolls ROTEIRO.md

This applies only to a `ROTEIRO.md` with `type: roteiro` in the frontmatter (the one that `roteiro --action new` creates). A script that the person wrote on their own, without that frontmatter, changes nothing: follow the full interview, with at least one beat.

The script owns the beats. Skip questions 3 and 4 (line and target come from the scenes), ask only 1, 2, 5, 6 and 7, stop when 1 and 7 are answered and write `"beats": []` in BRIEF.md. `brief --validate` accepts the empty list because the project has the getbrolls script; the beats come in with `roteiro --action sync` after the person's review. Do not copy a scene to a beat by hand: sync would create a duplicate beat.

## Defaults when the person does not decide

| Field | Default |
| --- | --- |
| `video.delivery.format` | the `video_format` that is already in RULES.md |
| `beats[].intent` | `literal` |
| `allowed_sources` | `["youtube", "commons", "nasa"]` |
| `stock` / `rights.stock_allowed` | `false`: literal footage first |
| `duration_hint_s` | `4` |
| `rights.posture` | `per_item_evidence` |

A default is not an invention: it is visible in the file and in the message you send back, and the person can change any of them. What **never** has a default is a declaration of responsibility filled in on someone's behalf.

**When the person names the platform, RULES.md changes with it.** If they said "Reel", "Stories", "Shorts" (→ `reels`) or "horizontal video", "YouTube", "TikTok on the computer" (→ `horizontal`), that is the format of the video, and the `video_format` in RULES.md, which starts as `native`, must say the same **before** you validate. Run `init-rules --format reels --force --project PROJECT` (or `--format horizontal`) together with `init-brief`, and only then `brief --validate`. If you skip this, `brief` returns a format conflict that looks like an error in the file, when it is only the RULES.md default that nobody aligned. That conflict blocks the review later on.

## After the interview

1. Write `BRIEF.md` in the project folder (use `init-brief --project PROJECT` to start from the template, or write the file directly: a single ```json block).
2. Run `brief --validate --project PROJECT` and fix what it points out. **Search only after this passes.**
3. Give the brief back in a few lines, using the format of `reply-templates.md` (the same voice as the other replies): what you understood, how many beats, what you assumed by default and what is missing.
4. Collect beat by beat with `brief --beat ID --project PROJECT`: it gives you `search`, `resolve --shot ID` and `preview --narration` ready to run. All footage for a beat comes in with `search --shot BEAT_ID` or `resolve --shot BEAT_ID`: that field is what links the beat to the candidate.
5. Finish with the usual human decision: Storyboard (`review` + `import-review --by NAME`) or explicit words in the chat (`approve --candidate ID --by NAME --channel chat --statement "exact words"`). Never infer approval from silence.

## Checkpoints: the three stops with the person

Each checkpoint fits in a few lines and ends in a closed question. Do not repeat the checkpoint if you already have an answer.

### C1: after the brief, before searching

- What the video has to prove, in one line.
- How many beats there are and which sources you will try, in order.
- What went in by default and who takes responsibility.
- "Shall I lock it?" Then wait. A correction is cheap here; after the download, it is not.

### C2: after the shortlist, before downloading

- From 5 to 8 candidates, one per line: title, channel/creator, duration.
- The window that `inspect` pointed to and the caption or chapter that justifies it.
- Say what you have not checked yet; do not describe a frame that you did not see.
- "Shall I go ahead with these?" Whoever answers chooses, removes or asks for another source.

### C3: after the previews, in place of the board

- One summary per contact sheet, naming the cells and the times that you looked at.
- "Approve all, or which ones?"
- Approve exactly the IDs that you showed: `approve --candidate ID1 --candidate ID2 --by NAME --channel chat --statement "exact words"`.
- Use `--all` only when all the candidates with a preview were shown: it takes what is on disk, including what you dropped without rejecting.
- A rejected ID that gets into the list comes back approved and loses the reason it was dropped; `--all` never approves a rejected one, or one that the person sent back in the Storyboard and that was not redone yet.
- Silence is never approval. When someone else reviews, prefer the Storyboard (`review` + `import-review --by NAME`).

## Library across projects

Before you start searching, run `library --search TERM --project PROJECT`: it remembers searches that paid off, sources that failed and shots already used in other videos. It is editorial memory, not a license: every answer carries `rights_not_transferable: true`, and approval and `permit` are still per project. After a useful decision, save it with `learn --from-candidate ID` (requires `remember` first), `learn --query "…" --provider SOURCE --outcome hit` (or `miss`) or `learn --preference "the person's words"`. `GB_LIBRARY=off` turns off reading and writing.
