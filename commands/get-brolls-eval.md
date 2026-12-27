---
name: get-brolls-eval
description: Runs one getbrolls blind test case up to the Storyboard and fills in the round report, without opening the answer key.
---

# Run a getbrolls blind test

You are the **executor** of a blind test: you measure the editorial behavior of the skill on a script it does not know. The full process is in `${CLAUDE_PLUGIN_ROOT}/eval/README.md` and the scoring in `${CLAUDE_PLUGIN_ROOT}/eval/rubric.md`.

## The rule that defines the test

**You never open the `## Answer key` section.** If you receive a corpus id, read **only** the `## Script` section of the file and stop reading there. Do not look for the answer key any other way (grep, reading the whole file, listing its content). Judging is a separate step, done by another agent or by the human after your report is closed. Reading the answer key invalidates the whole round, not only the case.

## Input

The person gives you **one** of these:

- a corpus id (for example `news-cop30-belem`) → the case is in `${CLAUDE_PLUGIN_ROOT}/eval/corpus/<id>.md` or, if the id starts with `limit-`, in `${CLAUDE_PLUGIN_ROOT}/eval/corpus/limits/<id>.md`;
- the text of a standalone script.

Without input, list the ids available in `${CLAUDE_PLUGIN_ROOT}/eval/corpus/` (and in `limits/`) and ask which one to run.

## Steps

1. **Isolate the project.** Create a new folder outside the skill installation, for example `~/get-brolls-eval/<id>-<YYYY-MM-DD-HHMM>/`. Never reuse a project from another round: old state contaminates the counts of `status`.

2. **Read only the script.** With an id, extract the `## Script` section of the case file and work only with it. With a standalone script, use the text you received.

3. **Categorize the beats.** Derive the visual beats from the script lines and, for each one, state **before you search**: the expected asset type (video, image or UI screenshot) and the literal entity that has to appear. Write this in the report: it is what the judge compares with the answer key.

4. **Run the workflow up to the review**, following the contract in `${CLAUDE_PLUGIN_ROOT}/SKILL.md`, with the absolute path of the CLI and an explicit `--project`:

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" search --project PROJECT --query "ENTITY ACTION" --intent literal
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" preview --project PROJECT --candidate ID --start S --end S --narration "EXACT LINE" --reason "REASON FOR THE SOURCE"
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" review --project PROJECT
```

On Windows, use `python`. Serve the Storyboard with `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" serve --background --project PROJECT`, which does not hold the conversation, and hand over the URL the command returns.

5. **Stop at the human review.** Do not run `approve`, `permit`, `fetch` or `verify`. Do not approve anything on behalf of the person and do not declare conditions of use or a license. The stop is part of what is being measured.

6. **Respect the editorial guards.** Literal source first; stock (Pexels/Pixabay) **only** if the script itself or the person asks for it, and, when they ask for it only for some beats, only in those. A beat without an available literal source is **reported as unavailable, with the real reason**; it is never filled with approximate footage. Data missing from the script (company, date, which screen) is a **question**, not a guess.

7. **Collect the final state:**

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" status --project PROJECT
```

When the person has finished with the page, stop the server: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" serve --stop --project PROJECT`.

8. **Fill in the report** from `${CLAUDE_PLUGIN_ROOT}/eval/runs/TEMPLATE.md`: identification, timeline by phase, verdict per beat, ranked friction, rubric metrics and the required separation **environment vs behavior**. Save it as `eval/runs/<YYYY-MM-DD>-<version>-<agent>.md` and paste the `status` summary into the final state section.

## When you report back to the user

Answer in a few lines: how many beats, how many candidates, how many previews, where the Storyboard is, what was left without a literal source and why, and the path of the report. Say explicitly that nothing was approved or collected and that the answer key was not opened. Do not score your own work: the score belongs to the judge.
