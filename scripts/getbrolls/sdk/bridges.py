"""Run an environment bridge in isolation and check what it returned (`package`, `readback`).

The bridge is a pair of pure functions (spec §4.4): it receives copies and returns text. Nothing here writes:
the core command is what writes `<environment>/` in the package and `return/` on the way back. What leaves
here has only core types.
"""

import json
import logging
from pathlib import PurePosixPath

from .. import logs
from ..errors import PrerequisiteError
from . import guard, loader, official, official_pins, schemas
from .contracts import NAME_RE
from .files import bad_file_name
from .jsonschema import errors

_log = logs.get("sdk")

FILE_EXTENSIONS = (".md", ".json", ".txt")  # text that states the intent, never code (.js/.html are left out)
FILES_MAX = 50
FILE_MAX_BYTES = 256 * 1024
TOTAL_MAX_BYTES = 1024 * 1024
PATH_MAX_SEGMENTS = 6
NOTES_MAX = 50
ENV_DETAIL_MAX_BYTES = 16 * 1024
READBACK_KEYS = ("state", "artifacts", "renders", "scenes", "problems", "env_detail")


class BridgeResultError(ValueError):
    """The bridge's result breaks a rule; the text comes from the core and says which one."""


def _json_copy(value, what):
    try:
        return json.loads(json.dumps(value, allow_nan=False))
    except (TypeError, ValueError, RecursionError):
        raise BridgeResultError(f"{what} is not valid JSON.") from None


def _check_file(path, text, env):
    if type(path) is not str or type(text) is not str:
        raise BridgeResultError("files must be a dict of path (text) to content (text).")
    segments = path.split("/")
    if len(segments) > PATH_MAX_SEGMENTS or segments[0] != env or len(segments) < 2:  # noqa: PLR2004 - "<env>/<name>"
        raise BridgeResultError(f"files: {guard.plain_line(path, limit=120)!r} must stay in {env}/, up to 6 levels.")
    if any(bad_file_name(segment) for segment in segments):
        raise BridgeResultError(f"files: {guard.plain_line(path, limit=120)!r} has a name that is not valid.")
    if PurePosixPath(path).suffix not in FILE_EXTENSIONS:
        raise BridgeResultError(f"files: {path!r} is not {', '.join(FILE_EXTENSIONS)}.")
    if "\x00" in text:
        raise BridgeResultError(f"files: {path!r} has the NUL character.")
    try:
        size = len(text.encode("utf-8"))
    except UnicodeEncodeError:
        raise BridgeResultError(f"files: {path!r} is not valid UTF-8.") from None
    if size > FILE_MAX_BYTES:
        raise BridgeResultError(f"files: {path!r} is over the limit of {FILE_MAX_BYTES // 1024} KiB.")
    return size


def check_package(result, env) -> dict:
    """`{"files": {path: text}, "notes": (...)}` after the check: only .md/.json/.txt in `<env>/`, up to
    50 files, 256 KiB each and 1 MiB in total, with relative POSIX names."""
    result = _json_copy(result, "The result of package")
    if type(result) is not dict or set(result) - {"files", "notes"} or type(result.get("files")) is not dict:
        raise BridgeResultError('package must return {"files": {...}, "notes": [...]}.')
    files, notes = result["files"], result.get("notes", [])
    if len(files) > FILES_MAX:
        raise BridgeResultError(f"files has more than {FILES_MAX} files.")
    if len({path.casefold() for path in files}) != len(files):
        raise BridgeResultError("files has two paths that differ only in uppercase and lowercase.")
    total = sum(_check_file(path, text, env) for path, text in files.items())
    if total > TOTAL_MAX_BYTES:
        raise BridgeResultError(f"files is over the limit of {TOTAL_MAX_BYTES // 1024} KiB in total.")
    if type(notes) is not list or len(notes) > NOTES_MAX or any(type(note) is not str for note in notes):
        raise BridgeResultError(f"notes is a list of up to {NOTES_MAX} texts.")
    return {"files": files, "notes": tuple(guard.plain_line(note) for note in notes)}


def _readback_schema():
    whole = schemas.load("handoff_return")
    return {
        "type": "object",
        "required": list(READBACK_KEYS),
        "additionalProperties": False,
        "properties": {key: whole["properties"][key] for key in READBACK_KEYS},
    }


def check_readback(result) -> dict:
    """What `readback` returns, checked by the same nodes of `schemas/handoff_return.schema.json`
    (`state` from a closed list, up to 50 items, problems of up to 300 characters) and `env_detail` of up to 16 KiB."""
    result = _json_copy(result, "The result of readback")
    found = errors(result, _readback_schema())
    if found:
        raise BridgeResultError(f"readback does not match the contract: {found[0]}")
    if len(json.dumps(result["env_detail"], ensure_ascii=False).encode("utf-8")) > ENV_DETAIL_MAX_BYTES:
        raise BridgeResultError(f"env_detail is over the limit of {ENV_DETAIL_MAX_BYTES // 1024} KiB.")
    return result


def _bridge(registry, env):
    if type(env) is not str or not NAME_RE.fullmatch(env):
        raise ValueError("The bridge name is not valid; use the id of the bridge (a-z, 0-9, _).")
    if registry.environment(env) is None and env in official_pins.PINS:
        row = official.load(registry, env)
        if row["status"] != "enabled":
            raise PrerequisiteError(f"The bridge {env} is {row['status']}: {loader.status_hint(row, row['reason'])}")
    spec = registry.environment(env)
    owner = registry.owner("environment", env)
    if spec is None or owner is None or (registry.plugins.get(owner) or {}).get("status") != "enabled":
        raise ValueError(f"The bridge {env} is not available now; run plugins --action list to see why.")
    return spec, owner


def _copied(owner, env, step, value):
    """JSON copy of what the bridge returned, also isolated: an `items()`/`__iter__` of a plugin's subclass
    can raise anything (`SystemExit` included) when `json.dumps` goes through it."""

    def failed(failure):
        if failure.type_name in ("TypeError", "ValueError", "RecursionError"):
            logs.event(_log, logging.WARNING, "plugin_bridge_refused", plugin=owner, environment=env, step=step)
            return ValueError(
                f"Plugin {owner}: {step} returned a result that breaks the rules: "
                f"The result of {step} is not valid JSON."
            )
        return ValueError(f"Plugin {owner}: {step} failed ({failure.type_name}).")

    return guard.isolated(
        owner,
        lambda: json.loads(json.dumps(value, allow_nan=False)),
        log_fields={"environment": env, "step": step},
        on_failure=failed,
    )


def _isolated(owner, env, step, function, argument):
    """`function(copy of argument)` in isolation: a plugin exception becomes `ValueError` with `Plugin <id>: …`.
    The result comes back already copied (only core types), with the copy isolated in the same way."""
    result = guard.isolated(
        owner,
        function,
        _json_copy(argument, f"The input of {step}"),
        log_fields={"environment": env, "step": step},
        on_failure=lambda failure: ValueError(
            guard.prefixed(owner, failure.text)
            if failure.text
            else f"Plugin {owner}: {step} failed ({failure.type_name})."
        ),
    )
    return _copied(owner, env, step, result)


def _checked(owner, env, step, check):
    """`check()` of the result; outside the rules it becomes `ValueError` with `Plugin <id>: …` and one log line."""
    try:
        checked = check()
    except BridgeResultError as exc:
        logs.event(_log, logging.WARNING, "plugin_bridge_refused", plugin=owner, environment=env, step=step)
        raise ValueError(f"Plugin {owner}: {step} returned a result that breaks the rules: {exc}") from None
    logs.event(_log, logging.INFO, "plugin_bridge", plugin=owner, environment=env, step=step)
    return checked


def run_package(registry, env, handoff) -> dict:
    """`package(handoff)` of the bridge `env`, isolated and checked."""
    spec, owner = _bridge(registry, env)
    result = _isolated(owner, env, "package", spec.package, handoff)
    return _checked(owner, env, "package", lambda: check_package(result, env))


def run_readback(registry, env, view) -> dict:
    """`readback(view)` of the bridge `env`, isolated and checked."""
    spec, owner = _bridge(registry, env)
    result = _isolated(owner, env, "readback", spec.readback, view)
    return _checked(owner, env, "readback", lambda: check_readback(result))
