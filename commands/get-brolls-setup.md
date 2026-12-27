---
name: get-brolls-setup
description: Installs the getbrolls runtime in $GB_HOME (shared between plugin versions) and reports the doctor verdict.
---

# Set up getbrolls

Set up the plugin on this computer and give the person a short verdict. Before you run anything, tell the person what the setup does: it downloads yt-dlp/EJS from PyPI and the Playwright CLI from npm to `$GB_HOME/runtime`, without touching global installations. Run only what they authorized. If the host refuses a command or asks for elevation, stop and give the person the exact command; do not look for another way and do not loosen controls. Run the commands in the order below, one at a time, showing the real output. On Windows, use `python` instead of `python3` in all of them. Exit code 4 is not a failure: it is getbrolls saying that items are missing, with the full JSON on stdout; read the `summary` and go on, do not stop there. Stop only on a code other than 0 or 4.

1. Check what is already there, without installing anything:

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" setup --check
```

2. Install the runtime (the yt-dlp venv and the Playwright CLI):

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" setup
```

The runtime goes to `$GB_HOME/runtime` (default `~/.getbrolls/runtime`, or `GB_RUNTIME_DIR`), shared between plugin versions, without changing global installations; running it again does not redo what is already in place. With code 4, system items are missing (FFmpeg, ffprobe, curl, Node 22+, npx); read the `summary` and the `hint` of each step in `steps`, which has the command for the operating system, ask the person to install what is missing following `${CLAUDE_PLUGIN_ROOT}/docs/GUIDE.md` and do not stop: go on to step 3.

3. Diagnose the result:

```sh
python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" doctor
```

Code 0: ready (`ready: true`). Code 4: items are missing (`ready: false`, listed in `summary.missing`); the JSON goes to stdout all the same, so do not stop: go to step 4.

4. Read the `summary` object of the JSON and answer the person in **one line**: how many capabilities are in `ok`, what appears in `missing` with the command that solves each item, and what is only `optional` (for example, `PEXELS_API_KEY` not set). If `summary.do` is filled in (item `venv` in `missing`: the venv in use does not match the pinned versions), say so and follow `summary.do` (usually the `setup` of step 2 again) before you answer. Do not invent results: mention only what `doctor` returned.

The runtime lives in `$GB_HOME/runtime`, outside the plugin's versioned folder, and survives `/plugin update`. After a `/plugin update`, run it again only if `doctor` reports yt-dlp or Playwright as missing (the version of the dependencies changed). The optional Pexels/Pixabay keys live in the environment or in `$GB_HOME/.env` (default `~/.getbrolls/.env`), also outside the plugin folder. Another file works only with `--env-file` before the subcommand: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" --env-file PATH SUBCOMMAND`; `doctor` shows which `.env` was used in `install.env_file`.
