"""The product's command is `getbrolls`: the documents for people and the code's messages do not use the old name.

`python3 scripts/gb.py` (and the older `gb <command>`) stays only where the installation matters: the
installation note of the entry documents, the procedures run from the installation folder (which have to run its
script, not whichever `getbrolls` is on PATH), the CLI contract and what the agent runs through the path of the
installation. What goes to the project names the subcommand without a prefix, and "get-brolls" is left only as the
name of the skill and in identifiers.
"""

import re
import tempfile
import unittest
from pathlib import Path

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _paths import ROOT

from getbrolls import cli, install_report, rendering
from getbrolls.sdk import scaffold

# The subcommands of the CLI, the longest first (`init-brief` before `init`).
SUBCOMMANDS = "|".join(re.escape(name) for name in sorted(cli.SUMMARIES, key=len, reverse=True))
# The script of the installation, through any Python and any path: `python3 scripts/gb.py`, `python scripts\gb.py`,
# `python .\scripts\gb.py`, `python3.12 scripts/gb.py`, `python3 "$GB_SKILL_DIR/scripts/gb.py"`,
# `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py"` and `python3 <absolute path of the installation>/scripts/gb.py`.
OLD_INVOCATION = re.compile(
    r"""\bpy(?:thon[\d.]*)?(?:\.exe)?\s+(?:-\d[\d.]*\s+)?["']?(?:<[^>]*>|[^\s"'<>])*scripts[/\\]gb\.py"""
)
# The old short names: `gb <subcommand>` and `gb.py <subcommand>` without the `scripts/` folder (or `scripts\`).
SHORT_NAME = re.compile(rf"(?<![\w./\\-])gb (?:{SUBCOMMANDS})\b|(?<![\w./\\\"$-])gb\.py [a-z]")
# The product name in the old spelling, and the shortcuts without the namespace of the Claude Code plugin.
OLD_PRODUCT_NAME = re.compile(r"\bGet B-rolls\b")
# `get-brolls` as the product name in prose ("here get-brolls does not follow links"). Identifiers stay out: the
# skill and its paths (`skills/get-brolls/`, `"skills" / "get-brolls"`), the repository URL, the frontmatter
# tags (`[get-brolls, ...]`, `["get-brolls", ...]`), the plugin commands (`/get-brolls:get-brolls-brief`), the
# reserved identifier `get-brolls-plugins` and files (`get-brolls.env`).
PRODUCT_PROSE = re.compile(r"(?:^|(?<=[\s(\"']))get-brolls(?![\w/@\"'-]|\.\w)")
# In the documents, the clone folder (`cd get-brolls`) is a name.
DOC_IDENTIFIERS = re.compile(r"\bcd get-brolls\b")
SHORT_SLASH_COMMAND = re.compile(r"(?<![:\w])/get-brolls-(?:brief|setup|status|review|eval)\b")

# Documents for people. What the agent runs (SKILL.md, skills/, references/, commands/) stays out: there,
# calling the script from the installation root is on purpose.
HUMAN_DOC_GLOBS = (
    "*.md",
    "docs/*.md",
    ".github/**/*.md",
    "plugins/examples/*/README.md",
    "plugins/community/README.md",
    "eval/README.md",
    "eval/runs/TEMPLATE.md",
)
HUMAN_DOC_FILES = (".env.example", ".env.example.pt-BR")
NOT_HUMAN_DOCS = {"SKILL.md"}
# The summary of old versions in the READMEs ("- **2.3.7** ...") keeps the name the command had then.
RELEASE_HISTORY_LINE = re.compile(r"^\s*- \*\*\d+\.\d+")
# The Storyboard header writes the name in capitals (CSS), like the page title and the H1 of the READMEs.
STORYBOARD_BRAND_LABEL = re.compile(r'class="edition"')

# Entry documents: one installation note each (in a clone without the package, the script runs the same commands).
INSTALL_NOTES = ("README.pt-BR.md", "README.md", "docs/MANUAL.md", "docs/MANUAL.pt-BR.md", "docs/GUIDE.md")
# Sections of the entry documents that are procedures run from the installation folder (clone or plugin): they run
# its script, never the `getbrolls` on PATH, which may be another installation. Outside them, only the
# installation note.
CHECKOUT_SECTIONS = {
    "README.pt-BR.md": ("Como skill (Codex, Claude Code e outros agentes)",),
    "README.md": ("As a skill (Codex, Claude Code and other agents)",),
    # A clone as a skill (Codex, Claude Code and other agents), by the absolute path of the folder; the plugin, by
    # its root; and the optional permission, which writes the path of the installation.
    "docs/GUIDE.md": (
        "macOS",
        "Windows",
        "Codex, Claude Code and other agents",
        "Claude Code plugin",
        "Permissions (optional)",
    ),
    "docs/MANUAL.md": (),
    "docs/MANUAL.pt-BR.md": (),
}
# A code block that runs the clone installer; the rest of the section checks the result with the clone's script.
CLONE_INSTALLER = re.compile(r"scripts[/\\]install\.(?:sh|ps1)\b")
# The package command followed by a subcommand (`getbrolls doctor`, `getbrolls setup --where`).
PACKAGE_COMMAND = re.compile(rf"(?<![\w./:@-])getbrolls (?:{SUBCOMMANDS})\b")
HEADING = re.compile(r"^#{1,6} +(.+?) *$")
# Sections that run the clone installer: the search below has to find at least these.
INSTALLER_SECTIONS = (
    ("README.pt-BR.md", "Como skill (Codex, Claude Code e outros agentes)"),
    ("README.md", "As a skill (Codex, Claude Code and other agents)"),
    ("docs/GUIDE.md", "macOS"),
    ("docs/GUIDE.md", "Windows"),
)
# How many lines, at most, of each other document name the clone's script, and why.
OTHER_ALLOWED_LINES = {
    # The contract describes both ways to call the CLI.
    "docs/CLI_CONTRACT.md": 2,
    # Procedures that check the clone: they run its script, not the `getbrolls` on PATH.
    "AGENTS.md": 2,
    "docs/DEVELOPMENT.md": 2,
    "docs/QUALITY.md": 1,
    ".github/PULL_REQUEST_TEMPLATE.md": 1,
    # Instruction for the Gemini CLI agent, which runs the CLI through the path of the installation.
    "GEMINI.md": 1,
    # Whoever reports a problem runs the `doctor` of the installation that failed: `getbrolls doctor` or its script.
    ".github/ISSUE_TEMPLATE/bug_report.md": 1,
    ".github/ISSUE_TEMPLATE/question.md": 1,
    # The agent gets here through references/roteiro.md, in a clone or in the plugin: the README shows that script.
    "plugins/examples/exporter_example/README.md": 1,
    # They exist only in the clone: the header says to check with its script (and names the package's
    # `getbrolls doctor`).
    ".env.example": 1,
    ".env.example.pt-BR": 1,
}


def human_documents():
    paths = {path for pattern in HUMAN_DOC_GLOBS for path in ROOT.glob(pattern)}
    paths.update(ROOT / name for name in HUMAN_DOC_FILES)
    return sorted(path for path in paths if path.relative_to(ROOT).as_posix() not in NOT_HUMAN_DOCS)


def sections(path):
    """`(title, [(number, line, is_code)])` of each section of a Markdown file; `#` in a code block is not a title."""
    found, title, lines, fenced = [], "", [], False
    for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), 1):
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        heading = None if fenced else HEADING.match(line)
        if heading:
            found.append((title, lines))
            title, lines = heading.group(1), []
        else:
            lines.append((number, line, fenced))
    found.append((title, lines))
    return found


def lines_matching(path, pattern, ignore=None):
    text = path.read_text(encoding="utf-8")
    return [
        number
        for number, line in enumerate(text.splitlines(), 1)
        if pattern.search(line) and not (ignore and ignore.search(line))
    ]


class PatternTests(unittest.TestCase):
    """The patterns recognize each way to call the script, and the Windows form is not taken for a short name."""

    def test_the_install_script_is_recognized_through_any_python_and_any_path(self):
        for line in (
            "python3 scripts/gb.py doctor",
            "python scripts/gb.py doctor",
            "on Windows, `python scripts\\gb.py doctor`",
            "python .\\scripts\\gb.py doctor",
            "py -3 scripts\\gb.py doctor",
            "python3.12 scripts/gb.py doctor",
            "python3 ./scripts/gb.py doctor",
            "python3 /abs/scripts/gb.py doctor",
            'python3 "$GB_SKILL_DIR/scripts/gb.py" queue --action next --project "$GB_PROJECT"',
            'python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" doctor',
            'python "$env:GB_SKILL_DIR\\scripts\\gb.py" doctor',
            "python3 <absolute path of the installation>/scripts/gb.py plugins --action install",
        ):
            with self.subTest(line=line):
                self.assertRegex(line, OLD_INVOCATION)
                self.assertNotRegex(line, SHORT_NAME)

    def test_short_names_cover_every_subcommand(self):
        for line in ("gb status --project x", "gb doctor", "gb x pasta_local", "`gb.py review` runs", "gb init-brief"):
            with self.subTest(line=line):
                self.assertRegex(line, SHORT_NAME)
        for line in ("bash scripts/gb.py.sh", "GB_HOME=/tmp/x", "a disk with 2 gb free", "getbrolls doctor"):
            with self.subTest(line=line):
                self.assertNotRegex(line, SHORT_NAME)
                self.assertNotRegex(line, OLD_INVOCATION)

    def test_the_package_command_needs_a_subcommand(self):
        self.assertRegex("getbrolls setup --where", PACKAGE_COMMAND)
        self.assertRegex("`getbrolls doctor`", PACKAGE_COMMAND)
        for line in ("getbrolls installs as a command", "/plugin install get-brolls@engenheirodevideo", "`getbrolls`"):
            with self.subTest(line=line):
                self.assertNotRegex(line, PACKAGE_COMMAND)


class HumanDocsNameTheCommandTests(unittest.TestCase):
    def test_the_documents_to_scan_are_found(self):
        names = {path.relative_to(ROOT).as_posix() for path in human_documents()}
        for expected in (*INSTALL_NOTES, "docs/SDK.md", "docs/PLUGIN_DEV_QUICKSTART.md", ".env.example"):
            self.assertIn(expected, names)
        self.assertNotIn("SKILL.md", names)

    def test_the_old_invocation_stays_in_the_install_notes_and_checkout_procedures(self):
        problems = []
        for path in human_documents():
            relative = path.relative_to(ROOT).as_posix()
            if relative in INSTALL_NOTES:
                continue
            found = lines_matching(path, OLD_INVOCATION)
            if len(found) > OTHER_ALLOWED_LINES.get(relative, 0):
                problems.append(f"{relative}: lines {found}")
        self.assertEqual([], problems, "the examples show `getbrolls <command>`:\n" + "\n".join(problems))

    def test_each_entry_doc_has_one_install_note_that_names_the_package_command(self):
        for relative in INSTALL_NOTES:
            with self.subTest(relative=relative):
                checkout = CHECKOUT_SECTIONS[relative]
                outside, inside = [], {}
                for title, lines in sections(ROOT / relative):
                    found = [(number, line) for number, line, _ in lines if OLD_INVOCATION.search(line)]
                    if title in checkout:
                        inside[title] = found
                    else:
                        outside.extend(found)
                numbers = [number for number, _ in outside]
                self.assertEqual(1, len(outside), f"{relative}: one installation note, found lines {numbers}")
                note = outside[0][1]
                self.assertIn("getbrolls", note)
                self.assertIn("python scripts/gb.py", note, "the note says what changes on Windows")
                # Every allowed section exists and runs the script of the installation: no exemption is left over.
                self.assertEqual(sorted(checkout), sorted(title for title, found in inside.items() if found))

    def test_the_clone_install_steps_check_the_clone_with_its_own_script(self):
        # After `install.sh`/`install.ps1`, the `getbrolls` on PATH does not exist or is another installation. It
        # only appears on the same line as the clone's script, as the alternative of the package.
        installer_sections, problems = set(), []
        for path in human_documents():
            relative = path.relative_to(ROOT).as_posix()
            if path.suffix != ".md":
                continue
            for title, lines in sections(path):
                if not any(code and CLONE_INSTALLER.search(line) for _, line, code in lines):
                    continue
                installer_sections.add((relative, title))
                found = [
                    number
                    for number, line, _ in lines
                    if PACKAGE_COMMAND.search(line) and not OLD_INVOCATION.search(line)
                ]
                if found:
                    problems.append(f"{relative} ({title}): lines {found}")
        self.assertEqual([], problems, "clone procedure with the package command:\n" + "\n".join(problems))
        for expected in INSTALLER_SECTIONS:
            self.assertIn(expected, installer_sections)

    def test_the_env_example_header_points_to_the_clone_doctor(self):
        for name in HUMAN_DOC_FILES:
            with self.subTest(name=name):
                text = (ROOT / name).read_text(encoding="utf-8")
                self.assertRegex(text, r"`python3 scripts/gb\.py doctor` \([^)]*`getbrolls doctor`\)")

    def test_short_names_and_old_spellings_are_gone_from_the_human_docs(self):
        problems = []
        for path in human_documents():
            relative = path.relative_to(ROOT).as_posix()
            for label, pattern, ignore in (
                ("short name", SHORT_NAME, RELEASE_HISTORY_LINE),
                ("shortcut without the namespace", SHORT_SLASH_COMMAND, RELEASE_HISTORY_LINE),
                ("get-brolls as the product name", PRODUCT_PROSE, DOC_IDENTIFIERS),
            ):
                found = lines_matching(path, pattern, ignore)
                if found:
                    problems.append(f"{relative}: {label}, lines {found}")
        self.assertEqual([], problems, "\n".join(problems))


class ReportsNameTheInstallationUnderTestTests(unittest.TestCase):
    """A report and an eval describe the installation that failed or that is under test, not the one on PATH."""

    def test_issue_templates_ask_for_the_doctor_of_the_installation_with_the_problem(self):
        for name in ("bug_report.md", "question.md"):
            with self.subTest(template=name):
                lines = (ROOT / ".github" / "ISSUE_TEMPLATE" / name).read_text(encoding="utf-8").splitlines()
                install = next(line for line in lines if line.startswith("- Installation:"))
                self.assertIn("package", install)
                doctor = next(line for line in lines if "`getbrolls doctor`" in line)
                # The choice is by the installation used, not by having the package on the machine or not.
                self.assertRegex(doctor, r"\bof the installation (?:where|you used)\b")
                self.assertNotRegex(
                    doctor, r"(?i)without the package|package is not installed|do(?:es)? not have the package"
                )
                self.assertRegex(doctor, OLD_INVOCATION)

    def test_the_eval_docs_collect_the_status_the_executor_runs(self):
        command = (ROOT / "commands" / "get-brolls-eval.md").read_text(encoding="utf-8")
        self.assertIn('python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py" status --project PROJECT', command)
        for relative in ("eval/README.md", "eval/runs/TEMPLATE.md"):
            with self.subTest(relative=relative):
                text = (ROOT / relative).read_text(encoding="utf-8")
                self.assertIn("status --project <project>", text)
                self.assertIn("installation under test", text)
                self.assertNotRegex(text, PACKAGE_COMMAND)


class ExamplePluginsInstallFromTheDataRootTests(unittest.TestCase):
    """The examples come inside the installation: the path is the data folder's, not relative to the current one."""

    def test_the_example_readmes_pass_the_data_root_to_the_cli(self):
        # `--source examples/...` only resolves at the root of a clone; in the package, the examples are in `_data/`.
        relative_to_cwd = re.compile(r"--(?:source|path) examples[/\\]")
        for readme in sorted((ROOT / "plugins" / "examples").glob("*/README.md")):
            ident = readme.parent.name
            with self.subTest(plugin=ident):
                text = readme.read_text(encoding="utf-8")
                self.assertNotRegex(text, relative_to_cwd)
                self.assertIn(f"<install.data_root>/plugins/examples/{ident}", text)
                self.assertIn("`install.data_root`", text)

    def test_the_data_root_the_doctor_shows_holds_the_examples(self):
        data_root = install_report.build_info()["data_root"]
        self.assertIsNotNone(data_root)
        for ident in ("banco_http", "exporter_example", "pasta_local"):
            self.assertTrue((Path(data_root) / "plugins" / "examples" / ident / "getbrolls-plugin.json").is_file())


class ProjectFilesNameTheBareSubcommandTests(unittest.TestCase):
    """What getbrolls writes in the project names the subcommand without the prefix of an installation.

    The project outlives the installation that created it, and the same folder is opened by the package, by the
    clone and by the plugin: `getbrolls brief` does not exist in a clone, and `python3 scripts/gb.py` does not
    exist in the package.
    """

    def assert_names_no_installation(self, label, text):
        for name, pattern in (("package", PACKAGE_COMMAND), ("clone", OLD_INVOCATION), ("short name", SHORT_NAME)):
            with self.subTest(file=label, form=name):
                self.assertNotRegex(text, pattern)

    def test_init_brief_and_init_rules_write_bare_subcommands(self):
        with tempfile.TemporaryDirectory() as tmp:
            run_cli("init-brief", "--project", tmp)
            run_cli("init-rules", "--project", tmp)
            for name, command in (("BRIEF.md", "init-brief"), ("RULES.md", "init-rules")):
                text = (Path(tmp) / name).read_text(encoding="utf-8")
                self.assertIn(f"`{command} --project ./video-01` command of getbrolls", text)
                self.assert_names_no_installation(name, text)

    def test_the_storyboard_notice_names_the_bare_subcommand(self):
        self.assertIn("<code>serve</code> command of getbrolls", rendering.FILE_NOTICE)
        self.assert_names_no_installation("review.html", rendering.FILE_NOTICE)


class CodeMessagesNameTheCommandTests(unittest.TestCase):
    def sources(self):
        scripts, examples = ROOT / "scripts", ROOT / "plugins" / "examples"
        paths = [*scripts.rglob("*.py"), *scripts.rglob("*.sh"), *scripts.rglob("*.ps1"), *examples.rglob("*.py")]
        return sorted(path for path in paths if "__pycache__" not in path.parts)

    def test_messages_and_docstrings_use_the_product_name_and_the_plugin_namespace(self):
        problems = []
        for path in self.sources():
            relative = path.relative_to(ROOT).as_posix()
            patterns = [
                ("old spelling", OLD_PRODUCT_NAME),
                ("get-brolls as the product name", PRODUCT_PROSE),
                ("shortcut without the namespace", SHORT_SLASH_COMMAND),
            ]
            if path.suffix == ".py":
                # In a shell script, `gb.py setup` is the file it really calls.
                patterns.append(("short name", SHORT_NAME))
            for label, pattern in patterns:
                found = lines_matching(path, pattern, STORYBOARD_BRAND_LABEL)
                if found:
                    problems.append(f"{relative}: {label}, lines {found}")
        self.assertEqual([], problems, "\n".join(problems))

    def test_published_schemas_and_diagrams_name_the_product(self):
        paths = [*(ROOT / "schemas").glob("*.json"), *(ROOT / "assets").glob("*.svg")]
        self.assertGreaterEqual(len(paths), 17)
        offenders = [
            f"{path.relative_to(ROOT).as_posix()}: {label}"
            for path in paths
            for label, pattern in (("old spelling", OLD_PRODUCT_NAME), ("get-brolls in prose", PRODUCT_PROSE))
            if pattern.search(path.read_text(encoding="utf-8"))
        ]
        self.assertEqual([], offenders)

    def test_product_prose_is_told_apart_from_the_identifiers(self):
        for line in (
            '"here get-brolls does not follow links."',
            "reinstall get-brolls.",
            "requires get-brolls {version}",
            '"get-brolls (fetch writes there)"',
            "# Changes only in a major version of get-brolls.",
        ):
            with self.subTest(line=line):
                self.assertRegex(line, PRODUCT_PROSE)
        for line in (
            'ROOT / "skills" / "get-brolls" / "SKILL.md"',
            "`skills/get-brolls/SKILL.md`",
            "https://github.com/engenheirodevideo/get-brolls",
            '_frontmatter("delivery-origin", created, ["get-brolls", "entrega"])',
            '"tags: [get-brolls, credits]"',
            "`/get-brolls:get-brolls-brief`",
            '("getbrolls-plugins", "get-brolls-plugins")',
            'self.render("get-brolls.env")',
            "the skill is still `get-brolls`",
        ):
            with self.subTest(line=line):
                self.assertNotRegex(line, PRODUCT_PROSE)

    def test_generated_plugin_code_names_the_product(self):
        for name in ("PROVIDER", "ROUTE", "COMMAND", "EXPORTER"):
            with self.subTest(template=name):
                template = getattr(scaffold, name)
                self.assertIn("for getbrolls (generated by", template)
                self.assertNotRegex(template, OLD_PRODUCT_NAME)


if __name__ == "__main__":
    unittest.main()
