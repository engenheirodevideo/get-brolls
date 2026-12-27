"""Reading and validation of `getbrolls-plugin.json`.

The manifest is the source of truth that `plugins list`, `plugins check` and the CLI read WITHOUT
running plugin code: everything that the plugin contributes must be declared here.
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
# Kinds of `contributes`. This version loads the first seven (`environments` only from an official plugin);
# the others are reserved names: `analyzers`, `templates` (step templates), `styles`, and `recipes`, `rules`,
# `hooks`, `catalogs` and `eval_rubrics`.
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
# Old kinds that were removed: each one refuses with the new name (no alias).
RETIRED_KINDS = {
    "engines": "contributes.environments",
    "brief_templates": "contributes.templates",
    "roteiro_templates": "contributes.templates",
    "themes": "contributes.styles",
    "capturers": "contributes.environments (the capture now belongs to the bridge plugin)",
}
# Kinds that this version of the SDK can load; the others are left for future versions.
SUPPORTED_KINDS = SUPPORTED_PLURAL
OFFICIAL_ONLY_KINDS = tuple(plural(kind) for kind in OFFICIAL_ONLY_SINGULAR)
RESERVED_KIND = "contributes.{kind} is reserved for official plugins in this version."
# Top-level fields of `sdk_api` 1, frozen: a new field only inside `metadata` or
# with a new `sdk_api`. A field outside this list is still an error.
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
# Top-level fields reserved for future versions: missing or `{}`, never with content.
FUTURE_FIELDS = ("schema", "signed_fields")
# Keys of `permissions`, also frozen in `sdk_api` 1.
PERMISSION_KEYS = ("network", "env", "paths", "project_write")
# Keys of `permissions` that were removed in this version: they refuse with the reason, even when empty (no alias).
RETIRED_PERMISSIONS = {
    "host_paths": "a plugin cannot ask for folders of the computer in this version; remove the key `host_paths`.",
    "run": "the core does not run programs for a plugin in this version; remove the key `run`.",
}
# Areas of the project that a plugin can ask to write to (`permissions.project_write`).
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
# Each version number has at most 9 digits: the `int()` of a huge number (more than 4300 digits) is a
# Python `ValueError`, not a `ManifestError`, and one manifest must not bring down the loading of the others.
_VERSION_NUMBER = r"\d{1,9}"
_VERSION_CLAUSE = rf"(?:>=|<=|==|>|<){_VERSION_NUMBER}(?:\.{_VERSION_NUMBER}){{0,2}}"
# Python requirement: the distribution name, optional extras and clauses in the same
# grammar as `requires_getbrolls` (without markers, URLs or paths).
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
# Limit of the release line of this version: the next minor (`2.6.x` -> `"2.7"`). A plugin is only compatible if
# the range in `requires_getbrolls` has an upper bound that closes at or before it; `>=2.6,<3` would accept 2.7
# and later, made for another SDK, and is refused (`line_problem`).
LINE_CEILING = f"{_MAJOR}.{_MINOR + 1}"
# The range that `plugins --action new` writes and that the messages give as an example.
RANGE_EXAMPLE = f">={_MAJOR}.{_MINOR},<{LINE_CEILING}"


class ManifestError(ValueError):
    """A manifest that is missing, unreadable or out of format; the message says what to fix."""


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
    """A root of `permissions.paths`: a specific FOLDER, absolute (POSIX `/...` or
    Windows `C:\\...`, checked without depending on the system where the manifest is read)
    or `~/...`; never with `..`.

    Refuses a root that is too broad, which would make the declaration meaningless: the root
    of the system (`/`, `\\`), the root of a drive (`C:\\`, `C:/`, `C:`), `~` alone
    (`~`, `~/`, `~/.`) and the home folder itself written in full, because the whole `~`
    covers `~/.ssh` and `~/.getbrolls/plugin-data/<other plugin>`.
    """
    if not isinstance(raw, str) or not raw.strip() or "\0" in raw or len(raw) > PATH_MAX_CHARS:
        return False
    if raw.startswith("~"):
        return _home_root_ok(raw)
    return _absolute_root_ok(raw)


def _home_root_ok(raw):
    """`~/folder`: never `~` alone, `~/`, `~/.`, `~other` or a path with `..`."""
    if not raw.startswith(("~/", "~\\")):
        return False  # `~` alone or `~other`
    parts = [part for part in _SEPARATORS_RE.split(raw[2:]) if part not in ("", ".")]
    return bool(parts) and ".." not in parts


def _absolute_root_ok(raw):
    """An absolute folder (POSIX or Windows) that is not the root of the system or of a drive,
    has no `..` and is not the home folder itself."""
    posix, windows = PurePosixPath(raw), PureWindowsPath(raw)
    if windows.drive and not windows.root:
        return False  # `C:` / `C:folder`: relative to the current folder of the drive
    if not (posix.is_absolute() or windows.is_absolute()):
        return False
    if ".." in posix.parts or ".." in windows.parts:
        return False
    # Root of the system or of a drive: only the anchor, no folder inside it.
    if not [part for part in _SEPARATORS_RE.split(raw[len(windows.anchor) :]) if part not in ("", ".")]:
        return False
    return not _is_home(raw)


def validate_permissions(where: str, raw: object) -> dict:
    """`permissions` validated and normalized, with the four keys always present.

    `where` goes at the start of the message (`Plugin <where>: ...`); the index of a
    marketplace uses the same rule for the entry of each plugin."""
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
    """The rule of a list of texts in the manifest: the format of each item, the limit and the hint of the error."""

    pattern: re.Pattern[str]
    limit: int
    hint: str


def _unique_strings(where, field, raw, rule):
    """A list of unique texts that match `rule.pattern`, with at most `rule.limit` items."""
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
    """`requires` validated: `{"python": [], "binaries": [], "runtimes": {}, "services": []}`.

    An unknown key is an error. `python` has distribution requirements (`name[extras]>=X.Y`),
    `binaries` has names of executables (never a path), `runtimes` is `{name: version range}` and
    `services` has names for information only (`postgres`)."""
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
    """Distribution name of an already validated requirement: `"psycopg[binary]>=3.1"` → `"psycopg"`."""
    return requirement_parts(req)[0]


def requirement_parts(req: str) -> tuple[str, str | None]:
    """`(name, range or None)` of a requirement already validated: `"psycopg[binary]>=3.1"` → `("psycopg", ">=3.1")`."""
    match = REQUIREMENT_RE.fullmatch(req)
    if match is None:
        raise ManifestError(f"the requirement {req!r} is not valid.")
    return match["name"], match["spec"]


def validate_platforms(where: str, raw: object) -> list[str]:
    """`platforms` validated, in the canonical order (`darwin`, `linux`, `windows`)."""
    if (
        not isinstance(raw, list)
        or not raw
        or any(not isinstance(item, str) or item not in PLATFORMS for item in raw)
        or len(set(raw)) != len(raw)
    ):
        _fail(where, f"platforms must be a non-empty list, without repetition, of: {', '.join(PLATFORMS)}.")
    return [name for name in PLATFORMS if name in raw]


def current_platform() -> str:
    """Name of the platform in the vocabulary of `platforms`: `darwin`, `linux`, `windows`
    (or the raw `sys.platform`, on a system outside these three)."""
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
    """`license` (an SPDX identifier or a short expression, such as `Apache-2.0 OR BSD-3-Clause`) or `None`."""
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
    """Optional top-level fields, normalized; `metadata` is checked and discarded."""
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
    """The sentence that refuses an id reserved for getbrolls or an official plugin, with the list of reserved ids."""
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


# Limit of the manifest: it is read again at every command, for every plugin in the folder.
# A huge file, or one with absurd nesting, becomes `invalid` in that row, never
# an INTERNAL_ERROR of `plugins list`/`doctor`/`x --list`.
MANIFEST_MAX_BYTES = 64 * 1024


class _RepeatedKeyError(ValueError):
    """A repeated key in an object of the manifest (`json` would keep only the last one)."""


def _no_duplicates(pairs):
    seen = {}
    for key, value in pairs:
        if key in seen:
            raise _RepeatedKeyError(key[:80])
        seen[key] = value
    return seen


class _ConstantError(ValueError):
    """`NaN`, `Infinity` or `-Infinity` in the manifest: Python's `json` accepts them, JSON does not."""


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
    """Read and validate the `getbrolls-plugin.json` of `folder`; return the normalized manifest.

    With `require_folder_match`, the `id` must be the name of the folder (an installed plugin);
    `plugins check` passes `False` to check any folder. `official=True` is the only way in for the
    official origin (only `sdk/official.py` passes it): it accepts an official id and
    `contributes.environments`, which every other origin refuses."""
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
    """Check the manifest of this version's `sdk_api` against `schemas/plugin_manifest.schema.json`.

    It runs after the checks in the code, which give the messages. A manifest of another `sdk_api` does
    not go through here: it is read and becomes incompatible (`compatibility_problem`), the usual refusal.
    Without the data folder, the plugin is invalid with the reason; it never runs without the check."""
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
    """`[(operator, version as a tuple)]` of `spec`; an invalid spec becomes a `ManifestError`."""
    parsed = [CLAUSE_RE.fullmatch(clause) for clause in spec.split(",")]
    if any(m is None for m in parsed):
        raise ManifestError(f'requires_getbrolls is not valid: {spec!r}; use clauses such as "{RANGE_EXAMPLE}".')
    return [(m[1], _as_tuple(m[2])) for m in parsed if m]


def satisfies(version: str, spec: str) -> bool:
    """Whether `version` satisfies `spec` (clauses such as `">=2.6,<2.7"`); an invalid spec is a `ManifestError`."""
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
    """Why the range `spec` goes past the line of this version (no upper bound up to `LINE_CEILING`), or `None`.

    `<2.7`, `<=2.6.9` and `==2.6.3` are valid; `<3`, `<=2.7`, `<2.7.1` and a range without an upper bound are not.
    An invalid spec becomes a `ManifestError`."""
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
    """Why the plugin does not run here (`sdk_api`, line, `requires_getbrolls` or `platforms`), or `None`.

    The line (`line_problem`) is checked for the installed version, not for `version`."""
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
