---
type: reference
status: current
created: 2026-09-17
updated: 2026-12-27
tags: [get-brolls, copy, glossary]
---

# Glossary: how to talk to someone who has never opened a terminal

The identifiers keep their names in the code. **When you talk to the person**, always use the
middle column, in the language of the person. The right column is forbidden in any text that the
person reads: chat, Storyboard, error message, delivery README.

| Internal term | Say | Never say |
|---|---|---|
| `candidate` / id | **shot** ("shot 3 in the list") | candidate, ID, hash |
| `provider` | **where it comes from** (YouTube, Instagram, a stock library) | provider |
| `project` / `--project` | **the project folder** | root |
| `ledger` / `manifest` | **the collection record** | ledger, manifest |
| export JSON | **save your decisions to a file** | export, JSON, payload |
| `permit` / `evidence` | **note where it came from and what you may do with it** | permit, evidence |
| contact sheet | **contact sheet**; the first time, **the frames of the shot** | sheet |
| `fetch` | **download the approved shots** | fetch |
| `verify` | **check the files** | verify |
| cooldown / 429 | **a pause the site requires** | cooldown, rate limit, 429 |
| `reference_only` | **view only, it cannot be downloaded** | reference_only |
| `segment` | **the part of the video** (from X to Y) | segment |
| `preview` | **preview** (the short GIF of the shot) | nothing to avoid |
| `rights.status: unknown` | **not checked yet** | unknown, to be confirmed |
| `rights.status: permitted` | **you noted that you can use it** | permitted |
| `rights.status: restricted` | **restricted use** | restricted, on its own |
| `state: pending` (review) | **pending** | nothing to avoid |
| `alternative` (decision) | **asked for another video** | alternative, another source |

## Three terms that are not synonyms

- **Approve** (in the Storyboard or in the chat) = "I want this shot". It is not permission to use it.
- **May use** = the license of the source allows publishing. The person checks it, always.
- **Download** = the file goes into `broll/` (`brolls/clips/` in a project without `project.json`). It only happens after the two things above.
