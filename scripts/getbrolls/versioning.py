"""Tolerant reading of the `schema_version` of the JSON files that getbrolls writes.

One rule for the families that already existed: a missing field counts as 1 (a file written
before the field existed); an integer greater than the supported one is refused with a standard
sentence, so that the person updates instead of losing data; any other value (text,
`True`, `1.0`, zero or negative) is invalid. Every new write declares the version.

The data families created from 2.6 on (project, analysis, client, recipe) declare the version
in a single self-describing field: `"schema": "getbrolls.<family>/<N>"`.
`read_schema` and `stamp_schema` do the same job for that form, with the same rule
(missing = 1, greater than the supported one refused with the standard sentence).
Leaf module: it imports nothing from getbrolls.
"""

import re
from collections.abc import Callable

FIELD = "schema_version"
SCHEMA_FIELD = "schema"
FIRST_VERSION = 1  # the first version, the one that counts when the field is missing
_SCHEMA = re.compile(r"getbrolls\.([a-z][a-z0-9_]*)/([1-9][0-9]*)")


def read_version(data: dict, label: str, supported: int, invalid: str | None = None) -> int:
    """The version declared in `data` (missing = 1); `ValueError` when it cannot be read.

    `label` names the file in the newer-version sentence. `invalid` replaces the default
    message for an invalid value, for code that already has its own message for an
    incompatible file; the newer-version sentence is always the same.
    """
    if FIELD not in data:
        return FIRST_VERSION
    value = data[FIELD]
    # `type(...) is int`: `True == 1` and `1.0 == 1` must not pass for the integer 1.
    if type(value) is not int or value < 1:
        raise ValueError(
            invalid or f"{label} is not compatible: {FIELD} must be a whole number of 1 or more (got {value!r})."
        )
    if value > supported:
        raise ValueError(
            f"{label} was written by a newer version of getbrolls ({FIELD} {value}); update before you continue."
        )
    return value


def stamp(data: dict, version: int) -> dict:
    """A shallow copy of `data` with `schema_version` = `version` as the first key."""
    return {FIELD: version, **{k: v for k, v in data.items() if k != FIELD}}


def schema_name(family: str, version: int) -> str:
    """The value of the `schema` field of a family: `getbrolls.<family>/<version>`."""
    return f"getbrolls.{family}/{version}"


def read_schema(
    data: dict,
    family: str,
    supported: int,
    label: str | None = None,
    invalid: str | Callable[[], Exception] | None = None,
) -> int:
    """The version of `data` by the `schema` field of the family `family` (missing = 1).

    A value that is not `getbrolls.<family>/<N>` (text of another family, `N` with a leading
    zero, a bare number) is invalid: `ValueError` with the standard sentence, with the text
    `invalid` or, when `invalid` is a function, the exception that it returns (code that reads a
    whole registry puts its own message there without comparing text). `N` greater than
    `supported` is always a `ValueError` with the newer-version sentence of `schema_version`.
    `label` names the file.
    """
    label = label or f"getbrolls.{family}"
    if SCHEMA_FIELD not in data:
        return FIRST_VERSION
    value = data[SCHEMA_FIELD]
    found = _SCHEMA.fullmatch(value) if isinstance(value, str) else None
    if found is None or found.group(1) != family:
        if callable(invalid):
            raise invalid()
        raise ValueError(
            invalid
            or f"{label} is not compatible: {SCHEMA_FIELD} must be {schema_name(family, FIRST_VERSION)!r} "
            f"or a later version of the same family (got {value!r})."
        )
    version = int(found.group(2))
    if version > supported:
        raise ValueError(
            f"{label} was written by a newer version of getbrolls ({SCHEMA_FIELD} {value}); update before you continue."
        )
    return version


def stamp_schema(data: dict, family: str, version: int) -> dict:
    """A shallow copy of `data` with `schema` = `getbrolls.<family>/<version>` as the first key."""
    return {SCHEMA_FIELD: schema_name(family, version), **{k: v for k, v in data.items() if k != SCHEMA_FIELD}}
