---
type: documentation
status: current
created: 2026-09-15
updated: 2026-12-15
tags: [get-brolls, documentation]
---

# Contribuição

Leia [AGENTS](AGENTS.md) antes de alterar o código e [GUIDE](docs/GUIDE.md#instalação) para preparar dependências. O fluxo YouTube sem API key e o processo Instagram de dois canais fazem parte do contrato do produto. A participação segue o [Código de conduta](CODE_OF_CONDUCT.md).

## Alterações

Descreva o problema, o comportamento resultante e a validação realizada. Para bugs, reproduza a falha e adicione regressão relevante. Atualize a referência da rota afetada. Comandos de um mesmo projeto devem ser executados serialmente.

Testes automatizados usam mídia sintética e mocks, sem segredos ou conteúdo privado. Ensaios reais de plataforma ficam fora da pasta da skill e registram resultado técnico em [QUALITY](docs/QUALITY.md); falha de rede não deve ser escondida por fixture.

```sh
python3 -m unittest discover -s tests -v
python3 scripts/gb.py doctor
```

No checkout, `python3 scripts/gb.py` é o comando; no pacote instalado (`uv tool install` ou `pipx install`) é `getbrolls`, com os mesmos subcomandos. Desenvolvedor trabalha no checkout.

Para rodar um arquivo de teste só, use o mesmo `discover` com `-p`:
`python3 -m unittest discover -s tests -p "test_x.py"`. A forma
`python3 -m unittest tests.test_x` falha no import (`_isolation`), porque os
módulos de `tests/` se importam pelo nome, com `tests/` no `sys.path` — o que
o `discover -s tests` faz.

Mudanças na revisão visual exigem conferir aprovação/ajuste/sugestão, exportação/importação, impressão e largura móvel conforme o impacto. Revisões apenas documentais precisam validar frontmatter, links e exemplos de CLI, sem refazer downloads desnecessariamente. Mudança no contrato da CLI (código de saída, `error_code`, aviso) ou num formato de arquivo atualiza [`docs/CLI_CONTRACT.md`](docs/CLI_CONTRACT.md) ou [`docs/SCHEMAS.md`](docs/SCHEMAS.md) no mesmo commit; `tests/test_cli_contract_doc.py` e `tests/test_schemas_doc.py` falham quando o código e o documento divergem.

## Lint e type check

O estilo de código (base Google Python Style Guide, adaptada ao nosso stack) e os itens a conferir antes de enviar uma mudança estão em [`docs/CODE_STYLE.md`](docs/CODE_STYLE.md).

`ruff`, `pyright`, `pylint` e `coverage` são as únicas dependências de desenvolvimento e ficam pinadas em `requirements-dev.txt`; o runtime da CLI continua sem dependência nenhuma. A configuração das três está em `pyproject.toml`: `ruff` com o conjunto padrão do próprio ruff mais E, F, W, I, B, UP, ISC, ICN, G, LOG, PLE, ERA, RSE, C4, PIE, RET, FURB, PERF, TC, A, N, DTZ, SIM, RUF, BLE, PLW, PTH, S, T20, ARG, C90, PLC e PLR em 120 colunas (`extend-select`: a lista completa, as exceções propositais e o porquê dos `# noqa: TRY004` ficam em `[tool.ruff.lint]`), `pyright` em `basic` sobre `scripts/` e `tests/`, e `pylint` na régua de `[tool.pylint]` (`tests/pylintrc` para os testes).

```sh
python3 -m pip install -r requirements-dev.txt
bash scripts/check.sh
```

O `pyproject.toml` fixa `py-version = "3.11"`, mas o `pylint` infere assinatura de stdlib pelo interpretador que roda o lint, não por esse campo: rode `bash scripts/check.sh` também sob Python 3.11 numa mudança que toque código de plataforma condicional.

No Windows, `./scripts/check.ps1` roda a mesma bateria. Os dois executam, em ordem, `ruff check`, `ruff format --check`, `pyright`, `pylint scripts plugins/examples`, `pylint` nos testes (com `PYTHONPATH=scripts:tests` e `--rcfile tests/pylintrc`), `python3 scripts/gen_skill_mirror.py --check` (o espelho da skill em `skills/get-brolls/SKILL.md` é gerado a partir do `SKILL.md` da raiz — nunca edite o espelho à mão), `python3 scripts/check_anchors.py` e a suíte de testes.

No Windows o `ruff` não aplica EXE001/EXE002 (shebang sem bit de execução e o contrário), e um arquivo novo entra no git como `100644`. Quem confere nos três sistemas é a suíte (`tests/test_repository.py`), pelo modo gravado no índice: um `.py` com `#!` na primeira linha precisa de `git update-index --chmod=+x <arquivo>`, e um sem shebang, de `--chmod=-x`.

## Cobertura

O gate de cobertura roda a suíte inteira sob `coverage`, medindo também cada CLI que os testes sobem como subprocesso, e falha quando uma meta não é atingida, com o arquivo e as linhas ou ramos que faltam:

```sh
python3 -m pip install -r requirements-dev.txt   # traz o coverage pinado
python3 scripts/check_coverage.py                 # --keep DIR guarda os dados e o coverage.json
```

As metas ficam num lugar só, `[tool.getbrolls.coverage]` do `pyproject.toml`, e valem sem arredondamento: no total de `scripts/` (o pacote e os scripts avulsos, como `bump_version.py`), 95% das linhas e 90% dos ramos; cada arquivo de `scripts/getbrolls/` (inclusive `sdk/`), 90% e 85%; e os módulos de contrato (`cli`, `runtime`, `errors`, `_paths`, `ledger`, `effects`, `logs`), 100% das linhas e dos ramos. Saída 0 com tudo atingido; 1 com a suíte vermelha ou uma meta de fora; 2 para erro de ambiente (sem `coverage`, configuração inválida, nenhum dado gravado).

A medição de subprocesso depende de `COVERAGE_PROCESS_START` chegar ao filho: teste que monta um ambiente fechado repassa essa variável, como `hermetic_env()` em `tests/_golden.py` (ela não muda nada do que o ouro grava). Código só de outro sistema (ramos de Windows ou Linux) é testado simulando a plataforma, como os testes de `serve`, `runtime` e `logs` fazem; `# pragma: no cover` só onde a simulação é impossível, com o motivo na linha. Teste de cobertura confere comportamento (saída, código de saída, arquivo, evento de log), nunca só executa a linha.

## Dependências

Revise `requirements.txt` e `package-lock.json` junto com mudanças nas dependências. O `requirements.txt` tem hashes (o `setup` instala com `--require-hashes --only-binary :all:`) e não se edita à mão: mude o pino em `requirements.in` e regenere, da raiz, guardando o cabeçalho escrito à mão (o `uv` o descarta): `sed '/^# This file was autogenerated/,$d' requirements.txt > header.tmp && uv pip compile --universal --generate-hashes --python-version 3.11 requirements.in -o requirements.txt -q && cat header.tmp requirements.txt > merged.tmp && mv merged.tmp requirements.txt && rm header.tmp`; sem mudar nenhum pino, o resultado é idêntico ao arquivo versionado. O pip da venv vem de `requirements-bootstrap.txt`: ao subir a versão, copie os dois sha256 (roda e sdist) de `https://pypi.org/pypi/pip/<versão>/json`. Os instaladores usam o conjunto registrado; não faça atualização global nem incorpore bibliotecas no repositório. Uma atualização de dependência exige a suíte verde e, quando afetar aquisição, ensaio da rota correspondente. `ruff`, `pylint` e `astroid` sobem à mão, junto com a re-baseline das supressões: um bump muda a régua de lint (o `extend-select` do ruff acompanha o conjunto padrão, que cresce nos minors 0.x). As GitHub Actions ficam fixadas por SHA.

## Licença

Ao enviar um PR, você concorda em licenciar sua contribuição sob a [AGPL-3.0-only](LICENSE), conforme o [NOTICE](NOTICE). Para as partes da contribuição abrangidas pela [permissão adicional para plugins](PLUGIN_EXCEPTION.md), você também concede essa permissão nos termos da seção 7 da AGPL. O projeto dispensa um acordo de licença de contribuidor separado.

Consulte a [política de marcas](TRADEMARKS.md) para o uso dos nomes e do logotipo e os [avisos de terceiros](THIRD_PARTY_NOTICES.md) para as licenças das dependências.
