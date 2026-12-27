"""A plugin's `print` never corrupts the JSON that the CLI writes to stdout.
A KeyboardInterrupt subclass raised by the plugin is the plugin's own failure."""

import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import ready_exit
from _paths import CLI_ARGV
from _plugin_pins import pin_plugins
from test_sdk_loader import MANIFEST, LoaderTestCase

from getbrolls.sdk.registry import get_registry

NOISY_MANIFEST = {**MANIFEST, "contributes": {"providers": ["demo"], "commands": ["hi"]}}
NOISY_PLUGIN = """
print("HELLO FROM PLUGIN IMPORT")

from getbrolls.sdk.contracts import ProviderCapabilities


class Source:
    name = "demo"
    capabilities = ProviderCapabilities(search=True)

    def __init__(self, api):
        self.api = api

    def search(self, query, limit, media):
        print("HELLO FROM SEARCH")
        return [self.api.candidate("demo", "1", "Demo " + query, "https://demo.example/v/1")]

    def resolve(self, url):
        return None

    def refresh(self, item):
        return item


def hi(args, ctx):
    print("HELLO FROM COMMAND")
    return {"ok": True}


def register(api):
    print("HELLO FROM REGISTER")
    api.provider(Source(api))
    api.command("hi", hi, "says hi")
"""

INTERRUPT_PLUGIN = """
class Fake(KeyboardInterrupt):
    pass


def register(api):
    raise Fake()
"""


class PluginStdoutTests(LoaderTestCase):
    def run_gb(self, *args):
        env = {**os.environ, "GB_HOME": str(self.home)}
        done = subprocess.run(
            [*CLI_ARGV, *args],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            check=False,
            timeout=120,
        )
        out = json.loads(done.stdout)
        # `doctor` exits 4 when something required is missing on this machine, with the JSON on stdout.
        expected = ready_exit(out) if args[0] == "doctor" else 0
        self.assertEqual(expected, done.returncode, done.stderr)
        return out, done.stderr

    def test_plugin_prints_go_to_stderr_and_json_stays_parseable(self):
        self.install(NOISY_MANIFEST, NOISY_PLUGIN)
        pin_plugins("demo")
        project = Path(tempfile.mkdtemp(prefix="gb-m8-"))
        self.addCleanup(__import__("shutil").rmtree, project, ignore_errors=True)
        for args, marker in (
            (("providers",), "HELLO FROM REGISTER"),
            (("doctor",), "HELLO FROM PLUGIN IMPORT"),
            (("search", "--provider", "demo", "--query", "sea", "--project", str(project)), "HELLO FROM SEARCH"),
            (("x", "demo", "hi"), "HELLO FROM COMMAND"),
        ):
            with self.subTest(args=args):
                out, err = self.run_gb(*args)
                self.assertIsInstance(out, dict)
                self.assertIn(marker, err)


class KeyboardInterruptSubclassTests(LoaderTestCase):
    def test_subclass_from_register_fails_only_the_plugin(self):
        self.install({**MANIFEST, "contributes": {}}, INTERRUPT_PLUGIN)
        pin_plugins("demo")
        with patch.dict(os.environ, {}):
            reg = get_registry()
        self.assertEqual("failed", reg.plugins["demo"]["status"])
        self.assertIn("youtube", reg.provider_names())


if __name__ == "__main__":
    unittest.main()
