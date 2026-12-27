"""`gb plugins`: inventory without running code, enable in two steps, check of a folder."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _paths import CLI_ARGV
from _plugin_pins import pin_plugins
from test_sdk_install import git, head, write_plugin
from test_sdk_loader import MANIFEST, LoaderTestCase

from getbrolls import runtime


class PluginsCommandTests(LoaderTestCase):
    def env(self):
        return {"GB_HOME": str(self.home)}

    def test_list_shows_disabled_plugin_without_running_it(self):
        self.install(code="raise SystemExit('should not run')\n")
        out = run_cli("plugins", "--action", "list", env=self.env())
        self.assertEqual([("demo", "disabled")], [(p["id"], p["status"]) for p in out["plugins"]])

    def test_enable_needs_yes_then_provider_shows_up(self):
        self.install()
        preview = run_cli("plugins", "--action", "enable", "--id", "demo", env=self.env())
        self.assertFalse(preview["enabled"])
        done = run_cli("plugins", "--action", "enable", "--id", "demo", "--yes", env=self.env())
        self.assertTrue(done["enabled"])
        providers = run_cli("providers", env=self.env())
        self.assertEqual("demo", providers["demo"]["plugin"])
        doctor = run_cli("doctor", env=self.env())
        self.assertEqual("enabled", doctor["plugins"][0]["status"])

    def test_check_reports_collision_without_enabling(self):
        folder = self.install({**MANIFEST, "id": "demo"})
        out = run_cli("plugins", "--action", "check", "--path", folder, env=self.env())
        self.assertTrue(out["ok"])
        self.assertFalse((self.home / "plugins.json").exists())

    def test_check_surfaces_the_plugins_own_error_instead_of_internal_error(self):
        """A RuntimeError raised by `register()` must not become INTERNAL_ERROR (exit 3, an
        internal bug): it is an error of the plugin, exit 1, with its type and message visible."""
        folder = self.install(code="def register(api):\n    raise RuntimeError('boom')\n")
        err = run_cli("plugins", "--action", "check", "--path", folder, expect=1, env=self.env())
        self.assertNotEqual("INTERNAL_ERROR", err.get("error_code"))
        self.assertIn("RuntimeError", err["error"])
        self.assertIn("boom", err["error"])

    def test_missing_id_is_a_clear_error(self):
        err = run_cli("plugins", "--action", "enable", expect=2, env=self.env())
        self.assertIn("--id", json.dumps(err, ensure_ascii=False))

    def test_doctor_without_plugins_keeps_its_shape(self):
        doctor = run_cli("doctor", env=self.env())
        self.assertNotIn("plugins", doctor)

    def test_doctor_survives_a_corrupt_plugins_json(self):
        self.install()
        (self.home / "plugins.json").write_bytes(b"{")
        doctor = run_cli("doctor", env=self.env())
        self.assertNotIn("plugins", doctor)
        self.assertIn("plugins.json", doctor["plugins_error"])

    def test_list_note_says_status_is_pre_load(self):
        """`plugins --action list` never runs code; the note makes clear that the status there
        is from before the load, and points to `doctor` for the real result of the load."""
        self.install()
        out = run_cli("plugins", "--action", "list", env=self.env())
        self.assertIn("note", out)
        self.assertIn("doctor", out["note"])

    def test_provider_import_sys_exit_does_not_crash_the_cli(self):
        """`sys.exit(0)` while the plugin is imported must not end the process with an empty
        stdout: `providers` and `doctor` still answer with the built-ins."""
        self.install(code="import sys\n\nsys.exit(0)\n")
        pin_plugins("demo")
        env = {**self.env(), "GB_PLUGINS": "demo"}
        out = run_cli("providers", env=env)
        self.assertIn("youtube", out)
        doctor = run_cli("doctor", env=env)
        self.assertEqual("failed", doctor["plugins"][0]["status"])
        self.assertIn("SystemExit", doctor["plugins"][0]["reason"])

    def test_doctor_overlays_failed_status_and_reason_over_the_preload_inventory(self):
        """`plugins.json` marks the plugin as enabled (before the load: "enabled"), but its
        register() raises: the doctor must show the real result of the load."""
        self.install(code="def register(api):\n    raise RuntimeError('boom')\n")
        pin_plugins("demo")
        doctor = run_cli("doctor", env={**self.env(), "GB_PLUGINS": "demo"})
        self.assertEqual("failed", doctor["plugins"][0]["status"])
        self.assertIn("RuntimeError", doctor["plugins"][0]["reason"])

    def test_preset_selected_via_env_file_is_accepted(self):
        """`--preset` is not stuck with a `choices=` calculated BEFORE the `.env` is read;
        `GB_PLUGINS` in an `--env-file` only filters plugins already enabled (with a pin).
        Offline: the candidate comes from the search of the test plugin itself, never from YouTube."""
        self.install()
        pin_plugins("demo")
        project = Path(tempfile.mkdtemp(prefix="gb-project-"))
        self.addCleanup(__import__("shutil").rmtree, project, ignore_errors=True)
        env_file = project / "plugins.env"
        env_file.write_text("GB_PLUGINS=demo\n", encoding="utf-8")

        found = run_cli("search", "--provider", "demo", "--query", "sea", project=project, env=self.env())
        candidate = found["items"][0]["id"]
        result = run_cli(
            "--env-file",
            str(env_file),
            "permit",
            "--candidate",
            candidate,
            "--preset",
            "demo",
            project=project,
            env=self.env(),
        )
        self.assertEqual("permitted", result["rights"]["status"])
        env_file.write_text("GB_PLUGINS=off\n", encoding="utf-8")
        # Outside the selection, the name becomes a usage error: it comes from argparse, before the project.
        done = subprocess.run(
            [
                *CLI_ARGV,
                "--env-file",
                str(env_file),
                "permit",
                "--candidate",
                candidate,
                "--preset",
                "demo",
                "--project",
                str(project),
            ],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, **self.env()},
            check=False,
            timeout=120,
        )
        self.assertEqual(2, done.returncode)
        self.assertIn("invalid choice: 'demo'", done.stderr)


@unittest.skipUnless(shutil.which("git"), "git required")
class PluginsPinFlagsTests(LoaderTestCase):
    def env(self):
        return {"GB_HOME": str(self.home)}

    def test_cli_install_with_commit_ref_subdir_records_origin(self):
        root = Path(tempfile.mkdtemp(prefix="gb-cli-mono-"))
        self.addCleanup(runtime.force_rmtree, root)
        write_plugin(root / "plugins" / "demo")
        git(root, "init", "--quiet")
        git(root, "add", ".")
        git(root, "commit", "--quiet", "-m", "mono")
        git(root, "branch", "stable")
        commit = head(root)
        flags = ("--source", root, "--commit", commit, "--ref", "stable", "--subdir", "plugins/demo")
        preview = run_cli("plugins", "--action", "install", *flags, env=self.env())
        self.assertEqual(("stable", "plugins/demo"), (preview["plugin"]["ref"], preview["plugin"]["subdir"]))
        run_cli(
            "plugins", "--action", "install", *flags, "--yes", "--expect", preview["plugin"]["sha256"], env=self.env()
        )
        state = json.loads((self.home / "plugins.json").read_text(encoding="utf-8"))
        self.assertEqual(
            {"source": str(root.resolve()), "commit": commit, "ref": "stable", "subdir": "plugins/demo"},
            state["sources"]["demo"],
        )

    def test_subdir_without_source_is_usage_error_exit_2(self):
        for args in (
            ("--action", "install", "--subdir", "plugins/demo"),
            ("--action", "install", "--ref", "main"),
            ("--action", "update", "--id", "demo", "--subdir", "x"),
            ("--action", "update", "--id", "demo", "--ref", "main"),
            ("--action", "enable", "--id", "demo", "--commit", "0" * 40),
        ):
            with self.subTest(args=args):
                err = run_cli("plugins", *args, expect=2, env=self.env())
                self.assertEqual("USAGE_ERROR", err["error_code"])


if __name__ == "__main__":
    unittest.main()
