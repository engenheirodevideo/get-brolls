---
type: documentation
status: current
created: 2026-12-27
updated: 2026-12-29
tags: [get-brolls, documentation]
---

# Changelog

What changed for the people who use GET B-ROLLS, newest version first. The files of each version are in the [releases](https://github.com/engenheirodevideo/get-brolls/releases).

## 2.6.7 (2026-12-29)

This version changes how `deliver` tells your files from its own. A file that you changed, swapped or linked in `entrega/` is named, and stays there until you move it, also in a folder made by an earlier version. Only when that folder was made by 2.6.5 or older and has no `ORIGEM.md` any more, nothing says which clip was where, and swapped clips go back to their places.

### Changed

- **The contact sheet in `entrega/` is always a copy.** You can write notes on it, and they no longer reach the preview of the project. When a sheet from an earlier version has notes, `deliver` names it and waits until you move it: the next `preview` used to lose them. When nothing on record can show a note, as in a delivery made of symbolic links, the sheet becomes a copy, and `deliver` names it before a new preview takes its place. A sheet that an interrupted `deliver` of 2.6.6 left is treated the same way, or named at once when its preview has no GIF. Versions up to 2.6.2 left no record of the sheet, so after a new `preview` such a sheet is named even without notes.
- **The title of a Wikimedia Commons file is its name**, without `File:` and without the extension. The link and the credits still go to the page of the file. An item that you already have shows the clean title too, and its approval and the name of its delivered folder stay.
- `status` counts as delivered and verified only the shots whose approval still holds, as `deliver` does.
- For whoever develops a fork: the check that comes before a push also runs the tests on Python 3.11, with the coverage targets.

### Added

- Short README pages in Spanish, Japanese, Korean, Chinese, Russian and Vietnamese.
- `preview` and `fetch` warn when a photo comes smaller than the source said, or when the largest version is over the download limit and a smaller one was used. It used to happen without a word.
- When `import-review` records nothing, its error has the whole `skipped` list, with the reason of each shot.

### Fixed: delivery

- `deliver` keeps what you put in `entrega/` also when it holds a clip of the project: two files that you swapped, one copied over another, or a link in the place of a file. It names each one and finishes the rest. This also holds for a link that you put there before a new `fetch`, and when you wrote in the `ORIGEM.md` next to the file, or removed it.
- A beat folder that you replaced by a link or by a file gets nothing, wherever the link leads, and the message names it. A folder or a pipe that has the name of a clip or of a contact sheet is named too.
- A beat folder that you duplicated inside `entrega/` under another name keeps all its files, also when the folder had what a killed `deliver` left. Its texts and contact sheets used to be removed. A folder of yours that has a copy of a clip keeps it too.
- A download that is still running, or another `.part` or `.tmp` of yours, stays as it is, whatever its name. One goes away only when a `deliver` that was killed left it there. The name says so, when it is one that only `deliver` gives and is next to a file that it was placing, and so does the content: the beginning of a clip or of a preview of the project, or a text that nobody changed.
- When a beat gets another name and a file of yours stays in its earlier folder, the next runs still know which of the other files are theirs, also after you reject the shot, take the beat out of the script or remove the `ORIGEM.md`. The same goes for a contact sheet with your notes when the new preview has another extension: each run names it until you move it.
- A beat folder that you cannot read or write in, new or earlier, is named, and the rest of the delivery is finished and recorded. It used to stop everything.
- A clip or a contact sheet that has to leave `entrega/` and that the system does not let `deliver` delete makes the command fail, with the name and the reason. It used to be only a warning. A text is still only a warning.
- A file that is locked, or open in a program on Windows, and that has to give way, is named before anything changes, in `deliver --dry-run` too, and in `status` when there is something to deliver. It used to be found halfway, and `status` asked for the same `deliver` again.
- When the original clip or preview is locked in the Finder, the copy in `entrega/` is not. `deliver` used to fail without end, and each run left one more unfinished file. The next run takes those away.
- A clip that you changed in `entrega/` through its link to the original gets the same advice in every run, `verify` and then `fetch`. The second run used to ask you to move the file. The contact sheet with your notes next to such a clip is named in each run too, and so is a good copy of it that is still in the earlier folder of the beat.
- When you reject a shot whose delivered clip you edited, or one of a project that you moved, `status` says so right away. It used to say that all was done until the next `deliver`.
- A beat folder or a file that you renamed only in upper or lower case is still the one of `deliver`, on a disk that ignores the case. `status` used to ask for the same `deliver` without end.
- A file that goes away while `deliver` is checking it stops only that clip, and not the whole delivery.
- A file of yours with the name of the clip and another extension, such as `.mov` or `.srt`, stays in the folder, and the clip next to it can still leave. So does a contact sheet that you saved in another format, such as `.png`. When you took the `.jpg` away, each `deliver` used to stop at your file. Now only a new cut of that clip asks you to move it.
- `status` and `brief` work when a rejected clip is in a folder that you cannot open.
- When only the target of a beat changed in `BRIEF.md`, `status` asks for the `deliver` that gives the folder its new name. It used to say that all was done.
- `deliver --dry-run` says which `ORIGEM.md` or `README.md` with your notes will get another name, and when an interrupted write is not counted yet.
- When the original of a delivered clip is no longer in the project, `deliver` says that the file may be the only copy, and never suggests deleting it, also when you wrote in its `ORIGEM.md` or removed that file. The same goes for a clip or a contact sheet when the project has only a link to the file in `entrega/`: that file used to be deleted, and now the message asks you to move it to the place of the link.
- A photo that is not the one you approved is left out of `deliver` and `export`, and `status` names the `fetch` that collects the right one.
- `deliver` saves which files it is going to put in `entrega/` before the first one goes in. When a run is killed, the next one recognizes these files, also if the script, the clip or the preview changed in between, and `status` asks for it. They used to be taken for yours. If the record cannot be saved, no clip and no contact sheet goes in.
- A file that you save in the place of a clip or of a contact sheet while `deliver` runs stays there, and is named. That includes a file saved while `deliver` clears an earlier beat folder.
- When a clip of the project changed, only that shot has to be checked again. The shot that was going to take its name in `entrega/` lost its check too.
- On a disk that ignores upper and lower case, a clip collected again as `.MP4` instead of `.mp4` stays in the delivery, under the new name.
- A project delivered with symbolic links can be moved or copied without false conflicts, and a `deliver` that was interrupted there leaves no temporary link behind. A clip that is collected again there, and then in another cut, is no false conflict either.
- `export` names each clip that it leaves out, with the reason, and shows the warnings that came before it.
- When a file of yours is in the way of `deliver`, `status` says which one and what to do. It used to ask for the same `deliver` again, or to say that all was done.
- `fetch` says that the file is gone when a folder or a pipe is in its place. It used to wait for the pipe without end.
- What a killed `deliver` left in the project is deleted by the next one, or by a later one when the system does not let it go yet. So is an empty beat folder.
- `status` says `fetch` only when `fetch` can collect the shot. If the file that you gave was moved or edited, it asks you about it, after showing you what the file has now, when you have not seen it. If the downloaded file is gone, as in a project folder that you moved, the step is `preview`, which downloads it again.
- The same goes for a shot that you have not seen yet, and for one that you asked to change: `status` names a `preview` only when its file is there as it was recorded, and otherwise asks you about it.

### Fixed: search and sources

- When a source asks for a pause, GET B-ROLLS waits at least that long, up to 60 seconds. For a longer pause it stops and says how long to wait. A source that was not available used to be asked again after half a second.
- A download or a page that the source refuses for now says how long to wait. The message used to show a piece of the error page.
- An answer that arrives cut short is asked for again, and a web page that arrives cut short is refused. The page used to be read as if it were whole.
- `fetch` compares the copy of a photo with the file that you approved, also when the file changes during the copy.

### Fixed: the Storyboard and the messages

- Every answer on the card of the Storyboard, and every label of the gallery, starts with a capital letter.
- The size and the length of a clip leave the record together with it. The export of a corrected photo could take those of the old video.
- The same warning is shown once, and the warnings of `export` are always text.
- A name in the manifest that no page can show, such as one with a line break or a `%`, is refused with the record and the field. A name with spaces or accents works in every page.
- An id, a date or a digest that ends in a hidden line break is no longer accepted.

### Security

- `npx getbrolls` starts the program with a `PATH` without the npm folders of the project, the current folder and relative entries. A tool that only the project has is never used in place of yours.
- The release tests, signs and publishes in separate jobs: a job that runs the tests or installs tools can only read.
- A weekly check looks for published advisories about the pinned versions, and for a yt-dlp that is more than 60 days behind the newest release.

## 2.6.6 (2026-12-28)

A Storyboard page made by an earlier version keeps its old script until you run `review` once in the project. In an older project where `scan` ran on a video from the internet after you approved it, `deliver` asks you to approve that shot once more.

### Changed

- **Everything in English.** The messages of the command, the Storyboard, the skill, the guides and the file templates are now in English. The README and the manual keep a Portuguese version, and projects made in Portuguese still open.
- **Outside code.** The project no longer takes pull requests from other people. Issues, suggestions, forks and plugins are welcome, as [CONTRIBUTING](CONTRIBUTING.md) explains.
- `permit` refuses `--evidence` together with a declaration. It used to keep the declaration and lose the conditions without a word.
- A suggested command that still has a place to fill in, such as `NAME` or `REAL_EVIDENCE`, is refused. It could be recorded as an approval, or as conditions of use, that nobody gave.

### Added

- `llms.txt`, a short map of the project for AI agents, this changelog and `CITATION.cff`.
- [DEVELOPMENT](docs/DEVELOPMENT.md), with the steps to test and check a fork.
- How to uninstall, in the README and in the guide, and how to report a vulnerability, at the top of [SECURITY](docs/SECURITY.md).
- `resolve --url` accepts `--creator NAME`, for a page that does not say who made the clip. `preview` and `permit` warn when nobody is named.
- Warnings when an imported file is HDR, whose colors the preview does not convert, when a post has only sound, and when the content of a file is not what its name says.

### Fixed: the Storyboard and your decisions

- The page shows what was already decided in the chat, also a rejection, and saving it changes only the shots that you decided there. The words, name and date of every other decision stay as they were.
- `import-review` counts and signs only the decisions made on the page, and approves only shots that have a preview, as `approve` does. It skips only the shots that cannot take the decision, and names them with the reason.
- An old decisions file cannot bring a shot back after you rejected it again, or after its line, its reason or its range changed, even when the same words came back. Importing the same file twice says that it is already on record.
- A rejection made in the chat keeps nothing of the old approval in the record of the shot. The history (`events.jsonl`) keeps what was replaced.
- `scan` no longer ends the approval of a shot.
- A change request written on the page is the next step in `status`, with the shot, your words and the command to run. `approve --all` leaves those shots out, and a request that you typed but did not confirm is never lost.
- A change request with a link moves on: first the link is recorded, then the preview of the new shot, then the old one leaves. A new video format keeps the change requests and the comments that you wrote.
- The Storyboard can be open in more than one tab or browser. When the same shot was decided differently in two of them, the page shows both and you choose.
- A choice that you changed on the page after you saved, and that was not imported, is shown next to the one on record. It used to disappear without a word.
- Undo keeps the comment that you wrote after a decision, a double click on a card counts once, the keyboard focus follows the shot, and saving twice from the same tab works.
- What stops a save stands out in red and shows on phones too. Each decisions file that the page downloads has the date and the time in its name.
- Long text without spaces no longer makes the page or its PDF wider than the paper. On a narrow phone with wide letters, the buttons at the top stay side by side and leave room for the shot.
- `serve` goes back to the last port of the project, so the choices that you had not saved are still there. The port is kept in your own folder of getbrolls, so a project that came from somebody else does not choose the address. A project folder that moved starts at the usual port. `serve --background` leaves nothing running when the start fails.
- When the page says that your choices are saved, `import-review` can read them. A page with too much text to save says so, and downloads the file instead.

### Fixed: the clip that you approved is the clip that you get

- **Vertical videos come in full size.** Shorts and other vertical videos now arrive in up to 1080x1920. They used to stop at a smaller version. Landscape videos stay as they were, and the original language still wins over a dubbed version.
- A video that YouTube refuses (HTTP 403) is asked for again, up to three times. YouTube refuses some visits and accepts the next one, even with a current yt-dlp, and the download used to stop at the first refusal.
- **SDR before HDR.** When a source has both, the SDR version comes, and the preview shows the right colors.
- A range from a camera, DVD, TV, AVI or FLV file (`.mts`, `.ts`, `.mpg`, `.vob` and similar) keeps its start, whatever the name of the file is. The preview, the scan and the clip show the same moment, also when the sound starts before the picture.
- A clip whose picture does not cover the approved range, or stops in the middle, is refused and says why. It could be delivered without its start.
- Each cell of the contact sheet and of the scan shows the picture that is on screen at the time written on it, at any frame rate and up to the end of the file. A range of a slide show, a screen recording or a video with a variable frame rate brings only its own pictures, never the one before or after it.
- A source with an odd width or height is now cut. It used to pass the preview and the approval and then always fail in `fetch`.
- In a file with two videos, the previews and the clip use the same one. The preview could show one and the clip the other.
- A recording that does not say how long it is, such as one made by a browser, is measured when you import it. The scan works, and a range past the end of the file is refused.
- An MP4 or MOV that was trimmed without converting it again can be cut from its first second.
- A vertical video or photo from a phone is registered as vertical, and previews of DVD and camera files keep their proportion.
- A broken photo or video, or one that was cut short, is refused when it is imported, with a plain sentence. So is a file whose end is empty, as in an interrupted download.
- A song with a cover is no longer imported as a video, and a GIF of one picture is refused with what to do.
- The preview of a transparent logo has a grey background, so a dark one no longer disappears.
- Previews work in a project whose folder has a `%` in its name, for videos and for photos, with FFmpeg 8 too.
- The preview of a very short range works with FFmpeg 8 and 9.0. It used to fail when the GIF had no picture.
- The type of a file comes from its content. Photos named `.jfif`, `.jif`, `.jpe` or `.tif` are photos; HEIC, AVIF and camera RAW are refused with what to do. A file that an earlier version recorded with the wrong type is corrected when you import it again, and its approval is asked for again.
- A range shorter than two frames is refused with the shortest length that works, and a range over a damaged part of a video says so, in the previews and in the cut, with every version of FFmpeg.
- What a killed `preview`, `inspect` or `fetch` left in the project is deleted by the next one.

### Fixed: delivery and credits

- `deliver` works in projects with 100 beats or more, and each clip leaves with its own contact sheet and its own `ORIGEM.md`.
- **What you edit in `entrega/` is never deleted or overwritten.** An edited clip or contact sheet is named as a conflict. An `ORIGEM.md` or `README.md` with your notes is kept as `ORIGEM-changed.md` or `README-changed.md`. Your own files stay, even when their names look like the ones that `deliver` uses.
- The clip, the contact sheet and the credits of a shot change together. If one of them cannot be replaced, because it is open in another program for example, the earlier set stays whole and the other clips are delivered.
- `deliver` and `export` take only the exact clip that was collected. If the file changed, the message names the command that brings the clip back, and your changed file is kept.
- On Windows, a clip that was already delivered can be collected again. Moving the earlier file aside used to fail with "permission denied".
- A shot with a change request, or with a new narration after the approval, leaves the delivery until you approve it again. The collected clip stays in the project.
- `status` asks for `deliver` while `entrega/` still holds the clip of a shot that you rejected, or of a part that left the script. It used to say that all was done.
- A shot that was rejected and then approved again can be collected and delivered, and its clip is used again only if it was cut from the same source file.
- A `fetch` that was interrupted never overwrites a file that you put in the place of the clip. When a new preview gets a different source file for the same range, `fetch` cuts the clip again.
- When the clip in the project is damaged or missing, `deliver` says that the file in `entrega/` is the good copy and how to put the clip back. `verify` and `status` name the one command that brings a clip back.
- A clip that you cut again after `deliver` shows as not delivered until you run `deliver` again.
- The `README.md` of the delivery counts only the clips that are in the folder.
- An own video that moved, or whose project folder was renamed, is reconnected by running `resolve --file` again with the new path. The approval stays.
- When your own video changes after you approved it, `status` asks what to do with the old version instead of repeating a `fetch` that always failed.
- `credits.md` gives the real path of each clip, and running `permit` twice no longer repeats a sentence.
- NASA items are credited to the author that the archive names, with the NASA center beside it, and an “N/A” of the archive is not a name. The card of the Storyboard shows the credit once. An Instagram Reel brings the name of who posted it, and a TikTok clip the `@handle` of the account.
- The license address of Commons files published with `http://` is no longer missing.
- The texts and the diagram agree on the folder of the editor: import from `broll/`; `entrega/` is to check and to send.

### Fixed: search and sources

- **NASA videos come in 1080p.** They used to come in 720p even when the archive had the larger file.
- **Instagram stops when Instagram asks.** A 401, 403 or 429 from its servers over HTTP/2 did not stop the batch or the queue.
- YouTube works again where it failed now and then: `setup` installs yt-dlp 2026.12.12 and EJS 0.9.0. When yt-dlp is out of date, the message names the command that updates it.
- When Instagram, TikTok or YouTube asks for a login, the message says so and what you can do by hand. It never suggests passing cookies.
- When Wikimedia Commons is too busy to answer, the search says so. It used to say that nothing was found, and the plan stopped looking there. Its Ogg videos (`.ogv`) are accepted.
- "Man still walking", "footprints in the sand", "woman holding a photo" or "video only, no photos" search for a video, not for an image.
- A search that brings only shots that you already rejected counts as an empty one, so the next step moves on to another source.
- `inspect` and the library look for the topic of your words, and `inspect` of a file of yours no longer reads the page in `--source-url`.
- `search --provider` with a source that does not exist lists the ones that do, and a missing Pexels or Pixabay key says where to put it.
- A page that does not open says why: certificate, refused connection or time.

### Fixed: the next step and the messages

- `status` chooses the next step shot by shot, with a command that runs as written, from any folder. It asks you what to do with a shot that RULES.md blocks, and to fill in BRIEF.md while it still has the example text.
- `status` shows you the candidate of a part of the video that has no approved shot before it says that all is done. After a still reference of a video on your computer, it asks for the moving preview.
- A suggested command works when a line of the script starts with a hyphen or with an equal sign, and when the folder of the project or of getbrolls has a name such as `Basic course` or `cash$`.
- The message about a `getbrolls.toml` that is not trusted yet names the file in its commands, so they run from any folder.
- A typing mistake in the json block of `BRIEF.md` or `RULES.md` is named by its line.
- A record of the manifest whose clip path is not a file name is refused with its name, before anything changes in `entrega/`.
- `status` says that approvals are lost only when there are any, and `deliver --dry-run` no longer says that it removed a link.
- A damaged file of the project is named in the message, with what to do next, and so is a folder that cannot be read. An empty folder and a locked one are no longer the same thing.
- A full disk or a missing permission is reported as that, and no longer as a broken video or a bug.
- When a file that you typed is missing, the message names it as you typed it. `import-review --file` accepts `~` in quotes.
- A command with its output closed, or read only in part (`--help | head`), ends quietly. Ctrl+C in the middle of a write says that the next command finishes it.
- A file saved by Notepad with a BOM is accepted: `getbrolls.toml`, `project.json`, the decisions, and the manifests and settings of plugins.
- `client --action remove` shows the name of the client, `x --list` shows the help sentence of each plugin command, and `roteiro` gives the same line number everywhere.
- `init-rules --force` gives a clear message when the json block of `RULES.md` is a list or has a typing mistake.

### Fixed: installation

- `doctor`, `setup --check`, `setup --where`, the Playwright launchers and the YouTube helpers now name and run the same yt-dlp and the same Playwright CLI, and respect `GB_YTDLP_PATH`. An installation that stopped halfway no longer counts as ready.
- A Python outside 3.11 to 3.14 is the first item that `doctor` and `setup --check` report, with the command that fixes it. They used to say that everything was ready. In a clone or in the plugin, `setup` says how to fix the `python3` that is really used.
- A wrong `GB_FFMPEG_PATH`, `GB_FFPROBE_PATH`, `GB_YTDLP_PATH` or `GB_VENV_PATH` says what is wrong, and `doctor` tells you to correct or remove the variable.
- `doctor` gives the install command of your system only, and the installer ends with an error when `setup` could not install something.
- When you change FFmpeg, the answer about `drawtext` is read again, and the installers no longer report it as missing when FFmpeg has it.
- The plugin no longer downloads a second copy of Playwright (18 MB) into its own folder, and an update of getbrolls alone no longer asks for a new `setup` of the browser tools.
- yt-dlp can use Node even when an old Deno is installed.
- The `npx getbrolls` launcher recognizes the project folder in any letter case.
- A profile with its own `home` works after a marketplace is added.

### Security

- The npm package is published by the release workflow, with its provenance, like the one on PyPI. [SECURITY](docs/SECURITY.md#check-where-a-package-came-from) shows how to check both.
- CI looks for secrets in every commit before a merge, and `scripts/pre-push.sh` refuses a push of a commit that did not pass the checks. The repository, its workflows and its environments hold no token.
- A release now waits for the tests of its commit on macOS, Windows and Linux, and [RELEASING](docs/RELEASING.md) says how a version goes out and how a bad one is taken back.
- The text of a project or of a page cannot become a command in the terminal where you paste a suggested line. On Windows, what PowerShell, cmd or Git Bash could read inside the quotes never goes into it.
- A project that came from somebody else cannot make getbrolls read, write, rename or delete files outside its own folders. `deliver` refuses a clip that is a link, or that has no recorded sha256, as `export` does.
- A title or a name can no longer hide characters or turn its text around to look like another one. The text of a source or of the brief never becomes a link or an image in the credits and in the delivery files.
- Hostile captions, descriptions, images and answers from a site no longer slow the command down or use up the memory. The same is true for a broken GIF.
- A program in the current folder with the name of a tool (ffmpeg, yt-dlp, node, git) is never run in place of the one on the `PATH`: Windows looks there first, and an empty entry of the `PATH` did the same elsewhere.
- A profile with its own `home` refuses a `marketplaces.json` that is a link or that other users can write, as it already did with `plugins.json`. The program no longer writes these files with permission for the group.
- A bug report asks only for the type and the traceback of the error, never for the whole diagnostics file.
- `urllib3` 2.8.1, `idna` 3.22 and `pip` 26.3.1 in the managed runtime.

## 2.6.5 (2026-12-27)

### Added

- **Assembled scene in the Storyboard.** `resolve --context-image` takes a frame of the person, and every shot shows the B-roll on top and the person below, in 9:16. No video is rendered or changed.
- **One bar to review:** previous, reject, ask for changes, approve and next stay in the same place, on desktop and on phones.
- **Decisions in the gallery**, with the same three buttons on every card.
- **README in English.** The Portuguese page is `README.pt-BR.md`.

### Changed

- A decision opens the next pending shot, the last decision can be undone, and the top bar shows the progress.

### Fixed

- Previous, next and the shot selector stopped working halfway through a change of shot.
- Pages with many pictures could lose some of them when opened through `serve`.

## 2.6.4 (2026-12-20)

### Added

- **Installation from PyPI**, with `uv tool install` or `pipx install`.
- **`npx getbrolls`**, an npm launcher that runs the Python package of the same version through `uvx`.
- The `get-brolls` command, beside `getbrolls`.

### Fixed

- `setup` refuses a Python outside 3.11 to 3.14 before it builds the runtime.

## 2.6.3 (2026-12-16)

The first version of the 2.6 line published on GitHub.

### Added

- **A terminal command.** GET B-ROLLS installs as `getbrolls`, with `setup` and `doctor`.
- **The video starts from the script**, written scene by scene in a `ROTEIRO.md` (experimental, vertical reels only).
- **Projects with `project.json`**, and folders for recordings, assets, final clips and analysis.
- **Clients and recipes**, media analysis, and plugins installed in two steps and pinned by sha256.
- Direct `.m3u8` and `.mp4` links, and pages with an embedded player, in `resolve --url`.
- `capabilities --json`, which describes the commands and the exit codes to agents.
