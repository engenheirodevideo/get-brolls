"""The `launcher` and `npm` jobs of `.github/workflows/release.yml`: the file contract and the `run:` blocks with fake
commands.

The fake `npm` packs fixed bytes and "publishes" them into a JSON file, which the fake `curl` serves as the registry.
The shell steps run as they are, in the same `bash -eo pipefail` as the runner.
"""

import base64
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from _paths import ROOT
from _workflow import Step, carry_artifact, job_map, job_text, workflow_steps

WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
VERSION = json.loads((ROOT / "packaging" / "npm" / "package.json").read_text(encoding="utf-8"))["version"]
TAG = f"v{VERSION}"
SHA = "a" * 40
SLSA = "https://slsa.dev/provenance/v1"
RESOLVE, PACK, LEAVE, TAKE, CHECK, PLAN, RECHECK, PUBLISH, VERIFY = (
    "Resolve tag and version",
    "Test and pack the launcher",
    "Leave the tested package for the npm job",
    "Take the package that the launcher job tested",
    "Check the tested package",
    "Work out whether npm still needs the version",
    "Recheck the tag right before the upload",
    "Publish to npm",
    "Verify that npm serves the tested package with its provenance",
)
TARBALL = b"launcher bytes\n"
FAKES = {
    "node": "",
    "gh": """
assert args == ["api", "repos/example/getbrolls/git/ref/tags/" + os.environ["TAG"], "--jq", ".object.sha"], args
print(os.environ["FAKE_TAG_SHA"])
""",
    "npm": """
if args[0] == "pack":
    folder = Path(args[args.index("--pack-destination") + 1])
    (folder / ("getbrolls-" + os.environ["VERSION"] + ".tgz")).write_bytes(os.environ["FAKE_TARBALL"].encode())
else:
    assert args[0] == "publish", args
    data = Path(args[1]).read_bytes()
    dist = {"integrity": "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()}
    if "--provenance" in args and not os.environ.get("FAKE_NO_PROVENANCE"):
        dist["attestations"] = {"provenance": {"predicateType": "https://slsa.dev/provenance/v1"}}
    registry.write_text(json.dumps({"dist": dist}), encoding="utf-8")
    Path(os.environ["FAKE_REGISTRY"] + ".published").write_text(" ".join(args), encoding="utf-8")
""",
    "curl": """
assert args[-1] == "https://registry.npmjs.org/getbrolls/" + os.environ["VERSION"], args
counter = Path(os.environ["FAKE_REGISTRY"] + ".calls")
calls = int(counter.read_text(encoding="utf-8")) if counter.exists() else 0
counter.write_text(str(calls + 1), encoding="utf-8")
first, last = (int(part) for part in os.environ.get("FAKE_BUSY_RANGE", "0,0").split(","))
out = Path(args[args.index("--output") + 1])
if first <= calls < last:
    out.write_text("busy", encoding="utf-8")
    print(503, end="")
elif registry.exists():
    out.write_text(registry.read_text(encoding="utf-8"), encoding="utf-8")
    print(200, end="")
else:
    out.write_text('"version not found"', encoding="utf-8")
    print(404, end="")
""",
}
HEADER = """#!{python}
import base64, hashlib, json, os, sys
from pathlib import Path
args = sys.argv[1:]
registry = Path(os.environ["FAKE_REGISTRY"])
"""


def _steps(job: str = "npm") -> list[Step]:
    return workflow_steps(WORKFLOW)[job]


def _job_text() -> str:
    return job_text(WORKFLOW, "npm")


def _integrity(data: bytes) -> str:
    return "sha512-" + base64.b64encode(hashlib.sha512(data).digest()).decode()


class NpmJobContractTests(unittest.TestCase):
    def test_it_runs_only_for_a_stable_tag_and_after_pypi_serves_the_version(self):
        """The launcher runs the PyPI package of the same version: it must never go out before that package."""
        job = _job_text()
        self.assertIn("needs: [release, assets, pypi, launcher]", job)
        for text in (job, job_text(WORKFLOW, "launcher")):
            self.assertIn("if: ${{ needs.release.outputs.stable == 'true' }}", text)

    def test_trusted_publishing_with_the_minimum_permissions_and_no_token(self):
        job = _job_text()
        self.assertRegex(job, r"(?m)^    environment: npm$")
        permissions = re.search(r"(?m)^    permissions:\n((?:      .+\n)+)", job)
        assert permissions is not None
        self.assertEqual(
            ["contents: read", "id-token: write"], [line.strip() for line in permissions.group(1).splitlines()]
        )
        self.assertNotRegex(job, r"NODE_AUTH_TOKEN|NPM_TOKEN|_authToken|registry-url|secrets\.(?!GITHUB_TOKEN)")

    def test_the_package_goes_out_with_provenance_and_runs_no_package_script(self):
        steps = {step.name: step for step in _steps()}
        for flag in ("--provenance", "--access public", "--ignore-scripts", '"$TARBALL"'):
            self.assertIn(flag, steps[PUBLISH].run, flag)
        for name in (RECHECK, PUBLISH):
            self.assertEqual("steps.plan.outputs.upload == 'true'", steps[name].keys["if"], name)
        self.assertEqual("plan", steps[PLAN].keys["id"])
        self.assertEqual([RESOLVE, PACK, LEAVE], [s.name for s in _steps("launcher") if s.name])
        names = [RESOLVE, TAKE, CHECK, PLAN, RECHECK, PUBLISH, VERIFY]
        self.assertEqual(names, [s.name for s in _steps() if s.name])

    def test_the_package_that_goes_out_is_the_one_that_the_other_job_tested(self):
        """The tests run without the permission to publish, and the job that publishes packs nothing."""
        self.assertNotRegex(_job_text(), r"npm pack|--test|actions/checkout@")
        self.assertEqual({"contents": "read"}, job_map(WORKFLOW, "launcher", "permissions"))
        self.assertEqual("${{ steps.pack.outputs.sha256 }}", job_map(WORKFLOW, "launcher", "outputs")["sha256"])
        self.assertEqual("${{ needs.launcher.outputs.sha256 }}", job_map(WORKFLOW, "npm", "env")["EXPECTED_SHA256"])
        # The approval of the environment can take days: the package has to be there after it.
        (leave,) = (step for step in _steps("launcher") if step.name == LEAVE)
        self.assertGreaterEqual(int(leave.with_["retention-days"]), 30)

    def test_node_brings_an_npm_with_trusted_publishing(self):
        found = [
            s.with_ for job in ("launcher", "npm") for s in _steps(job) if s.uses.startswith("actions/setup-node@")
        ]
        self.assertRegex(found[0]["node-version"], r"^2[4-9]\.\d+\.\d+$")
        self.assertEqual("false", found[0]["package-manager-cache"])
        self.assertEqual([found[0]] * 2, found)

    def test_the_repository_of_the_package_is_the_one_that_npm_compares(self):
        package = json.loads((ROOT / "packaging" / "npm" / "package.json").read_text(encoding="utf-8"))
        self.assertEqual("git+https://github.com/engenheirodevideo/get-brolls.git", package["repository"]["url"])


@unittest.skipIf(os.name == "nt", "the run: blocks of the release run in the bash of the Linux runner")
class NpmJobSimulationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gb-npm-sim-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        for name, body in FAKES.items():
            path = self.tmp / "bin" / name
            path.parent.mkdir(exist_ok=True)
            path.write_text(HEADER.format(python=sys.executable) + body, encoding="utf-8")
            path.chmod(0o755)
        self.registry = self.tmp / "registry.json"
        self.env = {
            "PATH": f"{self.tmp / 'bin'}{os.pathsep}{os.environ.get('PATH', '')}",
            "HOME": str(self.tmp),
            "LC_ALL": "C",
            "GITHUB_REF_NAME": TAG,
            "GITHUB_SHA": SHA,
            "GITHUB_REPOSITORY": "example/getbrolls",
            "NPM_POLL_SECONDS": "0",
            "FAKE_REGISTRY": str(self.registry),
            "FAKE_TARBALL": TARBALL.decode(),
            "FAKE_TAG_SHA": SHA,
        }
        if not shutil.which("sha256sum") and shutil.which("shasum"):
            shim = self.tmp / "bin" / "sha256sum"
            shim.write_text('#!/bin/sh\nexec shasum -a 256 "$@"\n', encoding="utf-8")
            shim.chmod(0o755)
        self.failed = ""
        self.output = ""
        self.outputs: dict[str, str] = {}

    def published(self) -> str:
        record = Path(str(self.registry) + ".published")
        return record.read_text(encoding="utf-8") if record.exists() else ""

    def run_job(self, after_pack=lambda _folder: None) -> bool:
        """The two jobs, each with its own folder; `after_pack` gets the artifact between them."""
        if not self.run_steps("launcher"):
            return False
        after_pack(self.tmp / "artifacts" / "release-launcher")
        return self.run_steps("npm")

    def run_steps(self, job: str) -> bool:
        """The steps of one job, in order, up to the first one that fails."""
        temp = Path(tempfile.mkdtemp(prefix=f"runner-{job}-", dir=self.tmp))
        files = {"GITHUB_ENV": temp / "env", "GITHUB_OUTPUT": temp / "output"}
        env = {**self.env, "RUNNER_TEMP": str(temp), **{name: str(path) for name, path in files.items()}}
        if job == "npm":
            env["EXPECTED_SHA256"] = self.outputs["sha256"]
        for path in files.values():
            path.write_text("", encoding="utf-8")
        for step in _steps(job):
            if "-artifact@" in step.uses:
                carry_artifact(step, temp, self.tmp / "artifacts")
            if not step.run or ("if" in step.keys and "upload=true" not in files["GITHUB_OUTPUT"].read_text("utf-8")):
                continue
            done = subprocess.run(
                [shutil.which("bash") or "/bin/bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step.run],
                capture_output=True,
                text=True,
                encoding="utf-8",
                cwd=ROOT,
                env=env,
                timeout=120,
                check=False,
            )
            self.output += done.stdout + done.stderr
            if done.returncode:
                self.failed = step.name
                return False
            for line in files["GITHUB_ENV"].read_text(encoding="utf-8").splitlines():
                key, _, value = line.partition("=")
                env[key] = value
        written = files["GITHUB_OUTPUT"].read_text(encoding="utf-8").splitlines()
        self.outputs = dict(line.split("=", 1) for line in written)
        return True

    def serve(self, data: bytes, *, provenance: bool = True) -> None:
        dist: dict[str, object] = {"integrity": _integrity(data)}
        if provenance:
            dist["attestations"] = {"provenance": {"predicateType": SLSA}}
        self.registry.write_text(json.dumps({"dist": dist}), encoding="utf-8")

    def test_a_new_version_goes_out_with_its_provenance(self):
        self.assertTrue(self.run_job(), self.output)
        self.assertIn("--provenance", self.published())
        self.assertEqual(
            _integrity(TARBALL), json.loads(self.registry.read_text(encoding="utf-8"))["dist"]["integrity"]
        )

    def test_a_second_run_uploads_nothing_and_passes(self):
        self.serve(TARBALL)
        self.assertTrue(self.run_job(), self.output)
        self.assertEqual("", self.published())
        self.assertIn("nothing to upload", self.output)

    def test_a_package_that_is_not_the_tested_one_is_not_published(self):
        def replace(folder: Path) -> None:
            (folder / f"getbrolls-{VERSION}.tgz").write_bytes(b"another package\n")

        self.assertFalse(self.run_job(replace))
        self.assertEqual((CHECK, ""), (self.failed, self.published()))

    def test_other_content_under_the_same_version_stops_the_job(self):
        self.serve(b"another package\n")
        self.assertFalse(self.run_job())
        self.assertEqual((PLAN, ""), (self.failed, self.published()))
        self.assertIn("other content", self.output)

    def test_a_version_published_by_hand_does_not_pass_as_attested(self):
        self.serve(TARBALL, provenance=False)
        self.assertFalse(self.run_job())
        self.assertEqual((VERIFY, ""), (self.failed, self.published()))

    def test_an_upload_that_npm_serves_without_provenance_fails(self):
        self.env["FAKE_NO_PROVENANCE"] = "1"
        self.assertFalse(self.run_job())
        self.assertEqual(VERIFY, self.failed)

    def test_a_busy_registry_is_not_read_as_a_missing_version(self):
        self.env["FAKE_BUSY_RANGE"] = "0,1"
        self.assertFalse(self.run_job())
        self.assertEqual((PLAN, ""), (self.failed, self.published()))

    def test_the_final_check_waits_for_the_registry(self):
        self.env["FAKE_BUSY_RANGE"] = "1,4"
        self.assertTrue(self.run_job(), self.output)

    def test_a_moved_tag_stops_before_the_upload(self):
        self.env["FAKE_TAG_SHA"] = "b" * 40
        self.assertFalse(self.run_job())
        self.assertEqual((RECHECK, ""), (self.failed, self.published()))

    def test_a_package_of_another_version_stops_before_packing(self):
        self.env["GITHUB_REF_NAME"] = "v0.0.1"
        self.assertFalse(self.run_job())
        self.assertEqual((PACK, ""), (self.failed, self.published()))
        self.assertIn("expected getbrolls@0.0.1", self.output)

    def test_a_tag_that_is_not_three_numbers_is_refused(self):
        self.env["GITHUB_REF_NAME"] = f"{TAG}-rc.1"
        self.assertFalse(self.run_job())
        self.assertEqual(RESOLVE, self.failed)


if __name__ == "__main__":
    unittest.main()
