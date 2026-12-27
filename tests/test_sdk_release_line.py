"""Release line: a plugin is only compatible if `requires_getbrolls` closes before the next minor.

- `manifest.LINE_CEILING` comes from the major.minor of the installed version (`2.6.x` -> `"2.7"`);
- the range needs an upper limit, and it cannot go past the ceiling (`<2.7`, `<=2.6.9`, `==2.6.2` work;
  `<3`, no limit, `<=2.7` and `>=2.7.3,<3` do not);
- `plugins --action new`, the bridges of the package and the examples declare ranges that work;
- the marketplace refuses an entry outside the line before any network access, with the same message, and an
  entry outside the line never comes out with `tier_verified`;
- this line has no remote official index: no origin gives `tier_verified`.
"""

import json
import unittest
from unittest.mock import patch

import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT
from test_sdk_install import git, head, write_plugin
from test_sdk_loader import MANIFEST
from test_sdk_marketplace_client import build_entry
from test_sdk_marketplace_install import REF, MarketInstallCase

from getbrolls import __version__
from getbrolls.sdk import manifest, marketplace, scaffold
from getbrolls.sdk import marketplace_install as mki

MAJOR, MINOR = (int(part) for part in __version__.split(".")[:2])
LINE = f"{MAJOR}.{MINOR}"
NEXT_LINE = f"{MAJOR}.{MINOR + 1}"
NEXT_MAJOR = f"{MAJOR + 1}"


def _spec_manifest(spec):
    return {"sdk_api": 1, "requires_getbrolls": spec, "platforms": None}


class LineCeilingTests(unittest.TestCase):
    def test_ceiling_is_the_next_minor_of_the_installed_version(self):
        self.assertEqual(NEXT_LINE, manifest.LINE_CEILING)

    def test_ranges_closed_inside_the_line_are_compatible(self):
        for spec in (
            f">={LINE},<{NEXT_LINE}",
            f">={LINE}.0,<{NEXT_LINE}.0",
            f"<{NEXT_LINE}",
            f">={LINE},<={LINE}.99",
            f"=={__version__}",
        ):
            with self.subTest(spec=spec):
                self.assertIsNone(manifest.line_problem(spec))
                self.assertIsNone(manifest.compatibility_problem(_spec_manifest(spec)))

    def test_ranges_open_to_a_newer_line_are_refused(self):
        for spec in (
            f">={LINE},<{NEXT_MAJOR}",
            f">={LINE}",
            f">={NEXT_LINE}.3,<{NEXT_MAJOR}",
            f">={LINE},<={NEXT_LINE}",
            f">={LINE},<{NEXT_LINE}.1",
            f">={LINE},>{LINE}.0",
        ):
            with self.subTest(spec=spec):
                problem = manifest.compatibility_problem(_spec_manifest(spec))
                self.assertIsNotNone(problem)
                assert problem is not None
                self.assertEqual(manifest.line_problem(spec), problem)
                self.assertIn(spec, problem)
                self.assertIn("newer line", problem)
                self.assertIn(f"<{NEXT_LINE}", problem)

    def test_the_line_check_comes_before_the_version_check(self):
        # `>=2.7.3,<3` does not accept the installed version either; the refusal names the line, which is the cause.
        problem = manifest.compatibility_problem(_spec_manifest(f">={NEXT_LINE}.3,<{NEXT_MAJOR}"))
        assert problem is not None
        self.assertIn("newer line", problem)

    def test_invalid_range_is_still_a_manifest_error(self):
        with self.assertRaises(manifest.ManifestError):
            manifest.line_problem("~2.6")


class ShippedRangesTests(unittest.TestCase):
    def test_scaffold_closes_the_range_at_the_next_minor(self):
        generated = scaffold._manifest("my_plugin", "provider")  # pylint: disable=protected-access
        self.assertEqual(f">={LINE},<{NEXT_LINE}", generated["requires_getbrolls"])
        self.assertIsNone(manifest.line_problem(generated["requires_getbrolls"]))

    def test_bundled_and_example_plugins_declare_ranges_inside_the_line(self):
        found = sorted((ROOT / "plugins").glob("*/*/getbrolls-plugin.json"))
        self.assertTrue(any(path.parent.parent.name == "bridges" for path in found))
        self.assertTrue(any(path.parent.parent.name == "examples" for path in found))
        for path in found:
            with self.subTest(plugin=path.parent.name):
                raw = json.loads(path.read_text(encoding="utf-8"))
                self.assertIsNone(manifest.line_problem(raw["requires_getbrolls"]))


class MarketplaceLineTests(MarketInstallCase):
    def test_entry_open_to_a_newer_line_is_refused_before_any_fetch(self):
        spec = f">={LINE},<{NEXT_MAJOR}"
        self.market(lambda e: {**e, "requires_getbrolls": spec})
        with self.no_network(), self.assertRaises(ValueError) as ctx:
            mki.install(REF, confirm=False, expect=None)
        self.assertEqual(f"Plugin demo: {manifest.line_problem(spec)}", str(ctx.exception))
        self.assertEqual([], self.plugin_dirs())

    def test_this_line_has_no_remote_official_index(self):
        self.assertEqual((), marketplace.OFFICIAL_INDEX_REPOS)
        self.assertFalse(marketplace.is_official(marketplace.OFFICIAL_INDEX_NAME, None))
        added = marketplace.add(str(self.official_named()))
        self.assertFalse(added["marketplace"]["official"])
        self.assertTrue(any("not an official index" in warning for warning in added["warnings"]))
        self.assertFalse(marketplace.search("demo")["results"][0]["tier_verified"])

    def test_an_entry_outside_the_line_is_never_verified(self):
        spec = f">={LINE},<{NEXT_MAJOR}"
        repo = self.official_named(requires=spec)
        with patch.object(marketplace, "OFFICIAL_INDEX_REPOS", (str(repo.resolve()),)):
            added = marketplace.add(str(repo))
            self.assertTrue(added["marketplace"]["official"])
            row = marketplace.search("demo")["results"][0]
        self.assertEqual(("official", False), (row["tier"], row["tier_verified"]))
        self.assertEqual("official (declared, not verified)", row["tier_label"])

    def official_named(self, requires=None):
        """Local marketplace named `getbrolls-plugins`, with `demo` declaring `requires` (or the default)."""
        repo = self.work / "official"
        plugin = {**MANIFEST, "requires_getbrolls": requires or MANIFEST["requires_getbrolls"]}
        write_plugin(repo / "plugins" / "demo", plugin)
        git(repo, "init", "--quiet")
        git(repo, "add", ".")
        git(repo, "commit", "--quiet", "-m", "plugin")
        entry = build_entry(repo, head(repo), tier="official")
        self.commit_index(repo, marketplace.OFFICIAL_INDEX_NAME, [entry])
        return repo


class DocumentedLineRulesTests(unittest.TestCase):
    def test_quickstart_quotes_the_refusal_the_cli_prints(self):
        spec = f">={LINE},<{NEXT_MAJOR}"
        problem = manifest.line_problem(spec)
        assert problem is not None
        template = problem.replace(spec, "<range>", 1).replace(__version__, "<version>", 1)
        quickstart = (ROOT / "docs" / "PLUGIN_DEV_QUICKSTART.md").read_text(encoding="utf-8")
        self.assertIn(template, quickstart)

    def test_sdk_says_this_line_has_no_remote_official_index(self):
        self.assertEqual((), marketplace.OFFICIAL_INDEX_REPOS)
        sdk = " ".join((ROOT / "docs" / "SDK.md").read_text(encoding="utf-8").split())
        self.assertIn("has no remote official index", sdk)
        self.assertIn("plugins in the package, pinned by hash", sdk)


if __name__ == "__main__":
    unittest.main()
