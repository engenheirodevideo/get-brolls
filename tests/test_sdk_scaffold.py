"""`plugins --action new` + `getbrolls.sdk.testing`: the generated plugin passes its own test and the check."""

import copy
import importlib.util
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

# Any appears only quoted in cast("Any", ...); pyright resolves the string, pylint does not.
from typing import Any, cast  # pylint: disable=unused-import

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _paths import ROOT
from test_sdk_loader import LoaderTestCase

from getbrolls.sdk import CommandSpec, PluginError, ProviderCapabilities, RouteResult, exporters, scaffold, testing
from getbrolls.sdk.exporters import validate_export_result


def _load_plugin(folder):
    """Import the generated `plugin.py` without registering anything (only to call the pure function)."""
    spec = importlib.util.spec_from_file_location(f"gb_scaffold_{folder.name}", folder / "plugin.py")
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _Provider:
    name = "demo"
    capabilities = ProviderCapabilities(search=True)

    def search(self, query, limit, media):
        return []

    def resolve(self, url):
        return None

    def refresh(self, item):
        return item


class _Route:
    name = "demo"
    stage = "fetch"

    def prepare(self, item, workdir):
        return RouteResult(workdir / "v.mp4")


class ContractCheckTests(unittest.TestCase):
    def test_good_contributions_pass(self):
        testing.check_provider(_Provider())
        testing.check_route(_Route())
        testing.check_command(CommandSpec("hello", "Says hello", lambda args, ctx: {}))

    def test_each_break_has_a_clear_message(self):
        class WithoutRefresh:
            name = "demo"
            capabilities = ProviderCapabilities(search=True)

            def search(self, query, limit, media):
                return []

            def resolve(self, url):
                return None

        class WrongStage(_Route):
            stage = "always"

        class ShortPrepare(_Route):
            # A short signature on purpose: it is the broken contract itself that the
            # test expects check_route to detect.
            def prepare(self, item):  # pylint: disable=arguments-differ
                return None

        cases = (
            (testing.check_provider, WithoutRefresh(), "refresh"),
            (testing.check_route, WrongStage(), "stage"),
            (testing.check_route, ShortPrepare(), "prepare(item, workdir)"),
            (testing.check_command, CommandSpec("hello", "Says hello", cast("Any", lambda args: {})), "(args, ctx)"),
            (testing.check_command, CommandSpec("Hello World", "x", lambda args, ctx: {}), "name"),
            (testing.check_command, object(), "api.command"),
        )
        for check, val, fragment in cases:
            with self.subTest(fragment=fragment), self.assertRaises(AssertionError) as caught:
                check(val)
            self.assertIn(fragment, str(caught.exception))


class ScaffoldTests(LoaderTestCase):
    def setUp(self):
        super().setUp()
        self.parent = Path(tempfile.mkdtemp(prefix="gb-new-"))
        self.addCleanup(shutil.rmtree, self.parent, ignore_errors=True)

    def env(self):
        return {"GB_HOME": str(self.home)}

    def run_generated_test(self, folder):
        env = {
            **os.environ,
            "GB_HOME": str(self.home),
            "PYTHONPATH": str(ROOT / "scripts"),
            "PYTHONDONTWRITEBYTECODE": "1",
            # The output is read as UTF-8: on Windows, without this the child writes in cp1252.
            "PYTHONIOENCODING": "utf-8",
        }
        return subprocess.run(
            [sys.executable, "-m", "unittest", "discover", "-s", str(folder / "tests")],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
        )

    def test_every_kind_passes_its_own_test_and_the_check(self):
        for kind in ("provider", "route", "command"):
            plugin_id = f"my_{kind}"
            with self.subTest(kind=kind):
                out = run_cli(
                    "plugins",
                    "--action",
                    "new",
                    "--id",
                    plugin_id,
                    "--kind",
                    kind,
                    "--path",
                    self.parent,
                    env=self.env(),
                )
                folder = Path(out["created"])
                self.assertEqual(self.parent.resolve() / plugin_id, folder)
                done = self.run_generated_test(folder)
                self.assertEqual(0, done.returncode, done.stderr)
                self.assertIn("OK", done.stderr)
                self.assertFalse(list(folder.rglob("__pycache__")))
                checked = run_cli("plugins", "--action", "check", "--path", folder, env=self.env())
                self.assertTrue(checked["ok"])
                expected = {"provider": "providers", "route": "routes", "command": "commands"}[kind]
                self.assertTrue(checked["contracts"][expected])

    def test_new_exporter_passes_check_and_its_own_test(self):
        out = run_cli(
            "plugins",
            "--action",
            "new",
            "--id",
            "my_export",
            "--kind",
            "exporter",
            "--path",
            self.parent,
            env=self.env(),
        )
        folder = Path(out["created"])
        self.assertEqual("exporter", out["kind"])
        manifest = json.loads((folder / "getbrolls-plugin.json").read_text(encoding="utf-8"))
        self.assertEqual({"exporters": ["my_export"]}, manifest["contributes"])
        self.assertEqual({"network": [], "env": [], "paths": []}, manifest["permissions"])
        done = self.run_generated_test(folder)
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertIn("OK", done.stderr)
        self.assertFalse(list(folder.rglob("__pycache__")))
        checked = run_cli("plugins", "--action", "check", "--path", folder, env=self.env())
        self.assertTrue(checked["ok"])
        self.assertEqual(["my_export"], checked["contracts"]["exporters"])

    def test_new_exporter_output_is_escaped_and_deterministic(self):
        out = scaffold.new("my_html", "exporter", self.parent)
        module = _load_plugin(Path(out["created"]))
        plan = copy.deepcopy(exporters.sample_plan())
        plan["meta"]["tema"] = 'Topic <script>alert("x")</script> & co'
        plan["scenes"][0]["title"] = "<b>Scene</b>"
        first = module.export_plan(copy.deepcopy(plan), {"args": {}})
        second = module.export_plan(copy.deepcopy(plan), {"args": {}})
        self.assertEqual(first, second)
        html = first.files["index.html"]
        self.assertNotIn("<script>", html)
        self.assertNotIn("<b>Scene</b>", html)
        self.assertIn("&lt;script&gt;", html)
        self.assertIn("&amp; co", html)
        self.assertEqual([], list(first.media))
        validate_export_result(first)
        with self.assertRaises(PluginError) as caught:
            module.export_plan({**plan, "export_version": 3}, {"args": {}})
        self.assertIn("export_version 3", str(caught.exception))

    def test_unknown_kind_lists_all_four(self):
        err = run_cli("plugins", "--action", "new", "--id", "x_engine", "--kind", "engine", expect=2, env=self.env())
        for kind in ("provider", "route", "command", "exporter"):
            self.assertIn(kind, err["error"])
        with self.assertRaises(ValueError) as caught:
            scaffold.new("x_engine", "engine", self.parent)
        self.assertIn("provider, route, command, exporter", str(caught.exception))

    def test_generated_plugin_installs_and_its_command_runs(self):
        out = run_cli(
            "plugins", "--action", "new", "--id", "my_cmd", "--kind", "command", "--path", self.parent, env=self.env()
        )
        preview = run_cli("plugins", "--action", "install", "--source", out["created"], env=self.env())
        run_cli(
            "plugins",
            "--action",
            "install",
            "--source",
            out["created"],
            "--yes",
            "--expect",
            preview["plugin"]["sha256"],
            env=self.env(),
        )
        result = run_cli("x", "my_cmd", "summary", env=self.env())
        self.assertEqual({"plugin": "my_cmd", "candidates": 0, "args": {}}, result["result"])

    def test_bad_input_and_existing_folder_are_refused(self):
        run_cli("plugins", "--action", "new", "--id", "Bad", "--kind", "provider", expect=2, env=self.env())
        run_cli("plugins", "--action", "new", "--id", "core", "--kind", "provider", expect=1, env=self.env())
        run_cli("plugins", "--action", "new", "--id", "no_kind", expect=2, env=self.env())
        run_cli("plugins", "--action", "new", "--id", "dup", "--kind", "command", "--path", self.parent, env=self.env())
        err = run_cli(
            "plugins",
            "--action",
            "new",
            "--id",
            "dup",
            "--kind",
            "command",
            "--path",
            self.parent,
            expect=1,
            env=self.env(),
        )
        self.assertIn("already exists", err["error"])

    def test_check_reports_a_broken_contract_as_a_plugin_error(self):
        out = run_cli(
            "plugins", "--action", "new", "--id", "my_route", "--kind", "route", "--path", self.parent, env=self.env()
        )
        plugin = Path(out["created"]) / "plugin.py"
        plugin.write_text(
            plugin.read_text(encoding="utf-8").replace("def prepare(self, item, workdir):", "def prepare(self, item):"),
            encoding="utf-8",
        )
        err = run_cli("plugins", "--action", "check", "--path", out["created"], expect=1, env=self.env())
        self.assertIn("Plugin my_route: contract", err["error"])
        self.assertIn("prepare(item, workdir)", err["error"])


if __name__ == "__main__":
    unittest.main()
