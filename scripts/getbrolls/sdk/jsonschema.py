"""Standard-library validator for the subset of JSON Schema that the SDK accepts.

The getbrolls runtime has no dependency at all; instead of pulling in `jsonschema`,
this module covers only the keywords in `SUPPORTED` and refuses the others:
validating by halves would be worse than refusing.
"""

import functools
import json
import re

SUPPORTED = frozenset(
    {
        "$schema",
        "$id",
        "$comment",
        "title",
        "description",
        "default",
        "type",
        "properties",
        "required",
        "enum",
        "const",
        "pattern",
        "minimum",
        "maximum",
        "minLength",
        "maxLength",
        "items",
        "minItems",
        "maxItems",
        "uniqueItems",
        "additionalProperties",
    }
)


class SchemaError(ValueError):
    """The schema uses something outside the supported subset."""


def check_schema(schema, path="#"):
    """Refuse (`SchemaError`) a keyword outside the supported subset."""
    if not isinstance(schema, dict):
        raise SchemaError(f"{path}: schema must be a JSON object")
    unknown = set(schema) - SUPPORTED
    if unknown:
        raise SchemaError(f"{path}: keyword outside the supported subset: {', '.join(sorted(unknown))}")
    for name, sub in (schema.get("properties") or {}).items():
        check_schema(sub, f"{path}/properties/{name}")
    if isinstance(schema.get("items"), dict):
        check_schema(schema["items"], f"{path}/items")
    if isinstance(schema.get("additionalProperties"), dict):
        check_schema(schema["additionalProperties"], f"{path}/additionalProperties")


_TYPE_CHECKS = {
    "integer": lambda value: type(value) is int,
    "number": lambda value: type(value) in (int, float),
    "boolean": lambda value: type(value) is bool,
    "null": lambda value: value is None,
    "string": lambda value: isinstance(value, str),
    "array": lambda value: isinstance(value, list),
    "object": lambda value: isinstance(value, dict),
}


def _is_type(value, name):
    check = _TYPE_CHECKS.get(name)
    return check(value) if check else False


def _same(a, b):
    """JSON equality: `True` is not `1` and `1.0` is not `1`."""
    return type(a) is type(b) and a == b


# An escaped character, a `[…]` class or a `$`: only the last one is the end of the text. A class that never closes
# goes to the end of the pattern, read once, and `re` refuses it.
_PATTERN_PARTS = re.compile(r"\\.|\[\^?\]?(?:\\.|[^\]\\])*+(?:\]|\\?\Z)|\$", re.DOTALL)


def ends_of_text(pattern):
    """`pattern` as JSON Schema reads it: `$` is only the end of the text; in Python it also matches before a `\\n`."""
    return _PATTERN_PARTS.sub(lambda part: r"\Z" if part[0] == "$" else part[0], pattern)


@functools.cache
def _compiled(pattern):
    return re.compile(ends_of_text(pattern))


def _check_scalar(value, schema, path):
    found = []
    if isinstance(value, str):
        if "pattern" in schema and not _compiled(schema["pattern"]).search(value):
            found.append(f"{path}: does not match the pattern {schema['pattern']}")
        if "minLength" in schema and len(value) < schema["minLength"]:
            found.append(f"{path}: shorter than {schema['minLength']} characters")
        if "maxLength" in schema and len(value) > schema["maxLength"]:
            found.append(f"{path}: longer than {schema['maxLength']} characters")
    if type(value) in (int, float):
        if "minimum" in schema and value < schema["minimum"]:
            found.append(f"{path}: less than {schema['minimum']}")
        if "maximum" in schema and value > schema["maximum"]:
            found.append(f"{path}: greater than {schema['maximum']}")
    return found


def _check_array(value, schema, path):
    found = []
    if "minItems" in schema and len(value) < schema["minItems"]:
        found.append(f"{path}: fewer than {schema['minItems']} items")
    if "maxItems" in schema and len(value) > schema["maxItems"]:
        found.append(f"{path}: more than {schema['maxItems']} items")
    if schema.get("uniqueItems"):
        seen = [json.dumps(v, sort_keys=True) for v in value]
        if len(seen) != len(set(seen)):
            found.append(f"{path}: has repeated items")
    if isinstance(schema.get("items"), dict):
        for index, item in enumerate(value):
            found += errors(item, schema["items"], f"{path}[{index}]")
    return found


def _check_object(value, schema, path):
    found = [f"{path}.{name}: required" for name in schema.get("required", []) if name not in value]
    props = schema.get("properties", {})
    extra = schema.get("additionalProperties", True)
    for name, sub in value.items():
        if name in props:
            found += errors(sub, props[name], f"{path}.{name}")
        elif extra is False:
            found.append(f"{path}.{name}: field not defined in the schema")
        elif isinstance(extra, dict):
            found += errors(sub, extra, f"{path}.{name}")
    return found


def errors(value, schema, path="$"):
    """List of problems; empty when `value` matches `schema`."""
    kind = schema.get("type")
    if kind is not None:
        kinds = kind if isinstance(kind, list) else [kind]
        if not any(_is_type(value, k) for k in kinds):
            return [f"{path}: expected {'|'.join(kinds)}"]
    found = []
    if "const" in schema and not _same(value, schema["const"]):
        found.append(f"{path}: must be {schema['const']!r}")
    if "enum" in schema and not any(_same(value, option) for option in schema["enum"]):
        found.append(f"{path}: value is not one of {schema['enum']}")
    found += _check_scalar(value, schema, path)
    if isinstance(value, list):
        found += _check_array(value, schema, path)
    if isinstance(value, dict):
        found += _check_object(value, schema, path)
    return found


def validate(value, schema, label="data"):
    """Raise `ValueError` with up to 5 problems when `value` does not follow `schema`."""
    problems = errors(value, schema)
    if problems:
        raise ValueError(f"{label} does not match the schema: " + "; ".join(problems[:5]))
