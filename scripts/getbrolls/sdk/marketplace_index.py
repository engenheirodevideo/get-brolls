"""Índice de um marketplace de plugins (`getbrolls-marketplace.json`): formato e validador.

O índice mora na raiz do repositório do marketplace e é lido no commit fixado
(nunca na ponta). Este módulo é a autoridade do formato: o schema publicado em
`schemas/marketplace_index.schema.json` descreve a mesma coisa para quem monta o
índice, e um teste mantém os dois de acordo. O validador vai além do schema:
ids únicos, `renames` sem ciclo, faixa de `requires_getbrolls` legível e as
mesmas regras de `permissions`, `requires`, `platforms` e `license` do manifesto.

O schema é a forma que o autor do índice grava (estrita). A leitura é tolerante: chave
desconhecida no topo é ignorada, e a entrada que esta versão não entende (chave ou tipo de
extensão novo, id reservado) fica de fora em `incompatible`, sem derrubar as outras. A versão
mora em `"schema": "getbrolls.marketplace_index/<N>"`; `N` maior que o suportado é recusado
com a frase padrão de versão mais nova.

Só lê dado; nada aqui fala com a rede ou roda git.
"""

import hashlib
import json
import logging
import re
from typing import NoReturn

from .. import logs, versioning
from ..errors import UsageError
from ..runtime import redact
from . import kinds, schemas
from .contracts import CORE, NAME_RE, RESERVED_IDS, official_claim
from .git_source import COMMIT_RE, validate_ref, validate_repo_path, validate_url
from .guard import plain_line
from .manifest import (
    DESCRIPTION_MAX_CHARS,
    RANGE_EXAMPLE,
    VERSION_RE,
    ManifestError,
    reserved_id_message,
    satisfies,
    validate_license,
    validate_permissions,
    validate_platforms,
    validate_requires,
)

FAMILY = "marketplace_index"
INDEX_NAME = "getbrolls-marketplace.json"
INDEX_MAX_BYTES = 1024 * 1024
INDEX_MAX_DEPTH = 32
PLUGINS_MAX = 1000
MAINTAINERS_MAX = 20
MAINTAINER_MAX_CHARS = 120
REPO_MAX_CHARS = 2048
TIERS = ("official", "verified", "community")
# Tiers que podem entrar numa atualização em lote (a comunidade é sempre por id).
BATCH_TIERS = ("official", "verified")
MARKETPLACE_NAME_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?")
# `engenheirodevideo` é o nome do marketplace de plugins do Claude Code: um índice de
# plugins do getbrolls com o mesmo nome confundiria quem lê `install --id x@<nome>`.
RESERVED_MARKETPLACE_NAMES = ("engenheirodevideo",)
SHA256_RE = re.compile(r"[0-9a-f]{64}")
SELF_REPO = "."
DETAIL_MAX_CHARS = 300

_log = logs.get("sdk")

TOP_LEVEL_REQUIRED = ("schema", "name", "plugins", "renames")
# Optional top-level keys: `description`, `metadata`.
ENTRY_KEYS = (
    "id",
    "version",
    "description",
    "tier",
    "source",
    "content_sha256",
    "sdk_api",
    "requires_getbrolls",
    "permissions",
    "contributes",
    "requires",
    "platforms",
    "license",
    "maintainers",
    "attestation",
    "yanked",
    "deprecated",
)
SOURCE_KEYS = ("type", "repo", "ref", "commit", "subdir")
DEPRECATED_KEYS = ("reason", "replacement")
# Campos que a entrada e o manifesto materializado têm que ter iguais (senão, recusa).
MISMATCH_FIELDS = (
    "id",
    "version",
    "sdk_api",
    "requires_getbrolls",
    "permissions",
    "contributes",
    "requires",
    "platforms",
    "license",
)
# Campos em que a divergência só vira aviso.
WARNING_FIELDS = ("description",)


class MarketplaceIndexError(ValueError):
    """Índice de marketplace ilegível ou fora do formato; a mensagem diz onde."""


def _refused(reason, exc, **fields):
    """Registra a recusa (`marketplace_index_refused`, com `reason` e o `error_code` do erro) e devolve `exc`."""
    return logs.refusal(_log, "marketplace_index_refused", exc, reason=reason, **fields)


def _fail(where, message) -> NoReturn:
    raise MarketplaceIndexError(f"Index {where}: {message}")


def _depth(value):
    """Profundidade de aninhamento de `value` (escalar = 0), sem recursão."""
    deepest, stack = 0, [(value, 0)]
    while stack:
        node, level = stack.pop()
        deepest = max(deepest, level)
        if isinstance(node, dict):
            stack.extend((child, level + 1) for child in node.values())
        elif isinstance(node, list):
            stack.extend((child, level + 1) for child in node)
    return deepest


def _no_duplicates(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise MarketplaceIndexError(f"Index: repeated key {key[:80]!r}.")
        seen[key] = value
    return seen


def _no_constant(name):
    raise MarketplaceIndexError(f"Index: {name} is not valid JSON.")


def parse_index(data: bytes) -> dict:
    """`getbrolls-marketplace.json` em bytes → índice validado e normalizado.

    Recusa arquivo acima de `INDEX_MAX_BYTES`, texto fora de UTF-8, chave repetida,
    NaN/Infinity e aninhamento acima de `INDEX_MAX_DEPTH` antes de validar."""
    if not isinstance(data, bytes | bytearray):
        raise _refused("not_bytes", MarketplaceIndexError("Index: the content must be in bytes."))
    size = len(data)
    if size > INDEX_MAX_BYTES:
        raise _refused(
            "too_large",
            MarketplaceIndexError(f"Index: {INDEX_NAME} is over the limit of {INDEX_MAX_BYTES // 1024} KB."),
            bytes=size,
        )
    try:
        text = bytes(data).decode("utf-8")
        raw = json.loads(text, object_pairs_hook=_no_duplicates, parse_constant=_no_constant)
    except UnicodeDecodeError:
        raise _refused("not_utf8", MarketplaceIndexError(f"Index: {INDEX_NAME} is not in UTF-8."), bytes=size) from None
    except (RecursionError, MemoryError):
        raise _refused(
            "too_deep", MarketplaceIndexError(f"Index: {INDEX_NAME} is nested too deeply."), bytes=size
        ) from None
    except json.JSONDecodeError:
        raise _refused(
            "not_json", MarketplaceIndexError(f"Index: {INDEX_NAME} is not valid JSON."), bytes=size
        ) from None
    except MarketplaceIndexError as exc:  # chave repetida ou NaN: `_no_duplicates` e `_no_constant`
        raise _refused("not_json", exc, bytes=size) from None
    if _depth(raw) > INDEX_MAX_DEPTH:
        raise _refused("too_deep", MarketplaceIndexError(f"Index: {INDEX_NAME} is nested too deeply."), bytes=size)
    try:
        index = validate_index(raw)
    except MarketplaceIndexError as exc:
        _refused("invalid", exc, bytes=size)
        raise
    logs.event(
        _log,
        logging.DEBUG,
        "marketplace_index",
        marketplace=index["name"],
        bytes=size,
        plugins=len(index["plugins"]),
        sha256=hashlib.sha256(data).hexdigest()[:12],
    )
    return index


def validate_marketplace_name(name: object, where: str = "marketplace") -> str:
    """`name` como veio, se for um nome de marketplace aceito (e não reservado)."""
    if not isinstance(name, str) or not MARKETPLACE_NAME_RE.fullmatch(name):
        _fail(
            where,
            "name must have 1–64 characters a-z, 0-9 and hyphen, starting and ending with a letter or digit "
            f"(got {str(name)[:80]!r}).",
        )
    if name in RESERVED_MARKETPLACE_NAMES:
        _fail(where, f"the name {name!r} is reserved (it is the Claude Code plugin marketplace); choose another one.")
    return name


def _plugin_id(raw, where, field="id"):
    if not isinstance(raw, str) or not NAME_RE.fullmatch(raw) or raw == CORE or raw in RESERVED_IDS:
        _fail(where, f"{field} is not valid or is reserved: {str(raw)[:80]!r}.")
    if official_claim(raw):
        # Plugin oficial só vem da instalação do getbrolls: nenhum índice, de nenhum tier, anuncia o id.
        _fail(where, f"{field}: {reserved_id_message(raw)}")
    return raw


def _exact_keys(where, field, raw, keys):
    if not isinstance(raw, dict):
        _fail(where, f"{field} must be an object.")
    missing = [key for key in keys if key not in raw]
    unknown = sorted(set(raw) - set(keys))
    if missing:
        _fail(where, f"{field}: missing {', '.join(missing)}.")
    if unknown:
        _fail(where, f"{field}: unknown key {', '.join(unknown)}.")


def validate_repo(raw: object, where: str) -> str:
    """`source.repo` de uma entrada: `https://…` sem credencial, query nem fragmento,
    `git@host:caminho` ou `"."` (o próprio repositório do marketplace).

    Caminho absoluto, `file://`, `ext::`, `http://` e qualquer outro transporte são
    recusados em todo índice."""
    if raw == SELF_REPO:
        return SELF_REPO
    if isinstance(raw, str) and _repo_url_ok(raw):
        return raw
    _fail(
        where,
        'source.repo must be https://… (without username, password, ? or #), git@host:path or "."; '
        f"a local path and file:// are not accepted in an index (got {str(raw)[:80]!r}).",
    )


def _repo_url_ok(raw: str) -> bool:
    """Mesma regra do `--source` da CLI (`git_source.validate_url`), mais o teto de tamanho."""
    if len(raw) > REPO_MAX_CHARS:
        return False
    try:
        validate_url(raw)
    except ValueError:
        return False
    return True


def _source(raw, where):
    _exact_keys(where, "source", raw, SOURCE_KEYS)
    if raw["type"] != "git":
        _fail(where, 'source.type must be "git".')
    commit = raw["commit"]
    if not isinstance(commit, str) or not COMMIT_RE.fullmatch(commit):
        _fail(where, "source.commit must be the full sha: 40 lowercase hexadecimal characters.")
    try:
        ref = None if raw["ref"] is None else validate_ref(raw["ref"])
        subdir = None if raw["subdir"] is None else validate_repo_path(raw["subdir"], "source.subdir")
    except ValueError as exc:
        _fail(where, str(exc))
    return {"type": "git", "repo": validate_repo(raw["repo"], where), "ref": ref, "commit": commit, "subdir": subdir}


def _contributes(raw, where):
    if (
        not isinstance(raw, list)
        or any(not isinstance(kind, str) or kind not in kinds.THIRD_PARTY_SINGULAR for kind in raw)
        or raw != sorted(set(raw))
    ):
        _fail(
            where,
            f"contributes must be the list, in alphabetical order and without repetition, of the types in the singular "
            f"({', '.join(kinds.THIRD_PARTY_SINGULAR)}).",
        )
    return list(raw)


def _maintainers(raw, where):
    if (
        not isinstance(raw, list)
        or len(raw) > MAINTAINERS_MAX
        or any(
            not isinstance(item, str)
            or not 0 < len(item.strip()) <= MAINTAINER_MAX_CHARS
            or not item.isprintable()
            or item != item.strip()
            for item in raw
        )
        or len(set(raw)) != len(raw)
    ):
        _fail(
            where,
            f"maintainers is a list of up to {MAINTAINERS_MAX} names, without repetition, each with up to "
            f"{MAINTAINER_MAX_CHARS} characters.",
        )
    return list(raw)


def _deprecated(raw, where):
    if raw is None:
        return None
    _exact_keys(where, "deprecated", raw, DEPRECATED_KEYS)
    reason = raw["reason"]
    if not isinstance(reason, str) or not 0 < len(reason.strip()) <= DESCRIPTION_MAX_CHARS:
        _fail(where, f"deprecated.reason must be text of up to {DESCRIPTION_MAX_CHARS} characters.")
    replacement = raw["replacement"]
    if replacement is not None:
        replacement = _plugin_id(replacement, where, "deprecated.replacement")
    return {"reason": reason, "replacement": replacement}


def _description(raw, where):
    if raw is None:
        return None
    if not isinstance(raw, str) or len(raw.strip()) > DESCRIPTION_MAX_CHARS:
        _fail(where, f"description must be text of up to {DESCRIPTION_MAX_CHARS} characters.")
    return raw


def _manifest_rules(raw, where):
    """Campos que seguem as regras do manifesto: `ManifestError` vira erro do índice."""
    try:
        if not isinstance(raw["requires_getbrolls"], str):
            raise ManifestError(f'requires_getbrolls must be a range like "{RANGE_EXAMPLE}".')
        satisfies("0.0.0", raw["requires_getbrolls"])
        rules = {
            "permissions": validate_permissions(where, raw["permissions"]),
            "requires": validate_requires(where, raw["requires"]),
            "platforms": None if raw["platforms"] is None else validate_platforms(where, raw["platforms"]),
            "license": validate_license(where, raw["license"]),
        }
    except ManifestError as exc:
        problem = str(exc).removeprefix(f"Plugin {where}: ")
    else:
        return rules
    _fail(where, problem)


def _index_schema():
    """O valor do campo `schema` do índice desta versão: `getbrolls.marketplace_index/<N>` do schema."""
    return versioning.schema_name(FAMILY, schemas.version(FAMILY))


def _entry_api_floor():
    """O menor `sdk_api` que uma entrada pode declarar: o `minimum` que o schema publicado fixa."""
    return schemas.load(FAMILY)["properties"]["plugins"]["items"]["properties"]["sdk_api"]["minimum"]


def validate_entry(raw: object, where: str) -> dict:
    """Uma entrada de `plugins[]` validada e normalizada, com as chaves na ordem de `ENTRY_KEYS`.

    `where` nomeia a entrada nas mensagens (`Index <where>: ...`)."""
    _exact_keys(where, "the entry", raw, ENTRY_KEYS)
    assert isinstance(raw, dict)  # noqa: S101  # _exact_keys já recusou o que não é objeto
    ident = _plugin_id(raw["id"], where)
    if not isinstance(raw["version"], str) or not VERSION_RE.fullmatch(raw["version"]):
        _fail(where, "version must be X.Y.Z.")
    if raw["tier"] not in TIERS:
        _fail(where, f"tier must be one of: {', '.join(TIERS)}.")
    if not isinstance(raw["content_sha256"], str) or not SHA256_RE.fullmatch(raw["content_sha256"]):
        _fail(where, "content_sha256 must have 64 lowercase hexadecimal characters.")
    floor = _entry_api_floor()
    if type(raw["sdk_api"]) is not int or raw["sdk_api"] < floor:
        _fail(where, f"sdk_api must be a whole number of {floor} or more.")
    if raw["attestation"] is not None:
        _fail(where, "attestation must be null in this version (the signature is left for a future version).")
    if type(raw["yanked"]) is not bool:
        _fail(where, "yanked must be true or false.")
    rules = _manifest_rules(raw, where)
    return {
        "id": ident,
        "version": raw["version"],
        "description": _description(raw["description"], where),
        "tier": raw["tier"],
        "source": _source(raw["source"], where),
        "content_sha256": raw["content_sha256"],
        "sdk_api": raw["sdk_api"],
        "requires_getbrolls": raw["requires_getbrolls"],
        "permissions": rules["permissions"],
        "contributes": _contributes(raw["contributes"], where),
        "requires": rules["requires"],
        "platforms": rules["platforms"],
        "license": rules["license"],
        "maintainers": _maintainers(raw["maintainers"], where),
        "attestation": None,
        "yanked": raw["yanked"],
        "deprecated": _deprecated(raw["deprecated"], where),
    }


def _renames(raw, ids, where):
    if not isinstance(raw, dict):
        _fail(where, "renames must be an object {old id: new id}.")
    for old, new in raw.items():
        _plugin_id(old, where, "renames (old id)")
        _plugin_id(new, where, f"renames.{old}")
        if old in ids:
            _fail(where, f"renames.{old}: the old id is still an entry in plugins.")
    for old in raw:
        seen, current = {old}, raw[old]
        while current in raw:
            if current in seen:
                _fail(where, f"renames has a cycle that goes through {old}.")
            seen.add(current)
            current = raw[current]
        if current not in ids:
            _fail(where, f"renames.{old} points to {current}, which is not in plugins.")
    return dict(raw)


def _read_entry(item, position, name):
    """`(entrada validada, None)`, ou `(None, linha de incompatible)` quando esta versão não entende a entrada."""
    label = item.get("id") if isinstance(item, dict) and isinstance(item.get("id"), str) else None
    where = f"{name}/plugins[{position}]" + (f" ({label[:40]})" if label else "")
    try:
        return validate_entry(item, where), None
    except MarketplaceIndexError as exc:
        readable = label if label is not None and NAME_RE.fullmatch(label) else None
        said = plain_line(str(exc).removeprefix(f"Index {where}: "), limit=DETAIL_MAX_CHARS * 4)
        # O motivo cita texto do índice (chave, URL com credencial): sai pelo redator de toda mensagem.
        reason = plain_line(redact(said, limit=None), limit=DETAIL_MAX_CHARS)
        return None, {"position": position, "id": readable, "reason": reason}


def _read_plugins(plugins, name):
    """`(entradas válidas, incompatíveis)` de `plugins`; um id lido duas vezes, válido ou não, é duplicado."""
    entries, incompatible = [], []
    seen_ids: set[str] = set()  # every readable id, valid or not: a plugin listed twice is one id twice
    for position, item in enumerate(plugins):
        valid, odd = _read_entry(item, position, name)
        entry_id = valid["id"] if valid is not None else (odd or {}).get("id")
        if entry_id is not None:
            if entry_id in seen_ids:
                _fail(name, f"the id {entry_id} appears more than once in plugins.")
            seen_ids.add(entry_id)
        if valid is None:
            incompatible.append(odd)
        else:
            entries.append(valid)
    return entries, incompatible


def validate_index(raw: object) -> dict:
    """Índice validado e normalizado: topo estrito, ids únicos, `renames` sem ciclo e com alvo presente."""
    if not isinstance(raw, dict):
        raise MarketplaceIndexError("Index: the file must be a JSON object.")
    missing = [key for key in TOP_LEVEL_REQUIRED if key not in raw]
    if missing:
        raise MarketplaceIndexError(f"Index: missing {', '.join(missing)} at the top level.")
    versioning.read_schema(
        raw,
        FAMILY,
        supported=schemas.version(FAMILY),
        label=INDEX_NAME,
        invalid=lambda: MarketplaceIndexError(f"Index: schema must be {_index_schema()!r}."),
    )
    name = validate_marketplace_name(raw["name"])
    description = _description(raw.get("description"), name)
    if "metadata" in raw and not isinstance(raw["metadata"], dict):
        _fail(name, "metadata must be a JSON object (the core does not read its content).")
    plugins = raw["plugins"]
    if not isinstance(plugins, list) or len(plugins) > PLUGINS_MAX:
        _fail(name, f"plugins must be a list of up to {PLUGINS_MAX} entries.")
    entries, incompatible = _read_plugins(plugins, name)
    known = {entry["id"] for entry in entries} | {row["id"] for row in incompatible if row["id"]}
    result = {
        "schema": _index_schema(),
        "name": name,
        "description": description,
        "plugins": entries,
        "incompatible": incompatible,
        "renames": _renames(raw["renames"], known, name),
    }
    if "metadata" in raw:
        result["metadata"] = raw["metadata"]
    return result


def entry_from_manifest(
    manifest: dict, *, source: dict, content_sha256: str, tier: str, maintainers: list[str]
) -> dict:
    """A entrada do índice para um manifesto normalizado (`manifest.read_manifest`).

    `source` é `{"repo", "commit"}` e, opcionais, `"ref"` e `"subdir"`; `content_sha256`
    é o de `install.content_digest`. Sai validada, com as chaves na ordem de
    `ENTRY_KEYS`: o mesmo manifesto gera sempre os mesmos bytes."""
    unknown = set(source) - set(SOURCE_KEYS)
    if unknown:
        raise MarketplaceIndexError(f"source: unknown key {', '.join(sorted(unknown))}.")
    raw = {
        "id": manifest["id"],
        "version": manifest["version"],
        "description": manifest.get("description"),
        "tier": tier,
        "source": {
            "type": source.get("type", "git"),
            "repo": source.get("repo"),
            "ref": source.get("ref"),
            "commit": source.get("commit"),
            "subdir": source.get("subdir"),
        },
        "content_sha256": content_sha256,
        "sdk_api": manifest["sdk_api"],
        "requires_getbrolls": manifest["requires_getbrolls"],
        "permissions": manifest["permissions"],
        "contributes": kinds.contributed(manifest["contributes"]),
        "requires": manifest["requires"],
        "platforms": manifest.get("platforms"),
        "license": manifest.get("license"),
        "maintainers": list(maintainers),
        "attestation": None,
        "yanked": False,
        "deprecated": None,
    }
    return validate_entry(raw, str(manifest["id"]))


def _manifest_view(manifest):
    """Os campos comparáveis do manifesto normalizado, na forma em que a entrada os guarda."""
    return {
        "id": manifest.get("id"),
        "version": manifest.get("version"),
        "description": manifest.get("description"),
        "sdk_api": manifest.get("sdk_api"),
        "requires_getbrolls": manifest.get("requires_getbrolls"),
        "permissions": manifest.get("permissions"),
        "contributes": kinds.contributed(manifest.get("contributes") or {}),
        "requires": manifest.get("requires"),
        "platforms": manifest.get("platforms"),
        "license": manifest.get("license"),
    }


def _differences(entry, manifest, fields):
    view = _manifest_view(manifest)
    found = []
    for field in fields:
        if entry.get(field) != view[field]:
            detail = f"{field}: index {json.dumps(entry.get(field), ensure_ascii=False)}, manifest " + json.dumps(
                view[field], ensure_ascii=False
            )
            found.append(detail if len(detail) <= DETAIL_MAX_CHARS else detail[: DETAIL_MAX_CHARS - 3] + "...")
    return found


def manifest_mismatches(entry: dict, manifest: dict) -> list[str]:
    """Campos de `MISMATCH_FIELDS` em que a entrada e o manifesto divergem (`[]` quando batem).

    Cada item começa pelo nome do campo (`"permissions: index …, manifest …"`).
    Qualquer item aqui recusa o install pelo marketplace."""
    return _differences(entry, manifest, MISMATCH_FIELDS)


def manifest_warnings(entry: dict, manifest: dict) -> list[str]:
    """Divergências que só viram aviso (`WARNING_FIELDS`: a `description`)."""
    return _differences(entry, manifest, WARNING_FIELDS)


def parse_plugin_ref(text: str) -> tuple[str, str]:
    """`"<id>@<marketplace>"` → `(id, marketplace)`; forma inválida é `UsageError`."""
    if not isinstance(text, str) or text.count("@") != 1:
        raise UsageError(f"Use <id>@<marketplace> (example: demo@example); got {str(text)[:80]!r}.")
    plugin_id, _, name = text.partition("@")
    if not NAME_RE.fullmatch(plugin_id) or not MARKETPLACE_NAME_RE.fullmatch(name):
        raise UsageError(f"Use <id>@<marketplace> (example: demo@example); got {text[:80]!r}.")
    if name in RESERVED_MARKETPLACE_NAMES:
        raise UsageError(f"{name} is the Claude Code plugin marketplace, not a getbrolls index.")
    return plugin_id, name


def resolve_rename(index: dict, plugin_id: str) -> str | None:
    """Id atual de um plugin renomeado (seguindo a cadeia de `renames`), ou `None` se não foi renomeado."""
    renames = index.get("renames") or {}
    if plugin_id not in renames:
        return None
    current, seen = plugin_id, set()
    while current in renames and current not in seen:
        seen.add(current)
        current = renames[current]
    return current
