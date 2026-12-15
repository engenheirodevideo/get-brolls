# AGPL-3.0-only. A permissão adicional para plugins está em PLUGIN_EXCEPTION.md.
"""`plugins --action new`: gera um plugin mínimo que já passa no próprio teste e no `check`."""

import json
from pathlib import Path

from .. import _paths, effects, labels
from . import schemas
from .contracts import CORE, NAME_RE, RESERVED_IDS, official_claim
from .manifest import MANIFEST_NAME, RANGE_EXAMPLE, reserved_id_message

# Tipos que o `new` sabe gerar: um subconjunto dos que o SDK carrega.
KINDS = ("provider", "route", "command", "exporter")

REUSE_NOTICE = "# Você pode reutilizar este modelo nas condições de PLUGIN_EXCEPTION.md do getbrolls.\n"

PROVIDER = '''"""Plugin __ID__ para o getbrolls (gerado por `plugins --action new --kind provider`)."""

from getbrolls.sdk import ProviderCapabilities


class Fonte:
    name = "__ID__"
    capabilities = ProviderCapabilities(search=True, match_kind="illustrative")

    def __init__(self, api):
        self.api = api

    def search(self, query, limit, media):
        # Troque pela busca na sua fonte (api.get_json com host em permissions.network).
        return [self.api.candidate(self.name, "exemplo-1", f"Exemplo: {query}")][:limit]

    def resolve(self, url):
        return None

    def refresh(self, item):
        return item


def register(api):
    api.provider(Fonte(api))
'''

ROUTE = '''"""Plugin __ID__ para o getbrolls (gerado por `plugins --action new --kind route`).

A busca devolve metadados; a rota `__ID__` só baixa o arquivo no `fetch`, depois
da aprovação e do permit, com o token de `__ENV__` no header.
"""

from getbrolls.sdk import PluginError, ProviderCapabilities, RouteResult

API = "https://api.example.com/v1"


class Fonte:
    name = "__ID__"
    capabilities = ProviderCapabilities(search=True, match_kind="illustrative", env_key="__ENV__", route="__ID__")

    def __init__(self, api):
        self.api = api

    def search(self, query, limit, media):
        item = self.api.candidate(self.name, "exemplo-1", f"Exemplo: {query}")
        # Preencha item["preview"]["poster_url"] (miniatura) ou ["embed_url"] (player):
        # sem nada para a pessoa ver, o core recusa aprovar um candidato de plugin.
        return [item][:limit]

    def resolve(self, url):
        return None

    def refresh(self, item):
        return item


class Download:
    name = "__ID__"
    stage = "fetch"

    def __init__(self, api):
        self.api = api

    def prepare(self, item, workdir):
        token = self.api.env("__ENV__")
        if not token:
            # PluginError: a única exceção cujo texto chega a quem usa (as outras, só o tipo).
            raise PluginError("Configure __ENV__ com o token da sua conta.")
        url = f"{API}/files/{item['source_id']}"
        path = self.api.download(url, "original.mp4", headers={"Authorization": f"Bearer {token}"})
        return RouteResult(path, license=None)


def register(api):
    api.provider(Fonte(api))
    api.route(Download(api))
'''

COMMAND = '''"""Plugin __ID__ para o getbrolls (gerado por `plugins --action new --kind command`)."""


def resumo(args, ctx):
    items = ctx.candidates()
    return {"plugin": ctx.plugin_id, "candidatos": len(items), "args": args}


def register(api):
    api.command("resumo", resumo, "Conta os candidatos do projeto (somente leitura)")
'''

EXPORTER = '''"""Plugin __ID__ para o getbrolls (gerado por `plugins --action new --kind exporter`).

O exportador é uma função pura: recebe o plano do roteiro revisado e devolve o
texto dos arquivos. Quem grava no disco é o core, em exports/__ID__/NNN/.
"""

from html import escape

from getbrolls.sdk import ExportResult, PluginError


def exporta(plan, options):  # noqa: ARG001 - options ({"args": {}}) fica reservado ao contrato
    if plan["export_version"] != 2:
        raise PluginError(f"export_version {plan['export_version']} não é suportado por este exportador.")
    # Todo texto do plano é cru (vem de fontes e de outros plugins): escape no formato de saída.
    cenas = "".join(f"<li>{escape(cena['title'])}</li>" for cena in plan["scenes"])
    linhas = [
        "<!doctype html>",
        '<meta charset="utf-8">',
        f"<h1>{escape(plan['meta']['tema'])}</h1>",
        f"<ul>{cenas}</ul>",
    ]
    indice = "\\n".join(linhas) + "\\n"
    # Sem mídia por enquanto; para pedir arquivos, veja MediaRequest no docs/SDK.md.
    return ExportResult(files={"index.html": indice}, media=[])


def register(api):
    api.exporter("__ID__", exporta, "Índice HTML com o título de cada cena")
'''

TEST = '''"""Contrato do plugin __ID__: roda com o Python do getbrolls (checkout: PYTHONPATH=<skill>/scripts)."""

import unittest
from pathlib import Path

from getbrolls.sdk import testing

FOLDER = Path(__file__).resolve().parent.parent


class ContractTests(unittest.TestCase):
    def test_plugin_passes_the_sdk_contract(self):
        report = testing.check_plugin(FOLDER)
        self.assertTrue(report["ok"])
        self.assertEqual("__ID__", report["id"])


if __name__ == "__main__":
    unittest.main()
'''

README = """# __ID__

Plugin gerado por `plugins --action new --kind __KIND__`. Você pode reutilizar o modelo
nas condições de `PLUGIN_EXCEPTION.md` do getbrolls e escolher a licença do seu plugin.

Antes de usar:

1. Edite `getbrolls-plugin.json` (nome, descrição, `permissions`) e `plugin.py`.
2. Teste, **com esta pasta como diretório atual** (`cd <esta pasta>`; o `-s tests` é relativo a ela):
   `PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=<pasta da skill>/scripts python3 -m unittest discover -s tests`
   (de outra pasta, use `-s <esta pasta>/tests`; sem o `PYTHONDONTWRITEBYTECODE`, o `__pycache__`
   criado pelo teste muda o hash do plugin). No PowerShell:
   `$env:PYTHONDONTWRITEBYTECODE = "1"; $env:PYTHONPATH = "<pasta da skill>\\scripts"; python -m unittest discover -s tests`
3. Confira: `__CLI__ plugins --action check --path <esta pasta>`.
4. Instale em dois passos: `__CLI__ plugins --action install --source <esta pasta>` mostra a
   prévia com o `sha256`; com o ok, repita com `--yes --expect SHA256_DA_PREVIA`.
"""


def _manifest(plugin_id, kind):
    contributes = {
        "provider": {"providers": [plugin_id]},
        "route": {"providers": [plugin_id], "routes": [plugin_id]},
        "command": {"commands": ["resumo"]},
        "exporter": {"exporters": [plugin_id]},
    }[kind]
    env = [f"{plugin_id.upper()}_TOKEN"] if kind == "route" else []
    network = ["api.example.com"] if kind == "route" else []
    return {
        "id": plugin_id,
        "name": f"Plugin {plugin_id}",
        "description": "Descreva em uma frase o que este plugin traz.",
        "version": "0.1.0",
        "sdk_api": schemas.version("plugin_manifest"),
        "requires_getbrolls": RANGE_EXAMPLE,
        "entry": "plugin.py",
        "contributes": contributes,
        "permissions": {"network": network, "env": env, "paths": []},
    }


def new(plugin_id, kind, parent=None):
    """Cria a pasta de um plugin novo (manifesto, código, teste e README) para o tipo `kind`."""
    if not isinstance(plugin_id, str) or not NAME_RE.fullmatch(plugin_id) or plugin_id == CORE:
        raise ValueError("--id inválido; use 2–32 caracteres a-z, 0-9 e _, começando por letra.")
    if plugin_id in RESERVED_IDS or official_claim(plugin_id):
        raise ValueError(f"--id: {reserved_id_message(plugin_id)}")
    if kind not in KINDS:
        raise ValueError(f"--kind aceita {', '.join(KINDS)}.")
    parent_dir = Path(parent or ".").expanduser().resolve()
    folder = parent_dir / plugin_id
    # `strict_lexists` olha o próprio nome (nunca segue o link, mesmo quebrado): nunca
    # escrevemos através de um link plantado em `--path`/<id>, nem sobrescrevemos uma
    # pasta (vazia ou não) já ali. Uma pasta sem permissão levanta o EACCES.
    if _paths.strict_lexists(folder):
        raise ValueError(f"{labels.shown(folder)} já existe; escolha outro --id ou outra --path.")
    code = {"provider": PROVIDER, "route": ROUTE, "command": COMMAND, "exporter": EXPORTER}[kind]
    env = f"{plugin_id.upper()}_TOKEN"
    effects.mkdir(folder / "tests", parents=True)
    effects.write_text(
        folder / MANIFEST_NAME,
        json.dumps(_manifest(plugin_id, kind), ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    effects.write_text(
        folder / "plugin.py",
        REUSE_NOTICE + code.replace("__ID__", plugin_id).replace("__ENV__", env),
        encoding="utf-8",
    )
    effects.write_text(
        folder / "tests" / "test_plugin.py", REUSE_NOTICE + TEST.replace("__ID__", plugin_id), encoding="utf-8"
    )
    effects.write_text(
        folder / "README.md",
        README.replace("__ID__", plugin_id).replace("__KIND__", kind).replace("__CLI__", _paths.cli_hint()),
        encoding="utf-8",
    )
    return {
        "created": str(folder),
        "id": plugin_id,
        "kind": kind,
        "files": [MANIFEST_NAME, "plugin.py", "tests/test_plugin.py", "README.md"],
        "next": f"plugins --action check --path {folder}",
    }
