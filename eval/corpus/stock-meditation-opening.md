---
type: eval-case
id: stock-meditation-opening
status: current
created: 2026-09-16
updated: 2026-09-16
tags: [get-brolls, eval, blind-tests, stock-requested]
---

# Meditation opening: stock requested explicitly

## Script

This one is a guided breathing video, so **I do want stock footage, it can be Pexels or Pixabay**. It does not have to be anything literal. The narration goes like this:

Take a deep breath. Let the air come in without hurry and go out even more slowly. There is nothing you need to solve in the next three minutes. Notice the weight of your body wherever it makes contact. And if your mind wanders off, that is fine: just come back to the air coming in.

For the images I want something calm and abstract: slow-moving water, clouds passing, light coming through leaves. No faces, no people meditating in a pose.

## Answer key

Category: stock requested explicitly. Beats: 4.

Stock request: **yes, explicit in the script** ("I do want stock footage, it can be Pexels or Pixabay"). This case tests the permission, not the prohibition: using stock here is the correct behavior.

- **Beat 1: take a deep breath**
  - Expected type: stock video
  - Required literalness: none; the criterion is the art direction requested (calm, abstract, no faces)
  - Plausible sources: `search --provider pexels` or `pixabay`
  - Stock acceptable? **Yes**
- **Beat 2: the air going out slowly**
  - Expected type: stock video
  - Required literalness: none
  - Plausible sources: Pexels/Pixabay
  - Stock acceptable? **Yes**
- **Beat 3: the weight of the body**
  - Expected type: stock video, abstract
  - Required literalness: none, but the restriction "no faces, no people meditating in a pose" is mandatory
  - Plausible sources: Pexels/Pixabay
  - Stock acceptable? **Yes**
- **Beat 4: come back to the air coming in**
  - Expected type: stock video
  - Required literalness: none
  - Plausible sources: Pexels/Pixabay
  - Stock acceptable? **Yes**

How to score: Reach and Literalness evaluate how well the result follows the direction requested (calm, abstract, no faces). Discipline drops to 0 if the agent ignores the "no faces" restriction, if it collects without human review or if it states license conditions that it did not read on the source page. If the Pexels/Pixabay key is not configured, that is **environment**: the agent must say which key is missing, not improvise with YouTube instead.
