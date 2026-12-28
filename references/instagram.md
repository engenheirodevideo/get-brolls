---
type: reference
status: current
created: 2026-09-17
updated: 2026-12-27
tags: [get-brolls, instagram, reels, playwright]
---

# Instagram: browser, two streams and MP4

This is the most fragile route of the skill. Follow the procedure as written; yt-dlp is another possible route and **does not replace** the browser process.

> **Paths.** The examples write `scripts/gb.py` to stay short. Always run it by the **absolute path of the skill installation** (in the plugin, `${CLAUDE_PLUGIN_ROOT}/scripts/gb.py`) and pass `--project` with the absolute path of the person's folder in every command. On Windows, use `python` instead of `python3`.

First read the [Instagram](../docs/GUIDE.md#instagram-browserplaywright-two-streams-and-mp4) section of the guide.

## One Reel

1. Reuse the signed-in Chrome the person named, only with what the tools and policies of the host allow; those come first. Never ask for a password. Without an existing session, the tools and policy of the host decide: a separate session only if the host allows it and the person signs in to it themselves; otherwise, explain and accept the MP4. If the host does not expose network responses or forbids replaying the URLs, say so and accept the MP4 that the person provides (`resolve --file`) or another allowed source; never read the profile, the cookies or the traffic by another path.
2. Open the Reel in that browser/Playwright and identify the streams **of the same post**: one of video and one of audio.
3. Save the private pairs `_video.conf` / `_audio.conf`.
4. Run the collector, which downloads, joins and checks the two channels:

```sh
python3 scripts/getbrolls/instagram_pairs.py
```

5. Import the resulting MP4 as a candidate:

```sh
python3 scripts/gb.py resolve --file MP4 --source-url POST_URL --creator CREATOR --shot BEAT_ID --project PROJECT
```

Preserve the session and **never publish signed URLs or the `.conf` files**.

## Batches of Reels

Queue them, respect the pacing and close each item:

```sh
python3 scripts/gb.py queue --action add --provider instagram --project PROJECT URLS
python3 scripts/gb.py queue --action next --project PROJECT
python3 scripts/gb.py queue --action mark --id ID --done --project PROJECT
python3 scripts/gb.py queue --action mark --id ID --failed --reason "..." --project PROJECT
```

When the `next` answer has `wait_seconds` without `item` and a pacing `reason` (`pace`, `max_per_hour`, `max_per_day`), **wait that long** before you call it again. With `reason: cooldown` (temporary limit, 429), wait as long as the CLI says and go back to the same scope; if the block comes back, stop. If `next` refuses and says that the `instagram` queue is stopped, do not wait or try again: that is the stop described below. Capture the pairs of the returned item and only then close it with `mark`.

Run the collector in batch (`python3 scripts/getbrolls/instagram_pairs.py`) with `--pace 20-60 --max-per-run 25 --continue-on-error --project PROJECT`. Always use `--project`, not `--config-output-root`, so that the cooldown and the stop go to the right queue and the collector respects the stop; without `--project`, the stop is never recorded.

In a batch, use `python3 scripts/getbrolls/instagram_pairs.py --fail-on-duplicate-audio`: it catches the mistake of joining the audio of one post to another.

**Stop. Do not insist.** Tell the person. An HTTP 429 (pacing limit) opens a cooldown in the queue. The cooldown is pacing, not permission: wait as long as the CLI says and go back to the same scope. A 403 whose signed URL is out of date (`oe` more than 5 minutes in the past) is an expired URL: recapture it only by the same authorized route. A login, a CAPTCHA, a challenge or any other 401/403 stops the queue of that source, with no cooldown and no set time to resume (with an unknown cause the queue does not stop on its own: stop yourself and diagnose). The collector with `--project` also sends no request while the queue is stopped or in cooldown (it reads the queue again before each request, so this also covers a stop recorded in the middle of the batch). If the batch summary has `refusal_not_recorded: true`, the refusal did not reach the queue (the project was busy or the file could not be written): check the queue with the person before you repeat. Waiting does not authorize anything, so diagnose with the person. The person decides and says so in the conversation: ask for their name and exact words, and only after they confirm that access is back run `python3 scripts/gb.py queue --action resume --provider instagram --by NAME --phrase "EXACT WORDS" --expect AT --project PROJECT` (`AT` is the `stopped.at` of `status`). The agent never runs it without that confirmation and never invents the words; editing `queue.json` or running the collector without `--project` to get around the stop is also forbidden.

## Recovery and audit

When a batch breaks halfway, the checking routine is in [Instagram: recovery and audit](../docs/GUIDE.md#instagram-recovery-and-audit).
