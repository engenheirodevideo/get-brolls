"""Leitura e validação do `getbrolls-plugin.json`.

O manifesto é a verdade que `plugins list`, `plugins check` e a CLI leem SEM
executar código do plugin: tudo o que ele contribui precisa estar declarado aqui.
"""

import json
import os
import re
import sys
from pathlib import Path, PurePosixPath, PureWindowsPath
from typing import NamedTuple, NoReturn
from urllib.parse import urlsplit

from .. import __version__, _paths
from ..errors import DataRootError
from . import jsonschema, schemas
from .contracts import CORE, NAME_RE, OFFICIAL_IDS, RESERVED_IDS, SDK_API, official_claim
from .kinds import OFFICIAL_ONLY_SINGULAR, SUPPORTED_PLURAL, plural

MANIFEST_NAME = "getbrolls-plugin.json"
# Tipos de `contributes`. Os sete primeiros esta versão carrega (`environments` só de plugin oficial);
# os outros são nomes guardados: `analyzers` (analisador), `templates` (modelos de etapa), `styles`
# (estilos), e `recipes`, `rules`, `hooks`, `catalogs` e `eval_rubrics`.
CONTRIBUTION_KINDS = (
    "providers",
    "presets",
    "routes",
    "commands",
    "exporters",
    "resolvers",
    "environments",
    "analyzers",
    "templates",
    "styles",
    "recipes",
    "rules",
    "hooks",
    "catalogs",
    "eval_rubrics",
)
# Tipos antigos que saíram: cada um recusa com o nome novo (sem alias).
RETIRED_KINDS = {
    "engines": "contributes.environments",
    "brief_templates": "contributes.templates",
    "roteiro_templates": "contributes.templates",
    "themes": "contributes.styles",
    "capturers": "contributes.environments (the capture now belongs to the bridge plugin)",
}
# Tipos que esta versão do SDK sabe carregar; os outros ficam para versões futuras.
SUPPORTED_KINDS = SUPPORTED_PLURAL
OFFICIAL_ONLY_KINDS = tuple(plural(kind) for kind in OFFICIAL_ONLY_SINGULAR)
RESERVED_KIND = "contributes.{kind} is reserved for official plugins in this version."
# Campos de topo do `sdk_api` 1, congelados: campo novo só dentro de `metadata` ou
# com um `sdk_api` novo. Um campo fora desta lista continua sendo erro.
TOP_LEVEL = frozenset(
    {
        "id",
        "name",
        "description",
        "version",
        "sdk_api",
        "requires_getbrolls",
        "entry",
        "contributes",
        "permissions",
        "schema",
        "signed_fields",
        "engines",
        "homepage",
        "license",
        "author",
        "keywords",
        "platforms",
        "requires",
        "metadata",
    }
)
# Campos de topo reservados para versões futuras: ausentes ou `{}`, nunca com conteúdo.
FUTURE_FIELDS = ("schema", "signed_fields")
# Chaves de `permissions`, também congeladas no `sdk_api` 1.
PERMISSION_KEYS = ("network", "env", "paths", "project_write")
# Chaves de `permissions` que saíram nesta versão: recusam com o motivo, mesmo vazias (sem alias).
RETIRED_PERMISSIONS = {
    "host_paths": "a plugin cannot ask for folders of the computer in this version; remove the key `host_paths`.",
    "run": "the core does not run programs for a plugin in this version; remove the key `run`.",
}
# Áreas do projeto em que um plugin pode pedir para gravar (`permissions.project_write`).
PROJECT_WRITE_AREAS = ("analysis",)
PLATFORMS = ("darwin", "linux", "windows")
HOMEPAGE_MAX_CHARS = 2048
AUTHOR_MAX_CHARS = 120
KEYWORDS_MAX = 10
REQUIRES_LIST_MAX = 20
SERVICES_MAX = 10
REQUIREMENT_MAX_CHARS = 200
URL_RE = re.compile(r"https://[^\s\x00-\x1f\x7f]+")
LICENSE_RE = re.compile(r"[A-Za-z0-9.+\-() ]{1,128}")
KEYWORD_RE = re.compile(r"[a-z0-9][a-z0-9-]{0,31}")
BINARY_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._+-]{0,63}")
SERVICE_RE = re.compile(r"[a-z0-9][a-z0-9_-]{0,31}")
RUNTIME_RE = SERVICE_RE
_DIST_NAME = r"[A-Za-z0-9](?:[A-Za-z0-9._-]*[A-Za-z0-9])?"
# Cada número de versão tem no máximo 9 dígitos: o `int()` de um número enorme (mais de 4300 dígitos) é
# `ValueError` do Python, não `ManifestError`, e um manifesto não pode derrubar a carga dos outros.
_VERSION_NUMBER = r"\d{1,9}"
_VERSION_CLAUSE = rf"(?:>=|<=|==|>|<){_VERSION_NUMBER}(?:\.{_VERSION_NUMBER}){{0,2}}"
# Requisito Python: nome da distribuição, extras opcionais e cláusulas na mesma
# gramática de `requires_getbrolls` (sem marcadores, URLs nem caminhos).
REQUIREMENT_RE = re.compile(
    rf"(?P<name>{_DIST_NAME})(?P<extras>\[{_DIST_NAME}(?:,{_DIST_NAME})*\])?"
    rf"(?P<spec>{_VERSION_CLAUSE}(?:,{_VERSION_CLAUSE})*)?"
)
REQUIRES_KEYS = ("python", "binaries", "runtimes", "services")
ENGINES_RETIRED = "engines was replaced by requires (requires.runtimes); see docs/SDK.md#manifest."
VERSION_RE = re.compile(r"\d+\.\d+\.\d+")
ENTRY_RE = re.compile(r"[A-Za-z0-9_]{1,64}\.py")
HOST_RE = re.compile(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+")
ENV_RE = re.compile(r"[A-Z][A-Z0-9_]{1,63}")
PATH_MAX_CHARS = 4096
NAME_MAX_CHARS = 80
DESCRIPTION_MAX_CHARS = 500
CLAUSE_RE = re.compile(rf"\s*(>=|<=|==|>|<)\s*({_VERSION_NUMBER}(?:\.{_VERSION_NUMBER}){{0,2}})\s*")
_MAJOR, _MINOR = (int(part) for part in __version__.split(".")[:2])
# Teto da linha desta versão: o próximo minor (`2.6.x` -> `"2.7"`). Um plugin só é compatível se a faixa de
# `requires_getbrolls` tem limite superior que fecha até aqui; `>=2.6,<3` aceitaria a 2.7 e as seguintes,
# feitas para outro SDK, e é recusado (`line_problem`).
LINE_CEILING = f"{_MAJOR}.{_MINOR + 1}"
# A faixa que `plugins --action new` grava e que as mensagens dão de exemplo.
RANGE_EXAMPLE = f">={_MAJOR}.{_MINOR},<{LINE_CEILING}"


class ManifestError(ValueError):
    """Manifesto ausente, ilegível ou fora do formato; a mensagem diz o que corrigir."""


def _fail(folder_name, message) -> NoReturn:
    raise ManifestError(f"Plugin {folder_name}: {message}")


def _names(folder_name, field, value):
    if not isinstance(value, list) or len(set(map(str, value))) != len(value):
        _fail(folder_name, f"{field} must be a list without repetition.")
    for item in value:
        if not isinstance(item, str) or not NAME_RE.fullmatch(item):
            _fail(folder_name, f"{field}: the name {item!r} is not valid.")
    return list(value)


def _contributes(folder_name, raw, official):
    if isinstance(raw, dict):
        for old in sorted(set(raw) & set(RETIRED_KINDS)):
            _fail(folder_name, f"contributes.{old} was removed: it is now {RETIRED_KINDS[old]}.")
    if not isinstance(raw, dict) or set(raw) - set(CONTRIBUTION_KINDS):
        _fail(folder_name, f"contributes only accepts: {', '.join(CONTRIBUTION_KINDS)}.")
    result = {kind: _names(folder_name, f"contributes.{kind}", raw.get(kind, [])) for kind in CONTRIBUTION_KINDS}
    for kind in CONTRIBUTION_KINDS:
        if result[kind] and kind not in SUPPORTED_KINDS:
            _fail(folder_name, f"contributes.{kind} is not supported yet in this version of the SDK.")
        if result[kind] and kind in OFFICIAL_ONLY_KINDS and not official:
            _fail(folder_name, RESERVED_KIND.format(kind=kind))
    return result


_SEPARATORS_RE = re.compile(r"[\\/]+")


def _is_home(raw):
    try:
        home = Path.home()
    except RuntimeError:
        return False
    return os.path.normcase(os.path.normpath(raw)) == os.path.normcase(os.path.normpath(str(home)))


def _root_ok(raw):
    """Raiz de `permissions.paths`: uma PASTA específica — absoluta (POSIX `/...` ou
    Windows `C:\\...`, conferida sem depender do sistema em que o manifesto é lido)
    ou `~/...`; nunca com `..`.

    Recusa raiz ampla demais, que tornaria a declaração sem sentido: a raiz do
    sistema (`/`, `\\`), uma raiz de unidade (`C:\\`, `C:/`, `C:`), `~` sozinho
    (`~`, `~/`, `~/.`) e a própria pasta pessoal escrita por extenso — `~` inteiro
    cobre `~/.ssh` e `~/.getbrolls/plugin-data/<outro plugin>`.
    """
    if not isinstance(raw, str) or not raw.strip() or "\0" in raw or len(raw) > PATH_MAX_CHARS:
        return False
    if raw.startswith("~"):
        return _home_root_ok(raw)
    return _absolute_root_ok(raw)


def _home_root_ok(raw):
    """`~/pasta`: nunca `~` sozinho, `~/`, `~/.`, `~outro` nem com `..`."""
    if not raw.startswith(("~/", "~\\")):
        return False  # `~` sozinho ou `~outro`
    parts = [part for part in _SEPARATORS_RE.split(raw[2:]) if part not in ("", ".")]
    return bool(parts) and ".." not in parts


def _absolute_root_ok(raw):
    """Pasta absoluta (POSIX ou Windows) que não é a raiz do sistema ou da unidade,
    não tem `..` e não é a própria pasta pessoal."""
    posix, windows = PurePosixPath(raw), PureWindowsPath(raw)
    if windows.drive and not windows.root:
        return False  # `C:` / `C:pasta`: relativo à pasta corrente da unidade
    if not (posix.is_absolute() or windows.is_absolute()):
        return False
    if ".." in posix.parts or ".." in windows.parts:
        return False
    # Raiz do sistema ou da unidade: só a âncora, nenhuma pasta dentro dela.
    if not [part for part in _SEPARATORS_RE.split(raw[len(windows.anchor) :]) if part not in ("", ".")]:
        return False
    return not _is_home(raw)


def validate_permissions(where: str, raw: object) -> dict:
    """`permissions` validado e normalizado, com as quatro chaves sempre presentes.

    `where` entra no começo da mensagem (`Plugin <where>: ...`); o índice de um
    marketplace usa a mesma regra para a entrada de cada plugin."""
    if isinstance(raw, dict):
        for old in sorted(set(raw) & set(RETIRED_PERMISSIONS)):
            _fail(where, f"permissions.{old} was removed in this version: {RETIRED_PERMISSIONS[old]}")
    if not isinstance(raw, dict) or set(raw) - set(PERMISSION_KEYS):
        _fail(where, "permissions only accepts network, env, paths and project_write.")
    network = raw.get("network", [])
    env = raw.get("env", [])
    paths = raw.get("paths", [])
    project_write = raw.get("project_write", [])
    if not isinstance(network, list) or any(not isinstance(h, str) or not HOST_RE.fullmatch(h) for h in network):
        _fail(where, "permissions.network only accepts host names (api.example.com), without a scheme or a path.")
    if not isinstance(env, list) or any(not isinstance(k, str) or not ENV_RE.fullmatch(k) for k in env):
        _fail(where, "permissions.env only accepts variable names in UPPERCASE.")
    if not isinstance(paths, list) or not all(_root_ok(p) for p in paths):
        _fail(
            where,
            "permissions.paths only accepts specific folders, absolute or starting with ~/, without '..' "
            "(never /, the root of a drive such as C:\\, ~ or the whole home folder).",
        )
    if (
        not isinstance(project_write, list)
        or any(not isinstance(area, str) or area not in PROJECT_WRITE_AREAS for area in project_write)
        or len(set(project_write)) != len(project_write)
    ):
        _fail(
            where,
            f"permissions.project_write only accepts {', '.join(PROJECT_WRITE_AREAS)}, without repetition "
            "(the area of the project that the plugin can write to).",
        )
    return {
        "network": list(network),
        "env": list(env),
        "paths": list(paths),
        "project_write": list(project_write),
    }


class _ListRule(NamedTuple):
    """Regra de uma lista de textos do manifesto: formato de cada item, teto e a dica do erro."""

    pattern: re.Pattern[str]
    limit: int
    hint: str


def _unique_strings(where, field, raw, rule):
    """Lista de textos únicos que casam com `rule.pattern`, com no máximo `rule.limit` itens."""
    if not isinstance(raw, list) or len(raw) > rule.limit:
        _fail(where, f"{field} must be a list of up to {rule.limit} items.")
    if any(not isinstance(item, str) or not rule.pattern.fullmatch(item) for item in raw):
        _fail(where, f"{field}: {rule.hint}")
    if len(set(raw)) != len(raw):
        _fail(where, f"{field} cannot have repeated items.")
    return list(raw)


def _version_spec_ok(spec):
    return (
        isinstance(spec, str)
        and 0 < len(spec) <= REQUIREMENT_MAX_CHARS
        and all(CLAUSE_RE.fullmatch(clause) for clause in spec.split(","))
    )


def validate_requires(where: str, raw: object) -> dict:
    """`requires` validado: `{"python": [], "binaries": [], "runtimes": {}, "services": []}`.

    Chave desconhecida é erro. `python` são requisitos de distribuição (`nome[extras]>=X.Y`),
    `binaries` nomes de executável (nunca caminho), `runtimes` `{nome: faixa de versão}` e
    `services` nomes informativos (`postgres`)."""
    if not isinstance(raw, dict) or set(raw) - set(REQUIRES_KEYS):
        _fail(where, f"requires only accepts {', '.join(REQUIRES_KEYS)}.")
    python = raw.get("python", [])
    if isinstance(python, list) and any(isinstance(req, str) and len(req) > REQUIREMENT_MAX_CHARS for req in python):
        _fail(where, f"requires.python: each requirement must have up to {REQUIREMENT_MAX_CHARS} characters.")
    python = _unique_strings(
        where,
        "requires.python",
        python,
        _ListRule(
            REQUIREMENT_RE,
            REQUIRES_LIST_MAX,
            'use the distribution name, with optional extras and version (example: "psycopg[binary]>=3.1"); '
            "without a URL, a path or an environment marker.",
        ),
    )
    if len({requirement_name(req).lower() for req in python}) != len(python):
        _fail(where, "requires.python cannot have repeated items.")
    binaries = _unique_strings(
        where,
        "requires.binaries",
        raw.get("binaries", []),
        _ListRule(BINARY_RE, REQUIRES_LIST_MAX, 'use only the name of the executable (example: "node"), never a path.'),
    )
    runtimes = raw.get("runtimes", {})
    if (
        not isinstance(runtimes, dict)
        or len(runtimes) > REQUIRES_LIST_MAX
        or any(not isinstance(name, str) or not RUNTIME_RE.fullmatch(name) for name in runtimes)
        or not all(_version_spec_ok(spec) for spec in runtimes.values())
    ):
        _fail(
            where,
            f"requires.runtimes must be an object {{name: range}} with up to {REQUIRES_LIST_MAX} items "
            '(example: {"node": ">=18"}).',
        )
    services = _unique_strings(
        where,
        "requires.services",
        raw.get("services", []),
        _ListRule(SERVICE_RE, SERVICES_MAX, 'use short names in lowercase (example: "postgres").'),
    )
    return {"python": python, "binaries": binaries, "runtimes": dict(runtimes), "services": services}


def requirement_name(req: str) -> str:
    """Nome da distribuição de um requisito já validado: `"psycopg[binary]>=3.1"` → `"psycopg"`."""
    return requirement_parts(req)[0]


def requirement_parts(req: str) -> tuple[str, str | None]:
    """`(nome, faixa ou None)` de um requisito já validado: `"psycopg[binary]>=3.1"` → `("psycopg", ">=3.1")`."""
    match = REQUIREMENT_RE.fullmatch(req)
    if match is None:
        raise ManifestError(f"the requirement {req!r} is not valid.")
    return match["name"], match["spec"]


def validate_platforms(where: str, raw: object) -> list[str]:
    """`platforms` validado, na ordem canônica (`darwin`, `linux`, `windows`)."""
    if (
        not isinstance(raw, list)
        or not raw
        or any(not isinstance(item, str) or item not in PLATFORMS for item in raw)
        or len(set(raw)) != len(raw)
    ):
        _fail(where, f"platforms must be a non-empty list, without repetition, of: {', '.join(PLATFORMS)}.")
    return [name for name in PLATFORMS if name in raw]


def current_platform() -> str:
    """Nome da plataforma no vocabulário de `platforms`: `darwin`, `linux`, `windows`
    (ou o `sys.platform` cru, num sistema fora dos três)."""
    if sys.platform.startswith(("win", "cygwin", "msys")):
        return "windows"
    if sys.platform.startswith("linux"):
        return "linux"
    return sys.platform


def _homepage(where, raw):
    if raw is None:
        return None
    ok = isinstance(raw, str) and len(raw) <= HOMEPAGE_MAX_CHARS and URL_RE.fullmatch(raw) is not None
    if ok:
        parts = urlsplit(raw)
        ok = bool(parts.hostname) and "@" not in parts.netloc
    if not ok:
        _fail(
            where,
            f"homepage must be an https:// URL without a user or password, of up to {HOMEPAGE_MAX_CHARS} characters.",
        )
    return raw


def validate_license(where: str, raw: object) -> str | None:
    """`license` (identificador ou expressão SPDX curta, como `Apache-2.0 OR BSD-3-Clause`) ou `None`."""
    if raw is None:
        return None
    if not isinstance(raw, str) or not LICENSE_RE.fullmatch(raw) or not raw.strip():
        _fail(where, "license must be an SPDX identifier (example: Apache-2.0), of up to 128 characters.")
    return raw


def _author(where, raw):
    if raw is None:
        return None
    if not isinstance(raw, str) or not 0 < len(raw.strip()) <= AUTHOR_MAX_CHARS or not raw.isprintable():
        _fail(where, f"author must be text of up to {AUTHOR_MAX_CHARS} characters.")
    return raw.strip()


def _optional_fields(where, raw):
    """Campos opcionais do topo, normalizados; `metadata` é conferido e descartado."""
    if "metadata" in raw and not isinstance(raw["metadata"], dict):
        _fail(where, "metadata must be a JSON object (the core does not read its content).")
    if raw.get("engines", {}) != {}:
        _fail(where, ENGINES_RETIRED)
    keywords = _unique_strings(
        where,
        "keywords",
        raw.get("keywords", []),
        _ListRule(KEYWORD_RE, KEYWORDS_MAX, "use lowercase letters, numbers and hyphens."),
    )
    platforms = raw.get("platforms")
    return {
        "homepage": _homepage(where, raw.get("homepage")),
        "license": validate_license(where, raw.get("license")),
        "author": _author(where, raw.get("author")),
        "keywords": keywords,
        "platforms": None if platforms is None and "platforms" not in raw else validate_platforms(where, platforms),
        "requires": validate_requires(where, raw.get("requires", {})),
    }


def _identity(folder, raw, official):
    ident = raw.get("id")
    if not isinstance(ident, str) or not NAME_RE.fullmatch(ident) or ident == CORE:
        _fail(
            folder.name,
            "the id is not valid; use 2–32 characters a-z, 0-9 and _, starting with a letter "
            "(and different from core).",
        )
    if ident in RESERVED_IDS or (official_claim(ident) and not official):
        _fail(folder.name, reserved_id_message(ident))
    return ident


def reserved_id_message(ident):
    """Frase que recusa um id reservado do getbrolls ou de plugin oficial, listando os reservados."""
    if ident in OFFICIAL_IDS:
        return (
            f'id "{ident}" is reserved for official getbrolls plugins ({", ".join(OFFICIAL_IDS)}): choose another one.'
        )
    if official := official_claim(ident):
        return (
            f'id "{ident}" uses the prefix "{official}_", reserved for official getbrolls plugins '
            f"({', '.join(OFFICIAL_IDS)}): choose another one."
        )
    return f'id "{ident}" is reserved by getbrolls ({", ".join(RESERVED_IDS)}): choose another one.'


def _basic_fields(ident, raw):
    if not isinstance(raw.get("name"), str) or not 0 < len(raw["name"].strip()) <= NAME_MAX_CHARS:
        _fail(ident, "name is required, with up to 80 characters.")
    if not isinstance(raw.get("version"), str) or not VERSION_RE.fullmatch(raw["version"]):
        _fail(ident, "version must be X.Y.Z.")
    if type(raw.get("sdk_api")) is not int:
        _fail(ident, "sdk_api must be a whole number.")
    if not isinstance(raw.get("requires_getbrolls"), str):
        _fail(ident, f'requires_getbrolls is required (example: "{RANGE_EXAMPLE}").')
    satisfies(__version__, raw["requires_getbrolls"])


def _entry_field(folder, ident, raw):
    entry = raw.get("entry")
    # lenient: beside the manifest that strict_is_file just read
    if not isinstance(entry, str) or not ENTRY_RE.fullmatch(entry) or not (folder / entry).is_file():
        _fail(ident, "entry must be a .py file at the root of the plugin folder.")
    return entry


def _description(ident, raw):
    value = raw.get("description")
    if value is None:
        return None
    if not isinstance(value, str) or len(value.strip()) > DESCRIPTION_MAX_CHARS:
        _fail(ident, "description must be text of up to 500 characters.")
    return value


# Teto do manifesto: ele é relido a cada comando, para todo plugin da pasta.
# Um arquivo gigante ou com aninhamento absurdo vira `invalid` naquela linha — nunca
# um INTERNAL_ERROR de `plugins list`/`doctor`/`x --list`.
MANIFEST_MAX_BYTES = 64 * 1024


class _RepeatedKeyError(ValueError):
    """Chave repetida num objeto do manifesto (o `json` guardaria só a última)."""


def _no_duplicates(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise _RepeatedKeyError(key[:80])
        seen[key] = value
    return seen


class _ConstantError(ValueError):
    """`NaN`, `Infinity` ou `-Infinity` no manifesto: o `json` do Python aceita, o JSON não."""


def _no_constant(name):
    raise _ConstantError(name)


def _load_json(folder_name, path):
    if path.stat().st_size > MANIFEST_MAX_BYTES:
        _fail(folder_name, f"{MANIFEST_NAME} is over the limit of {MANIFEST_MAX_BYTES // 1024} KB.")
    data = path.read_bytes()[: MANIFEST_MAX_BYTES + 1]
    if data.startswith(b"\xef\xbb\xbf"):
        _fail(folder_name, f"{MANIFEST_NAME} starts with a BOM; save the file as UTF-8 without a BOM.")
    try:
        return json.loads(data.decode("utf-8"), object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
    except _ConstantError as exc:
        _fail(folder_name, f"{MANIFEST_NAME} has {exc.args[0]}, which is not valid JSON.")
    except _RepeatedKeyError as exc:
        _fail(folder_name, f"{MANIFEST_NAME} has the repeated key {exc.args[0]!r}; each key can appear only once.")
    except (ValueError, UnicodeDecodeError):
        _fail(folder_name, f"{MANIFEST_NAME} is not valid JSON in UTF-8.")
    except (RecursionError, MemoryError):
        _fail(folder_name, f"{MANIFEST_NAME} has too many levels of nesting.")


def read_manifest(folder: Path, require_folder_match: bool = True, *, official: bool = False) -> dict:
    """Lê e valida `getbrolls-plugin.json` de `folder`; devolve o manifesto normalizado.

    Com `require_folder_match`, o `id` tem que ser o nome da pasta (plugin instalado);
    o `plugins check` passa `False` para conferir uma pasta qualquer. `official=True` é a
    porta única da origem oficial (só `sdk/official.py` passa): ela aceita um id oficial e
    `contributes.environments`, que toda outra origem recusa."""
    path = folder / MANIFEST_NAME
    if not _paths.strict_is_file(path):
        _fail(folder.name, f"{MANIFEST_NAME} not found.")
    raw = _load_json(folder.name, path)
    if not isinstance(raw, dict):
        _fail(folder.name, "the manifest must be a JSON object.")
    unknown = set(raw) - TOP_LEVEL
    if unknown:
        _fail(folder.name, f"unknown field in the manifest: {', '.join(sorted(unknown))}.")
    ident = _identity(folder, raw, official)
    if require_folder_match and folder.name != ident:
        _fail(folder.name, f"the folder must be named {ident}, the same as the id.")
    _basic_fields(ident, raw)
    entry = _entry_field(folder, ident, raw)
    for field in FUTURE_FIELDS:
        if raw.get(field, {}) != {}:
            _fail(ident, f"{field} is not supported yet in this version of the SDK.")
    optional = _optional_fields(ident, raw)
    permissions = validate_permissions(ident, raw.get("permissions", {}))
    _check_schema(ident, raw)
    return {
        "id": ident,
        "name": raw["name"].strip(),
        "description": _description(ident, raw),
        "version": raw["version"],
        "sdk_api": raw["sdk_api"],
        "requires_getbrolls": raw["requires_getbrolls"],
        "entry": entry,
        "contributes": _contributes(ident, raw.get("contributes", {}), official),
        "schema": {},
        "signed_fields": {},
        "permissions": permissions,
        **optional,
    }


def _check_schema(ident, raw):
    """Confere o manifesto do `sdk_api` desta versão contra `schemas/plugin_manifest.schema.json`.

    Roda depois das conferências do código, que dão as mensagens. Um manifesto de outro `sdk_api` não
    passa por aqui: ele é lido e fica incompatível (`compatibility_problem`), a recusa de sempre. Sem a
    pasta de dados, o plugin fica inválido com o motivo, nunca roda sem a conferência."""
    if raw["sdk_api"] != SDK_API:
        return
    try:
        problems = jsonschema.errors(raw, schemas.load("plugin_manifest"))
    except DataRootError as exc:
        _fail(ident, str(exc))
    if problems:
        _fail(ident, "it does not match the manifest format: " + "; ".join(problems[:3]) + ".")


def _as_tuple(text):
    parts = [int(p) for p in text.split(".")]
    return tuple(parts + [0] * (3 - len(parts)))


def _clauses(spec):
    """`[(operador, versão em tupla)]` de `spec`; spec inválida vira `ManifestError`."""
    parsed = [CLAUSE_RE.fullmatch(clause) for clause in spec.split(",")]
    if any(m is None for m in parsed):
        raise ManifestError(f'requires_getbrolls is not valid: {spec!r}; use clauses such as "{RANGE_EXAMPLE}".')
    return [(m[1], _as_tuple(m[2])) for m in parsed if m]


def satisfies(version: str, spec: str) -> bool:
    """`version` atende a `spec` (cláusulas como `">=2.6,<2.7"`)? Spec inválida vira `ManifestError`."""
    clauses = _clauses(spec)
    current = _as_tuple(version.split("+", maxsplit=1)[0].split("-", maxsplit=1)[0])
    checks = {
        ">=": lambda a, b: a >= b,
        "<=": lambda a, b: a <= b,
        "==": lambda a, b: a == b,
        ">": lambda a, b: a > b,
        "<": lambda a, b: a < b,
    }
    return all(checks[op](current, bound) for op, bound in clauses)


def line_problem(spec: str) -> str | None:
    """Por que a faixa `spec` passa da linha desta versão (sem limite superior até `LINE_CEILING`), ou `None`.

    Serve `<2.7`, `<=2.6.9` e `==2.6.3`; não servem `<3`, `<=2.7`, `<2.7.1` nem faixa sem limite superior.
    Spec inválida vira `ManifestError`."""
    ceiling = _as_tuple(LINE_CEILING)
    closed = any(
        (op == "<" and bound <= ceiling) or (op in ("<=", "==") and bound < ceiling) for op, bound in _clauses(spec)
    )
    if closed:
        return None
    return (
        f"requires_getbrolls {spec} accepts a newer line than this version of getbrolls ({__version__}) supports; "
        f'the plugin must limit the range to "<{LINE_CEILING}" (example: "{RANGE_EXAMPLE}").'
    )


def compatibility_problem(manifest: dict, version: str = __version__) -> str | None:
    """Por que o plugin não roda aqui (`sdk_api`, linha, `requires_getbrolls` ou `platforms`), ou `None`.

    A linha (`line_problem`) vale para a versão instalada, não para `version`."""
    if manifest["sdk_api"] != SDK_API:
        return (
            f"sdk_api {manifest['sdk_api']} is not supported; this version of getbrolls works with sdk_api {SDK_API}."
        )
    beyond = line_problem(manifest["requires_getbrolls"])
    if beyond:
        return beyond
    if not satisfies(version, manifest["requires_getbrolls"]):
        return f"needs getbrolls {manifest['requires_getbrolls']}; installed: {version}."
    platforms = manifest.get("platforms")
    if platforms is not None and current_platform() not in platforms:
        return f"platforms {', '.join(platforms)}: does not run on this system ({current_platform()})."
    return None
