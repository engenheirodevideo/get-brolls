---
type: documentation
status: current
created: 2026-09-15
updated: 2026-12-15
tags: [get-brolls, guide, installation, providers, storyboard]
---

# Guia completo — getbrolls

Este é o manual operacional único do **GET B-ROLLS — ENGENHEIRO DE VÍDEO**: instalação, atualização, compatibilidade, fluxo editorial, provedores, plugins, pastas do projeto, roteiro, clientes, navegador, Instagram e Storyboard. Para o primeiro uso, comece pelo [manual e tutorial](MANUAL.md).

## Navegação rápida

- [Instalação](#instalação)
- [Compatibilidade](#compatibilidade)
- [Fluxo editorial](#fluxo-editorial)
- [Perfil do workspace](#perfil-do-workspace-getbrollstoml)
- [Estado do projeto e progresso](#estado-do-projeto-e-progresso)
- [Comandos de apoio](#comandos-de-apoio)
- [Fontes e transportes](#fontes-e-transportes)
- [Plugins](#plugins)
- [Tipos de assets](#tipos-de-assets-e-formatos)
- [Roteiro e componentes](#roteiro-e-componentes)
- [Clientes e receitas](#clientes-e-receitas)
- [Captura pelo navegador](#captura-de-notícias-e-páginas-pelo-navegador)
- [Instagram](#instagram--navegadorplaywright-dois-streams-e-mp4)
- [Storyboard](#storyboard)
- [Apêndice — utilitários legados](#apêndice--utilitários-legados)

## Instalação

Instale a stack inteira antes de rodar o instalador: Python 3.11 a 3.14 (recomendado: 3.13 ou 3.14), FFmpeg/ffprobe com libfreetype (`drawtext`), Node 22+ com npm/npx, curl e Git. O README traz o comando por sistema; `doctor` confirma com `ready: true` (só depende de `summary.missing` vazio) e, com a stack inteira, `contact_sheet.labels: true` — opcional: sem libfreetype ou fonte TrueType o `ready` continua `true`, só o contact sheet sai sem número e timecode.

### Dependências por capacidade

| Componente | Necessário para |
|---|---|
| Python 3.11 a 3.14 | CLI e coletor de pares Instagram |
| FFmpeg e ffprobe, executáveis | Prévia, cortes, vídeo+áudio e validação |
| yt-dlp com extras `default` (inclui EJS) | Busca YouTube e aquisição de URLs sociais |
| Node 22+ | Playwright CLI e EJS do yt-dlp; Deno 2.3+ é alternativa apenas ao runtime EJS |
| Node/npm/npx + Playwright CLI + navegador | Captura de streams Instagram e inspeção pelo navegador |
| curl | Baixar os dois streams Instagram capturados |
| Bash e awk | Somente os helpers opcionais em `scripts/getbrolls/tools/youtube/`; a CLI principal não depende deles |
| FFmpeg com `drawtext` (libfreetype) + fonte DejaVu, Liberation ou Arial | Índice por célula e banner (título, ID, janela) no contact sheet da CLI e dos helpers Bash; use `GB_FONT_FILE` para indicar outra fonte TrueType. Sem `drawtext`, o sheet sai sem rótulos e o Storyboard imprime a legenda de tempos; `doctor` mostra o estado em `contact_sheet` |

### Instalar como pacote

Além do checkout e do plugin, o getbrolls instala como comando: `uv tool install --python 3.13 getbrolls` (ou `pipx install --python python3 getbrolls`), seguido de `getbrolls setup` e `getbrolls doctor`. Para só experimentar, sem instalar o comando de forma permanente, `npx getbrolls <comando>` precisa apenas do `uvx` (que vem com o `uv`) no `PATH`: o `uvx` baixa o pacote e o guarda em cache e, se faltar, baixa também o Python; o `setup` guarda o runtime em `$GB_HOME`, então as chamadas seguintes o encontram, mas para o uso diário prefira a instalação acima. O `--python 3.13` escolhe um Python da faixa validada, 3.11 a 3.14, e o `uv` baixa esse Python se ele faltar; o pipx não baixa Python sozinho e usa o `python3` do `PATH`, que precisa estar na faixa (no Windows, troque por `--python 3.13`, que o pipx acha pelo `py`). O `uv tool` e o `pipx` instalam o pacote num ambiente isolado, com um Python próprio: o Python global não importa `getbrolls` nem `getbrolls.instagram_pairs`. Para rodar um módulo, use o Python desse ambiente, que o `doctor` mostra em `install.cli.argv[0]` (com `jq`: `getbrolls doctor | jq -r '.install.cli.argv[0]'`), por exemplo `"<esse caminho>" -P -m getbrolls.instagram_pairs --help` (no PowerShell, a linha começa com `&`). Os exemplos deste guia usam o comando `getbrolls …`. Num clone, sem instalar o pacote, `python3 scripts/gb.py …` roda os mesmos comandos (no Windows, `python scripts/gb.py …`; de outra pasta, use o caminho absoluto de `scripts/gb.py`). No plugin do Claude Code nada muda: o agente roda a CLI pela raiz do plugin. No pacote não existe `.env` de checkout: use `$GB_HOME/.env`. O runtime (yt-dlp e Playwright) fica em `$GB_RUNTIME_DIR` ou, sem ela, em `$GB_HOME/runtime/<versão das dependências>/`.

`getbrolls setup` instala esse runtime, sem perguntar nada:

- **yt-dlp:** uma venv criada com o Python que roda o getbrolls, com o `requirements.txt` fixado, em `.venv/`.
- **Playwright CLI:** `npm ci --ignore-scripts` a partir do `package.json`/`package-lock.json` fixados, em `.tools/`; precisa de Node 22+ e npm no `PATH` (sem eles, essa parte fica de fora, com a dica de instalação).
- **Onde:** cada parte numa pasta própria, `$GB_HOME/runtime/<versão>/`, com a versão calculada dos arquivos de dependência dela; com `GB_RUNTIME_DIR`, as duas vão para essa pasta. `getbrolls setup --where` mostra os caminhos e qual está em uso, sem instalar nada.
- **Sistema:** FFmpeg, ffprobe, curl e Node só são conferidos, com o comando do sistema operacional (`brew install ffmpeg`, `sudo apt install ffmpeg`, `winget install Gyan.FFmpeg`).
- **Idempotente:** rodar de novo não refaz o que está pronto; uma instalação interrompida é refeita na próxima. Nunca mexe no projeto nem na pasta da instalação.
- **Depois de atualizar o getbrolls, rode `getbrolls setup` de novo:** só a parte cuja versão das dependências mudou é instalada. `getbrolls setup --upgrade ytdlp` atualiza o yt-dlp além da versão fixada.
- **Saída:** progresso no stderr, JSON no stdout; código `0` pronto, `4` se ainda falta algo. `getbrolls setup --check` só confere, com os mesmos itens obrigatórios do `doctor` (yt-dlp, Playwright CLI, FFmpeg, ffprobe, curl, Node, npx e os arquivos de dados); o `ready` dos dois bate.
- **Segredos:** o ambiente dos passos não leva `*_API_KEY`, `*_TOKEN` nem `*_SECRET`, com uma exceção: o `npm ci` recebe o `NPM_TOKEN`, que o `.npmrc` de um registro privado costuma ler.
- **Venv quebrada se refaz sozinha.** A venv só conta como pronta se o Python dela ainda existe e importa o yt-dlp (`python -I -c "import yt_dlp"`, com tempo curto). Python do sistema removido ou atualizado: o `setup` refaz a venv, e o `setup --check`/`doctor` dão o yt-dlp como ausente, mesmo com outro yt-dlp no `PATH`.
- **Qual yt-dlp vale:** o do pin `GB_YTDLP_PATH`, depois o da venv (a do runtime ou `GB_VENV_PATH`), depois o do `PATH`. Em `setup --check`, `steps[ytdlp].found` é o que está em uso e `source` diz de onde veio (`env`, `venv` ou `path`).
- **`--upgrade ytdlp`:** `upgrade.status` é `upgraded` (mudou o yt-dlp, o yt-dlp-ejs ou ambos), `unchanged` (o pip terminou com as mesmas versões, com o motivo em `upgrade.warnings`; sai `0`) ou `failed`. Na falha, a venv é refeita na versão fixada e o `setup` sai `1`; se nem isso der, a venv é removida e o `setup` sai `4`. O `doctor` aceita a versão do yt-dlp que esse comando registrou e a versão registrada do yt-dlp-ejs. Se o marcador não registrar o EJS, como nos gravados por versões anteriores, vale o EJS instalado enquanto o yt-dlp instalado for o registrado; caso contrário, vale o pino original dele. Se uma versão divergir, o `doctor` indica `stale`. Rode `getbrolls setup` para restaurar as dependências fixadas da venv gerenciada.
- **`--where`** mostra, sem instalar nada, onde cada parte fica e qual está em uso (`--where venv` ou `--where tools` para uma só). Uma pasta que não dá para ver traz `exists: null` e `problem` (`sem_permissao` ou `ilegivel`).
- **Python antigo:** abaixo do 3.11, `scripts/gb.py` e os instaladores param com "getbrolls precisa de Python 3.11 ou mais novo; você tem X.Y" e código `4`.
- **Dois `setup` ao mesmo tempo:** o segundo para com `error_code: "LOCKED"` e código `1`. A pasta `runtime/<versão>` nunca pode ser um link: o `setup` recusa.
- **Windows:** os comandos sugeridos pela ferramenta (`summary.do.command`) usam `python` e aspas duplas e rodam colados no PowerShell, no cmd e no Git Bash quando nenhum caminho tem `$`, `%` ou `"`; com esses caracteres, ajuste as aspas à mão.

Instale Git para usar `git clone`, o plugin do Claude Code ou plugins do getbrolls instalados por URL git. As coletas locais dispensam Git. API key YouTube não é necessária. Pexels/Pixabay usam apenas suas próprias chaves opcionais. `curl-cffi` é extra opcional do yt-dlp, não requisito universal.

### macOS

Instale Python, FFmpeg, curl e Node pelo gerenciador de pacotes do sistema. Em macOS com Homebrew:

```sh
brew install python@3.14 ffmpeg node git curl
echo 'export PATH="$(brew --prefix python@3.14)/libexec/bin:$PATH"' >> ~/.zprofile
```

O `python@3.14` do Homebrew só põe `python3.14` no `PATH`; a segunda linha põe o `python3` dele na frente: abra um terminal novo e confira com `python3 --version`.

Dentro da pasta da skill `get-brolls/`:

```sh
bash scripts/install.sh --check
bash scripts/install.sh
```

O instalador confere Python 3.11 ou mais novo, Node 22+, npm/npx e os executáveis base e delega ao `setup` do clone (`python3 scripts/gb.py setup`, que também pode ser rodado direto): `yt-dlp[default]`/EJS do PyPI via `requirements.txt` e `@playwright/cli@0.1.21` do npm vão para `$GB_HOME/runtime/<versão>/` (ou `GB_RUNTIME_DIR`), compartilhados entre instalações e versões do plugin, fora do repositório. No fim ele roda o `doctor` e sai com o código dele (`4` = faltam itens, listados). Não instala executáveis do sistema nem altera a instalação do agente. Uma `.venv`/`.tools` antiga na pasta da skill continua valendo enquanto o runtime compartilhado não existe. A CLI procura o yt-dlp do runtime em uso, depois o `PATH`; o `setup --where` do clone mostra qual é (o `getbrolls` do `PATH`, se houver, pode ser outra instalação):

```sh
python3 scripts/gb.py setup --where
python3 scripts/gb.py doctor
```

### Windows

Instale Python 3.11 a 3.14 (recomendado: 3.13 ou 3.14), FFmpeg e Node 22+ pelos instaladores oficiais ou pelo gerenciador de pacotes da sua preferência. Durante a instalação, habilite o `PATH`. Abra PowerShell na pasta `get-brolls/` e execute:

```powershell
powershell -ExecutionPolicy RemoteSigned -File scripts/install.ps1 -Check
powershell -ExecutionPolicy RemoteSigned -File scripts/install.ps1
python scripts/gb.py doctor
```

Uma pasta que veio de um zip baixado pode precisar de `Unblock-File -Path scripts\*.ps1` uma vez; esse passo é da pessoa, não do agente, e nada aqui altera a política de execução da máquina. Se a política recusar `.ps1`, `python scripts/gb.py setup --check` e `setup` rodam sem executar script. O instalador delega ao `python scripts/gb.py setup`, com o runtime em `$GB_HOME\runtime` (layout `.venv\Scripts`), e o launcher `.cmd` do Playwright; não exige Git Bash nem WSL. Se a política local já permite scripts, também é possível executar `& .\scripts\install.ps1`. Os helpers `.sh` de YouTube são opcionais; no Windows, use `search`, `preview`, `fetch` e `verify` pela CLI principal.

Linux continua compatível como plataforma secundária. Em Ubuntu/Debian, instale `python3` (3.11 a 3.14), `python3-venv`, `ffmpeg` e `curl`, além de Node 22+, e use `scripts/install.sh` como no macOS. Quando o apt traz um Node mais velho, o [README](../README.pt-BR.md#0-instale-a-stack-inteira) mostra como instalar pelo nvm.

`doctor` lista executáveis e transporte e confere a venv que a CLI usa — a do runtime, a `.venv` antiga do checkout enquanto o runtime compartilhado não existe, ou a de `GB_VENV_PATH` — contra os pinos de `requirements-bootstrap.txt` e `requirements.txt`: venv quebrada ou com versão diferente (por exemplo, código atualizado por `git pull` ou `/plugin update` sem rodar o `setup` de novo) aparece em `summary.missing` como `venv`, e `summary.do` traz o conserto (o `setup`; com `GB_VENV_PATH`, atualizar essa venv ou remover a variável). O bloco `venv` do JSON só aparece quando há venv em uso (não com `GB_YTDLP_PATH`). Não certifica login, acesso a cada site ou extração ao vivo. `doctor --live` faz buscas remotas explicitamente e pode consumir quota dos bancos configurados.

### Navegador / Instagram

**Pacote instalado com uv ou pipx.** Depois do `getbrolls setup`, consulte `getbrolls setup --where tools`. O campo `in_use.executable` aponta para o Playwright CLI instalado. Se estiver vazio, rode `getbrolls doctor` e corrija os itens de `summary.missing` antes de continuar.

No macOS ou Linux, guarde esse caminho e confira a versão.

```sh
playwright="$(getbrolls setup --where tools | python3 -c 'import json, sys; print((json.load(sys.stdin).get("in_use") or {}).get("executable") or "")')"
"$playwright" --version
```

No PowerShell, leia a saída como UTF-8 e use o operador de chamada `&`.

```powershell
$encoding = [Console]::OutputEncoding
try {
    [Console]::OutputEncoding = [System.Text.Encoding]::UTF8
    $tools = getbrolls setup --where tools | Out-String | ConvertFrom-Json
} finally {
    [Console]::OutputEncoding = $encoding
}
$playwright = $tools.in_use.executable
& $playwright --version
```

Nos exemplos de navegador deste guia, substitua a chamada ao lançador `scripts/playwright.sh` por `"$playwright"` e a do `scripts/playwright.ps1` por `& $playwright`. Mantenha os argumentos que vêm em seguida. Os lançadores ficam no clone e no plugin.


Use primeiro o navegador autorizado já conectado ao agente. Se o usuário indicou Chrome logado, selecione esse Chrome no plugin e abra o Reel ali; não troque silenciosamente para navegador integrado sem login.

Alternativa com a extensão oficial Playwright já instalada no Chrome:

```sh
bash scripts/playwright.sh -s=getbrolls-instagram attach --extension=chrome
bash scripts/playwright.sh -s=getbrolls-instagram tab-list
bash scripts/playwright.sh -s=getbrolls-instagram tab-select INDICE_OBSERVADO
```

No Windows PowerShell, use os mesmos argumentos pelo launcher nativo:

```powershell
& .\scripts\playwright.ps1 -s=getbrolls-instagram attach --extension=chrome
& .\scripts\playwright.ps1 -s=getbrolls-instagram tab-list
& .\scripts\playwright.ps1 -s=getbrolls-instagram tab-select INDICE_OBSERVADO
```

A extensão Playwright e o plugin de navegador do agente são integrações diferentes. Use a que estiver disponível; não tente conectar a extensão de uma ferramenta com a CLI da outra. A instalação da CLI não instala extensões nem importa cookies. Consulte a [documentação oficial da extensão](https://github.com/microsoft/playwright/blob/main/packages/extension/README.md) quando precisar configurar essa alternativa.

Sem navegador existente, as ferramentas e a política do host decidem: uma sessão própria só se o host permitir rodar a CLI do Playwright e a pessoa entrar sozinha nela; senão, explique e aceite o MP4 dela:

```sh
bash scripts/playwright.sh -s=getbrolls-instagram open https://www.instagram.com/ --headed
```

Se faltar o navegador, execute `bash scripts/playwright.sh install-browser chrome` no macOS ou `& .\scripts\playwright.ps1 install-browser chrome` no Windows, conforme `--help` da CLI. Login ocorre nessa sessão e depende da conta do usuário. Nunca distribua perfis, cookies ou sessões de outra pessoa.

O método completo está na seção [Instagram pelo navegador](#instagram--navegadorplaywright-dois-streams-e-mp4): navegador → streams vídeo/áudio → configs privados → curl → FFmpeg → ffprobe. O script de pares não substitui a etapa de captura operada pelo agente.

Referências de instalação: [yt-dlp/EJS](https://github.com/yt-dlp/yt-dlp/wiki/EJS), [Playwright CLI](https://github.com/microsoft/playwright-cli). Não há bibliotecas dessas ferramentas distribuídas junto da skill; o instalador obtém as distribuições oficiais.

### Configuração

No pacote instalado com uv ou pipx, crie `$GB_HOME/.env` somente se precisar de configurações privadas. Veja a pasta em `install.gb_home` no `doctor`. O padrão é `~/.getbrolls/.env`. Os modelos ficam no repositório.

No clone, copiar `.env.example` para `.env` é opcional (`cp .env.example .env` no macOS; `Copy-Item .env.example .env` no PowerShell). O mesmo arquivo existe comentado em português, `.env.example.pt-BR`: as variáveis e os valores são idênticos, só os comentários mudam de língua. O `.env` que vale é, do mais forte ao mais fraco: `--env-file`, `GB_ENV_FILE` (só no ambiente do processo), o `.env` da raiz da skill (checkout ou plugin, independentemente da pasta atual) e `$GB_HOME/.env`. Só um é lido: havendo dois, vale o de cima e todo comando avisa `ENV_FILE_SHADOWED`; o `doctor` mostra o escolhido em `install.env_file`. `GB_HOME` dentro de `$GB_HOME/.env` é recusado e, em outro `.env`, sai com o aviso `DEPRECATED` (a leitura some na 2.7). Ambiente do processo prevalece. Além das variáveis do core, o `.env` aceita as de `permissions.env` de cada plugin instalado que ficam no espaço de nomes dele — o id em maiúsculas seguido de `_` (ex.: `BANCO_HTTP_TOKEN` do `banco_http`); qualquer outro nome é recusado. Essas variáveis de plugin chegam só ao plugin, por `api.env`: nunca vão para o ambiente do processo nem para ffmpeg, yt-dlp, git ou qualquer outro subprocesso. `--env-file` é opção da raiz do parser e vem antes do subcomando: `getbrolls --env-file CAMINHO <subcomando> …`. Nunca distribua `.env`, cookies, configs CDN ou perfis do navegador.

Duas variáveis da 2.6 valem para qualquer comando. `GB_LOCK_WAIT_S` (0 a 3600 segundos; padrão 0) faz um comando esperar o projeto ocupado por outro antes de sair com `LOCKED`; com 0, ele recusa na hora. Fora do intervalo, ou sem ser um número, o comando para e diz o que corrigir. `GB_LIBRARY=off` desliga a biblioteca entre projetos: `learn` e `library` respondem `enabled: false` e não leem nem gravam nada. A tabela completa das variáveis `GB_*` está em [CLI_CONTRACT.md](CLI_CONTRACT.md).

#### Caminhos explícitos de ferramentas

Quatro variáveis opcionais fixam onde cada ferramenta está, úteis quando há mais de uma instalação na máquina, quando o `PATH` do agente difere do seu ou quando a venv fica fora da pasta da skill. Valem pelo ambiente do processo, pelo `.env` da skill ou por `getbrolls --env-file CAMINHO <subcomando> …`, como as demais `GB_*`.

| Variável | Fixa | Descoberta padrão quando ausente |
|---|---|---|
| `GB_YTDLP_PATH` | Executável do yt-dlp | `.venv/Scripts/yt-dlp.exe`, `.venv/Scripts/yt-dlp`, `.venv/bin/yt-dlp` da venv em uso e depois o `PATH` |
| `GB_VENV_PATH` | Pasta `.venv` usada para localizar o yt-dlp | a do runtime (`setup --where venv`) |
| `GB_FFMPEG_PATH` | Executável do FFmpeg | `ffmpeg` no `PATH` |
| `GB_FFPROBE_PATH` | Executável do ffprobe | `ffprobe` no `PATH` |

Precedência: a variável explícita vence a descoberta. Ausente ou vazia, o comportamento é exatamente o anterior. O valor é resolvido para caminho absoluto antes de qualquer validação, então um pin relativo não muda de significado conforme a pasta atual. Definida e apontando para um caminho inexistente, para algo que não é arquivo executável, sem permissão de execução ou — no caso de `GB_VENV_PATH` — que não seja diretório, o comando falha nomeando a variável e o caminho, em vez de voltar em silêncio à descoberta. `GB_VENV_PATH` apontando para uma venv **sem** yt-dlp também falha nomeando a variável, a pasta e os layouts procurados: o pin é uma promessa, não uma sugestão, e não há queda silenciosa para o `PATH`. `doctor` lista os pins ativos em `tool_paths`, uma linha por variável, mostra `{}` quando nenhum está definido e publica em `resolved` o executável absoluto realmente usado por ferramenta. Um pin inválido não derruba o `doctor`: ele aparece em `summary.missing` com a mensagem do erro, para que o diagnóstico continue legível. Não existe variável para o interpretador Python: a skill não reinvoca o Python em nenhum ponto.

```sh
GB_FFMPEG_PATH=/opt/homebrew/bin/ffmpeg getbrolls doctor
```

#### Brief e regras fora da pasta do projeto

`GB_BRIEF_FILE` e `GB_RULES_FILE` podem apontar para **qualquer lugar** da máquina — fora do projeto e fora da pasta da skill: um cofre de notas, um repositório de cliente, uma pasta sincronizada. Caminho relativo é resolvido a partir da pasta atual, e `~` é expandido. Como qualquer `GB_*`, valem pelo ambiente do processo, pelo `.env` da skill ou por `--env-file`.

`init-brief` escreve exatamente no arquivo que o `brief` vai ler, `GB_BRIEF_FILE` incluído, e **cria as pastas-mãe** que faltarem: `GB_BRIEF_FILE=~/clientes/acme/briefs/reel-01.md getbrolls init-brief --project .` funciona mesmo que `~/clientes/acme/briefs/` ainda não exista.

`GB_RULES_FILE` é outra coisa: não é o RULES.md do projeto, é uma **camada intermediária** entre o RULES.md global (`~/.getbrolls/RULES.md`) e o do projeto, e vem de fora do projeto — por isso os campos de responsabilidade (quem assina, a declaração) são descartados dela, com aviso. Ela precisa existir: apontando para um arquivo inexistente, o comando falha nomeando a variável. `init-rules` sempre grava o `RULES.md` da pasta do projeto (criando as pastas-mãe que faltarem), nunca o arquivo de `GB_RULES_FILE` — para preparar essa camada, copie `docs/RULES.md` para lá à mão e edite o bloco ```json.

### Perfil do workspace (`getbrolls.toml`)

Em vez de um script que exporta `GB_HOME`, `GB_CACHE_DIR`, `GB_VENV_PATH`, `GB_YTDLP_PATH`, `GB_FFMPEG_PATH`, `GB_FFPROBE_PATH` e `GB_PLUGINS`, um `getbrolls.toml` na raiz do workspace fixa os mesmos valores para quem trabalha ali:

```toml
requires = "==2.6.4"
home = ".getbrolls"
cache_dir = ".cache/getbrolls"
plugins = []

[tools]
venv = "/caminho/do/workspace/tools/beta/.venv"
ytdlp = "/caminho/do/workspace/tools/beta/.venv/bin/yt-dlp"
ffmpeg = "/usr/local/bin/ffmpeg"
ffprobe = "/usr/local/bin/ffprobe"
```

Como migrar: escreva o arquivo, rode `getbrolls profile --action trust` (mostra o que ele fixaria e o sha256), confira e rode `getbrolls profile --action trust --yes --expect <sha256>`; depois compare `getbrolls profile --action show` com o `doctor` do script antigo. Não precisa mais do `mkdir`: as pastas são criadas quando o primeiro comando grava nelas.

- **Onde é achado:** `--profile <arquivo>`, depois `GB_PROFILE`, depois subindo a partir do `--project` e, por fim, da pasta atual. `--profile off` (ou `GB_PROFILE=off`) desliga.
- **Precedência:** flag > ambiente (incluindo o `.env`) > perfil > padrão, então um `GB_*` exportado ainda ganha do arquivo. O `home` do perfil é aplicado antes, e por isso decide qual `$GB_HOME/.env` é lido.
- **Campos:** `requires` (a versão do getbrolls aceita; outra sai com `4`), `home`, `cache_dir` e `runtime_dir` (absolutos ou relativos ao `getbrolls.toml`, sem `~`), `plugins` (um teto sobre `GB_PLUGINS`: `[]` desliga todos, uma lista limita, nunca acrescenta) e `[tools]` (`ffmpeg`, `ffprobe`, `ytdlp`, `venv`, só caminhos absolutos).
- **`runtime_dir` é a raiz do runtime:** o `setup` grava `.venv/` e `.tools/` direto nela, sem a subpasta `<versão>`. Pasta montada por outra versão do getbrolls é recusada.
- **Confiança:** editou o arquivo, precisa confiar de novo; `getbrolls profile --action untrust` desfaz. O único dispensado é `$GB_HOME/getbrolls.toml`. Sem confiança, só `doctor`, `profile`, `capabilities` e `setup --check`/`--where` rodam, relatando o problema; o resto para com código `2` antes de tocar em nada.
- **Num repositório compartilhado,** prefira um `home` absoluto fora dele: o `.env` e o `plugins.json` de lá não entram no sha do perfil, e a prévia do `trust` avisa quando o `home`, o `runtime_dir` ou o `cache_dir` caem dentro da pasta do toml.
- **`doctor`** mostra em `install.profile` o perfil em vigor e em `install.gb_home_source` de onde veio a pasta pessoal (`env`, `env_file`, `profile` ou `default`). O perfil não escolhe qual instalação roda: use `requires` para exigir a versão certa.

O modelo de ameaça (quem pode confiar, onde a confiança mora, o que os processos filhos herdam) está em [SECURITY.md](SECURITY.md#perfil-getbrollstoml).

### Codex, Claude Code e outros agentes

Use o repositório oficial [engenheirodevideo/get-brolls](https://github.com/engenheirodevideo/get-brolls): `git clone --branch v2.6.4 --depth 1 https://github.com/engenheirodevideo/get-brolls.git`. Clone ou copie a pasta completa da skill para **um** dos destinos abaixo. Escolha instalação pessoal ou por projeto para evitar duplicatas com o mesmo nome. Exclua `.venv/`, `.tools/`, `__pycache__/`, projetos e arquivos privados ao copiar uma árvore de desenvolvimento. Execute o instalador no destino final; não mova uma venv entre pastas:

| Agente | Pessoal | Projeto | Invocação |
|---|---|---|---|
| Codex | `~/.agents/skills/get-brolls/` | `.agents/skills/get-brolls/` | `$get-brolls` |
| Claude Code | `~/.claude/skills/get-brolls/` | `.claude/skills/get-brolls/` | `/get-brolls` |
| Outros agentes | a pasta de skills do agente (clone como skill) | a pasta de skills do projeto, se houver | pelo nome da skill, `get-brolls`; sem comandos `/get-brolls:…` |

**Outros agentes.** Clone como skill e rode, pelo caminho absoluto: `python3 <caminho-absoluto>/scripts/gb.py setup --check`, depois `setup` e `doctor`. Não existe `${CLAUDE_PLUGIN_ROOT}` nem comando de barra fora do Claude Code: onde o SKILL.md cita `/get-brolls:get-brolls-setup` ou `/get-brolls:get-brolls-brief`, peça o passo em palavras (preparar o ambiente, entrevistar o brief). Antes de rodar, diga à pessoa o que o `setup` faz: baixa yt-dlp/EJS do PyPI e o Playwright CLI do npm para `$GB_HOME/runtime`, sem tocar em instalações globais; rode só o que ela autorizou, e, se o host recusar um comando ou pedir elevação, pare e entregue o comando exato à pessoa. O agente precisa de um shell com Python 3.11 a 3.14, FFmpeg, curl e Node 22+ com npx. Para Instagram, ainda precisa de respostas de rede do navegador; sem isso, a pessoa fornece o MP4.

Preserve cópias anteriores antes de substituir. Abra nova sessão para verificar descoberta. Use caminhos absolutos quando executar de outra pasta:

```sh
python3 "$GB_SKILL_DIR/scripts/gb.py" doctor
python3 "$GB_SKILL_DIR/scripts/gb.py" search --provider youtube --query "NASA Artemis" --limit 3 --project "$GB_PROJECT"
```

Defina `GB_SKILL_DIR` e `GB_PROJECT` com os caminhos reais. A trava de projeto usa o mecanismo nativo de cada sistema (`flock` em macOS/Linux e `msvcrt` no Windows). A CLI principal funciona sem Bash; Bash fica restrito aos helpers opcionais de YouTube.

A entrada da skill segue o padrão Agent Skills (`name`, `description`, `license`, `metadata`). `agents/openai.yaml` é opcional e específico do Codex. `CLAUDE.md` e `GEMINI.md` na raiz só roteiam para o SKILL.md (operação) e o AGENTS.md (manutenção). Não há dependência de hooks, MCP nem permissões preaprovadas.

### Verificação e atualização

Após instalar, confirme `yt-dlp` e `playwright-cli` em `doctor`. No pacote instalado, siga a seção [Navegador / Instagram](#navegador--instagram) para consultar `in_use.executable`. No clone ou plugin, execute `bash scripts/playwright.sh --version` no macOS ou `& .\scripts\playwright.ps1 --version` no Windows; os dois (e os helpers de YouTube) acham o runtime por `setup --where tools` (ou `venv`). Um status positivo indica disponibilidade, não que todas as URLs serão acessíveis.

O conjunto de referência é yt-dlp 2026.10.26, EJS 0.8.0 e Playwright CLI 0.1.21. A partir da 2.3.5, `requirements.txt` fixa também as dependências Python transitivas; a partir da 2.5.1, cada uma com o sha256 de todos os arquivos que o PyPI publica, gerado de `requirements.in`. O `setup` instala primeiro o pip de `requirements-bootstrap.txt` e depois o `requirements.txt`, os dois com `--require-hashes --only-binary :all:`: arquivo com hash diferente é recusado e nenhum sdist é construído. `package.json` e `package-lock.json` registram o conjunto npm; o `setup` copia esses manifestos para a `.tools/` do runtime e executa `npm ci --ignore-scripts`. Nenhuma biblioteca é incluída no repositório. Os executáveis Python, Node, FFmpeg e curl continuam sendo instalados pelo usuário.

Atualizações de dependências devem entrar por PR, com instalação completa e testes; o Dependabot está configurado para propor essas mudanças semanalmente. Preserve configurações privadas antes de atualizar a skill e repita um ensaio da rota utilizada se as dependências mudarem. Se você personalizou a `.tools/node_modules` do runtime, `npm ci` substituirá essa árvore pela versão registrada no lockfile; mantenha ferramentas próprias fora da pasta gerenciada da skill.

Se `--check` falhar, instale o executável/versão apontado. Se a extração falhar, confirme primeiro que a URL abre no navegador autorizado; confira instalação, sessão e disponibilidade do post. Não peça chave YouTube. Para URL CDN Instagram expirada, recapture os dois canais e siga o guia de recuperação. Como os ensaios reais são registrados, e os limites conhecidos, está em [Qualidade e evidências](QUALITY.md).

## Compatibilidade

- Python 3.11 a 3.14, FFmpeg/ffprobe; yt-dlp[default]/EJS e runtime JS para fontes sociais. Navegador/Playwright e curl no processo Instagram.
- O Storyboard usa navegador moderno com JavaScript, Blob e localStorage. Se armazenamento local falhar, exporte o JSON antes de fechar.
- Caminhos de prévias são relativos: para só mostrar o Storyboard, compartilhe o pacote mínimo, `review.html` com a pasta `previews/` ao lado. Nunca a pasta `brolls/` inteira: ela guarda logs e diagnósticos.
- CLI preserva schema do manifest v1 e adiciona `project_id`, metadados de prévia e revisão. Exportação de revisão usa `templateVersion: 2`.
- Artefatos do protótipo anterior não têm assinatura de fonte/intervalo; não podem ser importados. Regenere o storyboard com `review`.
- `--shot` permite múltiplos inserts da mesma fonte; sem ele, a resolução deduplica por fonte.
- Utilitários YouTube e coletor Instagram fazem parte do mesmo núcleo `scripts/getbrolls/`. Review usa GIF/imagens, sem player remoto incorporado.
- Projeto local confiável, uso serial. Comandos simultâneos no mesmo projeto são recusados. Não há colaboração multiusuário; evidências remotas por fonte estão em QUALITY.
- macOS e Windows são as plataformas principais, com instaladores próprios; Linux é plataforma secundária. A trava local tem backend nativo nos três.
- O transporte HTTP de APIs e bancos conecta direto aos IPs públicos validados, com a validação normal do certificado HTTPS, e não usa proxy do ambiente. curl e yt-dlp **herdam** o proxy do ambiente (`HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY`), e o navegador usa o proxy do sistema. Redes que exigem proxy precisam de uma conexão direta autorizada para as APIs; o `doctor` mostra em `install.proxy` quais variáveis de proxy estão no ambiente.

### Plugin do Claude Code

O repositório também é um marketplace de plugin do Claude Code (`.claude-plugin/plugin.json` e `.claude-plugin/marketplace.json`). A instalação usa dois comandos na sessão do Claude Code:

```text
/plugin marketplace add engenheirodevideo/get-brolls#v2.6.4
/plugin install get-brolls@engenheirodevideo
```

Na primeira sessão, execute `/get-brolls:get-brolls-setup`: o comando em `commands/get-brolls-setup.md` roda `setup --check`, `setup` e `doctor` pela raiz do plugin, e devolve o veredito em uma linha. A skill é acionada pelo contexto do pedido; a forma explícita é `/get-brolls:get-brolls`.

A skill do plugin fica em `skills/get-brolls/SKILL.md` e referencia os arquivos por `${CLAUDE_PLUGIN_ROOT}`, a raiz do plugin instalado — um diretório de cache versionado (`~/.claude/plugins/cache/engenheirodevideo/get-brolls/<versão>/`). Execute o instalador e o `doctor` pelo caminho absoluto dessa pasta, de qualquer cwd. As dependências ficam em `$GB_HOME/runtime`, fora da pasta do plugin, e sobrevivem ao `/plugin update`: rode o `setup` de novo só se o `doctor` apontar yt-dlp ou Playwright ausentes (a versão das dependências mudou). Prefira variáveis de ambiente ou um `.env` fora da pasta gerenciada para as chaves opcionais, apontado na raiz do parser: `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" --env-file CAMINHO <subcomando> …`. O fluxo clone-como-skill continua suportado sem mudanças para Codex e instalações manuais, com o SKILL.md da raiz como fonte canônica.

#### Permissões (opcional)

Se você não quiser confirmar cada execução do CLI, registre uma permissão própria com `/permissions` na sessão do Claude Code:

```text
/permissions
Allow → Bash
python3 /caminho/real/do/plugin/scripts/gb.py *
```

Escreva o caminho absoluto já resolvido da instalação revisada, porque o `/permissions` não expande variáveis: no plugin, o que `${CLAUDE_PLUGIN_ROOT}/scripts/gb.py` vale na pasta real do plugin (o mesmo caminho em que o comando roda); num clone, o caminho absoluto dele. A pasta de cache do plugin é versionada, então refaça a regra depois de um `/plugin update`. Um curinga como `python3 */gb.py *` cobriria qualquer instalação, inclusive uma que você nunca revisou.

É uma escolha do usuário, não um requisito da skill: sem ela, cada comando é apenas confirmado na hora. A regra vale só para esse CLI, nessa pasta; não conceda permissão ampla de shell.

## Fluxo editorial

Coleta B-roll dirigida pelo contrato de edição. Confirma no navegador antes de baixar; nunca autora vídeo.

### Fluxo
> **Literal primeiro.** O material padrão é footage, print ou imagem real do fato, da pessoa, do produto, da notícia ou da tela que a narração cita. Bancos de stock (Pexels/Pixabay) entram **somente quando o usuário pedir stock explicitamente** — nunca como preenchimento automático de um beat sem fonte literal. A responsabilidade pelas condições de uso do material é de quem produz o vídeo; a skill responde pela fidelidade/literalidade e pelo registro de origem de cada asset, feito por `permit` e pela proveniência gravada no ledger.
>
> **Meta editorial: 8+ clipes literais por roteiro quando o conteúdo comportar.** Se os beats óbvios não fecham 8, amplie: mais empresas/pessoas citadas, cobertura de telejornal do mesmo fato, produto nomeado, pregão/mercado real ou segmentos extras da mesma fonte forte. Prefira 1080p quando disponível e confirme com ffprobe; não faça upscale para simular qualidade.
1. **plan** — dos beats de `BRIEF.md` (substituiu `clips[].bloco_roteiro` na 2.4) ou da fala do roteiro, derive N beats visuais (query em inglês). Prefira **entidade literal nomeada** (pessoa/produto/logo do que a fala cita: Sam Altman, OpenAI, SoftBank, Codex…) — é onde o YouTube dá material real e limpo. Beats abstratos (back-office, "dev", "automação") caem em tutorial/vlog/stock/desenho; use no máximo um demo de produto real (ex.: dashboard ERP) ou deixe no rosto do talento.
2. **search** — candidato registrado no projeto, sem baixar: `getbrolls search --project <PROJETO> --query "<query>" --intent literal`. Acrescente `--shot <beat.id>` para já ligar cada candidato ao beat do `BRIEF.md` (mesma semântica do `resolve --shot`: o beat vira sufixo do id). Quando o beat existe num `BRIEF.md` válido, a busca fica nas fontes de `allowed_sources` dele: `--provider` fora da lista é recusado com a lista permitida, e `auto` só consulta as fontes do beat. Para sondar uma query sem sujar as contagens do projeto, use `--dry-run`: a fonte responde, a lista sai, e nada é gravado.
3. **confirm** — preview por **contact sheet** (não um frame solto): `getbrolls preview --project <PROJETO> --candidate <ID> --start <INICIO> --end <FIM> --narration "<fala>" --reason "<motivo>"` amostra quadros igualmente espaçados numa grade numerada para ler movimento, sequência e overlays antes de baixar. **Gate: o usuário ou revisor aprova antes do corte final** (`review`/`import-review` ou `approve --channel chat`). `approve` recusa candidato sem prévia gerada: rode `preview` antes (com um ID só, um candidato de plugin vale também pela miniatura ou pelo embed que mostrou; veja [SDK](SDK.md)).
4. **download** — segmento trimado 1080p, após aprovação e `permit`: `getbrolls fetch --project <PROJETO> --candidate <ID>`.
5. **verify** — `getbrolls verify --project <PROJETO>` (tabela ffprobe + tamanho).
6. **deliver** — `getbrolls deliver --project <PROJETO>` organiza o que já foi coletado em `entrega/`, uma pasta por beat (`NN-<beat.id>-<slug do alvo>`) com o `.mp4`, o contact sheet e um `ORIGEM.md` (fonte, autor, intervalo, direitos, sha256), mais um `entrega/README.md` com a tabela de tudo. A pasta é derivada e regenerável: o `verify` a refaz sozinho ao terminar, `brolls/` continua sendo a verdade e nada lá é apagado ou renomeado. Os arquivos entram por **hardlink** (symlink e depois cópia, quando o sistema não deixar), então não ocupam disco duas vezes — mas hardlink é o *mesmo* arquivo com outro nome: **editar em `entrega/` é editar o original**. Por isso a mídia entregue nasce somente-leitura, e o `README.md` e cada `ORIGEM.md` dizem isso. Para receber cópias independentes e editáveis, rode com `GB_DELIVERY_COPY=1`. Rodar de novo é seguro: nada muda, links órfãos somem, e o que você criou dentro de `entrega/` é preservado e listado em `kept`. Um arquivo entregue que você editou não é sobrescrito — o comando termina o resto e falha no fim nomeando todos os conflitos; o `ORIGEM.md`, que é derivado, é refeito a cada rodada, o contact sheet que o `deliver` deixou dá lugar à prévia nova (um sheet que você editou também fica e vira conflito), e o link (ou a cópia intocada) de uma revisão anterior do clipe dá lugar à revisão nova. `--dry-run` mostra o plano sem escrever nada (nem na pasta, nem no manifesto) e reporta o método como `planned`. Com um `BRIEF.md` inválido, o `deliver` recusa antes de mexer em `entrega/`: é o BRIEF que dá a ordem e o nome das pastas.

### Imagens de notícia (manchete/dado)
- **Rota completa do print de tela** (capturar, registrar, revisar) em [`references/providers.md`](../references/providers.md).
- **Print de site precisa virar arquivo local verificável.** Use a captura do navegador autorizado, confira o arquivo visualmente e importe com URL, manchete, autor e data reais. Se a integração só devolver um identificador interno sem caminho acessível, registre a limitação em vez de prometer o asset.
- **Prefira notícia em VÍDEO**: cobertura real (Reuters/CNBC/Bloomberg) no YouTube pelo mesmo fluxo (vira mp4 no projeto).
- **Estático** = entregar **lista de links + o que grifar** num `BROLL-MAP.md`, pro humano printar. Alguns sites (PYMNTS) caem em Cloudflare; Benzinga abre normal.

### Engine
Motor: `yt-dlp` + FFmpeg pela CLI (`getbrolls`). Capturas de página usam a integração de navegador autorizada ou o launcher Playwright do sistema. Os helpers `.sh` que existiam antes da CLI unificada continuam disponíveis só como utilitários avulsos — ver [Apêndice — utilitários legados](#apêndice--utilitários-legados).

### Saída
O corte final fica em `broll/<arquivo>` num projeto de layout 1 (com `project.json`) e em `brolls/clips/<arquivo>` no layout 0; o `deliver` monta a `entrega/` a partir dele.

### Medição editorial deste fluxo

Se a pergunta é "esse fluxo está achando fonte literal de verdade?", a resposta não vem da suíte de testes: vem dos **testes cegos** em [eval/README.md](../eval/README.md). Um agente executor recebe só o roteiro, roda `search` → `preview` → `review` e para na revisão humana; outro agente (ou o humano) pontua cada beat pela rubrica — alcance literal, literalidade do asset, qualidade da prévia e disciplina (nada de stock sem pedido, nada aprovado sozinho). Os relatórios ficam em `eval/runs/`, e o comando `/get-brolls:get-brolls-eval` roda um caso do corpus de ponta a ponta.

## Estado do projeto e progresso

`status` responde "onde estamos?" para um projeto, sem alterar nada. Ele lê o que já está gravado — manifesto, candidatos, decisões e journal — e devolve contagem e lista de IDs por etapa: candidatos encontrados, prévias geradas, decisões pendentes/aprovadas/rejeitadas, itens com `permit` registrado, itens entregues e itens verificados.

```sh
getbrolls status --project /caminho/meu-video
```

O JSON segue a convenção dos demais comandos e traz, como no `doctor`, um objeto `summary` na frente: `line` (uma frase com as contagens), `stages` (rótulo, contagem e IDs de cada etapa) e `next` (o próximo passo real do fluxo). Abaixo dele vêm `counts`, `stages`, `items` (um resumo por candidato: estado, aprovação, direitos, prévia e arquivo final), `references`, `review_page` e `journal` (eventos registrados, último evento e se houve recuperação de gravação).

`status` é somente leitura: não grava manifesto, candidatos, prévias, clipes nem eventos, e não cria a árvore `brolls/` — num projeto inexistente ele responde "Projeto não encontrado em …; nenhum arquivo foi criado." sem escrever nada. O único arquivo tocado num projeto existente é o `brolls/diagnostics.jsonl` da auditoria. Também **não pega a trava exclusiva do projeto**: pode ser executado enquanto um `fetch` longo está em andamento, sem esperar nem falhar. Uma regressão offline compara o conteúdo e o mtime de todos os arquivos do projeto antes e depois da execução.

Mensagens de erro de `yt-dlp`, `curl`, `ffmpeg`/`ffprobe` e HTTP agora trazem o código de saída/HTTP e as últimas linhas do stderr/corpo da resposta (sempre redigidas: sem URL assinada, chave ou token) em vez de uma frase genérica — use esse trecho para diagnosticar antes de repetir o comando. Um bug interno (não um problema de dados/rede) sai com `error_code: "INTERNAL_ERROR"` e a mensagem pede para reportar `brolls/diagnostics.jsonl`, onde ficam `type`, `repr` e o traceback (também redigido) daquela execução — sem projeto, em `$GB_HOME/diagnostics.jsonl`. Nenhum erro, de nenhum comando, mostra traceback ou `repr` no terminal: qualquer exceção não tratada na CLI também vira esse mesmo envelope JSON, com código de saída 3. Códigos de saída, `error_code` e avisos, um por um: [CLI_CONTRACT.md](CLI_CONTRACT.md).

Como só lê, `status` nunca completa uma gravação interrompida: quando existe `.pending-transaction.json`, ele reporta `journal.recovered_write: "pending"`, avisa na linha do resumo e deixa a pendência para o próximo comando de escrita. Pelo mesmo motivo ele não aplica `sync_formats`: se as regras editoriais passaram a mirar outro formato, o relatório traz `format_pending` (total e por item) e `next` avisa quantas aprovações o próximo comando invalidará. `RULES.md` ilegível vira `rules_error` no lugar de uma falha, e `events.jsonl` ou `references.json` corrompidos degradam para contagem com `error`, preservando os arquivos.

### Convenção do campo `summary`

Os comandos do fluxo — `search`, `resolve`, `preview`, `review`, `import-review`, `permit`, `fetch` e `verify` — acrescentam ao próprio JSON um campo `summary` com uma linha em português no formato **verbo + objeto + resultado** (por exemplo, "Coletei o corte final de local:abc em clips/….mp4."). O campo é aditivo: nenhuma chave existente muda de nome, tipo ou posição, e integrações que já leem o JSON continuam válidas. Use essa linha para dizer ao usuário o que acabou de acontecer e `status` para o quadro completo da coleta.

## Comandos de apoio

Estes comandos saem do fluxo principal. Todos respondem JSON e, para a lista completa de flags, `getbrolls <comando> --help` ou `getbrolls capabilities`.

- `capabilities` — descreve em JSON os comandos, as flags, os códigos de saída e os comandos de plugin desta instalação. Não precisa de projeto e não grava nada; serve a agentes que precisam saber o que a CLI aceita.
- `inspect --project <projeto> (--candidate ID | --url URL) [--query "termo"]` — olha a duração, os capítulos e as legendas da fonte antes de você escolher o trecho. Com `--query`, devolve janelas de fala que combinam com o termo.
- `reject --project <projeto> --candidate ID [--reason "motivo"]` — marca o candidato como rejeitado e invalida as revisões dele. A razão fica gravada e aparece no `status`. `--candidate` pode se repetir.
- `remember --project <projeto> --candidate ID --decision approved|rejected --reason "motivo" --by "Pessoa"` — guarda a decisão na memória de referências do projeto. Veja [RULES.md](RULES.md#memória-de-referências).
- `learn --project <projeto> --query "busca" --provider youtube --outcome hit|miss` — guarda na biblioteca entre projetos uma busca que funcionou (ou não); `--preference` guarda uma preferência e `--from-candidate` um trecho útil. `library --project <projeto> --search "termo"` consulta o que foi guardado. A biblioteca nunca transfere direitos: toda resposta traz `rights_not_transferable: true`. `GB_LIBRARY=off` a desliga.
- `analysis --project <projeto> --action list|check|register` — registra as mídias do projeto de layout 1 em `analysis/` (`register --path aroll/c01.mp4`), lista o que já está registrado e confere os arquivos. `list` num projeto novo diz "Nenhuma mídia registrada".
- `migrate --project <projeto> --action plan|apply` — adota o layout 1 num projeto antigo: só acrescenta o `project.json`, sem mover nada. Rode `plan` primeiro; ele mostra o que seria gravado sem gravar.
- `environment --action list` — lista as pontes de ambiente que vêm com o getbrolls (hoje o HyperFrames), com versão, `sha256` e estado, sem rodar código delas.

## Fontes e transportes

| Fonte | Descoberta | Aquisição |
|---|---|---|
| YouTube | ytsearch sem chave | yt-dlp, intervalo via FFmpeg |
| Instagram | navegador/URL | navegador captura vídeo+áudio; coletor de pares incluído; yt-dlp como outra rota |
| TikTok | navegador/URL completa | yt-dlp |
| Pexels | API, PEXELS_API_KEY | HTTPS e cache de original para prévia |
| Pixabay | API, PIXABAY_API_KEY; cache 24 h | HTTPS e cache de original para prévia |
| Commons / NASA | APIs sem chave | HTTPS |
| Link direto (`direct_stream`) | resolve --url de `.m3u8`/`.mp4` | yt-dlp |
| Página com player embutido (`embedded_player`) | resolve --url da página; leitura do player público | yt-dlp com a página como referer |
| Local | resolve --file | arquivo local |

Fluxo único: descobrir → obter mídia de trabalho/mostrar sequência → revisão humana → corte final → verify. Prévia não equivale a aprovação. `--reference-only` é opção explícita para não adquirir mídia. Consulte o guia da fonte; Instagram começa na seção [Instagram pelo navegador](#instagram--navegadorplaywright-dois-streams-e-mp4).

`providers` declara transporte/capacidades implementadas e configuração, não garantia de acesso universal. `auto` segue a ordem de fontes das regras e o intent. Prefira entidades literais quando o roteiro citar pessoa/produto/fato.

## Provedor — YouTube

Motor: yt-dlp + FFmpeg, **sem API key**. `search --provider youtube` usa ytsearch. `resolve --url` aceita URL de vídeo/shorts; `preview` obtém o intervalo e gera GIF/contact sheet, mantendo aprovação pendente. `fetch` publica os bytes revisados após decisão humana e registro de condições do projeto.

Fluxo: `search --provider youtube --query "..."` → `preview --candidate ID --start ... --end ...` → `fetch --candidate ID` → `verify --project ...`. Configure EJS/runtime conforme este guia. Se o site exigir sessão ou negar mídia, reporte o erro real; não troque silenciosamente para API com chave. Os scripts `.sh` de `scripts/getbrolls/tools/youtube/` que usam `VIDEO_ID` direto continuam existindo como utilitários avulsos, fora do ledger/revisão — ver [Apêndice — utilitários legados](#apêndice--utilitários-legados).

## Provedor — Instagram

Rota principal: **navegador/Playwright → URL CDN de vídeo + URL CDN de áudio → curl → FFmpeg → ffprobe**. Leia a seção [Instagram pelo navegador](#instagram--navegadorplaywright-dois-streams-e-mp4) e use o coletor incluído em `scripts/getbrolls/instagram_pairs.py`.

O MP4 unido entra com `resolve --file --source-url --creator --shot`; depois preview/review/fetch. O browser captura os streams; o script baixa/junta. Não exige chave da API oficial Instagram. A página pode exigir sessão. yt-dlp também está disponível via URL completa, se funcionar para aquele post; falha dessa rota não remove o fluxo de navegador.

## Provedor — TikTok

Recebe URL completa `https://www.tiktok.com/@usuario/video/ID` e usa o extrator TikTok do yt-dlp para obter o intervalo. `resolve --url`, `preview`, revisão e `fetch` seguem o mesmo fluxo. Sem API key da plataforma.

Descubra a URL pelo navegador; não há busca global TikTok por palavra-chave implementada. Links encurtados precisam ser abertos no navegador para obter URL canônica. A existência do extrator não garante acesso a todo vídeo; teste a URL real e registre eventual exigência de sessão/indisponibilidade. Consulte [Qualidade e evidências](QUALITY.md) para os limites conhecidos.

Desde a 2.4.0, `resolve --url` de um post do TikTok faz **um** pedido de metadados ao yt-dlp (`--dump-single-json --skip-download`) e já grava `title`, `creator.name`, `creator.handle` (o `@usuario`) e `media.duration_s`. Antes disso o candidato entrava como `TikTok · <id>` com autoria e duração nulas, e o checkpoint C2 — "título, canal, duração" — não tinha o que listar. O pedido é opcional por construção: se a página recusar (post privado, região bloqueada, 429), o candidato é registrado do mesmo jeito, com os campos vazios e um aviso no diagnóstico.

**Como achar os posts recentes de um perfil.** A página de incorporação — `https://www.tiktok.com/embed/@usuario` — é a listagem pública principal para descobrir os posts recentes sem sessão: ela lista os posts do perfil com os ids de cada um no HTML. Abra essa página no navegador, colete os ids que interessam e monte a URL canônica de cada um (`https://www.tiktok.com/@usuario/video/<id>`) para passar ao `resolve --url`. A grade do perfil (`tiktok.com/@usuario`) exige sessão; a página de incorporação é a listagem pública. Por isso a grade não é visitada quando pedir login. A página de incorporação é ponto de partida para achar o endereço, não autorização de uso — as condições do post seguem pelo `permit`, como em qualquer outra fonte. **Condição de parada:** login, CAPTCHA ou desafio, recusa explícita ou limite de requisições em qualquer página, do perfil ou da incorporação, é uma parada. Pare, conte isso à pessoa e peça as URLs dos posts; não troque de rota para contornar a exigência.

## Provedor — Pexels

PEXELS_API_KEY no ambiente. API de vídeos, poster e variante MP4. Reconsulta ID no fetch. Verifique licença e requisitos da API. https://www.pexels.com/api/documentation/

Diagnóstico: `getbrolls providers`. Falha de credencial não ativa scraping ou outra conta.

## Provedor — Pixabay

PIXABAY_API_KEY no ambiente. Busca de vídeos com cache 24 horas. Reconsulta ID no fetch. Verifique licença e autoria. https://pixabay.com/api/docs/

Diagnóstico: `getbrolls providers`. Falha de credencial não ativa scraping ou outra conta.

## Provedor — Wikimedia Commons

Action API pública filtra vídeos ou fotos (`--media video|image|any`), preserva autor e licença por arquivo. Foto tem prévia estática sem intervalo: `preview --candidate ID` baixa a imagem para o cache privado e gera o cartaz; o `fetch` copia esses mesmos bytes, com a extensão real do arquivo. Licença desconhecida nunca vira domínio público. https://commons.wikimedia.org/wiki/Commons:API/MediaWiki

Diagnóstico: `getbrolls providers`. Falha de credencial não ativa scraping ou outra conta.

## Provedor — NASA

Images API pública consulta vídeos (assets MP4) e fotos (JPG/PNG/TIFF); foto segue a mesma prévia estática sem intervalo do Commons. Autoria de terceiros e condições precisam de verificação antes de permit. https://images.nasa.gov/docs/images.nasa.gov_api_docs.pdf

Diagnóstico: `getbrolls providers`. Falha de credencial não ativa scraping ou outra conta.

## Provedor — link direto e player embutido

Host que nenhuma fonte (nem plugin) reclama ainda tem a rota `open_web`, com duas partes no `resolve --url`: `direct_stream` (o link direto `.m3u8`/`.mp4` vai ao downloader nativo do yt-dlp, atrás do proxy de saída conferida) e `embedded_player` (lê a página já baixada, acha um player web embutido pela forma (sem lista de nomes), lê o script dele, extrai o link do vídeo e o entrega ao `direct_stream` com a página como referer). A precedência é sempre a mesma: plugin que reclama o host, depois as fontes embutidas pelo host, e só então estas duas.

**Link direto (`direct_stream`).** URL cujo caminho termina em `.m3u8` (HLS) ou `.mp4`, sem diferenciar maiúsculas e com a query mantida. Só HTTPS, sem usuário e senha na URL, sem `localhost`, IP privado, link-local ou endereço de metadados; o host é resolvido no `resolve` e recusado se apontar para a rede privada ou local. `--referer PÁGINA` (HTTPS pública, guardada sem query nem fragmento em `acquisition.referer`) manda a página de origem ao yt-dlp, para a CDN que confere o referer. O vídeo segue pelo yt-dlp, como YouTube e TikTok (prévia, `inspect`, `fetch`). Antes de cada uma dessas, o getbrolls lê a playlist HLS e um nível de variantes e recusa o vídeo se algum endereço citado (variante, segmento, chave, init) não for HTTPS público na 443, se a playlist tiver caractere de controle, separador Unicode, byte que não é UTF-8, endereço fora do ASCII, `URI` repetido, aspas sem fechar ou barra invertida entre aspas, nome de atributo fora de `[A-Z0-9-]` (como `X_URI`), `#EXT-X-KEY`/`#EXT-X-MAP` sem o `:` logo depois do nome, ou se a chave for de DRM de navegador (a playlist é lida pelos bytes, como o downloader nativo do yt-dlp, o leitor de referência, sem o `charset` declarado); um `.mp4` só segue quando o começo do arquivo é MP4 de fato. Durante o download, o yt-dlp sai por um proxy local (só `127.0.0.1`, porta efêmera) que confere cada conexão, inclusive redirecionamento, segmento e chave, com a mesma regra; só formato HTTP ou HLS de arquivo único é baixado, pelo downloader nativo do yt-dlp e sem FFmpeg dentro dele, e o corte do intervalo é feito depois pelo FFmpeg só no arquivo local, sem rede. Por isso o vídeo inteiro (até 1080p) é baixado antes do corte, e uma fonte com vídeo e áudio em faixas separadas sai sem áudio. Detalhes em [SECURITY](SECURITY.md#link-direto-e-página-com-player-embutido-resíduo-conhecido).

**Página com player embutido (`embedded_player`).** A página é lida uma vez: até 2 MB, 30 s no total, sem cookie, sem proxy, sem executar JavaScript, até 3 redirecionamentos, cada um conferido de novo como HTTPS público. Nenhum player é reconhecido pelo nome: com um elemento personalizado que tem `player` no nome (e o id do player num atributo, como `id`, `player-id` ou `data-…id`) e/ou um script HTTPS público, na 443, citado como script na página (`<script src=…>` ou o `.src = "…"` de um carregador), com caminho de pacote de player (`/players/<id>/…/x.js`, ou um `.js` com `player` no nome), o getbrolls lê no máximo um script (até 4 MB e 30 s; redirecionamento para outro host é recusado). Com id no elemento, vale o script cujo caminho traz esse id; sem ele, o script com pasta `/players/<id>/` vem antes do achado só pelo nome do arquivo. Achado só pelo nome, sem elemento nem pasta de player, o candidato entra com o aviso `EMBEDDED_PLAYER_GUESSED`, porque uma biblioteca de player pode citar um link de exemplo: compare a prévia com o vídeo da página antes de aprovar. Do script sai o primeiro link `.m3u8` (ou, sem HLS, `.mp4`) HTTPS público na 443. A segurança não vem de uma lista de hosts: vem das travas de destino (só HTTPS público na 443), do proxy de saída conferida, das leituras com teto, da conferência da playlist, do downloader nativo do yt-dlp e do corte só no arquivo local. O `resolve` já lê a playlist desse HLS com a conferência do link direto. O candidato guarda a página, sem query nem fragmento, em `acquisition.referer` e `creator.url`, e o yt-dlp recebe `--referer` com ela. A chave `drm` do player (`drm: true`, `drm:1`, `isDrm`, `drm:{…}`) não recusa o vídeo: ele é tentado como o navegador o toca, inclusive com AES-128 e a chave que o servidor entrega. Só o DRM de navegador declarado na playlist para a rota: `KEYFORMAT` Widevine (`urn:uuid:edef8ba9-79d6-4ace-a3c8-27dcd51d21ed`), FairPlay (`com.apple.streamingkeydelivery`, ou chave `skd://`) ou PlayReady (`com.microsoft.playready`). O getbrolls nunca extrai nem deriva chave de um CDM. Quando o script do player dá sinal da proteção anti-download (o "vídeo alternativo" entregue a quem baixa: uma chave genérica `antiDownload`, `alternativeVideo`/`alternateVideo`, `fakeVideo` ou `decoy` ligada na configuração do player; várias rendições no mesmo script não contam), o candidato entra com o aviso `EMBEDDED_PLAYER_DECOY_POSSIBLE`: compare a prévia com o vídeo da página antes de aprovar. Player que usa outro nome para essa chave não dá o aviso, e troca feita só no servidor, sem marca no script, não é detectável sem rede.

**Quando não acha.** Funil ofuscado ou cifrado (o player não está no HTML) fica fora desta rota. A recusa começa com "Fonte de URL não suportada" e o JSON de erro traz `suggested_route` ([CLI_CONTRACT](CLI_CONTRACT.md#erro-de-operação)): `kind`, `reason`, `next_command` e `alternatives`. Na página já lida, sem pedido a mais, o getbrolls procura um link `.m3u8`/`.mp4` HTTPS (o `next_command` vira `resolve --url <link> --referer <página> --project …`), um `<iframe>` (pelo `src` da tag; o `data-src` do carregamento preguiçoso não conta) de host que uma fonte do getbrolls já atende, pelos `url_hosts` do registro (YouTube, inclusive o host de embed `youtube-nocookie.com`, e Instagram viram `resolve --url` do vídeo; TikTok e fonte de plugin ganham dica), um `<iframe>` de player de outro site (só a dica neutra, porque o getbrolls não lê esse player pela página) e o elemento do player embutido. Sem nada disso, a dica é o caminho manual: abra a página no navegador, DevTools > Network, filtre por `m3u8` (ou `mp4`), dê play e passe a URL da requisição ao `resolve --url`. No DRM de navegador, a dica é o trailer ou um trecho oficial no YouTube/Instagram, ou o original com `resolve --file`. Licença e autoria ficam desconhecidas nas duas rotas: o `permit` humano continua obrigatório. O log registra só o host (`event=page_video`, `result=found|none|refused`, `reason`, `drm_flag`, `decoy`, `guessed`; `event=egress` para cada conexão do proxy).

Diagnóstico: `getbrolls providers` lista `direct_stream` e `embedded_player`.

## Provedor — arquivo local

Importe com resolve --file. Sem upload. Verifique direitos e aprove intervalo antes do corte. Hash detecta alteração da fonte.

Diagnóstico: `getbrolls providers`. Falha de credencial não ativa scraping ou outra conta.

## Bancos — busca, prévia e coleta

Bancos são rota opcional, acionada **somente quando o usuário pedir stock explicitamente**; o padrão editorial continua sendo a fonte literal do que a narração cita. Pexels/Pixabay usam suas próprias chaves no ambiente ou `.env` privado da skill. YouTube não depende delas. Execute `search --provider pexels|pixabay --query coffee --limit 2 --intent illustrative --project /projeto`.

`preview --candidate ID --start 0 --end 5 --project /projeto` atualiza a URL de mídia, obtém o original em `.getbrolls-sources/` e gera GIF/contact sheet. Preserva o ID remoto, fonte e autoria; não precisa aprovar um poster antes de ver o movimento. Aprovação fica pendente. Depois de review/decisão/condições, fetch usa a fonte revisada.

Também pode obter o original pela página oficial e usar resolve --file --source-url --creator. Nesse caso o ID local é novo. API indisponível não autoriza inventar candidato ou afirmar teste bem-sucedido.

## Plugins

> **Experimental:** `sdk_api` 1 pode mudar em versão minor; plugins declaram
> `requires_getbrolls`.

Além das fontes nativas, o getbrolls aceita plugins que trazem fontes, rotas de download, comandos (`getbrolls x`), presets de licença e exportadores. Há quatro tipos na árvore `plugins/` do repositório:

| Tipo | Pasta | Como chega |
|---|---|---|
| Ponte oficial para uma ferramenta externa | `plugins/bridges/` (hoje, `hyperframes`) | Vem no pacote; só roda se o hash da pasta for o que o core fixou |
| Plugin oficial feito para o getbrolls | `plugins/getbrolls/` (hoje nenhum) | Viria no pacote, como as pontes |
| Plugin da comunidade | `plugins/community/` | Escrito por terceiros, no repositório deles, listado por um marketplace |
| Exemplo do SDK | `plugins/examples/<id>/` | Instalado como qualquer plugin local |

Na máquina de quem usa, todo plugin instalado mora em `$GB_HOME/plugins/<id>/` (padrão `~/.getbrolls/plugins/`), com opt-in explícito. Instalar é sempre em dois passos:

```sh
getbrolls plugins --action install --source <pasta ou URL git do plugin>
getbrolls plugins --action install --source <pasta ou URL git do plugin> --yes --expect <sha256 da prévia>
```

O primeiro só mostra o manifesto, as permissões, a origem e o `sha256` do conteúdo. Depois de ler o código e as permissões, o segundo instala e habilita.

De um marketplace, a prévia traz também `expect`, o valor a confirmar, e `next`, o comando de confirmação pronto:

```sh
getbrolls plugins --action install --id <id>@<marketplace>
getbrolls plugins --action install --id <id>@<marketplace> --yes --expect <expect da prévia>
```

Plugin sem permissões: o `expect` é o próprio `sha256` do conteúdo. Plugin com permissões (listadas em `permissions_added`): o `expect` é outro valor, que amarra o conteúdo às permissões, e o `sha256` sozinho é recusado.

- `plugins --action list` mostra cada plugin com o estado (`disabled`, `enabled`, `suspended`, `incompatible`, `invalid`), o motivo e a origem gravada no install; as pontes oficiais vêm à parte, em `official`. Com `GB_PLUGINS` no ambiente, quem ficou de fora aparece `disabled` com o motivo "desligado por GB_PLUGINS".
- Um plugin local não tem a verificação de ninguém: o pin de hash só garante que o conteúdo é o que a pessoa aprovou. Uma pasta copiada à mão para `$GB_HOME/plugins/` fica `disabled` até `plugins --action enable --id <id>` (prévia, depois `--yes`). Conteúdo mudado depois do pin deixa o plugin `suspended`: a prévia do `enable` traz o `diff` e confirmar exige `--yes --expect <sha256>`.
- Um plugin local com o id de uma ponte ou de um plugin oficial (`hyperframes`, `davinci`, `asr`, `analysis_*`) é recusado.
- `environment --action list` mostra as pontes oficiais com versão, `sha256` do pin e estado, sem rodar código delas. Nenhuma ação de `plugins` mexe nelas; `GB_PLUGINS=off` ou o `plugins` do perfil as desligam.
- `update`, `remove`, `enable`/`disable`, `check`, `new` e os marketplaces (`marketplace-add`, `-list`, `-update`, `-remove`, `search`) estão explicados, um por um, no [MANUAL](MANUAL.md#plugins); a referência técnica (origem git, `--commit`, `--subdir`, formato do índice, `tier`) está no [SDK](SDK.md#instalar-e-atualizar).

Fonte de plugin aparece em `providers` com `plugin` (e `route`, quando o
arquivo vem por uma rota do plugin). Rota `stage="fetch"` só baixa no `fetch`:
para revisar antes, use `preview --candidate ID --start ... --end ...
--reference-only` (numa foto, `preview --candidate ID --reference-only`, sem
`--start/--end`), depois `approve`, `permit` e `fetch`. Comandos de plugin
rodam com `x --list` e `x <plugin> <comando> --project <projeto> [--arg
chave=valor]`; eles só leem o projeto.

`doctor` lista cada plugin em `plugins[]` com status e motivo, e o `summary`
ganha a linha `plugins` quando algum está `failed`, `suspended`, `invalid` ou
`incompatible`. `doctor --live` também testa as fontes de plugin: fonte
só-metadados sai `search_ok` com `refresh: "no_media_url (fonte só-metadados)"`,
fonte com rota sai `refresh: "route"`, e o texto de um `PluginError` (ex.:
"Configure PASTA_LOCAL_DIR…") aparece no `detail`.

Escrever ou revisar um plugin começa pelo caminho curto em
[PLUGIN_DEV_QUICKSTART.md](PLUGIN_DEV_QUICKSTART.md) e a referência completa fica
em [SDK.md](SDK.md) — manifesto, contrato de `Provider`/`Route`, `PluginApi`,
o que o core reescreve nos candidatos e o modelo de confiança (não é uma caixa
de areia). O exportador de exemplo está em
[`plugins/examples/exporter_example`](../plugins/examples/exporter_example/README.md)
(lista de cortes em CSV). Os outros exemplos funcionais estão em
[`plugins/examples/pasta_local`](../plugins/examples/pasta_local/README.md)
(acervo local, rota de prévia e comando) e
[`plugins/examples/banco_http`](../plugins/examples/banco_http/README.md)
(API autenticada, rota de `fetch`).

## Tipos de assets e formatos

| Tipo | Origem implementada | Prévia | Entrega final |
|---|---|---|---|
| `video` | Arquivo local; busca de vídeos nos provedores configurados | GIF ou poster/sheet; remoto pode ser só referência | MP4 do intervalo aprovado |
| `image` | PNG/JPG/JPEG/WebP/BMP/TIFF local; foto da NASA e do Commons (`search --media image`, `resolve --url`) | Imagem estática, sem `--start/--end` | Original estático copiado após aprovação |
| `news_screenshot` | Captura Playwright importada localmente com URL | Imagem estática | PNG/JPG original com procedência no ledger |
| `web_screenshot` | Captura de página importada localmente com URL | Imagem estática | Original estático com procedência |

Busca de imagens fora da NASA e do Commons, áudio isolado como asset final e SVG não estão implementados. Download social usa os transportes do ROUTER. Não anuncie a capacidade só porque existe um nome de tipo. GIF animado é a prévia de um vídeo; não substitui o arquivo final de edição.

### Formato editorial

`RULES.md` aceita `native`, `reels` (9:16) ou `horizontal` (16:9). O ledger registra dimensões nativas, destino e `fit`: matches, needs_layout_review ou unknown. Um vídeo horizontal pode ser referência para Reels, mas precisa de decisão de layout. A ferramenta não recorta rostos ou textos, não amplia baixa resolução nem converte todos os assets para quadrados.

Mudar formato nas regras atualiza o relatório e invalida aprovação anterior. Arquivos de cortes anteriores são preservados; nova revisão usa outra revisão do insert.

No storyboard, imagem/GIF mantém proporção. Captura móvel padrão é 390×844, não 9:16 exato; a composição do vídeo é uma decisão posterior. Fonte, fala, motivo, autor e data de captura acompanham o asset.

### Organização do projeto

Projeto de layout 1, criado por `init`:

```text
video-01/
├── project.json             # layout 1: id, cliente, receita, canvas, fps
├── RULES.md
├── BRIEF.md                 # plano do vídeo; com roteiro, os beats cNN vêm do sync
├── ROTEIRO.md               # opcional: cenas, diretivas e fala (roteiro --action new)
├── aroll/                   # apresentador, UGC e narração: cNN.mp4 ou cNN-<take>.mp4 (+ .transcript.json)
├── assets/                  # componentes do projeto (não é o assets/ da instalação)
│   └── marca/  lettering/  sfx/  musica/  imagem/  composicao/  outros/
├── broll/                   # vídeo ou imagem final (fetch grava aqui)
├── analysis/                # análise de mídia
├── output/playwright/       # screenshots e snapshots de trabalho
├── entrega/                 # uma pasta NN-<beat>-<alvo> por beat, gerada pelo deliver
├── exports/                 # export --to <exporter>: <exporter>/001/ (com getbrolls-plan.json), 002/… e LATEST; o core nunca apaga
└── brolls/
    ├── manifest.json        # tipo, formato, contexto e procedência
    ├── references.json      # referências explícitas e seus motivos
    ├── events.jsonl
    ├── roteiro-reviews.jsonl  # revisões humanas do roteiro (só acrescenta)
    ├── roteiro-state.json   # ids de cena já usados; nenhum volta
    ├── candidates/
    ├── previews/            # poster, contact sheet, GIF
    ├── credits.md
    └── review.html
```

`brolls/` é a pasta de estado do getbrolls no projeto: manifesto, eventos, logs e o estado do roteiro moram nela, inclusive quando o projeto não coleta b-roll nenhum. `aroll/` e `assets/` nascem com `init` (layout 1) ou com `roteiro --action new`; num projeto da 2.5 sem roteiro nenhuma pasta nova aparece, e `assets --action list|where` não cria nada. `exports/` nasce no primeiro `export` (o `--dry-run` não cria nada).

Num projeto de layout 0 (o projeto da 2.5, sem `project.json`), os clipes finais ficam em `brolls/clips/` e uma pasta `broll/` nunca é lida. `migrate --action apply` adota um projeto da 2.5 no layout 1 só acrescentando o `project.json`, sem mover os clipes. Nos dois layouts, `brolls/` guarda o manifesto, as prévias e os logs. As árvores dos dois layouts, o papel de cada log e o formato de cada arquivo estão em [SCHEMAS.md](SCHEMAS.md#layouts-de-projeto).

### Roteiro e componentes

Para quem quer o conteúdo pronto (hoje, reels 9:16), o `ROTEIRO.md` descreve o vídeo por cenas: `## Título`, um layout por cena (`[A-ROLL]` ou `[A-ROLL: take]`, `[BROLL: alvo]`, `[SPLIT: esquerda | direita]`, `[FULL: alvo]`, `[UGC: descrição]`), camadas (`[LETTERING: "texto" | estilo]`, `[SFX]`, `[MUSICA]`, `[COMP]`, `[<plugin>:<nome>]` de plugin habilitado) e a fala. Comentário HTML só vale como o id `<!-- cNN -->` que o sync põe no fim do título; ao duplicar uma cena, não copie esse comentário. Comentário do Obsidian (`%%`) depois do frontmatter, elemento HTML no corpo, caractere invisível ou de direção de texto e CR solto são erro: esconderiam texto da revisão. Só conta o `ROTEIRO.md` com `type: roteiro` no frontmatter; um roteiro que a pessoa escreveu por conta própria não muda o brief.

O fluxo: `roteiro --action new --genero reels --tema "..."` cria o esqueleto (e, sem `RULES.md` no projeto, um no formato do roteiro; sem `RULES.md`, o `check` usa o aspecto do roteiro); `init-brief` com o roteiro no projeto já nasce no formato dele e com `"beats": []`; com ele no projeto, a entrevista do brief pergunta só vídeo, fontes e direitos e grava `"beats": []`. `check` valida e mostra o plano de cena (componentes, onde cada camada entra na fala, duração); `review --by NOME --channel chat --statement "frase exata" --expect <sha256>` registra a revisão humana, ligada ao conteúdo: o `--expect` é o `review.sha256` que `check` e `plan` mostram, e o `review` recusa se o roteiro mudou depois da versão mostrada; `plan` mostra o sync sem gravar; `sync` grava os ids de cena e os beats `cNN`, `cNN-a` e `cNN-b` no `BRIEF.md`. Enquanto o `BRIEF.md` não reflete o roteiro (nunca houve sync, há cena sem id, ou as cenas pedem beats diferentes dos ativos), `status` aponta o degrau `roteiro-check` (roteiro sem revisão válida: o sync recusaria) e, revisado, o `roteiro-sync`; em dia, a coleta segue normal com `brief --beat cNN`, e um roteiro sem cena de b-roll só avisa que não pede b-roll.

Só mudar o alvo de um beat já aprovado pede `--confirm-target-change` (as aprovações voltam a pendente); mudar a fala é aviso. Ids de cena nunca são reaproveitados. Cena removida deixa o beat aposentado (`"retired": true`): ele continua no `BRIEF.md`, fica fora de `brief`, `status` e `deliver` (que o lista em `retired`), e candidatos e clipes ficam intactos. Antes de gravar, o sync copia `ROTEIRO.md` e `BRIEF.md` para `*.sync.bak`; `new --force` guarda o roteiro anterior em `ROTEIRO.md.bak`.

Componentes resolvem pelo nome, primeiro em `assets/<tipo>/` do projeto, depois (num projeto com `project.json` de cliente registrado) em `<pasta do cliente>/assets/<tipo>/`, e por fim na biblioteca pessoal `$GB_HOME/assets/<tipo>/` (padrão `~/.getbrolls/assets/<tipo>/`); `assets --action list|where` mostra onde cada um está. Música, SFX e marca registram a licença em `<nome>.licenca.json` (`origem`, `licenca`, `credito`) ao lado do arquivo. Quem monta o vídeo aponta para a pasta dos clipes finais — `broll/` num projeto de layout 1 (com `project.json`), `brolls/clips/` no layout 0 —, não para `entrega/`, que é renumerada quando a ordem muda. Projeto de layout 1 exige getbrolls 2.6 ou mais novo, e o Storyboard dele só mostra os clipes finais aberto com `serve`. Guia do agente, com o formato completo: [`references/roteiro.md`](../references/roteiro.md).

Roteiro revisado e sincronizado vira projeto de edição com `export --to <exporter> --project <projeto>`, por um exporter de plugin habilitado (o exemplo do SDK é o `exporter_example`). Cada export é uma pasta nova, `exports/<exporter>/001/`, `002/`…, com `LATEST` guardando o número da mais nova, e o core nunca apaga, sobrescreve nem mescla uma pasta de export: o que você edita lá dentro é seu. `--dry-run` mostra o que seria gravado. Clipe já congelado pelo `deliver` entra por hardlink (não edite no lugar); ainda gravável, por clone ou cópia, como A-ROLL e componentes.

A voz de cada cena: o A-ROLL gravado (`aroll/cNN.mp4` ou `aroll/cNN-<take>.mp4`) manda na duração da cena. A legenda palavra a palavra vem, nesta ordem, de `aroll/<mesmo nome>.transcript.json` ao lado do vídeo (palavras `[{"text", "start", "end"}]` em segundos), da transcrição de `analysis/media/<media_id>/transcript.json` da mesma mídia e, sem nenhuma das duas, de uma estimativa; problema numa fonte vira aviso, e o export nunca cai por causa dela.

`export --to hyperframes` (e `--to davinci`) é recusado com saída `2`: o export é só para exporters de plugin. O getbrolls coleta e entrega os clipes; quem monta e renderiza um projeto HyperFrames é o próprio HyperFrames, e a ponte oficial ([`plugins/bridges/hyperframes`](../plugins/bridges/hyperframes/README.md)) só faz a passagem entre os dois. `davinci`, `asr` e `analysis_*` são ids oficiais reservados, sem plugin nesta versão. Passo a passo e portões do export: [`references/roteiro.md`](../references/roteiro.md#export-do-roteiro-ao-projeto-de-edição).

A memória é por projeto. Para consultar referências de outro projeto, use `references --project /caminho/anterior` com autorização do usuário. Os exemplos orientam a próxima busca; nunca transferem aprovação/licença automaticamente.

### Clientes e receitas

Um cliente é uma pasta sua, registrada com `client --action add --slug cliente-exemplo --root <pasta>`: ela ganha `client.json`, `assets/<tipo>/` (a marca, os SFX e as trilhas que o cliente reusa em todo projeto), `recipes/` e `projetos/`. Num projeto criado com `init --client cliente-exemplo`, cada componente resolve primeiro no projeto, depois em `assets/` do cliente e por fim na biblioteca pessoal; A-ROLL é sempre do projeto.

Uma **receita** é o formato selado de um vídeo pronto: cenas, disposição na tela, estilo e componentes, numa versão imutável. O getbrolls encontra, lista, confere e usa as receitas; ele não sela receitas, e nesta versão nenhum comando cria uma versão nova.

1. **Onde mora.** Cada versão fica em `<pasta do cliente>/recipes/<slug>/<N>/`, com a ref `cat:getbrolls/recipe/cliente-exemplo.<slug>@<N>`, e é somente leitura. Nunca entram `.licenca.json`, aprovações, A-ROLL, `brolls/` nem clipes. Editar ou acrescentar um arquivo à mão deixa a versão não íntegra. O formato por dentro está em [SCHEMAS.md](SCHEMAS.md).
2. **Conferir.** `recipe --action list` lista as versões; `recipe --action show --ref cliente-exemplo.<slug>@1` confere cada arquivo pelo sha256 e responde `intact` com os `problems` (sem `@N`, a última versão). Os dois só leem.
3. **Criar o projeto.** `init --recipe <slug>@1 --client cliente-exemplo --tema "Tema do vídeo" --project <pasta nova>` só roda com a receita íntegra: grava `project.json` (cliente, ref, quadro e fps da receita, ou os de `--canvas`/`--fps`), um `ROTEIRO.md` em rascunho com uma cena por cena da receita e os componentes. O que a pasta do cliente já tem (mesmo nome, mesmo sha256) fica lá; o resto é copiado para `assets/<tipo>/` **sem licença**, com o aviso `LICENCE_NOT_TRANSFERRED` para marca, sfx, música e imagem. Nenhum manifesto, candidato, clipe ou aprovação nasce da receita.
4. **Lock.** O `recipe.lock.json` na raiz do projeto guarda a ref, o sha256 do `getbrolls-recipe.json` e, por item, o nível (`client` ou `project`), o caminho e o sha256. `status` e `export` avisam com `RECIPE_LOCK_DRIFT` quando o item achado hoje tem outro sha256, sumiu ou o lock não bate com o `project.json`. Tamanho e mtime de cada item são só cache: iguais aos do arquivo, o `status` não recalcula o sha256.

Formatos: [`schemas/recipe.schema.json`](../schemas/recipe.schema.json), [`schemas/components.schema.json`](../schemas/components.schema.json) e [`schemas/recipe_lock.schema.json`](../schemas/recipe_lock.schema.json).

## Captura de notícias e páginas pelo navegador

Workflow opcional do agente com [Playwright CLI oficial](https://github.com/microsoft/playwright-cli). Requer Node.js/npm/npx e navegador disponível. A skill não inclui navegador nem cookies. O plano usa listas de argumentos, não eval de conteúdo do usuário.

### Preparar

```sh
getbrolls rules --project ./video-01
getbrolls references --project ./video-01
getbrolls browser-plan --url https://www.nasa.gov/news/recently-published/ --project ./video-01
```

Windows PowerShell:

```powershell
getbrolls rules --project .\video-01
getbrolls references --project .\video-01
getbrolls browser-plan --url https://www.nasa.gov/news/recently-published/ --project .\video-01
```

Leia primeiro as regras editoriais e referências aprovadas/rejeitadas. Priorize `preferred_domains` nas pesquisas do navegador e não use `blocked_domains`. Exemplos de queries: assunto + entidade + site preferido. Confira a URL real encontrada; não invente resultados.

No clone ou plugin, defina `GB_SKILL_DIR` com a pasta instalada. Com uv ou pipx, use o [executável do runtime](#navegador--instagram). Os exemplos abaixo usam a CLI local preparada conforme a seção [Instalação](#instalação). `browser-plan` também pode emitir a forma equivalente via `npx`, que obtém a CLI do npm quando necessário.

Os blocos desta seção mostram a forma macOS. No Windows PowerShell, troque `bash "$GB_SKILL_DIR/scripts/playwright.sh"` por `& "$env:GB_SKILL_DIR\scripts\playwright.ps1"`; os argumentos seguintes são os mesmos. Use caminhos do seu sistema para o projeto.

O plano devolve comandos `open`, `resize`, `snapshot` e `screenshot`, caminho único e tipo habilitado para a captura. Execute em ordem e inspecione o snapshot antes de interações. Exemplo operacional:

```sh
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls open https://www.nasa.gov/news/recently-published/ --headed
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls resize 390 844
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls snapshot
# Depois de selecionar a notícia por uma referência do snapshot atual:
# ... click REF_REAL
# ... snapshot
# Use o caminho de captura fornecido por browser-plan:
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls screenshot --filename=./video-01/output/playwright/news.png
```

Windows PowerShell:

```powershell
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls open https://www.nasa.gov/news/recently-published/ --headed
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls resize 390 844
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls snapshot
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls screenshot --filename="$env:GB_PROJECT\output\playwright\news.png"
```

`resize` muda a área visível para layout móvel. Não é emulação completa de dispositivo/touch/user-agent. Para horizontal, configure viewport desktop no RULES. Full-page é configurável, mas prints longos não cabem automaticamente num insert 9:16: selecione trecho legível, mantendo a origem. Não distorça a página para preencher o frame.

### Inspeção e importação

- Confira manchete, autor, data da notícia, URL final e carregamento de imagens. Registre data de captura separada da publicação.
- Se conteúdo estiver atrás de login/paywall, registre indisponibilidade; não tente contornar. O agente só usa acessos autorizados pelo usuário.
- Tire novo snapshot após navegar ou alterar significativamente a página. Nunca reutilize referências obsoletas.
- Confira o screenshot visualmente antes de importar. Não transforme banner de erro/cookies em asset aprovado.

```sh
getbrolls resolve --file ./video-01/output/playwright/news.png --asset-type news_screenshot --source-url URL_REAL --title "Manchete real" --creator "Autor informado" --captured-at "2026-09-15T12:00:00-03:00" --shot news-01 --project ./video-01
getbrolls preview --candidate ID --narration "Fala do roteiro" --reason "Notícia comprova o evento citado" --project ./video-01
getbrolls review --project ./video-01
```

No Windows, use caminhos PowerShell, por exemplo `getbrolls resolve --file "$env:GB_PROJECT\output\playwright\news.png" ... --project "$env:GB_PROJECT"`.

Substitua os metadados de exemplo pelos dados reais. Imagem estática não exige `--start/--end`. Se apenas `web_screenshot` estiver habilitado, use esse tipo. Revisão, decisão de direitos, fetch e referência seguem o fluxo normal.

Não execute `close-all` nem feche abas de outros projetos. Encerre somente a sessão criada para a captura quando terminar. Se o ambiente do agente exigir outro transporte de navegador, mantenha a mesma sequência e metadados usando suas ferramentas autorizadas.

## Instagram — navegador/Playwright, dois streams e MP4

O fluxo Instagram usa o módulo `scripts/getbrolls/instagram_pairs.py` (no pacote instalado: `-P -m getbrolls.instagram_pairs`, com os mesmos argumentos, rodado pelo Python do pacote, o de `install.cli.argv[0]` no `doctor`; veja [Instalar como pacote](#instalar-como-pacote)). A captura acontece na sessão do navegador autorizada pelo usuário; o módulo consome os pares de vídeo e áudio capturados. Consulte também [recuperação e auditoria](#instagram--recuperação-e-auditoria).

### 1. Abrir o Reel e capturar as fontes

Use a URL real do Reel na sessão autorizada. **Se há Chrome logado indicado pelo usuário, reutilize esse Chrome pelo plugin do agente**, dentro do que as ferramentas e as políticas do host permitem. Não abra outra sessão sem necessidade. Com a extensão oficial Playwright disponível, a alternativa executável é:

Com uv ou pipx, use o [executável do runtime](#navegador--instagram). Os exemplos abaixo usam o clone no macOS. No Windows PowerShell, substitua o início `bash "$GB_SKILL_DIR/scripts/playwright.sh"` por `& "$env:GB_SKILL_DIR\scripts\playwright.ps1"`, mantendo os argumentos.

```sh
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls-instagram attach --extension=chrome
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls-instagram tab-list
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls-instagram tab-select INDICE_OBSERVADO
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls-instagram goto "$REEL_URL"
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls-instagram snapshot
```

Windows PowerShell:

```powershell
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls-instagram attach --extension=chrome
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls-instagram tab-list
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls-instagram tab-select INDICE_OBSERVADO
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls-instagram goto "$env:REEL_URL"
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls-instagram snapshot
```

`INDICE_OBSERVADO` vem de `tab-list`. A extensão Playwright não é a extensão do plugin Codex; quando só esta estiver conectada, controle o Chrome por ela. Sem sessão existente, as ferramentas e a política do host decidem: só se o host permitir, `open "$REEL_URL" --headed` cria uma sessão própria, e o login necessário é feito pela própria pessoa nessa sessão; o agente nunca pede a senha. Sem permissão do host, explique e aceite o MP4 que a pessoa fornecer.

#### Captura pela rede da página

1. Confira no snapshot a URL/código do Reel, perfil e legenda. Inspecione apenas esse post.
2. Registre as respostas antes de reproduzir/recarregar o Reel. No plugin com CDP: obtenha a capacidade `cdp`, leia sua documentação, envie `Network.enable`, guarde o cursor de `readEvents` e observe `Network.responseReceived` após a reprodução. No Playwright CLI instalado, os comandos são `requests` e `response-body` (não `network`).
3. Examine as respostas da página e do manifesto DASH que contêm o **mesmo código/ID do Reel**. Use a resposta/documento observado; não invente endpoints. Se o manifesto estiver em JSON, decodifique o campo de manifesto e depois seu XML. Identifique `AdaptationSet` de vídeo/áudio por `mimeType`/`contentType`, selecione suas `Representation` e `BaseURL`, preservando os parâmetros assinados. Prefira vídeo até 1080p quando disponível.
4. Se só houver requests de segmentos, relacione as representações ao mesmo Reel. No ensaio real, o parâmetro `efg` em base64 JSON identificou o mesmo `xpv_asset_id`, duração e `vencode_tag` de vídeo/áudio; isso distinguiu o Reel ativo de recomendações pré-carregadas. Compare também duração/dimensões do player e inspecione o conteúdo baixado.
5. Os URLs observados nesse formato tinham `bytestart`/`byteend`, seletores explícitos de faixa. Para obter o arquivo completo, e somente se o método for permitido pelo host e pelo serviço, remova **somente esses dois parâmetros de faixa**, preservando todos os demais parâmetros e assinatura exatamente como capturados. Não remova `oh`, `oe` ou parâmetros desconhecidos. Valide duração e decodificação completa; um fragmento/HTTP 206 não comprova download integral. Se a CDN rejeitar a URL completa, recapture a representação pelo manifesto só se a expiração da URL estiver confirmada (por exemplo, o `oe` da assinatura já venceu) e pela mesma rota autorizada; sem confirmação, pare e diagnostique. Não altere assinatura nem credenciais.
6. Grave somente as duas URLs selecionadas em configs privados. Nunca exporte cookies, headers de autenticação ou todo o perfil para o pacote.

Exemplo de inspeção CLI, com saída sensível retida no projeto:

```sh
umask 077
mkdir -p "$GB_PROJECT/work/instagram-configs"
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls-instagram requests > "$GB_PROJECT/work/instagram-configs/requests.private.txt"
# O agente inspeciona o arquivo local e escolhe o índice da resposta do Reel.
bash "$GB_SKILL_DIR/scripts/playwright.sh" -s=getbrolls-instagram --raw response-body INDICE_OBSERVADO > "$GB_PROJECT/work/instagram-configs/reel-response.private.txt"
```

No Windows, o 0600/0700 do POSIX não tem equivalente: a permissão da pasta é a ACL. O Windows PowerShell cria a pasta dentro do projeto e restringe sua ACL ao dono (quem cria a pasta; numa sessão elevada, com a política de posse do Windows, o grupo Administradores), a SYSTEM e a Administradores, sem herança, antes de gravar as respostas (o getbrolls faz um passo a mais: depois da concessão, grava a DACL inteira com `icacls <pasta-pai> /restore`, o que tira também a entrada explícita da conta que criou o arquivo. O trecho abaixo é a forma curta e deixa essa entrada. A ACL exata dos arquivos e pastas privados que o getbrolls cria sozinho está em [Arquivos e pastas privados](SECURITY.md#arquivos-e-pastas-privados)):

```powershell
$ConfigDir = Join-Path $env:GB_PROJECT 'work\instagram-configs'
New-Item -ItemType Directory -Force -Path $ConfigDir | Out-Null
& "$env:SystemRoot\System32\icacls.exe" $ConfigDir /grant:r '*S-1-3-4:(OI)(CI)F' '*S-1-5-18:(OI)(CI)F' '*S-1-5-32-544:(OI)(CI)F' /inheritance:r | Out-Null
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls-instagram requests |
  Set-Content -Encoding UTF8 (Join-Path $ConfigDir 'requests.private.txt')
& "$env:GB_SKILL_DIR\scripts\playwright.ps1" -s=getbrolls-instagram --raw response-body INDICE_OBSERVADO |
  Set-Content -Encoding UTF8 (Join-Path $ConfigDir 'reel-response.private.txt')
```

`response-body` salva corpos binários em arquivo e informa o caminho. Em resposta textual, o agente analisa JSON/XML observado e escreve os configs a seguir; não há parser de captura automática embutido. Se a ferramenta não oferece respostas/manifesto, ou o host proíbe reproduzir as URLs, diga isso, aceite o MP4 que a pessoa fornecer (`resolve --file`) ou outra fonte permitida, sem substituir a origem por stock e sem ler o perfil, cookies ou tráfego por outro caminho.

Escolha as duas representações **do mesmo Reel** pelo manifesto/identificador e conteúdo, não simplesmente os dois primeiros MP4 da página. Recomendações e pré-carregamento podem pertencer a outros vídeos. URL `blob:` é referência interna do player e não serve ao curl; use a URL HTTPS real de CDN que a página requisitou. Preserve query assinada necessária à requisição.

Salve os configs em `<projeto>/work/instagram-configs`, com permissão privada; capture URL de vídeo e URL de áudio separadamente. Este exemplo descreve o formato, não contém URLs utilizáveis:

```text
# 01_REEL_video.conf
url = "URL_HTTPS_REAL_DO_STREAM_DE_VIDEO"
# 01_REEL_audio.conf
url = "URL_HTTPS_REAL_DO_STREAM_DE_AUDIO"
```

São **dois arquivos**, com o mesmo prefixo e sufixos `_video.conf` / `_audio.conf`. O coletor lê `url` e opcionalmente `output`; aceita somente HTTPS público, sem credenciais, host local ou IP privado, resolve todos os endereços do host e fixa o curl num IP público validado. Redirecionamentos são recusados. `output` fica confinado à raiz configurada e outputs batch ficam confinados ao diretório pedido; arquivos existentes não são sobrescritos. Ele não repassa headers arbitrários ao curl. Se a fonte exigir headers/cookies além da URL, não invente suporte: registre a necessidade e use a ferramenta de navegador autorizada para obter as partes dentro do projeto, registrando `output` no config para reaproveitá-las. Não exponha cookies ou URLs assinadas nos relatórios e no Storyboard.

### 2. Baixar os dois canais, juntar e verificar

```sh
python3 "$GB_SKILL_DIR/scripts/getbrolls/instagram_pairs.py"   --video-config "$GB_PROJECT/work/instagram-configs/01_REEL_video.conf"   --audio-config "$GB_PROJECT/work/instagram-configs/01_REEL_audio.conf"   --output "$GB_PROJECT/sources/instagram/01_REEL.mp4"   --parts-dir "$GB_PROJECT/work/instagram-parts"   --config-output-root "$GB_PROJECT"   --summary-json "$GB_PROJECT/work/instagram-summary.json"
```

Windows PowerShell:

```powershell
python "$env:GB_SKILL_DIR\scripts\getbrolls\instagram_pairs.py" `
  --video-config "$env:GB_PROJECT\work\instagram-configs\01_REEL_video.conf" `
  --audio-config "$env:GB_PROJECT\work\instagram-configs\01_REEL_audio.conf" `
  --output "$env:GB_PROJECT\sources\instagram\01_REEL.mp4" `
  --parts-dir "$env:GB_PROJECT\work\instagram-parts" `
  --config-output-root "$env:GB_PROJECT" `
  --summary-json "$env:GB_PROJECT\work\instagram-summary.json"
```

O script baixa com curl, mapeia vídeo do primeiro input e áudio do segundo, normaliza H.264/yuv420p + AAC e verifica streams via ffprobe. Se a URL expirou, recapture no navegador. Um erro de acesso não significa que a plataforma é somente referência.

### 3. Batch e áudio duplicado

```sh
python3 "$GB_SKILL_DIR/scripts/getbrolls/instagram_pairs.py"   --config-dir "$GB_PROJECT/work/instagram-configs"   --output-dir "$GB_PROJECT/sources/instagram"   --parts-dir "$GB_PROJECT/work/instagram-parts"   --config-output-root "$GB_PROJECT"   --layout flat --fail-on-duplicate-audio   --summary-json "$GB_PROJECT/work/instagram-summary.json"
```

Windows PowerShell:

```powershell
python "$env:GB_SKILL_DIR\scripts\getbrolls\instagram_pairs.py" `
  --config-dir "$env:GB_PROJECT\work\instagram-configs" `
  --output-dir "$env:GB_PROJECT\sources\instagram" `
  --parts-dir "$env:GB_PROJECT\work\instagram-parts" `
  --config-output-root "$env:GB_PROJECT" `
  --layout flat --fail-on-duplicate-audio `
  --summary-json "$env:GB_PROJECT\work\instagram-summary.json"
```

Em batch, mantenha o gate de hash de áudio. Dois Reels podem ter áudio igual legitimamente; uma colisão exige conferir o par correto, não ignorar a detecção automaticamente. `--force-download` obtém novamente; `--no-prefer-config-output` evita somente o arquivo apontado no config; ainda pode reutilizar `parts-dir`. Para descartar uma parte suspeita, use `--force-download` após recapturar os URLs ou um novo diretório de partes. Preserve arquivos anteriores antes de substituir.

### Lotes e ritmo

Cem Reels de uma vez, sem pausa, são o jeito mais rápido de perder a conta. A CLI não dorme: ela diz **quanto** esperar. Para limite de ritmo ou limite temporário, o agente espera o que ela disser; com login, desafio, recusa ou causa desconhecida, ele para e diagnostica, porque esperar não autoriza nada. O estado fica em `<projeto>/work/queue.json` (privado, gravação atômica, permissão 0600) e nunca contém URL assinada — só a URL pública normalizada de cada post.

```sh
getbrolls queue --action add --provider instagram --project "$GB_PROJECT" "$REEL_URL_1" "$REEL_URL_2" --url "$REEL_URL_3"
getbrolls queue --action next --project "$GB_PROJECT"
# {"item": {...}} → capture os pares desse Reel e rode instagram_pairs.py
# {"item": null, "wait_seconds": 83, "resume_at": "..."} → ritmo ou limite temporário: aguarde 83 s e chame next de novo
#   (reason cooldown = limite temporário, 429: aguarde e volte ao mesmo escopo; se o bloqueio voltar, pare)
# next que sai com 1 e "Fila de `instagram` parada em ..." → recusa de acesso: pare e diagnostique com a pessoa
getbrolls queue --action mark --id instagram:CODIGO --done --project "$GB_PROJECT"
getbrolls queue --action mark --id instagram:CODIGO --failed --reason "curl 22 HTTP 429" --project "$GB_PROJECT"
getbrolls queue --action status --project "$GB_PROJECT"
```

Windows PowerShell usa os mesmos argumentos com `$env:GB_PROJECT`.

- `add` aceita `--provider instagram|tiktok|youtube`, URLs posicionais e `--url` repetido; a URL é normalizada pelo mesmo resolvedor de `resolve` e repetidas são ignoradas. Cada item nasce `pending`.
- `next` devolve um item quando o ritmo permite ou quando já existe um item `active` aguardando `mark` — nesse segundo caso ele repete o mesmo item, sem reiniciar o relógio (`reason: "active"`). Ao devolver um item novo, marca-o `active`. Quando não há nada para devolver, responde `wait_seconds`, `resume_at` e `reason` com saída 0 e `item: null`; `reason` pode ser `pace`, `max_per_hour`, `max_per_day` (aguarde), `cooldown` (limite temporário da fonte, 429: aguarde e volte ao mesmo escopo; se o bloqueio voltar, pare) ou `empty` (fila sem pendentes, nada a esperar). Um provedor **parado** por recusa de acesso não espera: com pendentes só dele, `next` sai com 1, `INVALID_DATA` e "Fila de `<provedor>` parada em `<instante>`", sem `resume_at`, e não entrega nenhum item dele; os outros provedores seguem. `--provider` limita a fila a uma fonte.
- `mark --id ID --done|--failed|--skipped [--reason "..."]` fecha o item e lê o `--reason` em um de três tipos (uma recusa vence uma palavra de limite no mesmo texto):
  - **limite de ritmo** (`429`, `rate limit`, `too many requests`, `limite de requisições`): abre **cooldown** de 30 min, dobrando a cada disparo consecutivo (1 h, 2 h, 4 h — teto 4 h); um `--done` zera a contagem. O cooldown é ritmo, não liberação: espere o que a CLI indicar e volte ao mesmo escopo.
  - **recusa de acesso** (`login`, `challenge`, `captcha`, `checkpoint`, `401`, `403`, `unauthorized`, `forbidden`, `access denied`, `acesso negado`, `sessão de acesso`, `bloqueou o IP`, `IP bloqueado`): **para** a fila do provedor, sem cooldown e sem `resume_at` (`providers.<provedor>.stopped` em `work/queue.json`). Esperar não autoriza nada: pare e diagnostique com a pessoa.
  - qualquer outro texto: só o item falha.

  Uma URL expirada que o coletor confirmou (`stopped_by` `recapture`, abaixo) não para a fila: recapture só pela mesma rota autorizada.
- `resume --provider PROVEDOR --by NOME --phrase "FRASE EXATA" --expect AT` limpa a parada. Quem roda é a pessoa, depois de confirmar no chat que o acesso voltou, com a frase dela, literal; `AT` é o `stopped.at` do `status`. Sem os três, ou com um `AT` que não é o da parada gravada agora, recusa sem mudar nada. Só a chave `stopped` sai (cooldown, contagens e itens ficam); quem limpou e com que frase fica em `providers.<provedor>.last_resume`. O agente nunca a roda por conta própria nem inventa a frase, e editar o `queue.json` para furar a parada também é proibido. Detalhes em [CLI_CONTRACT.md](CLI_CONTRACT.md#fila-queue).
- `status` lista contagens (`pending`, `active`, `done`, `failed`, `skipped`), o cooldown, a parada (`providers.<provedor>.stopped`) e o próximo horário permitido por provedor. O `status` do projeto também mostra uma linha da fila e a chave `queue`, sem gravar nada.

Padrões por provedor — quando nenhuma variável nem regra é definida, o intervalo entre itens é sorteado no intervalo abaixo e contado a partir do item devolvido; os tetos contam itens `done`/`failed` na última hora e nas últimas 24 h:

| Variável | Instagram (padrão) | TikTok / YouTube (padrão) |
|---|---|---|
| `GB_PACE_MIN_S` / `GB_PACE_MAX_S` | 45 / 120 s | 15 / 40 s |
| `GB_MAX_PER_HOUR` | 20 | 20 |
| `GB_MAX_PER_DAY` | 60 | 60 |

`GB_PACE_MIN_S`, `GB_PACE_MAX_S`, `GB_MAX_PER_HOUR` e `GB_MAX_PER_DAY` são **globais**: uma vez definidas, o mesmo valor vale para todos os provedores, substituindo os padrões acima por igual. Para diferenciar o ritmo por provedor, use o bloco opcional `pacing` em RULES.md, `"pacing": {"instagram": {"min_s": 60, "max_s": 180, "max_per_hour": 15, "max_per_day": 40}, "tiktok": {...}}`; a variável de ambiente, quando definida, vence a regra do projeto.

`queue --action next` precisa ler o `RULES.md` do projeto (o bloco `pacing` está nele): se o arquivo estiver inválido ou ilegível, o comando sai com `1` e `error_code` `INVALID_DATA` e não entrega item, porque o ritmo não pode virar o padrão mais rápido em silêncio. Conserte o `RULES.md` (ou rode `init-rules --force` para gerar um limpo) e repita. Sem `RULES.md`, vale o ritmo padrão. Os outros comandos da fila (`add`, `mark`, `resume`, `status`) seguem, com o aviso `RULES_UNAVAILABLE`.

No coletor, rode o lote com `--pace 20-60 --max-per-run 25 --continue-on-error --project "$GB_PROJECT"`: pausa aleatória entre pares (nunca antes do primeiro; `--pace 0` desliga), no máximo 25 pares por execução (o restante sai como `skipped`, motivo `max-per-run`) e falha por stem registrada sem interromper os demais. O summary JSON é reescrito após cada stem com `status` `done|failed|skipped` e o processo sai com 1 quando houver falha. O curl faz até 2 retentativas com 5 s de espera. A resposta da CDN decide o resto: um **429** encerra o lote na hora (o restante sai `skipped` com motivo `cooldown`) e registra o cooldown na fila (com `--project` e um `work/queue.json` no projeto); um **403 com o `oe` da URL assinada vencido há mais de 300 s** é URL expirada (com `--continue-on-error` o lote para ali, o restante `skipped` com motivo `recapture`): recapture pela mesma rota autorizada; **qualquer outro 403, ou um 401**, é recusa: o lote termina como erro fatal (restante `skipped` com motivo `aborted`, saída 1) e a fila grava a parada do provedor, sem cooldown. Com a fila parada, o coletor com `--project` sai com 1 antes de qualquer pedido. **Use sempre `--project "$GB_PROJECT"` no coletor**, não `--config-output-root`: sem ele não há fila para ler, a parada nunca é gravada e o lote sai fora dela. Ao ver qualquer um dos três, pare e não insista; detalhes na tabela do coletor em [CLI_CONTRACT.md](CLI_CONTRACT.md#fila-queue).

Para as rotas yt-dlp, o comando base já inclui `--sleep-requests 1 --sleep-interval 3 --max-sleep-interval 8`; `GB_YTDLP_SLEEP=req,min,max` ajusta. Nas APIs de bancos, um HTTP 429 com `Retry-After` de até 60 s é respeitado uma vez; acima disso o erro informa a espera pedida.

### 4. Entrar no fluxo comum de B-roll

```sh
getbrolls resolve --file "$GB_PROJECT/sources/instagram/01_REEL.mp4" --source-url "$REEL_URL" --creator "$CREATOR" --shot instagram-01 --project "$GB_PROJECT"
getbrolls preview --candidate "$LOCAL_ID" --start 0 --end 5 --reason "Trecho do Reel selecionado para revisão" --project "$GB_PROJECT"
getbrolls review --project "$GB_PROJECT"
```

Windows PowerShell usa os mesmos argumentos com `$env:GB_PROJECT`, `$env:REEL_URL` e `$env:CREATOR`.

Use o ID local retornado e um intervalo que caiba no vídeo. Confira visualmente sincronização, identidade e conteúdo; áudio presente não comprova que é o áudio correto. O candidato fica pendente; não se autoaprove. Aprovação vem sempre de uma pessoa: pelo Storyboard (`import-review`) ou por fala explícita no chat (`approve --by NOME --channel chat --statement "frase"`, com `--statement` obrigatório no canal chat). Nunca inferir de silêncio. O download das partes para inspecionar a mídia é preparação, distinta do corte final aprovado.

### Teste de instalação

`python3 scripts/getbrolls/instagram_pairs.py --help` no macOS ou `python scripts/getbrolls/instagram_pairs.py --help` no Windows precisa funcionar a partir da pasta da skill. A suíte testa pares locais distintos, junção real, confinamento de caminhos, pinagem DNS pública e detecção de áudio duplicado. Teste local não prova captura/login/CDN ao vivo; [Qualidade e evidências](QUALITY.md) identifica separadamente essa evidência.

### Evidência ao vivo (15/09/2026, 2.4.0)

Em 15/09/2026, a sessão Chrome indicada pelo usuário abriu o Reel `DcMXl1IPNtB`. Vídeo e áudio compartilhavam o asset `1474399414721222`; o coletor desta pasta baixou ambos por curl, mesclou e verificou MP4 de 50,226009 s, 1076×1912, H.264/yuv420p e AAC. Decodificação integral FFmpeg passou, quadro visual foi inspecionado e a CLI gerou prévia de 5 s com decisão pendente. URLs assinadas/configs ficaram somente em temporário privado, fora da skill.

## Instagram — recuperação e auditoria

Baixar e organizar Reels no fluxo getbrolls: capturar URLs diretas de CDN como pares `*_video.conf` + `*_audio.conf`, baixar as partes separadas, mesclar com `ffmpeg` e validar que o MP4 final tem vídeo e áudio corretos.

### Quando usar

Usar quando:

- `yt-dlp` falhar no Instagram com `empty media response` mesmo com cookies.
- Existirem curl configs gerados por navegador/devtools para Reels.
- Houver suspeita de áudio duplicado/trocado em MP4 local.
- For necessário redownload organizado de Reels antes de transcrever ou reaproveitar o material.

### Referência operacional

O processo completo está documentado em:

[Processo de captura e download](#instagram--navegadorplaywright-dois-streams-e-mp4)

Consulte a referência antes de mudar o módulo. Os arquivos privados ficam na pasta de trabalho do projeto:

`<projeto>/work`

Não copiar signed CDN URLs para a skill. Elas expiram, podem carregar sessão/assinatura e pertencem ao material de trabalho, não ao runtime da skill.

### Script principal

Usar:

`$GB_SKILL_DIR/scripts/getbrolls/instagram_pairs.py`

Dependências:

- Python 3.11 a 3.14 (`python3` no macOS; `python` no Windows)
- `curl`
- `ffmpeg`
- `ffprobe`

O script nunca imprime a URL assinada; ele só mostra o arquivo `.conf` de origem e o destino.

### Fluxo single reel

Para um par de configs:

```bash
python3 "$GB_SKILL_DIR/scripts/getbrolls/instagram_pairs.py" \
  --video-config /path/to/01_CODE_video.conf \
  --audio-config /path/to/01_CODE_audio.conf \
  --output /path/to/output/01_CODE.mp4 \
  --parts-dir /path/to/work/instagram_parts \
  --config-output-root /path/to/root_that_resolves_conf_output_lines \
  --summary-json /path/to/output/01_CODE.summary.json
```

### Fluxo batch

Para uma pasta de configs:

```bash
python3 "$GB_SKILL_DIR/scripts/getbrolls/instagram_pairs.py" \
  --config-dir /path/to/curl_configs \
  --output-dir /path/to/outputs \
  --parts-dir /path/to/work/instagram_parts \
  --config-output-root /path/to/root_that_resolves_conf_output_lines \
  --layout auto \
  --fail-on-duplicate-audio \
  --summary-json /path/to/outputs/instagram-download-summary.json
```

Layouts:

- `auto`: mantém subpasta de username para stems no formato `<username>_<rank>_<code>` e usa output plano para stems `<rank>_<code>`.
- `student`: força output `<output-dir>/<username>/<rank>_<code>.mp4`.
- `flat`: escreve sempre `<output-dir>/<stem>.mp4`.

### Reuso dos outputs dos configs

O config pode gravar `output = "work/..."`. Por padrão, o módulo tenta reaproveitar esse arquivo se ele já existir, resolvendo o caminho via `--config-output-root`. Se não existir, baixa pela URL assinada do `.conf`.

Usar `--force-download` quando for obrigatório redownloadar a partir da URL assinada.

Usar `--no-prefer-config-output` (para invalidar também partes já salvas, use `--force-download` ou nova parts-dir) quando o arquivo apontado por `output =` for suspeito e não deve ser reaproveitado.

### Gate anti-áudio-duplicado

Sempre use `--fail-on-duplicate-audio` em batch. Esse gate extrai o AAC dos outputs e falha se dois MP4 finais tiverem o mesmo SHA-256 de áudio, evitando que vídeos diferentes recebam por engano o mesmo stream.

Para auditoria manual:

```bash
for f in /path/to/videos/*.mp4; do
  tmp="$(mktemp -d /tmp/getbrolls-audiohash-XXXXXX)"
  ffmpeg -nostdin -v error -i "$f" -map 0:a:0 -c copy "$tmp/audio.aac"
  shasum -a 256 "$tmp/audio.aac"
  rm -rf "$tmp"
done
```

### Organização recomendada no projeto

Guardar a mídia final em uma pasta de fonte, nunca sobrescrever sem backup:

```text
<projeto>/sources/instagram/<perfil>/<rank>_<code>.mp4
<projeto>/sources/instagram/<perfil>/<rank>_<code>.summary.json
<projeto>/work/instagram_parts/<stem>_video.mp4
<projeto>/work/instagram_parts/<stem>_audio.mp4
```

Quando a mídia substituir uma versão bugada, primeiro criar backup com timestamp ao lado do arquivo:

```text
<arquivo>.backup-audio-bug-YYYYMMDD-HHMMSS.mp4
```

### Depois do download

Executar nesta ordem:

1. `ffprobe`/summary JSON: confirmar stream de vídeo e áudio.
2. Gate de hash: confirmar que áudios que deveriam ser distintos não duplicaram.
3. Transcrição, se o projeto usar uma.
4. Curadoria/tagging: recriar derivados a partir do transcript correto.
5. Registro: guarde o summary e os comandos junto do projeto.

### Segurança

Não ler nem imprimir cookies, `.env`, browser credential stores ou tokens. Usar signed CDN URLs já capturadas em `.conf` como fonte operacional temporária. A solicitação de coleta autoriza a captura das URLs desse post, nessa sessão. Vale só isso: as ferramentas e as políticas do host vêm primeiro, e o pedido não concede ferramenta que o host não tem nem método que o serviço proíbe. Se o host não expõe respostas de rede ou proíbe reproduzir as URLs, diga isso e aceite mídia fornecida pela pessoa ou outra fonte permitida; nunca leia o perfil, os cookies ou o tráfego por outro caminho. Peça acesso somente se faltar sessão/autorização necessária. A captura é temporária e operada pelo agente, conforme a seção [Instagram pelo navegador](#instagram--navegadorplaywright-dois-streams-e-mp4).

## Storyboard

Entregável de revisão independente da landing page. `getbrolls review` gera `brolls/review.html` com CSS e JavaScript próprios incorporados; a tipografia usa fontes do sistema; imagens/GIF ficam em `previews/`.

1. Resolva o original autorizado e use um `--shot` distinto por insert.
2. Execute `preview` com intervalo, `--narration` (fala exata, quando fornecida; omita se ausente) e `--reason` (motivo da fonte).
3. O topo mostra o insert em sua proporção; à direita, a fala e a fonte com os quadros do trecho; embaixo, a barra de decisão. Com o quadro da pessoa (veja [A cena montada](#a-cena-montada)), o topo e a galeria mostram a cena: o B-roll em cima e a pessoa embaixo. A galeria começa estática. O GIF anima só no quadro selecionado; clique para alternar estático/animação. A preferência de movimento reduzido é respeitada.
4. A barra fixa no pé da tela tem as setas nas pontas e a decisão no meio: ✕ reprova, **Pedir ajuste** abre o comentário (obrigatório) e a sugestão de outra fonte, ✓ aprova. Cada cartão da galeria tem os mesmos três botões, para decidir sem abrir o trecho. Cada decisão na barra abre o próximo trecho pendente, e **Desfazer** volta à última. Pelo teclado: `A` aprova, `J` pede ajuste, `R` reprova, `N` abre o próximo pendente, `Z` desfaz, `←` e `→` trocam de trecho. Quando não sobra pendente, **Salvar decisões** fica em destaque. Exporte JSON para devolver decisões. O botão PDF gera versão estática dos quadros com fontes/comentários.
5. Importe com `import-review --by`. Projeto, IDs, assinatura do intervalo/fonte e versão da decisão (`reviewEpoch`) são validados. Mudança de intervalo ou substituição da decisão invalida a exportação anterior. Em caso de revisão desatualizada, regenere o Storyboard, confira e exporte novamente; não altere assinaturas manualmente. Um board exportado antes da 2.4 continua sendo aceito pela época antiga (`legacy_review_epoch`), mas só enquanto o item não mudou: se a aprovação ou o intervalo mudou depois do export, o trecho é recusado como `stale_epoch` (ou `signature_mismatch`) e a decisão antiga nunca é reaplicada por cima da nova.
6. Só colete o corte final depois de aprovação humana e registro da permissão. Clips MP4 ficam separados do storyboard.

Configurações, presets e limitações estão no [README](../README.pt-BR.md). `preview` obtém mídia de trabalho remota nas rotas de aquisição implementadas; no Instagram por navegador, importe primeiro o MP4 unido. Um poster isolado, inclusive com `--reference-only`, não comprova movimento.

### A cena montada

Para revisar o B-roll no lugar em que ele entra, passe em `resolve` um quadro da gravação no momento da fala:

```bash
ffmpeg -ss 12.4 -i gravacao.mp4 -frames:v 1 quadro.jpg
```

```bash
getbrolls resolve --url "https://…" --shot abertura --context-image quadro.jpg --project /caminho/meu-video
```

O Storyboard monta a cena em 9:16, com o B-roll em cima e a pessoa embaixo. O botão **Só o B-roll** mostra o trecho inteiro, sem corte. O quadro da pessoa é estático (PNG, JPG ou WebP) e vale para qualquer fonte, da internet ou local. A montagem é só da página: nenhum vídeo é renderizado e o clipe entregue não muda. Trocar o quadro pede outro `--shot`.

Configuração padrão: `GB_GIF_SCOPE=broll`. Para revisar composição pronta do mesmo insert, escolha `full` e forneça `--full-preview-file`. O objetivo continua ser decidir a direção da coleta; nenhuma montagem adicional é exigida.

## Apêndice — utilitários legados

O fluxo principal é `getbrolls <subcomando>` (ver [Fluxo editorial](#fluxo-editorial)). Os scripts abaixo, em `${GB_SKILL_DIR}/scripts/getbrolls/tools/youtube/`, são anteriores à CLI unificada e continuam no repositório como utilitários avulsos de linha de comando — não fazem parte do caminho recomendado nem do fluxo revisado pelo Storyboard:

- `search.sh "<query>" [n]` → `ID | DURATION | TITLE` no YouTube, sem baixar.
- `contact.sh <id> <START-END> <out.jpg> [interval_seg=1.5] [cols=4]` gera um contact sheet manual.
- `frame.sh` extrai um still isolado (fallback do contact sheet).
- `fetch.sh <id> <START-END> <NN_entity_context> <PROJETO>/brolls` baixa o segmento trimado direto, fora do ledger/revisão da CLI.
- `verify.sh <PROJETO>/brolls` roda ffprobe/tamanho manualmente.
- `vertical.sh <in>` reformata um clipe existente para 9:16 com fundo borrado; não tem equivalente em `getbrolls`.

Dependências: `yt-dlp` + FFmpeg. Usar esses scripts pula o registro em `events.jsonl`, a assinatura de revisão e o `permit`; prefira `getbrolls` para qualquer material que vá para `broll/` (ou `brolls/clips/`) ou para o Storyboard.
