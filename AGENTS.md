---
type: instructions
status: current
created: 2026-09-15
updated: 2026-12-27
tags: [get-brolls, documentation]
---

# Instructions for agents: getbrolls

## Repository map

This file is the central index for agents and contributors: everything an agent has to find is routed below. Each topic has a single destination; do not repeat the instruction here or at the destination.

| I need to | Destination |
|---|---|
| Operate the skill (collect, preview, review, deliver) | [SKILL.md](SKILL.md): operating contract and canonical source. In the Claude Code plugin, the skill that is discovered is the mirror [skills/get-brolls/SKILL.md](skills/get-brolls/SKILL.md). |
| Install in Codex | Clone the repository, hide the two plugin folders as [README](README.md#as-a-skill-codex-claude-code-and-other-agents) shows, present it through [agents/openai.yaml](agents/openai.yaml) and call it with `$get-brolls`. |
| Install in Claude Code as a skill | Clone the repository into the agent's skills folder and call it with `/get-brolls`. |
| Install in Claude Code as a plugin | `/plugin marketplace add engenheirodevideo/get-brolls#v2.6.6` and `/plugin install get-brolls@engenheirodevideo`, call it with `/get-brolls:get-brolls` and set up the environment with [`/get-brolls:get-brolls-setup`](commands/get-brolls-setup.md). |
| Install in Gemini CLI | [GEMINI.md](GEMINI.md): the `@` import snippet that the person adds to their own `GEMINI.md`. |
| Documentation index, by audience (users and technical reference) | [docs/README.md](docs/README.md) |
| Operating guide (installation, sources, browser, Storyboard, `status`) | [GUIDE.md](docs/GUIDE.md) |
| Manual + tutorial for people who are new (commands explained, JSON output, automation) | [MANUAL.md](docs/MANUAL.md) ([Portuguese](docs/MANUAL.pt-BR.md)) |
| CLI contract for scripts and agents (stdout/stderr, exit and error codes, warnings, deprecation; `getbrolls capabilities --json` lists the commands, flags and codes of this installation) | [CLI_CONTRACT.md](docs/CLI_CONTRACT.md) |
| File formats (schemas, versions, project layouts, logs, reserved names) | [SCHEMAS.md](docs/SCHEMAS.md) |
| Create plugins (sources, routes, commands, presets) with the SDK | [PLUGIN_DEV_QUICKSTART.md](docs/PLUGIN_DEV_QUICKSTART.md) for the short path · [SDK.md](docs/SDK.md) for the full reference |
| Quality, real evidence and known limits | [QUALITY.md](docs/QUALITY.md) |
| Measure editorial quality (blind tests) | [eval/README.md](eval/README.md): method, rubric and corpus; run a case with [`/get-brolls:get-brolls-eval`](commands/get-brolls-eval.md). |
| Change the code (tests, lint, types, coverage, dependencies) | [DEVELOPMENT.md](docs/DEVELOPMENT.md) |
| Publish a version, or react to a bad one | [RELEASING.md](docs/RELEASING.md) |
| Take part (issues, suggestions, forks and plugins; no outside code) | [CONTRIBUTING.md](CONTRIBUTING.md) · [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) |
| What changed in each version, and the short map for AI agents | [CHANGELOG.md](CHANGELOG.md) · [llms.txt](llms.txt) |
| Security, egress and private data | [SECURITY.md](docs/SECURITY.md) |
| License | [LICENSE](LICENSE) (AGPL-3.0-only), [NOTICE](NOTICE), [PLUGIN_EXCEPTION.md](PLUGIN_EXCEPTION.md), [TRADEMARKS.md](TRADEMARKS.md), [THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). |
| Product overview and first use | [README.md](README.md) · [README.pt-BR.md](README.pt-BR.md) (Portuguese); the essentials in [Spanish](README.es.md), [Japanese](README.ja.md), [Korean](README.ko.md), [Chinese](README.zh-CN.md), [Russian](README.ru.md) and [Vietnamese](README.vi.md) |
| Editorial rules and project configuration | [RULES.md](docs/RULES.md) · [.env.example](.env.example) ([Portuguese](.env.example.pt-BR)) |

The routers for each agent ([CLAUDE.md](CLAUDE.md) and [GEMINI.md](GEMINI.md)) point to this map; the maintenance rules of the repository are still in the sections below.

## Scope and entry point

This folder holds the product **GET B-ROLLS — ENGENHEIRO DE VÍDEO**: skill, CLI, utilities, review interface and documentation. Read [SKILL](SKILL.md) to run a collection and [GUIDE](docs/GUIDE.md#installation) to set up the environment. No other repository is needed.

Use the skill folder as the base for scripts and an explicit `--project` for the collection. Outside this folder, run the CLI by its absolute path. Do not write projects or media inside the skill source.

## Product contracts

- YouTube searches and downloads with yt-dlp/FFmpeg, **without a YouTube API key**. Pexels/Pixabay use only their own optional keys.
- Instagram keeps the flow browser/Playwright → video and audio of the same Reel → temporary configs → the getbrolls collector → FFmpeg/ffprobe. Read the [Instagram](docs/GUIDE.md#instagram-browserplaywright-two-streams-and-mp4) section. Use the signed-in browser that the person names, when it is available. The script does not capture the browser by itself.
- TikTok uses the full URL found in the browser and yt-dlp. Do not say that the CLI has a global keyword search.
- A named literal source has priority when the line mentions a person, product or fact. Prefer 1080p when available; confirm the real dimensions, with no upscaling to fake quality.
- `preview` may download working media before the editorial decision. `--reference-only` is an explicit choice. `fetch` publishes the final cut after the human decision is made and the conditions of use are on record.
- Do not invent a line, creator, license or approval. `approve` records an explicit decision that was already received. Keep origin, hash, range and context; relevant changes invalidate the review.
- The Bash helpers use the YouTube VIDEO_ID and do not write to the ledger automatically. They are optional on macOS/Linux; on native Windows, use the equivalent commands of the main CLI. Import the results of the helpers into the common flow when you need the record/review.

## Dependencies and private files

Distribute instructions, commands and this repository's own code. Whoever receives it installs the official libraries as [GUIDE](docs/GUIDE.md#installation) describes. Never copy `.venv/`, `.tools/`, `node_modules/`, libraries, external executables or browser profiles into the distribution source.

Do not write keys, cookies, signed URLs, CDN configs, originals or client projects in examples, public logs or documentation. Keep the Instagram pairs in a private folder of the project; reports show the public source and the technical result, without a CDN signature. Pexels/Pixabay credentials belong in the user's environment or in the private `.env`.

Public issues, PRs and comments on GitHub report only the technical side: symptom, evidence `file:line`, proposal, effort. Never include personal stories, names of third parties, local paths (`/Users/...`, `/private/tmp/...`), session transcripts or details of the reporter's environment.

Run commands of the same project one at a time. Keep originals, events and the journal. If the state was written and the page failed, run `review` again; do not delete the project to get around an error.

## Maintenance

- New code follows [`docs/CODE_STYLE.md`](docs/CODE_STYLE.md) (Google Python Style Guide, adapted: stdlib, 120 columns, one-line docstring in English, suppression only on the line and with a reason). Code, comments, docstrings and documentation are in English; the same guide lists where Portuguese stays.
- The executable version comes from `scripts/getbrolls/__init__.py`. The root `SKILL.md` is the canonical source; the mirror in `skills/get-brolls/SKILL.md` is **generated**, never edited by hand: `python3 scripts/gen_skill_mirror.py` writes the mirror (`--check` compares and exits with 1 if they differ). That generator, not manual syncing, keeps `description` identical and the same content with `${CLAUDE_PLUGIN_ROOT}` paths; CI and `scripts/check.sh`/`check.ps1` run `--check`.
- Every JSON that getbrolls writes to disk as data has a schema in `schemas/`; the version comes from the schema (`getbrolls.sdk.schemas.version`). To change the format, raise the version in the schema and describe the new format in [`docs/SCHEMAS.md`](docs/SCHEMAS.md); `tests/test_schema_registry.py` checks it.
- Update the matching section of `docs/GUIDE.md` together with the code of the route you change. The guide is the only operating reference of the product.
- Fix the cause and add a regression test when there is a bug. Do not write tests that require removing an existing capability.
- `status` is read-only (the complete list is in [`docs/CLI_CONTRACT.md`](docs/CLI_CONTRACT.md)): it opens the ledger with `recover=False`, does not create the `brolls/` tree and does not take the exclusive lock of the project. When you change it, keep that contract: it does not recover anything pending, sync formats or write in order to report. Commands that write are still serialized by the lock.
- A `GB_*_PATH` pin is a promise, not a suggestion: resolve it to an absolute path and fail naming the variable and the path, instead of going back to discovery. The exception is `doctor`, which turns the invalid pin into an item of `summary.missing` so that it can go on with the diagnosis.
- Use synthetic media and mocks in automated tests. Network runs stay outside the source and record the public URL, version used, result, dimensions/duration and limits.
- A new exit code, `error_code` or warning goes in together with its line in [`docs/CLI_CONTRACT.md`](docs/CLI_CONTRACT.md); a new file or schema, in [`docs/SCHEMAS.md`](docs/SCHEMAS.md). The tests check both against the code.
- Validate documented commands with `--help`, and validate relative links. Operating documents that use front matter keep `type`, `status`, `created`, `updated` and `tags`; in SKILL these fields are in `metadata`.

## Verification

```sh
bash scripts/install.sh --check
python3 scripts/gb.py doctor
python3 -m unittest discover -s tests -v
```

In the installed package, `getbrolls doctor` and `getbrolls setup --check` do the work of `python3 scripts/gb.py doctor`; `doctor` exits with `4` when something is missing, and the package's `.env` is `$GB_HOME/.env`. The product name in prose is "getbrolls" (CLI and package); the skill is still `get-brolls`. A procedure that works from the installation folder (after `install.sh`/`install.ps1`, the copied skill, the plugin) checks with the script in that folder, never with the `getbrolls` on the PATH; what goes into the project (`BRIEF.md`, `RULES.md`, `EXPORT.md`, the Storyboard) names the subcommand without a prefix. `tests/test_command_name.py` checks both.

In Windows PowerShell, replace the first command with `powershell -ExecutionPolicy RemoteSigned -File scripts/install.ps1 -Check` and use `python` in the next two.

`--check` validates the installer's prerequisites; it does not install libraries or test the session/network. `doctor` reports availability; `doctor --live` makes limited searches/refreshes and may use quota. None of them replaces a test of acquisition, preview and decoding for the source you changed.

Keep local tests, real runs and checks of the agent's native discovery apart. Do not turn a URL/session failure into a claim that the platform is permanently unavailable.
