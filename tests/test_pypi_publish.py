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
RESOLVE, DOWNLOAD, PLAN, RECHECK, PUBLISH, VERIFY = (
    "Resolve tag and version",
    "Download the released files and check their SHA-256",
    "Work out what the index still needs",
    "Recheck the release right before the upload",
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
window = os.environ.get("FAKE_PYPI_FAIL_RANGE")  # "a,b": as leituras de número a até b-1 (a partir de 0) falham
counter = Path(os.environ["FAKE_INDEX"] + ".calls")
calls = int(counter.read_text(encoding="utf-8")) if counter.exists() else 0
counter.write_text(str(calls + 1), encoding="utf-8")
if window:
    first, last = (int(part) for part in window.split(","))
    if first <= calls < last:
        sys.exit(6)
window = os.environ.get("FAKE_PYPI_STATUS_RANGE")  # o mesmo, mas respondendo 503
if window:
    first, last = (int(part) for part in window.split(","))
    if first <= calls < last:
        status = "503"
if status:
    Path(out).write_text("{{}}", encoding="utf-8")
    print(status, end="")
elif not index:
    Path(out).write_text("not found", encoding="utf-8")
    print(404, end="")
else:
    yanked = set(json.loads(os.environ.get("FAKE_YANKED", "[]")))
    urls = [
        {{"filename": name, "digests": {{"sha256": digest}}, "yanked": name in yanked}}
        for name, digest in index.items()
    ]
    duplicated = json.loads(os.environ.get("FAKE_DUPLICATED", "[]"))
    later = Path(os.environ["FAKE_INDEX"] + ".duplicated")  # escrito no meio do job: vale a partir daí
    if later.exists():
        duplicated += json.loads(later.read_text(encoding="utf-8"))
    for name in duplicated:
        urls.append({{"filename": name, "digests": {{"sha256": "d" * 64}}, "yanked": False}})
    Path(out).write_text(json.dumps({{"urls": urls}}), encoding="utf-8")
    print(200, end="")
'''
FAKE_GH = """#!{python}
\"\"\"gh de mentira: `release download TAG --repo R --dir D` copia os arquivos de FAKE_RELEASE para D;
`api <caminho> --jq <expressão>` aplica o jq de verdade ao JSON de FAKE_API (tag, release e a comparação com a
main, cujo `status` vem de `compare`).\"\"\"
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

args = sys.argv[1:]
if args[:2] == ["release", "download"]:
    assert args[2] == os.environ["VERSION_TAG"], args[2]
    target = Path(args[args.index("--dir") + 1])
    for item in Path(os.environ["FAKE_RELEASE"]).iterdir():
        shutil.copy(item, target / item.name)
    sys.exit(0)
if args[:1] == ["api"]:
    state = json.loads(Path(os.environ["FAKE_API"]).read_text(encoding="utf-8"))
    path = args[1]
    prefix = "repos/example/getbrolls/"
    assert path.startswith(prefix), path
    path = path[len(prefix):]
    if path == "git/ref/tags/" + os.environ["VERSION_TAG"]:
        document = {{"object": {{"sha": state["tag_sha"]}}}}
    elif path == "releases/" + str(state["release"]["id"]):
        document = state["release"]
    elif path == "git/ref/heads/main":
        document = {{"object": {{"sha": state["main_sha"]}}}}
    elif path == "compare/" + state["main_sha"] + "..." + os.environ["GITHUB_SHA"]:
        document = {{"status": state["compare"]}}
    else:
        print("gh: Not Found (HTTP 404)", file=sys.stderr)
        sys.exit(1)
    expression = args[args.index("--jq") + 1]
    done = subprocess.run(["jq", "-r", expression], input=json.dumps(document), text=True, capture_output=True, check=False)
    sys.stdout.write(done.stdout)
    sys.stderr.write(done.stderr)
    sys.exit(done.returncode)
print("gh inesperado: " + " ".join(args), file=sys.stderr)
sys.exit(2)
"""


# Os inputs que a versão fixada da Action (`pypa/gh-action-pypi-publish`) declara no `action.yml`.
ACTION_INPUTS = frozenset(
    {
        "user",
        "password",
        "repository-url",
        "repository_url",
        "packages-dir",
        "packages_dir",
        "verify-metadata",
        "verify_metadata",
        "skip-existing",
        "skip_existing",
        "verbose",
        "print-hash",
        "print_hash",
        "attestations",
    }
)
SHA = "a" * 40
RELEASE_ID = 4242


def _recorded_hashes(sums: str) -> tuple[int, str]:
    """O passo `Record the verified SHA-256 values` do job assets, de verdade, sobre um `dist.sha256`."""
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


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def _pypi_steps() -> list[Step]:
    return workflow_steps(WORKFLOW)["pypi"]


def _job_text() -> str:
    return WORKFLOW.read_text(encoding="utf-8").split("\n  pypi:\n", 1)[1]


def _job_outputs(job: str) -> dict[str, str]:
    """O bloco `outputs:` do job, como `nome -> expressão`."""
    after = WORKFLOW.read_text(encoding="utf-8").split(f"\n  {job}:\n", 1)[1]
    body = re.split(r"\n  [A-Za-z0-9_-]+:\n", "\n" + after)[0]
    block = body.split("    outputs:\n", 1)[1]
    found = {}
    for line in block.splitlines():
        if not line.startswith("      "):
            break
        if not line.strip().startswith("#"):
            key, _, value = line.strip().partition(": ")
            found[key] = value
    return found


def _step_id(step: Step) -> str:
    return step.keys.get("id", "")


def _resolve(expression: str, steps: dict[str, dict[str, str]]) -> str:
    """`${{ steps.<id>.outputs.<nome> }}` como o runner: vazio quando o passo não existe."""
    found = re.fullmatch(r"\$\{\{\s*steps\.([A-Za-z0-9_-]+)\.outputs\.([A-Za-z0-9_]+)\s*\}\}", expression)
    assert found is not None, expression
    return steps.get(found.group(1), {}).get(found.group(2), "")


def _assets_outputs(recorded: str) -> dict[str, str]:
    """As saídas do job assets: o passo de hashes, de verdade, ligado pelo `id` e pelo mapa `outputs:` do job."""
    (hashes,) = (step for step in workflow_steps(WORKFLOW)["assets"] if step.name == HASHES)
    steps = {_step_id(hashes): dict(line.split("=", 1) for line in recorded.splitlines())}
    return {name: _resolve(expression, steps) for name, expression in _job_outputs("assets").items()}


class PypiJobContractTests(unittest.TestCase):
    def test_it_runs_after_the_assets_job_and_only_for_a_stable_tag(self):
        job = _job_text()
        self.assertIn("needs: [release, assets]", job)
        self.assertIn(
            "if: ${{ github.repository == 'engenheirodevideo/get-brolls' && needs.release.outputs.stable == 'true' }}",
            job,
        )
        self.assertIn("stable: ${{ steps.kind.outputs.stable }}", WORKFLOW.read_text(encoding="utf-8"))

    def test_only_a_tag_of_exactly_three_numbers_is_stable(self):
        (step,) = (step for step in workflow_steps(WORKFLOW)["release"] if step.name == "Classify the tag")
        cases = {
            "v2.6.4": "true",
            "v10.0.12": "true",
            "v2.6.4-rc.1": "false",
            "v2.6.4rc1": "false",
            "v2.6.4.1": "false",
            "v2.6.4+build": "false",
            "v2.6": "false",
            "v2": "false",
            "vv2.6.4": "false",
            "2.6.4": "false",
            "v2.6.x": "false",
            "v2.6.4 ": "false",
        }
        for tag, expected in cases.items():
            with self.subTest(tag=tag), tempfile.TemporaryDirectory(prefix="gb-kind-") as folder:
                output = Path(folder) / "output"
                output.touch()
                done = subprocess.run(
                    [shutil.which("bash") or "/bin/bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step.run],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    env={"PATH": os.environ.get("PATH", ""), "TAG": tag, "GITHUB_OUTPUT": str(output)},
                    timeout=30,
                    check=False,
                )
                self.assertEqual(0, done.returncode, done.stderr)
                self.assertEqual(f"stable={expected}\n", output.read_text(encoding="utf-8"))

    def test_the_job_itself_refuses_a_tag_that_is_not_three_numbers(self):
        (step,) = (step for step in _pypi_steps() if step.name == RESOLVE)
        self.assertIn(r"^v[0-9]+\.[0-9]+\.[0-9]+$", step.run)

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
        self.assertEqual([RESOLVE, DOWNLOAD, PLAN, RECHECK, PUBLISH, VERIFY], order)
        # A reconferência roda também quando não há nada a enviar: uma reexecução sem efeito ainda confere o estado.
        self.assertNotIn("if", steps[RECHECK].keys)

    def test_the_expected_hashes_come_from_the_assets_job_outputs(self):
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertIn("EXPECTED_SDIST_SHA256: ${{ needs.assets.outputs.sdist_sha256 }}", text)
        self.assertIn("EXPECTED_WHEEL_SHA256: ${{ needs.assets.outputs.wheel_sha256 }}", text)
        self.assertIn("sdist_sha256: ${{ steps.hashes.outputs.sdist_sha256 }}", text)
        assets = text.split("\n  assets:\n", 1)[1].split("\n  pypi:\n", 1)[0]
        self.assertLess(assets.index("id: hashes"), assets.index("- name: Publish the release"))

    def test_the_token_is_only_in_the_step_that_calls_gh(self):
        for step in _pypi_steps():
            self.assertEqual(step.name in (DOWNLOAD, RECHECK), "GH_TOKEN" in step.env, step.name)

    def test_the_release_id_reaches_the_job_from_the_release_job(self):
        self.assertIn("RELEASE_ID: ${{ needs.release.outputs.release_id }}", _job_text())

    def test_each_job_output_is_wired_to_the_step_that_produces_it(self):
        release = workflow_steps(WORKFLOW)["release"]
        assets = workflow_steps(WORKFLOW)["assets"]
        by_name = {step.name: _step_id(step) for step in release + assets + _pypi_steps()}
        self.assertEqual("kind", by_name["Classify the tag"])
        self.assertEqual("draft", by_name["Create or reuse the draft release"])
        self.assertEqual("hashes", by_name[HASHES])
        self.assertEqual("plan", by_name[PLAN])
        self.assertEqual(
            {"release_id": "${{ steps.draft.outputs.release_id }}", "stable": "${{ steps.kind.outputs.stable }}"},
            _job_outputs("release"),
        )
        self.assertEqual(
            {
                "sdist_sha256": "${{ steps.hashes.outputs.sdist_sha256 }}",
                "wheel_sha256": "${{ steps.hashes.outputs.wheel_sha256 }}",
            },
            _job_outputs("assets"),
        )

    def test_main_is_named_only_by_its_full_branch_ref(self):
        # Um `main` solto é ambíguo (uma tag com esse nome seria resolvida no lugar da branch): a ponta da main vem
        # de `git/ref/heads/main` e a comparação usa só SHAs; o fetch do job release usa `refs/heads/main`.
        text = WORKFLOW.read_text(encoding="utf-8")
        self.assertNotRegex(text, r"compare/[^\s\"]*\bmain\b")
        self.assertIn("git/ref/heads/main", _job_text())
        self.assertRegex(_job_text(), r"compare/\$MAIN_SHA\.\.\.\$GITHUB_SHA")
        for line in text.splitlines():
            if "git fetch" in line or "is-ancestor" in line:
                self.assertNotRegex(line, r"(?<![/\w])main(?![\w/])", line)

    def test_the_action_skips_files_that_already_exist(self):
        (step,) = (step for step in _pypi_steps() if step.uses)
        self.assertEqual("true", step.with_.get("skip-existing"))


@unittest.skipIf(os.name == "nt", "os blocos run: do release rodam no bash do runner Linux")
class PypiJobSimulationTests(unittest.TestCase):  # pylint: disable=too-many-instance-attributes  # peças do cenário
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gb-pypi-sim-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        self.bin = self.tmp / "bin"
        self.bin.mkdir()
        (self.bin / "curl").write_text(FAKE_CURL.format(python=sys.executable), encoding="utf-8")
        (self.bin / "gh").write_text(FAKE_GH.format(python=sys.executable), encoding="utf-8")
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
        self.api_file = self.tmp / "api.json"
        self.api_state = {
            "tag_sha": SHA,
            "release": {"id": RELEASE_ID, "tag_name": TAG, "draft": False, "prerelease": False},
            # `main...<sha>`: `identical` quando o commit é a ponta da main, `behind` quando é um ancestral dela.
            "compare": "identical",
            "main_sha": "c" * 40,
        }
        self.write_api()
        self.after_publish = None
        self.uploaded: list[str] = []
        self.results: list[tuple[str, int, str]] = []
        self.runner_temp = Path(tempfile.mkdtemp(prefix="runner-", dir=self.tmp))
        self.github_env = self.runner_temp / "github_env"
        self.github_env.touch()
        self.step_outputs: dict[str, dict[str, str]] = {}
        self.env_extra: dict[str, str] = {}
        sums = "".join(f"{_sha(data)}  {name}\n" for name, data in self.files.items())
        code, recorded = _recorded_hashes(sums)
        self.assertEqual(0, code)
        self.assets_outputs = _assets_outputs(recorded)
        self.expected = {name: _sha(data) for name, data in self.files.items()}
        self.assertEqual(
            self.expected,
            {SDIST: self.assets_outputs.get("sdist_sha256"), WHEEL: self.assets_outputs.get("wheel_sha256")},
        )
        self.shipped = dict(self.files)

    # -- cenário ---------------------------------------------------------------------------------------

    def ship(self, files: dict[str, bytes] | None = None) -> None:
        """Os arquivos que estão na release (por padrão, os testados)."""
        self.shipped = dict(self.files if files is None else files)

    def index(self, entries: dict[str, str]) -> None:
        self.index_file.write_text(json.dumps(entries), encoding="utf-8")

    def write_api(self) -> None:
        self.api_file.write_text(json.dumps(self.api_state), encoding="utf-8")

    def indexed(self) -> dict[str, str]:
        return json.loads(self.index_file.read_text(encoding="utf-8"))

    # -- execução --------------------------------------------------------------------------------------

    def _env(self) -> dict[str, str]:
        env = {
            "PATH": f"{self.bin}{os.pathsep}{os.environ.get('PATH', '')}",
            "HOME": str(self.tmp),
            "LC_ALL": "C",
            "GITHUB_REF_NAME": TAG,
            "GITHUB_SHA": SHA,
            "FAKE_API": str(self.api_file),
            "GITHUB_REPOSITORY": "example/getbrolls",
            "GITHUB_ENV": str(self.github_env),
            "RUNNER_TEMP": str(self.runner_temp),
            "FAKE_INDEX": str(self.index_file),
            "FAKE_RELEASE": str(self.release),
            "VERSION_TAG": TAG,
            "PYPI_POLL_SECONDS": "0",
        }
        env.update(self._job_env())
        env.update(self.env_extra)
        return env

    def _job_env(self) -> dict[str, str]:
        """O `env:` do job, resolvido como o runner: as saídas do job assets e do job release."""
        values = {"needs.assets.outputs." + key: value for key, value in self.assets_outputs.items()}
        values["needs.release.outputs.release_id"] = str(RELEASE_ID)
        block = _job_text().split("    env:\n", 1)[1].split("    steps:\n", 1)[0]
        resolved = {}
        for line in block.splitlines():
            key, _, raw = line.strip().partition(": ")
            expression = re.fullmatch(r"\$\{\{\s*(.+?)\s*\}\}", raw)
            self.assertIsNotNone(expression, line)
            assert expression is not None
            resolved[key] = values[expression.group(1)]  # KeyError: o workflow lê uma saída que não existe
        return resolved

    def _publish(self, step: Step) -> bool:
        """A Action: envia o que está em `packages-dir` ao índice, com os inputs que o passo declara."""
        self.assertLessEqual(set(step.with_), ACTION_INPUTS, "input que a Action fixada não declara")
        folder = Path(re.sub(r"\$\{\{\s*runner\.temp\s*\}\}", str(self.runner_temp), step.with_["packages-dir"]))
        skip_existing = step.with_.get("skip-existing", "false") == "true"
        index = self.indexed()
        ok = True
        for path in sorted(folder.iterdir()) if folder.is_dir() else []:
            if path.name in index and not skip_existing:
                self.results.append((step.name, 1, f"{path.name} já existe"))
                ok = False
                break
            self.uploaded.append(path.name)
            index.setdefault(path.name, _sha(path.read_bytes()))
        self.index(index)
        if ok and self.after_publish:
            self.after_publish()
        return ok

    def _condition(self, step: Step) -> bool:
        """O `if:` do passo, no único formato que o job usa: `steps.<id>.outputs.<nome> == '<valor>'`."""
        expression = step.keys.get("if")
        if not expression:
            return True
        found = re.fullmatch(r"steps\.([A-Za-z0-9_-]+)\.outputs\.([A-Za-z0-9_]+) == '([^']*)'", expression)
        self.assertIsNotNone(found, expression)
        assert found is not None
        return self.step_outputs.get(found.group(1), {}).get(found.group(2), "") == found.group(3)

    def _run_step(self, step: Step, env: dict[str, str]) -> int:
        """Um bloco `run:` no bash do runner; guarda a saída, o código e as saídas do passo pelo `id`."""
        script = self.runner_temp / "step.sh"
        script.write_text(step.run, encoding="utf-8")
        step_env = dict(env)
        step_env.update(dict.fromkeys(step.env, "token-de-teste"))
        output = self.runner_temp / "github_output"
        output.write_text("", encoding="utf-8")
        step_env["GITHUB_OUTPUT"] = str(output)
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
        if _step_id(step):
            self.step_outputs[_step_id(step)] = dict(
                line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines() if "=" in line
            )
        return done.returncode

    def run_job(self, *, publish_effect: bool = True) -> bool:
        for name, data in self.shipped.items():
            (self.release / name).write_bytes(data)
        env = self._env()
        for step in _pypi_steps():
            if not self._condition(step):
                continue
            if step.uses:
                if publish_effect:
                    if not self._publish(step):
                        return False
                elif step.with_.get("packages-dir"):
                    folder = re.sub(r"\$\{\{\s*runner\.temp\s*\}\}", str(self.runner_temp), step.with_["packages-dir"])
                    self.uploaded.extend(sorted(item.name for item in Path(folder).iterdir()))
                continue
            code = self._run_step(step, env)
            for line in self.github_env.read_text(encoding="utf-8").splitlines():
                key, _, value = line.partition("=")
                env[key] = value
            if code != 0:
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

    def test_an_extra_file_of_the_version_on_the_index_stops_the_planning(self):
        extra = f"getbrolls-{VERSION}-1-py3-none-any.whl"
        self.index({**self.expected, extra: "e" * 64})
        self.assertFalse(self.run_job())
        self.assertEqual(PLAN, self.failed())
        self.assertIn(extra, self.text(PLAN))
        self.assertEqual([], self.uploaded)

    def test_a_filename_listed_twice_on_the_index_stops_the_planning(self):
        self.index(self.expected)
        self.env_extra["FAKE_DUPLICATED"] = json.dumps([SDIST])
        self.assertFalse(self.run_job())
        self.assertEqual(PLAN, self.failed())
        self.assertIn(SDIST, self.text(PLAN))
        self.assertEqual([], self.uploaded)

    def test_a_filename_listed_twice_after_the_planning_fails_the_final_check(self):
        # A segunda entrada traz outro SHA-256; ler só a primeira passaria. O nome repetido falha por si só.
        later = Path(f"{self.index_file}.duplicated")
        self.after_publish = lambda: later.write_text(json.dumps([WHEEL]), encoding="utf-8")
        self.assertFalse(self.run_job())
        self.assertEqual(VERIFY, self.failed())
        self.assertIn("mais de uma vez", self.text(VERIFY))
        self.assertIn(WHEEL, self.text(VERIFY))

    def test_a_yanked_expected_file_stops_the_planning(self):
        self.index(self.expected)
        self.env_extra["FAKE_YANKED"] = json.dumps([WHEEL])
        self.assertFalse(self.run_job())
        self.assertEqual(PLAN, self.failed())
        self.assertIn("yanked", self.text(PLAN))
        self.assertIn(WHEEL, self.text(PLAN))

    def test_an_extra_file_that_appears_after_the_planning_fails_the_final_check(self):
        extra = f"getbrolls-{VERSION}-1-py3-none-any.whl"
        self.after_publish = lambda: self.index({**self.indexed(), extra: "e" * 64})
        self.assertFalse(self.run_job())
        self.assertEqual(VERIFY, self.failed())
        self.assertIn(extra, self.text(VERIFY))
        self.assertEqual(sorted([SDIST, WHEEL]), sorted(self.uploaded))

    def test_a_conflicting_hash_that_appears_after_the_planning_fails_the_final_check(self):
        # Entre o plano e o fim, outro envio põe um arquivo diferente com o mesmo nome (a Action pula o que existe).
        self.after_publish = lambda: self.index({**self.indexed(), WHEEL: "0" * 64})
        self.assertFalse(self.run_job())
        self.assertEqual(VERIFY, self.failed())
        self.assertIn("não serve", self.text(VERIFY))

    def test_a_failed_read_while_planning_stops_the_job_instead_of_assuming_an_empty_index(self):
        self.env_extra["FAKE_PYPI_FAIL_RANGE"] = "0,1"
        self.assertFalse(self.run_job())
        self.assertEqual(PLAN, self.failed())
        self.assertEqual([], self.uploaded)

    def test_the_final_check_retries_transient_errors_and_then_passes(self):
        # A leitura do plano (nº 0) passa; as duas do passo final (nº 1 e 2) falham e a seguinte passa.
        self.env_extra["FAKE_PYPI_FAIL_RANGE"] = "1,3"
        self.assertTrue(self.run_job(), self.results)
        self.assertEqual(sorted([SDIST, WHEEL]), sorted(self.uploaded))

    def test_an_unexpected_status_during_the_final_check_is_also_retried(self):
        self.env_extra["FAKE_PYPI_STATUS_RANGE"] = "1,3"
        self.assertTrue(self.run_job(), self.results)

    def test_the_final_check_gives_up_after_its_limit_of_transient_errors(self):
        self.index(self.expected)
        self.env_extra["FAKE_PYPI_FAIL_RANGE"] = "1,1000"
        self.assertFalse(self.run_job())
        self.assertEqual(VERIFY, self.failed())

    def test_the_release_is_rechecked_before_the_upload(self):
        self.assertTrue(self.run_job(), self.results)
        self.assertEqual([0], [code for name, code, _out in self.results if name == RECHECK])

    def test_a_rerun_with_nothing_to_upload_still_rechecks_the_release(self):
        self.index(self.expected)
        self.assertTrue(self.run_job(), self.results)
        self.assertEqual([0], [code for name, code, _out in self.results if name == RECHECK])
        self.assertEqual([], self.uploaded)

    def test_a_rerun_with_nothing_to_upload_fails_when_the_tag_moved(self):
        self.index(self.expected)
        self.api_state["tag_sha"] = "b" * 40
        self.write_api()
        self.assertFalse(self.run_job())
        self.assertEqual(RECHECK, self.failed())
        self.assertIn("não aponta mais", self.text(RECHECK))

    def test_an_older_commit_still_reachable_from_main_passes_the_recheck(self):
        self.api_state["compare"] = "behind"
        self.write_api()
        self.assertTrue(self.run_job(), self.results)
        self.assertEqual(sorted([SDIST, WHEEL]), sorted(self.uploaded))

    def assert_stopped_off_main(self, status: str) -> None:
        self.api_state["compare"] = status
        self.write_api()
        self.assertFalse(self.run_job())
        self.assertEqual(RECHECK, self.failed())
        self.assertIn("não está na main", self.text(RECHECK))
        self.assertEqual([], self.uploaded)

    def test_a_commit_that_diverged_from_main_stops_before_the_upload(self):
        self.assert_stopped_off_main("diverged")

    def test_a_commit_ahead_of_main_stops_before_the_upload(self):
        self.assert_stopped_off_main("ahead")

    def test_a_failed_comparison_with_main_stops_before_the_upload(self):
        self.api_state["compare"] = None
        self.write_api()
        self.assertFalse(self.run_job())
        self.assertEqual(RECHECK, self.failed())
        self.assertEqual([], self.uploaded)

    def test_a_tag_moved_to_another_commit_stops_before_the_upload(self):
        self.api_state["tag_sha"] = "b" * 40
        self.write_api()
        self.assertFalse(self.run_job())
        self.assertEqual(RECHECK, self.failed())
        self.assertIn("não aponta mais", self.text(RECHECK))
        self.assertEqual([], self.uploaded)

    def test_a_release_turned_back_into_a_draft_stops_before_the_upload(self):
        self.api_state["release"]["draft"] = True
        self.write_api()
        self.assertFalse(self.run_job())
        self.assertEqual(RECHECK, self.failed())
        self.assertEqual([], self.uploaded)

    def test_a_release_marked_as_prerelease_stops_before_the_upload(self):
        self.api_state["release"]["prerelease"] = True
        self.write_api()
        self.assertFalse(self.run_job())
        self.assertEqual(RECHECK, self.failed())
        self.assertIn("pré-lançamento", self.text(RECHECK))
        self.assertEqual([], self.uploaded)

    def test_a_release_recreated_under_another_id_stops_before_the_upload(self):
        self.api_state["release"]["id"] = RELEASE_ID + 1
        self.write_api()
        self.assertFalse(self.run_job())
        self.assertEqual(RECHECK, self.failed())
        self.assertEqual([], self.uploaded)

    def test_a_release_whose_tag_name_differs_stops_before_the_upload(self):
        self.api_state["release"]["tag_name"] = "v9.9.9"
        self.write_api()
        self.assertFalse(self.run_job())
        self.assertEqual(RECHECK, self.failed())
        self.assertEqual([], self.uploaded)


class RecordedHashesTests(unittest.TestCase):
    def run_step(self, sums: str) -> tuple[int, str]:
        return _recorded_hashes(sums)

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
