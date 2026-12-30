---
type: documentation
status: current
created: 2026-09-15
updated: 2026-12-28
tags: [get-brolls, guide, installation, providers, storyboard]
---

# getbrolls: full guide

This is the single operating manual of **GET B-ROLLS — ENGENHEIRO DE VÍDEO**: installation, updates, compatibility, editorial workflow, sources, plugins, project folders, script, clients, browser, Instagram and Storyboard. For your first use, start with the [manual and tutorial](MANUAL.md).

## Quick navigation

- [Installation](#installation)
- [Compatibility](#compatibility)
- [Editorial workflow](#editorial-workflow)
- [Workspace profile](#workspace-profile-getbrollstoml)
- [Project status and progress](#project-status-and-progress)
- [Supporting commands](#supporting-commands)
- [Sources and transports](#sources-and-transports)
- [Plugins](#plugins)
- [Asset types](#asset-types-and-formats)
- [Script and components](#script-and-components)
- [Clients and recipes](#clients-and-recipes)
- [Browser capture](#capture-news-and-pages-in-the-browser)
- [Instagram](#instagram-browserplaywright-two-streams-and-mp4)
- [Storyboard](#storyboard)
- [Appendix: legacy utilities](#appendix-legacy-utilities)

<a id="instalação"></a>

## Installation

Install the whole stack before you run the installer: Python 3.11 to 3.14 (recommended: 3.13 or 3.14), FFmpeg/ffprobe with libfreetype (`drawtext`), Node 22+ with npm/npx, curl and Git. The README has the command for each system. `doctor` confirms with `ready: true` (it depends only on an empty `summary.missing`) and, with the whole stack, `contact_sheet.labels: true`. That one is optional: without libfreetype or a TrueType font, `ready` stays `true` and only the contact sheet comes out without numbers and timecodes.

### Dependencies by capability

| Component | Needed for |
|---|---|
| Python 3.11 to 3.14 | CLI and Instagram pair collector |
| FFmpeg and ffprobe, executable | Preview, cuts, video+audio and validation |
| yt-dlp with the `default` extras (includes EJS) | YouTube search and download from social URLs |
| Node 22+ | Playwright CLI and the yt-dlp EJS; Deno 2.3+ is an alternative for the EJS runtime only |
| Node/npm/npx + Playwright CLI + browser | Capture of Instagram streams and inspection in the browser |
| curl | Downloading the two captured Instagram streams |
| Bash and awk | Only the optional helpers in `scripts/getbrolls/tools/youtube/`; the main CLI does not depend on them |
| FFmpeg with `drawtext` (libfreetype) + a DejaVu, Liberation or Arial font | Number on each cell and banner (title, ID, time range) in the contact sheet of the CLI and of the Bash helpers; use `GB_FONT_FILE` to point to another TrueType font. Without `drawtext`, the sheet comes out without labels and the Storyboard prints the list of frame times; `doctor` shows the state in `contact_sheet` |

The minimum versions in the table are about compatibility, not security: keep Node on the latest patch of a supported LTS line, and Deno on its latest release.

### Install as a package

Besides the checkout and the plugin, getbrolls installs as a command: `uv tool install --python 3.13 getbrolls` (or `pipx install --python python3 getbrolls`), followed by `getbrolls setup` and `getbrolls doctor`. To just try it, without installing the command permanently, `npx getbrolls <command>` needs only `uvx` (it comes with `uv`) on the `PATH`: `uvx` downloads the package and caches it and, if it is missing, also downloads Python; `setup` keeps the runtime in `$GB_HOME`, so the next calls find it, but for daily use prefer the installation above. `--python 3.13` picks a Python in the validated range, 3.11 to 3.14, and `uv` downloads that Python if it is missing; pipx does not download a Python by itself and uses the `python3` on the `PATH`, which must be in the range (on Windows, use `--python 3.13` instead, which pipx finds through `py`). `uv tool` and `pipx` install the package in an isolated environment, with its own Python: the global Python cannot import `getbrolls` or `getbrolls.instagram_pairs`. To run a module, use the Python of that environment, which `doctor` shows in `install.cli.argv[0]` (with `jq`: `getbrolls doctor | jq -r '.install.cli.argv[0]'`), for example `"<that path>" -P -m getbrolls.instagram_pairs --help` (in PowerShell, the line starts with `&`). The examples in this guide use the `getbrolls …` command. In a clone, without installing the package, `python3 scripts/gb.py …` runs the same commands (on Windows, `python scripts/gb.py …`; from another folder, use the absolute path of `scripts/gb.py`). In the Claude Code plugin nothing changes: the agent runs the CLI from the plugin root. The package has no checkout `.env`: use `$GB_HOME/.env`. The runtime (yt-dlp and Playwright) lives in `$GB_RUNTIME_DIR` or, when that is not set, in `$GB_HOME/runtime/<dependency version>/`.

`getbrolls setup` installs that runtime and asks no questions:

- **yt-dlp:** a venv created with the Python that runs getbrolls, with the pinned `requirements.txt`, in `.venv/`.
- **Playwright CLI:** `npm ci --ignore-scripts` from the pinned `package.json` and `package-lock.json` in `assets/playwright/`, in `.tools/`; it needs Node 22+ and npm on the `PATH` (without them, this part is left out, with an installation hint).
- **Where:** each part in its own folder, `$GB_HOME/runtime/<version>/`, with the version computed from the dependency files of that part; with `GB_RUNTIME_DIR`, both go to that folder. `getbrolls setup --where` shows the paths and which one is in use, and installs nothing.
- **System:** FFmpeg, ffprobe, curl and Node are only checked, and you get the command for your operating system (`brew install ffmpeg`, `sudo apt install ffmpeg`, `winget install Gyan.FFmpeg`).
- **Idempotent:** running it again does not redo what is ready; an interrupted installation is redone the next time. It never touches the project or the installation folder.
- **After you update getbrolls, run `getbrolls setup` again:** only the part whose dependency version changed is installed. `getbrolls setup --upgrade ytdlp` updates yt-dlp beyond the pinned version.
- **Output:** progress on stderr, JSON on stdout; code `0` when ready, `4` if something is still missing. `getbrolls setup --check` only checks, with the same required items as `doctor` (yt-dlp, Playwright CLI, FFmpeg, ffprobe, curl, Node, npx and the data files); the `ready` of the two matches.
- **Secrets:** the environment of the steps does not carry `*_API_KEY`, `*_TOKEN` or `*_SECRET`, with one exception: `npm ci` receives `NPM_TOKEN`, which the `.npmrc` of a private registry usually reads.
- **A broken venv rebuilds itself.** The venv only counts as ready if its Python still exists and imports yt-dlp (`python -I -c "import yt_dlp"`, with a short timeout). If the system Python was removed or updated, `setup` rebuilds the venv, and `setup --check`/`doctor` report yt-dlp as missing, even with another yt-dlp on the `PATH`.
- **Which yt-dlp is used:** the one from the `GB_YTDLP_PATH` pin, then the one in the venv (the runtime venv or `GB_VENV_PATH`), then the one on the `PATH`. The Playwright CLI follows the same order: the runtime, then the `PATH`. In `setup --check`, `steps[ytdlp].found` is the one in use and `source` says where it came from (`env`, `venv` or `path`).
- **`--upgrade ytdlp`:** `upgrade.status` is `upgraded` (yt-dlp, yt-dlp-ejs or both changed), `unchanged` (pip finished with the same versions, with the reason in `upgrade.warnings`; it exits with `0`) or `failed`. On failure, the venv is rebuilt at the pinned version and `setup` exits with `1`; if not even that works, the venv is removed and `setup` exits with `4`. `doctor` accepts the yt-dlp version that this command recorded and the recorded version of yt-dlp-ejs. If the marker does not record EJS, as in markers written by earlier versions, the installed EJS is accepted while the installed yt-dlp is the recorded one; otherwise, the original EJS pin applies. If any version differs from the pinned or recorded one, `doctor` reports `stale`, and `getbrolls setup` rebuilds the venv with the pinned versions. A venv that `--upgrade ytdlp` updated is not `stale`: `getbrolls setup` answers `already` and keeps the newer yt-dlp. **To go back to the pinned yt-dlp,** delete the `.venv` folder that `getbrolls setup --where venv` shows and run `getbrolls setup`.
- **`--where`** shows where each part is and which one is in use, and installs nothing (`--where venv` or `--where tools` for just one). `in_use.executable` is the program that runs, and `in_use.path` is the runtime folder it came from, or `null` when it comes from a pin or from the `PATH`. A folder that cannot be seen has `exists: null` and `problem` (`sem_permissao`, no permission, or `ilegivel`, unreadable); one that exists but does not open has `exists: true` and `problem: "sem_permissao"`.
- **Python out of range:** below 3.11, `scripts/gb.py` and the installers stop with "getbrolls needs Python 3.11 or newer; you have X.Y" and code `4`. Above 3.14, the installers and `setup` also stop, and `doctor` and `setup --check` show `python` as the first missing item, with the command that fixes it: a clone or a plugin needs a `python3` from 3.11 to 3.14 first on the `PATH`, and the package needs a reinstall with one of them.
- **Two `setup` runs at the same time:** the second one stops with `error_code: "LOCKED"` and code `1`. The `runtime/<version>` folder can never be a link: `setup` refuses it.
- **Windows:** the commands suggested by the tool (`summary.do.command`) use `python` and double quotes. They run when pasted into PowerShell, cmd and Git Bash. With one exception: when neither `getbrolls` nor the `python` that runs it is on the `PATH`, the command starts with the full path of that Python in quotes, and PowerShell needs `& ` before it. Those three read some characters even inside the quotes (`"`, a backtick, `$` before a name, `!` before a word, `%NAME%`), so none of them goes into a command: a search loses them, a line of the script becomes the word `NARRATION` for you to replace, and in a folder name or an id each one shows as `?`, which you replace with your own quotes. A link that somebody typed in the Storyboard goes in with those characters in their `%` form, so it needs no change; one that has no such form stays as `PUBLIC_URL`.

Install Git to use `git clone`, the Claude Code plugin or getbrolls plugins installed from a git URL. Local collections do not need Git. A YouTube API key is not needed. Pexels/Pixabay use only their own optional keys. `curl-cffi` is an optional extra of yt-dlp, not a universal requirement.

### macOS

Install Python, FFmpeg, curl and Node with the system's package manager. On macOS with Homebrew:

```sh
brew install python@3.14 ffmpeg node git curl
echo 'export PATH="$(brew --prefix python@3.14)/libexec/bin:$PATH"' >> ~/.zprofile
brew install ffmpeg-full
echo 'export PATH="$(brew --prefix ffmpeg-full)/bin:$PATH"' >> ~/.zprofile
```

Homebrew's `python@3.14` only puts `python3.14` on the `PATH`; the second line puts its `python3` first. Homebrew's regular `ffmpeg` is built without libfreetype, so it has no `drawtext`, and reinstalling it changes nothing. `ffmpeg-full` has the filter, but Homebrew does not put it on the `PATH`: the last line does. Open a new terminal and check with `python3 --version`.

Inside the `get-brolls/` skill folder:

```sh
bash scripts/install.sh --check
bash scripts/install.sh
```

The installer checks Python 3.11 or newer, Node 22+, npm/npx and the base executables, and hands over to the `setup` of the clone (`python3 scripts/gb.py setup`, which you can also run directly): `yt-dlp[default]`/EJS from PyPI through `requirements.txt` and `@playwright/cli@0.1.21` from npm go to `$GB_HOME/runtime/<version>/` (or `GB_RUNTIME_DIR`), shared between installations and plugin versions, outside the repository. At the end it runs `doctor` and exits with its code (`4` = items are missing, and they are listed). It does not install system executables or change the agent's installation. An old `.venv`/`.tools` in the skill folder still counts while the shared runtime does not exist. The CLI looks for the yt-dlp of the runtime in use, then the `PATH`; the `setup --where` of the clone shows which one it is (the `getbrolls` on the `PATH`, if any, may be another installation):

```sh
python3 scripts/gb.py setup --where
python3 scripts/gb.py doctor
```

### Windows

Install Python 3.11 to 3.14 (recommended: 3.13 or 3.14), FFmpeg and Node 22+ with the official installers or the package manager you prefer. During the installation, enable the `PATH` option. Open PowerShell in the `get-brolls/` folder and run:

```powershell
powershell -ExecutionPolicy RemoteSigned -File scripts/install.ps1 -Check
powershell -ExecutionPolicy RemoteSigned -File scripts/install.ps1
python scripts/gb.py doctor
```

A folder that came from a downloaded zip may need `Unblock-File -Path scripts\*.ps1` once; that step is for the person, not the agent, and nothing here changes the machine's execution policy. If the policy refuses `.ps1` files, `python scripts/gb.py setup --check` and `setup` run without a PowerShell script. The installer hands over to `python scripts/gb.py setup`, with the runtime in `$GB_HOME\runtime` (`.venv\Scripts` layout) and the Playwright `.cmd` launcher; it needs neither Git Bash nor WSL. If the local policy already allows scripts, you can also run `& .\scripts\install.ps1`. The YouTube `.sh` helpers are optional; on Windows, use `search`, `preview`, `fetch` and `verify` in the main CLI.

Linux is still supported as a secondary platform. On Ubuntu/Debian, install `python3` (3.11 to 3.14), `python3-venv`, `ffmpeg` and `curl`, plus Node 22+, and use `scripts/install.sh` as on macOS. When apt ships an older Node, the [README](../README.md#0-install-the-whole-stack) shows how to install it with nvm.

`doctor` lists executables and transports and checks the venv the CLI uses against the pins in `requirements-bootstrap.txt` and `requirements.txt`. That venv is the one in the runtime, the old `.venv` of the checkout while the shared runtime does not exist, or the one in `GB_VENV_PATH`. A venv that is broken or has a different version (for example, code updated by `git pull` or `/plugin update` without running `setup` again) appears in `summary.missing` as `venv`, and `summary.do` has the fix (`setup`; with `GB_VENV_PATH`, update that venv or remove the variable). The `venv` block of the JSON only appears when a venv is in use (not with `GB_YTDLP_PATH`). `doctor` does not certify login, access to each site or live extraction. `doctor --live` explicitly runs remote searches and may use the quota of the configured stock libraries.

### Browser / Instagram

**Package installed with uv or pipx.** After `getbrolls setup`, check `getbrolls setup --where tools`. The `in_use.executable` field points to the installed Playwright CLI. If it is empty, run `getbrolls doctor` and fix the items in `summary.missing` before you continue.

On macOS or Linux, save that path and check the version.

```sh
playwright="$(getbrolls setup --where tools | python3 -c 'import json, sys; print((json.load(sys.stdin).get("in_use") or {}).get("executable") or "")')"
"$playwright" --version
```

In PowerShell, read the output as UTF-8 and use the call operator `&`.

```powershell
$encoding = [Console]::OutputEncoding
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $tools = getbrolls setup --where tools | Out-String | ConvertFrom-Json
} finally {
    [Console]::OutputEncoding = $encoding
}
$playwright = $tools.in_use.executable
& $playwright --version
```

In the browser examples in this guide, replace the call to the `scripts/playwright.sh` launcher with `"$playwright"` and the call to `scripts/playwright.ps1` with `& $playwright`. Keep the arguments that follow. The launchers are in the clone and in the plugin.


Use the authorized browser already connected to the agent first. If the person named a signed-in Chrome, select that Chrome in the plugin and open the Reel there; do not switch silently to a built-in browser that is not signed in.

An alternative, with the official Playwright extension already installed in Chrome:

```sh
bash scripts/playwright.sh -s=getbrolls-instagram attach --extension=chrome
bash scripts/playwright.sh -s=getbrolls-instagram tab-list
bash scripts/playwright.sh -s=getbrolls-instagram tab-select OBSERVED_INDEX
```

In Windows PowerShell, use the same arguments with the native launcher:

```powershell
& .\scripts\playwright.ps1 -s=getbrolls-instagram attach --extension=chrome
& .\scripts\playwright.ps1 -s=getbrolls-instagram tab-list
& .\scripts\playwright.ps1 -s=getbrolls-instagram tab-select OBSERVED_INDEX
```

The Playwright extension and the agent's browser plugin are different integrations. Use the one that is available; do not try to connect the extension of one tool with the CLI of the other. Installing the CLI does not install extensions or import cookies. See the [official extension documentation](https://github.com/microsoft/playwright/blob/main/packages/extension/README.md) when you need to set up that alternative.

Without an existing browser, the host's tools and policy decide: a separate session is an option only if the host allows running the Playwright CLI and the person signs in to it on their own; otherwise, explain and accept the person's MP4:

```sh
bash scripts/playwright.sh -s=getbrolls-instagram open https://www.instagram.com/ --headed
```

If the browser is missing, run `bash scripts/playwright.sh install-browser chrome` on macOS or `& .\scripts\playwright.ps1 install-browser chrome` on Windows, following the `--help` of the CLI. Login happens in that session and depends on the person's account. Never distribute another person's profiles, cookies or sessions.

The full method is in the section [Instagram in the browser](#instagram-browserplaywright-two-streams-and-mp4): browser → video/audio streams → private configs → curl → FFmpeg → ffprobe. The pair script does not replace the capture step, which the agent operates.

Installation references: [yt-dlp/EJS](https://github.com/yt-dlp/yt-dlp/wiki/EJS), [Playwright CLI](https://github.com/microsoft/playwright-cli). No libraries of these tools are distributed with the skill; the installer gets the official distributions.

### Configuration

In the package installed with uv or pipx, create `$GB_HOME/.env` only if you need private settings. `doctor` shows the folder in `install.gb_home`. The default is `~/.getbrolls/.env`. The templates are in the repository.

In the clone, copying `.env.example` to `.env` is optional (`cp .env.example .env` on macOS; `Copy-Item .env.example .env` in PowerShell). The same file exists with comments in Portuguese, `.env.example.pt-BR`: the variables and values are identical, only the language of the comments changes. The `.env` in effect is, from strongest to weakest: `--env-file`, `GB_ENV_FILE` (only in the process environment), the `.env` in the skill root (checkout or plugin, regardless of the current folder) and `$GB_HOME/.env`. Only one is read: when there are two, the stronger one is used and every command warns with `ENV_FILE_SHADOWED`; `doctor` shows the chosen one in `install.env_file`. `GB_HOME` inside `$GB_HOME/.env` is refused and, in another `.env`, it produces the `DEPRECATED` warning (it stops being read in 2.7). The process environment wins. Besides the core variables, `.env` accepts the ones in `permissions.env` of each installed plugin that are in the plugin's namespace: the id in uppercase followed by `_` (for example, `BANCO_HTTP_TOKEN` of `banco_http`); any other name is refused. These plugin variables reach only the plugin, through `api.env`: they never go to the process environment or to ffmpeg, yt-dlp, git or any other subprocess. `--env-file` is an option of the parser root and comes before the subcommand: `getbrolls --env-file PATH <subcommand> …`. Never distribute `.env`, cookies, CDN configs or browser profiles.

Two variables from 2.6 apply to more than one command. `GB_LOCK_WAIT_S` (0 to 3600 seconds; default 0) makes a command wait for a project held by another command before it exits with `LOCKED`; with 0, it refuses right away. If the value is out of range or is not a number, a command that needs the project lock stops and says what to fix. `GB_LIBRARY=off` turns off the library shared between projects: `learn` and `library` answer `enabled: false` and neither read nor write anything. The full table of `GB_*` variables is in [CLI_CONTRACT.md](CLI_CONTRACT.md).

#### Explicit tool paths

Four optional variables pin where each tool is. They help when the machine has more than one installation, when the agent's `PATH` differs from yours or when the venv is outside the skill folder. You can set them in the process environment, in the skill's `.env` or with `getbrolls --env-file PATH <subcommand> …`, like the other `GB_*` variables.

| Variable | Pins | Default discovery when missing |
|---|---|---|
| `GB_YTDLP_PATH` | yt-dlp executable | `.venv/Scripts/yt-dlp.exe`, `.venv/Scripts/yt-dlp`, `.venv/bin/yt-dlp` of the venv in use and then the `PATH` |
| `GB_VENV_PATH` | `.venv` folder used to locate yt-dlp | the one in the runtime (`setup --where venv`) |
| `GB_FFMPEG_PATH` | FFmpeg executable | `ffmpeg` on the `PATH` |
| `GB_FFPROBE_PATH` | ffprobe executable | `ffprobe` on the `PATH` |

Precedence: the explicit variable wins over discovery. When it is missing or empty, the behavior is exactly the same as before. The value is resolved to an absolute path before any validation, so a relative pin does not change meaning with the current folder. When the variable is set and points to a path that does not exist, to something that is not an executable file, to a file without execute permission or, for `GB_VENV_PATH`, to something that is not a directory, the command fails, names the variable and says what is wrong. It does not go back silently to discovery. A `GB_VENV_PATH` that points to a venv **without** yt-dlp also fails and names the variable, the folder and the layouts it looked for: the pin is a promise, not a suggestion, and there is no silent fallback to the `PATH`. `doctor` lists the active pins in `tool_paths`, one line per variable, and shows `{}` when none is set. In `resolved`, it gives the absolute executable actually used for each tool. An invalid pin does not take `doctor` down: it appears in `summary.missing` with the error message and the whole path, and the `fix` is to correct the variable or remove it. There is no variable for the Python interpreter: `setup` creates the venv with the Python that runs getbrolls.

```sh
GB_FFMPEG_PATH=/opt/homebrew/bin/ffmpeg getbrolls doctor
```

#### Brief and rules outside the project folder

`GB_BRIEF_FILE` and `GB_RULES_FILE` can point to **anywhere** on the machine, outside the project and outside the skill folder: a notes vault, a client's repository, a synced folder. A relative path is resolved from the current folder, and `~` is expanded. As with any `GB_*` variable, you can set them in the process environment, in the skill's `.env` or with `--env-file`.

`init-brief` writes exactly to the file that `brief` will read, `GB_BRIEF_FILE` included, and **creates the parent folders** that are missing: `GB_BRIEF_FILE=~/clients/acme/briefs/reel-01.md getbrolls init-brief --project .` works even if `~/clients/acme/briefs/` does not exist yet.

`GB_RULES_FILE` is something else. It is not the project's RULES.md: it is a **middle layer** between the global RULES.md (`~/.getbrolls/RULES.md`) and the project's, and it comes from outside the project. That is why its responsibility fields (who signs, the declaration) are dropped, with a warning. It must exist: when it points to a file that does not exist, the command fails and names the variable. `init-rules` always writes the `RULES.md` of the project folder (and creates the parent folders that are missing), never the file in `GB_RULES_FILE`. To prepare that layer, copy `docs/RULES.md` there by hand and edit the ```json block.

### Workspace profile (`getbrolls.toml`)

Instead of a script that exports `GB_HOME`, `GB_CACHE_DIR`, `GB_VENV_PATH`, `GB_YTDLP_PATH`, `GB_FFMPEG_PATH`, `GB_FFPROBE_PATH` and `GB_PLUGINS`, a `getbrolls.toml` in the workspace root pins the same values for whoever works there:

```toml
requires = "==2.6.7"
home = ".getbrolls"
cache_dir = ".cache/getbrolls"
plugins = []

[tools]
venv = "/path/to/workspace/tools/beta/.venv"
ytdlp = "/path/to/workspace/tools/beta/.venv/bin/yt-dlp"
ffmpeg = "/usr/local/bin/ffmpeg"
ffprobe = "/usr/local/bin/ffprobe"
```

How to migrate: write the file, run `getbrolls profile --action trust` (it shows what the file would pin and the sha256), check it and run `getbrolls profile --action trust --yes --expect <sha256>`; then compare `getbrolls profile --action show` with the `doctor` of the old script. You no longer need the `mkdir`: the folders are created when the first command writes to them.

- **Where it is found:** `--profile <file>`, then `GB_PROFILE`, then going up from `--project` and, last, from the current folder. `--profile off` (or `GB_PROFILE=off`) turns it off.
- **Precedence:** flag > environment (including `.env`) > profile > default, so an exported `GB_*` variable still wins over the file. The profile's `home` is applied first, and so it decides which `$GB_HOME/.env` is read.
- **Fields** (UTF-8, with or without a BOM): `requires` (the getbrolls version it accepts; another one exits with `4`), `home`, `cache_dir` and `runtime_dir` (absolute or relative to `getbrolls.toml`, without `~`), `plugins` (a ceiling over `GB_PLUGINS`: `[]` turns all of them off, a list limits them and never adds any) and `[tools]` (`ffmpeg`, `ffprobe`, `ytdlp`, `venv`, absolute paths only).
- **`runtime_dir` is the root of the runtime:** `setup` writes `.venv/` and `.tools/` directly in it, without the `<version>` subfolder. A folder built by another version of getbrolls is refused.
- **Trust:** if you edit the file, you must trust it again; `getbrolls profile --action untrust` undoes it. The only file that does not need it is `$GB_HOME/getbrolls.toml`. Without trust, only `doctor`, `profile`, `capabilities` and `setup --check`/`--where` run, and they report the problem; everything else stops with code `2` before it touches anything.
- **In a shared repository,** prefer an absolute `home` outside it: the `.env`, `plugins.json` and `marketplaces.json` in there are not part of the profile's sha, and the `trust` preview warns when `home`, `runtime_dir` or `cache_dir` falls inside the folder of the toml.
- **`doctor`** shows the profile in effect in `install.profile` and, in `install.gb_home_source`, where the personal folder came from (`env`, `env_file`, `profile` or `default`). The profile does not choose which installation runs: use `requires` to demand the right version.

The threat model (who can trust, where trust is stored, what child processes inherit) is in [SECURITY.md](SECURITY.md#getbrollstoml-profile).

### Codex, Claude Code and other agents

Use the official repository [engenheirodevideo/get-brolls](https://github.com/engenheirodevideo/get-brolls): `git clone --branch v2.6.7 --depth 1 https://github.com/engenheirodevideo/get-brolls.git`. Clone or copy the complete skill folder to **one** of the destinations below. Choose a personal or a per-project installation to avoid duplicates with the same name. Leave out `.venv/`, `.tools/`, `__pycache__/`, projects and private files when you copy a development tree. In a clone for Codex, also run `git sparse-checkout set --no-cone '/*' '!/skills/' '!/.claude-plugin/'` in the cloned folder: these two folders belong to the Claude Code plugin, and with them Codex lists the skill twice. Run the installer in the final destination; do not move a venv between folders:

| Agent | Personal | Project | How to call it |
|---|---|---|---|
| Codex | `~/.agents/skills/get-brolls/` | `.agents/skills/get-brolls/` | `$get-brolls` |
| Claude Code | `~/.claude/skills/get-brolls/` | `.claude/skills/get-brolls/` | `/get-brolls` |
| Other agents | the agent's skills folder (clone as a skill) | the project's skills folder, if any | by the skill name, `get-brolls`; no `/get-brolls:…` commands |

**Other agents.** Clone as a skill and run, by absolute path: `python3 <absolute-path>/scripts/gb.py setup --check`, then `setup` and `doctor`. Outside Claude Code there is no `${CLAUDE_PLUGIN_ROOT}` and there are no slash commands: where SKILL.md mentions `/get-brolls:get-brolls-setup` or `/get-brolls:get-brolls-brief`, ask for the step in words (set up the environment, do the brief interview). Before you run it, tell the person what `setup` does: it downloads yt-dlp/EJS from PyPI and the Playwright CLI from npm to `$GB_HOME/runtime`, and does not touch global installations. Run only what the person authorized and, if the host refuses a command or asks for elevated privileges, stop and give the person the exact command. The agent needs a shell with Python 3.11 to 3.14, FFmpeg, curl and Node 22+ with npx. For Instagram, it also needs the browser's network responses; without them, the person supplies the MP4.

Save earlier copies before you replace them. Open a new session to check that the skill is discovered. Use absolute paths when you run commands from another folder:

```sh
python3 "$GB_SKILL_DIR/scripts/gb.py" doctor
python3 "$GB_SKILL_DIR/scripts/gb.py" search --provider youtube --query "NASA Artemis" --limit 3 --project "$GB_PROJECT"
```

Set `GB_SKILL_DIR` and `GB_PROJECT` to the real paths. The project lock uses the native mechanism of each system (`flock` on macOS/Linux and `msvcrt` on Windows). The main CLI works without Bash; Bash is needed only for the optional YouTube helpers.

The skill entry follows the Agent Skills standard (`name`, `description`, `license`, `metadata`). `agents/openai.yaml` is optional and specific to Codex. `CLAUDE.md` and `GEMINI.md` in the root only point to SKILL.md (operation) and AGENTS.md (maintenance). Nothing depends on hooks, MCP or preapproved permissions.

### Check and update

After you install, confirm `yt-dlp` and `playwright-cli` in `doctor`. In the installed package, follow the section [Browser / Instagram](#browser--instagram) to look up `in_use.executable`. In the clone or plugin, run `bash scripts/playwright.sh --version` on macOS or `& .\scripts\playwright.ps1 --version` on Windows; both (and the YouTube helpers) find the runtime through `setup --where tools` (or `venv`). A positive status means the tool is available, not that every URL will be accessible.

The reference set is yt-dlp 2026.12.12, EJS 0.9.0 and Playwright CLI 0.1.21. Since 2.3.5, `requirements.txt` also pins the transitive Python dependencies; since 2.5.1, each one comes with the sha256 of every file PyPI publishes, generated from `requirements.in`. `setup` first installs the pip from `requirements-bootstrap.txt` and then `requirements.txt`, both with `--require-hashes --only-binary :all:`: a file with a different hash is refused and no sdist is built. `package.json` and `package-lock.json` in `assets/playwright/` record the npm set; `setup` copies those manifests to the runtime's `.tools/` and runs `npm ci --ignore-scripts`. No library is included in the repository. You still install the Python, Node, FFmpeg and curl executables yourself.

Dependency updates must come in through a PR, with a full installation and tests; Dependabot is configured to propose those changes weekly. Save your private settings before you update the skill and, if the dependencies change, test the route you use again. If you customized the runtime's `.tools/node_modules`, `npm ci` replaces that tree with the version recorded in the lockfile; keep your own tools outside the skill's managed folder.

If `--check` fails, install the executable or version it names. If extraction fails, first confirm that the URL opens in the authorized browser; then check the installation, the session and whether the post is available. When the source refuses the download (HTTP 403) or yt-dlp cannot run YouTube's player code, yt-dlp is usually out of date: the error names the command that updates it, `getbrolls setup --upgrade ytdlp` for the one that `setup` installed. YouTube also refuses some visits and accepts the next one, so getbrolls asks up to three times before it reports the refusal. When the source asks for a login, getbrolls stops: open the post in your own browser, bring your own copy with `resolve --file`, or choose another post; never give cookies or a password to yt-dlp. Do not ask for a YouTube key. For an expired Instagram CDN URL, capture both channels again and follow the recovery guide. How real runs are recorded, and the known limits, are in [Quality and evidence](QUALITY.md).

### Uninstall

There is no uninstall command: the tool that installed getbrolls removes it, and what getbrolls keeps outside the package stays until you delete it. Run `getbrolls setup --where` before you start, because it names the folders of this machine. The plugin and the skill do not bring the `getbrolls` command: there, ask the agent to run it from the installation folder.

| Installation | How to remove it |
|---|---|
| uv | `uv tool uninstall getbrolls` |
| pipx | `pipx uninstall getbrolls` |
| Claude Code plugin | `/plugin uninstall get-brolls@engenheirodevideo` and `/plugin marketplace remove engenheirodevideo` |
| Clone or skill | Delete the `get-brolls` folder; a `.env` you created in it goes too. In Gemini CLI, also remove the import from your `GEMINI.md` |

What stays, for you to delete if no other installation on the machine uses it:

- **`$GB_HOME` (default `~/.getbrolls`):** `runtime/`, `logs/` and `ports/` (the last port of the Storyboard of each project) can go without loss. The rest is yours: the library, the client registry, the installed plugins and their data, the global `RULES.md` and, if you created it, a `.env` with your keys.
- **`$GB_CACHE_DIR` (default `~/.cache/getbrolls`):** saved answers of the sources. getbrolls builds it again.
- **`$GB_RUNTIME_DIR`:** only if you set it; it holds `.venv/` and `.tools/`.

The video projects and the client folders live where you created them, outside the package, so removing it does not touch them.

An update that changes the dependencies makes `setup` use a new folder in `$GB_HOME/runtime/`, and the earlier one stays. The folders in use are in `venv.in_use` and `tools.in_use` of `setup --where` (with `path: null` when the tool comes from a pin or from the `PATH`); the others can be deleted once no other installation uses them.

## Compatibility

- Python 3.11 to 3.14, FFmpeg/ffprobe; yt-dlp[default]/EJS and a JS runtime for social sources. Browser/Playwright and curl in the Instagram process.
- The Storyboard uses a modern browser with JavaScript, Blob and localStorage. If local storage fails, export the JSON before you close the page.
- Preview paths are relative: to only show the Storyboard, share the minimum package, `review.html` with the `previews/` folder next to it. Never share the whole `brolls/` folder: it holds logs and diagnostics.
- The CLI keeps the manifest v1 schema and adds `project_id` and the preview and review metadata. The review export uses `templateVersion: 2`.
- Artifacts from the earlier prototype have no source/range signature; they cannot be imported. Regenerate the storyboard with `review`.
- `--shot` allows several inserts from the same source; without it, resolving deduplicates by source.
- The YouTube utilities and the Instagram collector are part of the same core, `scripts/getbrolls/`. Review uses GIF/images, with no embedded remote player.
- A trusted local project, used one command at a time. Simultaneous commands in the same project are refused. There is no multiuser collaboration; remote evidence per source is in QUALITY.
- macOS and Windows are the main platforms, with their own installers; Linux is a secondary platform. The local lock has a native backend on all three.
- The HTTP transport for APIs and stock libraries connects directly to the validated public IPs, with normal HTTPS certificate validation, and does not use the environment's proxy. curl and yt-dlp **inherit** the environment's proxy (`HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`), and the browser uses the system's proxy. Networks that require a proxy need an authorized direct connection for the APIs; `doctor` shows in `install.proxy` which proxy variables are in the environment.

### Claude Code plugin

The repository is also a Claude Code plugin marketplace (`.claude-plugin/plugin.json` and `.claude-plugin/marketplace.json`). Installation takes two commands in the Claude Code session:

```text
/plugin marketplace add engenheirodevideo/get-brolls#v2.6.7
/plugin install get-brolls@engenheirodevideo
```

In the first session, run `/get-brolls:get-brolls-setup`: the command in `commands/get-brolls-setup.md` runs `setup --check`, `setup` and `doctor` from the plugin root, and returns the verdict in one line. The skill is triggered by the context of the request; the explicit form is `/get-brolls:get-brolls`.

The plugin's skill is in `skills/get-brolls/SKILL.md` and refers to files through `${CLAUDE_PLUGIN_ROOT}`, the root of the installed plugin, which is a versioned cache folder (`~/.claude/plugins/cache/engenheirodevideo/get-brolls/<version>/`). Run the installer and `doctor` by the absolute path of that folder, from any cwd. The dependencies are in `$GB_HOME/runtime`, outside the plugin folder, and survive `/plugin update`: run `setup` again only if `doctor` reports yt-dlp or Playwright as missing (the dependency version changed). For the optional keys, prefer environment variables or a `.env` outside the managed folder, passed at the parser root: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" --env-file PATH <subcommand> …`. The clone-as-a-skill route is still supported, unchanged, for Codex and manual installations, with the root SKILL.md as the canonical source.

#### Permissions (optional)

If you do not want to confirm every run of the CLI, add your own permission with `/permissions` in the Claude Code session:

```text
/permissions
Allow → Bash
python3 /real/path/of/the/plugin/scripts/gb.py *
```

Write the absolute path, already resolved, of the installation you reviewed, because `/permissions` does not expand variables: in the plugin, the path that `${CLAUDE_PLUGIN_ROOT}/scripts/gb.py` resolves to in the plugin's real folder (the same path the command runs from); in a clone, its absolute path. The plugin's cache folder is versioned, so redo the rule after a `/plugin update`. A wildcard such as `python3 */gb.py *` would cover any installation, including one you never reviewed.

This is your choice, not a requirement of the skill: without it, each command is simply confirmed when it runs. The rule applies only to this CLI, in this folder; do not grant broad shell permission.

## Editorial workflow

GET B-ROLLS collects B-roll guided by the editing contract. It confirms in the browser before the final cut (a preview may download working media), and it never authors video.

### Workflow
> **Literal first.** The default material is real footage, a real screenshot or a real image of the fact, person, product, news item or screen that the narration mentions. Stock libraries (Pexels/Pixabay) are used **only when the person explicitly asks for stock**, never as automatic filler for a beat without a literal source. Whoever produces the video is responsible for the conditions of use of the material. The skill is responsible for fidelity, for being literal, and for recording the origin of each asset, through `permit` and the provenance written in the ledger.
>
> **Editorial goal: 8+ literal clips per script when the content allows.** If the obvious beats do not add up to 8, widen the search: more of the companies or people mentioned, TV news coverage of the same fact, the named product, a real trading floor or market, or extra ranges from the same strong source. Prefer 1080p when available and confirm it with ffprobe; do not upscale to simulate quality.
1. **plan**: from the beats in `BRIEF.md` (which replaced `clips[].bloco_roteiro` in 2.4) or from the script lines, derive N visual beats (query in English). Prefer a **named literal entity** (a person, product or logo that the line mentions: a company's CEO, OpenAI, SoftBank, Codex…): that is where YouTube gives real, clean footage. Abstract beats (back office, "dev", "automation") end up as tutorials, vlogs, stock or drawings; use at most one demo of a real product (for example, an ERP dashboard) or stay on the presenter's face.
2. **search**: records a candidate in the project, without downloading: `getbrolls search --project <PROJECT> --query "<query>" --intent literal`. Add `--shot <beat.id>` to link each candidate to its beat in `BRIEF.md` right away (same meaning as in `resolve --shot`: the beat becomes a suffix of the id). When the beat exists in a valid `BRIEF.md`, the search stays within the `allowed_sources` of that beat: a `--provider` outside the list is refused, with the allowed list, and `auto` queries only the sources of the beat. To test a query without affecting the project's counts, use `--dry-run`: the source answers, the list is printed, and nothing is written.
3. **confirm**: preview by **contact sheet** (not a single frame): `getbrolls preview --project <PROJECT> --candidate <ID> --start <START> --end <END> --narration "<line>" --reason "<reason>"` samples evenly spaced frames in a numbered grid, so you can read motion, sequence and overlays before you download. Each cell shows the frame that is on screen at its time in `preview.frame_times_s`, in seconds of the source; the first one is the first frame of the clip. **Gate: the person or the reviewer approves before the final cut** (`review`/`import-review` or `approve --channel chat`). `approve` refuses a candidate with no generated preview: run `preview` first (when you approve a single ID, a plugin candidate also passes with the thumbnail or embed it showed; see [SDK](SDK.md)).
4. **download**: the trimmed range, in 1080p when the source has it, after approval and `permit`: `getbrolls fetch --project <PROJECT> --candidate <ID>`. A shot that you rejected after the download keeps its file. If you approve the same range again, `fetch` uses that file again, without going back to the source, and the `permit` still counts. If the file changed in the meantime, it stays next to the clip as `<name>-changed.<ext>`, with the warning `CLIP_KEPT_ASIDE`, and the shot is collected again. A clip counts only for the source file that it was cut from: if a new preview gets another file for the same address and range, the clip stays on disk but leaves the record, and after your approval `fetch` cuts the new file as the next revision.
5. **verify**: `getbrolls verify --project <PROJECT>` (ffprobe table + size). A clip that was changed, deleted or moved after the collection fails here by name, and `fetch --candidate <ID>` brings it back: from its intact copy in `entrega/` when there is one, otherwise from the source. A changed file may be your edit, so it is not overwritten: it stays next to the clip as `<name>-changed.<ext>`, with the warning `CLIP_KEPT_ASIDE`. `status` gives the same command. If you put the original file back yourself, run `verify` again.
6. **deliver**: `getbrolls deliver --project <PROJECT>` organizes what was already collected in `entrega/`, one folder per beat (`NN-<beat.id>-<target slug>`) with the `.mp4`, the contact sheet and an `ORIGEM.md` (source, creator, range, rights, sha256), plus an `entrega/README.md` with a table of everything. Only a shot that an approval covers as it is now goes in. After a change request, or when the range or the narration changed after the decision, the collected file stays in the project, the shot leaves `entrega/` and is listed in `skipped`, and it comes back after the next approval. The folder is derived and can be regenerated: `verify` rebuilds it on its own when it finishes, `brolls/` remains the source of truth, and nothing there is deleted or renamed. The clips go in by **hardlink** (symlink and then copy, when the system does not allow it), so they do not take up disk space twice. But a hardlink is the *same* file under another name: **editing in `entrega/` is editing the original**. That is why the delivered media is created read-only, and `README.md` and each `ORIGEM.md` say so. To get independent copies that you can edit, run it with `GB_DELIVERY_COPY=1`. The contact sheet is always a copy: you can write notes on it, and they never reach the preview of the project. Running it again is safe: nothing changes, orphan links are removed, and what you created inside `entrega/` is preserved and listed in `kept`. Only a file that `deliver` can prove it wrote is replaced or deleted. A delivered clip or contact sheet that you edited is not overwritten: the command finishes the rest and fails at the end, naming every conflict. The same goes for two clips or two contact sheets that you swapped, for one that you copied over another, and for a link that you put in the place of a file. Move your files out of the folder, or give them another name, and run it again. The `ORIGEM.md` next to a file and the record of the project say which clip was there. In a folder of 2.6.5 or older with no `ORIGEM.md`, nothing says it, and swapped clips go back to their places. A clip that you edited and that stays under its name in the plan is what you deliver: `status` does not ask you to change it. If you then reject the shot, `status` and `deliver` name the file until you move it. A beat folder that you replaced by a link or by a file gets nothing, wherever the link leads, and neither does one that you cannot read and write in: each one is named. A beat folder that you duplicated under another name is yours, with everything in it. So is a folder of yours that has a copy of a clip, or a download that is still running, whatever its name. A `.part` or a `.tmp` is taken away only when its content shows that a `deliver` that was killed left it there: the start of a clip or of a preview of the project, or a text that `deliver` wrote and nobody changed. A folder, or a pipe, that has the name of a clip or of a contact sheet that `deliver` writes is named in the conflict. When a beat gets another name, its folder goes away with what `deliver` left in it; if a file of yours stops that, the record keeps the list of what is still there (`delivery.old_files`), and the next run after you move your file takes it away. An earlier folder that cannot be read is named too, and so is a clip or a contact sheet that the system does not let anybody delete; the rest of the delivery is finished and recorded. When the original of a clip is no longer in the project, the message says that the file in `entrega/` may be the only copy, and nothing deletes it. `ORIGEM.md` and `README.md` are written again on every run; the `fingerprint` in their frontmatter shows whether somebody changed them, and one with your notes is first renamed to `ORIGEM-changed.md` or `README-changed.md`, with the warning `DELIVERY_KEPT_ASIDE`, which `--dry-run` gives before. The contact sheet that `deliver` left gives way to the new preview, and the link (or the untouched copy) of an earlier revision of the clip gives way to the new revision. When a clip leaves a beat, the next one takes its file names, with its own contact sheet and `ORIGEM.md`. The files of a clip change together or not at all: with a conflict in one of them, the earlier clip, sheet and `ORIGEM.md` stay as they were, and a clip that needs those names waits for you to solve it.

   What goes in is exactly the file that `fetch` collected: `deliver` and `export` compare its sha256 with the record. A clip that changed after that stays out, and the conflict says what to do: run `verify` and then the `fetch` that it shows (the changed file is kept under another name), or, when the message says that the file in `entrega/` is the intact copy, keep that one, copy it over the clip and run `verify`. A photo that is not the one that was approved (the source gave another file since) is left out by both. The reason, and `status`, name the `fetch` that collects the approved photo; the other one stays next to it, as `<name>-changed.<ext>`. Before it puts a new clip in `entrega/`, `deliver` makes sure that the project can save the record of it: with a full disk or a folder without permission, it stops first.

   `--dry-run` shows the plan without writing anything (neither in the folder nor in the manifest) and reports the method as `planned`. With an invalid `BRIEF.md`, `deliver` refuses before it touches `entrega/`: the BRIEF is what gives the folders their order and names.

### News images (headline/data)
- **Full route for a screenshot** (capture, record, review) in [`references/providers.md`](../references/providers.md).
- **A site screenshot must become a local file that can be checked.** Use the capture from the authorized browser, check the file visually and import it with the real URL, headline, author and date. If the integration returns only an internal identifier with no accessible path, record the limitation instead of promising the asset.
- **Prefer news on VIDEO**: real coverage (Reuters/CNBC/Bloomberg) on YouTube through the same workflow (it becomes an mp4 in the project).
- **Still** = deliver a **list of links + what to highlight** in a `BROLL-MAP.md`, for a human to take the screenshots. Some sites (PYMNTS) run into Cloudflare; Benzinga opens normally.

### Engine
Engine: `yt-dlp` + FFmpeg through the CLI (`getbrolls`). Page captures use the authorized browser integration or the system's Playwright launcher. The `.sh` helpers that existed before the unified CLI are still available, only as standalone utilities: see [Appendix: legacy utilities](#appendix-legacy-utilities).

### Output
The final cut goes to `broll/<file>` in a layout 1 project (with `project.json`) and to `brolls/clips/<file>` in layout 0; `deliver` builds `entrega/` from it.

### Measuring this workflow

If the question is "is this workflow really finding literal sources?", the answer does not come from the test suite: it comes from the **blind tests** in [eval/README.md](../eval/README.md). An executor agent receives only the script, runs `search` → `preview` → `review` and stops at the human review. Another agent (or the human) scores each beat with the rubric: literal reach, how literal the asset is, preview quality and discipline (no stock without a request, nothing approved on its own). The reports go to `eval/runs/`, and the command `/get-brolls:get-brolls-eval` runs one case of the corpus end to end.

## Project status and progress

`status` answers "where are we?" for a project, without changing anything. It reads what is already written (manifest, candidates, decisions and journal) and returns a count and a list of IDs per stage: candidates found, previews generated, decisions pending/approved/rejected, items with a recorded `permit`, items delivered and items verified. The last two stages count only shots whose approval still holds: after a new line or a new range, the shot leaves them until it is approved again.

```sh
getbrolls status --project /path/my-video
```

The JSON follows the convention of the other commands and, as in `doctor`, puts a `summary` object first: `line` (one sentence with the counts), `stages` (label, count and IDs of each stage) and `next` (the real next step of the workflow). Below it come `counts`, `stages`, `change_requests` (each shot that the person sent back in the Storyboard, with the comment and the link that they wrote: the next step starts with them, before any new question to the person), `items` (one summary per candidate: state, approval, rights, preview and final file), `references`, `review_page` and `journal` (recorded events, last event, and whether a write was recovered). While `BRIEF.md` still has the example text of the template, the next step is to fill it in, never a search for that text: `brief --validate` lists the fields.

The next step is chosen shot by shot. Its command names a shot that waits for exactly that step (never one that you rejected, or whose source `RULES.md` blocks now), and runs as it is written: a first preview has a range that fits the video and `GB_PREVIEW_MAX_SECONDS`, a source that only lets people watch gets `--reference-only`, and `permit` uses `--declaration` when `RULES.md` has your declaration. Words in uppercase, as `NAME` or `REAL_EVIDENCE`, are for what you say: replace them, because `approve`, `permit`, `import-review` and `search` refuse a command that still has one. When only a choice of yours unblocks the work, `command` is `null` and `for_human` has the question: `RULES.md` cannot be read (`rules-invalid`), or an approved shot cannot be collected (`approved-stopped`) because `RULES.md` blocks its source, the source gives no file, or the file of yours that it comes from is no longer where it was or changed after you approved it. When what the file has now is already a candidate that you have not seen, its `preview` comes before the question. A shot that you have not seen yet, whose file is gone or has another content now, never gets a `preview` that would be refused: the other shots go first, then the question is about it (`draft-stopped`). A shot that you asked to change is the same: the requests that can go on come first, and then the step asks you about its file. Once a shot is approved, it is asked about only when its beat has none. When it is the file downloaded from a source that is gone, as in a project folder that you moved, the step is `preview`: it downloads the file again, and the approval holds when the source gives the same one. When a file of yours or a folder without permission is in the way of `deliver`, or `entrega/` is a link, the step is still `deliver`, with `blocking_human: true` and what to move first, also when the file is in the earlier folder of a beat or belongs to a shot that you rejected after a `deliver` stopped there. When every candidate was rejected, the next step is another search. A shot counts as delivered while `entrega/` has the clip that the project has now: after another range, if the file left the folder, or when `BRIEF.md` gives the clip another place, the next step is `deliver` again. A file that you edited there is still your delivery.

`status` is read-only: it does not write the manifest, candidates, previews, clips or events, and it does not create the `brolls/` tree. In a project that does not exist it answers "Project not found at …; no file was created." and writes nothing. The only file touched in an existing project is the audit's `brolls/diagnostics.jsonl`. It also **does not take the project's exclusive lock**: you can run it while a long `fetch` is in progress, and it neither waits nor fails. To know that `fetch` can work, or `preview`, it reads the file of the next shot when something touched that file after it was recorded, whatever its size, and at most 128 MiB of the files of the shots after it. An offline regression test compares the content and the mtime of every file in the project before and after the run.

Error messages from `yt-dlp`, `curl`, `ffmpeg`/`ffprobe` and HTTP now carry the exit/HTTP code and the last lines of the stderr/response body (always redacted: no signed URL, key or token) instead of a generic sentence. Use that text to diagnose before you repeat the command. An internal bug (not a data or network problem) comes out with `error_code: "INTERNAL_ERROR"`, and the message names the `brolls/diagnostics.jsonl` that holds the `type` and the `traceback` (also redacted) of that run; without a project, it is `$GB_HOME/diagnostics.jsonl`. The redaction takes out secrets and folders of the machine, not the text of the project: the file keeps names of people, titles of shots and lines of the script. To report the bug, copy only those two fields and take that text out of them first; never attach the file. No error, from any command, shows a traceback or a `repr` in the terminal: any unhandled exception in the CLI also becomes this same JSON envelope, with exit code 3. Exit codes, `error_code` and warnings, one by one: [CLI_CONTRACT.md](CLI_CONTRACT.md).

Because it only reads, `status` never completes an interrupted write. When `.pending-transaction.json` exists, it reports `journal.recovered_write: "pending"`, warns in the summary line and leaves the pending write for the next write command. For the same reason it does not apply `sync_formats`: if the editorial rules now target another format, the report carries `format_pending` (total and per item) and `next` says how many approvals the next command will invalidate. An unreadable `RULES.md` becomes `rules_error` instead of a failure, a corrupted `events.jsonl` degrades to a count with `journal.error`, and a corrupted `references.json` to `references: 0` with `references_error`; the files are preserved.

### The `summary` field

The workflow commands (`search`, `resolve`, `preview`, `review`, `import-review`, `permit`, `fetch` and `verify`) add to their own JSON a `summary` field with one line in English in the format **verb + object + result** (for example, "Collected the final cut of local:abc in clips/….mp4."). The field is additive: no existing key changes its name, type or position, and integrations that already read the JSON remain valid. Use this line to tell the person what just happened, and `status` for the full picture of the collection.

## Supporting commands

These commands are outside the main workflow. All of them answer in JSON. For the full list of flags, use `getbrolls <command> --help` or `getbrolls capabilities`.

- `capabilities`: describes in JSON the commands, flags, exit codes and plugin commands of this installation. It does not need a project and writes nothing; it is for agents that need to know what the CLI accepts.
- `inspect --project <project> (--candidate ID | --url URL) [--query "term"]`: looks at the source's duration, chapters and captions before you choose the range. With `--query`, it returns caption windows that match the term. For a local file with `--source-url`, it uses the file itself and does not read that page; to search the captions of the page, use `--url`. A local file without `--source-url` is refused: use `preview --scan`.
- `reject --project <project> --candidate ID [--reason "reason"]`: marks the candidate as rejected and invalidates its reviews. The reason is recorded and appears in `status`. `--candidate` can be repeated.
- `remember --project <project> --candidate ID --decision approved|rejected --reason "reason" --by "Person"`: saves the decision in the project's reference memory. See [RULES.md](RULES.md#reference-memory).
- `learn --project <project> --query "search terms" --provider youtube --outcome hit|miss`: saves in the cross-project library a search that worked (or did not); `--preference` saves a preference and `--from-candidate` a useful range. `library --project <project> --search "term"` looks up what was saved. The library never transfers rights: every answer carries `rights_not_transferable: true`. `GB_LIBRARY=off` turns it off.
- `analysis --project <project> --action list|check|register`: registers the media of a layout 1 project in `analysis/` (`register --path aroll/c01.mp4`), lists what is already registered and checks the files. In a new project, `list` says "No media registered".
- `migrate --project <project> --action plan|apply`: adopts layout 1 in an old project. It only adds `project.json`, without moving anything. Run `plan` first; it shows what would be written, without writing it.
- `environment --action list`: lists the environment bridges that ship with getbrolls (today, HyperFrames), with version, `sha256` and state, without running their code.

## Sources and transports

| Source | Discovery | Acquisition |
|---|---|---|
| YouTube | ytsearch without a key | yt-dlp, range through FFmpeg |
| Instagram | browser/URL | browser captures video+audio; pair collector included; yt-dlp as another route |
| TikTok | browser/full URL | yt-dlp |
| Pexels | API, PEXELS_API_KEY | HTTPS and cache of the original for the preview |
| Pixabay | API, PIXABAY_API_KEY; 24 h cache | HTTPS and cache of the original for the preview |
| Commons / NASA | APIs without a key | HTTPS |
| Direct link (`direct_stream`) | resolve --url of a `.m3u8`/`.mp4` | yt-dlp |
| Page with an embedded player (`embedded_player`) | resolve --url of the page; reads the public player | yt-dlp with the page as referer |
| Local | resolve --file | local file |

One workflow: discover → get working media/show the sequence → human review → final cut → verify. A preview is not an approval. `--reference-only` is an explicit option for not acquiring media. See the source's guide; Instagram starts in the section [Instagram in the browser](#instagram-browserplaywright-two-streams-and-mp4).

`providers` declares the transport/capabilities that are implemented and the configuration, not a guarantee of universal access. `auto` follows the source order of the rules and the intent. Prefer literal entities when the script mentions a person/product/fact.

## Source: YouTube

Engine: yt-dlp + FFmpeg, **without an API key**. `search --provider youtube` uses ytsearch. `resolve --url` accepts a video/shorts URL; `preview` gets the range and generates the GIF/contact sheet, and the approval stays pending. `fetch` writes the reviewed bytes to the project after the human decision, and after the conditions are recorded in the project.

Workflow: `search --provider youtube --query "..."` → `preview --candidate ID --start ... --end ...` → `approve` → `permit` → `fetch --candidate ID` → `verify --project ...`. Configure EJS/runtime as this guide describes. If the site requires a session or denies the media, report the real error; do not switch silently to an API with a key. The `.sh` scripts in `scripts/getbrolls/tools/youtube/` that use `VIDEO_ID` directly still exist as standalone utilities, outside the ledger/review: see [Appendix: legacy utilities](#appendix-legacy-utilities).

## Source: Instagram

Main route: **browser/Playwright → video CDN URL + audio CDN URL → curl → FFmpeg → ffprobe**. Read the section [Instagram in the browser](#instagram-browserplaywright-two-streams-and-mp4) and use the collector included in `scripts/getbrolls/instagram_pairs.py`.

The joined MP4 comes in with `resolve --file --source-url --creator --shot`; then preview/review/fetch. The browser captures the streams; the script downloads/joins them. It does not require a key for the official Instagram API. The page may require a session. yt-dlp is also available through the full URL, if it works for that post; a failure of that route does not remove the browser workflow. By link, the preview reads who posted (`creator`) in the same visit as the video; `resolve` does not ask the page for it.

**Who made it.** `--creator NAME` works with `--url` as with `--file`: the name that you give takes the place of the one that the page says. When the page names nobody, `preview` and `permit` warn (`CREATOR_MISSING`). Before the approval, run the same `resolve` again with `--creator NAME`; the approval covers the name, so after it the name only enters a new insert (`--shot`).

## Source: TikTok

It takes a full URL `https://www.tiktok.com/@user/video/ID` and uses yt-dlp's TikTok extractor to get the range. `resolve --url`, `preview`, review and `fetch` follow the same workflow. No platform API key.

Find the URL in the browser; global TikTok search by keyword is not implemented. Short links must be opened in the browser to get the canonical URL. The existence of the extractor does not guarantee access to every video; test the real URL and record any session requirement/unavailability. See [Quality and evidence](QUALITY.md) for the known limits.

Since 2.4.0, `resolve --url` of a TikTok post makes **one** metadata request to yt-dlp (`--dump-single-json --skip-download`) and already writes `title`, `creator.name`, `creator.handle` (the `@user`) and `media.duration_s`. Before that, the candidate came in as `TikTok · <id>` with a null creator and duration, and checkpoint C2 ("title, channel, duration") had nothing to list. The request is optional by design: if the page refuses (private post, blocked region, 429), the candidate is recorded all the same, with the fields empty and a warning in the diagnostics. A post whose page lists only sound (a photo post with music) comes with the warning `POST_WITHOUT_VIDEO`: choose another one.

**How to find a profile's recent posts.** The embed page, `https://www.tiktok.com/embed/@user`, is the main public listing for finding recent posts without a session: it lists the profile's posts, with the id of each one in the HTML. Open that page in the browser, collect the ids you want and build the canonical URL of each one (`https://www.tiktok.com/@user/video/<id>`) to pass to `resolve --url`. The profile grid (`tiktok.com/@user`) requires a session; the embed page is the public listing. For that reason the grid is not visited when it asks for login. The embed page is a starting point for finding the address, not an authorization to use the post: the conditions of the post go through `permit`, as with any other source. **Stop condition:** a login, a CAPTCHA or challenge, an explicit refusal or a request limit on any page, profile or embed, is a stop. Stop, tell the person and ask for the URLs of the posts; do not switch routes to get around the requirement.

## Source: Pexels

PEXELS_API_KEY in the environment. Video API, poster and MP4 variant. It queries the ID again at fetch. Check the license and the API requirements. https://www.pexels.com/api/documentation/

Diagnostics: `getbrolls providers`. A credential failure does not trigger scraping or another account.

## Source: Pixabay

PIXABAY_API_KEY in the environment. Video search with a 24-hour cache. It queries the ID again at fetch. Check the license and the creator. https://pixabay.com/api/docs/

Diagnostics: `getbrolls providers`. A credential failure does not trigger scraping or another account.

## Source: Wikimedia Commons

The public Action API filters videos or photos (`--media video|image|any`) and keeps the creator and license of each file, with the address of the license as `https://`. An Ogg video (`.ogv`) counts as a video; Ogg sound does not. A photo has a still preview with no range: `preview --candidate ID` downloads the image to the private cache and generates the poster; `fetch` copies those same bytes, with the file's real extension. The title is the name of the file without `File:` and without the extension; the link and the credits keep the address of the page. An item recorded by version 2.6.6 or older shows the same title; its manifest keeps the recorded one, because the approval signs it. An unknown license never becomes public domain. https://commons.wikimedia.org/wiki/Commons:API/MediaWiki

Diagnostics: `getbrolls providers`. A credential failure does not trigger scraping or another account.

## Source: NASA

The public Images API queries videos (MP4 assets) and photos (JPG/PNG/TIFF); a photo gets the same still preview with no range as on Commons. The creator is who the archive credits, with the NASA center that publishes the item: `Author (CENTER)`; the center alone appears only when the archive names nobody. Third-party authorship and conditions must be checked before permit. https://images.nasa.gov/docs/images.nasa.gov_api_docs.pdf

Diagnostics: `getbrolls providers`. A credential failure does not trigger scraping or another account.

## Source: direct link and embedded player

A host that no source (or plugin) claims still has the `open_web` route, with two parts in `resolve --url`: `direct_stream` (the direct `.m3u8`/`.mp4` link goes to yt-dlp's native downloader, behind the checked egress proxy) and `embedded_player` (reads the page already downloaded, finds an embedded web player by its shape (with no list of names), reads its script, extracts the video link and hands it to `direct_stream` with the page as referer). The precedence is always the same: a plugin that claims the host, then the built-in sources by host, and only then these two.

**Direct link (`direct_stream`).** A URL whose path ends in `.m3u8` (HLS) or `.mp4`, case-insensitive and with the query kept. HTTPS only, with no user and password in the URL, and no `localhost`, private IP, link-local or metadata address; `resolve` looks up the host and refuses it if it points to the private or local network. `--referer PAGE` (public HTTPS, stored without query or fragment in `acquisition.referer`) sends the origin page to yt-dlp, for a CDN that checks the referer. The video goes through yt-dlp, like YouTube and TikTok (preview, `inspect`, `fetch`). Before each of these, getbrolls reads the HLS playlist and one level of variants. It refuses the video if any address it cites (variant, segment, key, init) is not public HTTPS on 443. It also refuses the video if the playlist has a control character, a Unicode separator, a byte that is not UTF-8, an address outside ASCII, a repeated `URI`, an unclosed quote or a backslash inside quotes, an attribute name outside `[A-Z0-9-]` (such as `X_URI`), or `#EXT-X-KEY`/`#EXT-X-MAP` without the `:` right after the name, or if the key belongs to browser DRM. The playlist is read by its bytes, as yt-dlp's native downloader (the reference reader) does, without the declared `charset`. An `.mp4` goes on only when the start of the file really is MP4. During the download, yt-dlp goes out through a local proxy (`127.0.0.1` only, ephemeral port) that checks every connection, including redirects, segments and keys, with the same rule. Only a single-file HTTPS or HLS format is downloaded, by yt-dlp's native downloader and with no FFmpeg inside it. FFmpeg cuts the range afterwards, only on the local file, with no network. That is why the whole video is downloaded before the cut (the largest size up to 1080 on the short side, or the smallest above it when the source has only larger ones), and a source with video and audio in separate tracks comes out without audio. Details in [SECURITY](SECURITY.md#direct-link-and-page-with-an-embedded-player-known-residual-risk).

**Page with an embedded player (`embedded_player`).** The page is read once: up to 2 MB, 30 s in total, no cookie, no proxy, no JavaScript execution, up to 3 redirects, each one checked again as public HTTPS. No player is recognized by name. The signs are a custom element with `player` in its name (and the player id in an attribute, such as `id`, `player-id` or `data-…id`) and/or a public HTTPS script, on 443, cited as a script in the page (`<script src=…>` or the `.src = "…"` of a loader), with the path of a player package (`/players/<id>/…/x.js`, or a `.js` with `player` in its name). With one or both signs, getbrolls reads at most one script (up to 4 MB and 30 s; a redirect to another host is refused). With an id in the element, the script whose path has that id is used; without such a script, the one with a `/players/<id>/` folder comes before the one found only by its file name. When the script is found only by name, with no player element or folder, the candidate comes in with the warning `EMBEDDED_PLAYER_GUESSED`, because a player library may cite an example link: compare the preview with the video on the page before you approve. The first public HTTPS `.m3u8` link on 443 (or, without HLS, `.mp4`) is taken from the script. The safety does not come from a list of hosts. It comes from the destination checks (public HTTPS on 443 only), the checked egress proxy, the limits on every read, the playlist check, yt-dlp's native downloader and the cut only on the local file. `resolve` already reads the playlist of that HLS with the direct link check. The candidate stores the page, without query or fragment, in `acquisition.referer` and `creator.url`, and yt-dlp receives `--referer` with it. The player's `drm` key (`drm: true`, `drm:1`, `isDrm`, `drm:{…}`) does not cause a refusal: the video is tried the way the browser plays it, including with AES-128 and the key that the server delivers. Only browser DRM declared in the playlist stops the route: `KEYFORMAT` Widevine (`urn:uuid:edef8ba9-79d6-4ace-a3c8-27dcd51d21ed`), FairPlay (`com.apple.streamingkeydelivery`, or a `skd://` key) or PlayReady (`com.microsoft.playready`). getbrolls never extracts or derives a key from a CDM. The player's script may show a sign of anti-download protection (the "alternative video" served to whoever downloads: a generic `antiDownload`, `alternativeVideo`/`alternateVideo`, `fakeVideo` or `decoy` key turned on in the player's configuration; several renditions in the same script do not count). In that case the candidate comes in with the warning `EMBEDDED_PLAYER_DECOY_POSSIBLE`: compare the preview with the video on the page before you approve. A player that uses another name for that key does not raise the warning, and a swap made only on the server, with no mark in the script, cannot be detected without the network.

**When it finds nothing.** An obfuscated or encrypted funnel (the player is not in the HTML) is outside this route. The refusal starts with "Unsupported URL source" and the error JSON carries `suggested_route` ([CLI_CONTRACT](CLI_CONTRACT.md#operation-error)): `kind`, `reason`, `next_command` and `alternatives`. In the page already read, with no extra request, getbrolls looks for an HTTPS `.m3u8`/`.mp4` link (`next_command` becomes `resolve --url <link> --referer <page> --project …`). It also looks for an `<iframe>` (by the tag's `src`; the `data-src` of lazy loading does not count) from a host that a getbrolls source already serves, by the `url_hosts` of the registry (YouTube, including the embed host `youtube-nocookie.com`, and Instagram become a `resolve --url` of the video; TikTok and plugin sources get a hint). It looks as well for a player `<iframe>` from another site (only the neutral hint, because getbrolls does not read that player through the page) and for the element of the embedded player. With none of these, the hint is the manual path: open the page in the browser, DevTools > Network, filter by `m3u8` (or `mp4`), press play and pass the URL of the request to `resolve --url`. For browser DRM, the hint is the trailer or an official clip on YouTube/Instagram, or the original with `resolve --file`. License and creator stay unknown on both routes: the human `permit` is still mandatory. The log records only the host (`event=page_video`, `result=found|none|refused`, `reason`, `drm_flag`, `decoy`, `guessed`; `event=egress` for each proxy connection).

Diagnostics: `getbrolls providers` lists `direct_stream` and `embedded_player`.

## Source: local file

Import with resolve --file. No upload. Check the rights and approve the range before the cut. The hash detects a change in the source.

The type comes from the content of the file, not from its name: a video saved as `.png` is imported as a video, and the answer says so (`FILE_TYPE_MISMATCH`). Photos: JPG (also `.jfif`, `.jif` and `.jpe`), PNG, WebP, TIFF and BMP; a GIF counts as a video. Versions up to 2.6.5 went by the name, so they recorded a photo named `.tif` or `.jfif` as a video: run the same `resolve --file` again and the record becomes a photo. An approval that it had was about the video, so the answer (`FILE_TYPE_CORRECTED`) asks for a new preview and a new decision; a rejection stays. HEIC, HEIF, AVIF and camera RAW are refused: convert the photo to JPG or PNG. A photo that is broken or cut short, and an MP4, MOV, MKV, WebM, GIF, FLV, WMV or MXF cut short by an incomplete download or copy, are refused here too, and not later in the flow. An AVI or MPEG cut short is imported with the length that is really there. A video with one damaged part is accepted: only a range over that part is refused, and the message says so.

Diagnostics: `getbrolls providers`. A credential failure does not trigger scraping or another account.

## Stock libraries: search, preview and collection

Stock libraries are an optional route, used **only when the person explicitly asks for stock**; the editorial default is still the literal source of what the narration mentions. Pexels/Pixabay use their own keys from the environment or from the skill's private `.env`. YouTube does not depend on them. Run `search --provider pexels|pixabay --query coffee --limit 2 --intent illustrative --project /project`.

`preview --candidate ID --start 0 --end 5 --project /project` refreshes the media URL, gets the original into `.getbrolls-sources/` and generates the GIF/contact sheet. It keeps the remote ID, source and creator; there is no need to approve a poster before you see the motion. The approval stays pending. After review/decision/conditions, fetch uses the reviewed source.

You can also get the original from the official page and use resolve --file --source-url --creator. In that case the local ID is new. An unavailable API does not allow you to invent a candidate or claim a successful test.

## Plugins

> **Experimental:** `sdk_api` 1 may change in a minor version; plugins declare
> `requires_getbrolls`.

Besides the native sources, getbrolls accepts plugins that bring sources, download routes, commands (`getbrolls x`), license presets and exporters. There are four kinds in the repository's `plugins/` tree:

| Kind | Folder | How it reaches you |
|---|---|---|
| Official bridge to an external tool | `plugins/bridges/` (today, `hyperframes`) | Ships in the package; runs only if the folder's hash is the one the core pinned |
| Official plugin made for getbrolls | `plugins/getbrolls/` (none today) | Would ship in the package, like the bridges |
| Community plugin | `plugins/community/` | Written by third parties, in their own repository, listed by a marketplace |
| SDK example | `plugins/examples/<id>/` | Installed like any local plugin |

On your machine, every installed plugin lives in `$GB_HOME/plugins/<id>/` (default `~/.getbrolls/plugins/`), with an explicit opt-in. Installing always takes two steps:

```sh
getbrolls plugins --action install --source <plugin folder or git URL>
getbrolls plugins --action install --source <plugin folder or git URL> --yes --expect <sha256 from the preview>
```

The first one only shows the manifest, the permissions, the origin and the content `sha256`. After you read the code and the permissions, the second one installs and enables the plugin.

From a marketplace, the preview also brings `expect`, the value to confirm, and `next`, the ready-made confirmation command:

```sh
getbrolls plugins --action install --id <id>@<marketplace>
getbrolls plugins --action install --id <id>@<marketplace> --yes --expect <expect from the preview>
```

Plugin without permissions: `expect` is the content `sha256` itself. Plugin with permissions (listed in `permissions_added`): `expect` is another value, which binds the content to the permissions, and the `sha256` alone is refused.

- `plugins --action list` shows each plugin with its state (`disabled`, `enabled`, `suspended`, `incompatible`, `invalid`), the reason and the origin recorded at install; the official bridges are listed apart, in `official`. With `GB_PLUGINS` in the environment, a plugin left out of it appears as `disabled` with the reason "turned off by GB_PLUGINS".
- A local plugin is not verified by anyone: the hash pin only guarantees that the content is what the person approved. A folder copied by hand into `$GB_HOME/plugins/` stays `disabled` until `plugins --action enable --id <id>` (preview, then `--yes`). Content that changed after the pin leaves the plugin `suspended`: the preview of `enable` brings the `diff`, and confirming requires `--yes --expect <sha256>`.
- A local plugin with the id of a bridge or of an official plugin (`hyperframes`, `davinci`, `asr`, `analysis_*`) is refused.
- `environment --action list` shows the official bridges with version, pin `sha256` and state, without running their code. No `plugins` action touches them; `GB_PLUGINS=off` or the profile's `plugins` turns them off.
- `update`, `remove`, `enable`/`disable`, `check`, `new` and the marketplaces (`marketplace-add`, `-list`, `-update`, `-remove`, `search`) are explained, one by one, in the [MANUAL](MANUAL.md#plugins); the technical reference (git origin, `--commit`, `--subdir`, index format, `tier`) is in the [SDK](SDK.md#install-and-update).

A plugin source appears in `providers` with `plugin` (and `route`, when the
file comes through a plugin route). A `stage="fetch"` route downloads only at
`fetch`: to review before that, use `preview --candidate ID --start ... --end ...
--reference-only` (for a photo, `preview --candidate ID --reference-only`, without
`--start/--end`), then `approve`, `permit` and `fetch`. Plugin commands
run with `x --list` and `x <plugin> <command> --project <project> [--arg
NAME=VALUE]`; they only read the project, except for `analysis/`, which a
plugin with the permission `project_write: ["analysis"]` can write to.

`doctor` lists each plugin in `plugins[]` with status and reason, and `summary`
gets a `plugins` line when any of them is `failed`, `suspended`, `invalid` or
`incompatible`. `doctor --live` also tests the plugin sources: a
metadata-only source comes out `search_ok` with `refresh: "no_media_url (metadata-only source)"`,
a source with a route comes out with `refresh: "route"`, and the text of a `PluginError` (for example,
"Set PASTA_LOCAL_DIR…") appears in `detail`.

To write or review a plugin, start with the short path in
[PLUGIN_DEV_QUICKSTART.md](PLUGIN_DEV_QUICKSTART.md). The full reference is
in [SDK.md](SDK.md): manifest, `Provider`/`Route` contract, `PluginApi`,
what the core rewrites in the candidates, and the trust model (it is not a
sandbox). The example exporter is in
[`plugins/examples/exporter_example`](../plugins/examples/exporter_example/README.md)
(cut list in CSV). The other working examples are in
[`plugins/examples/pasta_local`](../plugins/examples/pasta_local/README.md)
(local archive, preview route and command) and
[`plugins/examples/banco_http`](../plugins/examples/banco_http/README.md)
(authenticated API, `fetch` route).

## Asset types and formats

| Type | Implemented origin | Preview | Final delivery |
|---|---|---|---|
| `video` | Local file; video search in the configured sources | GIF or poster/sheet; a remote video may be view only | MP4 of the approved range |
| `image` | Local PNG/JPG/JPEG/WebP/BMP/TIFF; photo from NASA and Commons (`search --media image`, `resolve --url`) | Still image, without `--start/--end` | Original still, copied after approval |
| `news_screenshot` | Playwright capture imported locally with its URL | Still image | Original PNG/JPG with provenance in the ledger |
| `web_screenshot` | Page capture imported locally with its URL | Still image | Original still with provenance |

Image search outside NASA and Commons, isolated audio as a final asset, and SVG are not implemented. Social downloads use the transports listed in [Sources and transports](#sources-and-transports). Do not announce a capability only because a type name exists. An animated GIF is the preview of a video; it does not replace the final file for editing.

### Editorial format

`RULES.md` accepts `native`, `reels` (9:16) or `horizontal` (16:9). The ledger records the native dimensions, the destination and `fit`: matches, needs_layout_review or unknown. A horizontal video can be a reference for Reels, but it needs a layout decision. The tool does not crop faces or text, does not upscale low resolution and does not convert every asset to a square.

Changing the format in the rules updates the report and invalidates an earlier approval. Files of earlier cuts are preserved; a new review uses another revision of the insert.

In the Storyboard, an image or GIF keeps its proportions. The default mobile capture is 390×844, not exactly 9:16; the composition of the video is a later decision. The source, script line, reason, creator and capture date stay with the asset.

### Project organization

A layout 1 project, created by `init`:

```text
video-01/
├── project.json             # layout 1: id, client, recipe, canvas, fps
├── RULES.md
├── BRIEF.md                 # plan of the video; with a script, the cNN beats come from sync
├── ROTEIRO.md               # optional: scenes, directives and lines (roteiro --action new)
├── aroll/                   # presenter, UGC and narration: cNN.mp4 or cNN-<take>.mp4 (+ .transcript.json)
├── assets/                  # components of the project (not the assets/ of the installation)
│   └── marca/  lettering/  sfx/  musica/  imagem/  composicao/  outros/
├── broll/                   # final video or image (fetch writes here)
├── analysis/                # media analysis
├── output/playwright/       # working screenshots and snapshots
├── entrega/                 # one folder NN-<beat>-<target> per beat (three digits from beat 100), generated by deliver
├── exports/                 # export --to <exporter>: <exporter>/001/ (with getbrolls-plan.json), 002/… and LATEST; the core never deletes
└── brolls/
    ├── manifest.json        # type, format, context and provenance
    ├── references.json      # explicit references and their reasons
    ├── events.jsonl
    ├── roteiro-reviews.jsonl  # human reviews of the script (append only)
    ├── roteiro-state.json   # scene ids already used; none comes back
    ├── candidates/
    ├── previews/            # poster, contact sheet, GIF
    ├── credits.md
    └── review.html
```

`brolls/` is the state folder of getbrolls in the project: the manifest, events, logs and the state of the script live there, even when the project does not collect any B-roll. `aroll/` and `assets/` are created by `init` (layout 1) or by `roteiro --action new`; in a 2.5 project without a script no new folder appears, and `assets --action list|where` does not create anything. `exports/` is created by the first `export` (`--dry-run` does not create anything).

In a layout 0 project (the 2.5 project, without `project.json`), the final clips are in `brolls/clips/` and a `broll/` folder is never read. `migrate --action apply` adopts a 2.5 project into layout 1 by adding only `project.json`, without moving the clips. In both layouts, `brolls/` holds the manifest, the previews and the logs. The trees of both layouts, the role of each log and the format of each file are in [SCHEMAS.md](SCHEMAS.md#project-layouts).

### Script and components

For anyone who wants finished content (today, 9:16 reels), `ROTEIRO.md` (the script file) describes the video scene by scene: `## Title`, one layout per scene (`[A-ROLL]` or `[A-ROLL: take]`, `[BROLL: target]`, `[SPLIT: left | right]`, `[FULL: target]`, `[UGC: description]`), layers (`[LETTERING: "text" | style]`, `[SFX]`, `[MUSICA]`, `[COMP]`, `[<plugin>:<name>]` from an enabled plugin) and the script line. An HTML comment is only valid as the id `<!-- cNN -->` that sync puts at the end of the title; when you duplicate a scene, do not copy that comment. An Obsidian comment (`%%`) after the frontmatter, an HTML element in the body, an invisible or text direction character and a stray CR are errors: they would hide text from the review. Only a `ROTEIRO.md` with `type: roteiro` in the frontmatter counts; a script that the person wrote on their own does not change the brief.

The workflow: `roteiro --action new --genero reels --tema "..."` creates the file with starter text (and, if the project has no `RULES.md`, one in the format of the script; without `RULES.md`, `check` uses the aspect ratio of the script). `init-brief` with the script in the project starts in the format of the script and with `"beats": []`; with the script in the project, the brief interview asks only about the video, sources and rights and writes `"beats": []`. `check` validates and shows the scene plan (components, where each layer enters in the line, duration). `review --by NAME --channel chat --statement "exact words" --expect <sha256>` records the human review, tied to the content: `--expect` is the `review.sha256` that `check` and `plan` show, and `review` refuses if the script changed after the version that was shown. `plan` shows the sync without writing. `sync` writes the scene ids in `ROTEIRO.md` and the beats `cNN`, `cNN-a` and `cNN-b` in `BRIEF.md`. While `BRIEF.md` does not reflect the script (there was never a sync, a scene has no id, or the scenes ask for beats that differ from the active ones), `status` points to the `roteiro-check` step (a script without a valid review: sync would refuse it) and, once it is reviewed, to `roteiro-sync`. When it is up to date, collection goes on as usual with `brief --beat cNN`, and for a script without a B-roll scene the CLI only says that the script does not ask for B-roll.

Only a change to the target of a beat that is already approved needs `--confirm-target-change` (the approvals go back to pending); a change to the line only gives a warning. Scene ids are never reused. A removed scene leaves its beat retired (`"retired": true`): it stays in `BRIEF.md`, is left out of `brief`, `status` and `deliver` (which lists it in `retired`), and candidates and clips stay intact. Before it writes, sync copies `ROTEIRO.md` and `BRIEF.md` to `*.sync.bak`; `new --force` keeps the previous script in `ROTEIRO.md.bak` (or `ROTEIRO.md.<date>.bak`, when there is already a `.bak`).

Components are found by name: first in `assets/<type>/` of the project, then (in a project whose `project.json` has a registered client) in `<client folder>/assets/<type>/`, and last in the personal library `$GB_HOME/assets/<type>/` (default `~/.getbrolls/assets/<type>/`). `assets --action list|where` shows where each one is. Music, SFX, image and brand files record their license in `<name>.licenca.json` (`origem`, `licenca`, `credito`) next to the file. Whoever assembles the video points to the folder of the final clips, not to `entrega/`, which is renumbered when the order changes. That folder is `broll/` in a layout 1 project (with `project.json`) and `brolls/clips/` in layout 0. A layout 1 project requires getbrolls 2.6 or newer, and its Storyboard shows the final clips only when it is opened with `serve`. Guide for the agent, with the complete format: [`references/roteiro.md`](../references/roteiro.md).

A script that is reviewed and synced becomes an editing project with `export --to <exporter> --project <project>`, through an exporter of an enabled plugin (the SDK example is `exporter_example`). Each export is a new folder, `exports/<exporter>/001/`, `002/`…, with `LATEST` holding the number of the newest one, and the core never deletes, overwrites or merges an export folder: what you edit in there is yours. `--dry-run` shows what would be written. Each clip that `deliver` would leave out is left out here too, and `warnings` names it with the reason. A clip already frozen by `deliver` goes in as a hardlink (do not edit it in place); a clip that is still writable goes in as a clone or copy, like A-ROLL and components.

The voice of each scene: the recorded A-ROLL (`aroll/cNN.mp4` or `aroll/cNN-<take>.mp4`) sets the duration of the scene. The word-by-word captions come, in this order, from `aroll/<same name>.transcript.json` next to the video (words `[{"text", "start", "end"}]` in seconds), from the transcript in `analysis/media/<media_id>/transcript.json` of the same media and, without either of them, from an estimate. A problem in one source becomes a warning, and the export never fails because of it.

`export --to hyperframes` (and `--to davinci`) is refused with exit code `2`: export is only for plugin exporters. getbrolls collects and delivers the clips; HyperFrames itself assembles and renders a HyperFrames project, and the official bridge ([`plugins/bridges/hyperframes`](../plugins/bridges/hyperframes/README.md)) only does the handoff between the two. `davinci`, `asr` and `analysis_*` are reserved official ids, without a plugin in this version. Steps and gates of the export: [`references/roteiro.md`](../references/roteiro.md#export-from-the-script-to-the-editing-project).

Memory is per project. To consult the references of another project, use `references --project /path/previous` with the person's authorization. The examples guide the next search; they never transfer an approval or a license automatically.

### Clients and recipes

A client is a folder of yours, registered with `client --action add --slug acme --root <folder>`: it gets `client.json`, `assets/<type>/` (the brand files, SFX and music tracks that the client reuses in every project), `recipes/` and `projetos/`. In a project created with `init --client acme`, each component is looked up first in the project, then in the client's `assets/` and last in the personal library; A-ROLL always belongs to the project.

A **recipe** is the sealed format of a finished video: scenes, screen layout, style and components, in an immutable version. getbrolls finds, lists, checks and uses recipes; it does not seal recipes, and in this version no command creates a new version.

1. **Where it lives.** Each version is in `<client folder>/recipes/<slug>/<N>/`, with the ref `cat:getbrolls/recipe/acme.<slug>@<N>`, and is read-only. `.licenca.json` files, approvals, A-ROLL, `brolls/` and clips never go in. If you edit or add a file by hand, the version is no longer intact. The internal format is in [SCHEMAS.md](SCHEMAS.md).
2. **Check.** `recipe --action list` lists the versions; `recipe --action show --ref acme.<slug>@1` checks each file by its sha256 and answers `intact` with the `problems` (without `@N`, the latest version). Both only read.
3. **Create the project.** `init --recipe <slug>@1 --client acme --tema "Topic of the video" --project <new folder>` only runs with an intact recipe. It writes `project.json` (client, ref, frame size and fps of the recipe, or those of `--canvas`/`--fps`), a draft `ROTEIRO.md` with one scene per scene of the recipe, and the components. What the client folder already has (same name, same sha256) stays there; the rest is copied to `assets/<type>/` **without a license**, with the warning `LICENCE_NOT_TRANSFERRED` for brand, sfx, music and image. No manifest, candidate, clip or approval comes from the recipe.
4. **Lock.** `recipe.lock.json` at the root of the project holds the ref, the sha256 of `getbrolls-recipe.json` and, per item, the level (`client` or `project`), the path and the sha256. `status` and `export` warn with `RECIPE_LOCK_DRIFT` when the item found today has another sha256, is gone, or the lock does not match `project.json`. The size and mtime of each item are only a cache: when they equal those of the file, `status` does not recalculate the sha256.

Formats: [`schemas/recipe.schema.json`](../schemas/recipe.schema.json), [`schemas/components.schema.json`](../schemas/components.schema.json) and [`schemas/recipe_lock.schema.json`](../schemas/recipe_lock.schema.json).

## Capture news and pages in the browser

Optional workflow for the agent with the [official Playwright CLI](https://github.com/microsoft/playwright-cli). It requires Node.js/npm/npx and an available browser. The skill does not include a browser or cookies. The plan uses lists of arguments, not an eval of user content.

### Prepare

```sh
getbrolls rules --project ./video-01
getbrolls references --project ./video-01
getbrolls browser-plan --url https://www.nasa.gov/news/recently-published/ --project ./video-01
```

Windows PowerShell:

```powershell
getbrolls rules --project .\video-01
getbrolls references --project .\video-01
getbrolls browser-plan --url https://www.nasa.gov/news/recently-published/ --project .\video-01
```

First read the editorial rules and the approved and rejected references. Give priority to `preferred_domains` in browser searches and do not use `blocked_domains`. Example queries: subject + entity + preferred site. Check the real URL you found; do not invent results.

In the clone or plugin, set `GB_SKILL_DIR` to the installed folder. With uv or pipx, use the [runtime executable](#browser--instagram). The examples below use the local CLI prepared as described in [Installation](#installation). `browser-plan` always gives the equivalent form through `npx`, which gets the CLI from npm when needed.

The blocks in this section show the macOS form. In Windows PowerShell, replace `bash "$GB_SKILL_DIR/scripts/playwright.sh"` with `& "$env:GB_SKILL_DIR\scripts\playwright.ps1"`; the arguments that follow are the same. Use paths of your system for the project.

The plan returns the commands `open`, `resize`, `snapshot` and `screenshot`, a unique path and the type enabled for the capture. Run them in order and inspect the snapshot before any interaction. Working example:

```sh
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls open https://www.nasa.gov/news/recently-published/ --headed
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls resize 390 844
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls snapshot
# After you select the news story by a reference of the current snapshot:
# ... click REAL_REF
# ... snapshot
# Use the capture path given by browser-plan:
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls screenshot --filename=./video-01/output/playwright/news.png
```

Windows PowerShell:

```powershell
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls open https://www.nasa.gov/news/recently-published/ --headed
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls resize 390 844
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls snapshot
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls screenshot --filename="$env:GB_PROJECT\output\playwright\news.png"
```

`resize` changes the visible area to the mobile layout. It is not a complete emulation of device, touch or user agent. For horizontal, set a desktop viewport in RULES. Full-page capture is configurable, but long screenshots do not automatically fit in a 9:16 insert: select a readable part and keep the origin. Do not distort the page to fill the frame.

### Check and import

- Check the headline, author, date of the news story, final URL and whether the images loaded. Record the capture date separately from the publication date.
- If the content is behind a login or paywall, record that it is unavailable; do not try to get around it. The agent only uses access authorized by the person.
- Take a new snapshot after you navigate or change the page significantly. Never reuse stale references.
- Check the screenshot visually before you import it. Do not turn an error or cookie banner into an approved asset.

```sh
getbrolls resolve --file ./video-01/output/playwright/news.png --asset-type news_screenshot --source-url REAL_URL --title "Real headline" --creator "Creator as stated" --captured-at "2026-09-15T12:00:00-03:00" --shot news-01 --project ./video-01
getbrolls preview --candidate ID --narration "Line from the script" --reason "The news story proves the event mentioned" --project ./video-01
getbrolls review --project ./video-01
```

On Windows, use PowerShell paths, for example `getbrolls resolve --file "$env:GB_PROJECT\output\playwright\news.png" ... --project "$env:GB_PROJECT"`.

Replace the example metadata with the real data. A still image does not require `--start/--end`. If only `web_screenshot` is enabled, use that type. Review, rights decision, fetch and reference follow the regular workflow.

Do not run `close-all` or close tabs of other projects. When you finish, end only the session created for the capture. If the agent's environment requires another browser transport, keep the same sequence and metadata with its authorized tools.

## Instagram: browser/Playwright, two streams and MP4

The Instagram workflow uses the module `scripts/getbrolls/instagram_pairs.py` (in the installed package: `-P -m getbrolls.instagram_pairs`, with the same arguments, run by the Python of the package, the one in `install.cli.argv[0]` of `doctor`; see [Install as a package](#install-as-a-package)). The capture happens in the browser session authorized by the person; the module takes the captured pairs of video and audio. See also [recovery and audit](#instagram-recovery-and-audit).

### 1. Open the Reel and capture the sources

Use the real URL of the Reel in the authorized session. **If the person named a signed-in Chrome, reuse that Chrome through the agent's plugin**, within what the tools and policies of the host allow. Do not open another session without need. With the official Playwright extension available, the alternative you can run is:

With uv or pipx, use the [runtime executable](#browser--instagram). The examples below use the clone on macOS. In Windows PowerShell, replace the start `bash "$GB_SKILL_DIR/scripts/playwright.sh"` with `& "$env:GB_SKILL_DIR\scripts\playwright.ps1"` and keep the arguments.

```sh
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls-instagram attach --extension=chrome
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls-instagram tab-list
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls-instagram tab-select OBSERVED_INDEX
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls-instagram goto "$REEL_URL"
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls-instagram snapshot
```

Windows PowerShell:

```powershell
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls-instagram attach --extension=chrome
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls-instagram tab-list
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls-instagram tab-select OBSERVED_INDEX
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls-instagram goto "$env:REEL_URL"
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls-instagram snapshot
```

`OBSERVED_INDEX` comes from `tab-list`. The Playwright extension is not the extension of the Codex plugin; when only the latter is connected, control Chrome through it. Without an existing session, the tools and policy of the host decide: only if the host allows it, `open "$REEL_URL" --headed` creates a separate session, and the person does any required login in that session; the agent never asks for the password. Without permission from the host, explain this and accept the MP4 that the person provides.

#### Capture from the page's network traffic

1. In the snapshot, check the URL/code of the Reel, the profile and the caption. Inspect only that post.
2. Start recording the responses before you play or reload the Reel. In the plugin with CDP: get the `cdp` capability, read its documentation, send `Network.enable`, keep the cursor of `readEvents` and watch `Network.responseReceived` after playback. In the installed Playwright CLI, the commands are `requests` and `response-body` (not `network`).
3. Examine the responses of the page and of the DASH manifest that contain the **same code/ID of the Reel**. Use the response or document you observed; do not invent endpoints. If the manifest is in JSON, decode the manifest field and then its XML. Identify the video/audio `AdaptationSet` by `mimeType`/`contentType`, select their `Representation` and `BaseURL`, and preserve the signed parameters. Prefer video up to 1080p when available.
4. If there are only segment requests, match the representations to the same Reel. In the real run, the `efg` parameter in base64 JSON identified the same `xpv_asset_id`, duration and `vencode_tag` of video/audio; this told the active Reel apart from preloaded recommendations. Also compare the duration and dimensions of the player and inspect the downloaded content.
5. The URLs observed in this format had `bytestart`/`byteend`, explicit range selectors. To get the complete file, and only if the host and the service allow the method, remove **only these two range parameters** and preserve all other parameters and the signature exactly as captured. Do not remove `oh`, `oe` or unknown parameters. Validate the duration and the complete decoding; a fragment or HTTP 206 does not prove a complete download. If the CDN rejects the complete URL, recapture the representation through the manifest only if the expiration of the URL is confirmed (for example, the `oe` of the signature has already expired) and by the same authorized route; without confirmation, stop and diagnose. Do not change the signature or credentials.
6. Write only the two selected URLs in private configs. Never export cookies, authentication headers or the whole profile to the package.

Example of inspection with the CLI, with the sensitive output kept in the project:

```sh
umask 077
mkdir -p "$GB_PROJECT/work/instagram-configs"
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls-instagram requests > "$GB_PROJECT/work/instagram-configs/requests.private.txt"
# The agent inspects the local file and chooses the index of the Reel's response.
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls-instagram --raw response-body OBSERVED_INDEX > "$GB_PROJECT/work/instagram-configs/reel-response.private.txt"
```

On Windows, the POSIX 0600/0700 has no equivalent: the permission of the folder is its ACL. The Windows PowerShell form creates the folder inside the project and restricts its ACL, without inheritance, before it writes the responses. The ACL allows the owner (whoever creates the folder; in an elevated session, under the Windows ownership policy, the Administrators group), SYSTEM and Administrators. getbrolls itself does one more step: after the grant, it writes the whole DACL with `icacls <parent-folder> /restore`, which also removes the explicit entry of the account that created the file. The snippet below is the short form and leaves that entry. The exact ACL of the private files and folders that getbrolls creates by itself is in [Private files and folders](SECURITY.md#private-files-and-folders).

```powershell
$ConfigDir = Join-Path $env:GB_PROJECT 'work\instagram-configs'
New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null
& "$env:SystemRoot\System32\icacls.exe" $ConfigDir /grant:r '*S-1-3-4:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' /inheritance:r | Out-Null
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls-instagram requests |
  Set-Content -Encoding UTF8 (Join-Path $ConfigDir 'requests.private.txt')
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls-instagram --raw response-body OBSERVED_INDEX |
  Set-Content -Encoding UTF8 (Join-Path $ConfigDir 'reel-response.private.txt')
```

`response-body` saves binary bodies to a file and reports the path. For a text response, the agent analyzes the JSON/XML it observed and writes the configs below; there is no built-in automatic capture parser. If the tool does not offer responses or a manifest, or the host forbids replaying the URLs, say so and accept the MP4 that the person provides (`resolve --file`) or another allowed source. Do not replace the origin with stock, and do not read the profile, cookies or traffic by another path.

Choose the two representations **of the same Reel** by the manifest/identifier and the content, not simply the first two MP4s of the page. Recommendations and preloading may belong to other videos. A `blob:` URL is an internal reference of the player and does not work with curl; use the real HTTPS CDN URL that the page requested. Preserve the signed query that the request needs.

Save the configs in `<project>/work/instagram-configs`, with private permissions; capture the video URL and the audio URL separately. This example describes the format; it does not contain usable URLs:

```text
# 01_REEL_video.conf
url = "REAL_HTTPS_URL_OF_THE_VIDEO_STREAM"
# 01_REEL_audio.conf
url = "REAL_HTTPS_URL_OF_THE_AUDIO_STREAM"
```

These are **two files**, with the same prefix and the suffixes `_video.conf` / `_audio.conf`. The collector reads `url` and optionally `output`. It accepts only public HTTPS, without credentials, a local host or a private IP, resolves every address of the host and pins curl to a validated public IP. Redirects are refused. `output` is confined to the configured root and batch outputs are confined to the requested folder; existing files are not overwritten. It does not pass arbitrary headers to curl. If the source requires headers or cookies besides the URL, do not invent support: record the need, use the authorized browser tool to get the parts inside the project, and record `output` in the config to reuse them. Do not expose cookies or signed URLs in the reports or in the Storyboard.

### 2. Download both channels, join and check

```sh
python3 "$GB_SKILL_DIR/scripts/getbrolls/instagram_pairs.py"   --video-config "$GB_PROJECT/work/instagram-configs/01_REEL_video.conf"   --audio-config "$GB_PROJECT/work/instagram-configs/01_REEL_audio.conf"   --output "$GB_PROJECT/sources/instagram/01_REEL.mp4"   --parts-dir "$GB_PROJECT/work/instagram-parts"   --config-output-root "$GB_PROJECT"   --summary-json "$GB_PROJECT/work/instagram-summary.json"
```

Windows PowerShell:

```powershell
python "$env:GB_SKILL_DIR\scripts\getbrolls\instagram_pairs.py" `
  --video-config "$env:GB_PROJECT\work\instagram-configs\01_REEL_video.conf" `
  --audio-config "$env:GB_PROJECT\work\instagram-configs\01_REEL_audio.conf" `
  --output "$env:GB_PROJECT\sources\instagram\01_REEL.mp4" `
  --parts-dir "$env:GB_PROJECT\work\instagram-parts" `
  --config-output-root "$env:GB_PROJECT" `
  --summary-json "$env:GB_PROJECT\work\instagram-summary.json"
```

The script downloads with curl, maps the video of the first input and the audio of the second, normalizes to H.264/yuv420p + AAC and checks the streams with ffprobe. If the URL expired, recapture it in the browser. An access error does not mean that the platform is reference only.

### 3. Batch and duplicate audio

```sh
python3 "$GB_SKILL_DIR/scripts/getbrolls/instagram_pairs.py"   --config-dir "$GB_PROJECT/work/instagram-configs"   --output-dir "$GB_PROJECT/sources/instagram"   --parts-dir "$GB_PROJECT/work/instagram-parts"   --config-output-root "$GB_PROJECT"   --layout flat --fail-on-duplicate-audio   --summary-json "$GB_PROJECT/work/instagram-summary.json"
```

Windows PowerShell:

```powershell
python "$env:GB_SKILL_DIR\scripts\getbrolls\instagram_pairs.py" `
  --config-dir "$env:GB_PROJECT\work\instagram-configs" `
  --output-dir "$env:GB_PROJECT\sources\instagram" `
  --parts-dir "$env:GB_PROJECT\work\instagram-parts" `
  --config-output-root "$env:GB_PROJECT" `
  --layout flat --fail-on-duplicate-audio `
  --summary-json "$env:GB_PROJECT\work\instagram-summary.json"
```

In a batch, keep the audio hash gate on. Two Reels can legitimately have the same audio; when there is a collision, check that the pair is the right one and do not ignore the detection automatically. `--force-download` downloads again. `--no-prefer-config-output` only avoids the file named in the config; it can still reuse `parts-dir`. To discard a suspicious part, use `--force-download` after you recapture the URLs, or a new parts folder. Preserve earlier files before you replace them.

### Batches and pacing

A hundred Reels at once, with no pause, is the fastest way to lose the account. The CLI does not sleep: it says **how long** to wait. For a pacing limit or a temporary limit, the agent waits as long as the CLI says; with a login, a challenge, a refusal or an unknown cause, it stops and diagnoses, because waiting does not authorize anything. The state is in `<project>/work/queue.json` (private, atomic write, permission 0600) and never contains a signed URL, only the normalized public URL of each post.

```sh
getbrolls queue --action add --provider instagram --project "$GB_PROJECT" "$REEL_URL_1" "$REEL_URL_2" --url "$REEL_URL_3"
getbrolls queue --action next --project "$GB_PROJECT"
# {"item": {...}} → capture the pairs of that Reel and run instagram_pairs.py
# {"item": null, "wait_seconds": 83, "resume_at": "..."} → pacing or temporary limit: wait 83 s and call next again
#   (reason cooldown = temporary limit, 429: wait and go back to the same scope; if the block comes back, stop)
# next exits with 1 and "The instagram queue stopped at ..." → access refused: stop and diagnose with the person
getbrolls queue --action mark --id instagram:CODE --done --project "$GB_PROJECT"
getbrolls queue --action mark --id instagram:CODE --failed --reason "curl 22 HTTP 429" --project "$GB_PROJECT"
getbrolls queue --action status --project "$GB_PROJECT"
```

Windows PowerShell uses the same arguments with `$env:GB_PROJECT`.

- `add` accepts `--provider instagram|tiktok|youtube`, positional URLs and repeated `--url`; the URL is normalized by the same resolver as `resolve`, and duplicates are ignored. Each item starts as `pending`.
- `next` returns an item when the pacing allows it, or when there is already an `active` item waiting for `mark`; in that second case it repeats the same item, without restarting the clock (`reason: "active"`). When it returns a new item, it marks it `active`. When there is nothing to return, it answers `wait_seconds`, `resume_at` and `reason` with exit code 0 and `item: null`; `reason` can be `pace`, `max_per_hour`, `max_per_day` (wait), `cooldown` (temporary limit of the source, 429: wait and go back to the same scope; if the block comes back, stop) or `empty` (queue without pending items, nothing to wait for). A source **stopped** by an access refusal does not wait: when only its items are pending, `next` exits with 1, `INVALID_DATA` and "The `<provider>` queue stopped at `<time>`", without `resume_at`, and does not hand out any of its items; the other sources go on. `--provider` limits the queue to one source.
- `mark --id ID --done|--failed|--skipped [--reason "..."]` closes the item and reads `--reason` as one of three types (a refusal wins over a limit word in the same text):
  - **pacing limit** (`429`, `rate limit`, `request limit`, `too many requests`; in Portuguese, `limite de requisições`): opens a **cooldown** of 30 min, which doubles each consecutive time (1 h, 2 h, 4 h; limit 4 h); one `--done` resets the count. The cooldown is pacing, not permission: wait as long as the CLI says and go back to the same scope.
  - **access refusal** (`login`, `challenge`, `captcha`, `checkpoint`, `401`, `403`, `unauthorized`, `forbidden`, `access denied`, `signed-in session`, `blocked the IP`, `IP blocked`; in Portuguese, `acesso negado`, `sessão de acesso`, `bloqueou o IP`, `IP bloqueado`): **stops** the queue of that source, without a cooldown and without `resume_at` (`providers.<provider>.stopped` in `work/queue.json`). Waiting does not authorize anything: stop and diagnose with the person.
  - any other text: only the item fails.

  An expired URL that the collector confirmed (`stopped_by` `recapture`, below) does not stop the queue: recapture only by the same authorized route.
- `resume --provider PROVIDER --by NAME --phrase "EXACT WORDS" --expect AT` clears the stop. The person decides and says so in the conversation: run it only after they confirm that access is back, with their name and their exact words; `AT` is the `stopped.at` of `status` that they saw. If any of the three is missing, or if `AT` is not the one of the stop recorded now, it refuses and changes nothing. Only the `stopped` key goes away (the cooldown, counts and items stay); who cleared it and with which words is kept in `providers.<provider>.last_resume`. The agent never runs it without that confirmation and never invents the words, and editing `queue.json` to get around the stop is also forbidden. Details in [CLI_CONTRACT.md](CLI_CONTRACT.md#queue-queue).
- `status` lists the counts (`pending`, `active`, `done`, `failed`, `skipped`), the cooldown, the stop (`providers.<provider>.stopped`) and the next allowed time by source. The `status` of the project also shows one line about the queue and the `queue` key, without writing anything.

Defaults by source: when no variable or rule is set, the time between items is drawn at random from the range below and counted from the item that was returned. The limits count `done`/`failed` items in the last hour and in the last 24 h:

| Variable | Instagram (default) | TikTok / YouTube (default) |
|---|---|---|
| `GB_PACE_MIN_S` / `GB_PACE_MAX_S` | 45 / 120 s | 15 / 40 s |
| `GB_MAX_PER_HOUR` | 20 | 20 |
| `GB_MAX_PER_DAY` | 60 | 60 |

`GB_PACE_MIN_S`, `GB_PACE_MAX_S`, `GB_MAX_PER_HOUR` and `GB_MAX_PER_DAY` are **global**: once set, the same value applies to every source and replaces all the defaults above. To set a different pacing for each source, use the optional `pacing` block in RULES.md, `"pacing": {"instagram": {"min_s": 60, "max_s": 180, "max_per_hour": 15, "max_per_day": 40}, "tiktok": {...}}`; the environment variable, when set, wins over the rule of the project.

`queue --action next` has to read the project's `RULES.md` (the `pacing` block is in it): if the file is not valid or cannot be read, the command exits with `1` and `error_code` `INVALID_DATA` and does not hand out an item, because the pacing must not silently become the faster default. Fix `RULES.md` (or rename it and run `init-rules --project PROJECT` to create a clean one) and try again. Without `RULES.md`, the default pacing applies. The other queue commands (`add`, `mark`, `resume`, `status`) go on, with the warning `RULES_UNAVAILABLE`.

In the collector, run the batch with `--pace 20-60 --max-per-run 25 --continue-on-error --project "$GB_PROJECT"`: a random pause between pairs (never before the first; `--pace 0` turns it off), at most 25 pairs per run (the rest comes out as `skipped`, reason `max-per-run`), and a failure recorded per stem without stopping the others. The summary JSON is rewritten after each stem with `status` `done|failed|skipped`, and the process exits with 1 when there is a failure. curl does not try again, so a refused item costs one request. The CDN response decides the rest: a **429** ends the batch at once (the rest comes out as `skipped` with reason `cooldown`) and records the cooldown in the queue (with `--project` and a `work/queue.json` in the project); a **403 whose signed URL has an `oe` that expired more than 300 s ago** is an expired URL (with `--continue-on-error` the batch stops there, the rest `skipped` with reason `recapture`): recapture it by the same authorized route; **any other 403, or a 401**, is a refusal: the batch ends as a fatal error (the rest `skipped` with reason `aborted`, exit code 1) and the queue records the stop of that source, without a cooldown. With the queue stopped, the collector with `--project` exits with 1 before any request. **Always use `--project "$GB_PROJECT"` in the collector**, not `--config-output-root`: without it there is no queue to read, the stop is never recorded and the batch runs outside the queue. When you see any of the three, stop and do not insist; details in the collector table in [CLI_CONTRACT.md](CLI_CONTRACT.md#queue-queue).

For the yt-dlp routes, the base command already includes `--sleep-requests 1 --sleep-interval 3 --max-sleep-interval 8`; `GB_YTDLP_SLEEP=req,min,max` adjusts it. In the APIs of the sources, a pause that the source asks for with `Retry-After` is respected up to 60 s: once for an HTTP 429, and within the usual three attempts for a 5xx. Above that, or when the pause cannot be read, the command stops, and the error gives the wait that was requested. A download is a single request: a 429 or a 503 stops it, and the error says how long to wait. Wait that long before you run the command again.

### 4. Continue in the regular B-roll workflow

```sh
getbrolls resolve --file "$GB_PROJECT/sources/instagram/01_REEL.mp4" --source-url "$REEL_URL" --creator "$CREATOR" --shot instagram-01 --project "$GB_PROJECT"
getbrolls preview --candidate "$LOCAL_ID" --start 0 --end 5 --reason "Range of the Reel selected for review" --project "$GB_PROJECT"
getbrolls review --project "$GB_PROJECT"
```

Windows PowerShell uses the same arguments with `$env:GB_PROJECT`, `$env:REEL_URL` and `$env:CREATOR`.

Use the local ID that was returned and a range that fits in the video. Check the sync, identity and content visually; the presence of audio does not prove that it is the right audio. The candidate stays pending; the agent never approves on its own. Approval always comes from a person: through the Storyboard (`import-review`) or through explicit words in the chat (`approve --by NAME --channel chat --statement "exact words"`, with `--statement` required in the chat channel). Never infer it from silence. Downloading the parts to inspect the media is preparation, separate from the approved final cut.

### Installation test

`python3 scripts/getbrolls/instagram_pairs.py --help` on macOS or `python scripts/getbrolls/instagram_pairs.py --help` on Windows must work from the skill folder. The suite tests distinct local pairs, real joining, path confinement, pinning to public DNS addresses and detection of duplicate audio. A local test does not prove live capture, login or CDN; [Quality and evidence](QUALITY.md) identifies that evidence separately.

## Instagram: recovery and audit

Download and organize Reels in the getbrolls workflow: capture direct CDN URLs as pairs of `*_video.conf` + `*_audio.conf`, download the separate parts, merge them with `ffmpeg` and validate that the final MP4 has the right video and audio.

### When to use it

Use it when:

- `yt-dlp` fails on Instagram with `empty media response`.
- There are curl configs generated by a browser or devtools for Reels.
- You suspect duplicate or swapped audio in a local MP4.
- You need to download Reels again, in an organized way, before you transcribe or reuse the material.

### Operational reference

The complete process is documented in:

[Capture and download process](#instagram-browserplaywright-two-streams-and-mp4)

Read the reference before you change the module. The private files are in the work folder of the project:

`<project>/work`

Do not copy signed CDN URLs into the skill. They expire, can carry a session or signature, and belong to the working material, not to the runtime of the skill.

### Main script

Use:

`$GB_SKILL_DIR/scripts/getbrolls/instagram_pairs.py`

Dependencies:

- Python 3.11 to 3.14 (`python3` on macOS; `python` on Windows)
- `curl`
- `ffmpeg`
- `ffprobe`

The script never prints the signed URL; it only shows the source `.conf` file and the destination.

### Single Reel workflow

For one pair of configs:

```bash
python3 "$GB_SKILL_DIR/scripts/getbrolls/instagram_pairs.py" \
  --video-config /path/to/01_CODE_video.conf \
  --audio-config /path/to/01_CODE_audio.conf \
  --output /path/to/output/01_CODE.mp4 \
  --parts-dir /path/to/work/instagram_parts \
  --config-output-root /path/to/root_that_resolves_conf_output_lines \
  --summary-json /path/to/output/01_CODE.summary.json
```

### Batch workflow

For a folder of configs:

```bash
python3 "$GB_SKILL_DIR/scripts/getbrolls/instagram_pairs.py" \
  --config-dir /path/to/curl_configs \
  --output-dir /path/to/outputs \
  --parts-dir /path/to/work/instagram_parts \
  --config-output-root /path/to/root_that_resolves_conf_output_lines \
  --layout auto \
  --fail-on-duplicate-audio \
  --summary-json /path/to/outputs/instagram-download-summary.json
```

Layouts:

- `auto`: keeps a username subfolder for stems in the format `<username>_<rank>_<code>` and uses a flat output for stems `<rank>_<code>`.
- `student`: forces the output `<output-dir>/<username>/<rank>_<code>.mp4`.
- `flat`: always writes `<output-dir>/<stem>.mp4`.

### Reuse of config outputs

The config can set `output = "work/..."`. By default, the module tries to reuse that file if it already exists, and resolves the path through `--config-output-root`. If it does not exist, the module downloads from the signed URL of the `.conf`.

Use `--force-download` when you must download again from the signed URL.

Use `--no-prefer-config-output` when the file named by `output =` is suspicious and must not be reused (to also invalidate parts already saved, use `--force-download` or a new parts-dir).

### Duplicate audio gate

Always use `--fail-on-duplicate-audio` in a batch. This gate extracts the AAC from the outputs and fails if two final MP4s have the same audio sha256, so that different videos do not receive the same stream by mistake. In the summary, the second file is `failed` and its `reason` names the two files; the batch ends with exit code 1.

For a manual audit:

```bash
for f in /path/to/videos/*.mp4; do
  tmp="$(mktemp -d /tmp/getbrolls-audiohash-XXXXXX)"
  ffmpeg -nostdin -v error -i "$f" -map 0:a:0 -c copy "$tmp/audio.aac"
  shasum -a 256 "$tmp/audio.aac"
  rm -rf "$tmp"
done
```

### Recommended project folders

Keep the final media in a source folder, and never overwrite it without a backup:

```text
<project>/sources/instagram/<profile>/<rank>_<code>.mp4
<project>/sources/instagram/<profile>/<rank>_<code>.summary.json
<project>/work/instagram_parts/<stem>_video.mp4
<project>/work/instagram_parts/<stem>_audio.mp4
```

When the media replaces a broken version, first create a backup with a timestamp next to the file:

```text
<file>.backup-audio-bug-YYYYMMDD-HHMMSS.mp4
```

### After the download

Run in this order:

1. `ffprobe`/summary JSON: confirm the video and audio streams.
2. Hash gate: confirm that audio tracks that should be distinct are not duplicated.
3. Transcription, if the project uses one.
4. Curation/tagging: recreate the derived files from the correct transcript.
5. Record: keep the summary and the commands with the project.

### Security

Do not read or print cookies, `.env`, browser credential stores or tokens. Use signed CDN URLs already captured in `.conf` as a temporary operational source. A collection request authorizes the capture of the URLs of that post, in that session. It covers only that: the tools and policies of the host come first, and the request does not grant a tool that the host does not have or a method that the service forbids. If the host does not expose network responses or forbids replaying the URLs, say so and accept media provided by the person or another allowed source; never read the profile, the cookies or the traffic by another path. Ask for access only if a required session or authorization is missing. The capture is temporary and operated by the agent, as described in [Instagram in the browser](#instagram-browserplaywright-two-streams-and-mp4).

## Storyboard

`getbrolls review` generates `brolls/review.html` with its own CSS and JavaScript embedded; the typography uses system fonts; images and GIFs are in `previews/`.

1. Resolve the authorized original and use a distinct `--shot` for each insert.
2. Run `preview` with a range, `--narration` (the exact line, when provided; leave it out if there is none) and `--reason` (the reason for the source).
3. The top shows the insert in its own proportions; on the right, the line and the source with the frames of the shot; at the bottom, the decision bar. With the frame of the person (see [The assembled scene](#the-assembled-scene)), the top and the gallery show the scene: the B-roll above and the person below. The gallery starts still. The GIF plays only in the selected shot; click to switch between still and animation. The reduced motion preference is respected.
4. The fixed bar at the bottom of the screen has the arrows at the ends and the decision in the middle: ✕ rejects, **Ask for changes** opens the comment (required) and the suggestion of another source, ✓ approves. A request counts only after its confirm button: until then **Save decisions** stops and names the shot, and **Close comment** keeps the text as a comment only. Each card in the gallery has the same three buttons, so you can decide without opening the shot. Each decision in the bar opens the next pending shot, and **Undo** goes back to the last one. On the keyboard: `A` approves, `J` asks for changes, `R` rejects, `N` opens the next pending shot, `Z` undoes, `←` and `→` change shots. When nothing is pending, **Save decisions** is highlighted. Export JSON to return the decisions. The PDF button generates a still version of the shots with sources and comments.
5. Import with `import-review --by`. A file that the page saved in the project can always be imported: a save that the import would refuse (more than 2 MB of decisions, for example) is refused on the page, with the reason, and the page downloads the file instead. `import-review --file` reads up to 4 MB, because a downloaded file, or one saved by a version up to 2.6.5, takes more space for the same decisions. Only what the person changed on the page is recorded and signed with that name: each saved shot also says what the page got (`review`) and when the person decided it (`updatedAt`, `null` when nobody touched the shot), and a shot that comes back the same keeps its decision as it was, with the name, words, channel and date that it had. A shot rejected in the chat shows as rejected on the page. In the answer, `applied` lists what was recorded (`id`, `state`, `comment`, `suggestion`, and `decision`, which is `false` when only the comment or the link changed), `imported` is how many they are, `unchanged` counts the shots left alone, and `skipped` gives the reason for each decision that did not go in. A shot left pending is never a decision. The project, IDs, signature of the range and source, and version of the decision (`reviewEpoch`) are validated. A change of range or a replaced decision invalidates the earlier export. So do another rejection of the same shot and a line, reason or context image that `preview` changed, even if the old one comes back later. If the review is out of date, generate the Storyboard again, check it and export again; do not change signatures by hand. A Storyboard exported before 2.4 is still accepted through the old epoch (`legacy_review_epoch`), but only while the item has not changed: if the approval or the range changed after the export, the shot is refused as `stale_epoch` (or `signature_mismatch`), and the old decision is never applied over the new one. A decision that an earlier import already recorded comes back as `already_imported`, and nothing has to be confirmed again; a file with nothing else in it ends with that message and exit code `1`. An approval from the Storyboard passes the same check as `approve --candidate ID`: a shot with no preview or no range yet is skipped as `invalid_item`, with its name and the next step, and the other decisions go in. A shot left pending can be decided later and saved again from the same tab. A request for a change or for another video becomes the next step of `status`, with the words of the person, until the shot has a new range, is rejected or is approved. Without `serve`, or when the project cannot be written, the decisions are downloaded as `getbrolls-review-<date>-<time>.json`: import that file with `import-review --file`.
6. Collect the final cut only after human approval and after the conditions of use are recorded. MP4 clips stay separate from the Storyboard.

The page can be open in more than one window. What you decide in one tab shows in the others of the same browser, and the page starts from the last decisions saved in the project, so each save has the decisions of every window. When one shot was decided differently in two of them, the page shows both and waits for you to choose. Choices that you have not saved yet stay in that browser, at that address: another browser, or `localhost` in the place of `127.0.0.1`, does not show them. For the same reason `serve` goes back to the last port of the project when it starts again. It keeps that port in your personal folder, by the path of the project: a project that was moved, or that somebody sent you, starts on the default port.

Settings are in [`.env.example`](../.env.example), presets in [`references/rights.md`](../references/rights.md) and limits in the [README](../README.md#limits-and-privacy). `preview` gets remote working media on the acquisition routes that are implemented; for Instagram in the browser, import the joined MP4 first. A poster alone, even with `--reference-only`, does not prove movement.

### The assembled scene

To review the B-roll in the place where it goes in, give `resolve` a frame of the recording from the moment of the line:

```bash
ffmpeg -ss 12.4 -i recording.mp4 -frames:v 1 frame.jpg
```

```bash
getbrolls resolve --url "https://…" --shot opening --context-image frame.jpg --project /path/my-video
```

The Storyboard assembles the scene in 9:16, with the B-roll above and the person below. The **B-roll only** button shows the whole shot, uncropped. The frame of the person is still (PNG, JPG or WebP) and works for any source, from the internet or local. The assembly is only on the page: no video is rendered and the delivered clip does not change. To change the frame, use another `--shot`.

Default setting: `GB_GIF_SCOPE=broll`. To review a finished composition of the same insert, choose `full` and provide `--full-preview-file`. The goal is still to decide the direction of the collection; no extra assembly is required.

## Appendix: legacy utilities

The main workflow is `getbrolls <subcommand>` (see [Editorial workflow](#editorial-workflow)). The scripts below, in `${GB_SKILL_DIR}/scripts/getbrolls/tools/youtube/`, are older than the unified CLI and stay in the repository as standalone command-line utilities. They are not part of the recommended path or of the workflow reviewed in the Storyboard:

- `search.sh "<query>" [n]` → `ID | DURATION | TITLE` on YouTube, without downloading.
- `contact.sh <id> <START-END> <out.jpg> [interval_sec=1.5] [cols=3]` generates a manual contact sheet.
- `frame.sh` extracts a single still (fallback for the contact sheet).
- `fetch.sh <id> <START-END> <NN_entity_context> <PROJECT>/brolls` downloads the trimmed segment directly, outside the ledger and review of the CLI.
- `verify.sh <PROJECT>/brolls` runs ffprobe and a size check manually.
- `vertical.sh <in>` reformats an existing clip to 9:16 with a blurred background; it has no equivalent in `getbrolls`.

Dependencies: `yt-dlp` + FFmpeg. These scripts skip the record in `events.jsonl`, the review signature and `permit`; prefer `getbrolls` for any material that goes to `broll/` (or `brolls/clips/`) or to the Storyboard.
