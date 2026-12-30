<div align="center">
  <p><a href="README.md">English</a> · <a href="README.pt-BR.md">Português</a> · <a href="README.es.md">Español</a> · <a href="README.ja.md">日本語</a> · <a href="README.ko.md">한국어</a> · <a href="README.zh-CN.md">简体中文</a> · <strong>Русский</strong> · <a href="README.vi.md">Tiếng Việt</a></p>
  <img src="assets/brand-logo.png" alt="Engenheiro de Vídeo" width="104">
  <h1>GET B-ROLLS</h1>
  <p><strong>Подберите B-roll точно под каждую фразу вашего сценария.</strong></p>
  <p><strong>ИИ-инструмент для монтажа видео от видеоинженера. Работает с любым ИИ-агентом и любой программой для монтажа.</strong></p>
  <p>Набор инструментов с открытым исходным кодом для ИИ-агентов. Он находит перебивки (B-roll) — реальные кадры того, о чём говорится в каждой фразе, — вырезает только нужный момент и раскладывает клипы по нужным папкам с указанием источника и автора.<br>Похоже на магию, но всё дело в том, что под капотом: версионируемые схемы данных держат в порядке сценарии, клипы, клиентов и проекты, поэтому агент знает, что есть, где это лежит и что делать дальше.</p>
  <p>Автор: <a href="https://www.instagram.com/zbrunomoreira/"><strong>Bruno Moreira 🇧🇷 (@zbrunomoreira)</strong></a></p>
  <p align="center">
    <img src="https://img.shields.io/github/actions/workflow/status/engenheirodevideo/get-brolls/test.yml?branch=main&style=flat-square&label=tests" alt="Tests">
    <a href="https://pypi.org/project/getbrolls/"><img src="https://img.shields.io/pypi/v/getbrolls?style=flat-square&logo=pypi&logoColor=white&label=PyPI&color=3775A9" alt="PyPI: getbrolls"></a>
    <a href="https://www.npmjs.com/package/getbrolls"><img src="https://img.shields.io/npm/v/getbrolls?style=flat-square&logo=npm&label=npm&color=CB3837" alt="npm: getbrolls"></a>
    <img src="https://img.shields.io/badge/macOS%20%C2%B7%20Windows%20%C2%B7%20Linux-lightgrey?style=flat-square" alt="macOS, Windows, Linux">
    <img src="https://img.shields.io/badge/license-AGPL--3.0--only-green?style=flat-square" alt="AGPL-3.0-only">
  </p>
  <p>
    <a href="https://engenheirodevideo.com.br/get-brolls/?lang=en&amp;utm_source=github&amp;utm_medium=readme&amp;utm_campaign=get-brolls&amp;utm_content=guia-visual"><img src="https://img.shields.io/badge/%D0%9E%D1%82%D0%BA%D1%80%D1%8B%D1%82%D1%8C%20%D0%BD%D0%B0%D0%B3%D0%BB%D1%8F%D0%B4%D0%BD%D0%BE%D0%B5%20%D1%80%D1%83%D0%BA%D0%BE%D0%B2%D0%BE%D0%B4%D1%81%D1%82%D0%B2%D0%BE-FF6A21?style=for-the-badge" alt="Открыть наглядное руководство" height="36"></a>
    <br><sub>Каждый шаг со скриншотами, интерактивная демонстрация и все команды (на английском).</sub>
  </p>
</div>

<p align="center"><img src="docs/images/storyboard.en.jpg" alt="Раскадровка GET B-ROLLS: открыта собранная сцена, сверху запуск ракеты NASA, снизу ведущий; рядом фраза сценария, источник, автор и точные таймкоды; внизу панель, где можно отклонить кадр, запросить правки или одобрить его" width="820"></p>
<p align="center"><sub>Подборка, сделанная с помощью GET B-ROLLS. B-roll: NASA (<a href="https://images.nasa.gov/details/Artemis%20I%20Launch%202022%20CU%20tracking%20from%20Press%20Site_compressed">запуск «Артемиды-1»</a>, <a href="https://images.nasa.gov/details/art002e021278">заход Земли</a>, <a href="https://images.nasa.gov/details/as17-147-22526">лунный автомобиль «Аполлона-17»</a>) и Wikimedia Commons (<a href="https://commons.wikimedia.org/wiki/File:Apollo_11_bootprint.jpg">след «Аполлона-11»</a>, NASA / Buzz Aldrin, общественное достояние).</sub></p>

## Как найти B-roll для каждой фразы сценария

Вы описываете, что нужно в видео. Агент находит реальные кадры, выбирает нужный момент и раскладывает готовые к монтажу клипы по папкам.

<p align="center"><img src="assets/flow.en.svg" alt="Схема работы GET B-ROLLS: запрос, план видео, поиск по фразам, варианты с предпросмотром, одобрение, условия использования, скачивание с проверкой и готовые папки" width="700"></p>

1. **План.** Агент составляет план видео по сценарию или по вашему описанию в чате.
2. **Поиск.** Ищет варианты к каждой фразе на YouTube, в архиве NASA и на Wikimedia Commons, в Instagram и TikTok через браузер или среди ваших файлов.
3. **Предпросмотр.** Раскадровка (страница Storyboard) показывает B-roll и вас в одной сцене, вместе с фразой сценария и данными об источнике и авторе.
4. **Решаете вы.** Одобряете кадр, просите правки или отклоняете его: в браузере или в чате.
5. **Нарезка.** Агент записывает условия использования и вырезает только одобренный фрагмент, в 1080p, если такое качество есть у источника.
6. **Результат.** Отдельная папка для каждой сцены и файл `ORIGEM.md`, где указано, откуда взят каждый клип.

## Что вы получаете: ИИ-инструмент для монтажа видео, главное оружие которого — B-roll

- **Только нужный момент.** Вы получаете вырезанный клип, а не всё видео.
- **Именно то, о чём речь.** Тот самый человек, продукт, событие или новость из сценария, а не безликий видеоряд.
- **Всё на своих местах.** Одинаковая структура папок для каждого видео и отдельная папка для каждого клиента: фирменные материалы, звуки, музыка.
- **У каждого клипа указан автор.** Источник, автор, таймкоды и условия использования.
- **Данные, понятные агенту.** Ответы в JSON, [описанные форматы файлов](docs/SCHEMAS.md) и команда `status`, которая подсказывает следующий шаг.
- **Ваша привычная программа.** Клипы — обычные MP4 (H.264): импортируйте их в Premiere Pro, DaVinci Resolve, Final Cut Pro, CapCut или другую программу.

## Установка

Нужны Python 3.11–3.14, FFmpeg с фильтром `drawtext`, Node 22 или новее, Git и curl; система — macOS, Windows или Linux. Команды для каждой системы — в [инструкции по установке](README.md#0-install-the-whole-stack) (на английском).

### Claude Code

Вставьте эти две строки:

```text
/plugin marketplace add engenheirodevideo/get-brolls#v2.6.7
/plugin install get-brolls@engenheirodevideo
```

Затем вызовите `/get-brolls:get-brolls-setup`: команда подготовит инструменты и скажет, чего не хватает.

### Терминал

Попробовать без установки команды (нужны Node и `uvx` из состава [uv](https://docs.astral.sh/uv/)):

```sh
npx getbrolls --help
```

Для постоянной работы:

```sh
uv tool install --python 3.13 getbrolls
getbrolls setup
getbrolls doctor
```

### Codex, Gemini CLI и другие агенты

Подойдёт любой агент, который умеет выполнять команды в терминале. [Добавьте инструмент как навык (skill)](README.md#as-a-skill-codex-claude-code-and-other-agents) и попросите своими словами, по-русски:

> С помощью GET B-ROLLS найди B-roll для каждой фразы этого сценария: …

## Что стоит знать

- Раскадровка, вывод команд и документация — на английском. Агент отвечает вам по-русски. У некоторых файлов и папок португальские названия: например, `ROTEIRO.md` (сценарий) и `entrega/` (папка с клипами для передачи).
- Инструмент ищет готовые кадры, а не генерирует видео нейросетью. Pexels и Pixabay используются, только если вы просите стоковые материалы.
- Для предпросмотра могут загружаться рабочие файлы, чтобы вы увидели движение в кадре.
- Инструмент записывает источник и условия использования, но не оформляет права: за использование материалов отвечает тот, кто делает видео.
- Он не собирает таймлайн и не экспортирует готовый ролик: это вы делаете в своей программе для монтажа.
- Файлы проекта хранятся на вашем компьютере, телеметрии нет.

## Читать дальше

- [Первый B-roll за 5 минут](README.md#first-b-roll-in-5-minutes) (на английском)
- [Полный README](README.md) и [руководство с пошаговым уроком](docs/MANUAL.md) (на английском)
- [Сообщить о проблеме или предложить идею](https://github.com/engenheirodevideo/get-brolls/issues/new/choose)

## Автор и лицензия

Проект создал и поддерживает **Bruno Moreira**, [@zbrunomoreira](https://www.instagram.com/zbrunomoreira/) в Instagram. Программа с открытым исходным кодом под [лицензией AGPL-3.0-only](LICENSE).
