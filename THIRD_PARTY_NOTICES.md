---
type: documentation
status: current
created: 2026-09-15
updated: 2026-12-15
tags: [get-brolls]
---

# Avisos de terceiros

O processo editorial, os utilitários Bash e o coletor Instagram fazem parte do **GET B-ROLLS — ENGENHEIRO DE VÍDEO**. O código da skill usa AGPL-3.0-only conforme `LICENSE` e `NOTICE`. As dependências externas mantêm suas próprias licenças.

A distribuição contém instruções, comandos, scripts customizados e interface própria. Não inclui bibliotecas, executáveis ou fontes tipográficas de terceiros; o HTML usa as fontes do sistema.

- Python e FFmpeg são dependências externas, não distribuídas com a skill. Suas licenças continuam aplicáveis às respectivas distribuições.
- Nenhum vídeo, poster ou material de coleta real integra o repositório. Novas coletas retêm condições dos provedores e precisam de créditos/evidências no projeto.

- yt-dlp e EJS são dependências externas, instaladas pelo instalador via PyPI; licenças próprias.
- Os utilitários Bash e o coletor Instagram são código próprio do projeto. Não são cópias das bibliotecas yt-dlp, Playwright ou FFmpeg.
- Playwright/navegador, Node/Deno e curl são dependências externas, não incluídas como binários.
- O plugin oficial `hyperframes` (`plugins/bridges/`) é código próprio do projeto e só faz a ponte: não inclui o HyperFrames nem nenhuma dependência dele. O HyperFrames é instalado e executado pela pessoa, sob a licença dele; o getbrolls não o distribui nem baixa nada em nome dele.

## Pacotes Python instalados pelo `setup`

O `requirements.txt` fixa, com hash, os pacotes abaixo, e o `requirements-bootstrap.txt` fixa o `pip` da venv. Nenhum deles é distribuído com o repositório: o `setup` os instala a partir do PyPI. A coluna de licença reproduz o que o próprio pacote declara no `METADATA` da versão fixada (`License-Expression`, `License` ou classificador `License ::`); o texto completo vem com cada pacote instalado.

| Pacote | Versão | Licença declarada |
|---|---|---|
| brotli | 1.2.1 | MIT |
| brotlicffi (só fora do CPython) | 1.2.1.0 | MIT |
| certifi | 2026.11.20 | MPL-2.0 |
| cffi | 2.1.1 | MIT-0 |
| charset-normalizer | 3.5.3 | MIT |
| idna | 3.22 | BSD-3-Clause |
| mutagen | 1.48.1 | GPL-2.0-or-later |
| pip | 26.3.1 | MIT |
| pycparser | 3.12 | BSD-3-Clause |
| pycryptodomex | 3.24.2 | BSD e domínio público (classificadores `BSD License` e `Public Domain`) |
| requests | 2.34.2 | Apache-2.0 |
| urllib3 | 2.8.1 | MIT |
| websockets | 17.4 | BSD-3-Clause |
| yt-dlp | 2026.10.26 | Unlicense |
| yt-dlp-ejs | 0.8.0 | Unlicense AND MIT AND ISC |

## Pacotes npm instalados pelo `setup`

O `package-lock.json` fixa, com hash de integridade, os pacotes abaixo. Nenhum deles é distribuído com o repositório: o `setup` os instala a partir do registro npm com `npm ci`. A coluna de licença reproduz o campo `license` que o lock registra para cada pacote.

| Pacote | Versão | Licença declarada |
|---|---|---|
| @playwright/cli | 0.1.21 | Apache-2.0 |
| playwright | 1.64.0-alpha-1789764292000 | Apache-2.0 |
| playwright-core | 1.64.0-alpha-1789764292000 | Apache-2.0 |
