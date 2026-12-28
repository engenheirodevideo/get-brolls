"""The CLI explains itself: help, version, the doctor verdict and useful errors."""

import argparse
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import

# import effect: puts scripts/ on sys.path
from _paths import CLI, CLI_ARGV, ROOT, WHEEL_MODE  # noqa: F401  # pylint: disable=unused-import

from getbrolls import __version__, media, social
from getbrolls.cli import FORMAT_GATE_SUBCOMMANDS, SUMMARIES, build_parser
from getbrolls.commands import doctor_summary
from getbrolls.http import ProviderError


def subparsers(parser):
    for action in parser._actions:
        if isinstance(action, argparse._SubParsersAction):
            return action
    raise AssertionError("parser without subcommands")


class HelpContractTests(unittest.TestCase):
    def test_every_subcommand_declares_help(self):
        action = subparsers(build_parser())
        described = {choice.dest for choice in action._choices_actions}
        self.assertEqual(set(action.choices), described)
        for choice in action._choices_actions:
            self.assertTrue(choice.help, f"subcommand without help: {choice.dest}")
            self.assertEqual(SUMMARIES[choice.dest], choice.help)

    def test_every_subcommand_argument_declares_help(self):
        missing = []
        for name, parser in subparsers(build_parser()).choices.items():
            for argument in parser._actions:
                if isinstance(argument, argparse._HelpAction):
                    continue
                if not argument.help:
                    missing.append(f"{name} {argument.option_strings}")
        self.assertEqual([], missing, "arguments without help")

    def test_root_options_declare_help(self):
        for argument in build_parser()._actions:
            if isinstance(argument, (argparse._HelpAction, argparse._SubParsersAction)):
                continue
            self.assertTrue(argument.help, argument.option_strings)

    def test_version_flag_prints_package_version(self):
        done = subprocess.run(
            [*CLI_ARGV, "--version"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(0, done.returncode, done.stderr)
        self.assertTrue(done.stdout.startswith(f"getbrolls {__version__} (Python "), done.stdout)
        self.assertIn("data: wheel" if WHEEL_MODE else "data: checkout", done.stdout)


class DoctorVerdictTests(unittest.TestCase):
    def payload(self):
        done = subprocess.run(
            [*CLI_ARGV, "doctor"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            timeout=120,
            check=False,
        )
        payload = json.loads(done.stdout)
        # 4 is `doctor` saying that something required is missing, with the JSON on stdout.
        self.assertEqual(4 if payload["summary"]["missing"] else 0, done.returncode, done.stderr)
        return payload

    def test_doctor_reports_skill_version_and_python(self):
        payload = self.payload()
        self.assertEqual(__version__, payload["get_brolls"])
        self.assertEqual(sys.version.split()[0], payload["python"])
        self.assertNotIn("runtime", payload)

    def test_doctor_summary_comes_first_with_three_lists(self):
        payload = self.payload()
        self.assertEqual("summary", next(iter(payload)))
        summary = payload["summary"]
        self.assertEqual(["ok", "missing", "optional"], list(summary)[:3])
        # `do` appears only when the installer has something to do (the venv is missing or out of date).
        self.assertLessEqual(set(summary) - {"ok", "missing", "optional"}, {"do"})
        for key in ("ok", "missing", "optional"):
            self.assertIsInstance(summary[key], list)
        for entry in summary["missing"]:
            self.assertTrue(entry["fix"])
            self.assertTrue(entry["note"])
        self.assertEqual(set(), set(summary["ok"]) & {entry["item"] for entry in summary["missing"]})

    def test_missing_playwright_names_installer_and_impact(self):
        summary = doctor_summary({"playwright-cli": False, "ffmpeg": True})
        entry = next(e for e in summary["missing"] if e["item"] == "playwright-cli")
        self.assertIn("install.ps1" if os.name == "nt" else "install.sh", entry["fix"])
        self.assertIn("Instagram is not available without it", entry["note"])
        self.assertIn("ffmpeg", summary["ok"])

    def test_unset_provider_keys_are_optional_not_missing(self):

        environment = {
            key: value for key, value in os.environ.items() if key not in ("PEXELS_API_KEY", "PIXABAY_API_KEY")
        }
        with mock.patch.dict(os.environ, environment, clear=True):
            summary = doctor_summary({"ffmpeg": True})
        optional = {entry["item"] for entry in summary["optional"]}
        self.assertIn("PEXELS_API_KEY", optional)
        self.assertIn("PIXABAY_API_KEY", optional)
        self.assertNotIn("PEXELS_API_KEY", {entry["item"] for entry in summary["missing"]})


class ActionableErrorTests(unittest.TestCase):
    def test_missing_ytdlp_names_the_installer(self):
        # The suite points `GB_YTDLP_PATH` at a fake yt-dlp (`_isolation`); here the test is about a missing yt-dlp.
        self.enterContext(mock.patch.dict(os.environ))
        os.environ.pop("GB_YTDLP_PATH", None)
        original_local = social.local_ytdlp
        original_which = social.shutil.which
        social.local_ytdlp = lambda root=None: None
        social.shutil.which = lambda name: None
        try:
            with self.assertRaises(ProviderError) as raised:
                social.command()
        finally:
            social.local_ytdlp = original_local
            social.shutil.which = original_which
        message = str(raised.exception)
        self.assertIn("install.sh", message)
        self.assertIn("install.ps1", message)
        self.assertIn("/plugin update", message)
        self.assertIn("$GB_HOME/runtime", message)
        self.assertNotIn("reinstall", message.lower())

    def test_absent_ffmpeg_is_distinguishable_from_bad_range(self):

        with self.assertRaises(ValueError) as absent:
            media.run(["ffmpeg-missing-getbrolls", "-version"])
        self.assertIn("not found", str(absent.exception))
        self.assertIn("doctor", str(absent.exception))

        with self.assertRaises(ValueError) as failed:
            media.run([sys.executable, "-c", "raise SystemExit(3)"])
        self.assertNotIn("not found", str(failed.exception))
        self.assertIn("doctor", str(failed.exception))


# `--confirm-format-change` appears in `--help` only where it has an effect.
#
# `execute()` (commands.py) reaches `sync_formats` only after the early returns of
# `serve`, `queue`, `init-rules`, `init-brief`, `brief`, `learn`, `library` and
# `rules`, and past `READ_ONLY_CONSULTS` (`references`, `inspect`). There the flag is
# still accepted, because scripts and agents already pass it to them today, but it is
# left out of the help text because it never had an effect there.

# Subcommands that accept `--project` but return before `sync_formats` (or are in
# `READ_ONLY_CONSULTS`): the flag is still accepted for compatibility, but hidden.
NO_OP_SUBCOMMANDS = (
    "serve",
    "queue",
    "init-rules",
    "init-brief",
    "brief",
    "learn",
    "library",
    "rules",
    "references",
    "inspect",
)


def _help_text(subcommand):
    return subparsers(build_parser()).choices[subcommand].format_help()


class ConfirmFormatChangeHelpTests(unittest.TestCase):
    def test_flag_appears_in_help_of_every_format_gate_subcommand(self):
        for subcommand in FORMAT_GATE_SUBCOMMANDS:
            with self.subTest(subcommand=subcommand):
                self.assertIn("--confirm-format-change", _help_text(subcommand))

    def test_flag_is_hidden_from_help_of_no_op_subcommands(self):
        for subcommand in NO_OP_SUBCOMMANDS:
            with self.subTest(subcommand=subcommand):
                text = _help_text(subcommand)
                self.assertNotIn("--confirm-format-change", text)

    def test_flag_still_parses_on_a_no_op_subcommand(self):
        parser = build_parser()
        for subcommand in NO_OP_SUBCOMMANDS:
            with self.subTest(subcommand=subcommand):
                extra = []
                if subcommand == "queue":
                    extra = ["--action", "status"]
                elif subcommand == "inspect":
                    extra = ["--url", "https://example.org/a"]
                elif subcommand == "library":
                    extra = ["--search", "term"]
                try:
                    parsed = parser.parse_args(
                        [subcommand, "--project", "/tmp/whatever", "--confirm-format-change", *extra]
                    )
                except SystemExit as exc:
                    self.fail(f"{subcommand} rejected --confirm-format-change: SystemExit({exc.code})")
                self.assertTrue(getattr(parsed, "confirm_format_change", False))


if __name__ == "__main__":
    unittest.main()
