"""One write mark per action of the CLI surface (§2): no action without a mark, no mark without an action.

The `write_marks` table is the third copy of what each action writes (the other two are the tables of
`runtime` and `sdk.cli`). Here it is checked in both directions: everything that `runtime` treats as read
only is `L`, and every `L` is read only in `runtime`. The only exceptions are in the `_PROJECT_READ_ONLY` list
below, each line with its reason.
"""

import argparse
import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import cli, commands, runtime, write_marks
from getbrolls.sdk.cli import WRITING_ACTIONS

# An action that `runtime` treats as read only (without the project lock) and that writes anyway, with the reason.
# `runtime` looks at the project; the mark looks at everything. Each line here must really be non-`L` and in `runtime`.
_PROJECT_READ_ONLY = {
    ("setup", None): "installs the runtime in $GB_HOME/runtime; never touches a project",
    ("x", None): "the plugin command writes its own result in analysis/ (its own lock), never in brolls/",
    ("profile", "trust"): "writes $GB_HOME/trusted-profiles.json; never a project",
    ("profile", "untrust"): "writes $GB_HOME/trusted-profiles.json; never a project",
    ("serve", "--background"): "writes brolls/.serve.pid and .serve.log; `serve` in the foreground only serves files",
    ("serve", "--stop"): "deletes brolls/.serve.pid and stops the server",
}
# Mode flags that make the command a dry run or a lookup (mark `L`) without the action being in `runtime`.
_DRY_RUN = ("--dry-run",)


def _runtime_read_only(key):
    command, _action = key
    return command in runtime.READ_ONLY_COMMANDS or key in runtime.READ_ONLY_ACTIONS


def _args(key):
    """The arguments that the action would have in the CLI, only what `runtime.writes_installation` reads."""
    command, action = key
    values = {"command": command, "action": action, "yes": True, "legacy": None}
    if action is not None and action.startswith("--"):
        values["action"] = None
        values[action.lstrip("-").replace("-", "_")] = True
    return argparse.Namespace(**values)


class WriteMarkTests(unittest.TestCase):
    def test_every_action_of_the_surface_has_exactly_one_mark(self):
        surface = write_marks.actions(cli.build_parser())
        self.assertEqual(sorted(surface, key=str), sorted(write_marks.MARKS, key=str))

    def test_marks_use_the_six_levels(self):
        self.assertLessEqual(set(write_marks.MARKS.values()), set(write_marks.LEVELS))

    def test_every_mode_flag_is_a_real_option_of_its_command(self):
        sub = next(a for a in cli.build_parser()._actions if isinstance(a, argparse._SubParsersAction))  # pylint: disable=protected-access
        for command, flags in write_marks.MODE_FLAGS.items():
            options = {o for a in sub.choices[command]._actions for o in a.option_strings}  # pylint: disable=protected-access
            self.assertLessEqual(set(flags), options, command)


class AgainstTheRuntimeTests(unittest.TestCase):
    def test_everything_the_runtime_reads_only_is_marked_l(self):
        for key, level in write_marks.MARKS.items():
            if _runtime_read_only(key) and key not in _PROJECT_READ_ONLY and key[1] not in _DRY_RUN:
                self.assertEqual("L", level, key)
        for key in runtime.READ_ONLY_ACTIONS:
            self.assertEqual("L", write_marks.MARKS[key], key)

    def test_every_l_mark_is_read_only_in_the_runtime(self):
        for key, level in write_marks.MARKS.items():
            if level == "L" and key[1] not in _DRY_RUN:
                self.assertTrue(_runtime_read_only(key), key)

    def test_the_exceptions_are_real_and_explained(self):
        for key, reason in _PROJECT_READ_ONLY.items():
            self.assertTrue(reason, key)
            self.assertTrue(_runtime_read_only(key), key)
            self.assertNotEqual("L", write_marks.MARKS[key], key)

    def test_setup_modes_follow_the_installation_write(self):
        for flag in ("--check", "--where"):
            self.assertEqual("L", write_marks.MARKS[("setup", flag)])
            self.assertFalse(runtime.writes_installation(_args(("setup", flag))))
        self.assertTrue(runtime.writes_installation(argparse.Namespace(command="setup", check=False, where=None)))

    def test_dry_run_is_l_only_where_the_command_runs_nothing_when_asked_not_to(self):
        for command, flags in write_marks.MODE_FLAGS.items():
            if "--dry-run" in flags:
                self.assertEqual("L", write_marks.MARKS[(command, "--dry-run")], command)
        # `deliver` and `search` do the dry run through `runtime`; `export` returns before it writes (`export._run`).
        self.assertLessEqual({"deliver", "search"}, set(commands.DRY_RUN_COMMANDS))
        self.assertIn("--dry-run", write_marks.MODE_FLAGS["export"])

    def test_installation_writers_are_never_l(self):
        for key, level in write_marks.MARKS.items():
            if runtime.writes_installation(_args(key)):
                self.assertNotEqual("L", level, key)
            if level == "L":
                self.assertFalse(runtime.writes_installation(_args(key)), key)
        for command, action in runtime.INSTALLATION_WRITES:
            self.assertNotEqual("L", write_marks.MARKS[(command, action)])

    def test_plugin_actions_agree_with_the_sdk_writing_actions(self):
        for (command, action), level in write_marks.MARKS.items():
            if command != "plugins":
                continue
            if action in WRITING_ACTIONS:
                self.assertNotEqual("L", level, action)
            elif action not in ("new", "check"):  # `new` writes in the folder of --path, not in $GB_HOME
                self.assertEqual("L", level, action)
        self.assertNotEqual("L", write_marks.MARKS[("plugins", "new")])
        # `check` runs the plugin's `register()`: it does not take the plugins lock, but it is not read only either.
        self.assertNotIn("check", WRITING_ACTIONS)
        self.assertEqual("G", write_marks.MARKS[("plugins", "check")])
        self.assertNotIn(("plugins", "check"), runtime.READ_ONLY_ACTIONS)


def tree(*roots):
    return sorted(str(p) for root in roots for p in Path(root).rglob("*"))


class ReadOnlyIsReadOnlyTests(unittest.TestCase):
    """What `runtime` says only reads (and the mark `L`) really leaves nothing behind."""

    def test_providers_and_plugins_list_and_check_write_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            home, plugin = Path(tmp, "home"), Path(tmp, "plugins")
            home.mkdir()
            plugin.mkdir()
            env = {"GB_HOME": str(home)}
            run_cli("plugins", "--action", "new", "--id", "demo", "--kind", "command", "--path", plugin, env=env)
            before = tree(home, plugin)
            run_cli("providers", env=env)
            run_cli("plugins", "--action", "list", env=env)
            run_cli("plugins", "--action", "check", "--path", plugin / "demo", env=env)
            self.assertEqual(before, tree(home, plugin))
