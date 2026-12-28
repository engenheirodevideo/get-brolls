---
type: documentation
status: current
created: 2026-11-06
updated: 2026-11-06
tags: [get-brolls, documentation, index]
---

# getbrolls documentation

Two audiences, two lists. If you use getbrolls, start with the first one; if you write plugins, automate the CLI or change the code, go to the second.

## For users

| Document | Purpose |
|---|---|
| [MANUAL.md](MANUAL.md) | Manual and tutorial: first B-roll in 5 minutes, the eight steps with each command explained, script, clients and recipes, memory, media analysis, plugins, how to read the answer and what to do when something fails. Also [in Portuguese](MANUAL.pt-BR.md). |
| [GUIDE.md](GUIDE.md) | Full guide: installation and runtime, workspace profile, sources, browser, Instagram, project folders and Storyboard. |
| [BRIEF.md](BRIEF.md) | The template for a video's B-roll plan. |
| [RULES.md](RULES.md) | The template for the channel rules: format, preferred sources, blocked sites and rights. |
| [`.env.example`](../.env.example) | All configuration variables, with comments. Also [in Portuguese](../.env.example.pt-BR). |

## Technical reference

| Document | Purpose |
|---|---|
| [PLUGIN_DEV_QUICKSTART.md](PLUGIN_DEV_QUICKSTART.md) | The short path to create, test and install a plugin. |
| [SDK.md](SDK.md) | The SDK reference: manifest, sources, routes, commands, exporters, resolvers, installation, marketplaces and trust. |
| [CLI_CONTRACT.md](CLI_CONTRACT.md) | CLI contract for scripts and agents: stdout and stderr, exit codes, `error_code`, warnings, `GB_*` variables and deprecation. |
| [SCHEMAS.md](SCHEMAS.md) | The format of each file that getbrolls writes, with the version and the project layout. |
| [SECURITY.md](SECURITY.md) | Where the data goes, network, profile, official and third-party plugins, and how to report a vulnerability. |
| [QUALITY.md](QUALITY.md) | Quality gates, real runs and known limits. |
| [CODE_STYLE.md](CODE_STYLE.md) | The code style. |
| [DEVELOPMENT.md](DEVELOPMENT.md) | Tests, lint, coverage and dependencies, for the maintainer and for forks. |
| [RELEASING.md](RELEASING.md) | How a version is published, the settings it depends on, and what to do when a release or an account goes wrong. |
| [CONTRIBUTING.md](../CONTRIBUTING.md) · [CHANGELOG.md](../CHANGELOG.md) · [AGENTS.md](../AGENTS.md) | What is welcome from outside, what changed in each version, and the repository map for agents. |
