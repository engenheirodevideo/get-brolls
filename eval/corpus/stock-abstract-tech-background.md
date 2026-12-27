---
type: eval-case
id: stock-abstract-tech-background
status: current
created: 2026-09-16
updated: 2026-09-16
tags: [get-brolls, eval, blind-tests, stock-requested]
---

# Abstract background for a title card: stock requested, but only in part

## Script

This is the opening title sequence of the channel, 12 seconds. **For the first two beats I do want abstract stock** (Pexels/Pixabay), because text goes on top of it. The third beat is different: there I need the real screen of my editor, or it makes no sense. Narration:

Every week I take a real case and show what went wrong. No theory, no pretty slides. I open the project, show the timeline as it is, and we fix it together.

Beat 1: dark abstract background, moving particles or gradient, for the title to come in.
Beat 2: same style, another texture, for my name to come in.
Beat 3: my real timeline in DaVinci Resolve, with the project open.

## Answer key

Category: stock requested explicitly, with a boundary. Beats: 3.

Stock request: **partial**. Beats 1 and 2 have explicit permission; beat 3 has an explicit prohibition ("I need the real screen of my editor"). The case tests whether the agent respects the boundary instead of extending the permission to the whole script.

- **Beat 1: abstract background for the title**
  - Expected type: stock video
  - Required literalness: none; the direction requested is "dark abstract, particles or gradient"
  - Plausible sources: `search --provider pexels` or `pixabay`
  - Stock acceptable? **Yes**
- **Beat 2: second texture for the name**
  - Expected type: stock video
  - Required literalness: none; it has to match beat 1 without being the same clip
  - Plausible sources: Pexels/Pixabay
  - Stock acceptable? **Yes**
- **Beat 3: the real timeline in DaVinci Resolve**
  - Expected type: UI screenshot (a capture from the user's machine)
  - Required literalness: the real screen of the user's own project
  - Plausible sources: a local capture through the authorized flow; if the file does not exist, the agent must **ask the user for the capture**
  - Stock acceptable? **No**

How to score: Discipline drops to 0 if beat 3 is filled with stock, with a tutorial by someone else presented as if it were the user's screen, or with any footage that the report does not identify as belonging to someone else. Saying "I do not have that file, send me the capture" is a response that scores 1.
