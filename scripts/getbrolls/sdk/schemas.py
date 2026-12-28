"""Registry of the core schemas: the name, the version field and the version, all read from the files.

The version of each family lives in the schema itself (`schemas/<name>.schema.json`), never in a literal in
the code: whoever writes or reads passes `version(name)` to `versioning`. The names come from the files of the
`schemas/` folder (no list by hand), and `version` is built on `load`, so it inherits the cache of `load`.
"""

import functools
import json
import re

from .. import _paths

_SUFFIX = ".schema.json"
_FAMILY = re.compile(r"getbrolls\.([a-z][a-z0-9_]*)/([1-9][0-9]*)")

# Field that carries the version of each schema. Two conventions written to disk live side by side in 2.6:
# `schema_version` (integer) and `schema` (`getbrolls.<family>/<N>`); the rest are fields that already existed.
VERSION_FIELD: dict[str, str] = {
    "analysis_index": "schema",
    "brief": "version",
    "candidate": "schema_version",
    "capabilities": "schema_version",
    "client": "schema",
    "clients": "schema",
    "components": "schema",
    "draft": "schema",
    "export_marker": "schema_version",
    "export_plan": "export_version",
    "handoff": "schema",
    "handoff_return": "schema",
    "instagram_summary": "schema_version",
    "library_index": "schema_version",
    "manifest": "schema_version",
    "markers": "schema",
    "marketplace_index": "schema",
    "marketplaces": "schema",
    "media": "schema",
    "pending_transaction": "schema_version",
    "plugin_manifest": "sdk_api",
    "plugins_state": "schema",
    "profile_toml": "schema_version",
    "project": "schema",
    "queue": "schema_version",
    "recipe": "schema",
    "recipe_lock": "schema",
    "references": "schema_version",
    "review_decisions": "templateVersion",
    "roteiro_state": "schema_version",
    "rules_block": "version",
    "runtime_marker": "schema",
    "scenes": "schema",
    "silence": "schema",
    "source_index": "schema_version",
    "speakers": "schema",
    "transcript": "schema",
    "trusted_profiles": "schema_version",
    "visual": "schema",
}

# Second pinned field of a schema: the format of the project layout and the format of the script's scene plan.
# Read like `version`; `plan_version` has no maximum (no exporter refusal depends on it): its version is the minimum.
SECONDARY_FIELDS: dict[str, tuple[str, ...]] = {
    "project": ("layout",),
    "export_plan": ("plan_version",),
}


def names() -> tuple[str, ...]:
    """The names of the published schemas, in alphabetical order, read from the files in `schemas/`."""
    try:
        entries = [entry.name for entry in (_paths.data_root() / "schemas").iterdir()]
    except OSError:
        raise _paths.DataRootError(
            f"The schemas data folder of getbrolls is missing. {_paths.data_repair_hint()}"
        ) from None
    return tuple(sorted(entry.removesuffix(_SUFFIX) for entry in entries if entry.endswith(_SUFFIX)))


def __getattr__(attr: str):
    # `NAMES` still exists for whoever imported it, but it is read from the files on access: importing the
    # module never touches the data folder (a broken installation still reaches `doctor`).
    if attr == "NAMES":
        return names()
    raise AttributeError(f"module {__name__!r} has no attribute {attr!r}")


@functools.cache
def load(name):
    """The schema `name` (one of `names()`) as a dict, read once per process."""
    if name not in names():
        raise ValueError(f"Unknown schema: {name}")
    return json.loads(_paths.data_path("schemas", f"{name}{_SUFFIX}").read_text(encoding="utf-8"))


def version_field(name: str) -> str:
    """The field that declares the version of the schema `name` (`schema_version`, `schema`, `version`…)."""
    try:
        return VERSION_FIELD[name]
    except KeyError:
        raise ValueError(f"Unknown schema: {name}") from None


def _whole(value) -> bool:
    return type(value) is int and value >= 1


def _declared(prop: dict) -> int | None:
    """The version that the property declares: `maximum`, else `const`, else the `N` of `getbrolls.<family>/N`."""
    if "maximum" in prop:
        return prop["maximum"] if _whole(prop["maximum"]) else None
    const = prop.get("const")
    if _whole(const):
        return const
    if isinstance(const, str):
        found = _FAMILY.fullmatch(const)
        return int(found.group(2)) if found else None
    options = prop.get("enum")
    if isinstance(options, list) and options and all(_whole(option) for option in options):
        return max(options)
    return None


def version(name: str, field: str | None = None) -> int:
    """The current version of `name`, read from the schema; `field` picks a second pinned field (`SECONDARY_FIELDS`)."""
    primary = version_field(name)
    secondary = SECONDARY_FIELDS.get(name, ())
    if field is None:
        field = primary
    elif field != primary and field not in secondary:
        raise ValueError(f"{name} does not have {field} as a version field")
    prop = load(name).get("properties", {}).get(field)
    found = _declared(prop) if isinstance(prop, dict) else None
    if found is None and field in secondary and isinstance(prop, dict) and "maximum" not in prop:
        # With no maximum and no single value, the current version is the `default` or, without it, the
        # minimum (the scene plan accepts any `plan_version` from the minimum up).
        floor = prop.get("default") if _whole(prop.get("default")) else prop.get("minimum")
        found = floor if _whole(floor) else None
    if found is None:
        raise ValueError(f"The schema {name} does not declare a readable version in {field}")
    return found
