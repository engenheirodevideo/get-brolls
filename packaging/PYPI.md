# getbrolls

**Find the exact B-roll for each line of your script.** GET B-ROLLS is the video engineer's AI video editing tool. It works with any AI agent that runs terminal commands, such as Claude Code, Codex and Gemini CLI, and with any video editor.

- **The real shot, not generic filler.** It looks for the actual person, product, event, news item or screen that each line mentions, on YouTube, Instagram, TikTok, Wikimedia Commons, NASA and direct links. Stock libraries only when you ask.
- **Only the exact moment.** You get the trimmed clip, not the whole video, in 1080p when the source has it.
- **Every clip in the right folder**, with its source, creator, time range and conditions of use.
- **Review in the browser.** A Storyboard shows each shot next to its script line; you approve, ask for changes or reject.
- **Clients, projects and scripts organized** in documented data schemas, so your agent knows what exists, where it is and what comes next.

It does not assemble the timeline or render the final video: that stays in your editor. The [visual guide](https://engenheirodevideo.com.br/get-brolls/?lang=en) shows every step with screens.

Runs on macOS, Windows and Linux with Python 3.11 to 3.14. The command line has no Python dependencies of its own; `getbrolls setup` prepares the private runtime (yt-dlp, Playwright and the other pinned tools) on first use. FFmpeg and Node 22+ are required on the system.

## Install

```sh
uv tool install --python 3.13 getbrolls
getbrolls setup
getbrolls doctor
```

With pipx: `pipx install --python python3 getbrolls`. Without a permanent install, `npx getbrolls <command>` needs only `uvx` (it comes with `uv`) on the `PATH`: uv downloads the package and caches it and, if it is missing, also downloads Python; `setup` keeps its runtime in the `getbrolls` home folder.

`getbrolls doctor` lists what is still missing and exits with `4` when something is.

Prerequisites per system, the Claude Code plugin and the clone-as-a-skill route are in the [README](https://github.com/engenheirodevideo/get-brolls/blob/main/README.md#getting-started). Full guide: [docs/GUIDE.md](https://github.com/engenheirodevideo/get-brolls/blob/main/docs/GUIDE.md); manual and tutorial: [docs/MANUAL.md](https://github.com/engenheirodevideo/get-brolls/blob/main/docs/MANUAL.md).

## Português

O GET B-ROLLS encontra os vídeos e imagens que sustentam uma fala, recorta só o trecho exato e entrega cada clipe na pasta certa, com a origem e as condições de uso registradas.

```sh
uv tool install --python 3.13 getbrolls
getbrolls setup
getbrolls doctor
```

Com o pipx: `pipx install --python python3 getbrolls`. Pré-requisitos por sistema, plugin do Claude Code e instalação como skill estão no [README](https://github.com/engenheirodevideo/get-brolls/blob/main/README.pt-BR.md#comece-aqui); o [manual](https://github.com/engenheirodevideo/get-brolls/blob/main/docs/MANUAL.pt-BR.md) explica cada comando.

## In other languages

- **日本語:** 台本の各セリフに合うBロールを探し、ストーリーボードでプレビューします。最終クリップを渡すのは、あなたが承認した後だけです。
- **한국어:** 대본의 각 대사에 맞는 B롤을 찾아 스토리보드에서 미리 보여주고, 최종 클립은 승인한 뒤에만 전달합니다.
- **中文:** 为脚本的每一句台词找到合适的 B-roll，先在故事板里预览，经你批准后才交付最终片段。
- **Español:** encuentra el B-roll exacto para cada frase de tu guion, lo muestra en un storyboard y solo entrega los clips finales después de tu aprobación.

## License and links

AGPL-3.0-only, with an additional permission for plugins ([PLUGIN_EXCEPTION.md](https://github.com/engenheirodevideo/get-brolls/blob/main/PLUGIN_EXCEPTION.md)). Source and issues: <https://github.com/engenheirodevideo/get-brolls>. Security reports: <https://github.com/engenheirodevideo/get-brolls/security/policy>.
