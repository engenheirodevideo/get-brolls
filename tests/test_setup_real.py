"""The real `setup`, with network: it only runs with `GB_REAL_SETUP_TESTS=1`.

Installs the yt-dlp venv and the Playwright CLI (when there is npm) in a temporary `GB_HOME`,
checks that both answer, that the second run redoes nothing, that `--where` points
to the runtime and that `--upgrade ytdlp` records the version in the marker.
"""

import json
import os
import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import cli

ENABLED = os.environ.get("GB_REAL_SETUP_TESTS") == "1"


def _setup(home, *args):
    env = {key: value for key, value in os.environ.items() if key not in ("GB_RUNTIME_DIR", "GB_YTDLP_PATH")}
    env.pop("GB_VENV_PATH", None)
    env["GB_HOME"] = str(home)
    return subprocess.run(
        cli("setup", *args), capture_output=True, text=True, encoding="utf-8", env=env, timeout=1800, check=False
    )


@unittest.skipUnless(ENABLED, "network: set GB_REAL_SETUP_TESTS=1 to run")
class RealSetupTests(unittest.TestCase):
    def check_tools(self, payload):
        """The installed Playwright CLI answers; without npm (or with Node < 22) this part is left out."""
        tools = next(e for e in payload["installed"] if e["part"] == "tools")
        if shutil.which("npm"):
            self.assertIn(tools["status"], ("installed", "skipped"), tools)
        if tools["status"] == "installed":
            bin_dir = Path(tools["path"]) / "node_modules" / ".bin"
            cli_path = next(p for p in (bin_dir / "playwright-cli.cmd", bin_dir / "playwright-cli") if p.exists())
            probe = subprocess.run([str(cli_path), "--version"], capture_output=True, timeout=120, check=False)
            self.assertEqual(0, probe.returncode)
        return tools

    def test_real_setup_installs_runs_and_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp) / "home"
            done = _setup(home)
            self.assertIn(done.returncode, (0, 4), done.stderr)
            venv = next(e for e in json.loads(done.stdout)["installed"] if e["part"] == "venv")
            self.assertEqual("installed", venv["status"], venv)
            folder = Path(venv["path"])
            self.assertTrue(folder.is_relative_to(home / "runtime"))
            ytdlp = next(p for p in (folder / "bin" / "yt-dlp", folder / "Scripts" / "yt-dlp.exe") if p.exists())
            probe = subprocess.run([str(ytdlp), "--version"], capture_output=True, timeout=120, check=False)
            self.assertEqual(0, probe.returncode)
            tools = self.check_tools(json.loads(done.stdout))

            started = time.monotonic()
            again = _setup(home)
            # Far from what an installation takes; a busy computer needs some of it only to start Python and Node.
            self.assertLess(time.monotonic() - started, 60)
            venv = next(e for e in json.loads(again.stdout)["installed"] if e["part"] == "venv")
            self.assertEqual("already", venv["status"], venv)
            if tools["status"] == "installed":
                again_tools = next(e for e in json.loads(again.stdout)["installed"] if e["part"] == "tools")
                self.assertEqual("already", again_tools["status"], again_tools)

            where = _setup(home, "--where", "venv")
            self.assertEqual(0, where.returncode, where.stderr)
            self.assertTrue(Path(json.loads(where.stdout)["path"]).is_relative_to(home / "runtime"))

            self.check_upgrade(home, folder)

    def check_upgrade(self, home, folder):
        """The real `--upgrade ytdlp`: `upgraded`, or `unchanged` when the pinned version is already the newest."""
        upgraded = _setup(home, "--upgrade", "ytdlp")
        self.assertIn(upgraded.returncode, (0, 4), upgraded.stderr)
        upgrade = json.loads(upgraded.stdout)["upgrade"]
        # With no version in the index newer than the pinned one, the honest answer is `unchanged` (with a warning).
        self.assertIn(upgrade["status"], ("upgraded", "unchanged"), upgrade)
        marker = json.loads((folder.parent / ".getbrolls-runtime-venv.json").read_text(encoding="utf-8"))
        self.assertEqual("ready", marker["status"])
        if upgrade["status"] == "upgraded":
            self.assertTrue(marker["upgraded"]["yt-dlp"])
        else:
            self.assertTrue(upgrade["warnings"])
            self.assertEqual(upgrade["previous"], upgrade["version"])


if __name__ == "__main__":
    unittest.main()
