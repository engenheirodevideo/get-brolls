"""The `run:` blocks of `.github/workflows/release.yml`, executed with a fake `gh` and a fake `curl`.

Each scenario runs the jobs up to the published release in the order of the runner (it stops at the first step that
fails, as Actions does) with one `RUNNER_TEMP` per job, `GITHUB_ENV` passed on between steps, the artifacts and the
outputs passed on between jobs and the same
`bash --noprofile --norc -eo pipefail` as the runner. The build is replaced with synthetic files
that carry the names of the version; the other shell steps run as they are. It also runs in the bash of
the system (3.2 on macOS), where expanding an empty array under `set -u` fails.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
import unittest
from collections.abc import Callable
from pathlib import Path

from _fake_gh import asset_dir, load_state, save_state
from _paths import ROOT
from _workflow import Step, carry_artifact, job_map, job_text, workflow_steps

WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
TESTS_WORKFLOW = ROOT / ".github" / "workflows" / "test.yml"
TAG = "v2.6.3"
VERSION = "2.6.3"
BUILD_STEP = "Build sdist and wheel outside the checkout"
MAIN_STEP = "Require a tag on main"
TESTS_STEP = "Require the tests of this commit on main"
# Steps that need the network, apt, uv, the suite or the git history (ReleaseTagOnMainTests runs that one): they stay
# out of the simulation.
NOT_SIMULATED = frozenset(
    {
        MAIN_STEP,
        "Install FFmpeg (the contact-sheet tests need it)",
        "Run preflight (version, frontmatter, tracked entries, skill mirror, anchors, suite)",
        "Install FFmpeg",
        "Install uv",
        "Install runtime",
        "Wheel smoke (the built files, installed as they are)",
    }
)
UPLOAD_STEP = "Upload the files to the draft release"
VERIFY_STEP = "Verify the release assets"
# Before bash 4, `"${a[@]}"` with an empty array fails under `set -u`.
BASH_WITH_SAFE_EMPTY_ARRAYS = 4
PUBLISH_STEP = "Publish the release"
CHECK_STEP = "Check the tested files"
JOBS_OF_THE_RELEASE = ("preflight", "release", "build", "attest", "assets")


def _names(version: str) -> tuple[str, str]:
    return f"getbrolls-{version}.tar.gz", f"getbrolls-{version}-py3-none-any.whl"


def _shells() -> list[str]:
    found = []
    for candidate in (shutil.which("bash"), "/bin/bash"):
        if candidate and Path(candidate).is_file():
            real = str(Path(candidate).resolve())
            if real not in found:
                found.append(real)
    return found


def _bash_major(shell: str) -> int:
    done = subprocess.run(
        [shell, "-c", "echo ${BASH_VERSINFO[0]}"], capture_output=True, text=True, encoding="utf-8", check=True
    )
    return int(done.stdout.strip())


class Run:
    """One run of the workflow, up to the published release, against the state of the fake `gh`."""

    def __init__(self, base: Path, shell: str, tag: str = TAG, version: str = VERSION):
        self.base = base
        self.shell = shell
        self.tag = tag
        self.version = version
        self.state = base / "gh-state.json"
        self.bin = base / "bin"
        self.bin.mkdir(exist_ok=True)
        gh = self.bin / "gh"
        gh.write_text(f'#!/bin/sh\nexec "{sys.executable}" "{ROOT / "tests" / "_fake_gh.py"}" "$@"\n', encoding="utf-8")
        gh.chmod(0o755)
        curl = self.bin / "curl"
        curl.write_text(
            f'#!/bin/sh\nexec "{sys.executable}" "{ROOT / "tests" / "_fake_gh.py"}" curl "$@"\n', encoding="utf-8"
        )
        curl.chmod(0o755)
        if not shutil.which("sha256sum") and shutil.which("shasum"):
            shim = self.bin / "sha256sum"
            shim.write_text('#!/bin/sh\nexec shasum -a 256 "$@"\n', encoding="utf-8")
            shim.chmod(0o755)
        self.results: list[tuple[str, str, int, str]] = []

    def files(self, sdist: bytes = b"sdist bytes\n", wheel: bytes = b"wheel bytes\n") -> dict[str, bytes]:
        """Synthetic content of the sdist and the wheel of this version."""
        names = _names(self.version)
        return {names[0]: sdist, names[1]: wheel}

    def _step_env(self, step: Step, env: dict[str, str], runner_temp: Path) -> dict[str, str]:
        merged = dict(env)
        for key, raw in step.env.items():
            val = raw.replace("${{ secrets.GITHUB_TOKEN }}", "test-token")
            merged[key] = re.sub(r"\$\{\{\s*runner\.temp\s*\}\}", str(runner_temp), val)
        return merged

    def _job_env(self, job: str) -> dict[str, str]:
        """The `env:` of a job, which here only takes outputs of the jobs before it."""
        env = {}
        for key, expression in job_map(WORKFLOW, job, "env").items():
            found = re.fullmatch(r"\$\{\{ needs\.(\w+)\.outputs\.(\w+) \}\}", expression)
            assert found is not None, expression
            written = (self.base / f"outputs-{found.group(1)}").read_text(encoding="utf-8").splitlines()
            env[key] = dict(line.split("=", 1) for line in written)[found.group(2)]
        return env

    def _job(self, job: str, built: dict[str, bytes]) -> bool:
        runner_temp = Path(tempfile.mkdtemp(prefix=f"runner-{job}-", dir=self.base))
        github_env = runner_temp / "github_env"
        github_env.touch()
        env = {
            "PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}",
            "HOME": str(self.base),
            "LC_ALL": "C",
            "FAKE_GH_STATE": str(self.state),
            "GITHUB_REF_NAME": self.tag,
            "GITHUB_SHA": "a" * 40,
            "GITHUB_OUTPUT": str(runner_temp / "github_output"),
            "GITHUB_SERVER_URL": "https://github.example",
            "GITHUB_REPOSITORY": "example/getbrolls",
            "GITHUB_ENV": str(github_env),
            "RUNNER_TEMP": str(runner_temp),
            **self._job_env(job),
        }
        (runner_temp / "github_output").touch()
        for step in workflow_steps(WORKFLOW)[job]:
            if "-artifact@" in step.uses:
                carry_artifact(step, runner_temp, self.base / "artifacts")
            if step.uses or step.name in NOT_SIMULATED:
                continue
            if step.name == BUILD_STEP:
                (runner_temp / "dist").mkdir()
                (runner_temp / "dist" / ".gitignore").write_text("*\n", encoding="utf-8")  # what `uv build` leaves
                for name, data in built.items():
                    (runner_temp / "dist" / name).write_bytes(data)
                continue
            script = runner_temp / "step.sh"
            script.write_text(step.run, encoding="utf-8")
            done = subprocess.run(
                [self.shell, "--noprofile", "--norc", "-eo", "pipefail", str(script)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                cwd=self.base,
                env=self._step_env(step, env, runner_temp),
                timeout=60,
                check=False,
            )
            self.results.append((job, step.name, done.returncode, done.stdout + done.stderr))
            for line in github_env.read_text(encoding="utf-8").splitlines():
                key, _, val = line.partition("=")
                env[key] = val
            if done.returncode != 0:
                return False
        shutil.copyfile(runner_temp / "github_output", self.base / f"outputs-{job}")
        return True

    def workflow(
        self, built: dict[str, bytes] | None = None, after_build: Callable[[Path], object] | None = None
    ) -> bool:
        """The jobs in order; each one only runs if the previous one passed. `after_build` gets the built artifact."""
        self.results = []
        built = built if built is not None else self.files()
        for job in JOBS_OF_THE_RELEASE:
            if not self._job(job, built):
                return False
            if job == "build" and after_build is not None:
                after_build(self.base / "artifacts" / "release-dist")
        return True

    # -- state of the fake gh ----------------------------------------------------------

    def gh_state(self) -> dict:
        """Current state of the fake `gh`."""
        return load_state(self.state)

    def seed(self, *, draft: bool, assets: dict[str, bytes], fail_upload: str | None = None) -> None:
        """Start with a release of this tag that already exists."""
        state = load_state(self.state)
        release = {"id": 1, "tag": self.tag, "draft": draft, "prerelease": False, "assets": list(assets)}
        state["releases"] = [release]
        state["fail_upload"] = fail_upload
        target = asset_dir(self.state, release)
        target.mkdir(parents=True, exist_ok=True)
        for name, data in assets.items():
            (target / name).write_bytes(data)
        save_state(self.state, state)

    def set_fail_upload(self, name: str | None) -> None:
        """Make the upload of this file fail (or go back to normal with None)."""
        state = load_state(self.state)
        state["fail_upload"] = name
        save_state(self.state, state)

    def assets(self, release: dict) -> dict[str, bytes]:
        """Bytes of each file attached to the release."""
        return {name: (asset_dir(self.state, release) / name).read_bytes() for name in release["assets"]}

    def calls(self, action: str) -> list[dict]:
        """The `gh release <action>` calls received so far."""
        return [call for call in self.gh_state()["calls"] if call["action"] == action]

    def failed_step(self) -> str | None:
        """Name of the step that failed in the last run."""
        failed = [name for _job, name, code, _output in self.results if code != 0]
        return failed[0] if failed else None

    def output(self, name: str) -> str:
        """Output of the step `name` in the last run."""
        return next(output for _job, step, _code, output in self.results if step == name)


class ReleaseWorkflowContractTests(unittest.TestCase):
    def test_release_workflow_uses_gh_cli_and_the_pinned_checkout(self):
        release = WORKFLOW.read_text(encoding="utf-8")
        tests = (ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8")
        pinned = re.search(r"actions/checkout@[0-9a-f]{40}", tests)
        self.assertIsNotNone(pinned, "test.yml without actions/checkout pinned by a 40-digit SHA")
        assert pinned is not None
        checkout = pinned.group(0)
        self.assertIn(checkout, release)
        for marker in (
            "tags:",
            "contents: write",
            "ubuntu-latest",
            "GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}",
            "gh release view",
            "--verify-tag",
            # Fixed body of the release: the version and the README of the tag itself, with no notes taken from a file.
            '--notes "',
            "/blob/$TAG/README.md",
            # The check of the release is the preflight, called against the
            # tree already checked out (on a tag push, the commit of the tag itself):
            # version coherence, docs and the offline suite are inside it
            # (tests/test_repository.py checks the script itself).
            "bash scripts/preflight.sh",
            '--version "$VERSION"',
            "--prerelease",
        ):
            self.assertIn(marker, release, marker)
        # A manual trigger would validate a commit other than the published tag;
        # only a tag push can start the release.
        self.assertNotIn("workflow_dispatch", release)
        # The comment with the version follows the Action; the contract is only the 40-digit SHA.
        # An Action that test.yml also uses repeats the same SHA from there.
        used = [line.split("uses:", 1)[1].strip() for line in release.splitlines() if "uses:" in line]
        for entry in used:
            action = re.sub(r"\s*#.*$", "", entry)
            self.assertRegex(action, r"@[0-9a-f]{40}$", f"{action} without a 40-digit SHA")
            name = action.split("@", 1)[0]
            if f"{name}@" in tests:
                self.assertIn(action, tests, f"{action} pinned by a SHA other than the one in test.yml")
        self.assertIn("actions/attest-build-provenance", release)
        self.assertIn("id-token: write", release)
        self.assertNotIn("--notes-file", release)

    def test_release_workflow_pins_python_and_scopes_the_token(self):
        release = WORKFLOW.read_text(encoding="utf-8")
        preflight = job_text(WORKFLOW, "preflight")
        # The suite of the preflight runs on the Python pinned by setup-python, not on the system Python of the runner.
        setup = preflight.find("actions/setup-python@")
        self.assertNotEqual(-1, setup, "job preflight without actions/setup-python")
        self.assertLess(setup, preflight.index("bash scripts/preflight.sh"))
        self.assertIn("python-version: '3.13'", preflight[setup:])
        # The token exists only in the `env` of the steps that call `gh` (indentation of a step, not of a job).
        lines = release.splitlines()
        token_lines = [index for index, line in enumerate(lines) if "GH_TOKEN:" in line]
        self.assertTrue(token_lines)
        for index in token_lines:
            self.assertTrue(lines[index].startswith(" " * 10), f"GH_TOKEN outside the env of a step: {lines[index]!r}")
            step = "\n".join(lines[index : index + 30]).split("\n      - ", 1)[0]
            self.assertRegex(step, r"gh (?:api|release)|read_release", f"GH_TOKEN with no gh call at line {index + 1}")
        # The jobs that use a release have no checkout, from which `gh` would take the repository.
        for command in re.findall(r"gh release \w+ (?:.*\\\n)*.*", release):
            self.assertIn('--repo "$GITHUB_REPOSITORY"', command)
        # No checkout leaves a credential written in .git: no later step uses authenticated git.
        checkouts = release.count("actions/checkout@")
        self.assertEqual(checkouts, release.count("persist-credentials: false"))
        # And every step that calls `gh` has the token in its own `env`.
        for step in release.split("\n      - ")[1:]:
            calls_gh = bool(re.search(r"gh (?:api|release)|read_release|curl --disable", step))
            self.assertEqual(calls_gh, "GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}" in step, step[:80])

    def test_release_workflow_publishes_only_a_verified_draft(self):
        """The release starts as a draft and only goes public in the last step, after the files match."""
        # The `pypi` job comes later and only reads the release that is already public (tests/test_pypi_publish.py).
        release = WORKFLOW.read_text(encoding="utf-8").split("\n  pypi:\n", 1)[0]
        steps = release.split("\n      - ")[1:]
        names = [re.match(r"(?:name: (.+)|uses: )", step) for step in steps]
        self.assertEqual("Publish the release", names[-1] and names[-1].group(1))
        for command in (
            "gh release create",
            "https://uploads.github.com/",
            "gh release download",
            "gh api --method PATCH",
        ):
            self.assertEqual(1, release.count(command), command)
        create = release.index("gh release create")
        upload = release.index("https://uploads.github.com/")
        verify = release.index("gh release download")
        publish = release.index("gh api --method PATCH")
        self.assertLess(create, upload)
        self.assertLess(upload, verify)
        self.assertLess(verify, publish)
        self.assertIn("--draft", release[create : release.index("--verify-tag", create)])
        self.assertIn("release_id: ${{ steps.draft.outputs.release_id }}", release)
        self.assertIn("RELEASE_ID: ${{ needs.release.outputs.release_id }}", release)
        self.assertIn("--json databaseId --jq .databaseId", release)
        self.assertIn("git/ref/tags/$TAG", release)
        self.assertIn('if [ "$ref" != "$GITHUB_SHA" ]', release)
        (upload_step,) = (step for step in steps if "https://uploads.github.com/" in step)
        self.assertIn('if [ "$RELEASE_STATE" = draft ]', upload_step)
        self.assertIn("releases/$RELEASE_ID/assets?name=$name", upload_step)
        self.assertIn("read_release", upload_step)
        self.assertNotIn("--clobber", release)
        self.assertNotIn("DELETE", release)
        (verify_step,) = (step for step in steps if "gh release download" in step)
        (publish_step,) = (step for step in steps if "gh api --method PATCH" in step)
        self.assertIn('sha256sum -c "$RUNNER_TEMP/dist.sha256"', verify_step)
        self.assertIn("ASSETS_VERIFIED=", verify_step)
        self.assertIn('releases/$RELEASE_ID" -F draft=false', publish_step)
        for guard in ('"${ASSETS_VERIFIED:-}"', "read_release", "cmp ", 'if [ "$RELEASE_STATE" = draft ]'):
            self.assertLess(publish_step.index(guard), publish_step.index("gh api --method PATCH"))
        # Empty array under `set -u` in bash 3.2: only the guarded expansion.
        self.assertIn('${PRERELEASE[@]+"${PRERELEASE[@]}"}', release)
        self.assertIsNone(re.search(r'(?<!\+)"\$\{PRERELEASE\[@\]\}"(?!\})', release))

    def test_both_workflows_install_the_same_uv_without_a_known_advisory(self):
        # The advisories of uv up to GHSA-hq85-5cpj-mr62 and GHSA-vjvj-3m3f-fgmm are all fixed in 0.13.11.
        texts = [WORKFLOW.read_text(encoding="utf-8"), TESTS_WORKFLOW.read_text(encoding="utf-8")]
        pins = [re.findall(r'pip install "uv==(\d+)\.(\d+)\.(\d+)"', text) for text in texts]
        self.assertEqual([2, 2], [len(found) for found in pins])
        self.assertEqual(1, len({*pins[0], *pins[1]}))
        self.assertGreaterEqual(tuple(int(part) for part in pins[0][0]), (0, 13, 11))

    def test_release_workflow_smoke_tests_the_files_it_publishes(self):
        """The smoke test installs the files of the build; the same set is attested, uploaded and checked."""
        build, attest, assets = (job_text(WORKFLOW, job) for job in ("build", "attest", "assets"))
        (smoke,) = (step for step in build.split("\n      - ")[1:] if "test_wheel_install.py" in step)
        self.assertIn("GB_TEST_WHEEL_DIST: ${{ runner.temp }}/dist", smoke)
        self.assertIn("GB_REQUIRE_WHEEL_TESTS: '1'", smoke)
        self.assertEqual(1, WORKFLOW.read_text(encoding="utf-8").count("uv build"))
        self.assertIn('--require-hashes -o "$RUNNER_TEMP/dist" .', build)
        # No other installation of the wheel outside the smoke test itself.
        self.assertNotIn("uv pip install", build)
        self.assertNotIn("GB_TEST_WHEEL_PYTHON", build)
        # The outputs come from the step before the tests: what runs later cannot change them.
        for name in ("sdist_sha256", "wheel_sha256"):
            self.assertEqual(f"${{{{ steps.built.outputs.{name} }}}}", job_map(WORKFLOW, "build", "outputs")[name])
        order = [
            build.index("id: built"),
            build.index("test_wheel_install.py"),
            build.index('sha256sum -c "$RUNNER_TEMP/dist.sha256"'),
            build.index("actions/upload-artifact@"),
        ]
        self.assertEqual(sorted(order), order)
        # It attests only the two checked files, by the recorded sha256.
        self.assertIn("subject-checksums: ${{ runner.temp }}/dist.sha256", attest)
        self.assertNotIn("subject-path", attest)
        self.assertIn("needs: [release, build, attest]", assets)
        self.assertIn('for name in "$SDIST_NAME" "$WHEEL_NAME"', assets)
        self.assertIn('--data-binary "@$RUNNER_TEMP/dist/$name"', assets)

    def test_no_job_runs_the_project_and_can_also_sign_or_publish(self):
        """A test, or a tool that a job installs, must not reach the release or the identity that signs and publishes."""
        runs_code = re.compile(
            r"unittest|--test\b|pip install|apt-get|npm (?:ci|install|pack)|uv build|npx |bash scripts/|scripts/\w+\.py"
        )
        writes = {}
        for job, steps in workflow_steps(WORKFLOW).items():
            permissions = job_map(WORKFLOW, job, "permissions")
            writes[job] = {name for name, access in permissions.items() if access != "read"}
            # `permissions: {}` is on the line of the key; no job goes without its own list.
            self.assertTrue(permissions or "    permissions: {}\n" in job_text(WORKFLOW, job), job)
            if writes[job]:
                self.assertFalse([step.uses for step in steps if step.uses.startswith("actions/checkout@")], job)
                self.assertFalse([step.name for step in steps if runs_code.search(step.run)], job)
                # The draft has no file yet.
                if job != "release":
                    self.assertTrue([step.name for step in steps if "sha256sum -c" in step.run], job)
        signing = {"id-token", "attestations"}
        self.assertEqual({"attest", "pypi", "npm"}, {job for job, names in writes.items() if names & signing})
        self.assertEqual({"release", "assets"}, {job for job, names in writes.items() if names - signing})
        for job in ("preflight", "build", "launcher", "smoke"):
            self.assertTrue([step for step in workflow_steps(WORKFLOW)[job] if runs_code.search(step.run)], job)
        self.assertEqual({"contents": "read", "actions": "read"}, job_map(WORKFLOW, "preflight", "permissions"))
        self.assertEqual({"contents": "read"}, job_map(WORKFLOW, "build", "permissions"))
        self.assertEqual({"contents": "read"}, job_map(WORKFLOW, "launcher", "permissions"))
        for job in ("release", "assets"):
            self.assertEqual({"contents": "write"}, job_map(WORKFLOW, job, "permissions"))

    def test_the_files_are_checked_the_same_way_before_the_signature_and_before_the_release(self):
        steps = workflow_steps(WORKFLOW)
        checks = [step.run for job in ("attest", "assets") for step in steps[job] if step.name == CHECK_STEP]
        self.assertEqual(2, len(checks))
        self.assertEqual(checks[0], checks[1])
        self.assertEqual(
            ["actions/download-artifact", "", "actions/attest-build-provenance"],
            [step.uses.split("@", 1)[0] for step in steps["attest"]],
        )


class CheckWorkflowsTests(unittest.TestCase):
    """What the test and CodeQL workflows, and the local check scripts, run."""

    def test_the_test_matrix_runs_once_per_change(self):
        triggers = TESTS_WORKFLOW.read_text(encoding="utf-8").split("jobs:\n", 1)[0]
        # A branch with an open pull request runs only through it, a release branch too; main and the tags run on push.
        self.assertIn("\n  push:\n    branches:\n      - main\n    tags:\n      - 'v*'\n", triggers)
        self.assertIn("\n  pull_request:\n", triggers)
        # A new commit replaces the earlier run of the same pull request. A run on main or on a tag has a group of its
        # own (GitHub also drops a pending run of the same group), so none is cancelled.
        group = "${{ github.workflow }}-${{ github.event_name == 'pull_request' && github.ref || github.run_id }}"
        self.assertIn(f"\nconcurrency:\n  group: {group}\n  cancel-in-progress: true\n", triggers)

    def test_code_scanning_covers_python_javascript_and_the_workflows(self):
        workflow = (ROOT / ".github/workflows/codeql.yml").read_text(encoding="utf-8")
        self.assertIn("\n        language: [actions, javascript-typescript, python]\n", workflow)
        _checkout, init, analyze = workflow_steps(ROOT / ".github/workflows/codeql.yml")["analyze"]
        self.assertEqual("${{ matrix.language }}", init.with_["languages"])
        self.assertEqual("/language:${{ matrix.language }}", analyze.with_["category"])

    def test_the_local_scripts_check_the_types_for_the_systems_of_the_quality_job(self):
        # The quality job runs `pyright` on Linux and `--pythonplatform Windows`; a local run names both, because
        # without the option pyright checks only the system it runs on.
        quality = TESTS_WORKFLOW.read_text(encoding="utf-8").split("\n  quality:\n", 1)[1].split("\n  package:\n", 1)[0]
        self.assertIn("    runs-on: ubuntu-latest\n", quality)
        self.assertEqual(["", " --pythonplatform Windows"], re.findall(r"(?m)^      - run: pyright(.*)$", quality))
        shell = (ROOT / "scripts/check.sh").read_text(encoding="utf-8")
        self.assertEqual(["Linux", "Windows"], re.findall(r"(?m)^pyright --pythonplatform (\w+)$", shell))
        powershell = (ROOT / "scripts/check.ps1").read_text(encoding="utf-8")
        self.assertEqual(["Linux", "Windows"], re.findall(r"'pyright' @\('--pythonplatform', '(\w+)'\)", powershell))


@unittest.skipIf(os.name == "nt", "the run: blocks of the release run in the bash of the Linux runner")
class ReleaseWorkflowSimulationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gb-release-sim-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def each_shell(self):
        shells = _shells()
        self.assertTrue(shells, "no bash to execute the steps")
        for index, shell in enumerate(shells):
            with self.subTest(shell=shell):
                base = self.tmp / f"shell-{index}"
                base.mkdir()
                yield Run(base, shell)

    def assert_no_upload_to_a_published_release(self, run: Run):
        for call in run.calls("upload"):
            self.assertTrue(call["draft_before"], call)

    def test_every_gh_step_is_simulated(self):
        steps = workflow_steps(WORKFLOW)
        for job, job_steps in steps.items():
            for step in job_steps:
                if re.search(r"(^|\s)gh\s", step.run):
                    self.assertNotIn(step.name, NOT_SIMULATED, f"{job}: {step.name}")
                    self.assertNotEqual(BUILD_STEP, step.name)
        names = [step.name for job in JOBS_OF_THE_RELEASE for step in steps[job]]
        for name in (*NOT_SIMULATED, BUILD_STEP, UPLOAD_STEP, VERIFY_STEP, PUBLISH_STEP):
            self.assertIn(name, names)

    def test_nothing_is_drafted_before_the_tests_of_the_commit_pass_on_main(self):
        """The release tests on Linux only, and a file on PyPI or npm cannot be replaced."""
        order = [step.name for step in workflow_steps(WORKFLOW)["preflight"] if step.name]
        self.assertEqual([MAIN_STEP, TESTS_STEP], order[:2])
        for run in self.each_shell():
            state = run.gh_state()
            state["tests_passed"] = 0
            save_state(run.state, state)
            self.assertFalse(run.workflow())
            self.assertEqual(TESTS_STEP, run.failed_step())
            self.assertIn("re-run this workflow; keep the tag", run.output(TESTS_STEP))
            self.assertEqual([], run.gh_state()["releases"])

    def test_every_job_has_a_time_limit(self):
        """Without one, a stuck job holds the runner, and the release, for 6 hours."""
        for path in sorted((ROOT / ".github" / "workflows").glob("*.yml")):
            jobs = path.read_text(encoding="utf-8").split("\njobs:\n", 1)[1]
            names = re.findall(r"(?m)^  ([a-z]+):$", jobs)
            self.assertTrue(names, path.name)
            for name, body in zip(names, re.split(r"(?m)^  [a-z]+:$", jobs)[1:], strict=True):
                self.assertRegex(body, r"(?m)^    timeout-minutes: \d+$", f"{path.name}: {name}")

    def test_the_published_version_is_installed_on_the_three_systems(self):
        smoke = WORKFLOW.read_text(encoding="utf-8").split("\n  smoke:\n", 1)[1]
        self.assertIn("needs: [release, npm]", smoke)
        self.assertIn("permissions: {}", smoke)
        self.assertIn("os: [ubuntu-latest, macos-latest, windows-latest]", smoke)
        self.assertIn('npx --yes "getbrolls@$VERSION" --version', smoke)

    @unittest.skipIf(os.name == "nt", "shell stub of npx on the PATH")
    def test_only_the_published_version_passes_the_smoke_test(self):
        smoke = WORKFLOW.read_text(encoding="utf-8").split("\n  smoke:\n", 1)[1]
        script = textwrap.dedent(smoke.split("        run: |\n", 1)[1])
        with tempfile.TemporaryDirectory() as tmp:
            for printed, code in (("2.6.6", 0), ("2.6.60", 1), ("12.6.6", 1), ("2.6.5", 1)):
                npx = Path(tmp) / "npx"
                npx.write_text(
                    f"#!/bin/sh\necho 'getbrolls {printed} (Python 3.13.2; data: wheel)'\n", encoding="utf-8"
                )
                npx.chmod(0o755)
                env = {
                    "PATH": f"{tmp}{os.pathsep}{os.environ['PATH']}",
                    "GITHUB_REF_NAME": "v2.6.6",
                    "SMOKE_POLL_SECONDS": "0",
                }
                done = subprocess.run(["bash", "-c", script], env=env, capture_output=True, check=False)
                self.assertEqual(code, done.returncode, printed)

    def test_fresh_tag_ends_published_with_the_tested_files(self):
        for run in self.each_shell():
            self.assertTrue(run.workflow(), run.results)
            releases = run.gh_state()["releases"]
            self.assertEqual(1, len(releases))
            self.assertFalse(releases[0]["draft"])
            self.assertFalse(releases[0]["prerelease"])
            self.assertEqual(run.files(), run.assets(releases[0]))
            self.assertEqual(f"GET B-ROLLS {VERSION}", releases[0]["title"])
            self.assertIn(f"https://github.example/example/getbrolls/blob/{TAG}/README.md", releases[0]["notes"])
            # The runtime folder follows the dependency versions: an update is complete only after setup.
            self.assertIn("After you install or update, run `getbrolls setup`.", releases[0]["notes"])
            (create,) = run.calls("create")
            self.assertIn("--draft", create["argv"])
            self.assertIn("--verify-tag", create["argv"])
            self.assertNotIn("--prerelease", create["argv"])
            self.assertEqual(1, len(run.calls("edit")))
            self.assert_no_upload_to_a_published_release(run)

    def test_a_prerelease_version_cannot_pass_the_real_version_gate(self):
        """The real preflight and `bump_version` refuse a version with a suffix: a prerelease is not published."""
        tag_version = "2.7.0-rc.1"
        bump = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "bump_version.py"), tag_version, "--check"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(2, bump.returncode, bump.stdout + bump.stderr)
        self.assertIn("the version is not valid", bump.stderr)
        shell = shutil.which("bash")
        if not shell:
            self.skipTest("no bash in the PATH")
        preflight = subprocess.run(
            [shell, str(ROOT / "scripts" / "preflight.sh"), "--version", tag_version],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={
                "PATH": f"{Path(sys.executable).parent}{os.pathsep}{os.environ.get('PATH', '')}",
                "HOME": str(self.tmp),
            },
            timeout=300,
            check=False,
        )
        self.assertEqual(1, preflight.returncode, preflight.stdout[-1500:] + preflight.stderr[-1500:])
        self.assertIn("PREFLIGHT FAILED: version coherence", preflight.stderr)

    def test_prerelease_tag_is_created_as_a_draft_prerelease(self):
        # Defense in depth: if the preflight let a version with a suffix through, the release would come out marked
        # as a prerelease (and the pypi job does not run: see `stable` in test_pypi_publish).
        for index, shell in enumerate(_shells()):
            with self.subTest(shell=shell):
                base = self.tmp / f"pre-{index}"
                base.mkdir()
                run = Run(base, shell, tag="v2.7.0-rc.1", version="2.7.0-rc.1")
                self.assertTrue(run.workflow(), run.results)
                (create,) = run.calls("create")
                self.assertIn("--prerelease", create["argv"])
                self.assertIn("--draft", create["argv"])
                release = run.gh_state()["releases"][0]
                self.assertTrue(release["prerelease"])
                self.assertFalse(release["draft"])

    def test_failed_second_upload_leaves_a_draft_and_fails_the_job(self):
        for run in self.each_shell():
            sdist, wheel = _names(VERSION)
            run.set_fail_upload(wheel)
            self.assertFalse(run.workflow())
            self.assertEqual(UPLOAD_STEP, run.failed_step())
            (release,) = run.gh_state()["releases"]
            self.assertTrue(release["draft"], "the release went public without the files")
            self.assertEqual([sdist], release["assets"])
            self.assertEqual([], run.calls("edit"))
            self.assertEqual([], run.calls("download"))

    def test_rerun_after_a_failed_upload_publishes_without_a_second_release(self):
        for run in self.each_shell():
            run.set_fail_upload(_names(VERSION)[1])
            self.assertFalse(run.workflow())
            run.set_fail_upload(None)
            self.assertTrue(run.workflow(), run.results)
            self.assertIn("it was reused", run.output("Create or reuse the draft release"))
            (release,) = run.gh_state()["releases"]
            self.assertFalse(release["draft"])
            self.assertEqual(run.files(), run.assets(release))
            self.assertEqual(1, len(run.calls("create")))
            self.assertEqual(1, len(run.calls("edit")))
            # The intact sdist stays in the draft and only the wheel is uploaded again.
            sent = [call["argv"][-1].split("?name=")[1] for call in run.calls("upload")]
            sdist, wheel = _names(VERSION)
            self.assertEqual([sdist, wheel, wheel], sent)
            self.assert_no_upload_to_a_published_release(run)

    def test_published_release_with_the_same_files_is_left_untouched(self):
        for run in self.each_shell():
            run.seed(draft=False, assets=run.files())
            before = json.dumps(run.gh_state()["releases"])
            self.assertTrue(run.workflow(), run.results)
            self.assertEqual(before, json.dumps(run.gh_state()["releases"]))
            self.assertEqual(run.files(), run.assets(run.gh_state()["releases"][0]))
            for action in ("create", "upload", "edit"):
                self.assertEqual([], run.calls(action), action)
            self.assertIn("was already published", run.output(PUBLISH_STEP))

    def test_published_release_missing_a_file_fails_without_changes(self):
        for run in self.each_shell():
            sdist, _wheel = _names(VERSION)
            run.seed(draft=False, assets={sdist: run.files()[sdist]})
            self.assertFalse(run.workflow())
            self.assertEqual(VERIFY_STEP, run.failed_step())
            self.assertEqual([], run.calls("upload"))
            self.assertEqual([], run.calls("edit"))

    def test_published_release_with_other_files_fails_without_changes(self):
        for run in self.each_shell():
            other = run.files(wheel=b"another wheel\n")
            run.seed(draft=False, assets=other)
            self.assertFalse(run.workflow())
            self.assertEqual(VERIFY_STEP, run.failed_step())
            output = run.output(VERIFY_STEP)
            self.assertIn("are not the tested and attested ones", output)
            self.assertIn("nothing was changed", output)
            self.assertNotIn("delete", output)
            (release,) = run.gh_state()["releases"]
            self.assertFalse(release["draft"])
            self.assertEqual(other, run.assets(release))
            for action in ("create", "upload", "edit"):
                self.assertEqual([], run.calls(action), action)

    def test_draft_with_an_extra_file_is_not_published(self):
        for run in self.each_shell():
            run.seed(draft=True, assets={"notes.txt": b"x\n"})
            self.assertFalse(run.workflow())
            self.assertEqual(VERIFY_STEP, run.failed_step())
            # The error says what to do: take the extra file out of the draft and run again.
            output = run.output(VERIFY_STEP)
            self.assertIn("remove only the attached files that are extra or do not match", output)
            self.assertIn("run this workflow again", output)
            self.assertTrue(run.gh_state()["releases"][0]["draft"])
            self.assertEqual([], run.calls("edit"))

    def test_extra_asset_named_after_the_sdist_does_not_count_as_the_sdist(self):
        for run in self.each_shell():
            sdist, wheel = _names(VERSION)
            run.seed(draft=True, assets={f"{sdist}.bak": b"x\n"})
            self.assertFalse(run.workflow())
            self.assertEqual(VERIFY_STEP, run.failed_step())
            # The whole name is compared: the extra attached file does not replace the upload of the sdist.
            sent = sorted(call["argv"][-1].split("?name=")[1] for call in run.calls("upload"))
            self.assertEqual(sorted([sdist, wheel]), sent)
            (release,) = run.gh_state()["releases"]
            self.assertTrue(release["draft"])
            self.assertEqual([], run.calls("edit"))

    def test_refuses_wrong_tag_before_creating_a_draft(self):
        for run in self.each_shell():
            save_state(run.state, {**run.gh_state(), "sha": "b" * 40})
            self.assertFalse(run.workflow())
            self.assertEqual([], run.calls("create"))

    def test_publish_rechecks_tag_release_draft_and_digests_after_download(self):
        for change in ("tag", "release", "published", "asset"):
            with self.subTest(change=change):
                base = self.tmp / change
                base.mkdir()
                run = Run(base, _shells()[0])
                save_state(run.state, {**run.gh_state(), "after_download": change})
                self.assertFalse(run.workflow())
                self.assertEqual(PUBLISH_STEP, run.failed_step(), run.results)
                self.assertEqual([], run.calls("edit"))

    def test_manual_publication_after_first_upload_stops_the_second(self):
        for run in self.each_shell():
            save_state(run.state, {**run.gh_state(), "publish_after_upload": True})
            self.assertFalse(run.workflow())
            self.assertEqual(UPLOAD_STEP, run.failed_step())
            self.assertEqual(1, len(run.calls("upload")))
            self.assert_no_upload_to_a_published_release(run)
            self.assertEqual([], run.calls("edit"))

    def test_existing_draft_with_different_bytes_is_never_overwritten(self):
        for run in self.each_shell():
            original = run.files(wheel=b"different")
            run.seed(draft=True, assets=original)
            self.assertFalse(run.workflow())
            self.assertEqual(VERIFY_STEP, run.failed_step())
            self.assertEqual(original, run.assets(run.gh_state()["releases"][0]))
            self.assertEqual([], run.calls("upload"))
            self.assertEqual([], run.calls("edit"))

    def test_build_with_unexpected_files_stops_before_any_upload(self):
        for run in self.each_shell():
            built = {**run.files(), "getbrolls-0.0.1-py3-none-any.whl": b"old\n"}
            self.assertFalse(run.workflow(built))
            self.assertEqual("Check the built files and record their SHA-256", run.failed_step())
            self.assertEqual([], run.calls("upload"))
            self.assertTrue(run.gh_state()["releases"][0]["draft"])

    def test_files_that_are_not_the_tested_ones_are_neither_signed_nor_attached(self):
        sdist, wheel = _names(VERSION)
        changes = {
            "another content": lambda dist: (dist / wheel).write_bytes(b"other\n"),
            "a missing file": lambda dist: (dist / sdist).unlink(),
            "an extra file": lambda dist: (dist / "notes.txt").write_bytes(b"x\n"),
        }
        for index, (change, apply) in enumerate(changes.items()):
            with self.subTest(change=change):
                base = self.tmp / f"changed-{index}"
                base.mkdir()
                run = Run(base, _shells()[0])
                self.assertFalse(run.workflow(after_build=apply))
                self.assertEqual(("attest", CHECK_STEP), run.results[-1][:2])
                self.assertEqual([], run.calls("upload"))
                self.assertTrue(run.gh_state()["releases"][0]["draft"])

    def test_publish_refuses_without_the_verification(self):
        steps = {step.name: step for step in workflow_steps(WORKFLOW)["assets"]}
        for run in self.each_shell():
            run.seed(draft=True, assets=run.files())
            runner_temp = run.base / "runner"
            runner_temp.mkdir()
            sums = runner_temp / "dist.sha256"
            sums.write_text("0" * 64 + "  x\n", encoding="utf-8")
            script = runner_temp / "publish.sh"
            script.write_text(steps[PUBLISH_STEP].run, encoding="utf-8")
            env = {
                "PATH": f"{run.bin}{os.pathsep}{os.environ.get('PATH', '')}",
                "FAKE_GH_STATE": str(run.state),
                "RUNNER_TEMP": str(runner_temp),
                "GITHUB_ENV": str(runner_temp / "github_env"),
                "TAG": TAG,
                "GH_TOKEN": "test-token",
            }
            done = subprocess.run(
                [run.shell, "--noprofile", "--norc", "-eo", "pipefail", str(script)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env=env,
                timeout=60,
                check=False,
            )
            self.assertNotEqual(0, done.returncode)
            self.assertIn("were not checked", done.stderr)
            self.assertEqual([], run.calls("edit"))
            self.assertTrue(run.gh_state()["releases"][0]["draft"])

    def test_create_step_runs_on_bash_3_without_prerelease(self):
        old = [shell for shell in _shells() if _bash_major(shell) < BASH_WITH_SAFE_EMPTY_ARRAYS]
        if not old:
            self.skipTest("no bash 3.x on this machine (/bin/bash on macOS is 3.2)")
        run = Run(self.tmp, old[0])
        self.assertTrue(run.workflow(), run.results)
        self.assertNotIn("unbound variable", "".join(output for *_rest, output in run.results))
        self.assertEqual(1, len(run.calls("create")))


def _git(folder: Path, *args: str) -> str:
    identity = ("-c", "user.name=reviewer", "-c", "user.email=reviewer@example.invalid", "-c", "commit.gpgsign=false")
    done = subprocess.run(
        ["git", *identity, *args], cwd=folder, capture_output=True, text=True, encoding="utf-8", check=True, timeout=60
    )
    return done.stdout.strip()


@unittest.skipUnless(shutil.which("git"), "no git in the PATH")
@unittest.skipIf(os.name == "nt", "the run: blocks of the release run in the bash of the Linux runner")
class ReleaseTagOnMainTests(unittest.TestCase):
    """The step that requires the commit of the tag to be on main, run in a clone of a local remote."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gb-release-main-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        work = self.tmp / "work"
        work.mkdir()
        _git(work, "init", "-q")
        _git(work, "symbolic-ref", "HEAD", "refs/heads/main")
        _git(work, "commit", "-q", "--allow-empty", "-m", "first")
        self.first = _git(work, "rev-parse", "HEAD")
        _git(work, "checkout", "-q", "-b", "side")
        _git(work, "commit", "-q", "--allow-empty", "-m", "not merged")
        self.side = _git(work, "rev-parse", "HEAD")
        _git(work, "checkout", "-q", "main")
        _git(work, "commit", "-q", "--allow-empty", "-m", "second")
        self.tip = _git(work, "rev-parse", "HEAD")
        self.checkout = self.tmp / "checkout"
        _git(self.tmp, "clone", "-q", str(work), str(self.checkout))

    def run_step(self, sha: str) -> subprocess.CompletedProcess:
        (step,) = (step for step in workflow_steps(WORKFLOW)["preflight"] if step.name == MAIN_STEP)
        _git(self.checkout, "checkout", "-q", "--detach", sha)
        return subprocess.run(
            [_shells()[0], "--noprofile", "--norc", "-eo", "pipefail", "-c", step.run],
            cwd=self.checkout,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={**os.environ, "GITHUB_SHA": sha, "GITHUB_REF_NAME": TAG},
            timeout=60,
            check=False,
        )

    def test_the_tip_of_main_and_an_older_commit_of_it_pass(self):
        for sha in (self.tip, self.first):
            done = self.run_step(sha)
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)

    def test_a_commit_that_is_not_on_main_is_refused(self):
        done = self.run_step(self.side)
        self.assertEqual(1, done.returncode, done.stdout + done.stderr)
        self.assertIn(f"commit {self.side} of the tag {TAG} is not on main", done.stderr)

    def test_the_check_comes_first_and_has_the_whole_history(self):
        checkout, check = workflow_steps(WORKFLOW)["preflight"][:2]
        self.assertTrue(checkout.uses.startswith("actions/checkout@"), checkout)
        self.assertEqual("0", checkout.with_.get("fetch-depth"))
        self.assertEqual(MAIN_STEP, check.name)
        # The other jobs only run after this one.
        workflow = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("\n    needs: preflight\n", workflow)
        self.assertIn("\n    needs: release\n", workflow)
        self.assertIn("\n    needs: [release, build, attest]\n", workflow)
        self.assertIn("\n    needs: [release, assets]\n", workflow)


if __name__ == "__main__":
    unittest.main()
