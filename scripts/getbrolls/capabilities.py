"""`capabilities`: JSON manifest of the commands, derived from the parser and from the runtime tables.

Nothing here is written by hand per command: names, flags, `choices`, defaults and help come from
`argparse`; what only reads comes from `command_policy.READ_ONLY_*`; the exit codes, from `cli_summaries.EXIT_CODES`
and `runtime.ERROR_EXIT`. The plugin commands come from the manifest, without running plugin code.
"""

# pylint: disable=cyclic-import
# `cyclic-import` comes from getbrolls.capabilities <-> getbrolls.commands: `commands` imports this
# module inside `_execute_toolchain`, which runs only after everything is loaded.
import argparse
from pathlib import PurePath

from . import __version__, _paths, cli_parser, cli_summaries, labels, runtime
from .sdk import environments, loader, marketplace, schemas

ERROR_CODES = (
    "INVALID_DATA",
    "IO_ERROR",
    "LOCKED",
    "USAGE_ERROR",
    "INTERNAL_ERROR",
    "PREREQUISITE_MISSING",
    "INTERRUPTED",
)


def _json_safe(value):
    if isinstance(value, (str, int, float, bool)) or value is None:
        return value
    if isinstance(value, (list, tuple, set, frozenset)):
        return [_json_safe(item) for item in value]
    if isinstance(value, PurePath):
        return value.as_posix()  # a manifest for machines: `/` on every system
    return str(value)


def _value_type(action):
    if action.nargs == 0:
        return "flag"
    if action.type is int or getattr(action.type, "value_type", None) == "int":
        return "int"
    if action.type is float:
        return "float"
    return "string"


def _option(action):
    hidden = action.help is argparse.SUPPRESS
    choices = None if action.choices is None else sorted(str(choice) for choice in action.choices)
    default = None if action.default is argparse.SUPPRESS else _json_safe(action.default)
    return {
        "flags": sorted(action.option_strings),
        "dest": action.dest,
        "required": bool(action.option_strings and action.required),
        "takes_value": action.nargs != 0,
        "repeatable": isinstance(action, argparse._AppendAction),  # pylint: disable=protected-access
        "choices": choices,
        "default": default,
        "type": _value_type(action),
        "help": None if hidden else action.help,
        "hidden": hidden,
    }


def _described_actions(parser):
    skipped = (argparse._HelpAction, cli_parser._VersionAction, argparse._SubParsersAction)  # pylint: disable=protected-access
    return [a for a in parser._actions if not isinstance(a, skipped)]  # pylint: disable=protected-access


def _read_only(name):
    if name in runtime.READ_ONLY_COMMANDS:
        return True
    return "by_action" if any(command == name for command, _ in runtime.READ_ONLY_ACTIONS) else False


def _command(name, parser):
    actions = _described_actions(parser)
    alternatives = [
        [f"--{dest.replace('_', '-')}" for dest in group] for group in cli_parser.PROJECT_ALTERNATIVES.get(name, ())
    ]
    return {
        "name": name,
        "summary": cli_summaries.SUMMARIES[name],
        "requires_project": bool(alternatives) or any("--project" in a.option_strings and a.required for a in actions),
        "project_alternatives": alternatives,
        "read_only": _read_only(name),
        "read_only_actions": sorted(action for command, action in runtime.READ_ONLY_ACTIONS if command == name),
        "options": [_option(a) for a in actions if a.option_strings],
        "positionals": [_option(a) for a in actions if not a.option_strings],
    }


# Plugin states that are not a problem: enabled, or turned off on purpose.
_PLUGIN_OK_STATUSES = ("enabled", "disabled")


def _plugin_rows():
    """`(commands, problems, error)`, read from the manifest, without running plugin code.

    Commands: only from enabled plugins. Problems: every plugin that is neither enabled nor
    turned off (invalid, failed, suspended…), with the reason, so that the agent sees why an
    expected command did not show up.
    """
    try:
        inventory = loader.inventory()
    except (ValueError, OSError) as exc:
        # A `plugins.json` that cannot be read (folder, no permission) is an I/O error: nobody is told to delete it.
        return [], [], marketplace.portable_text(labels.os_message(exc) if isinstance(exc, OSError) else exc)
    commands = [
        {"plugin": row["id"], "command": command, "status": row["status"], "argv": ["x", row["id"], command]}
        for row in inventory
        if row["status"] == "enabled"
        for command in row.get("contributes", {}).get("commands", [])
    ]
    problems = [
        {"plugin": row["id"], "status": row["status"], "reason": marketplace.portable_text(row.get("reason") or "")}
        for row in inventory
        if row["status"] not in _PLUGIN_OK_STATUSES
    ]
    return (
        sorted(commands, key=lambda row: (row["plugin"], row["command"])),
        sorted(problems, key=lambda row: (row["plugin"], row["status"])),
        None,
    )


def _invocation():
    """How to call the CLI of this installation, with no machine path; `module` only outside the checkout."""
    module = None if _paths.origin() == "checkout" else " ".join(_paths.module_invocation())
    return {"argv": _paths.portable_cli_argv(), "module": module}


def describe(parser):
    """The capabilities manifest of this installation, in a stable order."""
    subparsers = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction)).choices  # pylint: disable=protected-access
    plugin_commands, plugins_problems, plugins_error = _plugin_rows()
    manifest = {
        "schema_version": schemas.version("capabilities"),
        "name": "getbrolls",
        "version": __version__,
        "prog": parser.prog,
        "invocation": _invocation(),
        "output": {"stdout": "JSON of the result", "stderr": "JSON of the error, with error_code"},
        "global_options": [_option(a) for a in _described_actions(parser) if a.option_strings],
        "commands": [_command(name, subparsers[name]) for name in sorted(subparsers)],
        "exit_codes": [
            {"code": code, "name": name, "meaning": meaning} for code, name, meaning in cli_summaries.EXIT_CODES
        ],
        "error_codes": sorted(
            ({"code": code, "exit": runtime.exit_code_for(code)} for code in ERROR_CODES), key=lambda row: row["code"]
        ),
        "plugin_commands": plugin_commands,
        "plugins_problems": plugins_problems,
        "environments": [
            {key: row[key] for key in ("id", "version", "kind", "readback", "origin", "sha256", "status")}
            for row in environments.rows()
        ],
    }
    if plugins_error:
        manifest["plugins_error"] = plugins_error
    try:
        manifest["marketplaces"] = marketplace.summary()
    except (ValueError, OSError) as exc:
        manifest["marketplaces"] = []
        # No machine path: the state is always `$GB_HOME/marketplaces.json`. A file that cannot be
        # read (folder, FIFO, no permission) is an I/O error: nobody is told to delete it.
        manifest["marketplaces_error"] = marketplace.portable_text(
            labels.os_message(exc) if isinstance(exc, OSError) else exc
        )
    return manifest
