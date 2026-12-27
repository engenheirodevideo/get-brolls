---
type: documentation
status: current
created: 2026-12-27
updated: 2026-12-27
tags: [get-brolls, documentation]
---

# Changelog

What changed for the people who use GET B-ROLLS, newest version first. The files of each version are in the [releases](https://github.com/engenheirodevideo/get-brolls/releases).

## 2.6.6 (2026-12-27)

### Changed

- **Everything in English.** The messages of the command, the Storyboard, the skill, the guides and the file templates are now in English. The README and the manual keep a Portuguese version, and projects made in Portuguese still open.
- **Outside code.** The project no longer takes pull requests from other people. Issues, suggestions, forks and plugins are welcome, as [CONTRIBUTING](CONTRIBUTING.md) explains.

### Added

- `llms.txt`, a short map of the project for AI agents, this changelog and `CITATION.cff`.
- [DEVELOPMENT](docs/DEVELOPMENT.md), with the steps to test and check a fork.
- How to uninstall, in the README and in the guide, and how to report a vulnerability, at the top of [SECURITY](docs/SECURITY.md).
- A warning when an imported file is HDR, whose colors the preview does not convert.

### Fixed

- **Vertical videos come in full size.** Shorts and other vertical videos now arrive in up to 1080x1920. They used to stop at a smaller version. Landscape videos stay as they were, and the original language still wins over a dubbed version.
- **NASA videos come in 1080p.** They used to come in 720p even when the archive had the larger file.
- **Instagram stops when Instagram asks.** A 401, 403 or 429 from its servers over HTTP/2 did not stop the batch or the queue.
- When Wikimedia Commons is too busy to answer, the search says so. It used to say that nothing was found, and the plan stopped looking there.
- YouTube works again where it failed now and then: `setup` installs yt-dlp 2026.12.12 and EJS 0.9.0.
- The plugin no longer downloads a second copy of Playwright (18 MB) into its own folder, and an update of getbrolls alone no longer asks for a new `setup` of the browser tools.
- `doctor`, `setup --check`, `setup --where`, the Playwright launchers and the YouTube helpers now name and run the same yt-dlp and the same Playwright CLI. The helpers respect `GB_YTDLP_PATH`, an installation that stopped halfway no longer counts as ready, and `setup --check` reports a profile that asks for another version.
- The installer ends with an error when `setup` could not install something, even if the tool is also on the `PATH`.
- In a clone or in the plugin, `setup` with a Python outside the range says how to fix the `python3` that is really used.
- The texts and the diagram agree on the folder of the editor: import from `broll/`; `entrega/` is to check and to send.
- **SDR before HDR.** When a source has both, the SDR version comes, and the preview shows the right colors.
- A source with an odd width or height is now cut. It used to pass the preview and the approval and then always fail in `fetch`.
- An own video that moved, or whose project folder was renamed, is reconnected by running `resolve --file` again with the new path. The approval stays, and `preview` and `fetch` say what to run.
- `deliver` works in projects with 100 beats or more.
- A vertical video or photo from a phone is registered as vertical.
- A clip cut from an MPEG file, as cameras and DVDs record (`.ts`, `.mts`, `.m2ts`, `.m2t`, `.mpg`, `.vob` and similar), keeps the start of the range. `fetch` used to refuse it.
- When you change FFmpeg, the answer about `drawtext` is read again. The old one used to stay until you deleted a file.
- A `.tif` file is registered as an image, and HEIC and AVIF photos are refused with the advice to convert them.
- **Storyboard:** the reason for a refused save shows on phones, a double click on a card counts once, a comment written after a decision survives **Undo**, the keyboard focus follows the shot, and saving twice from the same tab works.
- `import-review` skips only the shots that cannot take the decision, and its summary names them.
- `yt-dlp` can use Node even when an old Deno is installed.
- A broken image or video is refused when it is imported, not later in the flow.
- The installers stop with a clear message on a Python above 3.14, and no longer report a missing `drawtext` when FFmpeg has it.
- The `npx getbrolls` launcher recognizes the project folder in any letter case.
- A shot in English such as "man still walking" or "footprints in the sand" searches for a video, not for an image.
- `inspect` of a file of yours no longer reads the page in `--source-url`, which could fail or bring another duration.
- `search --provider` with a source that does not exist says so and lists the ones that do.
- A profile with its own `home` works after a marketplace is added.
- `init-rules --force` gives a clear message when the json block of `RULES.md` is a list or has a typing mistake.
- `status` says that approvals are lost only when there are any, and `deliver --dry-run` no longer says that it removed a link.
- `x --list` shows the help sentence of each plugin command.
- The `ORIGEM.md` of each clip no longer names `brolls/` as the folder of the originals, which are in `broll/` in current projects.

### Security

- The npm package is published by the release workflow, with its provenance, like the one on PyPI. [SECURITY](docs/SECURITY.md#check-where-a-package-came-from) shows how to check both.
- CI looks for secrets in every commit before a merge, and `scripts/pre-push.sh` refuses a push of a commit that did not pass the checks. The repository, its workflows and its environments hold no token.
- A release now waits for the tests of its commit on macOS, Windows and Linux, and [RELEASING](docs/RELEASING.md) says how a version goes out and how a bad one is taken back.
- A profile with its own `home` refuses a `marketplaces.json` that is a link or that other users can write, as it already did with `plugins.json`. The program no longer writes these files with permission for the group.
- `urllib3` 2.8.1, `idna` 3.22 and `pip` 26.3.1 in the managed runtime.
- The text that comes from a source is always written as text in the credits and in the delivery files, and never becomes a link or an image.
- Hostile captions, descriptions and answers from a site no longer slow the command down.
- A program in the current folder with the name of a tool (ffmpeg, yt-dlp, node, git) is never run in place of the one on the `PATH`: Windows looks there first, and an empty entry of the `PATH` did the same elsewhere.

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
