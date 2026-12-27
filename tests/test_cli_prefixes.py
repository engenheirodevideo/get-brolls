"""The flag prefixes of 2.5.0 still work: a new flag of 2.6 never makes one of them ambiguous (§2, pattern b)."""

import argparse
import json
import unittest

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT

from getbrolls.cli import build_parser

FIXTURE = ROOT / "tests" / "fixtures" / "cli_flags_v250.json"
MIN_PREFIX = 3  # `--x`: argparse does not abbreviate less than this


def _options(parser):
    return [
        option
        for action in parser._actions  # pylint: disable=protected-access
        for option in action.option_strings
        if option.startswith("--")
    ]


def _unique_prefixes(flag, flags):
    """Prefixes of `flag` that, in 2.5.0, matched only that flag (the whole flag included)."""
    return [
        flag[:size]
        for size in range(MIN_PREFIX, len(flag) + 1)
        if [other for other in flags if other.startswith(flag[:size])] == [flag]
    ]


def _resolves(prefix, flag, current):
    """Today argparse resolves `prefix` to `flag`: they are equal, or only `flag` starts with it and none equals it."""
    if prefix == flag:
        return flag in current
    return prefix not in current and [option for option in current if option.startswith(prefix)] == [flag]


class V250PrefixTests(unittest.TestCase):
    def setUp(self):
        self.v250 = json.loads(FIXTURE.read_text(encoding="utf-8"))
        self.parser = build_parser()
        sub = next(a for a in self.parser._actions if isinstance(a, argparse._SubParsersAction))  # pylint: disable=protected-access
        self.subparsers = sub.choices

    def test_every_v250_subcommand_still_exists(self):
        self.assertLessEqual(set(self.v250["subcommands"]), set(self.subparsers))

    def test_v250_unique_prefixes_still_resolve(self):
        cases = [("(root)", self.v250["top_level"], _options(self.parser))]
        cases += [
            (name, flags, _options(self.subparsers[name])) for name, flags in sorted(self.v250["subcommands"].items())
        ]
        for name, flags, current in cases:
            for flag in flags:
                for prefix in _unique_prefixes(flag, flags):
                    with self.subTest(command=name, prefix=prefix):
                        self.assertTrue(_resolves(prefix, flag, current), f"{prefix} no longer leads to {flag}")

    def test_a_real_abbreviated_line_still_parses(self):
        args = self.parser.parse_args(["search", "--proj", "p", "--que", "cat", "--lim", "3"])
        self.assertEqual(("p", "cat", 3), (args.project, args.query, args.limit))
