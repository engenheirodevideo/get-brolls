"""The public texts outside the README: contribution policy, `llms.txt`, changelog, citation, package descriptions."""

import json
import re
import tomllib
import unittest

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT

from getbrolls import __version__

REPO = "https://github.com/engenheirodevideo/get-brolls"
RAW = "https://raw.githubusercontent.com/engenheirodevideo/get-brolls/main/"
# Limit of `description` in the Agent Skills format: above it, an agent may refuse or cut the skill.
SKILL_DESCRIPTION_MAX = 1024
POSITIONING = "The video engineer's AI video editing tool"
PROMISE = "the exact B-roll for each line of"


def _read(relative):
    return (ROOT / relative).read_text(encoding="utf-8")


class ContributionPolicyTests(unittest.TestCase):
    def test_the_policy_and_the_template_refuse_outside_code_and_name_what_is_welcome(self):
        policy = _read("CONTRIBUTING.md")
        self.assertIn("Outside code is not accepted", policy)
        for heading in ("Bug reports", "Suggestions", "Security reports", "Plugins", "Forks"):
            self.assertIn(f"**{heading}", policy, heading)
        self.assertIn("(docs/DEVELOPMENT.md)", policy)
        template = _read(".github/PULL_REQUEST_TEMPLATE.md")
        self.assertIn("does not accept outside code", template.split("## ", 1)[0])
        self.assertIn(f"{REPO}/issues/new/choose", template)

    def test_no_document_still_invites_a_pull_request(self):
        for relative in ("README.md", "README.pt-BR.md", "CONTRIBUTING.md", "docs/README.md", "llms.txt"):
            self.assertNotRegex(
                _read(relative), r"(?i)by sending a PR|PRs? (?:are )?welcome|pull requests? (?:are )?welcome"
            )


class LlmsTxtTests(unittest.TestCase):
    def test_it_starts_with_the_name_and_a_summary(self):
        lines = _read("llms.txt").splitlines()
        self.assertEqual("# GET B-ROLLS", lines[0])
        self.assertTrue(lines[2].startswith(f"> {POSITIONING}"), lines[2])
        self.assertIn(PROMISE, lines[2])

    def test_every_repository_link_points_to_a_file_that_exists(self):
        links = re.findall(r"\]\((https://[^)\s]+)\)", _read("llms.txt"))
        inside = [link.removeprefix(RAW) for link in links if link.startswith(RAW)]
        self.assertGreaterEqual(len(inside), 10)
        for relative in inside:
            self.assertTrue((ROOT / relative).is_file(), relative)
        self.assertFalse([link for link in links if link.startswith(REPO)], "use the raw text, which agents read whole")


class ChangelogTests(unittest.TestCase):
    def test_the_current_version_has_a_dated_section_and_versions_go_from_new_to_old(self):
        found = re.findall(r"^## (\d+)\.(\d+)\.(\d+) \(\d{4}-\d{2}-\d{2}\)$", _read("CHANGELOG.md"), re.MULTILINE)
        versions = [tuple(map(int, parts)) for parts in found]
        self.assertEqual(sorted(versions, reverse=True), versions)
        self.assertEqual(__version__, ".".join(map(str, versions[0])))


class DescriptionTests(unittest.TestCase):
    def test_the_skill_description_fits_the_format_limit(self):
        for relative in ("SKILL.md", "skills/get-brolls/SKILL.md"):
            match = re.search(r"^description: '(.*)'$", _read(relative), re.MULTILINE)
            self.assertIsNotNone(match, relative)
            text = match.group(1).replace("''", "'") if match else ""
            self.assertLessEqual(len(text), SKILL_DESCRIPTION_MAX, relative)

    def test_every_package_describes_the_same_product(self):
        plugin = json.loads(_read(".claude-plugin/plugin.json"))["description"]
        market = json.loads(_read(".claude-plugin/marketplace.json"))["plugins"][0]["description"]
        self.assertEqual(plugin, market)
        texts = {
            "PyPI": tomllib.loads(_read("pyproject.toml"))["project"]["description"],
            "npm": json.loads(_read("packaging/npm/package.json"))["description"],
            "plugin": plugin,
        }
        for name, text in texts.items():
            self.assertTrue(text.startswith(POSITIONING), name)
            self.assertIn("AI agents", text, name)
            self.assertIn(PROMISE, text, name)
            self.assertLessEqual(len(text), 255, name)

    def test_no_text_promises_that_nothing_is_downloaded_before_the_approval(self):
        """A preview may download working media: only the final clip waits for the approval."""
        for relative in ("README.md", "llms.txt", "SKILL.md", "packaging/PYPI.md", "packaging/npm/README.md"):
            self.assertNotRegex(_read(relative), r"(?i)only downloads? after|nothing is downloaded (?:before|until)")

    def test_the_citation_names_the_product_the_license_and_the_repository(self):
        citation = _read("CITATION.cff")
        for line in ('title: "GET B-ROLLS"', "license: AGPL-3.0-only", f'repository-code: "{REPO}"', "type: software"):
            self.assertIn(line, citation.splitlines(), line)


if __name__ == "__main__":
    unittest.main()
