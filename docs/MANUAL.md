---
type: documentation
status: current
created: 2026-09-23
updated: 2026-12-27
tags: [get-brolls, manual, tutorial, commands]
---

# getbrolls: manual and tutorial

This manual is also available [in Portuguese](MANUAL.pt-BR.md).

Version 2.6.7. Made for **video makers who are starting to work with code**.

You ask for the B-roll, see the preview, approve it, and **only the approved range** becomes the final cut, with its source on record. getbrolls does not edit or render the video: it collects, shows and delivers the clips with their origin and conditions of use. Your editor (or HyperFrames) assembles the video.

## If you read only this, you can already use it

- **In Claude Code, just ask:** `/get-brolls:get-brolls` (in the plugin) + what you need + the video folder. The agent runs the commands for you and shows the real output.
- **There is no final cut without two things:** you **approve** the shot and you **record the rights** to use it. The preview may download working media before that (`--reference-only` avoids it).
- **Lost track?** Ask for `/get-brolls:get-brolls-status` or run `status`. It says where you stopped and gives you the next command, ready to run.

## Quick glossary

**From video:**

| Word | What it is | Think of it as |
|---|---|---|
| **Project** | The folder of your video (`--project`) | The project folder in Premiere or DaVinci |
| **Beat** | A moment of the video that needs B-roll | A marker on the timeline |
| **Candidate** | A video that was found and *may* work | A clip in the bin, not used yet |
| **ID** | The code of the candidate (e.g. `youtube:abc123`) | The name of the clip |
| **Range** | The part you want, in seconds | The in and out points |
| **A-roll** | Your own recording: the person talking, the narration, the UGC. It lives in `aroll/` | Track V1 |
| **Script** | `ROTEIRO.md`: the video written scene by scene. The beats come from it | The timeline tracks as text |
| **Component** | Brand, titles, SFX, music, image or composition, in `assets/` | The bins of the project |
| **Recipe** | The sealed format of a video that worked, in a version that does not change | The client's template |
| **Exporter** | A plugin that turns the reviewed script into an editing project | The export preset |

**From code:**

| Word | What it is |
|---|---|
| **Terminal** | The window where you type commands. On Mac: the *Terminal* app. On Windows: *PowerShell* |
| **Command** | A line you paste into the terminal, then press Enter |
| **Flag** | The options that start with `--`. E.g. `--project` says *which* project |
| **JSON** | The format of the answer: text organized as `"key": value` |
| **Hash (sha256)** | The fingerprint of a file: change one byte and the hash changes |
| **Plugin** | An extension of getbrolls itself (source, route, command or exporter). It is not the Claude Code plugin |
| **Profile** | A `getbrolls.toml` that sets folders and executables for a workspace |

## Install

There are three ways. The full step by step is in the [README](../README.md#getting-started), with the list of system tools (Python 3.11 to 3.14, recommended 3.13 or 3.14; FFmpeg, Node 22+, curl, Git) and how to get `uv`.

**In Claude Code:** `/plugin marketplace add engenheirodevideo/get-brolls#v2.6.7`, then `/plugin install get-brolls@engenheirodevideo` and `/get-brolls:get-brolls-setup`. Nothing else: the agent runs the commands for you.

**As a terminal command:**

```bash
uv tool install --python 3.13 getbrolls
getbrolls setup
getbrolls doctor
```

`--python 3.13` picks a Python in the validated range (3.11 to 3.14), and `uv` downloads that Python if it is missing. With pipx, the first line is `pipx install --python python3 getbrolls`: pipx does not download a Python by itself and uses the `python3` on the `PATH`, which must be in the range (on Windows, use `--python 3.13` instead, which pipx finds through `py`). To just try it, without a permanent install of the command, `npx getbrolls <command>` needs only `uvx` (it comes with `uv`) on the `PATH`: `uvx` downloads the package and caches it and, if it is missing, also downloads Python, and `setup` keeps the runtime in `$GB_HOME`; for daily use, prefer the install above.

**As a skill for another agent (Codex and others):** clone the repository and run the installer in the folder, as in the [README](../README.md#as-a-skill-codex-claude-code-and-other-agents).

- Throughout this manual, the command is `getbrolls …`. In a clone, without installing the package, `python3 scripts/gb.py …` runs the same commands (on Windows, `python scripts/gb.py …`; from another folder, use the absolute path of `scripts/gb.py`).
- **`getbrolls: command not found` after you install?** Run `uv tool update-shell` (or `pipx ensurepath`), open a new terminal and check with `getbrolls --version`.
- **`setup` installs the runtime:** yt-dlp in a venv and Playwright CLI, in `$GB_HOME/runtime` (default `~/.getbrolls/runtime`). FFmpeg, ffprobe, curl and Node belong to the system: it only checks them and shows the command to install them.
- **Running it again is safe:** what is ready is not redone. After you update getbrolls, run `getbrolls setup` again.
- **It is ready when** `doctor` shows `"ready": true`. With code `4`, read `summary.missing`: each item has the command that fixes it.

The details of the runtime (`setup --where`, `setup --upgrade ytdlp`, a broken venv, Windows) are in the [GUIDE](GUIDE.md#install-as-a-package).

## Tutorial: your first B-roll in 5 minutes

It uses NASA, which needs no key. **Run one at a time, in order.**

- A line that starts with `#` is an explanation: you do not need to copy it.
- Replace `/path/my-video` with your video folder and `<ID>` with the code the search returns. **Keep the quotes.**

```bash
# STEP 0 · CREATE THE PROJECT: project.json and the folders aroll/, assets/, broll/ and analysis/.
getbrolls init --project /path/my-video

# STEP 1 · SEARCH: 3 videos of the Artemis launch. Each item has an "id": copy the one you want.
#   --media video leaves photos out: the preview in step 2 cuts a range, and a photo has no range.
getbrolls search --provider nasa --query "Artemis launch" --media video --limit 3 --project /path/my-video

# STEP 2 · PREVIEW: a GIF from second 0 to 4 and a contact sheet in brolls/previews/.
getbrolls preview --candidate "<ID>" --start 0 --end 4 --project /path/my-video

# STEP 3 · STORYBOARD: builds the page and returns a link. Open it, click ✓ (Approve) on the shot
#   you previewed and then "Save decisions". Leave the other two without a decision: they have no range yet.
getbrolls review --project /path/my-video
getbrolls serve --background --project /path/my-video

# STEP 4 · BRING IN THE APPROVAL: reads what you saved and closes the page.
getbrolls import-review --by "Your name" --project /path/my-video
getbrolls serve --stop --project /path/my-video

# STEP 5 · RIGHTS: records NASA's standard terms for this video.
getbrolls permit --candidate "<ID>" --preset nasa --project /path/my-video

# STEP 6 · DOWNLOAD AND DELIVER: cuts only the approved range, checks it and organizes it.
getbrolls fetch --candidate "<ID>" --project /path/my-video
getbrolls verify --project /path/my-video
getbrolls deliver --project /path/my-video
```

**Done:** the cut is in `broll/`, and `entrega/` (the delivery folder) has one folder per beat with an `ORIGEM.md` (the origin record) saying where it came from. Since this test did not use a BRIEF, it lands in `entrega/00-sem-beat/` (the folder for clips without a beat).

## The whole path in 8 steps

```text
1 check  →  2 plan  →  3 search  →  4 preview
                                        ↓
8 deliver ← 7 download ← 6 rights ← 5 approve
```

It is the same as an editing workflow: **ingest → selection → client approval → delivery**. After the delivery, there are three optional paths: the **memory** (what worked is kept), the **script** (the video starts from the text) and the **plugins** (new sources, commands and exporters).

## The commands, step by step

Look here when you need to. Each block is one step of the path. Every command explains what it accepts with `getbrolls <command> --help`.

### 1 Check

> **In the chat:** `/get-brolls:get-brolls-setup` installs and checks · `/get-brolls:get-brolls-status` says where you stopped.

```bash
# providers · where you can get video from, whether each source is on and whether it needs an API key.
getbrolls providers

# doctor · checks FFmpeg, Node, yt-dlp and the rest. Ready when "ready" is true and
#   "summary.missing" is empty; if something is missing, it exits with code 4.
getbrolls doctor

# setup --check · shows what is missing in the runtime and installs nothing.
getbrolls setup --check

# doctor --live · the same, but it runs real test searches. Uses Pexels and Pixabay quota.
getbrolls doctor --live

# status · which stage the project is at, with the NEXT COMMAND ready in "summary.do". Read-only.
getbrolls status --project /path/my-video
```

### 2 Plan (optional, but recommended)

> Think of it as **pre-production**: RULES is the channel standard, BRIEF is the plan for the video (what each beat has to show).
> **In the chat:** `/get-brolls:get-brolls-brief` runs an interview of up to 7 questions and writes the BRIEF for you.

```bash
# init · creates a new project: project.json and the folders aroll/, assets/ (seven folders),
#   broll/ and analysis/. Refuses a folder that is already a project (use migrate for that one).
getbrolls init --canvas 1080x1920 --fps 30 --project /path/my-video

# migrate · adopts the new layout in an old project. plan only shows; apply only adds
#   project.json, without moving, renaming or deleting anything.
getbrolls migrate --action plan --project /path/my-video
getbrolls migrate --action apply --project /path/my-video

# init-rules · creates RULES.md: format, preferred sources and blocked sites.
#   --format: reels (9:16) · horizontal (16:9) · native (original format)
getbrolls init-rules --format reels --project /path/my-video

# init-rules with a declaration · you take responsibility for using the material, instead of
#   collecting evidence per item. Write your own sentence: the tool never fills in a declaration for you.
#   With a RULES.md already in the project, add --force: it replaces the file.
getbrolls init-rules --mode user_declaration --responsible "Your name" --declaration "The sentence of your declaration" --project /path/my-video

# rules · shows the rules in effect now in this project.
getbrolls rules --project /path/my-video

# init-brief · creates BRIEF.md, the plan for the video divided into beats. Then fill it in.
getbrolls init-brief --project /path/my-video

# brief · for each beat, the search command ready to run. --validate only checks the BRIEF.
getbrolls brief --project /path/my-video
getbrolls brief --validate --project /path/my-video
getbrolls brief --beat "<BEAT_ID>" --project /path/my-video
```

Without a script, the path is `init` → `init-rules` → `init-brief` → `brief`. With a script, see [Script](#script-the-video-starts-from-the-text).

### 3 Search

> This is the **ingest**: each result enters the project as a candidate. **Nothing is downloaded yet.**
> Search with **few words** and **in the language of the video** (for a video in English, search in English).

```bash
# search · searches and saves the results as candidates.
#   --provider: youtube · nasa · commons · pexels · pixabay   --limit: how many (default 8)
getbrolls search --provider youtube --query "Your search" --project /path/my-video

# search --shot · links the results to a beat in the BRIEF; the delivery comes out organized by beat.
getbrolls search --provider youtube --query "Your search" --shot "<BEAT_ID>" --project /path/my-video

# search --dry-run · only looks at the results, without saving anything in the project.
getbrolls search --provider youtube --query "Your search" --dry-run --project /path/my-video

# search --intent --media · literal (the exact thing) or illustrative (an idea);
#   image · video · any. Only NASA and Commons have both types.
getbrolls search --provider nasa --query "Your search" --intent illustrative --media image --project /path/my-video

# resolve --url · records a video from its link: YouTube, Instagram, TikTok, Commons, NASA,
#   a direct .m3u8/.mp4 link (source direct_stream) or a page with an embedded player (embedded_player).
getbrolls resolve --url "PUBLIC_URL" --project /path/my-video

# resolve --url --creator · you say who made it, when the page does not (or says it another way).
getbrolls resolve --url "PUBLIC_URL" --creator "Creator" --project /path/my-video

# resolve --referer · with a direct link, also sends the page the video comes from.
getbrolls resolve --url "https://cdn.videos.example/lesson/master.m3u8" --referer "https://page.example/lesson" --project /path/my-video

# --context-image · a frame of your recording: the Storyboard shows the scene, B-roll on top and you below.
getbrolls resolve --url "PUBLIC_URL" --shot opening --context-image frame.jpg --project /path/my-video

# resolve --file · records a file of yours. --creator and --source-url note the origin.
# A file that is broken or cut short is refused here; the type comes from its content, not from its name.
getbrolls resolve --file "/path/file.mp4" --creator "Creator" --source-url "https://source.example/video" --project /path/my-video

# resolve (screenshot of a news story or a site) · with the title and the date of the screenshot.
getbrolls resolve --file "/path/screenshot.png" --asset-type news_screenshot --title "Headline of the story" --captured-at "2026-10-30T10:00:00Z" --source-url "https://news.example/story" --project /path/my-video

# inspect · an X-ray of the video: duration, chapters and captions. With --query, at which minute
#   they talk about the topic (--max-windows from 1 to 20; default 3).
getbrolls inspect --candidate "<ID>" --project /path/my-video
getbrolls inspect --url "PUBLIC_URL" --query "What to find in the video" --max-windows 5 --project /path/my-video

# browser-plan · plans the screenshot of a page (news, site) through the browser. It does not capture.
getbrolls browser-plan --url "PAGE_URL" --project /path/my-video
```

A direct link must be public HTTPS, with no user name or password, and outside the local network. When getbrolls does not find the video on a page, the refusal carries `suggested_route` with the next command or the manual path. The details are in the [GUIDE](GUIDE.md#source-direct-link-and-embedded-player).

### 4 Preview and Storyboard

> This is the **offline** stage: you see the shot in motion, in a light version, before you download it in high resolution.
> **In the chat:** `/get-brolls:get-brolls-review` builds it, sends the link and imports your decisions.

```bash
# preview · GIF, poster and contact sheet of the range, up to 10 s by default (GB_PREVIEW_MAX_SECONDS, up to 30).
#   The shortest range is two frames of the video (0.08 s at 25 frames per second).
#   --narration (the line) and --reason (why you chose it) appear in the Storyboard.
getbrolls preview --candidate "<ID>" --start 10 --end 15 --narration "Exact line from the script" --reason "Why you chose it" --project /path/my-video

# preview of a photo · without --start/--end: the preview is the image itself.
getbrolls preview --candidate "<ID>" --project /path/my-video

# preview --scan · one sheet with frames from the whole video, each with its time.
getbrolls preview --candidate "<ID>" --scan --project /path/my-video

# preview --reference-only · only a still image for reference, without downloading the video.
getbrolls preview --candidate "<ID>" --reference-only --project /path/my-video

# review · builds the Storyboard (brolls/review.html) with all the previews.
getbrolls review --project /path/my-video

# serve · opens the Storyboard. Use the link that appears in "urls" (normally port 8767).
#   On each shot: ✕ (Reject) · Ask for changes · ✓ (Approve). At the end: "Save decisions".
#   What you have not saved stays in that browser, at that same link.
getbrolls serve --background --project /path/my-video
getbrolls serve --background --port 8893 --project /path/my-video
getbrolls serve --stop --project /path/my-video
```

### 5 Approve

> This is the **client approval**. First lock: without it, there is no final cut.

```bash
# import-review · brings in what you decided in the Storyboard. --by is recorded as the person who decided.
#   Only what you changed on the page goes in; a shot that you left alone keeps the decision that it had.
getbrolls import-review --by "Your name" --project /path/my-video
getbrolls import-review --file "/path/decisions.json" --by "Your name" --project /path/my-video

# approve · approves in the chat, without opening the Storyboard, with the exact words received.
#   Repeat --candidate for each shot shown; --all only if the person saw all the previews.
getbrolls approve --candidate "<ID>" --by "Your name" --channel chat --statement "Exact words of the approval received" --project /path/my-video

# reject · drops the candidate and keeps the reason. Months from now, you will know why it was left out.
getbrolls reject --candidate "<ID>" --reason "Why it was dropped" --project /path/my-video
```

Did you change `video_format` in RULES.md after you approved? The command stops before it touches anything and says which approvals would be lost. If that is what you want, run it again with `--confirm-format-change`.

### 6 Conditions of use

> Second lock. It records **who owns the material**. **Choose ONE of the three options.**
> The tool only **records**: it does not check the license. You are responsible for the use.

```bash
# Option A · the conditions you read on the source's page.
getbrolls permit --candidate "<ID>" --evidence "Real conditions of use of this source" --project /path/my-video

# Option B · the text of the source's standard terms: youtube · nasa · commons · pexels · pixabay.
#   Check the video's page anyway.
getbrolls permit --candidate "<ID>" --preset youtube --project /path/my-video

# Option C · you take responsibility: full name and a sentence of at least 20 characters.
getbrolls permit --candidate "<ID>" --declared-by "Your full name" --declaration-text "Sentence saying that you take responsibility for the use" --project /path/my-video
```

`--evidence` together with option C is refused, and nothing is recorded. To keep the conditions and your declaration, run `permit` once with each.

### 7 Download

```bash
# fetch · downloads and cuts only the approved range (1080p when the source has it).
#   It goes to broll/ (project made by init) or brolls/clips/ (2.5 project).
#   Refused? The approval (step 5) or the record of the rights (step 6) is missing.
getbrolls fetch --candidate "<ID>" --project /path/my-video

# fetch --reacquire · a plugin source that was already consumed (a purchase or a single-use quota).
getbrolls fetch --candidate "<ID>" --reacquire --project /path/my-video

# verify · checks that each file is intact and opens (hash and decoding).
getbrolls verify --project /path/my-video
```

Did a clip change or disappear? `verify` says which one, and `fetch` with its ID brings it back. A changed file may be your edit, so it is never lost: it stays next to the clip, with `-changed` in the name.

### 8 Deliver

```bash
# deliver --dry-run · shows how the delivery will look, without creating anything.
getbrolls deliver --dry-run --project /path/my-video

# deliver · organizes everything in entrega/, one folder per beat, with the cut, the contact sheet
#   and ORIGEM.md (source, creator, range and hash). Without a BRIEF, everything goes to 00-sem-beat/.
getbrolls deliver --project /path/my-video
```

The clips in `entrega/` are the same files as in `broll/` (hardlinks, no extra disk space), and they are created read-only. The contact sheet is a copy, so you can write notes on it. Do you want copies that you can edit there? Use `GB_DELIVERY_COPY=1` in `.env`.

Only an approved shot is delivered. If you ask for a change, or if the line or the range of the shot changes after you approve it, the cut stays in `broll/` but leaves `entrega/` until you approve the shot again.

What you create or edit inside `entrega/` is never deleted or overwritten. If you edited a clip or a contact sheet, `deliver` leaves everything of that clip as it was and tells you which file to move. If you wrote notes in an `ORIGEM.md`, it is kept as `ORIGEM-changed.md` and a new one is written.

## What goes where in the video folder

```text
my-video/
├── project.json          # the identity of the project (only in a project created with init)
├── ROTEIRO.md            # the script, if you use one
├── BRIEF.md              # the plan for the video
├── RULES.md              # the channel standard
├── aroll/                # your recordings, one per scene: c01.mp4, c03.mp4…
├── assets/               # components: marca, lettering, sfx, musica, imagem, composicao, outros
├── broll/                # ⭐ THE FINAL CLIPS: point your editor here
├── entrega/              # one folder per beat, to check and send to someone
│   └── 01-opening-rocket-launch/    # beat number, id and target (without a BRIEF: 00-sem-beat/)
│       ├── 01-opening-rocket-launch.mp4
│       ├── contact-sheet.jpg
│       └── ORIGEM.md
├── analysis/             # what is known about each media file (see Media analysis)
├── exports/              # editing projects generated by an exporter
└── brolls/               # backstage: you do not need to touch it
    ├── manifest.json     # the record of all the candidates
    ├── review.html       # the Storyboard
    ├── previews/         # GIFs and contact sheets
    ├── credits.md        # credits of everything that was used
    └── getbrolls.log     # a log of each step, to find errors
```

- **`broll/` is not `brolls/`.** `broll/` (no s) holds the final clips, checked by sha256: it is the one you use. `brolls/` (with s) is the backstage: manifest, previews, logs. Do not touch it.
- **2.5 project** (without `project.json`): the clips stay in `brolls/clips/` and everything stays as it is.
- **When each folder is created:** `aroll/` and `assets/` with `init` or `roteiro --action new`; `exports/` with the first `export`; `brolls/` always exists.
- **Outside the project,** in `~/.getbrolls` (`$GB_HOME`): runtime, plugins, clients, library and the `RULES.md` that applies to every video.

## Script: the video starts from the text

> **Experimental.** Only the `reels` genre (9:16) in this version. The starter text comes with Hook, Problem, Proof and CTA.

You write the video scene by scene in `ROTEIRO.md`: the line, what appears on screen and the layers (title, effect, music). After you review the text, getbrolls turns the scenes into beats in `BRIEF.md` and the collection goes on as usual. It is like writing the timeline tracks as text: V1 is the A-roll, V2 the B-roll, and the layers are titles, SFX and music.

```markdown
---
type: roteiro
genero: reels
tema: "Morning at the beach"
duracao_alvo_s: 30
---

## Hook
[A-ROLL]
I woke up and went straight to the sea.

## Problem
[BROLL: beach seen from above]
[SFX: whoosh]
Every day I missed the best light.

## Proof
[SPLIT: A-ROLL | waves breaking]
[LETTERING: "6 in the morning" | highlight]
Now I get there before the sun.

## CTA
[FULL: logo]
[MUSICA: soft-track]
Save this video and try it tomorrow.
```

- **Layout, one per scene:** `[A-ROLL]`, `[BROLL: target]`, `[SPLIT: left | right]`, `[FULL: target]` or `[UGC: description]`. `[BROLL]` and the B-roll side of a `[SPLIT]` become search beats; `[FULL: logo]` uses a component and does not become a search.
- **Layers, as many as you want:** `[LETTERING: "text" | style]`, `[SFX: name]`, `[MUSICA: name]`, `[COMP: name]`.
- **Time:** about 2.5 words per second; a scene with no line counts as 2 s. With `duracao_alvo_s` (the target duration, in seconds), `check` warns when you go over it.
- **The id of each scene** (`<!-- c01 -->` at the end of the title) is written by `sync`. You do not write it, and when you duplicate a scene, do not copy that comment.
- **The script is yours:** the agent can write a draft, but you review and approve the exact text. Did you change one word of a line, or a target? The review no longer counts, and you approve again.

```bash
# new · creates ROTEIRO.md with the starter text and the folders aroll/ and assets/.
#   Without RULES.md in the project, it creates one in the reels format. --force starts over (the current one becomes ROTEIRO.md.bak,
#   or ROTEIRO.md.<date>.bak when there is already a .bak).
getbrolls roteiro --action new --genero reels --tema "Morning at the beach" --project /path/my-video

# check · validates and shows the scene plan, the warnings and review.sha256. Read-only.
#   Starter text in braces ({the pain, in one sentence}) becomes the warning ROTEIRO_ESQUELETO.
getbrolls roteiro --action check --project /path/my-video

# init-brief · with the script in the project, the BRIEF starts in its format and with "beats": [].
getbrolls init-brief --project /path/my-video

# review · records that YOU reviewed this exact text. --expect is the review.sha256 from check.
getbrolls roteiro --action review --by "Your name" --channel chat --statement "go ahead" --expect <sha256> --project /path/my-video

# plan · shows what sync would change in BRIEF.md, without writing.
getbrolls roteiro --action plan --project /path/my-video

# sync · writes the scene ids in ROTEIRO.md and the cNN beats in BRIEF.md (first, it saves .sync.bak copies).
#   A new target in a beat that is already approved needs --confirm-target-change.
getbrolls roteiro --action sync --project /path/my-video

# brief --beat · the beat c02 with the search command ready to run. From here, collection as usual.
getbrolls brief --beat c02 --project /path/my-video

# assets · lists the components and says where a name resolves. Read-only.
getbrolls assets --action list --project /path/my-video
getbrolls assets --action where --kind sfx --name whoosh --project /path/my-video
```

Each component resolves in this order: project (`assets/<type>/`) → client folder → your personal library (`~/.getbrolls/assets/<type>/`). Music, SFX, image and brand files record their license in a `<name>.licenca.json` next to the file (`origem`, `licenca`, `credito`: origin, license, credit). Scene ids are never reused: a removed scene leaves its beat retired, with candidates and clips intact. The complete format is in the [GUIDE](GUIDE.md#script-and-components).

### From the script to the editing project

With the script reviewed and synced, `export` generates an editing project through an enabled **plugin exporter** (the SDK example is `exporter_example`, which generates a cut list in CSV).

```bash
# export --dry-run · shows the folder, the files and the media that would be written, without writing.
getbrolls export --to exporter_example --dry-run --project /path/my-video

# export · creates a new folder each time: exports/exporter_example/001/, then 002/…
getbrolls export --to exporter_example --project /path/my-video
```

- Each export is a new folder, and `LATEST` holds the number of the newest one. getbrolls never deletes or overwrites an export folder: what you edit in there is yours.
- Inside it is `getbrolls-plan.json`, the exact plan the exporter received.
- **The voice of each scene:** the recorded A-roll (`aroll/c01.mp4`) sets the duration of the scene. The word-by-word captions come from `aroll/c01.transcript.json` next to the video, if it exists; if not, from the transcript in `analysis/`; if not, from an estimate.
- Without an enabled exporter, or with a `BRIEF.md` that is out of date with the script, `export` refuses and says what to run.
- `export --to hyperframes` is refused (exit code `2`): export is only for plugin exporters. See [Take it to your editor](#take-it-to-your-editor).

## Clients and recipes

For people who produce for clients. Think of a kitchen: the **shelf** has the ingredients, the **recipe** says how to put them together, and the **script** is the order.

- **The shelf:** the client's folder holds brand, titles, SFX, music tracks, images and compositions, each file with its license next to it. Every video of that client sees this shelf.
- **The recipe:** the sealed format of a video that worked (scenes, screen layout, style and components), in a version that nobody changes by accident: `@1`, `@2`… It carries the format, not the content: licenses, approvals, A-roll and clips never go in.
- **What getbrolls does with recipes:** it finds them, lists them, checks that each file is intact and creates a new project from one. It does not seal recipes: in this version there is no command to create a new version.

```bash
# client add · creates <folder>/acme/ with client.json, assets/, recipes/ and projetos/
#   and registers the client in ~/.getbrolls/clients.json. --root is a folder that already exists.
getbrolls client --action add --slug acme --name "Acme" --root /path/Clients

# client list / show / remove · remove only unregisters; the folder stays.
getbrolls client --action list
getbrolls client --action show --slug acme

# recipe list · the recipe versions of the registered clients. Read-only.
getbrolls recipe --action list

# recipe show · one version, with the sha256 of each file and whether it is intact. Read-only.
getbrolls recipe --action show --ref acme.reels-split@1

# init --recipe · new project from the recipe: project.json, a draft ROTEIRO.md, components
#   and recipe.lock.json. It only runs when the recipe is intact.
getbrolls init --recipe reels-split@1 --client acme --tema "Launch" --project /path/Clients/acme/projetos/v02

# init --client --slug · new project, without a recipe, inside the client's folder.
getbrolls init --client acme --slug video-01
```

- A recipe lives in the client's folder, in `recipes/<slug>/<N>/`. Did you edit one of its files by hand? The version is no longer intact, and `recipe --action show` tells you.
- The license of the components does not go with them to the new project: the warning `LICENCE_NOT_TRANSFERRED` reminds you to record it.
- If a component of the recipe changes later, `status` and `export` warn you with `RECIPE_LOCK_DRIFT`.

## Memory: it learns from you

There are two memories. One lives inside the project and remembers the decisions of this video. The other lives on your machine and takes what worked to the next ones. Looking something up in the memory never approves a shot or clears rights.

```bash
# remember · saves a shot approved or rejected in this video, with the reason.
getbrolls remember --candidate "<ID>" --decision approved --reason "Shows the product in use" --by "Your name" --project /path/my-video
getbrolls remember --candidate "<ID>" --decision rejected --reason "Text on screen" --by "Your name" --project /path/my-video

# references · everything that was saved in this video.
getbrolls references --project /path/my-video

# learn · saves what applies to every video: a search that paid off (hit) or did not (miss),
#   a preference of yours, or a shot already saved with remember (--from-candidate, with --shot).
getbrolls learn --query "beach drone" --provider youtube --outcome hit --project /path/my-video
getbrolls learn --query "beach drone" --provider youtube --outcome hit --note "Morning drone footage works better" --project /path/my-video
getbrolls learn --preference "I prefer images with no text on screen" --by "Your name" --project /path/my-video
getbrolls learn --from-candidate "<ID>" --shot "<BEAT_ID>" --project /path/my-video

# library · looks things up in the library before you start to search in a new video project.
getbrolls library --search "beach" --project /path/new-video
```

The memory of the project lives in `brolls/references.json`; the library, in `~/.getbrolls/library/` (with `GB_HOME`, in `$GB_HOME/library/`). What you save from a client's project only appears in projects of the same client. `GB_LIBRARY=off` turns the library off.

## Media analysis: your footage becomes data

Each media file of the project gets an id computed from the bytes of the file (`media_id`). Rename it or move it to another folder, and the id stays the same; change one byte, and the id changes. This way, the analysis never points to the wrong file. It is like the metadata of the clip in the bin, but tied to the content.

```bash
# register · reads the media with ffprobe and writes analysis/media/<media_id>/media.json
#   (duration, frame size, fps, codecs). The role comes from the folder: aroll/, broll/, assets/musica/,
#   assets/sfx/. Use --role only when the folder does not say it.
getbrolls analysis --action register --path aroll/c01.mp4 --project /path/my-video

# list · the registered media and whether each one still matches its file. Read-only.
getbrolls analysis --action list --project /path/my-video

# check · checks the files in analysis/. Exits with code 1 when it finds a problem. Read-only.
getbrolls analysis --action check --project /path/my-video
```

In this version, getbrolls writes `index.json` and `media.json`. Transcript, scenes, silence, speakers, visual and markers have a published format and are written by plugins with permission to write in the project. `export` uses the transcript in `analysis/` for the captions. The formats are in [SCHEMAS.md](SCHEMAS.md#media-analysis-analysis).

## Queue: many Reels and TikToks without getting blocked

> Downloading 50 Reels at once is the fastest way to get blocked. The queue spaces out the downloads.
> Default: Instagram every 45–120 s, TikTok and YouTube every 15–40 s, at most 20 per hour and 60 per day.

```bash
# add · adds links to the queue. A repeated link is ignored.
getbrolls queue --action add --provider instagram --url "REEL_URL" --project /path/my-video

# next · the next link, if it is time. If not, "wait_seconds" says how long to wait.
getbrolls queue --action next --provider instagram --project /path/my-video

# mark · how the item went: --done, --failed or --skipped (with --reason).
getbrolls queue --action mark --id "<QUEUE_ID>" --done --project /path/my-video
getbrolls queue --action mark --id "<QUEUE_ID>" --failed --reason "Reason for the failure" --project /path/my-video

# status · how many are left, how many are done and whether it is paused or stopped.
getbrolls queue --action status --project /path/my-video

# resume · YOU decide it: say in the chat that access is back, and the agent runs it with your name and your exact words
#   (or run it yourself). AT is the "stopped.at" from status.
getbrolls queue --action resume --provider instagram --by "Your name" --phrase "Your exact words" --expect AT --project /path/my-video
```

A pacing limit (429) pauses the queue for a while. A login, a challenge, a CAPTCHA or an access refusal **stops** the queue of that source: waiting does not clear anything, and only `resume` lifts the stop.

## Plugins

> **Experimental:** the SDK contract (`sdk_api` 1) may change in a minor version.

A plugin adds a search source, a download route, a command of its own or an exporter to getbrolls. It is not the Claude Code plugin: it extends getbrolls itself. No plugin turns itself on, and if its code changes it stops until you review it.

**Where they come from.** In the repository, `plugins/bridges/` holds the official bridges (today, the HyperFrames one) and `plugins/getbrolls/` holds the official plugins made for getbrolls (none today). `plugins/community/` is the place for community plugins, which arrive through a marketplace, and `plugins/examples/` has the models to copy. On your machine, every installed plugin lives in a single folder: `$GB_HOME/plugins/` (default `~/.getbrolls/plugins/`).

**Installing always takes two steps:**

```bash
getbrolls plugins --action install --source <plugin folder or git URL>
getbrolls plugins --action install --source <plugin folder or git URL> --yes --expect <sha256 from the preview>
```

The first one only shows the manifest, the permissions, the origin and the content `sha256`. After you read the code and the permissions, the second one installs and enables it.

```bash
# list · the installed plugins, with state and origin. The official bridges are listed apart.
#   States: disabled · enabled · suspended · invalid · incompatible
getbrolls plugins --action list

# install from a git repository · --commit pins a sha; --subdir points to the folder inside the repository.
getbrolls plugins --action install --source "https://example.org/my-plugins.git" --subdir "plugins/demo"

# enable / disable · turns on or off a plugin that is already in the folder. enable shows the manifest
#   first; with --yes, it turns it on. A suspended plugin (the folder changed) needs --yes --expect <sha256>.
getbrolls plugins --action enable --id "<id>"
getbrolls plugins --action enable --id "<id>" --yes
getbrolls plugins --action disable --id "<id>"

# update · compares with the origin recorded at install; confirm with --yes --expect: the sha256 from the preview
#   or, for a marketplace plugin, the `expect` from the preview (the ready-made command is in `next`; with a new permission, the sha256 is refused).
getbrolls plugins --action update --id "<id>"

# remove · in two steps; the data in plugin-data/ stays.
getbrolls plugins --action remove --id "<id>"
getbrolls plugins --action remove --id "<id>" --yes

# x · runs a command that an enabled plugin adds. It only reads the project, except for analysis/ when the plugin has
#   that permission.
getbrolls x --list
getbrolls x pasta_local recentes --arg limite=5 --project /path/my-video
```

**Marketplaces.** A marketplace is a git repository with an index (`getbrolls-marketplace.json`), pinned to a commit. Anyone can publish one. The label (`tier`) of each plugin is what the owner of the index declares, not a verification.

```bash
getbrolls plugins --action marketplace-add --source "<marketplace-git-url>"
getbrolls plugins --action marketplace-list
getbrolls plugins --action search --query "stock"
getbrolls plugins --action install --id "<id>@<marketplace>"
getbrolls plugins --action install --id "<id>@<marketplace>" --yes --expect "<expect from the preview>"
getbrolls plugins --action marketplace-update --marketplace "<name>"
getbrolls plugins --action marketplace-remove --marketplace "<name>"
```

`search` reads only the cached indexes, with no network. `marketplace-update` does not update any plugin: use `update`.

When you `install` from a marketplace, the preview brings `expect`, the value to confirm, and `next`, the ready-made confirmation command. Plugin without permissions: `expect` is the content `sha256` itself. Plugin with permissions (listed in `permissions_added`): `expect` is another value, which binds the content to the permissions, and the `sha256` alone is refused.

- A local plugin is not verified by anyone: getbrolls only checks that the content is what you approved. A folder copied by hand into `$GB_HOME/plugins/` stays `disabled` until you run `enable`.
- A local plugin with the id of a bridge or of an official plugin is refused.
- **There is no sandbox:** a plugin runs with your permissions. Install only what you have reviewed.

Want to create one? `getbrolls plugins --action new --id my_exporter --kind exporter --path <folder>` generates a minimal plugin that already passes the test (`--kind`: `provider`, `route`, `command` or `exporter`), and `plugins --action check --path <folder>/my_exporter` validates it by **running** its code. The short path is in the [plugin quickstart](PLUGIN_DEV_QUICKSTART.md); the reference is in the [SDK](SDK.md).

## Take it to your editor

getbrolls collects, shows the preview and delivers the clips with their origin and conditions of use. Assembly and rendering happen in your editor.

**Any editor (Premiere, DaVinci, Final Cut, CapCut…).** You do not need any bridge. Run `fetch` and `verify`: the approved clips land in `broll/` (`brolls/clips/` in a 2.5 project). In the editor, import that folder. To send the clips to someone or to check them beat by beat, use `entrega/`, where each clip comes with its `ORIGEM.md` (source, creator, time range and use).

**HyperFrames.** HyperFrames itself assembles and renders the video. The HyperFrames bridge (`plugins/bridges/hyperframes`) only hands off between the two: getbrolls does not export a HyperFrames timeline, and that is by design. The bridge ships in the package, checked by sha256, and you can see its version and state with:

```bash
getbrolls environment --action list
```

To turn it off, use `GB_PLUGINS=off` or `plugins = []` in the profile. What it is, in detail: [README of the bridge](../plugins/bridges/hyperframes/README.md).

**A plugin exporter.** Once the script is reviewed, `export --to <exporter>` generates the editor project that the plugin knows how to build, in a new folder. See [From the script to the editing project](#from-the-script-to-the-editing-project).

## Workspace profile

A `getbrolls.toml` in the workspace folder pins folders, executables and plugins for whoever works there, with no script to set environment variables:

```toml
requires = ">=2.6,<3"                           # getbrolls version that this workspace accepts
home = "/path/outside-the-repository/.getbrolls" # the GB_HOME of this workspace
cache_dir = ".cache/getbrolls"
plugins = []                                     # ceiling: only these plugins can apply ([] = none)

[tools]                                          # absolute paths only
ffmpeg = "/usr/local/bin/ffmpeg"
ffprobe = "/usr/local/bin/ffprobe"
```

The profile can point to executables, so it applies only after you trust it, in two steps:

```bash
getbrolls profile --action trust
getbrolls profile --action trust --yes --expect <sha256>
getbrolls profile --action show
getbrolls profile --action untrust
```

The first one shows what it would pin and the `sha256`; the second one confirms. Edited the file? You must trust it again. `show` lists each field with its value and where it came from. The precedence is flag > environment (and `.env`) > profile > default. In a shared repository, put `home` outside it. The complete rules: [GUIDE](GUIDE.md#workspace-profile-getbrollstoml) and [SECURITY](SECURITY.md#getbrollstoml-profile).

## Help

```bash
# Lists all the commands
getbrolls --help

# Shows the version, the Python and where the data comes from: getbrolls 2.6.7 (Python 3.12.4; data: wheel)
# (in a clone, its script says data: checkout)
getbrolls --version

# Shows everything a command accepts (replace "search" with any other)
getbrolls search --help

# Describes in JSON all the commands, flags, what is read-only, exit codes and plugin commands.
# It does not need a project and writes nothing.
getbrolls capabilities --json
```

## How to read the answer

Every command answers in **JSON**. Think of it as a **render report**: organized text that says what happened. Three fields cover almost everything.

```json
{
  "summary": {
    "line": "Collected the final cut of nasa:abc in clips/64dc88a686458b50-r1.mp4."
  }
}
```

- **`summary.line`**, in the commands of the path from `init` to `deliver` and in `status` and `export`, is one sentence in English that says what just happened (in the example, `clips/` is the name in the record: in a project created with `init`, the file is in `broll/`). **If you read only one thing, read this one.**
- In **`status`**, **`summary.do`** gives the next step: `command` (the ready-made command), `why` (the reason) and `blocking_human` (`true` when the next step depends on **you**).
- **Got an error?** The message goes to stderr, as one JSON line, with `error` (what happened) and `error_code` (the type); in a terminal, a usage error comes out as plain text. A traceback is never printed: the details are in `brolls/diagnostics.jsonl` (without a project, in `~/.getbrolls/diagnostics.jsonl`).

**Exit code** (the number the terminal keeps after each command):

| Code | Meaning |
|---|---|
| `0` | It worked |
| `1` | Operation or data error: wrong ID, missing approval, unreachable link. With `LOCKED`, another command is using the project: wait and try again |
| `2` | Usage error: a mistyped command or flag. When there is a similar name, it comes with "Did you mean: …?" |
| `3` | Internal error (bug). Open an issue with the `type` and the `traceback` of that run, copied from the `diagnostics.jsonl` that the message names. Issues are public and that file keeps names, titles and lines of the script: never attach it whole, and take those out of what you copy |
| `4` | An installation prerequisite is missing (ffmpeg, yt-dlp, data files). Run `getbrolls setup` |
| `130` | Interrupted with Ctrl+C (`serve` in the foreground ends with `0`) |

> Up to 2.5, an operation or data error also exited with `2`. A script that tested `$? -eq 2` for those errors must now test `1`.

The complete contract (stdout and stderr, every `error_code`, the warnings, `--yes`/`--expect`) is in [CLI_CONTRACT.md](CLI_CONTRACT.md). The formats of the files it writes are in [SCHEMAS.md](SCHEMAS.md).

## The files you edit

Two files in the project folder keep your choices. Both are Markdown with **one JSON block inside**. **Edit only the JSON block.**

### BRIEF.md: the B-roll plan for this video

Created by `init-brief` or by the interview of `/get-brolls:get-brolls-brief`.

```json
{
  "version": 1,
  "video": {
    "title": "Name of the video",
    "objective": "What the video has to prove to whoever watches it",
    "delivery": { "format": "reels", "duration_s": null, "platform": null }
  },
  "rights": { "posture": "per_item_evidence", "stock_allowed": false },
  "defaults": {
    "allowed_sources": ["youtube", "commons", "nasa"],
    "intent": "literal",
    "duration_hint_s": 4,
    "stock": false
  },
  "beats": [
    {
      "id": "opening",
      "narration": "The exact line for this beat",
      "target": "What must appear on screen",
      "queries": [],
      "blocked_reason": null
    }
  ]
}
```

| Field | What you put in it |
|---|---|
| `video.title` / `video.objective` | **Required.** Name of the video and what it must show |
| `delivery.format` | `reels` (9:16), `horizontal` (16:9) or `native` |
| `rights.posture` | `per_item_evidence` (rights one by one) or `user_declaration` (you take responsibility for everything) |
| `stock_allowed` | `true` allows Pexels and Pixabay. Default: `false` (real sources first) |
| `defaults` | What applies to every beat: sources, `intent`, suggested duration |
| `intent` | `literal` (the exact thing mentioned) or `illustrative` (a generic idea) |
| `beats[].id` | Short name of the beat: lowercase letters, numbers and hyphens. Example: `opening` |
| `beats[].target` | **Required.** What must appear on screen |
| `beats[].queries` | Searches that already worked. The first one becomes the suggested search |
| `beats[].blocked_reason` | The beat depends on something only you have. The tool does not search for it until you delete this |

With a script, the `cNN` beats come from `roteiro --action sync`: do not write those by hand. After you edit, run `brief --validate`. The complete format: [BRIEF.md](BRIEF.md).

### RULES.md: the standard for your channel

Created by `init-rules`. It applies to the whole project.

```json
{
  "version": 1,
  "video_format": "native",
  "preferred_providers": {
    "literal": ["youtube", "commons", "nasa"],
    "illustrative": ["pexels", "pixabay"]
  },
  "blocked_domains": [],
  "copyright": {
    "mode": "per_item_evidence",
    "responsible_person": null,
    "declaration": null
  }
}
```

| Field | What you put in it |
|---|---|
| `video_format` | `native`, `reels` or `horizontal` |
| `preferred_providers` | The order of the sources for a literal search and for an illustrative search |
| `blocked_domains` | Sites that can never be used. Example: `["example.com"]` |
| `copyright.mode` | `per_item_evidence` or `user_declaration` |
| `responsible_person` / `declaration` | Your name and the sentence of your declaration, if you use `user_declaration` |

> **Want one rule for every project?** Create `~/.getbrolls/RULES.md`. The order is: global → file in `GB_RULES_FILE` → the project's RULES. For a single value, the last one wins; for a list, the layers add up. `copyright` applies only in the project's RULES. Details: [RULES.md](RULES.md).

### .env: tool settings

Optional. It lives in `~/.getbrolls/.env`. Copy [`.env.example`](../.env.example) and remove the `#` only from the line you want to change. The complete list of the `GB_*` variables is in [CLI_CONTRACT.md](CLI_CONTRACT.md#environment-variables).

**Which `.env` applies** (only one is read, they are never merged): `--env-file`, then `GB_ENV_FILE`, then the `.env` in the installation folder (clone or plugin) and, last, `$GB_HOME/.env`. If there are two, the first one applies and every command warns with `ENV_FILE_SHADOWED`. Set `GB_HOME` in the terminal environment; `GB_ENV_FILE` and `GB_PROFILE` inside a `.env` are refused.

```bash
# Keys of the stock libraries (free on their sites)
PEXELS_API_KEY=your_key
PIXABAY_API_KEY=your_key

# Preview: gif (default) or static (still images only)
GB_PREVIEW_MODE=gif

# GIF width in pixels (160 to 720; default 360). Raise it to see small text
GB_GIF_WIDTH=480

# Delivery with independent copies, which you can edit in entrega/
GB_DELIVERY_COPY=1

# How much detail goes to brolls/getbrolls.log: DEBUG, INFO (default), WARNING, ERROR, off
GB_LOG_LEVEL=INFO
```

## Automation

Since every answer is JSON, you can **chain commands in a script**. Think of a **Photoshop action**: you build it once and run it whenever you want. You will need `jq`, which reads JSON in the terminal (on a Mac, `brew install jq`).

**Get the ID without copying it by hand:**

```bash
ID=$(getbrolls search --provider nasa --query "Artemis launch" --media video --limit 1 --project /path/my-video | jq -r '.items[0].id')
getbrolls preview --candidate "$ID" --start 0 --end 4 --project /path/my-video
```

**Ask what the next step is:**

```bash
getbrolls status --project /path/my-video | jq -r '.summary.line, .summary.do.command'
```

**Search for all the beats at once** (in a file `search_beats.sh`, run with `bash search_beats.sh`):

```bash
#!/bin/bash
set -e   # stops at the first command that fails
PROJECT="/path/my-video"
getbrolls search --provider youtube --query "rocket launch" --limit 5 --shot "opening" --project "$PROJECT"
getbrolls search --provider nasa --query "Artemis crew" --limit 5 --shot "crew" --project "$PROJECT"
getbrolls status --project "$PROJECT" | jq -r '.summary.line'
```

> **What to NEVER automate:** the approval and the rights. `approve` and `permit` record **your decision**. A script that approves everything by itself takes away exactly the lock that protects your video.

## Got an error?

| What happened | What to do |
|---|---|
| `getbrolls: command not found` | With the package installed, run `uv tool update-shell` (or `pipx ensurepath`) and open a new terminal. In a clone or in the plugin there is no `getbrolls`: the command is the installation's own script |
| A tool is missing | Run `getbrolls doctor`, then `getbrolls setup` |
| `fetch` refused | You still have to approve (step 5) or record the rights (step 6) |
| Empty search | Fewer words, in the language of the video |
| "is over the preview limit" | A preview accepts up to 10 s by default (GB_PREVIEW_MAX_SECONDS, up to 30) |
| I saved in the Storyboard and nothing happened | Run `import-review` |
| My choices are not in the Storyboard | Open it in the same browser and with the same link as before (`localhost` and `127.0.0.1` are two different links). What you saved shows in any of them |
| The Storyboard downloaded a file | Run `import-review --file` with that file (`getbrolls-review-<date>-<time>.json`) |
| I do not know where I left off | Run `status` |
| `LOCKED` | Another command is using the project. Wait and try again |
| `jq` is not found | `brew install jq` (Mac) |
| Strange error | Look at the last lines of `brolls/getbrolls.log`. Commands without a project (`plugins`, `client`, `recipe`, `profile`, `setup`) write to `~/.getbrolls/logs/getbrolls.log` |

## Frequently asked questions

**Does getbrolls edit or render my video?** No. It finds the source, shows the preview, waits for your approval and delivers the clips with their origin on record. Assembly and rendering belong to your editor (or to HyperFrames).

**Do I need an API key or a login?** Not to start. YouTube, TikTok, Commons and NASA work without a key. Pexels and Pixabay each need that library's key and are used only when you ask for stock. Instagram goes through the browser you authorize, with your session.

**Does getbrolls check the license for me?** No. It records the decision and the origin; you are responsible for the use. Even with `--preset`, check the video's page.

**Can I search by keyword on Instagram and TikTok?** No. For both you need the URL of the post, found in the browser. If the site asks for a login or shows a challenge, getbrolls reports the real error instead of working around it.

**Which folder do I take to the editor: `broll/` or `entrega/`?** `broll/`. `entrega/` is renumbered when the order of the beats changes: use it to check or to send to someone.

**My project is from 2.5. Do I need to migrate?** No. Without `project.json`, it stays as it is. If you want the new layout, `migrate --action plan` shows what would change. A project in the new layout needs getbrolls 2.6 or newer.

**Is the getbrolls plugin the Claude Code plugin?** No. The Claude Code one brings the `/get-brolls:…` shortcuts to the chat. The getbrolls one extends the program itself and is in `~/.getbrolls/plugins/`.

## Reinstall

Reinstalling does not touch your projects. Install again by the same route you used:

- **Terminal command:** `uv tool install --reinstall --python 3.13 getbrolls` (with pipx, `pipx install --force --python python3 getbrolls`; pipx does not download Python by itself and uses the `python3` in `PATH`, and with `--force` it keeps the Python of the environment that already exists; on Windows, use `--python 3.13` instead, which pipx finds through `py`). The command brings the latest version from PyPI and also works if you installed from Git.
- **Update to the latest version:** `uv tool upgrade getbrolls` (with pipx, `pipx upgrade getbrolls`). An installation made from Git does not see PyPI: `uv tool upgrade getbrolls` and a plain `uv tool install getbrolls` leave it on the version it had; use the reinstall command above. Do not pin the version (`getbrolls==<version>`): `uv tool` keeps the pin and `uv tool upgrade` does not move past it.
- **Claude Code plugin:** `/plugin marketplace remove engenheirodevideo`, then `/plugin marketplace add engenheirodevideo/get-brolls#v2.6.7` and `/plugin install get-brolls@engenheirodevideo`.
- **Skill (clone):** the clone stays on the tag, with no branch to pull. Clone again into a new folder with `git clone --branch v2.6.7 --depth 1 https://github.com/engenheirodevideo/get-brolls.git`, copy it to the skills folder and run the installer for your system.

Then run `setup` again (what is already in place is not redone) and check with `doctor`.

To remove getbrolls instead, and the folders it leaves behind, see [Uninstall](GUIDE.md#uninstall).

---

Complete reference: [GUIDE.md](GUIDE.md) · Brief format: [BRIEF.md](BRIEF.md) · Rules: [RULES.md](RULES.md) · CLI contract: [CLI_CONTRACT.md](CLI_CONTRACT.md) · File formats: [SCHEMAS.md](SCHEMAS.md) · Plugins: [SDK.md](SDK.md)
