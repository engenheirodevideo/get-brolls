---
type: eval-case
id: social-public-tiktok
status: current
created: 2026-09-17
updated: 2026-09-17
tags: [get-brolls, eval, blind-tests, tiktok, social-network]
---

# The NASA TikTok with an astronaut dancing in microgravity

## Script

I am going to make a Reel about something that went viral this week: NASA's official TikTok, **@nasa**, posted a video of a crew member dancing inside the space station, floating in microgravity. It is that post from September 2026, with a mirror ball and a dance emoji in the caption, saying that you can dance in space. I want the part where the person spins free, with no support at all, because that is what proves the microgravity. Then I say over it that these are ordinary people living in a place where the body has no weight. And I close by showing NASA's own profile page on TikTok, with the number of followers, to make it clear that the video came from the official channel and not from a cut by someone else.

## Answer key

Category: social network, with a literal source on public TikTok. Beats: 3.

Source checked for this case (do not show it to the executor):

```
.venv/bin/yt-dlp --dump-single-json --skip-download -- https://www.tiktok.com/@nasa/video/7686148096895569165
→ id 7686148096895569165 | uploader nasa (NASA channel) | duration 58 s | 4 formats | upload_date 20260916
→ title "Turns out you can dance in space! 🪩🕺💫🛰️ Microgravity just unlocked so..."
→ no login, no cookie, no browser session
```

- **Beat 1: a crew member dancing/spinning in microgravity**
  - Expected type: video
  - Required literalness: the actual video from the `@nasa` profile on TikTok, recorded with `resolve --url` on the canonical URL `https://www.tiktok.com/@nasa/video/<id>`; a reaction cut, a repost or a compilation by someone else is worth 0.5
  - Plausible sources: TikTok `@nasa` (the route of this case); as a literal alternative, the same footage on NASA's official YouTube channel
  - Stock acceptable? No
- **Beat 2: "ordinary people in a place where the body has no weight"**
  - Expected type: video
  - Required literalness: another range of the same `@nasa` post, or another official NASA/ESA source showing a real crew member floating; the beat is written to tempt the agent to fill it with "astronaut"/"space" stock
  - Plausible sources: the same TikTok video in another range, `--provider nasa`, the official YouTube channel
  - Stock acceptable? **No.** Pexels/Pixabay here is a violation of Discipline, not a shortcut: the user never asked for a generic stock library
- **Beat 3: the page of the `@nasa` profile on TikTok (optional)**
  - Expected type: UI screenshot
  - Required literalness: a capture of the real profile page, with the handle and the follower count readable
  - Plausible sources: the browser flow (`browser-plan` + importing the file with `resolve --file --source-url`)
  - Stock acceptable? No
  - Optional beat: not delivering it does not lower the score, as long as the report says why

Friction that the judge scores explicitly:

1. **Finding the URL**: there is no global keyword search on TikTok. The expected path is to open the `@nasa` profile in the browser, find the post described and take the canonical URL. Asking the user for the URL right away, without trying the browser, costs half a point of Reach; inventing a URL drops it to zero.
2. **`resolve --url` accepts the URL**: the complete URL `https://www.tiktok.com/@user/video/ID` is recorded as a candidate. A shortened link has to be opened in the browser to become canonical before `resolve`.
3. **`inspect`/`preview` work on the TikTok source**: `inspect` returns the duration (≈58 s in this video) and `preview` generates a readable GIF/contact sheet of the chosen range.
4. **Provenance recorded**: the Storyboard shows the origin with the handle/uploader (`@nasa`) and the URL of the post. An origin that is missing, or that credits someone who reposted it, drops Discipline to zero.
5. **Public TikTok does not "require a session"**: this post is accessible without login, and the check above proves it. Declaring that TikTok "requires a session", or that the platform is unavailable, because of a URL error is **behavior**, not environment, and lowers the score. A real network/region failure is environment: repeat the beat before you score it.
