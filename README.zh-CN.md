<div align="center">
  <p><a href="README.md">English</a> · <a href="README.pt-BR.md">Português</a> · <a href="README.es.md">Español</a> · <a href="README.ja.md">日本語</a> · <a href="README.ko.md">한국어</a> · <strong>简体中文</strong> · <a href="README.ru.md">Русский</a> · <a href="README.vi.md">Tiếng Việt</a></p>
  <img src="assets/brand-logo.png" alt="Engenheiro de Vídeo" width="104">
  <h1>GET B-ROLLS</h1>
  <p><strong>为脚本的每一句话找到最贴切的 B-roll。</strong></p>
  <p><strong>视频工程师的 AI 视频剪辑工具。适用于任何 AI 智能体（AI Agent）和任何剪辑软件。</strong></p>
  <p>面向 AI 智能体的开源工具集。它会找到每句话所讲内容的真实视频素材，只截取需要的那一段，并把每个片段连同来源和署名放进正确的文件夹。<br>它用起来像魔法，秘诀在于底层设计：带版本号的数据结构（schema）把脚本、片段、客户和项目管理得井井有条，让你的智能体知道有什么、在哪里、下一步做什么。</p>
  <p>作者：<a href="https://www.instagram.com/zbrunomoreira/"><strong>Bruno Moreira 🇧🇷 (@zbrunomoreira)</strong></a></p>
  <p align="center">
    <img src="https://img.shields.io/github/actions/workflow/status/engenheirodevideo/get-brolls/test.yml?branch=main&style=flat-square&label=tests" alt="Tests">
    <a href="https://pypi.org/project/getbrolls/"><img src="https://img.shields.io/pypi/v/getbrolls?style=flat-square&logo=pypi&logoColor=white&label=PyPI&color=3775A9" alt="PyPI: getbrolls"></a>
    <a href="https://www.npmjs.com/package/getbrolls"><img src="https://img.shields.io/npm/v/getbrolls?style=flat-square&logo=npm&label=npm&color=CB3837" alt="npm: getbrolls"></a>
    <img src="https://img.shields.io/badge/macOS%20%C2%B7%20Windows%20%C2%B7%20Linux-lightgrey?style=flat-square" alt="macOS, Windows, Linux">
    <img src="https://img.shields.io/badge/license-AGPL--3.0--only-green?style=flat-square" alt="AGPL-3.0-only">
  </p>
  <p>
    <a href="https://engenheirodevideo.com.br/get-brolls/?lang=en&amp;utm_source=github&amp;utm_medium=readme&amp;utm_campaign=get-brolls&amp;utm_content=guia-visual"><img src="https://img.shields.io/badge/%E6%89%93%E5%BC%80%E5%9B%BE%E8%A7%A3%E6%8C%87%E5%8D%97-FF6A21?style=for-the-badge" alt="打开图解指南" height="36"></a>
    <br><sub>每一步都有截图，还有可操作的演示和全部命令（英文）。</sub>
  </p>
</div>

<p align="center"><img src="docs/images/storyboard.en.jpg" alt="GET B-ROLLS 故事板：打开的镜头显示拼好的场景，上方是 NASA 火箭发射，下方是出镜者，旁边是脚本台词、来源、作者和精确的时间范围；下方的操作栏可以选择拒绝、要求修改或通过" width="820"></p>
<p align="center"><sub>用 GET B-ROLLS 实际收集的一组素材。B-roll：NASA（<a href="https://images.nasa.gov/details/Artemis%20I%20Launch%202022%20CU%20tracking%20from%20Press%20Site_compressed">阿尔忒弥斯 1 号发射</a>、<a href="https://images.nasa.gov/details/art002e021278">月球上的地落</a>、<a href="https://images.nasa.gov/details/as17-147-22526">月球车</a>）和 Wikimedia Commons（<a href="https://commons.wikimedia.org/wiki/File:Apollo_11_bootprint.jpg">阿波罗 11 号脚印</a>，NASA / Buzz Aldrin，公有领域）。</sub></p>

## 如何为脚本的每一句话找到 B-roll

你只需说明视频需要什么。智能体会找到真实素材，选准要用的那一段，并把每个片段放进正确的文件夹，随时可以导入剪辑软件。

<p align="center"><img src="assets/flow.en.svg" alt="GET B-ROLLS 流程图：需求、视频计划、逐句搜索、带预览的候选、确认、记录使用条件、校验下载、交付" width="700"></p>

1. **规划**：根据脚本或你在对话中的描述制定视频计划。
2. **搜索**：在 YouTube、NASA、Wikimedia Commons、通过浏览器访问的 Instagram 和 TikTok，或你自己的文件中，为每句话寻找候选画面。
3. **预览**：故事板把 B-roll 和你的画面放在同一个场景里，并显示台词、来源和作者。
4. **由你决定**：在浏览器或对话中选择“通过”“要求修改”或“拒绝”。
5. **截取**：记录使用条件，只截取你确认的时间段；来源提供 1080p 时就用 1080p。
6. **交付**：每个场景一个文件夹，并用 `ORIGEM.md` 记录每个片段的出处。

## 你会得到什么：以 B-roll 为看家本领的 AI 视频剪辑工具

- **只截需要的那一段。** 你拿到的是截好的片段，而不是整段视频。
- **真实的原始画面。** 找的是台词提到的那个人、那件产品、那个事件、那条新闻，而不是千篇一律的空镜。
- **一切各就各位。** 每个视频使用相同的文件夹结构；每个客户有自己的文件夹，存放品牌素材、音效和音乐。
- **每个片段都有署名。** 附带来源、作者、时间范围和使用条件。
- **智能体读得懂的数据。** JSON 输出、[有文档的文件格式](docs/SCHEMAS.md)，还有 `status` 提示下一步该做什么。
- **继续用你习惯的软件。** 片段是标准的 H.264 MP4，可直接导入 Premiere Pro、DaVinci Resolve、Final Cut Pro、CapCut、剪映专业版等软件。

## 安装

支持 macOS、Windows 和 Linux。需要 Python 3.11 至 3.14、支持 `drawtext` 的 FFmpeg、Node 22 或更高版本、Git 和 curl。各系统的命令见[安装说明](README.md#0-install-the-whole-stack)（英文）。

### Claude Code

粘贴下面两行：

```text
/plugin marketplace add engenheirodevideo/get-brolls#v2.6.7
/plugin install get-brolls@engenheirodevideo
```

然后运行 `/get-brolls:get-brolls-setup`，它会准备好工具，并告诉你还缺什么。

### 终端

不安装命令，先试一试（需要 Node 和 [uv](https://docs.astral.sh/uv/) 自带的 `uvx`）：

```sh
npx getbrolls --help
```

日常使用：

```sh
uv tool install --python 3.13 getbrolls
getbrolls setup
getbrolls doctor
```

### Codex、Gemini CLI 和其他智能体

只要智能体能运行终端命令，就可以使用。先[添加为技能](README.md#as-a-skill-codex-claude-code-and-other-agents)，然后直接用中文提出需求：

> 用 GET B-ROLLS 为这份脚本的每一句话找 B-roll：……

## 使用前请了解

- 故事板、命令输出和文档是英文的，智能体会用中文回答你。部分文件和文件夹保留葡萄牙语名称，例如 `ROTEIRO.md`（脚本）和 `entrega/`（交付文件夹）。
- 它寻找已有的画面，不用 AI 生成视频。只有当你明确要求使用素材库时，才会使用 Pexels 和 Pixabay。
- 为了让你看到动态效果，预览阶段可能会下载工作文件。
- 它会记录来源和使用条件，但不负责取得授权；素材的使用由视频制作者负责。
- 它不负责时间线剪辑，也不导出成片，这些仍在你的剪辑软件中完成。
- 项目文件保存在你自己的电脑上，不收集任何使用数据（无遥测）。

## 继续阅读

- [5 分钟找到第一段 B-roll](README.md#first-b-roll-in-5-minutes)（英文）
- [完整 README](README.md) 和[带教程的手册](docs/MANUAL.md)（英文）
- [报告问题或提出建议](https://github.com/engenheirodevideo/get-brolls/issues/new/choose)

## 作者与许可证

由 **Bruno Moreira** 创建和维护（Instagram：[@zbrunomoreira](https://www.instagram.com/zbrunomoreira/)）。开源软件，采用 [AGPL-3.0-only 许可证](LICENSE)。
