<div align="center">
  <p><a href="README.md">English</a> · <a href="README.pt-BR.md">Português</a> · <a href="README.es.md">Español</a> · <a href="README.ja.md">日本語</a> · <strong>한국어</strong> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.ru.md">Русский</a> · <a href="README.vi.md">Tiếng Việt</a></p>
  <img src="assets/brand-logo.png" alt="Engenheiro de Vídeo" width="104">
  <h1>GET B-ROLLS</h1>
  <p><strong>대본의 한 줄 한 줄에 꼭 맞는 B롤을 찾아 줍니다.</strong></p>
  <p><strong>영상 엔지니어의 AI 영상 편집 도구. 어떤 AI 에이전트, 어떤 편집 프로그램과도 함께 쓸 수 있습니다.</strong></p>
  <p>AI 에이전트를 위한 오픈소스 툴킷입니다. 대본의 각 줄에 나오는 실제 장면(인서트 영상)을 찾아 필요한 순간만 잘라 내고, 출처와 크레딧을 붙여 알맞은 폴더에 정리합니다.<br>마법처럼 느껴지는 비결은 내부 구조에 있습니다. 버전이 있는 데이터 스키마가 대본, 클립, 클라이언트, 프로젝트를 정리해 주기 때문에, 에이전트는 무엇이 어디에 있고 다음에 무엇을 해야 할지 압니다.</p>
  <p>만든 사람: <a href="https://www.instagram.com/zbrunomoreira/"><strong>Bruno Moreira 🇧🇷 (@zbrunomoreira)</strong></a></p>
  <p align="center">
    <img src="https://img.shields.io/github/actions/workflow/status/engenheirodevideo/get-brolls/test.yml?branch=main&style=flat-square&label=tests" alt="Tests">
    <a href="https://pypi.org/project/getbrolls/"><img src="https://img.shields.io/pypi/v/getbrolls?style=flat-square&logo=pypi&logoColor=white&label=PyPI&color=3775A9" alt="PyPI: getbrolls"></a>
    <a href="https://www.npmjs.com/package/getbrolls"><img src="https://img.shields.io/npm/v/getbrolls?style=flat-square&logo=npm&label=npm&color=CB3837" alt="npm: getbrolls"></a>
    <img src="https://img.shields.io/badge/macOS%20%C2%B7%20Windows%20%C2%B7%20Linux-lightgrey?style=flat-square" alt="macOS, Windows, Linux">
    <img src="https://img.shields.io/badge/license-AGPL--3.0--only-green?style=flat-square" alt="AGPL-3.0-only">
  </p>
  <p>
    <a href="https://engenheirodevideo.com.br/get-brolls/?lang=en&amp;utm_source=github&amp;utm_medium=readme&amp;utm_campaign=get-brolls&amp;utm_content=guia-visual"><img src="https://img.shields.io/badge/%EB%B9%84%EC%A3%BC%EC%96%BC%20%EA%B0%80%EC%9D%B4%EB%93%9C%20%EC%97%B4%EA%B8%B0-FF6A21?style=for-the-badge" alt="비주얼 가이드 열기" height="36"></a>
    <br><sub>모든 단계의 화면, 직접 눌러 보는 데모, 전체 명령어가 있습니다(영어).</sub>
  </p>
</div>

<p align="center"><img src="docs/images/storyboard.en.jpg" alt="GET B-ROLLS 스토리보드. 완성된 장면이 열려 있고 위에는 NASA 로켓 발사, 아래에는 진행자가 보이며, 옆에 대본 한 줄, 출처, 제작자, 정확한 시간 구간이 있다. 아래 막대에서 거절, 수정 요청, 승인을 고른다" width="820"></p>
<p align="center"><sub>GET B-ROLLS로 직접 모은 자료입니다. B롤: NASA(<a href="https://images.nasa.gov/details/Artemis%20I%20Launch%202022%20CU%20tracking%20from%20Press%20Site_compressed">아르테미스 1호 발사</a>, <a href="https://images.nasa.gov/details/art002e021278">달 지평선 너머로 지는 지구</a>, <a href="https://images.nasa.gov/details/as17-147-22526">월면차</a>), Wikimedia Commons(<a href="https://commons.wikimedia.org/wiki/File:Apollo_11_bootprint.jpg">아폴로 11호 발자국</a>, NASA / Buzz Aldrin, 퍼블릭 도메인).</sub></p>

## 대본의 각 줄에 맞는 B롤을 찾는 방법

영상에 필요한 것을 설명하기만 하면 됩니다. 에이전트가 실제 영상을 찾고, 정확한 순간을 골라, 바로 편집할 수 있도록 각 클립을 알맞은 폴더에 넣어 둡니다.

<p align="center"><img src="assets/flow.en.svg" alt="GET B-ROLLS 작업 흐름도: 요청, 영상 계획, 줄별 검색, 미리보기가 있는 후보, 승인, 이용 조건 기록, 검증된 다운로드, 납품" width="700"></p>

1. **계획:** 대본 또는 채팅으로 설명한 내용을 바탕으로 영상 계획을 세웁니다.
2. **검색:** YouTube, NASA, Wikimedia Commons, 브라우저를 통한 Instagram과 TikTok, 또는 내 파일에서 줄마다 후보를 찾습니다.
3. **미리보기:** 스토리보드에서 B롤과 내 모습을 한 장면으로 보여 주고, 대본 한 줄, 출처, 제작자를 함께 표시합니다.
4. **결정은 내가:** 브라우저나 채팅에서 승인하거나, 수정을 요청하거나, 거절합니다.
5. **자르기:** 이용 조건을 기록하고 승인한 구간만 잘라 냅니다. 원본에 1080p가 있으면 1080p로 저장합니다.
6. **납품:** 장면마다 폴더를 만들고, 각 클립이 어디에서 왔는지 `ORIGEM.md`에 적어 둡니다.

## 주요 기능: B롤이 주무기인 AI 영상 편집 도구

- **필요한 순간만.** 영상 전체가 아니라 잘라 낸 클립을 받습니다.
- **진짜 그 장면.** 뻔한 화면으로 채우지 않고, 대본에 나오는 바로 그 인물, 제품, 사건, 뉴스를 찾습니다.
- **모든 것이 제자리에.** 영상마다 같은 폴더 구조를 쓰고, 클라이언트별 폴더에 브랜드 자료, 효과음, 음악을 모아 둡니다.
- **모든 클립에 크레딧.** 출처, 제작자, 시간 구간, 이용 조건이 함께 기록됩니다.
- **에이전트가 이해하는 데이터.** JSON 응답, [문서로 정리된 파일 형식](docs/SCHEMAS.md), 다음 단계를 알려 주는 `status`가 있습니다.
- **쓰던 편집 프로그램 그대로.** 클립은 표준 H.264 MP4입니다. Premiere Pro, DaVinci Resolve, Final Cut Pro, CapCut 등에 바로 불러오세요.

## 설치

macOS, Windows, Linux에서 동작합니다. Python 3.11~3.14, `drawtext`를 지원하는 FFmpeg, Node 22 이상, Git, curl이 필요합니다. 운영체제별 명령어는 [설치 안내](README.md#0-install-the-whole-stack)(영어)에 있습니다.

### Claude Code

아래 두 줄을 붙여 넣으세요.

```text
/plugin marketplace add engenheirodevideo/get-brolls#v2.6.7
/plugin install get-brolls@engenheirodevideo
```

그다음 `/get-brolls:get-brolls-setup`을 실행하면 필요한 도구를 준비하고 빠진 것이 있으면 알려 줍니다.

### 터미널

명령어를 설치하지 않고 써 보려면(Node와, [uv](https://docs.astral.sh/uv/)에 포함된 `uvx`가 필요합니다):

```sh
npx getbrolls --help
```

평소에 계속 쓰려면:

```sh
uv tool install --python 3.13 getbrolls
getbrolls setup
getbrolls doctor
```

### Codex, Gemini CLI, 그 밖의 에이전트

터미널 명령을 실행할 수 있는 에이전트라면 모두 쓸 수 있습니다. [스킬로 추가](README.md#as-a-skill-codex-claude-code-and-other-agents)한 다음 한국어로 편하게 요청하세요.

> GET B-ROLLS로 이 대본의 각 줄에 맞는 B롤을 찾아 줘: …

## 알아 두세요

- 스토리보드, 명령어 출력, 문서는 영어입니다. 에이전트는 한국어로 답합니다. `ROTEIRO.md`(대본), `entrega/`(납품 폴더)처럼 일부 파일과 폴더 이름은 포르투갈어 그대로입니다.
- 이미 있는 영상을 찾는 도구이며 AI로 영상을 생성하지 않습니다. Pexels와 Pixabay는 스톡 영상을 요청할 때만 사용합니다.
- 움직임을 볼 수 있도록 미리보기 단계에서 작업용 파일을 내려받는 경우가 있습니다.
- 출처와 이용 조건을 기록하지만 권리 문제를 해결해 주지는 않습니다. 자료 사용에 대한 책임은 영상을 만드는 사람에게 있습니다.
- 타임라인 편집과 최종 영상 내보내기는 하지 않습니다. 그 작업은 쓰던 편집 프로그램에서 합니다.
- 프로젝트 파일은 내 컴퓨터에 남고, 텔레메트리는 없습니다.

## 더 읽기

- [5분 만에 만드는 첫 B롤](README.md#first-b-roll-in-5-minutes)(영어)
- [전체 README](README.md)와 [튜토리얼이 있는 매뉴얼](docs/MANUAL.md)(영어)
- [문제 신고와 제안](https://github.com/engenheirodevideo/get-brolls/issues/new/choose)

## 만든 사람과 라이선스

**Bruno Moreira**가 만들고 관리합니다(Instagram [@zbrunomoreira](https://www.instagram.com/zbrunomoreira/)). [AGPL-3.0-only 라이선스](LICENSE)로 배포하는 오픈소스 소프트웨어입니다.
