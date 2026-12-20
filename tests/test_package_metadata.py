"""Os metadados do pacote no PyPI: descrição longa própria, links absolutos, URLs e palavras-chave."""

import re
import shlex
import tempfile
import tomllib
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (efeito de import: define GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT
from _workflow import workflow_steps

from getbrolls import __version__

REPO = "https://github.com/engenheirodevideo/get-brolls"
LONG_DESCRIPTION = "packaging/PYPI.md"
# As referências de versão deste repositório e deste pacote, e só elas: `other-<repositório>#v…` ou o clone de outro
# projeto não contam.
# A versão inteira, sufixo incluído (`-rc1`, `.1`, `+build`, `rc1`, `.post1`, `.dev1`): um ponto final de frase fica
# de fora.
_VERSION_TEXT = r"(\d+\.\d+\.\d+(?:\.\d+|\.[A-Za-z]\w*|[-+][0-9A-Za-z.]*[0-9A-Za-z]|[A-Za-z]\w*)*)"
RELEASE_REFERENCE = re.compile(
    rf"(?<![\w./-])engenheirodevideo/get-brolls#v{_VERSION_TEXT}"
    rf"|--branch v{_VERSION_TEXT} --depth 1 https://github\.com/engenheirodevideo/get-brolls\.git(?=$|[\s\x22\x27\x60])"
    rf"|(?<![\w./-])getbrolls=={_VERSION_TEXT}"
)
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
        for relative in (*self.DOCS, "AGENTS.md"):
            found = [
                next(part for part in match.groups() if part)
                for match in RELEASE_REFERENCE.finditer(self.read(relative))
            ]
            self.assertTrue(found, relative)
            self.assertEqual({__version__}, set(found), relative)

    def test_the_reference_pattern_reads_only_this_repository_and_this_package(self):
        text = (
            "widget/tools#v1.2.3\n"
            "other-engenheirodevideo/get-brolls#v0.0.1\n"
            "git clone --branch v0.0.2 --depth 1 https://github.com/widget/tools.git\n"
            "other-getbrolls==0.0.3\n"
            "engenheirodevideo/get-brolls#v9.9.1 "
            "--branch v9.9.2 --depth 1 https://github.com/engenheirodevideo/get-brolls.git getbrolls==9.9.3\n"
        )
        found = [next(part for part in match.groups() if part) for match in RELEASE_REFERENCE.finditer(text)]
        self.assertEqual(["9.9.1", "9.9.2", "9.9.3"], found)
        clone = "--branch v{} --depth 1 https://github.com/engenheirodevideo/get-brolls.git"
        for suffix in ("-mirror", ".-mirror.git", "..mirror.git", ".bak"):
            with self.subTest(suffix=suffix):
                self.assertEqual([], list(RELEASE_REFERENCE.finditer(clone.format("0.0.4") + suffix + "\n")))
        ended = f"{clone.format('0.0.5')}`\n'{clone.format('0.0.6')}'\n{clone.format('0.0.7')}"
        found = [next(part for part in match.groups() if part) for match in RELEASE_REFERENCE.finditer(ended)]
        self.assertEqual(["0.0.5", "0.0.6", "0.0.7"], found)

    def test_the_reference_pattern_reads_the_whole_version_text(self):
        # Um sufixo é outra versão: sai inteiro e não passa por igual à atual.
        text = (
            "engenheirodevideo/get-brolls#v9.9.1-rc1 getbrolls==9.9.1.1 engenheirodevideo/get-brolls#v9.9.1+build "
            "getbrolls==9.9.1rc1 "
            "--branch v9.9.1-rc.2 --depth 1 https://github.com/engenheirodevideo/get-brolls.git "
            "getbrolls==9.9.1.post1 getbrolls==9.9.1.dev1 "
            "use getbrolls==9.9.1.\n"
        )
        found = [next(part for part in match.groups() if part) for match in RELEASE_REFERENCE.finditer(text)]
        self.assertEqual(
            ["9.9.1-rc1", "9.9.1.1", "9.9.1+build", "9.9.1rc1", "9.9.1-rc.2", "9.9.1.post1", "9.9.1.dev1", "9.9.1"],
            found,
        )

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
REQUIREMENT_OPTIONS = frozenset({"-r", "--requirement"})
# Os únicos operandos dinâmicos aceitos: o wheel recém-montado pelo próprio job (arquivo local, não um nome do índice).
LOCAL_WHEELS = frozenset({"$RUNNER_TEMP/dist/getbrolls-*.whl"})
# `"$(grep -E '^<pacote>==' <arquivo>)"`: a linha fixada tirada de um arquivo de requisitos, conferida no arquivo.
GREPPED_PIN = re.compile(r"^\$\(grep -E '\^([A-Za-z0-9_.-]+)==' ([A-Za-z0-9_./-]+)\)$")
SHELL_OPERATOR = re.compile(r"^[;&|()<>]+$")


def _shell_commands(script: str) -> list[list[str]]:
    """Os comandos simples do script, já em argumentos: linhas continuadas com `\\` juntas, divididos em `&&`, `||`,
    `;`, `|` e quebra de linha, sem comentários."""
    commands = []
    for line in script.replace("\\\n", " ").splitlines():
        lexer = shlex.shlex(line, posix=True, punctuation_chars=True)
        lexer.whitespace_split = True
        current: list[str] = []
        for token in lexer:
            if SHELL_OPERATOR.match(token):
                commands.append(current)
                current = []
            else:
                current.append(token)
        commands.append(current)
    return [command for command in commands if command]


ASSIGNMENT = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _command_start(command: list[str]) -> tuple[int, bool]:
    """Onde o programa do comando começa, depois de atribuições `NOME=valor`, e se esse programa é `env`."""
    index = 0
    while index < len(command) and ASSIGNMENT.match(command[index]):
        index += 1
    through_env = index < len(command) and command[index].rsplit("/", 1)[-1] == "env"
    return index, through_env


def _pip_installs(script: str) -> list[list[str]]:
    """Os argumentos depois de `install` de cada `pip install`, `pip3 install`, `python -m pip install` e
    `uv pip install` do script, com ou sem atribuições ou `env` à frente.

    Depois de um `env`, cujas opções podem levar um argumento separado (`-u NOME`, `-C pasta`, `-S texto`), qualquer
    `pip install` adiante conta: o primeiro achado é o comando.
    """
    found = []
    for command in _shell_commands(script):
        start, through_env = _command_start(command)
        for index, token in enumerate(command[:-1]):
            # `pip` na posição de comando: o programa do comando (ou qualquer argumento depois de um `env`), depois de
            # `-m` ou depois de `uv`.
            runs = (
                index == start
                or (through_env and index > start)
                or command[index - 1] == "-m"
                or command[index - 1].rsplit("/", 1)[-1] == "uv"
            )
            if runs and token.rsplit("/", 1)[-1] in ("pip", "pip3") and command[index + 1] == "install":
                found.append(command[index + 2 :])
                break
    return found


def _unpinned_requirements(path) -> list[str]:
    """As linhas de um arquivo de requisitos (e dos que ele inclui com `-r`) que não fixam a versão com `==`."""
    if not path.is_file():
        return [f"{path.name}: arquivo ausente"]
    found = []
    for raw in path.read_text(encoding="utf-8").replace("\\\n", " ").splitlines():
        tokens = shlex.split(raw, comments=True)
        if not tokens:
            continue
        if tokens[0] in REQUIREMENT_OPTIONS and len(tokens) > 1:
            found += _unpinned_requirements(path.parent / tokens[1])
        elif not PINNED.match(tokens[0]):
            found.append(f"{path.name}: {raw.strip()}")
    return found


def _grepped_pin_problems(token: str, root) -> list[str]:
    match = GREPPED_PIN.match(token)
    if match is None:
        return [token]
    name, filename = match.groups()
    lines = [
        line for line in (root / filename).read_text(encoding="utf-8").splitlines() if line.startswith(name + "==")
    ]
    if len(lines) != 1 or not PINNED.match(lines[0].strip()):
        return [f"{filename}: {name} não está fixado uma única vez ({lines})"]
    return []


def _attached_requirement(token: str) -> str:
    """O arquivo de `-r<arquivo>` ou `--requirement=<arquivo>` num argumento só; vazio para qualquer outro."""
    if token.startswith("--requirement="):
        return token.split("=", 1)[1]
    if token.startswith("-r") and not token.startswith("--"):
        return token[len("-r") :]
    return ""


def _unpinned_pip_operands(script: str, root=ROOT) -> list[str]:
    """Os pacotes de cada `pip install` do script que não estão fixados com `==`.

    Cada comando é lido sozinho; opções e seus valores ficam de fora, os arquivos de `-r` são lidos linha a linha (a
    partir de `root`) e um argumento dinâmico só passa se for o wheel local do job ou a linha `==` tirada de um
    arquivo de requisitos que fixa aquele pacote.
    """
    found = []
    for arguments in _pip_installs(script):
        option = None
        for token in arguments:
            if option is not None:
                if option in REQUIREMENT_OPTIONS:
                    found += _unpinned_requirements(root / token)
                option = None
            elif _attached_requirement(token):
                found += _unpinned_requirements(root / _attached_requirement(token))
            elif token.startswith("-"):
                option = token if token in PIP_VALUE_OPTIONS else None
            elif token.startswith("$"):
                if token not in LOCAL_WHEELS:
                    found += _grepped_pin_problems(token, root)
            elif not PINNED.match(token):
                found.append(token)
    return found


def _workflow_scripts(name: str) -> list[str]:
    return [step.run for steps in workflow_steps(ROOT / ".github" / "workflows" / name).values() for step in steps]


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
        self.assertLessEqual({"packaging", "pathspec", "pluggy", "tomlkit", "trove-classifiers"}, names)

    def test_every_build_in_the_workflows_uses_the_build_constraints(self):
        for name in ("release.yml", "test.yml"):
            text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
            builds = re.findall(r"uv build\b[^\n]*", text)
            with self.subTest(workflow=name):
                self.assertTrue(builds)
                for build in builds:
                    self.assertIn(f"--build-constraints {BUILD_CONSTRAINTS}", build)

    def test_every_build_in_the_tests_uses_the_build_constraints(self):
        # Sem GB_TEST_WHEEL_DIST, os testes do wheel montam a própria distribuição: com as mesmas restrições do CI.
        import test_wheel_install  # pylint: disable=import-outside-toplevel  # só este teste precisa do módulo

        command = test_wheel_install.uv_build_command("uv", Path("out"), Path("src"))
        self.assertEqual("build", command[1])
        index = command.index("--build-constraints")
        self.assertEqual(ROOT / BUILD_CONSTRAINTS, Path(command[index + 1]))
        self.assertTrue((ROOT / BUILD_CONSTRAINTS).is_file())
        # O único `uv build` dos testes é o de `uv_build_command`; qualquer outro passaria sem as restrições.
        found = {
            path.name: len(re.findall(r'\buv, "build"', path.read_text(encoding="utf-8")))
            for path in sorted((ROOT / "tests").glob("*.py"))
        }
        self.assertEqual({"test_wheel_install.py": 1}, {name: count for name, count in found.items() if count})

    def test_every_tool_the_workflows_install_with_pip_is_pinned(self):
        for name in ("release.yml", "test.yml"):
            with self.subTest(workflow=name):
                self.assertEqual(
                    [], [item for script in _workflow_scripts(name) for item in _unpinned_pip_operands(script)]
                )

    def test_the_parser_finds_every_pip_install_of_the_workflows(self):
        # Sem isso, um parser que não acha nada passaria o teste acima sem conferir coisa alguma.
        found = {
            name: [args for script in _workflow_scripts(name) for args in _pip_installs(script)]
            for name in ("release.yml", "test.yml")
        }
        self.assertEqual([["uv==0.11.14"]], found["release.yml"])
        self.assertEqual(
            [
                ["$(grep -E '^coverage==' requirements-dev.txt)"],
                ["-r", "requirements-dev.txt"],
                ["uv==0.11.14"],
                ["--python", "$PY", "$RUNNER_TEMP/dist/getbrolls-*.whl"],
                ["--quiet", "$RUNNER_TEMP/dist/getbrolls-*.whl"],
            ],
            found["test.yml"],
        )

    def test_requirements_dev_pins_the_line_the_workflow_greps(self):
        text = (ROOT / "requirements-dev.txt").read_text(encoding="utf-8")
        self.assertEqual(1, len(re.findall(r"(?m)^coverage==[0-9][0-9A-Za-z.]*$", text)))
        self.assertEqual([], _unpinned_requirements(ROOT / "requirements-dev.txt"))

    def test_every_package_operand_of_a_pip_install_is_checked(self):
        cases = {
            'python -m pip install "uv==0.11.14"': [],
            "python -m pip install uv==0.11.14 other": ["other"],
            "python -m pip install --quiet a==1 b>=2 && echo done": ["b"],  # sem aspas, `>=2` é redirecionamento
            "python -m pip install uv==1 && python -m pip install other": ["other"],
            "pip install other": ["other"],
            "pip3 install other; echo ok": ["other"],
            "/usr/bin/pip install other | tee log": ["other"],
            'python -m uv pip install --python "$PY" "$RUNNER_TEMP"/dist/x.whl tool': [
                "$RUNNER_TEMP/dist/x.whl",
                "tool",
            ],
            "python -m pip install --index-url https://example.invalid/simple pkg==1.0": [],
            "python -m pip install \\\n            first==1 \\\n            second": ["second"],
            "python -m pip install $EXTRA": ["$EXTRA"],
            "echo pip install is in a message": [],
            "PIP_NO_CACHE_DIR=1 pip install other": ["other"],
            "A=1 B=2 python -m pip install other": ["other"],
            "env pip3 install other": ["other"],
            "env -i PIP_QUIET=1 /usr/bin/pip install other": ["other"],
            "env -u PIP_CACHE_DIR pip install other": ["other"],
            "env --unset PIP_CACHE_DIR -C /tmp pip3 install other": ["other"],
            "/usr/bin/env -S x --chdir /tmp pip install other": ["other"],
        }
        for text, expected in cases.items():
            with self.subTest(text=text):
                self.assertEqual(expected, _unpinned_pip_operands(text))

    def test_requirement_files_and_grepped_lines_are_read_from_the_files(self):
        with tempfile.TemporaryDirectory(prefix="gb-pins-") as folder:
            root = Path(folder)
            (root / "floating.txt").write_text("# comentário\nrequests\nidna==3.10\n", encoding="utf-8")
            (root / "pinned.txt").write_text("-r nested.txt\nidna==3.10 \\\n    --hash=sha256:abc\n", encoding="utf-8")
            (root / "nested.txt").write_text("urllib3>=2\n", encoding="utf-8")
            (root / "dev.txt").write_text("coverage==7.0\nruff\n", encoding="utf-8")
            cases = {
                "python -m pip install -r floating.txt": ["floating.txt: requests"],
                "python -m pip install -r pinned.txt": ["nested.txt: urllib3>=2"],
                "python -m pip install --requirement missing.txt": ["missing.txt: arquivo ausente"],
                "python -m pip install -rfloating.txt": ["floating.txt: requests"],
                "python -m pip install --requirement=floating.txt": ["floating.txt: requests"],
                "python -m pip install --requirement=pinned.txt -rpinned.txt": [
                    "nested.txt: urllib3>=2",
                    "nested.txt: urllib3>=2",
                ],
                "python -m pip install \"$(grep -E '^coverage==' dev.txt)\"": [],
                "python -m pip install \"$(grep -E '^ruff==' dev.txt)\"": [
                    "dev.txt: ruff não está fixado uma única vez ([])"
                ],
            }
            for text, expected in cases.items():
                with self.subTest(text=text):
                    self.assertEqual(expected, _unpinned_pip_operands(text, root))


if __name__ == "__main__":
    unittest.main()
