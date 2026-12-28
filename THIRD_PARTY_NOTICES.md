---
type: documentation
status: current
created: 2026-09-15
updated: 2026-12-15
tags: [get-brolls]
---

# Third-party notices

The editorial process, the Bash utilities and the Instagram collector are part of **GET B-ROLLS — ENGENHEIRO DE VÍDEO**. The skill's code uses AGPL-3.0-only as stated in `LICENSE` and `NOTICE`. The external dependencies keep their own licenses.

The distribution contains instructions, commands, custom scripts and its own interface. It does not include third-party libraries, executables or typefaces; the HTML uses the system fonts.

- Python and FFmpeg are external dependencies, not distributed with the skill. Their licenses still apply to their respective distributions.
- No video, poster or material from a real collection is part of the repository. New collections keep the conditions of their sources and need credits/evidence in the project.

- yt-dlp and EJS are external dependencies, installed by the installer from PyPI, under their own licenses.
- The Bash utilities and the Instagram collector are the project's own code. They are not copies of the yt-dlp, Playwright or FFmpeg libraries.
- Playwright/browser, Node/Deno and curl are external dependencies, not included as binaries.
- The official `hyperframes` plugin (`plugins/bridges/`) is the project's own code and is only a bridge: it does not include HyperFrames or any of its dependencies. HyperFrames is installed and run by the person, under its own license; getbrolls does not distribute it or download anything on its behalf.

## Python packages installed by `setup`

`requirements.txt` pins the packages below, with hashes, and `requirements-bootstrap.txt` pins the venv's `pip`. None of them is distributed with the repository: `setup` installs them from PyPI. The license column repeats what the package itself declares in the `METADATA` of the pinned version (`License-Expression`, `License` or a `License ::` classifier); the full text comes with each installed package.

| Package | Version | Declared license |
|---|---|---|
| brotli | 1.2.1 | MIT |
| brotlicffi (only outside CPython) | 1.2.1.0 | MIT |
| certifi | 2026.11.20 | MPL-2.0 |
| cffi | 2.1.1 | MIT-0 |
| charset-normalizer | 3.5.3 | MIT |
| idna | 3.22 | BSD-3-Clause |
| mutagen | 1.48.1 | GPL-2.0-or-later |
| pip | 26.3.1 | MIT |
| pycparser | 3.12 | BSD-3-Clause |
| pycryptodomex | 3.24.2 | BSD and public domain (classifiers `BSD License` and `Public Domain`) |
| requests | 2.34.2 | Apache-2.0 |
| urllib3 | 2.8.1 | MIT |
| websockets | 17.4 | BSD-3-Clause |
| yt-dlp | 2026.12.12 | Unlicense |
| yt-dlp-ejs | 0.9.0 | Unlicense AND MIT AND ISC |

## npm packages installed by `setup`

`assets/playwright/package-lock.json` pins the packages below, with an integrity hash. None of them is distributed with the repository: `setup` installs them from the npm registry with `npm ci`. The license column repeats the `license` field that the lock records for each package.

| Package | Version | Declared license |
|---|---|---|
| @playwright/cli | 0.1.21 | Apache-2.0 |
| playwright | 1.64.0-alpha-1789764292000 | Apache-2.0 |
| playwright-core | 1.64.0-alpha-1789764292000 | Apache-2.0 |
