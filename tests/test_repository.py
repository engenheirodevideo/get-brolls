import ast
import hashlib
import json
import os
import re
import shutil
import subprocess
import tomllib
import unicodedata
import unittest

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT

from getbrolls import __version__, bootstrap

# Local machine path: Unix (/Users, /home, with a user name in upper or lower case) and
# Windows (C:\Users\...), plus the macOS temporary folder.
LOCAL_PATH_PATTERN = re.compile(
    r"/Users/[A-Za-z0-9._-]+/|[A-Za-z]:\\Users\\[A-Za-z0-9._-]+|"
    r"/private/tmp/[A-Za-z0-9]|/home/[A-Za-z0-9._-]+/"
)

# Extensions scanned when looking for a local path inside tracked content.
LOCAL_PATH_SCAN_SUFFIXES = (
    ".md",
    ".py",
    ".json",
    ".yml",
    ".yaml",
    ".toml",
    ".txt",
    ".sh",
    ".ps1",
    ".canvas",
    ".svg",
    ".html",
    ".css",
    ".js",
    ".cfg",
    ".ini",
)

# Top-level entries that the package tracks. A new folder or file in the root is added here on purpose.
TRACKED_TOP_LEVEL = frozenset(
    {
        ".claude-plugin",
        ".env.example",
        ".env.example.pt-BR",
        ".gitattributes",
        ".github",
        ".gitignore",
        ".gitleaksignore",
        "AGENTS.md",
        "CHANGELOG.md",
        "CITATION.cff",
        "CLAUDE.md",
        "CODE_OF_CONDUCT.md",
        "CONTRIBUTING.md",
        "GEMINI.md",
        "LICENSE",
        "NOTICE",
        "PLUGIN_EXCEPTION.md",
        "README.en.md",
        "README.es.md",
        "README.ja.md",
        "README.ko.md",
        "README.md",
        "README.pt-BR.md",
        "README.ru.md",
        "README.vi.md",
        "README.zh-CN.md",
        "SKILL.md",
        "THIRD_PARTY_NOTICES.md",
        "TRADEMARKS.md",
        "agents",
        "assets",
        "commands",
        "docs",
        "eval",
        "examples",
        "llms.txt",
        "packaging",
        "plugins",
        "pyproject.toml",
        "references",
        "requirements-bootstrap.txt",
        "requirements-dev.txt",
        "requirements.in",
        "requirements.txt",
        "schemas",
        "scripts",
        "skills",
        "tests",
    }
)


def github_slug(heading):
    value = unicodedata.normalize("NFC", heading.strip().lower())
    value = re.sub(r"[^\w\- ]", "", value, flags=re.UNICODE)
    return value.replace(" ", "-")


def _logical_units(text):
    """Lines of a ```` ``` ```` code block stay separate (one command per line);
    prose paragraphs have their own soft line breaks (the `--yes`/`--expect` of
    a sentence that the author wrapped over three lines) joined back into one
    unit, the same way Markdown renders a paragraph. Without this, a "same
    line" check would miss a prose sentence where `--yes` landed on one line
    and `--expect` (or its absence) on another."""
    units = []
    paragraph = []
    in_fence = False
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("```"):
            if paragraph:
                units.append(" ".join(paragraph))
                paragraph = []
            in_fence = not in_fence
            continue
        if in_fence:
            units.append(line)
            continue
        if not stripped:
            if paragraph:
                units.append(" ".join(paragraph))
                paragraph = []
            continue
        paragraph.append(stripped)
    if paragraph:
        units.append(" ".join(paragraph))
    return units


# Destinations that the AGENTS.md hub must route to: one per audience or purpose.
HUB_TARGETS = (
    "SKILL.md",
    "skills/get-brolls/SKILL.md",
    "agents/openai.yaml",
    "commands/get-brolls-setup.md",
    "GEMINI.md",
    "docs/GUIDE.md",
    "docs/CLI_CONTRACT.md",
    "docs/SCHEMAS.md",
    "docs/QUALITY.md",
    "docs/README.md",
    "CONTRIBUTING.md",
    "docs/DEVELOPMENT.md",
    "CHANGELOG.md",
    "llms.txt",
    "docs/SECURITY.md",
    "README.md",
    "README.pt-BR.md",
)

# Invocation per agent: the hub names the real command of each installation.
HUB_INVOCATIONS = (
    "$get-brolls",
    "/get-brolls",
    "/plugin marketplace add engenheirodevideo/get-brolls",
    "/plugin install get-brolls@engenheirodevideo",
    "/get-brolls:get-brolls",
    "/get-brolls:get-brolls-setup",
)


class AgentsHubTests(unittest.TestCase):
    def test_hub_links_every_entry_point_and_names_each_invocation(self):
        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        links = {raw.strip().strip("<>").partition("#")[0] for raw in re.findall(r"\[[^\]]+\]\(([^)]+)\)", agents)}
        missing = [target for target in HUB_TARGETS if target not in links]
        self.assertEqual([], missing, "hub without a link to: " + ", ".join(missing))
        for marker in HUB_INVOCATIONS:
            self.assertIn(marker, agents, f"hub without the invocation: {marker}")

    def test_blind_test_eval_is_published_and_routed(self):
        for relative in (
            "eval/README.md",
            "eval/rubric.md",
            "eval/runs/TEMPLATE.md",
        ):
            self.assertTrue((ROOT / relative).is_file(), f"missing: {relative}")
        agents = (ROOT / "AGENTS.md").read_text(encoding="utf-8")
        links = {raw.strip().strip("<>").partition("#")[0] for raw in re.findall(r"\[[^\]]+\]\(([^)]+)\)", agents)}
        self.assertIn("eval/README.md", links, "hub without a link to the editorial evaluation")

    def test_agent_routers_point_to_the_hub(self):
        for name in ("CLAUDE.md", "GEMINI.md", "README.pt-BR.md", "README.md"):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("(AGENTS.md)", text, f"{name} does not refer to AGENTS.md")

    def test_routers_stay_thin_and_do_not_restate_the_hub(self):
        claude = (ROOT / "CLAUDE.md").read_text(encoding="utf-8")
        self.assertIn("(SKILL.md)", claude, "CLAUDE.md must name the operating contract")
        self.assertLess(len(claude.splitlines()), 20, "CLAUDE.md is no longer only a router")


class RepositoryDocumentationTests(unittest.TestCase):
    def test_relative_markdown_links_and_anchors_resolve(self):
        documents = {path.resolve(): path.read_text(encoding="utf-8") for path in ROOT.glob("*.md")}
        anchors = {
            path: {github_slug(match) for match in re.findall(r"^#{1,6}\s+(.+?)\s*$", text, re.MULTILINE)}
            for path, text in documents.items()
        }
        problems = []
        for source, text in documents.items():
            for raw in re.findall(r"\[[^\]]+\]\(([^)]+)\)", text):
                target = raw.strip().strip("<>")
                if "://" in target or target.startswith("mailto:"):
                    continue
                filename, separator, fragment = target.partition("#")
                destination = (source.parent / filename).resolve() if filename else source
                if not destination.is_file():
                    problems.append(f"{source.name}: missing file: {raw}")
                    continue
                if separator and destination in anchors and fragment not in anchors[destination]:
                    problems.append(f"{source.name}: missing anchor: {raw}")
        self.assertEqual([], problems, "\n".join(problems))

    def test_official_repository_clone_is_documented(self):
        readme = (ROOT / "README.pt-BR.md").read_text(encoding="utf-8")
        self.assertIn("https://github.com/engenheirodevideo/get-brolls", readme)
        self.assertIn("git clone", readme)

    def test_readmes_have_reciprocal_language_switch_and_author_credit(self):
        portuguese = (ROOT / "README.pt-BR.md").read_text(encoding="utf-8")
        english = (ROOT / "README.md").read_text(encoding="utf-8")
        self.assertIn('href="README.md">English</a>', portuguese)
        self.assertIn('href="README.pt-BR.md">Português</a>', english)
        self.assertIn("<h1>GET B-ROLLS</h1>", portuguese)
        self.assertIn("<h1>GET B-ROLLS</h1>", english)
        for readme in (portuguese, english):
            self.assertIn("Bruno Moreira — Engenheiro de Vídeo", readme)
            self.assertIn("https://www.instagram.com/zbrunomoreira/", readme)
            self.assertIn("img.shields.io/badge/Instagram-@zbrunomoreira-E4405F", readme)
            self.assertIn("[@zbrunomoreira](https://www.instagram.com/zbrunomoreira/)", readme)
        badges = (
            "badge/platform-macOS-lightgrey?style=flat-square&logo=apple",
            "badge/platform-Windows-0078D6?style=flat-square",
            "badge/platform-Linux-FCC624?style=flat-square&logo=linux",
            "badge/agent-Claude%20Code-D97757?style=flat-square&logo=claude",
            "badge/agent-Codex-412991?style=flat-square",
            "badge/agent-Gemini%20CLI-4285F4?style=flat-square&logo=googlegemini",
            "badge/Instagram-@engenheirodevideo-E4405F?style=flat-square&logo=instagram",
            "github/actions/workflow/status/engenheirodevideo/get-brolls/codeql.yml?branch=main",
        )
        for readme in (portuguese, english):
            header = readme.split("</div>", 1)[0]
            for badge in badges:
                self.assertIn(f"img.shields.io/{badge}", header)
            self.assertNotIn("badge/agents-", header)
            self.assertNotIn("<br>\n    <img", header)
            self.assertNotIn("badge/platform-macOS%20", header)
        author = "Bruno Moreira 🇧🇷 (@zbrunomoreira)"
        profile = f'<a href="https://www.instagram.com/zbrunomoreira/"><strong>{author}</strong></a>'
        for readme, credit in ((portuguese, "Criado por"), (english, "Created by")):
            before_badges = readme.split("https://img.shields.io/", 1)[0]
            self.assertIn(f"<p>{credit} {profile}</p>", before_badges)
        guide = "https://engenheirodevideo.com.br/get-brolls/?"
        self.assertIn(f'<a href="{guide}lang=en&amp;utm_source=github', english.split("</div>", 1)[0])
        self.assertIn(f'<a href="{guide}utm_source=github', portuguese.split("</div>", 1)[0])
        community = (
            "https://engenheirodevideo.com.br/comunidade/"
            "?utm_source=github&amp;utm_medium=readme&amp;utm_campaign=get-brolls"
        )
        for readme, label in ((portuguese, "Comunidade"), (english, "Community")):
            self.assertIn(f"[{label}]({community.replace('&amp;', '&')}&utm_content=autor)", readme)
            self.assertIn("https://www.instagram.com/engenheirodevideo/", readme)
            self.assertIn("[@engenheirodevideo](https://www.instagram.com/engenheirodevideo/)", readme)
            self.assertIn(f'<a href="{community}&amp;utm_content=versao-comunidade">', readme)
            section = readme.split("## Versão da comunidade" if readme is portuguese else "## Community version")
            self.assertEqual(len(section), 2)
            self.assertIn("utm_content=versao-comunidade", section[1].split("\n## ", 1)[0])

    def test_readme_headers_show_the_third_party_badges_in_order(self):
        """The badge comes from the site itself; without the 100/100 score, a badge links to the report."""
        portuguese = (ROOT / "README.pt-BR.md").read_text(encoding="utf-8")
        english = (ROOT / "README.md").read_text(encoding="utf-8")
        expected = [
            "https://skills.sh/b/engenheirodevideo/get-brolls",
            "https://img.shields.io/badge/Skills%20Directory-Grade%20A%20100%2F100-16a34a?style=flat-square",
            "https://img.shields.io/badge/Tested%20by%20Argusic-100%2F100-16a34a?style=flat-square",
            "https://viralagent.si/badge/get-brolls/featured-light.svg",
            "https://dedupedai.com/badge/engenheirodevideo/get-brolls.svg",
        ]
        titles = ("Destaques e análises independentes", "Featured and independent analyses")
        for readme, title in zip((portuguese, english), titles, strict=True):
            header = readme.split("</div>", 1)[0]
            own_badges, analyses = header.split(f"<strong>{title}</strong>", 1)
            self.assertIn("badge/Instagram-@engenheirodevideo", own_badges)
            block, _ = analyses.split("</p>", 1)
            self.assertEqual(re.findall(r'<img src="([^"]+)"', block), expected)
            self.assertLess(block.index(expected[-1]), block.index("https://dedupedai.com/best/content"))

    def test_the_old_english_readme_address_leads_to_the_main_page(self):
        """Pages already published point to `README.en.md#getting-started`: the address and the anchor stay valid."""
        old = (ROOT / "README.en.md").read_text(encoding="utf-8")
        self.assertIn("\n## Getting started\n", old)
        self.assertIn("(README.md#getting-started)", old)

    def test_native_windows_entrypoints_are_present_and_documented(self):
        installer = ROOT / "scripts/install.ps1"
        playwright = ROOT / "scripts/playwright.ps1"
        self.assertTrue(installer.is_file())
        self.assertTrue(playwright.is_file())
        self.assertIn("'setup'", installer.read_text(encoding="utf-8"))
        self.assertIn("playwright-cli.cmd", playwright.read_text(encoding="utf-8"))
        for path in (installer, playwright):
            # PowerShell 5.1 reads UTF-8 without a BOM in the local code page.
            self.assertTrue(path.read_bytes().startswith(b"\xef\xbb\xbf"), path)
        self.assertIn("Invoke-Native", installer.read_text(encoding="utf-8"))
        readme = (ROOT / "README.pt-BR.md").read_text(encoding="utf-8")
        self.assertIn("Plataforma: Windows", readme)
        self.assertIn("scripts/install.ps1", readme)

    def test_ci_runs_primary_matrix_on_macos_and_windows(self):
        workflow = (ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8")
        self.assertIn("macos-latest", workflow)
        self.assertIn("windows-latest", workflow)
        for system in ("ubuntu", "windows", "macos"):
            for version in ("3.11", "3.13", "3.14"):
                self.assertIn(f"- os: {system}-latest\n            python-version: '{version}'", workflow)
        self.assertIn("./scripts/install.ps1\n", workflow)
        # The syntax of the scripts is checked on both systems: `bash -n` on Unix,
        # `[scriptblock]::Create` on Windows.
        self.assertIn("bash -n", workflow)
        self.assertIn("[scriptblock]::Create", workflow)

    def test_ci_caches_pip_and_npm_and_checks_the_skill_mirror(self):
        workflow = (ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8")
        self.assertIn("cache: 'pip'", workflow)
        # The npm cache needs the path of the lock file, because there is none at the root.
        npm_cache = "cache: 'npm'\n          cache-dependency-path: assets/playwright/package-lock.json\n"
        self.assertEqual(workflow.count("cache: 'npm'"), workflow.count(npm_cache))
        self.assertGreater(workflow.count(npm_cache), 0)
        self.assertTrue((ROOT / "assets/playwright/package-lock.json").is_file())
        self.assertIn("gen_skill_mirror.py --check", workflow)

    def test_ci_looks_for_secrets_in_every_commit_with_a_verified_tool(self):
        workflow = (ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8")
        quality = workflow.split("\n  quality:\n", 1)[1].split("\n  package:\n", 1)[0]
        self.assertIn("fetch-depth: 0", quality)
        self.assertRegex(quality, r"GITLEAKS_VERSION: '\d+\.\d+\.\d+'")
        self.assertRegex(quality, r"GITLEAKS_SHA256: [0-9a-f]{64}\n")
        self.assertLess(quality.index("sha256sum --check --strict"), quality.index("tar -xzf"))
        scan = 'git --redact=100 --no-banner --log-opts="--remerge-diff HEAD" .'
        self.assertIn(scan, quality)
        self.assertIn(scan, (ROOT / "scripts/check.sh").read_text(encoding="utf-8"))
        self.assertNotIn("continue-on-error", quality)

    def test_each_accepted_finding_of_the_secret_scan_has_a_reason_and_is_in_the_tests(self):
        lines = (ROOT / ".gitleaksignore").read_text(encoding="utf-8").splitlines()
        for i in (i for i, line in enumerate(lines) if line and not line.startswith("#")):
            self.assertRegex(lines[i], r"^[0-9a-f]{40}:tests/[\w./]+:[\w-]+:\d+$")
            self.assertTrue(lines[i - 1].startswith("# "), lines[i])

    def test_quality_stack_is_configured_and_runs_in_ci(self):
        # Lint and type check are part of the contribution contract: versioned config,
        # pinned tools and a separate job in CI.
        config = (ROOT / "pyproject.toml").read_text(encoding="utf-8")
        for marker in ("[tool.ruff]", "[tool.pyright]", "line-length = 120", 'pythonVersion = "3.11"'):
            self.assertIn(marker, config, marker)
        dev = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
        self.assertRegex(dev, r"(?m)^ruff==\d+\.\d+")
        self.assertRegex(dev, r"(?m)^pyright==\d+\.\d+")
        runtime = (ROOT / "requirements.txt").read_text(encoding="utf-8").lower()
        for tool in ("ruff", "pyright"):
            self.assertNotIn(tool, runtime, "a dev tool does not go into the runtime")
        workflow = (ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8")
        self.assertIn("\n  quality:\n", workflow)
        for step in ("ruff check .", "ruff format --check .", "pyright"):
            self.assertIn(step, workflow, step)

    def test_dependabot_leaves_the_lint_tools_to_manual_bumps(self):
        # ruff, pylint and astroid change the lint rules in a bump; in the `python-runtime` group
        # (patterns "*") a new rule would block the PR that also carries the runtime pins.
        config = (ROOT / ".github/dependabot.yml").read_text(encoding="utf-8")
        blocks = re.split(r"(?m)^  - package-ecosystem: ", config)[1:]
        python = next(block for block in blocks if block.startswith("uv\n"))
        ignored = set(re.findall(r"(?m)^\s+- dependency-name: (\S+)\s*$", python))
        dev = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
        for tool in ("ruff", "pylint", "astroid"):
            self.assertRegex(dev, rf"(?m)^{tool}==\d+\.\d+", tool)
            self.assertIn(tool, ignored, f"dependabot proposes a bump of {tool}")

    def test_dependabot_groups_the_actions_and_leaves_the_playwright_cli_pin(self):
        # One PR per Action splits codeql init/analyze, which only work on the same version;
        # @playwright/cli is bumped by hand, together with docs/GUIDE.md and the tests that name the version.
        config = (ROOT / ".github/dependabot.yml").read_text(encoding="utf-8")
        blocks = {block.split("\n", 1)[0]: block for block in re.split(r"(?m)^  - package-ecosystem: ", config)[1:]}
        actions = blocks["github-actions"]
        self.assertRegex(actions, r"(?m)^    groups:\n      github-actions:\n        patterns: \[\"\*\"\]$")
        npm_ignored = set(re.findall(r"(?m)^\s+- dependency-name: \"?([^\"\s]+)\"?\s*$", blocks["npm"]))
        self.assertIn("@playwright/cli", npm_ignored)
        for name, block in blocks.items():
            self.assertRegex(block, r"(?m)^    cooldown:\n      default-days: \d+$", name)

    def test_dependabot_regenerates_requirements_txt_with_the_uv_ecosystem(self):
        # The `pip` ecosystem recompiles requirements.txt with pip-compile: without `--universal` the PyPy
        # block disappears, and without `--strip-extras` `yt-dlp==` becomes `yt-dlp[default]==`. The `uv`
        # ecosystem runs `uv pip compile` with the options it finds in the file itself and keeps the top comments.
        config = (ROOT / ".github/dependabot.yml").read_text(encoding="utf-8")
        ecosystems = re.findall(r"(?m)^  - package-ecosystem: (\S+)$", config)
        self.assertIn("uv", ecosystems)
        self.assertNotIn("pip", ecosystems, "two Python ecosystems would open duplicate PRs")
        text = (ROOT / "requirements.txt").read_text(encoding="utf-8")
        header = "".join(line for line in text.splitlines(keepends=True) if line.startswith("#"))
        for option in ("--universal", "--generate-hashes", "--python-version 3.11"):
            self.assertIn(option, header, option)
        # Options that Dependabot turns on just because it finds the text in the file, and that would change the output.
        for option in ("--pre", "--no-strip-extras", "index-url http"):
            self.assertNotIn(option, text, option)
        self.assertRegex(text, r"(?m)^yt-dlp==\S+ \\$")
        self.assertRegex(text, r"(?m)^cffi==\S+ ; implementation_name != 'cpython' \\$")

    def test_each_action_has_one_pin_across_the_workflows(self):
        # Two SHAs of the same Action leave a job on an old version and reopen the Dependabot PR
        # every week; every reference is pinned by a 40-digit SHA with the tag in the comment.
        pins: dict[str, set[str]] = {}
        for workflow in sorted((ROOT / ".github/workflows").glob("*.yml")):
            for line in workflow.read_text(encoding="utf-8").splitlines():
                if "uses:" not in line or line.lstrip().startswith("#"):
                    continue
                found = re.match(r"\s*(?:- )?uses: (\S+)$|\s*(?:- )?uses: (\S+)@([0-9a-f]{40}) # (v\d\S*)$", line)
                self.assertIsNotNone(found, f"{workflow.name}: {line.strip()}")
                assert found is not None
                self.assertIsNone(found.group(1), f"{workflow.name}: Action without a SHA pin: {line.strip()}")
                pins.setdefault(found.group(2), set()).add(f"{found.group(3)} # {found.group(4)}")
        self.assertIn("actions/setup-node", pins)
        for action, refs in pins.items():
            self.assertEqual(1, len(refs), f"{action}: {sorted(refs)}")

    def test_codeql_init_and_analyze_share_one_pin(self):
        # analyze reads the configuration written by init and refuses a different version
        # ("Loaded a configuration file for version X, but running version Y").
        workflow = (ROOT / ".github/workflows/codeql.yml").read_text(encoding="utf-8")
        pins = re.findall(r"github/codeql-action/(init|analyze)@([0-9a-f]{40} # v\d\S*)", workflow)
        self.assertEqual(sorted(step for step, _ in pins), ["analyze", "init"], "init/analyze without a SHA pin")
        self.assertEqual(len({pin for _, pin in pins}), 1, pins)

    def test_codeql_skips_only_the_tests_folder(self):
        # The tests/ folder does not go into the package; all the distributed code is still analyzed.
        workflow = (ROOT / ".github/workflows/codeql.yml").read_text(encoding="utf-8")
        found = re.search(r"(?m)^          config-file: \./(\S+)$", workflow)
        self.assertIsNotNone(found, "CodeQL init without a config-file")
        assert found is not None
        config = (ROOT / found.group(1)).read_text(encoding="utf-8")
        ignored = re.findall(r"(?m)^  - (\S+)$", config.split("paths-ignore:", 1)[-1])
        self.assertEqual(["tests"], ignored)
        self.assertNotRegex(config, r"(?m)^paths:")

    def test_ruff_config_extends_the_default_rules_instead_of_replacing_them(self):
        # `select` would replace ruff's default set; `extend-select` adds to it. Only this way is the
        # project a superset of the default, so "passes the default rules" holds by construction.
        ruff = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["ruff"]
        self.assertIn("extend-select", ruff["lint"])
        self.assertNotIn("select", ruff["lint"])
        # ruff still honors the obsolete `select` at the top of `[tool.ruff]` (it only warns, exit 0), and
        # `extend` would inherit the rules of another file: both would replace the default in silence.
        for key in ("select", "extend"):
            self.assertNotIn(key, sorted(ruff), f"[tool.ruff] {key}")
        # `ruff.toml`/`.ruff.toml` win over the pyproject.toml of the same folder, and a
        # pyproject.toml with `[tool.ruff]` in a subfolder applies to the files in it.
        tracked = (
            subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True)
            .stdout.decode("utf-8")
            .split("\0")
        )
        others = [name for name in ("ruff.toml", ".ruff.toml") if (ROOT / name).exists()]
        for path in filter(None, tracked):
            name = path.rsplit("/", 1)[-1]
            if name in {"ruff.toml", ".ruff.toml"}:
                others.append(path)
            elif name == "pyproject.toml" and path != "pyproject.toml" and (ROOT / path).is_file():
                nested = tomllib.loads((ROOT / path).read_text(encoding="utf-8"))
                if "ruff" in nested.get("tool", {}):
                    others.append(path)
        self.assertEqual([], sorted(set(others)), "ruff configuration outside the root pyproject.toml")

    def test_tracked_python_files_are_executable_exactly_when_they_have_a_shebang(self):
        # EXE001/EXE002 (from ruff's default set) only apply on Unix: on Windows, the `ruff check`
        # of check.ps1 does not apply them, and a new file enters the index as 100644. The mode comes
        # from the git index, so the `Tests` matrix checks this on the three systems.
        # To fix it: `git update-index --chmod=+x <file>` (or `--chmod=-x`).
        listing = subprocess.run(
            ["git", "ls-files", "--stage", "-z", "--", "*.py"], cwd=ROOT, check=True, capture_output=True
        ).stdout.decode("utf-8")
        problems = []
        for record in filter(None, listing.split("\0")):
            meta, path = record.split("\t", 1)
            mode = meta.split(" ", 1)[0]
            if mode not in {"100644", "100755"}:
                continue  # symbolic link or submodule: no executable bit to check
            try:
                with (ROOT / path).open("rb") as stream:
                    shebang = stream.read(2) == b"#!"
            except FileNotFoundError:
                continue  # deleted from the worktree without a commit
            if shebang != (mode == "100755"):
                problems.append(f"{path}: mode {mode} {'with' if shebang else 'without'} a shebang")
        self.assertEqual([], problems, "the shebang and the git executable bit do not match")

    def test_local_quality_commands_exist_for_both_platforms(self):
        shell = ROOT / "scripts/check.sh"
        powershell = ROOT / "scripts/check.ps1"
        self.assertTrue(shell.is_file())
        self.assertTrue(powershell.is_file())
        # On Windows the `bash` found is the one from WSL/Git Bash, which does not always understand
        # a `D:\...` path: the shell syntax is checked by the Unix job in CI.
        if os.name != "nt" and shutil.which("bash"):
            parsed = subprocess.run(
                ["bash", "-n", str(shell)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(0, parsed.returncode, parsed.stderr)
        text = shell.read_text(encoding="utf-8")
        for step in (
            "ruff check",
            "ruff format --check",
            "pyright",
            "gen_skill_mirror.py --check",
            "check_anchors.py",
            "unittest discover -s tests",
        ):
            self.assertIn(step, text, step)
        windows = powershell.read_text(encoding="utf-8")
        for step in (
            "ruff check",
            "ruff format --check",
            "pyright",
            "gen_skill_mirror.py",
            "check_anchors.py",
            "unittest",
        ):
            self.assertIn(step, windows, step)
        development = (ROOT / "docs/DEVELOPMENT.md").read_text(encoding="utf-8")
        self.assertIn("scripts/check.sh", development)

    def test_delivery_has_no_parallel_artifact_or_reference_trees(self):
        # `references/` is the plugin's official copy folder since 2.4; what is still
        # forbidden is a second delivery tree or a singular `reference/`.
        for name in ("artifacts", "dist", "reference", "broll", "instagram"):
            self.assertFalse((ROOT / name).exists(), name)
        names = {p.name for p in (ROOT / "references").iterdir() if p.is_file()}
        self.assertLessEqual({"glossary.md", "reply-templates.md"}, names)
        self.assertTrue(all(name.endswith(".md") for name in names), names)
        scripts = ROOT / "scripts"
        self.assertEqual(
            ["getbrolls"],
            sorted(
                path.name
                for path in scripts.iterdir()
                if path.is_dir() and path.name != "__pycache__" and not path.name.startswith(".")
            ),
        )

    def test_public_source_has_no_legacy_product_identity(self):
        legacy = "auto" + "edit"
        problems = []
        for path in ROOT.rglob("*"):
            if not path.is_file() or "__pycache__" in path.parts or path.suffix in {".pyc", ".png"}:
                continue
            if legacy in path.name.lower() or legacy in path.read_text(encoding="utf-8", errors="ignore").lower():
                problems.append(str(path.relative_to(ROOT)))
        self.assertEqual([], problems)

    def test_security_documents_egress_and_absence_of_telemetry(self):
        security = (ROOT / "docs" / "SECURITY.md").read_text(encoding="utf-8")
        for marker in (
            "PyPI",
            "npm ci --ignore-scripts",
            "yt-dlp/curl",
            "No telemetry",
        ):
            self.assertIn(marker, security, marker)

    def test_plugin_install_update_yes_always_pairs_with_expect(self):
        """`--yes` alone installs nothing in `plugins --action install|update` (it
        needs `--expect <sha256>`, see `getbrolls.sdk.install.check_expect`); a
        documented example without `--expect` is a command that fails exactly as
        written."""
        action_re = re.compile(r"--action\s+(install|update)\b")
        yes_re = re.compile(r"--yes\b")
        for relative in (
            "docs/SDK.md",
            "docs/GUIDE.md",
            "plugins/examples/banco_http/README.md",
            "plugins/examples/pasta_local/README.md",
            "plugins/community/README.md",
        ):
            path = ROOT / relative
            for unit in _logical_units(path.read_text(encoding="utf-8")):
                if action_re.search(unit) and yes_re.search(unit):
                    self.assertIn("--expect", unit, f"{relative}: {unit!r}")

    def test_the_validated_python_range_is_named_once(self):
        # The installers delegate to `setup`: the validated range lives in its pip failure message.
        shell = (ROOT / "scripts/install.sh").read_text(encoding="utf-8")
        powershell = (ROOT / "scripts/install.ps1").read_text(encoding="utf-8")
        # The range is the one in the CI matrix (`python-version`), and its top end is the newest classifier.
        workflow = (ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8")
        tested = sorted({tuple(map(int, found.split("."))) for found in re.findall(r"'(3\.\d+)'", workflow)})
        lowest, highest = (".".join(map(str, version)) for version in (tested[0], tested[-1]))
        classifiers = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["classifiers"]
        self.assertIn(f"Programming Language :: Python :: {highest}", classifiers)
        self.assertIn(f"validated on Python {lowest}–{highest}", bootstrap.PIP_VERSION_FAILED)
        for script in (shell, powershell):
            self.assertNotIn("validated on Python", script)
        self.assertIn("exit", shell)
        self.assertIn("throw", powershell)

    def test_installers_delegate_to_setup(self):
        shell = (ROOT / "scripts/install.sh").read_text(encoding="utf-8")
        powershell = (ROOT / "scripts/install.ps1").read_text(encoding="utf-8")
        self.assertIn('scripts/gb.py" setup', shell)
        self.assertIn("setup_status=$?", shell)
        self.assertIn("'setup'", powershell)
        self.assertIn("$SetupStatus -ne 4", powershell)
        for script in (shell, powershell):
            self.assertNotIn("-m venv", script)
            self.assertNotIn("'venv'", script)
            self.assertNotIn("npm --cache", script)
            self.assertNotIn("'--cache'", script)

    def test_launchers_ask_setup_where(self):
        runtime = (ROOT / "scripts/getbrolls/tools/youtube/_runtime.sh").read_text(encoding="utf-8")
        self.assertIn("setup --where", runtime)
        self.assertIn("gb_where_executable venv", runtime)
        self.assertIn("in_use", runtime)
        self.assertIn("set -o pipefail", runtime)
        self.assertIn("--profile off", runtime)
        shell = (ROOT / "scripts/playwright.sh").read_text(encoding="utf-8")
        self.assertIn("gb_where_executable tools", shell)
        powershell = (ROOT / "scripts/playwright.ps1").read_text(encoding="utf-8")
        self.assertIn("'setup', '--where', 'tools'", powershell)
        self.assertIn("'--profile', 'off'", powershell)
        self.assertIn("in_use.executable", powershell)
        for script in (runtime, shell, powershell):
            self.assertNotIn(".tools/node_modules", script)
            self.assertNotIn(".tools\\node_modules", script)
            self.assertNotIn(".venv/bin/yt-dlp", script)

    def test_ci_points_the_runtime_outside_the_checkout(self):
        workflow = (ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8")
        self.assertEqual(2, workflow.count("GB_RUNTIME_DIR=$RUNNER_TEMP/gb-runtime"))
        self.assertNotIn("GB_RUNTIME_DIR: ${{ github.workspace }}", workflow)

    def test_powershell_installer_python_snippets_have_no_double_quotes(self):
        # Windows PowerShell 5.1 strips inner double quotes when passing
        # arguments to native executables, so `python -c '... "x" ...'`
        # reaches Python as `... x ...` and raises SyntaxError.
        # Single quotes escaped as '' survive in both 5.1 and 7.

        powershell = (ROOT / "scripts/install.ps1").read_text(encoding="utf-8")
        snippets = re.findall(r"'-c',\s*'((?:[^']|'')*)'", powershell)
        snippets += re.findall(r"-c\s+'((?:[^']|'')*)'", powershell)
        self.assertGreaterEqual(len(snippets), 1, powershell)
        for snippet in snippets:
            self.assertNotIn('"', snippet, snippet)

    def test_readmes_require_the_whole_stack_before_use(self):
        classifiers = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["classifiers"]
        validated = {
            int(item.rsplit(".", 1)[1])
            for item in classifiers
            if re.fullmatch(r"Programming Language :: Python :: 3\.\d+", item)
        }
        for name, heading in (
            ("README.pt-BR.md", "### 0. Instale a stack inteira"),
            ("README.md", "### 0. Install the whole stack"),
        ):
            readme = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn(heading, readme)
            self.assertLess(readme.index(heading), readme.index("### 1. "))
            self.assertIn("libfreetype", readme)
            # Homebrew's `python` follows the newest version; the versioned formula stays in the validated range.
            brew = re.findall(r"^brew install python(@3\.(\d+))? ffmpeg node git curl$", readme, re.MULTILINE)
            self.assertEqual(1, len(brew), name)
            formula, minor = brew[0]
            self.assertTrue(formula, f"{name}: brew install python without a version")
            self.assertIn(int(minor), validated, name)
            # The versioned formula only links `python3.X` in PATH; its `python3` is in libexec/bin.
            self.assertIn(f'export PATH="$(brew --prefix python{formula})/libexec/bin:$PATH"', readme)
            self.assertEqual(1, readme.count("brew install python"), name)
            self.assertIn("winget install", readme)
            self.assertIn("contact_sheet.labels: true", readme)

    def test_installers_surface_the_doctor_exit_code(self):
        # doctor exits 4 when `summary.missing` is not empty: the installer passes the
        # code on and says what it means, instead of dying silently from `set -e`/`throw`.
        shell = (ROOT / "scripts/install.sh").read_text(encoding="utf-8")
        powershell = (ROOT / "scripts/install.ps1").read_text(encoding="utf-8")
        self.assertIn("status=$?", shell)
        self.assertIn('exit "$status"', shell)
        for script in (shell, powershell):
            self.assertIn("doctor found open items", script)
            self.assertIn("items are missing", script)
            self.assertIn("summary.missing", script)
        self.assertIn("exit 4", powershell)

    def test_installers_warn_about_missing_drawtext(self):
        for name in ("scripts/install.sh", "scripts/install.ps1"):
            script = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn("drawtext", script)
            self.assertIn("libfreetype", script)

    def test_contribution_templates_are_present(self):
        bug = ROOT / ".github/ISSUE_TEMPLATE/bug_report.md"
        config = ROOT / ".github/ISSUE_TEMPLATE/config.yml"
        pull_request = ROOT / ".github/PULL_REQUEST_TEMPLATE.md"
        for path in (bug, config, pull_request):
            self.assertTrue(path.is_file(), str(path))
        report = bug.read_text(encoding="utf-8")
        for marker in ("Operating system", "python3 --version", "gb.py doctor"):
            self.assertIn(marker, report, marker)
        self.assertIn("brolls/getbrolls.log", report)
        settings = config.read_text(encoding="utf-8")
        self.assertIn("blank_issues_enabled: true", settings)
        self.assertIn("/security/advisories/new", settings)
        for name, label in (("feature_request.md", "labels: enhancement"), ("question.md", "labels: question")):
            text = (ROOT / ".github/ISSUE_TEMPLATE" / name).read_text(encoding="utf-8")
            self.assertIn(label, text, name)
        template = pull_request.read_text(encoding="utf-8")
        for command in (
            "bash scripts/install.sh --check",
            "python3 scripts/gb.py doctor",
            "python3 -m unittest discover -s tests -v",
        ):
            self.assertIn(command, template, command)

    def test_code_of_conduct_reports_through_the_documented_private_channel_only(self):
        text = (ROOT / "CODE_OF_CONDUCT.md").read_text(encoding="utf-8")
        self.assertLess(len(text.splitlines()), 40, "the code of conduct is short")
        # The only documented private channel is the repository form: no invented e-mail.
        self.assertIn("https://github.com/engenheirodevideo/get-brolls/security/advisories/new", text)
        self.assertIn("(docs/SECURITY.md)", text)
        self.assertNotRegex(text, r"[\w.+-]+@[\w-]+\.[\w.]+|mailto:")
        self.assertIn("[Code of conduct](CODE_OF_CONDUCT.md)", (ROOT / "CONTRIBUTING.md").read_text(encoding="utf-8"))
        self.assertIn("(CODE_OF_CONDUCT.md)", (ROOT / "AGENTS.md").read_text(encoding="utf-8"))

    def test_tracked_top_level_entries_are_known(self):
        """Only what belongs to the package goes into the index: each tracked top-level entry
        is in the known list. What is tracked must not name a machine path either."""
        tracked = [
            path
            for path in subprocess.run(
                ["git", "ls-files", "-z"],
                cwd=ROOT,
                check=True,
                capture_output=True,
            )
            .stdout.decode("utf-8")
            .split("\0")
            if path
        ]
        top_level = {path.split("/", 1)[0] for path in tracked}
        unknown = sorted(top_level - TRACKED_TOP_LEVEL)
        self.assertEqual([], unknown, "top-level entry outside the known list")
        # A real machine path, not the `/Users/...` example of the rule in AGENTS.md.
        for path in tracked:
            if path == "tests/test_repository.py":  # the pattern itself
                continue
            if not path.endswith(LOCAL_PATH_SCAN_SUFFIXES):
                continue
            text = (ROOT / path).read_text(encoding="utf-8", errors="replace")
            self.assertIsNone(LOCAL_PATH_PATTERN.search(text), f"local path in {path}")

    def test_local_path_pattern_catches_windows_and_uppercase_user_dirs(self):
        """Regression test of the stricter regex: it covers a Windows path and a user
        name with a capital letter, without depending on `git ls-files`: the assertion is about
        the pattern itself. Synthetic samples, not real machine paths."""
        matching_samples = (
            r"C:\Users\Foo\project\notes.md",
            "/Users/Reviewer/workspace/note.md",
            "/home/Reviewer/projects/note.md",
        )
        for sample in matching_samples:
            self.assertIsNotNone(LOCAL_PATH_PATTERN.search(sample), sample)
        for suffix in (".canvas", ".svg", ".html"):
            self.assertIn(suffix, LOCAL_PATH_SCAN_SUFFIXES, suffix)

    def test_preflight_script_exists_and_contains_the_release_gates(self):
        """`scripts/preflight.sh` holds the verification in one place: whoever reads `release.yml`
        sees the call, but the verified steps (consistent version and offline
        suite) live in the script, so that they run the same locally and in CI."""
        preflight = ROOT / "scripts" / "preflight.sh"
        self.assertTrue(preflight.is_file())
        self.assertTrue(os.access(preflight, os.X_OK), "scripts/preflight.sh needs the executable bit")
        text = preflight.read_text(encoding="utf-8")
        self.assertNotIn("\r", text, "scripts/preflight.sh must use LF, not CRLF")
        for marker in (
            "--ref",
            "--version",
            "__version__",
            "python3 -m unittest discover -s tests",
            "gen_skill_mirror.py --check",
            "check_anchors.py",
            "PREFLIGHT OK",
        ):
            self.assertIn(marker, text, marker)
        # The announced steps are numbered in sequence, all with the same total.
        steps = re.findall(r'^echo "==> (\d+)/(\d+) ', text, re.MULTILINE)
        self.assertTrue(steps)
        self.assertEqual([(str(n), str(len(steps))) for n in range(1, len(steps) + 1)], steps)
        self.assertEqual(6, len(steps), "version, frontmatter, entries, mirror, anchors, suite")
        self.assertNotIn(
            "git archive",
            text,
            "preflight.sh must not use git archive: it hides export-ignore paths and has no .git for git ls-files",
        )
        if os.name != "nt" and shutil.which("bash"):
            parsed = subprocess.run(
                ["bash", "-n", str(preflight)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(0, parsed.returncode, parsed.stderr)

    def test_python_text_io_declares_utf8_explicitly(self):
        problems = []
        for path in (ROOT / "scripts").rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                if not isinstance(node.func, ast.Attribute):
                    continue
                if node.func.attr not in {"read_text", "write_text"}:
                    continue
                if not any(keyword.arg == "encoding" for keyword in node.keywords):
                    problems.append(f"{path.relative_to(ROOT)}:{node.lineno}")
        self.assertEqual([], problems, "text I/O without explicit UTF-8")

    def test_text_subprocesses_declare_utf8_explicitly(self):
        problems = []
        for path in (ROOT / "scripts").rglob("*.py"):
            tree = ast.parse(path.read_text(encoding="utf-8"), filename=str(path))
            for node in ast.walk(tree):
                if not isinstance(node, ast.Call):
                    continue
                if not isinstance(node.func, ast.Attribute):
                    continue
                if node.func.attr != "run":
                    continue
                keywords = {keyword.arg: keyword.value for keyword in node.keywords}
                text_mode = keywords.get("text") or keywords.get("universal_newlines")
                if not isinstance(text_mode, ast.Constant) or text_mode.value is not True:
                    continue
                if "encoding" not in keywords:
                    problems.append(f"{path.relative_to(ROOT)}:{node.lineno}")
        self.assertEqual([], problems, "text subprocess without explicit UTF-8")


class LicenseDeclarationTests(unittest.TestCase):
    """The project license is AGPL-3.0-only, declared the same in each manifest and shipped in the package."""

    LICENSE_ID = "AGPL-3.0-only"

    def test_every_manifest_declares_the_same_license(self):
        pyproject = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        plugin = json.loads((ROOT / ".claude-plugin" / "plugin.json").read_text(encoding="utf-8"))
        bridge = json.loads(
            (ROOT / "plugins" / "bridges" / "hyperframes" / "getbrolls-plugin.json").read_text(encoding="utf-8")
        )
        skill = (ROOT / "SKILL.md").read_text(encoding="utf-8")
        self.assertEqual(
            [self.LICENSE_ID] * 3,
            [pyproject["license"], plugin["license"], bridge["license"]],
        )
        self.assertIn(f"\nlicense: {self.LICENSE_ID}\n", skill)

    def test_the_notice_names_the_license_and_its_companions(self):
        notice = (ROOT / "NOTICE").read_text(encoding="utf-8")
        for needle in (
            "Copyright (c) 2026 Bruno Moreira (@zbrunomoreira)",
            "AGPL-3.0-only",
            "THIRD_PARTY_NOTICES.md",
            "PLUGIN_EXCEPTION.md",
            "TRADEMARKS.md",
        ):
            self.assertIn(needle, notice)

    def test_both_readmes_license_the_whole_project(self):
        # The license covers the whole project, not only the code package; PT and EN say the same.
        for name, sentence in (
            ("README.pt-BR.md", "O GET B-ROLLS é distribuído sob a [licença AGPL-3.0-only](LICENSE)."),
            ("README.md", "GET B-ROLLS is distributed under the [AGPL-3.0-only license](LICENSE)."),
        ):
            text = (ROOT / name).read_text(encoding="utf-8")
            self.assertIn(sentence, text, name)
            self.assertNotRegex(text, r"O código do getbrolls é distribuído|The getbrolls code is distributed", name)

    def test_license_documents_ship_in_wheel_and_sdist(self):
        config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))
        wanted = {"LICENSE", "NOTICE", "PLUGIN_EXCEPTION.md", "TRADEMARKS.md", "THIRD_PARTY_NOTICES.md"}
        self.assertLessEqual(wanted, set(config["project"]["license-files"]))
        self.assertLessEqual(wanted, set(config["tool"]["hatch"]["build"]["targets"]["sdist"]["only-include"]))

    OFFICIAL_AGPL_3_SHA256 = "0d96a4ff68ad6d4b6f1f30f713b18d5184912ba8dd389f86aa7710db079abcb0"

    def _license_text(self) -> str:
        return (ROOT / "LICENSE").read_bytes().decode("utf-8")

    def test_license_file_is_the_agpl_3_text(self):
        text = self._license_text()
        first = next(line for line in text.splitlines() if line.strip())
        self.assertEqual("GNU AFFERO GENERAL PUBLIC LICENSE", first.strip())
        self.assertIn("Version 3, 19 November 2007", text)

    def test_license_file_is_the_unmodified_official_text(self):
        # Hash of the text with line endings normalized to LF: the Windows checkout may convert them.
        normalized = self._license_text().replace("\r\n", "\n").encode("utf-8")
        self.assertEqual(self.OFFICIAL_AGPL_3_SHA256, hashlib.sha256(normalized).hexdigest())

    def test_project_notices_declare_the_current_license(self):
        sections = {
            "README.pt-BR.md": "## Autor",
            "README.md": "## Author",
            "CONTRIBUTING.md": "## License",
            "THIRD_PARTY_NOTICES.md": "# Third-party notices",
            "NOTICE": "Get B-rolls",
            "PLUGIN_EXCEPTION.md": "# Plugin exception",
        }
        for rel, heading in sections.items():
            text = (ROOT / rel).read_text(encoding="utf-8")
            section = text.partition(heading + "\n")[2].partition("\n## ")[0]
            self.assertIn(self.LICENSE_ID, section, rel)
            prose = "\n".join(line for line in section.splitlines() if not line.startswith("|"))
            prose = re.sub(r"https?://\S+", "", prose)
            self.assertNotRegex(prose, r"(?i)\bAGPL-[0-9.]+-or-later\b", rel)
            versions = set(re.findall(r"\bv?(\d+\.\d+\.\d+)\b", prose))
            self.assertLessEqual(versions, {__version__}, rel)

    def test_plugin_sources_point_to_the_additional_permission(self):
        sdk = ROOT / "scripts" / "getbrolls" / "sdk"
        examples = ROOT / "plugins" / "examples"
        for source in (sdk / "__init__.py", sdk / "scaffold.py", *examples.glob("*/plugin.py")):
            self.assertIn("PLUGIN_EXCEPTION.md", source.read_text(encoding="utf-8"), str(source))


# Plugin folders from before the single `plugins/` tree, built in parts so that this file does not match itself.
OLD_PLUGIN_FOLDERS = re.compile(
    "plugins" + "_official|plugins" + r"[/\\]official\b|examples" + r"[/\\]plugins(?:[/\\][a-z_]+)?"
)
# No tracked file names the old paths; the table stays for an exception named per file.
OLD_PLUGIN_FOLDERS_ALLOWED: dict[str, set[str]] = {}


class PluginTreeLayoutTests(unittest.TestCase):
    """Every kind of plugin lives in one tree, `plugins/`: bridges, getbrolls plugins, community and examples."""

    def test_every_plugin_kind_lives_under_plugins(self):
        bridges = sorted(path.name for path in (ROOT / "plugins" / "bridges").iterdir() if path.is_dir())
        self.assertEqual(["hyperframes"], bridges)
        self.assertEqual(["README.md"], sorted(path.name for path in (ROOT / "plugins" / "getbrolls").iterdir()))
        examples = sorted(path.name for path in (ROOT / "plugins" / "examples").iterdir() if path.is_dir())
        self.assertEqual(["banco_http", "exporter_example", "pasta_local"], examples)
        self.assertTrue((ROOT / "plugins" / "community" / "README.md").is_file())
        self.assertFalse((ROOT / ("plugins" + "_official")).exists())
        self.assertFalse((ROOT / "examples" / "plugins").exists())

    def test_no_tracked_file_names_the_old_plugin_folders(self):
        tracked = (
            subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True)
            .stdout.decode("utf-8")
            .split("\0")
        )
        problems = []
        for path in filter(None, tracked):
            if OLD_PLUGIN_FOLDERS.search(path):
                problems.append(f"{path}: old path")
                continue
            try:
                text = (ROOT / path).read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue  # binary, or deleted from the worktree without a commit
            allowed = OLD_PLUGIN_FOLDERS_ALLOWED.get(path, set())
            for number, line in enumerate(text.splitlines(), 1):
                problems.extend(
                    f"{path}:{number}: {match.group(0)}"
                    for match in OLD_PLUGIN_FOLDERS.finditer(line)
                    if match.group(0) not in allowed
                )
        self.assertEqual([], problems)

    def test_the_old_folder_pattern_matches_both_old_forms(self):
        self.assertIsNotNone(OLD_PLUGIN_FOLDERS.search("in `plugins" + "_official/hyperframes/`"))
        self.assertIsNotNone(OLD_PLUGIN_FOLDERS.search("in `plugins" + "/official/hyperframes/`"))
        self.assertIsNone(OLD_PLUGIN_FOLDERS.search("plugins/bridges/hyperframes and plugins/getbrolls/"))
        found = OLD_PLUGIN_FOLDERS.search("cp -r examples" + "/plugins/pasta_local ~/")
        self.assertEqual("examples" + "/plugins/pasta_local", found.group(0) if found else None)
        self.assertIsNone(OLD_PLUGIN_FOLDERS.search("plugins/examples/pasta_local and examples/plans/reels.plan.json"))
        self.assertIsNotNone(OLD_PLUGIN_FOLDERS.search("Copy-Item examples" + "\\plugins\\pasta_local"))


if __name__ == "__main__":
    unittest.main()
