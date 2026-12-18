# getbrolls

Find the supporting footage for a script, preview the motion, and review every choice before receiving the final clips with their sources, review decisions and conditions of use. GET B-ROLLS does not edit or render video: it collects, previews and delivers; your editor assembles.

Runs on macOS, Windows and Linux with Python 3.11 to 3.14. The command line has no Python dependencies of its own; `getbrolls setup` prepares the private runtime (yt-dlp, Playwright and the other pinned tools) on first use. FFmpeg and Node 22+ are required on the system.

## Install

```sh
uv tool install --python 3.13 getbrolls
getbrolls setup
getbrolls doctor
```

With pipx: `pipx install --python python3 getbrolls`. Without a permanent install, `npx getbrolls <command>` needs only `uvx` (it comes with `uv`) on the `PATH`: uv downloads the package and caches it and, if it is missing, also downloads Python; `setup` keeps its runtime in the `getbrolls` home folder.

`getbrolls doctor` lists what is still missing and exits with `4` when something is.

Prerequisites per system, the Claude Code plugin and the clone-as-a-skill route are in the [English README](https://github.com/engenheirodevideo/get-brolls/blob/main/README.en.md#getting-started). Full guide: [docs/GUIDE.md](https://github.com/engenheirodevideo/get-brolls/blob/main/docs/GUIDE.md) (Portuguese); manual and tutorial: [docs/MANUAL.md](https://github.com/engenheirodevideo/get-brolls/blob/main/docs/MANUAL.md).

## Português

O GET B-ROLLS encontra os vídeos e imagens que sustentam uma fala, mostra a prévia do movimento e só entrega o corte final depois da sua revisão, com a origem e as condições de uso registradas.

```sh
uv tool install --python 3.13 getbrolls
getbrolls setup
getbrolls doctor
```

Com o pipx: `pipx install --python python3 getbrolls`. Pré-requisitos por sistema, plugin do Claude Code e instalação como skill estão no [README](https://github.com/engenheirodevideo/get-brolls/blob/main/README.md#comece-aqui); o [manual](https://github.com/engenheirodevideo/get-brolls/blob/main/docs/MANUAL.md) explica cada comando.

## License and links

AGPL-3.0-only, with an additional permission for plugins ([PLUGIN_EXCEPTION.md](https://github.com/engenheirodevideo/get-brolls/blob/main/PLUGIN_EXCEPTION.md)). Source and issues: <https://github.com/engenheirodevideo/get-brolls>. Security reports: <https://github.com/engenheirodevideo/get-brolls/security/policy>.
