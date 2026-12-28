<div align="center">
  <p><a href="README.md">English</a> · <a href="README.pt-BR.md">Português</a> · <strong>Español</strong> · <a href="README.ja.md">日本語</a> · <a href="README.ko.md">한국어</a> · <a href="README.zh-CN.md">简体中文</a> · <a href="README.ru.md">Русский</a> · <a href="README.vi.md">Tiếng Việt</a></p>
  <img src="assets/brand-logo.png" alt="Engenheiro de Vídeo" width="104">
  <h1>GET B-ROLLS</h1>
  <p><strong>Encuentra el B-roll exacto para cada frase de tu guion.</strong></p>
  <p><strong>La herramienta de edición de video con IA del ingeniero de video. Funciona con cualquier agente de IA y cualquier programa de edición.</strong></p>
  <p>Un conjunto de herramientas de código abierto para agentes de IA. Encuentra tomas de apoyo reales de lo que menciona cada frase, corta solo el momento exacto y guarda cada clip en la carpeta correcta, con su fuente y sus créditos.<br>Parece magia por lo que hay detrás: esquemas de datos versionados que mantienen en orden guiones, clips, clientes y proyectos, para que tu agente sepa qué existe, dónde está y qué viene después.</p>
  <p>Creado por <a href="https://www.instagram.com/zbrunomoreira/"><strong>Bruno Moreira 🇧🇷 (@zbrunomoreira)</strong></a></p>
  <p align="center">
    <img src="https://img.shields.io/github/actions/workflow/status/engenheirodevideo/get-brolls/test.yml?branch=main&style=flat-square&label=tests" alt="Tests">
    <a href="https://pypi.org/project/getbrolls/"><img src="https://img.shields.io/pypi/v/getbrolls?style=flat-square&logo=pypi&logoColor=white&label=PyPI&color=3775A9" alt="PyPI: getbrolls"></a>
    <a href="https://www.npmjs.com/package/getbrolls"><img src="https://img.shields.io/npm/v/getbrolls?style=flat-square&logo=npm&label=npm&color=CB3837" alt="npm: getbrolls"></a>
    <img src="https://img.shields.io/badge/macOS%20%C2%B7%20Windows%20%C2%B7%20Linux-lightgrey?style=flat-square" alt="macOS, Windows, Linux">
    <img src="https://img.shields.io/badge/license-AGPL--3.0--only-green?style=flat-square" alt="AGPL-3.0-only">
  </p>
  <p>
    <a href="https://engenheirodevideo.com.br/get-brolls/?lang=en&amp;utm_source=github&amp;utm_medium=readme&amp;utm_campaign=get-brolls&amp;utm_content=guia-visual"><img src="https://img.shields.io/badge/Abrir%20la%20gu%C3%ADa%20visual-FF6A21?style=for-the-badge" alt="Abrir la guía visual" height="36"></a>
    <br><sub>Cada paso con capturas de pantalla, una demo interactiva y todos los comandos (en inglés).</sub>
  </p>
</div>

<p align="center"><img src="docs/images/storyboard.en.jpg" alt="Storyboard de GET B-ROLLS: una toma seleccionada con la escena armada, el lanzamiento de un cohete de la NASA arriba y el presentador abajo, junto a la frase del guion, la fuente, el autor y el tiempo exacto de inicio y fin; debajo, una barra para rechazar, pedir cambios o aprobar" width="820"></p>
<p align="center"><sub>Una selección hecha con GET B-ROLLS. B-roll: NASA (<a href="https://images.nasa.gov/details/Artemis%20I%20Launch%202022%20CU%20tracking%20from%20Press%20Site_compressed">lanzamiento de Artemis I</a>, <a href="https://images.nasa.gov/details/art002e021278">puesta de la Tierra</a>, <a href="https://images.nasa.gov/details/as17-147-22526">vehículo lunar</a>) y Wikimedia Commons (<a href="https://commons.wikimedia.org/wiki/File:Apollo_11_bootprint.jpg">huella del Apolo 11</a>, NASA / Buzz Aldrin, dominio público).</sub></p>

## Cómo encontrar B-roll para cada frase de un guion

Tú describes lo que necesita el video. El agente encuentra el material real, elige el momento exacto y deja cada clip en su carpeta, listo para tu programa de edición.

<p align="center"><img src="assets/flow.en.svg" alt="Diagrama del recorrido de GET B-ROLLS: pedido, plan del video, búsqueda por frase, opciones con vista previa, aprobación, condiciones de uso, descarga verificada y entrega" width="700"></p>

1. **El agente planifica** el video a partir del guion o de lo que cuentas en el chat.
2. **Busca** opciones para cada frase en YouTube, NASA y Wikimedia Commons, en Instagram y TikTok a través del navegador, o en tus propios archivos.
3. **Muestra** cada toma en el Storyboard: el B-roll y tú en la misma escena, con la frase, la fuente y el autor.
4. **Decides tú:** apruebas, pides cambios o rechazas, en el navegador o en el chat.
5. **El agente registra** las condiciones de uso y corta solo el fragmento aprobado, en 1080p cuando la fuente lo tiene.
6. **Entrega** una carpeta por escena, con un `ORIGEM.md` que dice de dónde salió cada clip.

## Qué obtienes: una herramienta de edición de video con IA cuya arma principal es el B-roll

- **Solo el momento exacto.** Recibes el clip recortado, no el video entero.
- **Justo lo que menciona la frase.** La persona, el producto, el evento o la noticia reales, no imágenes genéricas de relleno.
- **Todo en su lugar.** La misma organización de carpetas en cada video y una carpeta por cliente, con su marca, sus sonidos y su música.
- **Créditos en cada clip.** Fuente, autor, tiempo de inicio y fin, y condiciones de uso.
- **Datos que tu agente entiende.** Respuestas en JSON, [formatos documentados](docs/SCHEMAS.md) y un comando `status` que dice cuál es el siguiente paso.
- **Tu programa de edición de siempre.** Los clips son MP4 H.264: impórtalos en Premiere Pro, DaVinci Resolve, Final Cut Pro, CapCut o el que uses.

## Instalación

Necesitas Python 3.11 a 3.14, FFmpeg con `drawtext`, Node 22 o posterior, Git y curl, en macOS, Windows o Linux. Los comandos para cada sistema están en [la guía de instalación](README.md#0-install-the-whole-stack) (en inglés).

### Claude Code

Pega estas dos líneas:

```text
/plugin marketplace add engenheirodevideo/get-brolls#v2.6.7
/plugin install get-brolls@engenheirodevideo
```

Después pide `/get-brolls:get-brolls-setup`, que prepara las herramientas y te dice qué falta.

### En la terminal

Para probarlo sin instalar el comando (necesitas Node y `uvx`, que viene con [uv](https://docs.astral.sh/uv/)):

```sh
npx getbrolls --help
```

Para el uso diario:

```sh
uv tool install --python 3.13 getbrolls
getbrolls setup
getbrolls doctor
```

### Codex, Gemini CLI y otros agentes

Sirve cualquier agente que pueda ejecutar comandos en la terminal. [Agrégalo como skill](README.md#as-a-skill-codex-claude-code-and-other-agents) y pídelo con tus palabras, en español:

> Con GET B-ROLLS, busca B-roll para cada frase de este guion: …

## Lo que conviene saber

- El Storyboard, los comandos y la documentación están en inglés. Tu agente te responde en español. Algunas carpetas y archivos conservan su nombre en portugués, como `ROTEIRO.md` (el guion) y `entrega/` (la entrega).
- Encuentra material que ya existe; no genera video con IA. Pexels y Pixabay se usan solo si pides material de stock.
- La vista previa puede descargar archivos de trabajo para que veas el movimiento.
- Registra la fuente y las condiciones de uso, pero no gestiona los derechos: quien produce el video es responsable del uso del material.
- No arma la línea de tiempo ni exporta el video final. Eso lo haces en tu programa de edición.
- Los archivos del proyecto se quedan en tu computadora y no hay telemetría.

## Sigue leyendo

- [Tu primer B-roll en 5 minutos](README.md#first-b-roll-in-5-minutes) (en inglés)
- [README completo](README.md) y [manual con tutorial](docs/MANUAL.md) (en inglés)
- [Reportar un problema o sugerir algo](https://github.com/engenheirodevideo/get-brolls/issues/new/choose)

## Autor y licencia

Creado y mantenido por **Bruno Moreira**, [@zbrunomoreira](https://www.instagram.com/zbrunomoreira/) en Instagram. Software libre bajo la [licencia AGPL-3.0-only](LICENSE).
