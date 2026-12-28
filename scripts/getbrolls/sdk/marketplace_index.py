"""Index of a plugin marketplace (`getbrolls-marketplace.json`): format and validator.

The index lives at the root of the marketplace repository and is read at the pinned commit
(never at the tip). This module is the authority on the format: the schema published in
`schemas/marketplace_index.schema.json` describes the same thing for whoever builds the
index, and a test keeps the two in agreement. The validator goes beyond the schema:
unique ids, `renames` without a cycle, a readable `requires_getbrolls` range and the
same rules for `permissions`, `requires`, `platforms` and `license` as the manifest.

The schema is the form that the author of the index writes (strict). Reading is tolerant: an unknown
key at the top level is ignored, and an entry that this version does not understand (a new key or
extension type, a reserved id) is left out in `incompatible`, without bringing the others down. The version
lives in `"schema": "getbrolls.marketplace_index/<N>"`; an `N` above the supported one is refused
with the standard sentence for a newer version.

Only reads data; nothing here talks to the network or runs git.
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
# Tiers that can go into a batch update (a community plugin is always updated by id).
BATCH_TIERS = ("official", "verified")
MARKETPLACE_NAME_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?")
# `engenheirodevideo` is the name of the Claude Code plugin marketplace: a getbrolls plugin
# index with the same name would confuse whoever reads `install --id x@<name>`.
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
# Fields that must be equal in the entry and in the materialized manifest (otherwise, it is refused).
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
# Fields where a difference only becomes a warning.
WARNING_FIELDS = ("description",)


class MarketplaceIndexError(ValueError):
    """Marketplace index that is unreadable or outside the format; the message says where."""


def _refused(reason, exc, **fields):
    """Record the refusal (`marketplace_index_refused`, with `reason` and the error's `error_code`) and return `exc`."""
    return logs.refusal(_log, "marketplace_index_refused", exc, reason=reason, **fields)


def _fail(where, message) -> NoReturn:
    raise MarketplaceIndexError(f"Index {where}: {message}")


def _depth(value):
    """Nesting depth of `value` (scalar = 0), without recursion."""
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
    """`getbrolls-marketplace.json` in bytes → validated and normalized index.

    Refuses a file over `INDEX_MAX_BYTES`, text that is not UTF-8, a repeated key,
    NaN/Infinity and nesting over `INDEX_MAX_DEPTH` before validating."""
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
        text = bytes(data).decode("utf-8-sig")  # with or without the BOM of a Windows editor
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
    except MarketplaceIndexError as exc:  # repeated key or NaN: `_no_duplicates` and `_no_constant`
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
    """`name` as it came, if it is an accepted marketplace name (and not a reserved one)."""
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
        # An official plugin only comes from the getbrolls installation: no index, of any tier, announces its id.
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
    """`source.repo` of an entry: `https://…` without credential, query or fragment,
    `git@host:path` or `"."` (the marketplace repository itself).

    An absolute path, `file://`, `ext::`, `http://` and any other transport are
    refused in every index."""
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
    """The same rule as the CLI's `--source` (`git_source.validate_url`), plus the size limit."""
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
    """Fields that follow the rules of the manifest: `ManifestError` becomes an index error."""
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
    """The value of the index's `schema` field in this version: `getbrolls.marketplace_index/<N>`, from the schema."""
    return versioning.schema_name(FAMILY, schemas.version(FAMILY))


def _entry_api_floor():
    """The lowest `sdk_api` that an entry can declare: the `minimum` that the published schema sets."""
    return schemas.load(FAMILY)["properties"]["plugins"]["items"]["properties"]["sdk_api"]["minimum"]


def validate_entry(raw: object, where: str) -> dict:
    """One entry of `plugins[]`, validated and normalized, with the keys in the order of `ENTRY_KEYS`.

    `where` names the entry in the messages (`Index <where>: ...`)."""
    _exact_keys(where, "the entry", raw, ENTRY_KEYS)
    assert isinstance(raw, dict)  # noqa: S101  # _exact_keys already refused what is not an object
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
    """`(validated entry, None)`, or `(None, incompatible row)` when this version does not understand the entry."""
    label = item.get("id") if isinstance(item, dict) and isinstance(item.get("id"), str) else None
    where = f"{name}/plugins[{position}]" + (f" ({label[:40]})" if label else "")
    try:
        return validate_entry(item, where), None
    except MarketplaceIndexError as exc:
        readable = label if label is not None and NAME_RE.fullmatch(label) else None
        said = plain_line(str(exc).removeprefix(f"Index {where}: "), limit=DETAIL_MAX_CHARS * 4)
        # The reason quotes text of the index (a key, a URL with a credential): it goes through the messages' redactor.
        reason = plain_line(redact(said, limit=None), limit=DETAIL_MAX_CHARS)
        return None, {"position": position, "id": readable, "reason": reason}


def _read_plugins(plugins, name):
    """`(valid entries, incompatible ones)` of `plugins`; an id read twice, valid or not, is a duplicate."""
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
    """Validated and normalized index: required top-level keys, unique ids, `renames` with no cycle or absent target."""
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
    """The index entry for a normalized manifest (`manifest.read_manifest`).

    `source` is `{"repo", "commit"}` and, optionally, `"ref"` and `"subdir"`; `content_sha256`
    is the one from `install.content_digest`. It comes out validated, with the keys in the order of
    `ENTRY_KEYS`: the same manifest always gives the same bytes."""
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
    """The comparable fields of the normalized manifest, in the form in which the entry keeps them."""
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
    """Fields of `MISMATCH_FIELDS` where the entry and the manifest differ (`[]` when they match).

    Each item starts with the field name (`"permissions: index …, manifest …"`).
    Any item here refuses the install through the marketplace."""
    return _differences(entry, manifest, MISMATCH_FIELDS)


def manifest_warnings(entry: dict, manifest: dict) -> list[str]:
    """Differences that only become a warning (`WARNING_FIELDS`: the `description`)."""
    return _differences(entry, manifest, WARNING_FIELDS)


def parse_plugin_ref(text: str) -> tuple[str, str]:
    """`"<id>@<marketplace>"` → `(id, marketplace)`; an invalid form is `UsageError`."""
    if not isinstance(text, str) or text.count("@") != 1:
        raise UsageError(f"Use <id>@<marketplace> (example: demo@example); got {str(text)[:80]!r}.")
    plugin_id, _, name = text.partition("@")
    if not NAME_RE.fullmatch(plugin_id) or not MARKETPLACE_NAME_RE.fullmatch(name):
        raise UsageError(f"Use <id>@<marketplace> (example: demo@example); got {text[:80]!r}.")
    if name in RESERVED_MARKETPLACE_NAMES:
        raise UsageError(f"{name} is the Claude Code plugin marketplace, not a getbrolls index.")
    return plugin_id, name


def resolve_rename(index: dict, plugin_id: str) -> str | None:
    """Current id of a renamed plugin (following the `renames` chain), or `None` if it was not renamed."""
    renames = index.get("renames") or {}
    if plugin_id not in renames:
        return None
    current, seen = plugin_id, set()
    while current in renames and current not in seen:
        seen.add(current)
        current = renames[current]
    return current
