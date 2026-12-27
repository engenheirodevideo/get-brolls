"""The path of a person who starts from the README: each instruction matches the code that it describes."""

import re
import shlex
import subprocess
import sys
import tomllib
import unittest

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT

from getbrolls import __version__, _paths, install_report
from getbrolls.bootstrap_messages import MIN_NODE_MAJOR
from getbrolls.cli_parser import parse_args

READMES = ("README.pt-BR.md", "README.md")
MANUALS = ("docs/MANUAL.pt-BR.md", "docs/MANUAL.md")
FENCE = re.compile(r"^```[^\n]*\n(.*?)^```", re.MULTILINE | re.DOTALL)
COMMAND = re.compile(r"(?:ID=\$\()?(?:getbrolls|uv) ")
# What changes from one README to the other inside the command blocks: only the placeholders.
PLACEHOLDERS = (
    ("/caminho/meu-video", "/path/my-video"),
    ('"Seu nome"', '"Your name"'),
    ("<pasta ou URL git do plugin>", "<plugin folder or git URL>"),
    ("<sha256 da prévia>", "<sha256 from the preview>"),
    ("<expect da prévia>", "<expect from the preview>"),
)
# Flags whose value is free text, in the language of each manual. Every other value is compared.
FREE_TEXT = re.compile(
    r"(--(?:creator|declaration|declaration-text|declared-by|evidence|narration|note|phrase|preference|query|reason"
    r'|responsible|search|statement|tema|title)) "[^"]*"'
)
# Only in the manuals.
MANUAL_PLACEHOLDERS = (
    ("/caminho/Clientes", "/path/Clients"),
    ("/caminho/video-novo", "/path/new-video"),
    ("/caminho/arquivo.mp4", "/path/file.mp4"),
    ("/caminho/print.png", "/path/screenshot.png"),
    ("/caminho/decisoes.json", "/path/decisions.json"),
    ("quadro.jpg", "frame.jpg"),
    ("<ID_DO_BEAT>", "<BEAT_ID>"),
    ("<ID_DA_FILA>", "<QUEUE_ID>"),
    ("URL_PUBLICA", "PUBLIC_URL"),
    ("URL_DA_PAGINA", "PAGE_URL"),
    ("URL_DO_REEL", "REEL_URL"),
    ("$PROJETO", "$PROJECT"),
    ("/meus-plugins.git", "/my-plugins.git"),
    ("<url-git-do-marketplace>", "<marketplace-git-url>"),
    ("<nome>", "<name>"),
)
# The official installers of uv, one per system (docs.astral.sh/uv, Installation).
UV_INSTALLERS = (
    "brew install uv",
    "winget install --id=astral-sh.uv -e",
    "curl -LsSf https://astral.sh/uv/install.sh | sh",
)


def _read(relative):
    return (ROOT / relative).read_text(encoding="utf-8")


def _code_lines(text):
    """Command lines of all the fenced blocks, without comments or empty lines."""
    lines = []
    for block in FENCE.findall(text):
        if "├──" in block:  # the folder tree is a drawing, not a command
            continue
        lines += [line.strip() for line in block.splitlines() if line.strip() and not line.lstrip().startswith("#")]
    return lines


def _search_lines(relative):
    """The `getbrolls search` calls of the code blocks, as the argv that the CLI receives."""
    found = []
    for line in _code_lines(_read(relative)):
        command = line.split("$(", 1)[1].split("|", 1)[0] if "$(" in line else line
        if command.startswith("getbrolls search"):
            found.append((line, shlex.split(command)[1:]))
    return found


def _validated_python_range():
    classifiers = tomllib.loads(_read("pyproject.toml"))["project"]["classifiers"]
    minors = sorted(
        int(item.rsplit(".", 1)[1])
        for item in classifiers
        if re.fullmatch(r"Programming Language :: Python :: 3\.\d+", item)
    )
    return minors[0], minors[-1]


class ReadmeParityTests(unittest.TestCase):
    def test_both_readmes_run_the_same_commands(self):
        portuguese, english = (_code_lines(_read(name)) for name in READMES)
        for source, target in PLACEHOLDERS:
            portuguese = [line.replace(source, target) for line in portuguese]
        self.assertEqual(portuguese, english)


class ManualParityTests(unittest.TestCase):
    def test_both_manuals_run_the_same_commands(self):
        portuguese, english = (
            [FREE_TEXT.sub(r'\1 "…"', line) for line in _code_lines(_read(name)) if COMMAND.match(line)]
            for name in MANUALS
        )
        for source, target in (*PLACEHOLDERS, *MANUAL_PLACEHOLDERS):
            portuguese = [line.replace(source, target) for line in portuguese]
        self.assertGreater(len(english), 80)
        self.assertEqual(portuguese, english)


class InstallerToolTests(unittest.TestCase):
    def test_each_system_gets_uv_before_the_package_install(self):
        for name in READMES:
            readme = _read(name)
            install = readme.index("uv tool install ")
            for command in UV_INSTALLERS:
                self.assertIn(command, readme, f"{name}: {command}")
                self.assertLess(readme.index(command), install, f"{name}: {command} after uv tool install")

    def test_a_mac_without_homebrew_is_told_how_to_get_it(self):
        official = '/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"'
        for name in READMES:
            readme = _read(name)
            self.assertIn(official, readme, name)
            self.assertLess(readme.index(official), readme.index("brew install python"), name)


class PythonVersionTests(unittest.TestCase):
    def test_requires_python_matches_the_classifiers_floor_and_ceiling(self):
        """Above the last validated minor `setup` fails (no dependency wheels): the metadata closes the range."""
        low, high = _validated_python_range()
        requires = tomllib.loads(_read("pyproject.toml"))["project"]["requires-python"]
        self.assertEqual(f">=3.{low},<3.{high + 1}", requires)

    def test_docs_name_the_validated_range_and_never_an_open_ended_floor(self):
        low, high = _validated_python_range()
        for relative in (*READMES, "docs/GUIDE.md", *MANUALS):
            text = _read(relative)
            self.assertNotRegex(text, r"Python 3\.\d+\+", relative)
            self.assertRegex(text, rf"Python 3\.{low} (a|to) 3\.{high}\b", relative)

    def test_install_examples_pin_a_recommended_python_inside_the_range(self):
        """uv downloads the Python asked for: its example pins a recommended version of the range."""
        low, high = _validated_python_range()
        for relative in (*READMES, "docs/GUIDE.md", *MANUALS):
            text = _read(relative)
            pinned = re.findall(r"uv tool install[^\n`]*?--python (3\.\d+)", text)
            self.assertTrue(pinned, f"{relative}: installation example without --python")
            for version in pinned:
                minor = int(version.split(".")[1])
                self.assertIn(minor, (high - 1, high), f"{relative}: --python {version}")
                self.assertGreaterEqual(minor, low)
            self.assertNotRegex(text, r"(?:uv tool install|pipx install) git\+", relative)

    def test_pipx_examples_use_the_python3_the_prerequisites_put_on_path(self):
        """pipx does not download Python: `--python 3.13` fails without a `python3.13` on PATH (macOS uses 3.14)."""
        for relative in (*READMES, "docs/GUIDE.md", *MANUALS):
            text = _read(relative)
            commands = re.findall(r"pipx install [^\n`]*", text)
            self.assertTrue(commands, relative)
            for command in commands:
                self.assertRegex(
                    command, r"^pipx install (--force )?--python python3 getbrolls", f"{relative}: {command}"
                )
            for paragraph in re.split(r"\n\s*\n", text):
                if "`pipx install " not in paragraph:
                    continue
                self.assertRegex(paragraph, r"não baixa|does not download", f"{relative}: {paragraph[:80]}")
                self.assertRegex(paragraph, r"Windows[^.]*`--python 3\.\d+`[^.]*`py`", f"{relative}: {paragraph[:80]}")

    def test_the_linux_route_gets_a_python3_in_the_range_the_way_the_installer_finds_it(self):
        """The installer only uses the `python3` on PATH: the Linux hint puts a `python3` of the range there."""
        shell = _read("scripts/install.sh")
        self.assertIn('python3 "$ROOT/scripts/gb.py" setup', shell)
        self.assertNotRegex(shell, r"\$\{?(PYTHON|GB_PYTHON)\b")
        _low, high = _validated_python_range()
        for name in READMES:
            readme = _read(name)
            linux = readme[readme.index("sudo apt install python3") : readme.index("### 1. ")]
            pinned = re.findall(r"`uv python install (3\.\d+) --default`", linux)
            self.assertEqual(1, len(pinned), name)
            self.assertIn(int(pinned[0].split(".")[1]), (high - 1, high), name)
            self.assertIn("~/.local/bin", linux, name)


class NodeVersionTests(unittest.TestCase):
    def test_the_documented_node_floor_is_the_installers_floor(self):
        shell = _read("scripts/install.sh")
        powershell = _read("scripts/install.ps1")
        self.assertIn(f'[ "$node_major" -lt {MIN_NODE_MAJOR} ]', shell)
        self.assertIn(f"$NodeMajor -lt {MIN_NODE_MAJOR}", powershell)
        for name in READMES:
            readme = _read(name)
            self.assertIn(f"Node {MIN_NODE_MAJOR}+", readme, name)
            self.assertNotRegex(readme, rf"Node (?!{MIN_NODE_MAJOR}\+)\d+\+", name)
            self.assertIn("node --version", readme, name)
            self.assertIn("nvm install --lts", readme, name)


class TutorialSearchTests(unittest.TestCase):
    def test_tutorial_searches_ask_the_parser_for_video_only(self):
        """A preview with a range refuses an image: the tutorial search must bring only video."""
        for relative in (*READMES, *MANUALS):
            searches = [(line, argv) for line, argv in _search_lines(relative) if "Artemis launch" in line]
            self.assertTrue(searches, relative)
            for line, argv in searches:
                self.assertEqual("video", parse_args(argv).media, f"{relative}: {line}")


class PackageIsolationTests(unittest.TestCase):
    def test_the_field_the_guide_names_is_the_running_interpreter(self):
        guide = _read("docs/GUIDE.md")
        self.assertIn("install.cli.argv[0]", guide)
        self.assertNotRegex(guide, r"`python -m getbrolls` (?:also |will also )?works")
        self.assertNotIn("`python -P -m getbrolls.instagram_pairs`", guide)
        argv = install_report.install_report()["cli"]["argv"]
        self.assertEqual(sys.executable, argv[0])

    def test_the_quoted_interpreter_example_tells_powershell_to_call_it(self):
        """A line that starts with a path in quotes is just text in PowerShell: the `&` operator is missing."""
        guide = _read("docs/GUIDE.md")
        paragraph = next(block for block in guide.split("\n\n") if '`"<that path>" -P -m' in block)
        self.assertRegex(paragraph, r"PowerShell[^.`]*`&`")

    def test_wheel_uses_the_installed_playwright_and_its_own_env(self):
        guide = _read("docs/GUIDE.md")
        section = guide.split("### Browser / Instagram\n", 1)[1].split("### Configuration\n", 1)[0]
        self.assertIn("getbrolls setup --where tools", section)
        self.assertIn(".in_use.executable", section)
        self.assertIn("& $playwright --version", section)
        # Like `install.ps1`: the CLI writes UTF-8 and the JSON reaches `ConvertFrom-Json` whole.
        powershell = section.split("```powershell\n", 1)[1].split("```", 1)[0]
        self.assertIn("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8", powershell)
        self.assertIn("| Out-String | ConvertFrom-Json", powershell)

    def test_the_playwright_lookup_snippet_prints_empty_without_in_use(self):
        guide = _read("docs/GUIDE.md")
        section = guide.split("### Browser / Instagram\n", 1)[1].split("### Configuration\n", 1)[0]
        shell = section.split("```sh\n", 1)[1].split("```", 1)[0]
        code = re.search(r"python3 -c '([^']*)'", shell)
        assert code, shell
        for payload, expected in (
            ("{}", ""),
            ('{"in_use": null}', ""),
            ('{"in_use": {"executable": "/x/pw"}}', "/x/pw"),
        ):
            with self.subTest(payload=payload):
                done = subprocess.run(
                    [sys.executable, "-c", code.group(1)],
                    input=payload,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    check=False,
                )
                self.assertEqual((0, expected), (done.returncode, done.stdout.strip()), done.stderr)
        self.assertIn("In the package installed with uv or pipx, create", guide)
        self.assertNotRegex(guide, r"(?i)\bGit is (?:also )?optional\b")


class SlashCommandTests(unittest.TestCase):
    def test_every_plugin_slash_command_exists(self):
        names = {path.stem for path in (ROOT / "commands").glob("*.md")}
        names |= {path.name for path in (ROOT / "skills").iterdir() if (path / "SKILL.md").is_file()}
        for relative in (*READMES, "docs/GUIDE.md", *MANUALS):
            for name in re.findall(r"/get-brolls:([a-z][a-z-]*)", _read(relative)):
                self.assertIn(name, names, f"{relative}: /get-brolls:{name}")

    def test_the_chat_only_path_uses_the_plugin_skill_name(self):
        for name, heading in (("README.pt-BR.md", "### Só pelo chat"), ("README.md", "### Chat only")):
            readme = _read(name)
            section = readme[readme.index(heading) : readme.index("\n## ", readme.index(heading))]
            self.assertIn("`/get-brolls:get-brolls ", section, name)
            self.assertNotRegex(section, r"`/get-brolls ", name)
        for name in MANUALS:
            self.assertNotRegex(_read(name), r"`/get-brolls` \+", name)


class MarketplaceExpectTests(unittest.TestCase):
    def test_marketplace_confirmations_use_the_expect_of_the_preview(self):
        for relative in (*READMES, "docs/GUIDE.md", *MANUALS):
            text = _read(relative)
            confirms = [line for line in _code_lines(text) if "@<marketplace>" in line and "--yes" in line]
            self.assertTrue(confirms, relative)
            for line in confirms:
                self.assertRegex(line, r"--expect \"?<expect (da prévia|from the preview)>", f"{relative}: {line}")
            self.assertIn("`next`", text, relative)
            self.assertIn("`permissions_added`", text, relative)

    def test_the_update_comment_confirms_a_marketplace_plugin_with_the_expect_of_the_preview(self):
        """With a new permission, a marketplace `update` refuses the sha256 and asks for the `expect` of the preview."""
        for name in MANUALS:
            lines = _read(name).splitlines()
            (start,) = [index for index, line in enumerate(lines) if line.startswith("# update ·")]
            end = start + 1
            while lines[end].startswith("#   "):
                end += 1
            comment = " ".join(lines[start:end])
            self.assertNotRegex(comment, r"--expect <sha256>", name)
            self.assertIn("`expect`", comment, name)
            self.assertIn("`next`", comment, name)
            self.assertIn("marketplace", comment, name)


class UpgradeYtdlpTests(unittest.TestCase):
    def test_the_guide_says_doctor_accepts_the_upgraded_ytdlp(self):
        """`venv_check._upgraded_pins`: the version `setup --upgrade ytdlp` recorded does not make the venv `stale`."""
        (bullet,) = [
            line for line in _read("docs/GUIDE.md").splitlines() if line.startswith("- **`--upgrade ytdlp`:**")
        ]
        self.assertIn("`doctor` accepts the yt-dlp version that this command recorded", bullet)
        self.assertIn("`stale`", bullet)


class DocsTableTests(unittest.TestCase):
    def test_the_guide_row_names_no_section_that_is_gone(self):
        for name in READMES:
            self.assertNotRegex(_read(name), r"atualização da 2\.5|updating from 2\.5", name)


class ReinstallTests(unittest.TestCase):
    def test_reinstall_follows_the_pinned_routes(self):
        for name, heading, new_version in (
            ("docs/MANUAL.md", "\n## Reinstall\n", r"(?i)\bnew(?:er)?\s+version\b"),
            ("docs/MANUAL.pt-BR.md", "\n## Reinstalar\n", "versão nova"),
        ):
            manual = _read(name)
            section = manual[manual.index(heading) :]
            section = section[: section.index("\n---")]
            self.assertNotIn("git pull", section, name)
            self.assertNotIn("/plugin update", section, name)
            self.assertNotRegex(section, new_version, name)
            tag = f"v{__version__}"
            self.assertIn(f"git clone --branch {tag} --depth 1", section, name)
            self.assertIn(f"/plugin marketplace add engenheirodevideo/get-brolls#{tag}", section, name)
            # The manual and the hint of `setup --check`/`doctor` give the same commands.
            self.assertIn(f"`{_paths.REINSTALL_COMMAND}`", section, name)
            self.assertIn(f"`{_paths.REINSTALL_PIPX}`", section, name)


if __name__ == "__main__":
    unittest.main()
