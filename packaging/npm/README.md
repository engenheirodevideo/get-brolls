# getbrolls

**Find the exact B-roll for each line of your script.** [GET B-ROLLS](https://github.com/engenheirodevideo/get-brolls) is the video engineer's AI video editing tool. It works with any AI agent that runs terminal commands (Claude Code, Codex, Gemini CLI and others) and with any video editor: it finds the real shot, cuts only the exact moment and files every clip in the right folder, with source and credits. See the [visual guide](https://engenheirodevideo.com.br/get-brolls/?lang=en).

This is its npm launcher. The program is the Python package [`getbrolls` on PyPI](https://pypi.org/project/getbrolls/); this package only starts the PyPI release of the **same version** and passes everything through.

```sh
npx getbrolls --version
npx getbrolls setup
npx getbrolls doctor
```

## What it does

- Runs `uvx --isolated --python 3.13 getbrolls==<version> <arguments>`. `--isolated` keeps uvx from reusing an already installed tool environment, so the PyPI release is what runs; resolution still follows the uv indexes you have configured. `uvx` (part of [uv](https://docs.astral.sh/uv/)) is the only runner: `pipx run` can pick a local `__pypackages__` application over the pinned package, so it is not used.
- No permanent CLI installation is required, but nothing is free of downloads either: npm fetches this launcher, `uvx` downloads the PyPI package into its cache and, if no suitable Python exists, downloads Python as well. `setup` then keeps its runtime (yt-dlp, Playwright CLI and the pinned tools) in the `getbrolls` home folder.
- Without `uvx` it prints how to install `uv` (and the separate `pipx install getbrolls` route) and exits with status 127. The launcher never installs `uv` itself.
- The launcher looks for `uvx` in the absolute `PATH` entries only. It skips the current directory, every npm folder (a `node_modules/.bin`, in any letter case, a folder below one, or the folder that a linked one leads to), every entry whose real path cannot be read, and any `uvx` that resolves into one of these places. When no other `uvx` is left, it exits with status 127.
- The program starts with a `PATH` without those entries. A tool that exists only in the `node_modules/.bin` of a project, such as an `ffmpeg` or a `python3`, is therefore not found through `npx`: install it on the system.
- npm itself can still pick a locally installed command before the launcher starts, so run `npx getbrolls` from a trusted folder.
- No shell is involved: arguments reach the program exactly as typed. Standard input, output and error are inherited and the exit status of `uvx` is the exit status of the launcher.
- Signals: in a terminal, Ctrl-C reaches the launcher and the program together, so the launcher only waits (a second copy would interrupt the program twice). With a terminal attached, only the terminal's own Ctrl-C is relied on; a supervisor that stops the program should send `SIGTERM` to the launcher. Without a terminal it forwards `SIGINT`, `SIGQUIT` and `SIGHUP`; `SIGTERM` is always forwarded on macOS and Linux. On Windows nothing is forwarded: the console delivers Ctrl-C to every attached process and the launcher never ends the program abruptly. Through `uvx` a program ended by a signal is reported as exit status `128 + n` (143 for `SIGTERM`), and the launcher passes that status on; it ends with the signal itself only if `uvx` is killed by one.
- The package installs two command names, `getbrolls` and `get-brolls`, for the same launcher; `npx getbrolls` picks the one named like the package. The Python package has the same two commands.
- No dependencies and no install scripts. Requires Node 22 or later.

## Install it for regular use

`setup` keeps its runtime (yt-dlp, Playwright CLI and the pinned tools) in the `getbrolls` home folder, so later `npx getbrolls` calls find it. For daily use, install the command once instead of resolving it on every call:

```sh
uv tool install --python 3.13 getbrolls
getbrolls setup
getbrolls doctor
```

With pipx: `pipx install --python python3 getbrolls`. Prerequisites per system, the Claude Code plugin and the clone-as-a-skill route are in the [README](https://github.com/engenheirodevideo/get-brolls/blob/main/README.md#getting-started).

## License

AGPL-3.0-only, with an additional permission for plugins. See [LICENSE](LICENSE) and the [project notices](https://github.com/engenheirodevideo/get-brolls/blob/main/NOTICE).
