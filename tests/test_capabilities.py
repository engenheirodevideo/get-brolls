"""`capabilities --json`: the command manifest comes from the parser, never written by hand."""

import contextlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _paths import ROOT
from _plugin_pins import pin_plugins
from test_cli_edges import entry
from test_sdk_loader import MANIFEST, LoaderTestCase
from test_sdk_marketplace_client import MarketplaceTestCase

from getbrolls import __version__, _paths, capabilities, cli
from getbrolls.cli import build_parser
from getbrolls.errors import DataRootError
from getbrolls.sdk import marketplace, schemas

WHEEL = _paths.Install("wheel", Path("site") / "getbrolls", Path("site") / "getbrolls" / "_data", None)
BROKEN_CODE = "raise SystemExit('this must not run')\n"
COMMAND_MANIFEST = {**MANIFEST, "contributes": {"commands": ["count", "list"]}}


def subcommands():
    parser = build_parser()
    action = next(a for a in parser._actions if a.choices and a.dest == "command")  # pylint: disable=protected-access
    return dict(action.choices or {})


def by_name(manifest):
    return {row["name"]: row for row in manifest["commands"]}


class ManifestShapeTests(unittest.TestCase):
    def setUp(self):
        self.manifest = capabilities.describe(build_parser())

    def test_top_level_shape(self):
        self.assertEqual(1, self.manifest["schema_version"])
        self.assertEqual("getbrolls", self.manifest["name"])
        self.assertEqual(__version__, self.manifest["version"])
        self.assertEqual("getbrolls", self.manifest["prog"])
        self.assertEqual(
            {"schema_version", "name", "version", "prog", "invocation", "output", "global_options", "commands"}
            | {"exit_codes", "error_codes", "plugin_commands", "plugins_problems", "marketplaces", "environments"},
            set(self.manifest),
        )

    def test_every_subcommand_is_described(self):
        names = [row["name"] for row in self.manifest["commands"]]
        self.assertEqual(sorted(subcommands()), names)
        self.assertIn("capabilities", names)

    def test_flags_match_the_parser(self):
        for name, parser in subcommands().items():
            expected = {flag for a in parser._actions for flag in a.option_strings} - {"-h", "--help"}  # pylint: disable=protected-access
            described = {flag for opt in by_name(self.manifest)[name]["options"] for flag in opt["flags"]}
            self.assertEqual(expected, described, name)

    def test_summaries_and_option_fields(self):
        roteiro = by_name(self.manifest)["roteiro"]
        self.assertEqual(cli.SUMMARIES["roteiro"], roteiro["summary"])
        action = next(o for o in roteiro["options"] if o["dest"] == "action")
        self.assertTrue(action["required"])
        self.assertEqual(["check", "new", "plan", "review", "sync"], action["choices"])
        self.assertEqual("string", action["type"])
        self.assertTrue(action["takes_value"])
        self.assertTrue(by_name(self.manifest)["roteiro"]["requires_project"])
        self.assertFalse(by_name(self.manifest)["doctor"]["requires_project"])

    def test_read_only_mirrors_runtime_tables(self):
        commands = by_name(self.manifest)
        self.assertEqual("by_action", commands["queue"]["read_only"])
        self.assertEqual(["status"], commands["queue"]["read_only_actions"])
        self.assertIs(True, commands["status"]["read_only"])
        self.assertIs(True, commands["capabilities"]["read_only"])
        self.assertIs(False, commands["fetch"]["read_only"])
        self.assertEqual([], commands["fetch"]["read_only_actions"])
        self.assertIs(True, commands["providers"]["read_only"])
        # `check` runs the plugin's `register()` (third-party code): the core does not promise that it only reads.
        self.assertEqual(["list", "marketplace-list", "search"], commands["plugins"]["read_only_actions"])

    def test_exit_codes_come_from_cli_constants(self):
        self.assertEqual(
            [{"code": code, "name": name, "meaning": meaning} for code, name, meaning in cli.EXIT_CODES],
            self.manifest["exit_codes"],
        )
        exits = {row["code"]: row["exit"] for row in self.manifest["error_codes"]}
        self.assertEqual(2, exits["USAGE_ERROR"])
        self.assertEqual(4, exits["PREREQUISITE_MISSING"])
        self.assertEqual(1, exits["INVALID_DATA"])
        self.assertEqual(1, exits["LOCKED"])

    def test_hidden_options_are_flagged(self):
        serve = by_name(self.manifest)["serve"]
        hidden = next(o for o in serve["options"] if "--confirm-format-change" in o["flags"])
        self.assertTrue(hidden["hidden"])
        self.assertIsNone(hidden["help"])

    def test_no_machine_paths(self):
        text = json.dumps(self.manifest)
        self.assertNotIn(str(Path.home()), text)
        self.assertNotIn(os.sep + "Users" + os.sep, text)


class InvocationTests(unittest.TestCase):
    """`invocation` is a command that really runs, with no path from this machine, for each kind of installation."""

    def setUp(self):
        _paths.install.cache_clear()
        self.addCleanup(_paths.install.cache_clear)

    def invocation(self, *patches):
        with contextlib.ExitStack() as stack:
            for item in patches:
                stack.enter_context(item)
            return capabilities.describe(build_parser())["invocation"]

    def test_checkout_shows_the_relative_script(self):
        with patch.object(_paths, "_os_name", return_value="posix"):
            invocation = self.invocation()
        self.assertEqual(["python3", "scripts/gb.py"], invocation["argv"])
        self.assertIsNone(invocation["module"])

    def test_wheel_with_our_console_script(self):
        ours = str(Path(sys.executable).parent / "getbrolls")
        invocation = self.invocation(
            patch.object(_paths, "install", return_value=WHEEL),
            patch.object(_paths.shutil, "which", return_value=ours),
            patch.object(_paths, "_os_name", return_value="posix"),
        )
        self.assertEqual(["getbrolls"], invocation["argv"])
        self.assertEqual("python3 -P -m getbrolls", invocation["module"])

    def test_wheel_without_our_console_script_falls_back_to_the_isolated_module(self):
        invocation = self.invocation(
            patch.object(_paths, "install", return_value=WHEEL),
            patch.object(_paths.shutil, "which", return_value=None),
            patch.object(_paths, "_os_name", return_value="posix"),
        )
        self.assertEqual(["python3", "-P", "-m", "getbrolls"], invocation["argv"])
        self.assertEqual("python3 -P -m getbrolls", invocation["module"])

    def test_invocation_never_names_a_machine_path(self):
        for which in (None, str(Path(sys.executable).parent / "getbrolls")):
            with self.subTest(which=which):
                invocation = self.invocation(
                    patch.object(_paths, "install", return_value=WHEEL),
                    patch.object(_paths.shutil, "which", return_value=which),
                )
                text = json.dumps(invocation)
                self.assertNotIn(sys.executable, text)
                self.assertNotIn(str(ROOT), text)


class PluginCommandTests(LoaderTestCase):
    def test_no_plugins_gives_an_empty_list(self):
        self.assertEqual([], capabilities.describe(build_parser())["plugin_commands"])

    def test_plugin_commands_come_from_the_manifest_without_running_code(self):
        self.install(COMMAND_MANIFEST, code=BROKEN_CODE)
        pin_plugins("demo", home=self.home)
        rows = capabilities.describe(build_parser())["plugin_commands"]
        self.assertEqual(
            [
                {"plugin": "demo", "command": "count", "status": "enabled", "argv": ["x", "demo", "count"]},
                {"plugin": "demo", "command": "list", "status": "enabled", "argv": ["x", "demo", "list"]},
            ],
            rows,
        )

    def test_broken_plugins_are_listed_as_problems_in_order(self):
        self.install(COMMAND_MANIFEST)
        for ident in ("zeta", "alpha"):
            folder = self.home / "plugins" / ident
            folder.mkdir(parents=True)
            (folder / "getbrolls-plugin.json").write_text("{", encoding="utf-8")
        manifest = capabilities.describe(build_parser())
        problems = manifest["plugins_problems"]
        self.assertEqual(["alpha", "zeta"], [row["plugin"] for row in problems])
        self.assertEqual({"invalid"}, {row["status"] for row in problems})
        self.assertTrue(all(row["reason"] for row in problems))
        self.assertEqual({"plugin", "status", "reason"}, set(problems[0]))
        self.assertNotIn("demo", [row["plugin"] for row in problems], "disabled is not a problem")

    def test_a_problem_reason_names_the_plugin_folder_under_gb_home_not_the_machine_path(self):
        # GB_HOME outside the personal folder (the default TMPDIR of macOS, an external disk): `~` does not cover it.
        folder = self.home.resolve() / "plugins" / "broken"
        row = {"id": "broken", "status": "failed", "reason": f"FileNotFoundError: {folder}/data.json"}
        with patch.object(capabilities.loader, "inventory", return_value=[row]):
            problems = capabilities.describe(build_parser())["plugins_problems"]
        self.assertEqual("FileNotFoundError: $GB_HOME/plugins/broken/data.json", problems[0]["reason"])

    def test_no_problems_is_an_empty_list(self):
        self.assertEqual([], capabilities.describe(build_parser())["plugins_problems"])

    def test_disabled_plugins_are_not_listed(self):
        self.install(COMMAND_MANIFEST)
        self.assertEqual([], capabilities.describe(build_parser())["plugin_commands"])
        pin_plugins("demo", home=self.home)
        os.environ["GB_PLUGINS"] = "off"
        self.assertEqual([], capabilities.describe(build_parser())["plugin_commands"])


class MarketplaceRowsTests(MarketplaceTestCase):
    def test_capabilities_lists_marketplaces_offline_and_sorted(self):
        self.assertEqual([], capabilities.describe(build_parser())["marketplaces"])
        marketplace.add(str(self.index_repo(name="zeta", folder="z")))
        marketplace.add(str(self.index_repo(name="alpha", folder="a")))
        marketplace.set_policy(frozenset({"alpha"}))
        with self.no_network():
            rows = capabilities.describe(build_parser())["marketplaces"]
        self.assertEqual(["alpha", "zeta"], [row["name"] for row in rows])
        self.assertEqual({"name", "commit", "plugins", "allowed", "official", "problem"}, set(rows[0]))
        self.assertEqual([True, False], [row["allowed"] for row in rows])
        self.assertEqual([1, 1], [row["plugins"] for row in rows])
        text = json.dumps(rows)
        self.assertNotIn(str(self.work), text)
        self.assertNotIn(str(self.home), text)

    def test_corrupt_marketplaces_json_becomes_marketplaces_error(self):
        marketplace.state_path().write_bytes(b"{")
        manifest = capabilities.describe(build_parser())
        self.assertEqual([], manifest["marketplaces"])
        self.assertIn("marketplaces.json", manifest["marketplaces_error"])
        self.assertNotIn(str(self.home), manifest["marketplaces_error"])


class CapabilitiesCliTests(unittest.TestCase):
    def test_output_is_deterministic_and_on_stdout(self):
        cwd = Path(tempfile.mkdtemp(prefix="gb-cwd-"))
        self.addCleanup(shutil.rmtree, cwd, ignore_errors=True)
        before = Path.cwd()
        os.chdir(cwd)
        self.addCleanup(os.chdir, before)
        first = run_cli("capabilities", "--json")
        second = run_cli("capabilities", "--json")
        self.assertEqual(first, second)
        self.assertEqual("getbrolls", first["name"])
        self.assertEqual([], list(cwd.iterdir()))

    def test_json_flag_is_optional(self):
        self.assertEqual(run_cli("capabilities"), run_cli("capabilities", "--json"))

    def test_missing_install_data_is_a_prerequisite_error(self):
        # Without the data files there is no schema and no plugin to describe: exit 4, like the other commands.
        def missing(*_args, **_kwargs):
            raise DataRootError("missing data")

        # `schemas.load` is cached per process: a schema an earlier test already read would never touch the
        # missing data root. Start cold (and leave it cold) so the result does not depend on the test order.
        schemas.load.cache_clear()
        self.addCleanup(schemas.load.cache_clear)

        code, out, err = entry(["capabilities", "--json"], patch.object(_paths, "data_root", missing))
        self.assertEqual(cli.EXIT_PREREQUISITE, code)
        self.assertEqual("", out)
        payload = json.loads(err)
        self.assertEqual("PREREQUISITE_MISSING", payload["error_code"])
        self.assertEqual("capabilities", payload["operation"])


if __name__ == "__main__":
    unittest.main()
