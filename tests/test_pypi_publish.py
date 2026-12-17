"""O job `pypi` de `.github/workflows/release.yml`: contrato do arquivo e os blocos `run:` com `gh` e `curl` de mentira.

O índice de mentira guarda `arquivo -> sha256`; o passo da Action vira uma função que "envia" o que está na pasta de
upload. O resto dos passos de shell roda como está, no mesmo `bash -eo pipefail` do runner.
"""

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
from _workflow import Step, workflow_steps

WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
VERSION = "2.6.4"
TAG = f"v{VERSION}"
SDIST = f"getbrolls-{VERSION}.tar.gz"
WHEEL = f"getbrolls-{VERSION}-py3-none-any.whl"
RESOLVE, DOWNLOAD, PLAN, PUBLISH, VERIFY = (
    "Resolve tag and version",
    "Download the released files and check their SHA-256",
    "Work out what the index still needs",
    "Publish to PyPI",
    "Verify the index serves the tested files",
)
HASHES = "Record the verified SHA-256 values for the PyPI job"
FAKE_CURL = '''#!{python}
"""curl de mentira: serve o JSON de `https://pypi.org/pypi/getbrolls/<versão>/json` a partir de FAKE_INDEX."""
import json
import os
import sys
from pathlib import Path

args = sys.argv[1:]
out = args[args.index("--output") + 1]
url = args[-1]
assert url == "https://pypi.org/pypi/getbrolls/" + os.environ["VERSION"] + "/json", url
index = json.loads(Path(os.environ["FAKE_INDEX"]).read_text(encoding="utf-8"))
status = os.environ.get("FAKE_PYPI_STATUS")
if status:
    Path(out).write_text("{{}}", encoding="utf-8")
    print(status, end="")
elif not index:
    Path(out).write_text("not found", encoding="utf-8")
    print(404, end="")
else:
    urls = [{{"filename": name, "digests": {{"sha256": digest}}}} for name, digest in index.items()]
    Path(out).write_text(json.dumps({{"urls": urls}}), encoding="utf-8")
    print(200, end="")
'''
FAKE_GH = """#!/bin/sh
# gh de mentira: só `gh release download TAG --repo R --dir D`, que copia os arquivos de FAKE_RELEASE para D.
[ "$1 $2" = "release download" ] || { echo "gh inesperado: $*" >&2; exit 2; }
[ "$3" = "$VERSION_TAG" ] || { echo "tag inesperada: $3" >&2; exit 2; }
while [ $# -gt 0 ]; do [ "$1" = "--dir" ] && dir="$2"; shift; done
cp "$FAKE_RELEASE"/* "$dir"/
"""


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _pypi_steps() -> list[Step]:
    return workflow_steps(WORKFLOW)["pypi"]


def _job_text() -> str:
    return WORKFLOW.read_text(encoding="utf-8").split("\n  pypi:\n", 1)[1]


class PypiJobContractTests(unittest.TestCase):
    def test_it_runs_after_the_assets_job_and_never_for_a_prerelease_tag(self):
        job = _job_text()
        self.assertIn("needs: [release, assets]", job)
        self.assertIn("if: ${{ !contains(github.ref_name, '-') }}", job)
        # O mesmo critério que o job `release` usa para marcar a release como pré-lançamento.
        self.assertIn("*-*) PRERELEASE=(--prerelease)", WORKFLOW.read_text(encoding="utf-8"))

    def test_trusted_publishing_with_the_minimum_permissions_and_the_pypi_environment(self):
        job = _job_text()
        self.assertRegex(job, r"(?m)^    environment: pypi$")
        permissions = re.search(r"(?m)^    permissions:\n((?:      .+\n)+)", job)
        self.assertIsNotNone(permissions)
        assert permissions is not None
        self.assertEqual(
            ["contents: read", "id-token: write"], [line.strip() for line in permissions.group(1).splitlines()]
        )
        self.assertNotRegex(job, r"password:|PYPI_API_TOKEN|PYPI_TOKEN|repository-url|attestations:\s*false")

    def test_the_action_is_pinned_by_a_full_sha_with_its_version(self):
        uses = [step.uses for step in _pypi_steps() if step.uses]
        self.assertEqual(1, len(uses))
        self.assertRegex(uses[0], r"^pypa/gh-action-pypi-publish@[0-9a-f]{40}$")
        self.assertRegex(_job_text(), r"gh-action-pypi-publish@[0-9a-f]{40} # v\d+\.\d+\.\d+\n")

    def test_it_publishes_the_released_files_and_never_rebuilds(self):
        job = _job_text()
        for forbidden in (
            "uv build",
            "python -m build",
            "pip install",
            "twine",
            "uv publish",
            "actions/checkout",
            "hatch",
        ):
            self.assertNotIn(forbidden, job, forbidden)
        steps = {step.name: step for step in _pypi_steps()}
        self.assertIn("gh release download", steps[DOWNLOAD].run)
        self.assertIn("sha256sum -c", steps[DOWNLOAD].run)
        self.assertEqual("${{ runner.temp }}/pypi-upload", steps[PUBLISH].with_["packages-dir"])
        self.assertEqual("steps.plan.outputs.upload == 'true'", steps[PUBLISH].keys["if"])
        order = [step.name for step in _pypi_steps()]
        self.assertEqual([RESOLVE, DOWNLOAD, PLAN, PUBLISH, VERIFY], order)

    def test_the_expected_hashes_come_from_the_assets_job_outputs(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("EXPECTED_SDIST_SHA256: ${{ needs.assets.outputs.sdist_sha256 }}", text)
        self.assertIn("EXPECTED_WHEEL_SHA256: ${{ needs.assets.outputs.wheel_sha256 }}", text)
        self.assertIn("sdist_sha256: ${{ steps.hashes.outputs.sdist_sha256 }}", text)
        assets = text.split("\n  assets:\n", 1)[1].split("\n  pypi:\n", 1)[0]
        self.assertLess(assets.index("id: hashes"), assets.index("- name: Publish the release"))

    def test_the_token_is_only_in_the_step_that_calls_gh(self):
        for step in _pypi_steps():
            self.assertEqual(step.name == DOWNLOAD, "GH_TOKEN" in step.env, step.name)


@unittest.skipIf(os.name == "nt", "os blocos run: do release rodam no bash do runner Linux")
class PypiJobSimulationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gb-pypi-sim-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        (self.bin / "curl").write_text(FAKE_CURL.format(python=sys.executable), encoding="utf-8")
        (self.bin / "gh").write_text(FAKE_GH, encoding="utf-8")
        for name in ("curl", "gh"):
            (self.bin / name).chmod(0o755)
        if not shutil.which("sha256sum") and shutil.which("shasum"):
            (self.bin / "sha256sum").write_text('#!/bin/sh\nexec shasum -a 256 "$@"\n', encoding="utf-8")
            (self.bin / "sha256sum").chmod(0o755)
        self.files = {SDIST: b"sdist bytes\n", WHEEL: b"wheel bytes\n"}
        self.release = self.tmp / "release"
        self.release.mkdir()
        self.index_file = self.tmp / "index.json"
        self.index_file.write_text("{}", encoding="utf-8")
        self.uploaded: list[str] = []
        self.results: list[tuple[str, int, str]] = []
        self.runner_temp = Path(tempfile.mkdtemp(prefix="runner-", dir=self.tmp))
        self.github_env = self.runner_temp / "github_env"
        self.github_env.touch()
        self.output = self.runner_temp / "github_output"
        self.output.touch()
        self.env_extra: dict[str, str] = {}
        self.expected = {name: _sha(data) for name, data in self.files.items()}
        self.shipped = dict(self.files)

    # -- cenário ---------------------------------------------------------------------------------------

    def ship(self, files: dict[str, bytes] | None = None) -> None:
        """Os arquivos que estão na release (por padrão, os testados)."""
        self.shipped = dict(self.files if files is None else files)

    def index(self, entries: dict[str, str]) -> None:
        self.index_file.write_text(json.dumps(entries), encoding="utf-8")

    def indexed(self) -> dict[str, str]:
        return json.loads(self.index_file.read_text(encoding="utf-8"))

    # -- execução --------------------------------------------------------------------------------------

    def _env(self) -> dict[str, str]:
        env = {
            "PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}",
            "HOME": str(self.tmp),
            "LC_ALL": "C",
            "GITHUB_REF_NAME": TAG,
            "GITHUB_REPOSITORY": "example/getbrolls",
            "GITHUB_ENV": str(self.github_env),
            "GITHUB_OUTPUT": str(self.output),
            "RUNNER_TEMP": str(self.runner_temp),
            "EXPECTED_SDIST_SHA256": self.expected[SDIST],
            "EXPECTED_WHEEL_SHA256": self.expected[WHEEL],
            "FAKE_INDEX": str(self.index_file),
            "FAKE_RELEASE": str(self.release),
            "VERSION_TAG": TAG,
            "PYPI_POLL_SECONDS": "0",
        }
        env.update(self.env_extra)
        return env

    def _publish(self) -> None:
        upload = self.runner_temp / "pypi-upload"
        index = self.indexed()
        for path in sorted(upload.iterdir()):
            self.uploaded.append(path.name)
            index.setdefault(path.name, _sha(path.read_bytes()))  # skip-existing: o que já existe não muda
        self.index(index)

    def run_job(self, *, publish_effect: bool = True) -> bool:
        for name, data in self.shipped.items():
            (self.release / name).write_bytes(data)
        env = self._env()
        for step in _pypi_steps():
            if step.uses:
                if self.output.read_text(encoding="utf-8").count("upload=true") and publish_effect:
                    self._publish()
                elif self.output.read_text(encoding="utf-8").count("upload=true"):
                    self.uploaded.extend(sorted(p.name for p in (self.runner_temp / "pypi-upload").iterdir()))
                continue
            script = self.runner_temp / "step.sh"
            script.write_text(step.run, encoding="utf-8")
            step_env = dict(env)
            step_env.update(dict.fromkeys(step.env, "token-de-teste"))
            done = subprocess.run(
                [shutil.which("bash") or "/bin/bash", "--noprofile", "--norc", "-eo", "pipefail", str(script)],
                capture_output=True,
                text=True,
                encoding="utf-8",
                cwd=self.tmp,
                env=step_env,
                timeout=120,
                check=False,
            )
            self.results.append((step.name, done.returncode, done.stdout + done.stderr))
            for line in self.github_env.read_text(encoding="utf-8").splitlines():
                key, _, value = line.partition("=")
                env[key] = value
            if done.returncode != 0:
                return False
        return True

    def failed(self) -> str | None:
        failed = [name for name, code, _out in self.results if code != 0]
        return failed[0] if failed else None

    def text(self, name: str) -> str:
        return next(out for step, _code, out in self.results if step == name)

    # -- cenários --------------------------------------------------------------------------------------

    def test_a_new_version_uploads_both_tested_files_and_ends_serving_them(self):
        self.assertTrue(self.run_job(), self.results)
        self.assertEqual(sorted([SDIST, WHEEL]), sorted(self.uploaded))
        self.assertEqual(self.expected, self.indexed())

    def test_the_uploaded_files_are_byte_identical_to_the_released_ones(self):
        self.assertTrue(self.run_job())
        for name, data in self.files.items():
            self.assertEqual(data, (self.runner_temp / "pypi-upload" / name).read_bytes())

    def test_rerunning_after_a_success_uploads_nothing_and_still_passes(self):
        self.index(self.expected)
        self.assertTrue(self.run_job(), self.results)
        self.assertEqual([], self.uploaded)
        self.assertIn("nada a enviar", self.text(PLAN))
        self.assertEqual(self.expected, self.indexed())

    def test_only_the_missing_file_is_uploaded_after_a_partial_publication(self):
        self.index({SDIST: self.expected[SDIST]})
        self.assertTrue(self.run_job(), self.results)
        self.assertEqual([WHEEL], self.uploaded)

    def test_an_existing_file_with_another_hash_fails_before_anything_is_uploaded(self):
        self.index({SDIST: "0" * 64})
        self.assertFalse(self.run_job())
        self.assertEqual(PLAN, self.failed())
        self.assertIn("outro SHA-256", self.text(PLAN))
        self.assertEqual([], self.uploaded)
        self.assertEqual({SDIST: "0" * 64}, self.indexed())

    def test_an_index_that_never_serves_the_tested_files_fails_the_final_check(self):
        # O passo de plano ainda vê o índice vazio (página em cache) e a Action pula o que já existe
        # (`skip-existing`): só o passo final, que relê o índice, pega o arquivo que não é o testado.
        self.assertFalse(self.run_job(publish_effect=False))
        self.assertEqual(VERIFY, self.failed())

    def test_the_release_files_must_match_the_hashes_the_assets_job_recorded(self):
        self.ship({**self.files, WHEEL: b"another wheel\n"})
        self.assertFalse(self.run_job())
        self.assertEqual(DOWNLOAD, self.failed())
        self.assertEqual([], self.uploaded)

    def test_an_extra_file_on_the_release_stops_the_job(self):
        self.ship({**self.files, "notes.txt": b"x\n"})
        self.assertFalse(self.run_job())
        self.assertEqual(DOWNLOAD, self.failed())
        self.assertIn("esperado exatamente", self.text(DOWNLOAD))

    def test_a_missing_file_on_the_release_stops_the_job(self):
        self.ship({SDIST: self.files[SDIST]})
        self.assertFalse(self.run_job())
        self.assertEqual(DOWNLOAD, self.failed())

    def test_a_malformed_expected_hash_stops_before_downloading(self):
        self.env_extra["EXPECTED_WHEEL_SHA256"] = ""
        self.assertFalse(self.run_job())
        self.assertEqual(DOWNLOAD, self.failed())
        self.assertEqual([], self.uploaded)

    def test_an_unexpected_answer_from_the_index_is_an_error_not_an_empty_index(self):
        self.env_extra["FAKE_PYPI_STATUS"] = "503"
        self.assertFalse(self.run_job())
        self.assertEqual(PLAN, self.failed())
        self.assertIn("503", self.text(PLAN))
        self.assertEqual([], self.uploaded)


class RecordedHashesTests(unittest.TestCase):
    def run_step(self, sums: str) -> tuple[int, str]:
        (step,) = (step for step in workflow_steps(WORKFLOW)["assets"] if step.name == HASHES)
        with tempfile.TemporaryDirectory(prefix="gb-hashes-") as folder:
            temp = Path(folder)
            (temp / "dist.sha256").write_text(sums, encoding="utf-8")
            output = temp / "output"
            output.touch()
            done = subprocess.run(
                [shutil.which("bash") or "/bin/bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step.run],
                capture_output=True,
                text=True,
                encoding="utf-8",
                env={
                    "PATH": os.environ.get("PATH", ""),
                    "RUNNER_TEMP": folder,
                    "GITHUB_OUTPUT": str(output),
                    "SDIST_NAME": SDIST,
                    "WHEEL_NAME": WHEEL,
                },
                timeout=60,
                check=False,
            )
            return done.returncode, output.read_text(encoding="utf-8")

    def test_the_outputs_are_the_recorded_hash_of_each_file_by_whole_name(self):
        sdist, wheel = "a" * 64, "b" * 64
        code, output = self.run_step(f"{wheel}  {WHEEL}\n{sdist}  {SDIST}\n{'c' * 64}  {SDIST}.bak\n")
        self.assertEqual(0, code)
        self.assertEqual(f"sdist_sha256={sdist}\nwheel_sha256={wheel}\n", output)

    def test_a_missing_hash_fails_the_job_instead_of_publishing_without_a_check(self):
        code, output = self.run_step(f"{'a' * 64}  {SDIST}\n")
        self.assertNotEqual(0, code)
        self.assertEqual("", output)


if __name__ == "__main__":
    unittest.main()
