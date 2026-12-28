---
name: get-brolls-brief
description: Interviews the person in up to 7 questions, writes the video's BRIEF.md and validates it before any search.
---

# Write the video brief

Use this when someone asks for B-roll and the project does not have a `BRIEF.md` yet. Read `${CLAUDE_PLUGIN_ROOT}/references/interview.md` before you ask anything: the seven questions, their order, when to stop and the defaults are all there. Do not improvise them.

**If the project already has a getbrolls `ROTEIRO.md`** (frontmatter with `type: roteiro`), the script owns the beats: ask only about the video, sources and rights (questions 1, 2, 5, 6 and 7), write `"beats": []` and validate. The beats come from `roteiro --action sync` after the person reviews the script; do not copy a scene into a beat by hand. A script the person wrote on their own, without that frontmatter, follows the full interview.

1. Find out from the person which folder is the project folder (the one that holds or will hold `brolls/`). If there is no `RULES.md`, create it with `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" init-rules --project PROJECT`.

2. Run the interview: **one question per message**, seven at most, stopping when 1, 3 and 7 are answered. Two "whatever" answers in a row end the interview: apply the defaults and go on.

3. Create the template and fill in the JSON block with what you heard:

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" init-brief --project PROJECT
```

Edit only the ```json block of `BRIEF.md` and keep the prose. Each beat needs an `id` (lowercase letters, numbers and hyphens: it becomes the `--shot`) and a `target`. Never invent narration, a link, a license or the name of the person responsible.

4. Validate before you search for anything:

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" brief --validate --project PROJECT
```

Fix what the message points out and repeat until it passes. Only then collect.

5. Give the brief back to the person in a few lines, in the tone of `${CLAUDE_PLUGIN_ROOT}/references/reply-templates.md`: what you understood, how many beats, what you assumed by default and what you still need from them. Ask for corrections, not formal approval.

6. To collect, get the ready-to-run command for each beat with `brief --beat ID --project PROJECT` and use `resolve --shot ID` for all footage. The human decision still comes from the Storyboard (`review` + `import-review --by NAME`) or from the person's words in the chat (`approve --candidate ID --by NAME --channel chat --statement "words"`).
