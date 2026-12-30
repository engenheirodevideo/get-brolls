<div align="center">
  <p><a href="README.md">English</a> · <a href="README.pt-BR.md">Português</a> · <a href="README.es.md">Español</a> · <strong>日本語</strong> · <a href="README.ko.md">한국어</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.ru.md">Русский</a> · <a href="README.vi.md">Tiếng Việt</a></p>
  <img src="assets/brand-logo.png" alt="Engenheiro de Vídeo" width="104">
  <h1>GET B-ROLLS</h1>
  <p><strong>台本の一行一行に、ぴったりのBロールを。</strong></p>
  <p><strong>動画エンジニアのAI動画編集ツール。どのAIエージェントでも、どの編集ソフトでも使えます。</strong></p>
  <p>AIエージェント向けのオープンソースツールキットです。台本の各行に出てくる人物、製品、出来事の実際の映像（インサート）を探し出し、必要な瞬間だけを切り出し、出典とクレジットを付けて正しいフォルダに整理します。<br>魔法のように感じられるのは、裏側の仕組みのおかげです。バージョン付きのデータスキーマが台本、クリップ、クライアント、プロジェクトを整理するので、エージェントは何がどこにあり、次に何をすべきかを把握できます。</p>
  <p>作者：<a href="https://www.instagram.com/zbrunomoreira/"><strong>Bruno Moreira 🇧🇷 (@zbrunomoreira)</strong></a></p>
  <p align="center">
    <img src="https://img.shields.io/github/actions/workflow/status/engenheirodevideo/get-brolls/test.yml?branch=main&style=flat-square&label=tests" alt="Tests">
    <a href="https://pypi.org/project/getbrolls/"><img src="https://img.shields.io/pypi/v/getbrolls?style=flat-square&logo=pypi&logoColor=white&label=PyPI&color=3775A9" alt="PyPI: getbrolls"></a>
    <a href="https://www.npmjs.com/package/getbrolls"><img src="https://img.shields.io/npm/v/getbrolls?style=flat-square&logo=npm&label=npm&color=CB3837" alt="npm: getbrolls"></a>
    <img src="https://img.shields.io/badge/macOS%20%C2%B7%20Windows%20%C2%B7%20Linux-lightgrey?style=flat-square" alt="macOS, Windows, Linux">
    <img src="https://img.shields.io/badge/license-AGPL--3.0--only-green?style=flat-square" alt="AGPL-3.0-only">
  </p>
  <p>
    <a href="https://engenheirodevideo.com.br/get-brolls/?lang=en&amp;utm_source=github&amp;utm_medium=readme&amp;utm_campaign=get-brolls&amp;utm_content=guia-visual"><img src="https://img.shields.io/badge/%E3%83%93%E3%82%B8%E3%83%A5%E3%82%A2%E3%83%AB%E3%82%AC%E3%82%A4%E3%83%89%E3%82%92%E9%96%8B%E3%81%8F-FF6A21?style=for-the-badge" alt="ビジュアルガイドを開く" height="36"></a>
    <br><sub>全ステップの画面、操作できるデモ、全コマンドを掲載しています（英語）。</sub>
  </p>
</div>

<p align="center"><img src="docs/images/storyboard.en.jpg" alt="GET B-ROLLSのストーリーボード。組み上がったシーンが開いていて、上にNASAのロケット打ち上げ、下に出演者が映り、横に台本の一行、出典、作者、正確な時間範囲が並ぶ。下のバーで却下、修正依頼、承認を選ぶ" width="820"></p>
<p align="center"><sub>GET B-ROLLSで実際に集めた素材です。Bロール：NASA（<a href="https://images.nasa.gov/details/Artemis%20I%20Launch%202022%20CU%20tracking%20from%20Press%20Site_compressed">アルテミスIの打ち上げ</a>、<a href="https://images.nasa.gov/details/art002e021278">月の地平線に沈む地球</a>、<a href="https://images.nasa.gov/details/as17-147-22526">月面車</a>）、Wikimedia Commons（<a href="https://commons.wikimedia.org/wiki/File:Apollo_11_bootprint.jpg">アポロ11号の足跡</a>、NASA / Buzz Aldrin、パブリックドメイン）。</sub></p>

## 台本の各行に合うBロールの探し方

動画に必要なものを伝えるだけです。エージェントが実際の映像を探し、使う瞬間を選び、すぐ編集に使える状態で各クリップを正しいフォルダに入れます。

<p align="center"><img src="assets/flow.en.svg" alt="GET B-ROLLSの流れの図：依頼、動画の計画、行ごとの検索、プレビュー付きの候補、承認、利用条件の記録、検証済みのダウンロード、納品" width="700"></p>

1. **計画**：台本、またはチャットで伝えた内容から動画の計画を立てます。
2. **検索**：YouTube、NASA、Wikimedia Commons、ブラウザー経由のInstagramとTikTok、または手元のファイルから、行ごとに候補を探します。
3. **確認**：ストーリーボードでは、Bロールとあなたの映像が同じシーンに並び、台本の一行、出典、作者も表示されます。
4. **決めるのはあなた**：承認、修正依頼、却下を、ブラウザでもチャットでも選べます。
5. **切り出し**：利用条件を記録し、承認した範囲だけを切り出します。元の映像に1080pがあれば、1080pで保存します。
6. **納品**：シーンごとにフォルダを作り、各クリップの出どころを `ORIGEM.md` に記録します。

## できること：Bロールを最大の武器とするAI動画編集ツール

- **必要な瞬間だけ。** 動画全体ではなく、切り出したクリップが届きます。
- **本物の素材。** ありきたりなイメージ映像ではなく、台本に出てくる人物、製品、出来事、ニュースそのものを探します。
- **すべてが決まった場所に。** どの動画も同じフォルダ構成です。クライアントごとのフォルダに、ブランド素材、効果音、音楽をまとめられます。
- **すべてのクリップにクレジット。** 出典、作者、時間範囲、利用条件が付きます。
- **エージェントが読めるデータ。** 応答はJSON、[ファイル形式は文書化済み](docs/SCHEMAS.md)で、`status` が次の手順を示します。
- **いつもの編集ソフトで。** クリップは標準的なH.264のMP4です。Premiere Pro、DaVinci Resolve、Final Cut Pro、CapCutなどにそのまま読み込めます。

## インストール

macOS、Windows、Linuxで動作します。Python 3.11〜3.14、`drawtext` が使えるFFmpeg、Node 22以降、Git、curlが必要です。OSごとのコマンドは[インストール手順](README.md#0-install-the-whole-stack)（英語）にあります。

### Claude Code

次の2行を貼り付けます。

```text
/plugin marketplace add engenheirodevideo/get-brolls#v2.6.7
/plugin install get-brolls@engenheirodevideo
```

続けて `/get-brolls:get-brolls-setup` を実行すると、必要なツールが準備され、足りないものがあれば表示されます。

### ターミナル

コマンドをインストールせずに試す場合（Nodeと、[uv](https://docs.astral.sh/uv/)に付属する `uvx` が必要です）：

```sh
npx getbrolls --help
```

普段使いの場合：

```sh
uv tool install --python 3.13 getbrolls
getbrolls setup
getbrolls doctor
```

### Codex、Gemini CLI、その他のエージェント

ターミナルのコマンドを実行できるエージェントなら使えます。[スキルとして追加](README.md#as-a-skill-codex-claude-code-and-other-agents)したら、日本語でそのまま依頼してください。

> GET B-ROLLSを使って、この台本の各行に合うBロールを探して：…

## 知っておいてほしいこと

- ストーリーボード、コマンドの出力、ドキュメントは英語です。エージェントは日本語で答えます。`ROTEIRO.md`（台本）や `entrega/`（納品フォルダ）など、一部のファイル名とフォルダ名はポルトガル語のままです。
- 既存の映像を探すツールで、AIで動画を生成するものではありません。PexelsとPixabayは、ストック素材を頼んだときだけ使います。
- 動きを確認できるように、プレビューの段階で作業用のファイルをダウンロードすることがあります。
- 出典と利用条件は記録しますが、権利処理は行いません。素材の利用については、動画の制作者が責任を負います。
- タイムラインの組み立てや最終的な書き出しは行いません。そこは普段の編集ソフトの仕事です。
- プロジェクトのファイルは手元のコンピューターに残ります。テレメトリーはありません。

## もっと詳しく

- [5分で最初のBロール](README.md#first-b-roll-in-5-minutes)（英語）
- [README完全版](README.md)と[チュートリアル付きマニュアル](docs/MANUAL.md)（英語）
- [不具合の報告と提案](https://github.com/engenheirodevideo/get-brolls/issues/new/choose)

## 作者とライセンス

作者・メンテナー：**Bruno Moreira**（Instagram：[@zbrunomoreira](https://www.instagram.com/zbrunomoreira/)）。[AGPL-3.0-only](LICENSE)で公開しているオープンソースソフトウェアです。
