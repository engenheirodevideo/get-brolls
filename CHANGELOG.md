---
type: documentation
status: current
created: 2026-12-27
updated: 2026-12-27
tags: [get-brolls, documentation]
---

# Changelog

What changed for the people who use GET B-ROLLS, newest version first. The files of each version are in the [releases](https://github.com/engenheirodevideo/get-brolls/releases).

## Unreleased

### Changed

- **Everything in English.** The messages of the command, the Storyboard, the skill, the guides and the file templates are now in English. The README and the manual keep a Portuguese version, and projects made in Portuguese still open.
- **Outside code.** The project no longer takes pull requests from other people. Issues, suggestions, forks and plugins are welcome, as [CONTRIBUTING](CONTRIBUTING.md) explains.

### Added

- `llms.txt`, a short map of the project for AI agents, this changelog and `CITATION.cff`.
- [DEVELOPMENT](docs/DEVELOPMENT.md), with the steps to test and check a fork.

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
