---
name: get-brolls-status
description: Says where the project's B-roll collection stands and what the next step is, without changing anything.
---

# Where the collection stands

Use this when the person asks "how is it going?", when you pick up a project that was left idle or when you do not know what the next step is. The command is **read-only**: it writes nothing to the project.

1. Find out from the person which folder is the project folder (the one that holds `brolls/`).

2. Run the summary:

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" status --project PROJECT
```

On Windows, use `python` instead of `python3`.

3. Read the `summary` object of the JSON. It has `line` (the current stage), `stages` (what has been done in each stage), `brief` (beats covered and missing) and `do`, which is the next step, ready to use.

4. Answer the person in a few lines and **relay `summary.do.for_human` in their language, without dropping or adding anything**: that sentence already says what to do. Rewriting it is how the step gets lost. Keep the button labels and commands it quotes as written, whatever the language of the person: the page shows them only in English. If `do.command` exists, you may run it; if `do.blocking_human` is `true`, **stop and wait for the person**: it is a human review (of the shots or of the script), the conditions of use of an item, a format conflict or a beat that needs an answer, a link, a file or an API key, and none of them resolves itself.

5. Do not invent state: mention only what `status` returned. If it says that `BRIEF.md` is missing, call `/get-brolls:get-brolls-brief`. If it says that a tool is missing, call `/get-brolls:get-brolls-setup`.
