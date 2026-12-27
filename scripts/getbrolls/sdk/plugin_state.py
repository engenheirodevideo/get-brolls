"""The `plugins.json` file (`$GB_HOME/plugins.json`): pins, last pins and origins of the installed plugins.

It reads with the usual limits and checks (`json_read`, schema version, the `plugins_state` schema) and writes
by atomic replacement. It decides nothing about the plugin's content; that belongs to `plugin_digest` and `loader`.
`loader` re-exports `read_state`, `write_state` and `state_path`.
"""

import errno
import json

from .. import _paths, effects, json_read, versioning
from . import jsonschema, schemas


def state_path():
    """`$GB_HOME/plugins.json`: pins, last pins and origins."""
    return _paths.gb_home() / "plugins.json"


def _valid_pin(entry):
    return isinstance(entry, dict) and isinstance(entry.get("sha256"), str) and isinstance(entry.get("version"), str)


# Optional keys of the origin written in `sources.<id>`, all `str` or `null`: the
# ref and the subfolder of a git repository and, for an install from a marketplace, the
# marketplace's name, the tier of the entry and the commit of the index that was used.
ORIGIN_OPTIONAL_KEYS = ("ref", "subdir", "marketplace", "tier", "index_commit")


def _valid_origin(entry):
    return (
        isinstance(entry, dict)
        and isinstance(entry.get("source"), str)
        and all(entry.get(key) is None or isinstance(entry.get(key), str) for key in ("commit", *ORIGIN_OPTIONAL_KEYS))
    )


def _valid_map(value, valid_entry):
    """Is `value` a dict whose entries all pass `valid_entry`?"""
    return isinstance(value, dict) and all(valid_entry(entry) for entry in value.values())


def _valid_state(data):
    """`enabled` is required; `last_pins` (the pin kept by `disable`) and `sources`
    (origin/commit written by `plugins install`) are optional: a plugins.json from
    before those versions is still valid without them."""
    return (
        _valid_map(data.get("enabled"), _valid_pin)
        and _valid_map(data.get("last_pins", {}), _valid_pin)
        and _valid_map(data.get("sources", {}), _valid_origin)
    )


# Family of the `schema` field of plugins.json (`getbrolls.plugins/<N>`); the schema is `plugins_state`.
STATE_FAMILY = "plugins"
STATE_SCHEMA = "plugins_state"
# Read limit of plugins.json: the pins and the per-file map of each plugin fit easily in 4 MiB,
# below the default limit of `json_read` (the worst case of memory goes down with it).
STATE_MAX_BYTES = 4 * 1024 * 1024


def read_state():
    """`plugins.json` as a dict (`{"enabled": {}}` without a file); invalid content becomes `ValueError`.

    A missing `schema` counts as 1 (the plugins.json from before the field); a newer version is refused with the
    standard sentence, without touching the file; the document goes through the checks in the code and the schema.
    A file that cannot be read (no permission, disk) and a folder, FIFO or device in its place are
    `OSError` (IO_ERROR): the file may be right, and the refusal does not tell anyone to delete it."""
    path = state_path()
    if not _paths.strict_exists(path):
        return {"enabled": {}}
    try:
        data = json_read.read(path, max_bytes=STATE_MAX_BYTES)
    except json_read.JsonReadError as exc:
        if exc.reason == "not_regular":
            raise OSError(errno.EINVAL, "not a regular file", str(path)) from None
        data = None
    shown = _paths.gb_home_label(path) or str(path)
    invalid = f"plugins.json is not valid at {shown}. Fix or delete the file to start again without plugins."
    if isinstance(data, dict):
        version = versioning.read_schema(
            data, STATE_FAMILY, schemas.version(STATE_SCHEMA), label="plugins.json", invalid=invalid
        )
        current = dict(data)  # in memory, the default of the missing field; the file does not change
        current.setdefault(versioning.SCHEMA_FIELD, versioning.schema_name(STATE_FAMILY, version))
        if _valid_state(data) and not jsonschema.errors(current, schemas.load(STATE_SCHEMA)):
            return data
    raise ValueError(invalid)


def write_state(data):
    """Write `plugins.json` (atomic replacement), creating `$GB_HOME` if needed, with the schema version."""
    effects.mkdir(_paths.gb_home(), parents=True, exist_ok=True)
    stamped = versioning.stamp_schema(data, STATE_FAMILY, schemas.version(STATE_SCHEMA))
    text = json.dumps(stamped, ensure_ascii=False, indent=2) + "\n"
    effects.write_atomic(state_path(), text, unique=True, ours=True)
