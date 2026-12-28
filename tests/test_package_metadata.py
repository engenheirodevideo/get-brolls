"""The metadata of the package on PyPI: its own long description, absolute links, URLs and keywords.

Also what has to follow `pyproject.toml`: the tools that build the package and the Python that the installers accept,
and what `install.sh --check` says about FFmpeg.
"""

import os
import re
import subprocess
import sys
import tempfile
import tomllib
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT
from test_requirements_hashes import entries

from getbrolls import __version__

REPO = "https://github.com/engenheirodevideo/get-brolls"
GUIDE = "https://engenheirodevideo.com.br/get-brolls/?lang=en"
LONG_DESCRIPTION = "packaging/PYPI.md"
BUILD_CONSTRAINTS = "packaging/build-constraints.txt"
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
        for name in ("Homepage", "Documentation", "Source", "Issues", "Changelog", "Security"):
            self.assertIn(name, urls)
        self.assertEqual(REPO, urls["Source"])
        self.assertEqual(f"{REPO}/issues", urls["Issues"])
        self.assertEqual(f"{REPO}/security/policy", urls["Security"])
        # Only the visual guide and the npm launcher live outside the repository.
        outside = {name: url for name, url in urls.items() if not url.startswith(f"{REPO}/") and url != REPO}
        self.assertEqual({"Homepage": GUIDE, "npm": "https://www.npmjs.com/package/getbrolls"}, outside)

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


class BuildConstraintsTests(unittest.TestCase):
    """The sdist and the wheel are built with a fixed set of tools, checked by sha256."""

    def test_the_build_tools_are_pinned_to_one_version_with_hashes(self):
        # `entries` refuses a line without an exact version and a sha256. The list of packages is not repeated here:
        # with `--require-hashes`, uv refuses the build when a tool is missing from the file.
        pinned = entries(BUILD_CONSTRAINTS)
        self.assertIn("hatchling", pinned)
        self.assertEqual({""}, {marker for _version, marker, _hashes in pinned.values()})

    def test_every_build_in_the_workflows_requires_the_pinned_tools(self):
        for name in ("release.yml", "test.yml"):
            text = (ROOT / ".github" / "workflows" / name).read_text(encoding="utf-8")
            builds = re.findall(r"uv build\b[^\n]*", text)
            with self.subTest(workflow=name):
                self.assertEqual(1, len(builds), builds)
                self.assertIn(f"--build-constraints {BUILD_CONSTRAINTS} --require-hashes ", builds[0])


def _as_version(version):
    """A `-c` program that runs its first argument as if the interpreter were Python `version`."""
    return f"import sys; sys.version_info = (*{version!r}, 0, 'final', 0); exec(sys.argv[1])"


def _passes(code, version):
    """Whether `python -c code` exits with 0 on Python `version`."""
    command = [sys.executable, "-c", _as_version(version), code]
    return subprocess.run(command, capture_output=True, timeout=60, check=False).returncode == 0


class InstallerPythonRangeTests(unittest.TestCase):
    """The installers stop at the check, with exit code 4, on a Python outside `requires-python`."""

    # (version, accepted), on both sides of each end of the range.
    VERSIONS = (((3, 10), False), ((3, 11), True), ((3, 14), True), ((3, 15), False), ((4, 0), False))
    MISSING_PREREQUISITE = 4
    NEWER = "getbrolls runs on Python 3.11 to 3.14; you have"

    def test_the_versions_tried_are_the_ends_of_requires_python(self):
        self.assertEqual(">=3.11,<3.15", _project()["requires-python"])

    @unittest.skipIf(os.name == "nt", "install.sh is the POSIX installer")
    def test_install_sh_check_accepts_only_the_supported_range(self):
        for version, accepted in self.VERSIONS:
            with self.subTest(version=version), tempfile.TemporaryDirectory() as tmp:
                fake = Path(tmp) / "python3"
                fake.write_text(
                    f'#!/bin/sh\nexec "{sys.executable}" -c "{_as_version(version)}" "$2"\n', encoding="utf-8"
                )
                fake.chmod(0o755)
                done = subprocess.run(
                    ["/bin/bash", str(ROOT / "scripts" / "install.sh"), "--check"],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    env={"PATH": f"{tmp}:/usr/bin:/bin", "HOME": tmp},
                    timeout=60,
                    check=False,
                )
                # An accepted Python goes on to the other executables: 0, or 1 when this PATH lacks one.
                self.assertEqual(accepted, done.returncode != self.MISSING_PREREQUISITE, done.stdout + done.stderr)
                self.assertEqual(version >= (3, 15), f"{self.NEWER} {version[0]}.{version[1]}." in done.stderr)

    def test_install_ps1_check_accepts_only_the_supported_range(self):
        # No PowerShell here: each `python -c` of the script that ends with `sys.exit` runs on its own, and the
        # `if` after it must stop with 4 when the exit code is not 0.
        text = (ROOT / "scripts" / "install.ps1").read_text(encoding="utf-8-sig").replace("\r\n", "\n")
        guards = re.findall(
            r"& python -c '([^\n]*sys\.exit[^\n]*)' 2>\$null\n +if \(\$LASTEXITCODE -ne 0\) \{\n(.*?)\n    \}",
            text,
            re.DOTALL,
        )
        self.assertEqual(2, len(guards))
        for _code, block in guards:
            self.assertRegex(block, rf"(?m)^ +exit {self.MISSING_PREREQUISITE}$")
        self.assertIn(self.NEWER, guards[1][1])
        for version, accepted in self.VERSIONS:
            with self.subTest(version=version):
                self.assertEqual(accepted, all(_passes(code, version) for code, _block in guards))


@unittest.skipIf(os.name == "nt", "install.sh is the POSIX installer")
class InstallerFfmpegTests(unittest.TestCase):
    """`install.sh --check` reads the whole list of filters before it says that `drawtext` is missing."""

    def check(self, first_filter):
        # More output than a pipe holds after the first filter: a reader that stops at the match ends this one early.
        more = f"while [ $i -lt 5000 ]; do echo ' .. other V->V {'x' * 40}'; i=$((i+1)); done"
        ffmpeg = f"echo ' T. {first_filter} V->V'\ni=0\n{more}"
        stubs = {"python3": f'exec "{sys.executable}" "$@"', "ffmpeg": ffmpeg, "node": "echo v22.0.0"}
        with tempfile.TemporaryDirectory() as tmp:
            for tool in ("python3", "ffmpeg", "ffprobe", "curl", "node", "npm", "npx"):
                stub = Path(tmp) / tool
                stub.write_text(f"#!/bin/sh\n{stubs.get(tool, 'exit 0')}\n", encoding="utf-8")
                stub.chmod(0o755)
            done = subprocess.run(
                ["/bin/bash", str(ROOT / "scripts" / "install.sh"), "--check"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env={"PATH": f"{tmp}:/usr/bin:/bin", "HOME": tmp},
                timeout=60,
                check=False,
            )
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)
        return done.stdout

    def test_an_ffmpeg_with_drawtext_gets_no_warning(self):
        self.assertNotIn("WARNING", self.check("drawtext"))

    def test_an_ffmpeg_without_drawtext_gets_the_warning(self):
        warning = self.check("drawbox")
        self.assertIn("WARNING: this FFmpeg does not have the drawtext filter", warning)
        # Homebrew's regular `ffmpeg` is built without libfreetype: installing it again changes nothing.
        self.assertIn("brew install ffmpeg-full", warning)


class InstallDocsTests(unittest.TestCase):
    DOCS = ("README.pt-BR.md", "README.md", "docs/GUIDE.md", "docs/MANUAL.md", "docs/MANUAL.pt-BR.md")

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
        for relative in ("README.pt-BR.md", "README.md", "docs/GUIDE.md"):
            text = self.read(relative)
            self.assertRegex(text, r"/plugin marketplace add engenheirodevideo/get-brolls#v\d+\.\d+\.\d+", relative)
            self.assertRegex(text, r"git clone --branch v\d+\.\d+\.\d+ --depth 1", relative)

    def test_update_and_reinstall_use_the_index_not_a_git_url(self):
        for relative, from_git in (
            ("docs/MANUAL.md", "An installation made from Git"),
            ("docs/MANUAL.pt-BR.md", "Uma instalação feita pelo Git"),
        ):
            manual = self.read(relative)
            self.assertIn("uv tool upgrade getbrolls", manual, relative)
            self.assertIn("pipx upgrade getbrolls", manual, relative)
            self.assertIn("`uv tool install --reinstall --python 3.13 getbrolls`", manual, relative)
            self.assertIn("`pipx install --force --python python3 getbrolls`", manual, relative)
            self.assertIn(from_git, manual, relative)
        for relative in (*self.DOCS, "docs/SDK.md"):
            self.assertNotRegex(self.read(relative), r"(?:uv tool install|pipx install)[^\n]*git\+", relative)
        for relative in (*self.DOCS, "docs/SDK.md", "packaging/PYPI.md", "packaging/npm/README.md"):
            self.assertNotRegex(self.read(relative), r"(?:uv tool install|pipx install)[^\n`]*getbrolls==", relative)

    def test_every_pinned_release_reference_in_the_docs_is_the_current_version(self):
        """Plugin, clone and examples name the version in use: `bump_version.py` rewrites them; this checks them."""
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


if __name__ == "__main__":
    unittest.main()
