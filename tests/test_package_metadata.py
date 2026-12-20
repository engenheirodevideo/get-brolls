"""Os metadados do pacote no PyPI: descrição longa própria, links absolutos, URLs e palavras-chave."""

import re
import shlex
import tomllib
import unittest

import _isolation  # noqa: F401  (efeito de import: define GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT

from getbrolls import __version__

REPO = "https://github.com/engenheirodevideo/get-brolls"
LONG_DESCRIPTION = "packaging/PYPI.md"
LINK = re.compile(r"\]\(([^)\s]+)\)|<(https?://[^>\s]+)>|\bsrc=\"([^\"]+)\"")


def _project():
    return tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]


def _description():
    return (ROOT / LONG_DESCRIPTION).read_text(encoding="utf-8")


class LongDescriptionTests(unittest.TestCase):
    def test_pyproject_uses_the_dedicated_description_not_the_readme(self):
        self.assertEqual(LONG_DESCRIPTION, _project()["readme"])

    def test_every_link_is_absolute_because_pypi_has_no_repository_to_resolve_against(self):
        links = [next(part for part in match.groups() if part) for match in LINK.finditer(_description())]
        self.assertTrue(links)
        for link in links:
            self.assertTrue(link.startswith("https://"), link)
        self.assertNotRegex(_description(), r"!\[")

    def test_repository_links_point_at_the_default_branch_or_the_repository_root(self):
        for link in re.findall(rf"{re.escape(REPO)}\S*?(?=[)>\s]|$)", _description()):
            self.assertRegex(link, rf"^{re.escape(REPO)}(/blob/main/\S+|/security/policy|)$", link)

    def test_it_installs_with_uv_then_runs_setup_and_doctor_in_that_order(self):
        block = re.search(r"```sh\n(.*?)```", _description(), re.DOTALL)
        self.assertIsNotNone(block)
        lines = block.group(1).splitlines() if block else []
        self.assertEqual(["uv tool install --python 3.13 getbrolls", "getbrolls setup", "getbrolls doctor"], lines)

    def test_english_comes_first_and_the_portuguese_section_is_short(self):
        text = _description()
        portuguese = text.index("## Português")
        self.assertLess(text.index("## Install"), portuguese)
        english_tail = text.index("## License and links")
        self.assertLess(english_tail - portuguese, 1800)


class ProjectMetadataTests(unittest.TestCase):
    def test_urls_cover_documentation_source_issues_and_security(self):
        urls = _project()["urls"]
        for name in ("Homepage", "Documentation", "Source", "Issues", "Security"):
            self.assertIn(name, urls)
        self.assertEqual(REPO, urls["Source"])
        self.assertEqual(f"{REPO}/issues", urls["Issues"])
        self.assertEqual(f"{REPO}/security/policy", urls["Security"])
        for url in urls.values():
            self.assertTrue(url.startswith(REPO), url)

    def test_both_command_names_start_the_same_entry_point(self):
        scripts = _project()["scripts"]
        self.assertEqual({"getbrolls", "get-brolls"}, set(scripts))
        self.assertEqual({"getbrolls.cli:entrypoint"}, set(scripts.values()))

    def test_keywords_are_present_and_unique(self):
        keywords = _project()["keywords"]
        self.assertGreaterEqual(len(keywords), 5)
        self.assertEqual(len(keywords), len(set(keywords)))
        self.assertIn("b-roll", keywords)

    def test_license_stays_an_spdx_expression_without_a_license_classifier(self):
        project = _project()
        self.assertEqual("AGPL-3.0-only", project["license"])
        self.assertFalse([item for item in project["classifiers"] if item.startswith("License ::")])
        self.assertIn("Topic :: Multimedia :: Video", project["classifiers"])

    def test_the_sdist_ships_the_description_and_keeps_the_npm_launcher_out(self):
        allowlist = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["tool"]["hatch"]["build"][
            "targets"
        ]["sdist"]["only-include"]
        self.assertIn(LONG_DESCRIPTION, allowlist)
        self.assertIn("packaging/data_manifest.txt", allowlist)
        self.assertNotIn("packaging", allowlist)


class InstallDocsTests(unittest.TestCase):
    DOCS = ("README.md", "README.en.md", "docs/GUIDE.md", "docs/MANUAL.md")

    def read(self, relative):
        return (ROOT / relative).read_text(encoding="utf-8")

    def test_every_install_doc_gives_the_short_uv_and_pipx_forms_and_the_npx_alternative(self):
        for relative in self.DOCS:
            text = self.read(relative)
            for command in (
                "uv tool install --python 3.13 getbrolls",
                "pipx install --python python3 getbrolls",
                "npx getbrolls",
            ):
                self.assertIn(command, text, f"{relative}: {command}")

    def test_the_plugin_and_clone_routes_stay_documented_on_the_release_tag(self):
        for relative in ("README.md", "README.en.md", "docs/GUIDE.md"):
            text = self.read(relative)
            self.assertRegex(text, r"/plugin marketplace add engenheirodevideo/get-brolls#v\d+\.\d+\.\d+", relative)
            self.assertRegex(text, r"git clone --branch v\d+\.\d+\.\d+ --depth 1", relative)

    def test_update_and_reinstall_use_the_index_not_a_git_url(self):
        manual = self.read("docs/MANUAL.md")
        self.assertIn("uv tool upgrade getbrolls", manual)
        self.assertIn("pipx upgrade getbrolls", manual)
        self.assertIn("`uv tool install --reinstall --python 3.13 getbrolls`", manual)
        self.assertIn("`pipx install --force --python python3 getbrolls`", manual)
        self.assertIn("Uma instalação feita pelo Git", manual)
        for relative in (*self.DOCS, "docs/SDK.md"):
            self.assertNotRegex(self.read(relative), r"(?:uv tool install|pipx install)[^\n]*git\+", relative)
        for relative in (*self.DOCS, "docs/SDK.md", "packaging/PYPI.md", "packaging/npm/README.md"):
            self.assertNotRegex(self.read(relative), r"(?:uv tool install|pipx install)[^\n`]*getbrolls==", relative)

    def test_every_pinned_release_reference_in_the_docs_is_the_current_version(self):
        """Plugin, clone e exemplos citam a versão em uso: o `bump_version.py` as reescreve; aqui se confere."""
        pattern = re.compile(r"#v(\d+\.\d+\.\d+)|--branch v(\d+\.\d+\.\d+)|getbrolls==(\d+\.\d+\.\d+)")
        for relative in (*self.DOCS, "AGENTS.md"):
            found = [next(part for part in match.groups() if part) for match in pattern.finditer(self.read(relative))]
            self.assertTrue(found, relative)
            self.assertEqual({__version__}, set(found), relative)

    def test_npx_needs_uvx_only_and_the_docs_do_not_claim_that_nothing_is_downloaded(self):
        for relative in (*self.DOCS, "packaging/PYPI.md", "packaging/npm/README.md"):
            text = self.read(relative)
            self.assertNotRegex(
                text, r"(?i)never downloads|without installing anything|sem instalar nada.{0,40}npx", relative
            )
            self.assertNotRegex(
                text, r"(?i)npx[^\n]{0,200}\(or `pipx run`\)|npx[^\n]{0,200}\(ou `pipx run`\)", relative
            )
            for sentence in re.findall(r"[^.\n]*`npx getbrolls <(?:command|comando)>`[^\n]*", text):
                self.assertIn("uvx", sentence, relative)
                self.assertRegex(sentence, r"(?i)cache", relative)

    def test_issue_templates_name_npx_as_an_install_kind(self):
        for name in ("bug_report.md", "question.md"):
            text = self.read(f".github/ISSUE_TEMPLATE/{name}")
            self.assertIn("`npx getbrolls`", text, name)


BUILD_CONSTRAINTS = "packaging/build-constraints.txt"
PIP_INSTALL = re.compile(r"(?:-m|\buv) pip install\b(.*)")
PINNED = re.compile(r"^[A-Za-z0-9_.-]+==[0-9][0-9A-Za-z.]*$")
# Opções do `pip install`/`uv pip install` que consomem o argumento seguinte (nenhuma delas é um pacote).
PIP_VALUE_OPTIONS = frozenset(
    {
        "-r",
        "--requirement",
        "-c",
        "--constraint",
        "--python",
        "-i",
        "--index-url",
        "--extra-index-url",
        "-f",
        "--find-links",
        "-t",
        "--target",
        "--prefix",
        "--root",
    }
)


def _unpinned_pip_operands(text: str) -> list[str]:
    """Os pacotes de cada `pip install` do texto que não estão fixados com `==`.

    Linhas continuadas com `\\` contam como uma; o comando termina em `&&`, `||`, `;`, `|` ou comentário. Opções e
    seus valores ficam de fora, e um argumento que começa com `$` (o wheel recém-montado, ou a linha `==` tirada do
    arquivo de requisitos) é expansão do shell, não nome de pacote.
    """
    found = []
    for match in PIP_INSTALL.finditer(text.replace("\\\n", " ")):
        command = re.split(r"&&|\|\||;|\||\s#", match.group(1), maxsplit=1)[0]
        skip_value = False
        for token in shlex.split(command):
            if skip_value:
                skip_value = False
            elif token.startswith("-"):
                skip_value = token in PIP_VALUE_OPTIONS
            elif not token.startswith("$") and not PINNED.match(token):
                found.append(token)
    return found


class ReproducibleBuildTests(unittest.TestCase):
    """O release reconstrói o sdist e o wheel a cada execução completa: o backend e as ferramentas ficam fixos."""

    def test_the_build_backend_is_pinned_to_one_exact_version(self):
        config = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["build-system"]
        self.assertEqual("hatchling.build", config["build-backend"])
        self.assertEqual(["hatchling==1.33.0"], config["requires"])

    def test_the_dependencies_of_the_build_backend_are_pinned_in_a_constraints_file(self):
        lines = [
            line.strip()
            for line in (ROOT / BUILD_CONSTRAINTS).read_text(encoding="utf-8").splitlines()
            if line.strip() and not line.lstrip().startswith("#")
        ]
        self.assertTrue(lines)
        for line in lines:
            self.assertRegex(line, PINNED, line)
        names = {line.split("==", 1)[0].lower() for line in lines}
        self.assertEqual(len(lines), len(names), lines)
        requires = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["build-system"]["requires"]
        self.assertLessEqual(set(requires), set(lines))
        # As dependências do hatchling que o build isolado instala (a lista do metadado da versão fixada).
        self.assertLessEqual({"packaging", "pathspec", "pluggy", "trove-classifiers"}, names)

    def test_every_build_in_the_workflows_uses_the_build_constraints(self):
        for name in ("release.yml", "test.yml"):
            text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
            builds = re.findall(r"uv build\b[^\n]*", text)
            with self.subTest(workflow=name):
                self.assertTrue(builds)
                for build in builds:
                    self.assertIn(f"--build-constraints {BUILD_CONSTRAINTS}", build)

    def test_every_tool_the_workflows_install_with_pip_is_pinned(self):
        for name in ("release.yml", "test.yml"):
            text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
            with self.subTest(workflow=name):
                self.assertEqual([], _unpinned_pip_operands(text))

    def test_every_package_operand_of_a_pip_install_is_checked(self):
        cases = {
            'run: python -m pip install "uv==0.11.14"': [],
            "run: python -m pip install uv==0.11.14 other": ["other"],
            "run: python -m pip install --quiet a==1 b>=2 && echo done": ["b>=2"],
            "run: python -m pip install -r requirements-dev.txt extra": ["extra"],
            'run: python -m uv pip install --python "$PY" "$RUNNER_TEMP"/dist/x.whl tool': ["tool"],
            "run: python -m pip install --index-url https://example.invalid/simple pkg==1.0": [],
            "run: python -m pip install \\\n            first==1 \\\n            second": ["second"],
            "run: python -m pip install \"$(grep -E '^coverage==' requirements-dev.txt)\"": [],
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(expected, _unpinned_pip_operands(text))


if __name__ == "__main__":
    unittest.main()
