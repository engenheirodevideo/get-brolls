"""Schema of the export plan in two modes: the published one (open) and the strict one of the tests.

The published `schemas/export_plan.schema.json` leaves the objects that can grow open
for whoever consumes the plan. The core tests check the output against a closed variant,
derived here: every object with `properties` gets `additionalProperties: false` and
requires all its fields. So a new field in the core only passes with the schema updated,
and a field that disappears from the output is caught even when it is not in `required`.
"""

import copy
import json

from _paths import ROOT

EXPORT_PLAN_SCHEMA = ROOT / "schemas" / "export_plan.schema.json"
EXAMPLE_PLAN = ROOT / "examples" / "plans" / "reels.plan.json"


def published():
    return json.loads(EXPORT_PLAN_SCHEMA.read_text(encoding="utf-8"))


def _close(node):
    if not isinstance(node, dict):
        return
    if "properties" in node:
        node.setdefault("additionalProperties", False)
        node["required"] = list(node["properties"])
    for sub in (node.get("properties") or {}).values():
        _close(sub)
    _close(node.get("items"))
    _close(node.get("additionalProperties"))


def close(schema):
    """Closed copy of any published schema, by the same rule as `strict`."""
    closed = copy.deepcopy(schema)
    _close(closed)
    return closed


def strict(schema=None):
    """Closed copy of the schema: what the core writes must match it.

    `plan_version` is pinned to `3` here (the published schema only requires `>= 3`,
    informative for the exporter): the core always writes `3` today, and the strict
    variant still catches a different value written by mistake.
    """
    closed = copy.deepcopy(published() if schema is None else schema)
    _close(closed)
    closed["properties"]["plan_version"] = {"const": 3}
    return closed


def example_plan():
    return json.loads(EXAMPLE_PLAN.read_text(encoding="utf-8"))
