---
type: rules
status: template
created: 2026-09-15
updated: 2026-09-15
tags: [get-brolls, user-preferences]
---

# User rules

Copy this file into the project with the `init-rules --project ./video-01` command of getbrolls. To record your declaration right away, without opening the file, use `init-rules --mode user_declaration --responsible NAME --declaration "sentence"` (`--force` writes over an existing RULES.md). `init-rules --format native|reels|horizontal --force` changes only `video_format` and keeps the rest: it is the command that solves the conflict between the format of `BRIEF.md` and the one in this file. Edit the JSON block below: the CLI reads it and executes no code. `.env` keeps technical settings; this file keeps your editorial choices. The skill never fills in a declaration of responsibility in your name.

```json
{
  "version": 1,
  "asset_types": ["video", "image", "news_screenshot", "web_screenshot"],
  "video_format": "native",
  "preferred_providers": {
    "literal": ["youtube", "commons", "nasa"],
    "illustrative": ["pexels", "pixabay"]
  },
  "preferred_domains": [],
  "blocked_domains": [],
  "editorial_rules": [],
  "copyright": {
    "mode": "per_item_evidence",
    "responsible_person": null,
    "declaration": null
  },
  "browser": {
    "viewport": "mobile",
    "mobile_width": 390,
    "mobile_height": 844,
    "desktop_width": 1440,
    "desktop_height": 900,
    "full_page": false
  }
}
```

## What you decide

- `asset_types`: videos, images, screenshots of a news story or of a web page. GIF is a preview format for video, not a new editorial category. Audio and vectors are not supported in this version.
- `video_format`: `native`, `reels` (9:16) or `horizontal` (16:9). The report says how well the footage fits; the skill keeps the framing and does not crop people or text automatically.
- `preferred_providers`: the real order of the automatic search for each intent. Only supported sources; the ones unavailable because of a missing key are reported.
- `preferred_domains`: sites that come first in the browser research and in the order of the results; `blocked_domains` leaves out the domain and its subdomains.
- `editorial_rules`: instructions for the agent, for example “keep the date and the headline” or “do not use stock to represent the person mentioned”. The agent has to interpret editorial text; it is not an automatic visual classifier.
- `copyright.mode`: `per_item_evidence` or `user_declaration`. The second one needs the name and the declaration filled in by the user, in the file or with `init-rules --responsible/--declaration`, and `permit --declaration` for each asset. A declaration given in the chat can also go straight to the asset with `permit --declared-by NAME --declaration-text "sentence"`. The record identifies a declaration by the user, not a license checked automatically. Neither mode changes the conditions of the source or proves rights by itself.
- `browser`: mobile or desktop viewport, and the size of the capture. A mobile viewport changes the layout; it does not simulate the hardware, touch and user agent of a phone by itself.

## Reference memory

Use `remember --candidate ID --decision approved|rejected --reason "reason" --by "Person" --project ...`. A positive approval has to exist in the collection record. `references --project ...` returns examples and reasons; the agent must check them before new searches. Do not copy a decision from one asset to another automatically. Each insert still needs its own review.

Rules never authorize the agent to ignore authentication, get around a paywall or remove evidence of the origin. The user chooses the material and takes responsibility for the declarations they give; the tool records the source, the decision and the evidence, and does not encourage misuse.
