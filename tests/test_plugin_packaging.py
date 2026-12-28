import json
import re
import unittest

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT

from getbrolls import __version__

PLUGIN_JSON = ROOT / ".claude-plugin" / "plugin.json"
MARKETPLACE_JSON = ROOT / ".claude-plugin" / "marketplace.json"
COMMANDS = ROOT / "commands"
SETUP_COMMAND = COMMANDS / "get-brolls-setup.md"
REFERENCES = ROOT / "references"
MIRROR_SKILL = ROOT / "skills" / "get-brolls" / "SKILL.md"
PLUGIN_NAME = "get-brolls"
SKILL_NAME = "get-brolls"


def frontmatter_field(path, field):
    text = path.read_text(encoding="utf-8")
    match = re.search(r"^---\n(.*?)\n---\n", text, re.DOTALL)
    assert match, f"{path} without frontmatter"
    for line in match.group(1).splitlines():
        stripped = line.strip()
        if stripped.startswith(field + ":"):
            return stripped.split(":", 1)[1].strip().strip('"')
    return None


class PluginManifestTests(unittest.TestCase):
    def test_plugin_manifest_valid(self):
        data = json.loads(PLUGIN_JSON.read_text(encoding="utf-8"))
        self.assertEqual(data["name"], PLUGIN_NAME)
        self.assertEqual(data["version"], __version__)
        for key in ("description", "author", "repository", "license"):
            self.assertIn(key, data)

    def test_marketplace_valid(self):
        data = json.loads(MARKETPLACE_JSON.read_text(encoding="utf-8"))
        self.assertEqual(data["name"], "engenheirodevideo")
        self.assertIn("name", data["owner"])
        entries = [p for p in data["plugins"] if p["name"] == PLUGIN_NAME]
        self.assertEqual(len(entries), 1)
        self.assertEqual(entries[0]["source"], "./")
        self.assertEqual(entries[0].get("version"), __version__)

    def test_plugin_keeps_the_name_get_brolls(self):
        """The plugin stays `get-brolls` (`/get-brolls:*`); `getbrolls` is only the terminal command."""
        plugin = json.loads(PLUGIN_JSON.read_text(encoding="utf-8"))
        marketplace = json.loads(MARKETPLACE_JSON.read_text(encoding="utf-8"))
        self.assertEqual("get-brolls", plugin["name"])
        self.assertEqual(["get-brolls"], [p["name"] for p in marketplace["plugins"]])
        self.assertNotIn("renames", marketplace)
        self.assertTrue(re.fullmatch(r"[A-Za-z0-9._-]+", PLUGIN_NAME))
        for skill in (ROOT / "SKILL.md", MIRROR_SKILL):
            self.assertEqual(SKILL_NAME, frontmatter_field(skill, "name"), skill)
        self.assertTrue(MIRROR_SKILL.is_file())

    def test_docs_use_the_plugin_namespace(self):
        """The texts on installation and use say `get-brolls`; the plugin name `getbrolls` does not come back."""
        documents = [
            path
            for pattern in ("*.md", "docs/*.md", "commands/*.md", "references/*.md", "skills/**/*.md", "eval/README.md")
            for path in ROOT.glob(pattern)
        ]
        stale = re.compile(r"getbrolls@engenheirodevideo|/getbrolls:|cache/engenheirodevideo/getbrolls/")
        offenders = [
            str(path.relative_to(ROOT)) for path in documents if stale.search(path.read_text(encoding="utf-8"))
        ]
        self.assertEqual([], offenders, "the plugin name `getbrolls` is back in: " + ", ".join(offenders))
        for name in ("README.pt-BR.md", "README.md", "docs/GUIDE.md"):
            self.assertIn("/plugin install get-brolls@engenheirodevideo", (ROOT / name).read_text(encoding="utf-8"))


class SetupCommandTests(unittest.TestCase):
    def test_setup_command_is_discoverable_and_complete(self):
        self.assertTrue(SETUP_COMMAND.is_file(), "commands/get-brolls-setup.md is missing")
        self.assertEqual("get-brolls-setup", frontmatter_field(SETUP_COMMAND, "name"))
        self.assertTrue(frontmatter_field(SETUP_COMMAND, "description"))
        body = SETUP_COMMAND.read_text(encoding="utf-8")
        for marker in (
            '"${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" setup --check',
            '"${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" setup\n',
            '"${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" doctor',
            "summary",
        ):
            self.assertIn(marker, body, f"step missing in the setup command: {marker}")

    def test_setup_command_reads_the_whole_doctor_verdict(self):
        """The doctor exits 4 with open items and the JSON on stdout: the command does not stop there."""
        body = SETUP_COMMAND.read_text(encoding="utf-8")
        for marker in ("code 4", "items are missing", "`summary`", "do not stop", "$GB_HOME/.env"):
            self.assertIn(marker, body, f"setup does not read code 4: {marker}")
        self.assertNotRegex(body, r"(?i)\bstop at the first\b|\bstop (?:if|when) (?:one|any)[^.]* fails\b")

    def test_setup_command_uses_the_shared_runtime(self):
        """The runtime lives in $GB_HOME/runtime: `/plugin update` does not ask for a new installation."""
        body = SETUP_COMMAND.read_text(encoding="utf-8")
        self.assertIn("$GB_HOME/runtime", body)
        self.assertIn("survives `/plugin update`", body)
        self.assertIn("run it again only if `doctor` reports", body)
        self.assertIn("$GB_HOME", frontmatter_field(SETUP_COMMAND, "description") or "")
        for stale in (
            "inside the plugin folder",
            "after each `/plugin update`",
            "after every `/plugin update`",
            "install.sh",
        ):
            self.assertNotIn(stale, body)

    def test_skill_environment_names_the_doctor_exit_code(self):
        for skill in (ROOT / "SKILL.md", ROOT / "skills" / "get-brolls" / "SKILL.md"):
            body = skill.read_text(encoding="utf-8")
            section = body.split("## Environment\n", 1)[1].split("\n## ", 1)[0]
            for marker in ("code 4", "`summary.missing`", "`ready`"):
                self.assertIn(marker, section, f"{skill.name}: {marker}")
            self.assertIn("getbrolls", body.split("## Step 2", 1)[1].split("\n## ", 1)[0])

    def test_every_command_is_discoverable(self):
        """Every plugin command has name/description and runs from the root of the plugin."""
        expected = {
            "get-brolls-setup",
            "get-brolls-brief",
            "get-brolls-eval",
            "get-brolls-status",
            "get-brolls-review",
        }
        found = set()
        for path in sorted(COMMANDS.glob("*.md")):
            name = frontmatter_field(path, "name")
            self.assertEqual(name, path.stem, f"{path.name}: name differs from the file")
            self.assertTrue(frontmatter_field(path, "description"), f"{path.name} without description")
            found.add(name)
        self.assertEqual(expected, found, "the set of plugin commands changed")

    def test_status_command_repasses_the_ready_sentence(self):
        body = (COMMANDS / "get-brolls-status.md").read_text(encoding="utf-8")
        self.assertIn('"${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" status --project', body)
        self.assertIn("summary.do.for_human", body)
        self.assertIn("without dropping or adding anything", body)

    def test_review_command_serves_then_imports(self):
        body = (COMMANDS / "get-brolls-review.md").read_text(encoding="utf-8")
        for marker in (
            '"${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" review --project',
            '"${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" serve --background --project',
            '"${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" import-review --by',
            "127.0.0.1:8767/review.html",
        ):
            self.assertIn(marker, body, f"step missing in the review command: {marker}")
        self.assertNotIn("--file", body.split("import-review --by")[1].split("\n")[0])

    def test_plugin_manifest_needs_no_commands_key(self):
        data = json.loads(PLUGIN_JSON.read_text(encoding="utf-8"))
        self.assertNotIn("commands", data)


class ReferencesTests(unittest.TestCase):
    """`references/` travels with the plugin: it is where the agent gets the ready-made text."""

    EXPECTED = (
        "reply-templates.md",
        "glossary.md",
        "interview.md",
        "providers.md",
        "instagram.md",
        "rights.md",
    )

    def test_reference_files_ship_with_the_plugin(self):
        self.assertTrue(REFERENCES.is_dir(), "references/ folder is missing")
        for name in self.EXPECTED:
            path = REFERENCES / name
            self.assertTrue(path.is_file(), f"references/{name} is missing")
            self.assertEqual("reference", frontmatter_field(path, "type"))

    def test_providers_reference_keeps_the_two_editorial_guards(self):
        body = (REFERENCES / "providers.md").read_text(encoding="utf-8")
        self.assertIn("Literal first", body)
        self.assertIn("explicitly asks for stock", body)

    def test_instagram_reference_keeps_the_two_stream_procedure(self):
        body = (REFERENCES / "instagram.md").read_text(encoding="utf-8")
        for marker in (
            "_video.conf",
            "_audio.conf",
            "instagram_pairs.py",
            "--fail-on-duplicate-audio",
            "wait_seconds",
            "--pace 20-60",
            "cooldown",
        ):
            self.assertIn(marker, body, f"the Instagram procedure lost: {marker}")

    def test_every_reference_states_the_path_convention(self):
        """Each reference is read on its own: the path rule goes in each one."""
        for name in ("providers.md", "instagram.md", "rights.md"):
            body = (REFERENCES / name).read_text(encoding="utf-8")
            self.assertIn("absolute path of the skill installation", body, name)
            self.assertIn("${CLAUDE_PLUGIN_ROOT}/scripts/gb.py", body, name)
            self.assertIn("--project", body, name)
            self.assertIn("On Windows, use `python`", body, name)

    def test_providers_reference_keeps_the_scan_fallback(self):
        body = (REFERENCES / "providers.md").read_text(encoding="utf-8")
        for marker in ("preview --scan", "GB_SCAN_MAX_SECONDS", "900", "--reference-only"):
            self.assertIn(marker, body, f"providers.md lost: {marker}")

    def test_rights_reference_covers_the_three_permit_routes(self):
        body = (REFERENCES / "rights.md").read_text(encoding="utf-8")
        for marker in ("--evidence", "--preset", "--declared-by", "--declaration-text"):
            self.assertIn(marker, body, f"permit route missing: {marker}")

    def test_response_templates_cover_both_approval_routes(self):
        body = (REFERENCES / "reply-templates.md").read_text(encoding="utf-8")
        self.assertIn("Save decisions", body)
        self.assertIn("approved all", body)
        self.assertIn("--channel chat", body)


if __name__ == "__main__":
    unittest.main()
