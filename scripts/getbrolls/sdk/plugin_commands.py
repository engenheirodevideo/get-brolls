"""`getbrolls x`: commands that enabled plugins contribute, each one in the namespace of its plugin.

A plugin command only reads the project (through copies, by way of `CommandContext`) and returns a
JSON object; it never writes to the ledger. The only possible write is in `analysis/`, through the
API of the core (`ctx.analysis`), and only with `permissions.project_write: ["analysis"]` in the pin.
A plugin failure becomes `ValueError` with its id: exit 1 in the CLI, not an internal error.
"""

import json
import logging
import re
import time
from pathlib import Path

from .. import _paths, logs
from ..errors import UsageError
from . import guard, loader
from .contracts import NAME_RE, CommandContext
from .registry import get_registry

_log = logs.get("sdk")

ARG_KEY_RE = re.compile(r"[a-z][a-z0-9_]{0,31}")
# Limit of the result JSON, measured in the SAME form that the CLI really writes
# (`cli.py` prints with `indent=2, ensure_ascii=False`), not in the compact one: a
# narrow, deep nesting fits in a few KB when compact and explodes to GBs
# when indented (each level of depth multiplies the indentation of every
# line below it: O(depth × nodes), not linear). Only after the
# nesting is already limited by MAX_RESULT_DEPTH does this measure become cheap.
MAX_RESULT_BYTES = 1024 * 1024
# Limit of dict/list nesting in the result (levels). It works together with the size
# limit above: without it, a list of 1-element lists, 100_000 levels
# deep, fits in ~200 KB when compact (under the size limit) but becomes ~20 GB
# when indented: confirmed by filling the disk before this fix.
MAX_RESULT_DEPTH = 64


def listing():
    """Commands of the enabled plugins: the names come from the manifest, `help` from what each plugin registers.

    `help` exists only in the code of the plugin, so the enabled plugins are loaded, as in any command that uses
    them; no command runs. A plugin that does not load keeps its commands here, with `help` null.
    `capabilities --json` lists the same names from the manifest alone.
    """
    declared = [
        (row["id"], name)
        for row, _, manifest in loader.entries()
        if manifest and row["status"] == "enabled"
        for name in manifest["contributes"]["commands"]
    ]
    if not declared:
        return []
    registry = get_registry()
    rows = []
    for plugin_id, name in declared:
        spec = registry.command(plugin_id, name)
        rows.append(
            {
                "plugin": plugin_id,
                "command": name,
                "help": spec.help if spec else None,
                "run": _paths.cli_hint("x", plugin_id, name),
            }
        )
    return rows


def parse_pairs(pairs):
    """`--arg NAME=VALUE` (repeatable) → dict of text.

    It never echoes the raw pair or the value in the error messages: only the name, and only
    after it passed the validation (a-z, 0-9, _). An `--arg` without `=`, or
    with a name that is empty or outside the charset, can carry a pasted secret (`token=x`
    typed without `--arg`, or `=secret`); the message then describes only the defect
    in the format and never repeats the text it received.
    """
    values = {}
    for pair in pairs or []:
        key, sep, value = pair.partition("=")
        if not sep:
            raise UsageError("--arg needs NAME=VALUE; the '=' is missing in --arg.")
        if not key:
            raise UsageError("--arg needs NAME=VALUE; the name is empty in --arg.")
        if not ARG_KEY_RE.fullmatch(key):
            raise UsageError("--arg needs a name in lowercase (a-z, 0-9, _).")
        if key in values:
            raise UsageError(f"--arg {key} is repeated; pass each name once.")
        values[key] = value
    return values


def _isolate(action, plugin_id, name, build_message, keep_text=True):
    """Run `action()` isolated from the rest of the process, through the same `guard.isolated` as
    every entry point of a plugin.

    Any `BaseException` from third-party code (not only `Exception`/
    `SystemExit`, but also a custom class that inherits from `BaseException`
    directly, and also `GeneratorExit`) becomes `ValueError` with only the TYPE of the exception
    (through `guard.safe_type_name`, which never calls `__str__`/`__repr__`/`__name__`
    of a hostile metaclass of the plugin). The one exception to this is `PluginError` (or a refusal
    of the core itself): then the text, already sanitized by `guard.sanitize_text`, goes along
    (`keep_text=False` turns that off where what fails is an operation of the core, such as the
    `json.dumps` of the result). Only `KeyboardInterrupt` still propagates. The
    new exception comes out without a chain to the original: `traceback.format_exc()` (called
    later in `runtime.audited()`) never reaches its hostile `__str__`.
    """

    def failed(failure):
        if keep_text and failure.text:
            return ValueError(guard.prefixed(plugin_id, failure.text))
        return ValueError(build_message(failure.type_name))

    return guard.isolated(plugin_id, action, log_fields={"command": name}, on_failure=failed)


def _depth_within_limit(value, limit):
    """`True` if the dict/list nesting of `value` does not go past `limit` levels.

    Iterative, with an explicit stack, never a recursive Python function: the
    very point of this check is to refuse a structure that is too deep before
    doing any work proportional to its depth (indenting, for
    example); walking it with recursion again would defeat the purpose. `value`
    is already the result normalized by a JSON round trip (only dict/list/str/
    int/float/bool/None), never the original object of the plugin: the stack only reads
    `.values()`/iteration of built-in types, never a third-party method.
    """
    stack = [(value, 1)]
    while stack:
        current, depth = stack.pop()
        if depth > limit:
            return False
        if isinstance(current, dict):
            stack.extend((v, depth + 1) for v in current.values())
        elif isinstance(current, list):
            stack.extend((v, depth + 1) for v in current)
    return True


def _within_result_limits(serialized, plugin_id, name):
    """`json.loads(serialized)` plus the size/depth limits of the
    result. Extracted from `run()` only to keep its complexity under
    control: no logic beyond what the comments of `run()` already describe.
    """
    # Cheap check by the compact size first: it discards a result that is already
    # large (too much width) without spending on `json.loads`/indentation.
    if len(serialized.encode("utf-8")) > MAX_RESULT_BYTES:
        raise ValueError(
            f"Plugin {plugin_id}: the command {name} returned a result that is too large "
            f"(> {MAX_RESULT_BYTES // (1024 * 1024)} MB of JSON)."
        )
    payload = json.loads(serialized)
    # Nesting limit BEFORE anything proportional to the depth:
    # indenting (below, and then again when the CLI really prints the
    # result with `indent=2`) costs O(depth × nodes); a narrow, deep
    # nesting easily passes the compact size limit above and only
    # explodes when indented.
    if not _depth_within_limit(payload, MAX_RESULT_DEPTH):
        raise ValueError(
            f"Plugin {plugin_id}: the command {name} returned a result with too many "
            f"levels of nesting (> {MAX_RESULT_DEPTH} levels)."
        )
    if not isinstance(payload, dict):
        raise ValueError(  # noqa: TRY004 - the CLI contract: invalid data is ValueError (INVALID_DATA)
            f"Plugin {plugin_id}: the command {name} must return a JSON object."
        )
    # Measure in the format that the CLI really writes (`cli.py` prints with
    # `indent=2, ensure_ascii=False`): it only gets here with the nesting already
    # limited above, so the cost of this indentation is safe to pay.
    rendered = json.dumps(payload, indent=2, ensure_ascii=False)
    if len(rendered.encode("utf-8")) > MAX_RESULT_BYTES:
        raise ValueError(
            f"Plugin {plugin_id}: the command {name} returned a result that is too large "
            f"(> {MAX_RESULT_BYTES // (1024 * 1024)} MB of JSON)."
        )
    return payload


def _missing(registry, plugin_id, name):
    row = registry.plugins.get(plugin_id)
    if row is None:
        return f"Plugin {plugin_id} is not installed. Run x --list to see the available commands."
    if row["status"] != "enabled":
        # Reason without the final period (the sentence goes on) and, for a plugin left out of GB_PLUGINS,
        # the right hint: adjust the variable, not enable again.
        reason = guard.without_prefix(plugin_id, (row.get("reason") or "").strip()).rstrip(" .")
        detail = f": {reason}" if reason else ""
        hint = loader.status_hint(row, "Run plugins --action list / doctor.")
        return f"Plugin {plugin_id} is {row['status']}{detail}. {hint}"
    return f"Plugin {plugin_id} does not have the command {name}. Run x --list to see the available commands."


def pinned_permissions(plugin_id):
    """The permissions approved in the pin of `plugin_id` (`plugins.json`), never those of the manifest on disk.

    An old pin without permissions, or an unreadable `plugins.json`, counts as `{}`: no writing.
    """
    try:
        entry = loader.read_state()["enabled"].get(plugin_id) or {}
    except (ValueError, OSError):
        return {}
    permissions = entry.get("permissions")
    return permissions if isinstance(permissions, dict) else {}


def run(args):
    """`x --list` or `x <plugin> <command>`: run the plugin command isolated and return the result."""
    if args.list:
        if args.plugin_id or args.plugin_command:
            raise UsageError("Use x --list alone, or x <plugin> <command>.")
        return {"commands": listing()}
    if not args.plugin_id or not args.plugin_command:
        raise UsageError("Give the plugin and the command: x <plugin> <command> [--project P] [--arg NAME=VALUE].")
    plugin_id, name = args.plugin_id, args.plugin_command
    # Validate the form of the id/name BEFORE touching the registry: `get_registry()` builds
    # the registry of enabled plugins on the first lookup of the process (it really runs
    # `register()`). An id/name outside the charset (e.g. "../../etc") should
    # never even reach that step; the message never echoes the raw argv value.
    if not NAME_RE.fullmatch(plugin_id):
        raise UsageError("The plugin id is not valid; run `x --list` to see the available commands.")
    if not NAME_RE.fullmatch(name):
        raise UsageError("The command name is not valid; run `x --list` to see the available commands.")
    values = parse_pairs(args.arg)
    registry = get_registry()
    spec = registry.command(plugin_id, name)
    if spec is None:
        raise ValueError(_missing(registry, plugin_id, name))
    project = Path(args.project).expanduser().resolve() if args.project else None
    started = time.monotonic()
    ctx = CommandContext(plugin_id, project, permissions=pinned_permissions(plugin_id))
    raw = _isolate(
        lambda: spec.handler(dict(values), ctx),
        plugin_id,
        name,
        lambda type_name: f"Plugin {plugin_id}: the command {name} failed ({type_name}).",
    )
    # JSON round trip separate from the handler call: here the only check is whether the
    # return value is serializable. A generator/set/NaN fails (`TypeError`/`ValueError`),
    # and a third-party dict with a hostile `.items()` can raise anything
    # (including `SystemExit`/a custom `BaseException`) during the
    # serialization itself, hence the same `_isolate` isolation, never mixed with the
    # handler failure above (same idea as `guard._normalize`).
    serialized = _isolate(
        lambda: json.dumps(raw, allow_nan=False),
        plugin_id,
        name,
        lambda type_name: f"Plugin {plugin_id}: the command {name} must return a JSON object ({type_name}).",
        keep_text=False,
    )
    payload = _within_result_limits(serialized, plugin_id, name)
    logs.event(
        _log,
        logging.INFO,
        "plugin_command",
        plugin=plugin_id,
        command=name,
        args=len(values),
        ms=round((time.monotonic() - started) * 1000),
    )
    return {"plugin": plugin_id, "command": name, "result": payload}
