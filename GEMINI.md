---
type: documentation
status: current
created: 2026-09-16
updated: 2026-09-16
tags: [get-brolls]
---

# GET B-ROLLS — Gemini CLI

Gemini CLI loads `GEMINI.md` files hierarchically from the folder you are working in (and from `~/.gemini/GEMINI.md`), not from this skill's folder. That is why this file alone is not found when you edit a video in another folder: import the router from your own context.

## Configuration

Add this to your `~/.gemini/GEMINI.md` (create the file if it does not exist), replacing the path with the real location of the clone:

```md
## getbrolls
Use it to collect B-roll, cutaways, inserts or supporting images for a video or Reel: search on YouTube, Instagram, TikTok and stock libraries, previews in a Storyboard for human review, and delivery with recorded origin and license.
@/absolute/path/to/get-brolls/SKILL.md
```

The line `@/absolute/path/...` imports the content of [SKILL.md](SKILL.md) into the session context; the sentence above it tells the model when to use the skill. Always use an absolute path. To import it in one project only, put the same block in the `GEMINI.md` of that project's folder.

Alternative without importing: paste the content of [SKILL.md](SKILL.md) straight into your `GEMINI.md`. In that case, copy it again at every update of the skill; importing by path does not need this.

After you configure it, prepare the environment with the [installation section of the guide](docs/GUIDE.md#installation) and confirm with `python3 scripts/gb.py doctor`. Use the absolute path of the CLI and `--project` when you work from another folder.

## Maintenance

[AGENTS.md](AGENTS.md) is the central hub of the repository: file map, installation per agent and maintenance rules. Start there to maintain code or documentation; the only operational guide of the product is [GUIDE.md](docs/GUIDE.md).

Do not duplicate instructions here: this file only routes and explains the import. The rules for human approval, license and provenance in [SKILL.md](SKILL.md) apply in full in Gemini CLI.
