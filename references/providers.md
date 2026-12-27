---
type: reference
status: current
created: 2026-09-17
updated: 2026-12-27
tags: [get-brolls, sources, providers]
---

# Sources: which one to try, in this order

**Literal first.** Look for real footage, a real screenshot or a real image of the fact, person, product, news story or screen that the narration mentions. A generic stock library does not replace a literal source: Pexels and Pixabay come in **only when the person explicitly asks for stock**, never to make up the numbers for a beat that was left without a source.

> **Paths.** The examples write `scripts/gb.py` to stay short. Always run it by the **absolute path of the skill installation** (in the plugin, `${CLAUDE_PLUGIN_ROOT}/scripts/gb.py`) and pass `--project` with the absolute path of the person's folder in every command. On Windows, use `python` instead of `python3`.

Before you search, look up what is already known:

```sh
python3 scripts/gb.py rules --project PROJECT
python3 scripts/gb.py references --project PROJECT
python3 scripts/gb.py library --search "term" --project PROJECT
```

The personal library (`~/.getbrolls/library`, which `GB_LIBRARY=off` turns off) remembers which search paid off, which source failed and which shot already worked. It is an editorial pointer and nothing more: `rights_not_transferable` comes in every answer, and none of its hints approves or permits anything. The library keeps which client each entry belongs to (the `client` in the `project.json` it was saved from). Inside a client's project, `library --search` and the hints only return what was saved under that client or without a client, and the answer says `scope: "client:<client>"`. Without `scope`, the context is the person's own, and only what was saved without a client appears. An entry of another client never appears. A project without `project.json` (layout 0) uses the `cliente` key of `ROTEIRO.md`; if its value is not a slug, `learn` refuses (fix it with `roteiro --action check --project PROJECT`) and the search stays in the person's own context only. What was saved before 2.6, even in a client's project, counts as the person's own and appears everywhere; to restrict an entry, add `"client": "<client>"` to it in `~/.getbrolls/library/index.json`, by hand. Even so, do not paste the library's text into a conversation with a client. The hints attached to `search` (`library_hints[]`) already come without the reason written in another project; the full text only appears when you run `library --search` on purpose.

The rules apply in layers: `~/.getbrolls/RULES.md` → `GB_RULES_FILE` → `RULES.md` of the project. `rules` shows in `sources` where each field came from. Responsibility and declaration **never** come from the global layer.

After a useful decision, save it:

```sh
python3 scripts/gb.py learn --from-candidate ID --project PROJECT
python3 scripts/gb.py learn --query "..." --provider SOURCE --outcome hit --project PROJECT
python3 scripts/gb.py learn --preference "the person's words" --project PROJECT
```

## YouTube

No API key: it uses yt-dlp.

```sh
python3 scripts/gb.py search --provider youtube --query "entity action" --intent literal --project PROJECT
python3 scripts/gb.py resolve --url URL --shot BEAT_ID --project PROJECT
```

Operational detail in the [YouTube](../docs/GUIDE.md#source-youtube) section of the guide.

`--shot BEAT_ID` also works in `search`: it links each candidate to its beat in
BRIEF.md right away, so you do not have to register it again by URL later. It only accepts the sources in
the `allowed_sources` of that beat (outside the list, the search is refused and shows the right list). And `--dry-run` lists what
the source returned **without writing anything** to the project: use it to test a query before you
clutter the `status` counts with footage that you will not use.

## Instagram

It has its own procedure, with a browser and two streams. All of it is in [`references/instagram.md`](instagram.md): read it before you touch any Reel.

## TikTok

Find the full URL in the browser and register it with `resolve --url`. The record already has the title, `@handle` and duration, from a single request for metadata only. With the warning `POST_WITHOUT_VIDEO`, the post has only sound: offer another one.

With the warning `CREATOR_MISSING` in `preview` or `permit`, of any source, the page names nobody: ask the person who made it, or read it with them on the page, and never guess. The message says how to record the name.

The embed page `https://www.tiktok.com/embed/@user` is the main public listing for finding a profile's recent posts without a session: it has the ids in the HTML. Take the ids, build `https://www.tiktok.com/@user/video/<id>` and pass each one to `resolve --url`. Do not visit the profile grid (`tiktok.com/@user`) when it requires a session. A login, a CAPTCHA or challenge, an explicit refusal or a request limit on any page, profile or embed, is a stop: stop, tell the person and ask for the URLs of the posts; do not switch routes to get around the requirement. Finding the address is not permission: the conditions of the post still go through `permit`.

See [TikTok](../docs/GUIDE.md#source-tiktok).

## Direct video link and page with an embedded player

When the person sends a link from a host that no source recognizes, `resolve --url` still tries two routes, in this order:

- **Direct link** (`.m3u8` or `.mp4` at the end of the path, with or without a query): it becomes a candidate of the source `direct_stream` and goes through yt-dlp. Public HTTPS only, with no user and password in the URL and outside the local network.
- **Page with an embedded player** (the player's web component): getbrolls reads the page once, with no cookie and without running JavaScript, takes the player's HLS and registers the source `embedded_player`, with the page as yt-dlp's referer. The player's `drm` key does not refuse anything: the video is tried the way the browser plays it (AES-128 with the key that the server delivers). Only browser DRM declared in the playlist (Widevine, FairPlay, PlayReady) is refused, and you do not try to get around it or extract a key.

```sh
python3 scripts/gb.py resolve --url PAGE_OR_VIDEO_URL --shot BEAT_ID --project PROJECT
python3 scripts/gb.py resolve --url M3U8_OR_MP4_LINK --referer PAGE_URL --shot BEAT_ID --project PROJECT
```

If the refusal says "Unsupported URL source", read the `suggested_route` of the error JSON before you ask the person for anything:

- `next_command` present (the page has a direct link, or embeds a YouTube/Instagram video): run that argv as a list of arguments, without a shell (or build the line with `shlex.join`, never by joining with spaces). It already includes `--project` and, for a direct link, the page's `--referer`. Add the beat's `--shot`.
- `next_command` null: follow `alternatives`. With no video in the HTML (an obfuscated funnel, or a player that getbrolls does not read), ask for the direct link: in the browser, DevTools > Network, filter `m3u8` (or `mp4`), press play, and take the URL of the request. With `kind: drm`, look for the trailer or an official clip of the same video on YouTube or Instagram, or ask for the original for `resolve --file`.

With the warning `EMBEDDED_PLAYER_DECOY_POSSIBLE` in `resolve`, the player shows a sign of anti-download protection, which delivers an alternative video to whoever downloads: show the preview to the person and confirm that it is the video on the page before `approve`. The warning `EMBEDDED_PLAYER_GUESSED` asks for the same: the player's script was found only by its file name, and the link may be an example link from a library. Finding the address is not permission: license and creator stay unknown, and the conditions still go through `permit`, as with any source. See [Direct link and embedded player](../docs/GUIDE.md#source-direct-link-and-embedded-player).

## Generic stock libraries (only on request)

```sh
python3 scripts/gb.py search --provider pexels --query "..." --project PROJECT
python3 scripts/gb.py search --provider pixabay --query "..." --project PROJECT
```

Pexels/Pixabay keys are optional and live in the environment or in a `.env` that you point to with `--env-file`. See [Stock libraries](../docs/GUIDE.md#stock-libraries-search-preview-and-collection).

## Public domain and archives

Wikimedia Commons and NASA do not ask for a key and are usually the fastest literal route for historical facts, space and science: `--provider commons` or `--provider nasa`. When you already have the link of the item, `resolve --url` registers it directly: `https://images.nasa.gov/details/<id>` in the NASA archive and `https://commons.wikimedia.org/wiki/File:<name>` on Commons, video or still image in both. For a photo beat, ask the source for an image: `search --provider commons --media image` (or `--provider nasa`). `--media` accepts `image`, `video` and `any` (the default), and only NASA and Commons publish both types; YouTube and the stock libraries ignore the flag. A photo has no range: skip `inspect` and run `preview --candidate ID` without `--start` or `--end`. The image comes into the private cache, the preview is its poster, and the `fetch` after `approve` and `permit` copies exactly those bytes. A local file comes in with `resolve --file --source-url --creator --shot`.

Full overview in [Sources and transports](../docs/GUIDE.md#sources-and-transports).

## Quantity

A single insert does not require a full script. For a full script, the editorial default is to look for 8+ literal clips when the content allows; prefer named people, products and facts, and 1080p when available. Do not fill in with generic stock to reach a count.

## No clue to choose the range

When `inspect` returns only windows with `source: even_spacing` (a video with no captions, no chapters and no times written in the description), or none (the duration is not known either), scan the whole video into a low-resolution contact sheet:

```sh
python3 scripts/gb.py preview --scan --candidate ID --project PROJECT
```

`--scan` does not set a range: it only shows the whole video, one frame every N seconds (N = duration/12), with a limit of `GB_SCAN_MAX_SECONDS` (default 900 s). **It downloads working media**, up to that limit, so it can take minutes on a long video; run it in the background if your shell has a time limit. The answer has `scan.downloaded_seconds`, `scan.start_s`/`scan.end_s` and a `note` that says which part of the source went into the grid. The labels in `frame_times_s` are times in the source, even when the working media starts after zero, and each cell shows the frame that is on screen at its time. **Prefer `inspect --query` first:** it answers for free, without downloading anything. This includes Commons and the stock libraries, where the duration comes from the source's metadata. The exception is NASA video, because NASA does not publish the duration: there `inspect` downloads the file once to the private cache and reports the size in `warnings`. Only when no clue is left is the scan (which downloads the whole video up to the limit) worth it. The scan ignores the range already chosen for the candidate: it is exploratory and neither sets nor invalidates a segment. Choose the `preview --start` and the `--end` by looking at the result.

When `inspect` finds nothing that matches the line, it still returns windows with
`score: 0` and the `source` that generated them (chapter, caption or even spacing in time):
they are a starting point to confirm in the contact sheet, never a ready answer.

When the request is a still reference (a screenshot, a cover, a single frame), `preview --reference-only` generates only that reference, with no GIF.

## Where the preview files live

Every `preview` answer (regular cut, `--reference-only`, `--scan` and still image) has `files`, with the **absolute path** of `contact_sheet`, `poster`, `gif`, `review` and, in a scan, `scan`. That is the path you open to look at the shot.

In `status` and inside `manifest.json` the same file appears as `preview.contact_sheet_path`, and there it is **relative to `brolls/`** (`previews/<id>.jpg`). Both point to the same file; only the form changes. To build the absolute path from the manifest, put `<project>/brolls/` in front.

## One `preview` per call

Do not chain several previews in a single shell call. Each `preview` downloads working media and calls FFmpeg; three or four in a row go over the tool's time limit, and the call dies halfway, with unfinished files and no summary. Run one `preview` per call, read the `files.contact_sheet` of that item, and only then ask for the next one. The same goes for `preview --scan`, which can take minutes on its own.

## Screen capture (UI)

When the beat asks for the real screen of a product, a dashboard or a site, not a
video of it, the route is to capture the page and register the file as a candidate:

```sh
python3 scripts/gb.py browser-plan --url PUBLIC_URL --project PROJECT
# run the steps it returns (open / resize / snapshot / screenshot) and then:
python3 scripts/gb.py resolve --file PNG_PATH --source-url PUBLIC_URL \
  --asset-type web_screenshot --shot BEAT_ID --project PROJECT
python3 scripts/gb.py preview --reference-only --candidate ID --project PROJECT
```

`--source-url` is required for a screenshot: without it the origin is lost and `resolve` refuses.
Capture the real page, with the browser: do not describe it from memory or rebuild the
interface. The viewport size that `browser-plan` suggests is a **hint**, not a rule:
if the screen you need only appears at another width, use the width that shows what the narration
mentions and say so in the review.

`--reference-only` also works for a video whose source does not give access to the range: run it
**on its own**, without `preview --start` and `--end`, and the skill generates only the still poster (the source's
thumbnail or the first frame), enough for the person to decide.

**Cookie notice before you capture.** Many pages open with a consent banner
right over what the narration mentions, and the screenshot comes out with the banner covering the screen. Close
the banner with the browser helpers before the `screenshot`: click the **most privacy-preserving** option
that the page offers ("Reject all", "Essential only",
"Continue without accepting"), never "Accept all", and do not accept terms on the person's behalf.
None of this is automatic: there is no code in the skill that dismisses a banner on its own. It is a
browser interaction, done in plain sight, before the capture. If the banner does not close, say so in the
review instead of delivering a covered screenshot.

**Screen of a desktop app.** When the beat asks for the interface of a program that runs
on the computer (an editor, an IDE, a terminal, an installed dashboard), there is no URL for
`browser-plan` to open. Two routes, in this order. (1) The person's own screen: ask them for a
screenshot of their computer and register the file with `resolve --file --source-url` (here the
`--source-url` is the official page of the product) and `--asset-type web_screenshot`. (2) A
public capture of the interface: a tutorial or demo on YouTube that shows the same screen,
found with `search --provider youtube`, located with `inspect --query` and confirmed with
`preview`. Route (1) shows the person's real screen and is always the best one when they can send it;
route (2) is third-party material and goes through `permit` like any other. What is not acceptable is
to recreate the interface from memory.

## Plugin sources

In `providers`, `plugin` marks a source that comes from an enabled plugin, and `route` marks one that delivers the file through a route of the plugin. The workflow is the same as for the other sources, with one difference: a route that uses up a license or quota only downloads at `fetch`. If `preview` answers that the source only delivers at `fetch`, generate the reference and follow the gates:

```sh
python3 scripts/gb.py preview --candidate ID --start START --end END --reference-only --project PROJECT
# for a photo, instead of the line above (a photo has no range):
python3 scripts/gb.py preview --candidate ID --reference-only --project PROJECT
python3 scripts/gb.py approve --candidate ID --by NAME --channel chat --statement "exact words" --project PROJECT
python3 scripts/gb.py permit --candidate ID --evidence "real conditions" --project PROJECT
python3 scripts/gb.py fetch --candidate ID --project PROJECT
```

The license that the route records appears in `rights.evidence` as extra evidence; the human `permit` is still mandatory. Plugins also have routines of their own: `x --list` shows which ones, and `x PLUGIN COMMAND --project PROJECT` runs one; they only read the project, except for `analysis/` when the plugin has that permission. Installing, enabling or updating a plugin is the person's decision: show the preview of `plugins --action install`, `enable` or `update` and only run it with `--yes` after their ok. `install`/`update` (and the `enable` of a `suspended` plugin, whose preview shows what changed) also ask for `--expect SHA256`, equal to the value that the preview showed.

## When there is no source

Report what you tried, with the real source of the error, and ask the person whether they have their own footage or a link. An extraction failure is reported with the real reason: do not invent permanent unavailability or change the architecture on your own.
