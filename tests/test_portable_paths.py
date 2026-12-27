"""Paths of the personal folder in the output: `~` or `$GB_HOME/…` where CLI_CONTRACT promises it.

`client add|list|show` and `plugins list|install` do not show the absolute path of the personal
folder; the component `path` of `roteiro check` is data for a machine and stays absolute
(documented in docs/CLI_CONTRACT.md).
"""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
import unittest.mock
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _paths import CLI_ARGV
from test_sdk_loader import MANIFEST, PLUGIN_CODE

from getbrolls import capabilities, cli, commands
from getbrolls.sdk import loader


class PortablePathTests(unittest.TestCase):
    def setUp(self):
        self.user = Path(tempfile.mkdtemp(prefix="gb-user-")).resolve()
        self.addCleanup(shutil.rmtree, self.user, ignore_errors=True)
        self.home = self.user / ".getbrolls"
        self.env = {"HOME": str(self.user), "USERPROFILE": str(self.user), "GB_HOME": str(self.home)}

    def cli(self, *args, expect=0):
        return run_cli(*args, expect=expect, env=self.env)

    def assert_no_home(self, payload):
        text = json.dumps(payload, ensure_ascii=False)
        self.assertNotIn(str(self.user), text)

    def test_client_add_list_show_hide_the_home(self):
        (self.user / "clients").mkdir()
        added = self.cli("client", "--action", "add", "--slug", "acme", "--root", self.user / "clients")
        # The typed `--root` comes back as typed (plus the client); the rest of the output has no personal folder.
        self.assertEqual(str(self.user / "clients" / "acme"), added["client"].pop("root"))
        self.assert_no_home(added)
        # `list` and `show` give the folder as `add` registered it (the person's data); the rest has no personal folder.
        listed = self.cli("client", "--action", "list")
        self.assertEqual(str(self.user / "clients" / "acme"), listed["clients"][0].pop("root"))
        self.assert_no_home(listed)
        shown = self.cli("client", "--action", "show", "--slug", "acme")
        self.assertEqual(str(self.user / "clients" / "acme"), shown["client"].pop("root"))
        self.assert_no_home(shown)

    def test_plugins_install_and_list_hide_the_home(self):
        source = self.user / "src" / "demo"
        source.mkdir(parents=True)
        (source / "getbrolls-plugin.json").write_text(json.dumps(MANIFEST), encoding="utf-8")
        (source / "plugin.py").write_text(PLUGIN_CODE, encoding="utf-8")
        preview = self.cli("plugins", "--action", "install", "--source", source)
        self.assertEqual("~/src/demo", preview["plugin"]["source"])
        self.assert_no_home(preview["plugin"])
        sha = preview["plugin"]["sha256"]
        done = self.cli("plugins", "--action", "install", "--source", source, "--yes", "--expect", sha)
        self.assert_no_home(done["plugin"])
        listed = self.cli("plugins", "--action", "list")
        self.assertEqual("$GB_HOME/plugins", listed["plugins_dir"])
        self.assert_no_home(listed["plugins"])
        # plugins.json keeps the real path: update reads the origin from it again.
        state = json.loads((self.home / "plugins.json").read_text(encoding="utf-8"))
        self.assertEqual(str(source), state["sources"]["demo"]["source"])


class TildeProjectTests(unittest.TestCase):
    """`--project '~/…'` with a raw `~` (in quotes, `--project=~/…`, PowerShell) means the personal folder."""

    def test_project_with_tilde_is_expanded_once(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp).resolve()
            user, cwd = base / "home", base / "cwd"
            cwd.mkdir()
            env = {**os.environ, "HOME": str(user), "USERPROFILE": str(user)}
            done = subprocess.run(
                [*CLI_ARGV, "init-rules", "--project", "~/v/p"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                cwd=cwd,
                check=False,
            )
            self.assertEqual(0, done.returncode, done.stderr)
            self.assertEqual(str(user / "v" / "p" / "RULES.md"), json.loads(done.stdout)["rules"])
            self.assertTrue((user / "v" / "p" / "brolls").is_dir())
            self.assertFalse((cwd / "~").exists())
            status = subprocess.run(
                [*CLI_ARGV, "status", "--project=~/v/p"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                cwd=cwd,
                check=False,
            )
            self.assertEqual(0, status.returncode, status.stderr)
            self.assertFalse((cwd / "~").exists())

    def test_fallback_diagnostics_expand_the_project_too(self):
        with tempfile.TemporaryDirectory() as tmp:
            user = Path(tmp).resolve()
            with unittest.mock.patch.dict(os.environ, {"HOME": str(user), "USERPROFILE": str(user)}):
                for argv in (["gb", "status", "--project", "~/p"], ["gb", "status", "--project=~/p"]):
                    with self.subTest(argv=argv), unittest.mock.patch("sys.argv", argv):
                        self.assertEqual(str(user / "p"), cli._project_from_argv())  # pylint: disable=protected-access


class PluginsErrorTests(unittest.TestCase):
    """`plugins_error` of `capabilities` and of `doctor` comes out without the installation path."""

    def broken(self):
        home = loader.home_dir()
        return unittest.mock.patch.object(
            loader, "inventory", side_effect=ValueError(f"{home / 'plugins.json'} broken")
        ), unittest.mock.patch.object(loader, "entries", side_effect=ValueError(f"{home / 'plugins.json'} broken"))

    def test_capabilities_plugins_error_is_portable(self):
        inventory, _entries = self.broken()
        with inventory:
            manifest = capabilities.describe(cli.build_parser())
        self.assertEqual("$GB_HOME/plugins.json broken", manifest["plugins_error"])

    def test_doctor_plugins_error_is_portable(self):
        _inventory, entries = self.broken()
        result = {}
        with entries:
            commands._doctor_plugin_inventory(result, {"missing": [], "optional": []})  # pylint: disable=protected-access
        self.assertEqual("$GB_HOME/plugins.json broken", result["plugins_error"])


if __name__ == "__main__":
    unittest.main()
