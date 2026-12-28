"""`permit --preset <unknown>` is a usage error, as in 2.5.0: nothing in the
project is opened, locked or recorded, and no `brolls/` is created.

Outside a terminal (as here, with captured stdout) the usage error goes out as JSON
on stderr; `error` and `error_en` hold the argparse message byte for byte."""

import argparse
import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _paths import CLI_ARGV
from test_sdk_loader import LoaderTestCase

from getbrolls.presets import PERMIT_PRESETS
from getbrolls.sdk import loader


def argparse_choice_error(name, choices):
    """The error line that the 2.5.0 parser (`--preset` with `choices=`) printed."""

    parser = argparse.ArgumentParser(prog="getbrolls")
    sub = parser.add_subparsers(dest="command")
    sub.add_parser("permit").add_argument("--preset", choices=choices)
    stderr = io.StringIO()
    with contextlib.redirect_stderr(stderr), contextlib.suppress(SystemExit):
        parser.parse_args(["permit", "--preset", name])
    return stderr.getvalue().strip().splitlines()[-1].split("error: ", 1)[1]


def permit_stderr(folder, name, env=None):
    return subprocess.run(
        [*CLI_ARGV, "permit", "--project", str(folder), "--candidate", "x", "--preset", name],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env={**os.environ, **(env or {})},
        check=False,
        timeout=120,
    )


class UnknownPresetTests(unittest.TestCase):
    def test_unknown_preset_is_a_usage_error_that_touches_nothing(self):
        folder = Path(tempfile.mkdtemp(prefix="gb-preset-"))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        done = permit_stderr(folder, "doesnotexist")
        self.assertEqual(2, done.returncode)
        payload = json.loads(done.stderr)
        self.assertEqual("USAGE_ERROR", payload["error_code"])
        self.assertIn("usage: getbrolls permit", payload["usage"])
        self.assertIn("invalid choice: 'doesnotexist'", payload["error_en"])
        self.assertEqual(payload["error_en"], payload["error"])
        self.assertEqual("", done.stdout)
        self.assertEqual([], sorted(p.name for p in folder.iterdir()))

    def test_message_is_byte_identical_to_the_argparse_choices_error(self):
        folder = Path(tempfile.mkdtemp(prefix="gb-preset-"))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        payload = json.loads(permit_stderr(folder, "doesnotexist").stderr)
        self.assertEqual(argparse_choice_error("doesnotexist", sorted(PERMIT_PRESETS)), payload["error_en"])


class UnknownPresetWithPluginTests(LoaderTestCase):
    def test_plugin_presets_join_the_quoted_list(self):
        self.install()
        loader.enable("demo", confirm=True)
        folder = Path(tempfile.mkdtemp(prefix="gb-preset-"))
        self.addCleanup(shutil.rmtree, folder, ignore_errors=True)
        done = permit_stderr(folder, "doesnotexist", env={"GB_HOME": str(self.home)})
        self.assertEqual(2, done.returncode)
        expected = argparse_choice_error("doesnotexist", sorted({*PERMIT_PRESETS, "demo"}))
        self.assertEqual(expected, json.loads(done.stderr)["error_en"])
        self.assertIn("demo", expected)


if __name__ == "__main__":
    unittest.main()
