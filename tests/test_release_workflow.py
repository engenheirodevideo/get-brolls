"""Os blocos `run:` de `.github/workflows/release.yml`, executados com `gh` e `curl` de mentira.

Cada cenário roda os dois jobs na ordem do runner (para no primeiro passo que falha, como o
Actions) com um `RUNNER_TEMP` por job, `GITHUB_ENV` repassado entre passos e o mesmo
`bash --noprofile --norc -eo pipefail` do runner. O build é trocado por arquivos sintéticos
com os nomes da versão; o resto dos passos de shell roda como está. Também roda no bash do
sistema (3.2 no macOS), onde expandir um array vazio com `set -u` falha.
"""

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from _fake_gh import asset_dir, load_state, save_state
from _paths import ROOT
from _workflow import Step, workflow_steps

WORKFLOW = ROOT / ".github" / "workflows" / "release.yml"
TAG = "v2.6.3"
VERSION = "2.6.3"
BUILD_STEP = "Build sdist and wheel outside the checkout"
GUARD_STEP = "Require the canonical repository and a tag on main"
CANONICAL = "engenheirodevideo/get-brolls"
# Passos que precisam de rede, apt, uv ou da suíte: ficam de fora da simulação (a guarda de origem busca a main
# no remoto e roda em ReleaseOriginGuardTests, contra um remoto git local).
NOT_SIMULATED = frozenset(
    {
        GUARD_STEP,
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
# Antes do bash 4, `"${a[@]}"` com o array vazio falha sob `set -u`.
BASH_WITH_SAFE_EMPTY_ARRAYS = 4
PUBLISH_STEP = "Publish the release"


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
    """Uma execução do workflow (os dois jobs) contra o estado do `gh` de mentira."""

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
        """Conteúdo sintético do sdist e do wheel desta versão."""
        names = _names(self.version)
        return {names[0]: sdist, names[1]: wheel}

    def _step_env(self, step: Step, env: dict[str, str], runner_temp: Path) -> dict[str, str]:
        merged = dict(env)
        for key, raw in step.env.items():
            val = raw.replace("${{ secrets.GITHUB_TOKEN }}", "token-de-teste")
            merged[key] = re.sub(r"\$\{\{\s*runner\.temp\s*\}\}", str(runner_temp), val)
        return merged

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
            "GITHUB_OUTPUT": str(self.base / "job-output"),
            "GITHUB_SERVER_URL": "https://github.example",
            "GITHUB_REPOSITORY": "example/getbrolls",
            "GITHUB_ENV": str(github_env),
            "RUNNER_TEMP": str(runner_temp),
        }
        output = self.base / "job-output"
        if job == "release":
            output.write_text("", encoding="utf-8")
        else:
            env["RELEASE_ID"] = dict(
                line.split("=", 1) for line in output.read_text(encoding="utf-8").splitlines() if "=" in line
            )["release_id"]
        for step in workflow_steps(WORKFLOW)[job]:
            if step.uses or step.name in NOT_SIMULATED:
                continue
            if step.name == BUILD_STEP:
                (runner_temp / "dist").mkdir()
                (runner_temp / "dist" / ".gitignore").write_text("*\n", encoding="utf-8")  # o que o `uv build` deixa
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
        return True

    def workflow(self, built: dict[str, bytes] | None = None) -> bool:
        """Os jobs `release` e `assets`, na ordem; `assets` só roda se `release` passou."""
        self.results = []
        built = built if built is not None else self.files()
        return self._job("release", built) and self._job("assets", built)

    # -- estado do gh de mentira -------------------------------------------------------

    def gh_state(self) -> dict:
        """Estado atual do `gh` de mentira."""
        return load_state(self.state)

    def seed(self, *, draft: bool, assets: dict[str, bytes], fail_upload: str | None = None) -> None:
        """Começa com uma release desta tag já existente."""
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
        """Faz o envio deste arquivo falhar (ou volta ao normal com None)."""
        state = load_state(self.state)
        state["fail_upload"] = name
        save_state(self.state, state)

    def assets(self, release: dict) -> dict[str, bytes]:
        """Bytes de cada arquivo anexado à release."""
        return {name: (asset_dir(self.state, release) / name).read_bytes() for name in release["assets"]}

    def calls(self, action: str) -> list[dict]:
        """Chamadas `gh release <action>` recebidas até agora."""
        return [call for call in self.gh_state()["calls"] if call["action"] == action]

    def failed_step(self) -> str | None:
        """Nome do passo que falhou na última execução."""
        failed = [name for _job, name, code, _output in self.results if code != 0]
        return failed[0] if failed else None

    def output(self, name: str) -> str:
        """Saída do passo `name` na última execução."""
        return next(output for _job, step, _code, output in self.results if step == name)


class ReleaseWorkflowContractTests(unittest.TestCase):
    def test_release_workflow_uses_gh_cli_and_the_pinned_checkout(self):
        release = WORKFLOW.read_text(encoding="utf-8")
        tests = (ROOT / ".github/workflows/test.yml").read_text(encoding="utf-8")
        pinned = re.search(r"actions/checkout@[0-9a-f]{40}", tests)
        self.assertIsNotNone(pinned, "test.yml sem actions/checkout fixado por SHA de 40 dígitos")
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
            # Corpo fixo da release: versão e o README da própria tag, sem extrair notas de arquivo.
            '--notes "',
            "/blob/$TAG/README.md",
            # A verificação do release é o preflight, chamado contra a
            # árvore já checada (na tag push, é o próprio commit da tag):
            # versão coerente, docs e suíte offline ficam dentro dele
            # (tests/test_repository.py confere o script em si).
            "bash scripts/preflight.sh",
            '--version "$VERSION"',
            "--prerelease",
        ):
            self.assertIn(marker, release, marker)
        # Disparo manual validaria um commit diferente da tag publicada;
        # só o push de tag pode acionar o release.
        self.assertNotIn("workflow_dispatch", release)
        # O comentário da versão acompanha a Action; o contrato é só o SHA de 40 dígitos.
        # Action que o test.yml também usa repete o mesmo SHA de lá.
        used = [line.split("uses:", 1)[1].strip() for line in release.splitlines() if "uses:" in line]
        for entry in used:
            action = re.sub(r"\s*#.*$", "", entry)
            self.assertRegex(action, r"@[0-9a-f]{40}$", f"{action} sem SHA de 40 dígitos")
            name = action.split("@", 1)[0]
            if f"{name}@" in tests:
                self.assertIn(action, tests, f"{action} fixado por SHA diferente do test.yml")
        self.assertIn("actions/attest-build-provenance", release)
        self.assertIn("id-token: write", release)
        self.assertNotIn("--notes-file", release)

    def test_release_workflow_pins_python_and_scopes_the_token(self):
        release = WORKFLOW.read_text(encoding="utf-8")
        release_job = release.split("\n  assets:\n", 1)[0]
        # A suíte do preflight roda no Python fixado pelo setup-python, não no Python do sistema do runner.
        setup = release_job.find("actions/setup-python@")
        self.assertNotEqual(-1, setup, "job release sem actions/setup-python")
        self.assertLess(setup, release_job.index("bash scripts/preflight.sh"))
        self.assertIn("python-version: '3.13'", release_job[setup:])
        # O token só existe no `env` dos passos que chamam `gh` (indentação de passo, não de job).
        lines = release.splitlines()
        token_lines = [index for index, line in enumerate(lines) if "GH_TOKEN:" in line]
        self.assertTrue(token_lines)
        for index in token_lines:
            self.assertTrue(lines[index].startswith(" " * 10), f"GH_TOKEN fora do env de passo: {lines[index]!r}")
            step = "\n".join(lines[index : index + 30]).split("\n      - ", 1)[0]
            self.assertRegex(step, r"gh (?:api|release)|read_release", f"GH_TOKEN sem chamada gh na linha {index + 1}")
        # Nenhum checkout deixa credencial gravada no .git: nenhum passo seguinte usa git autenticado.
        checkouts = release.count("actions/checkout@")
        self.assertEqual(checkouts, release.count("persist-credentials: false"))
        # E todo passo que chama `gh` tem o token no próprio `env`.
        for step in release.split("\n      - ")[1:]:
            calls_gh = bool(re.search(r"gh (?:api|release)|read_release|curl --disable", step))
            self.assertEqual(calls_gh, "GH_TOKEN: ${{ secrets.GITHUB_TOKEN }}" in step, step[:80])

    def test_release_workflow_publishes_only_a_verified_draft(self):
        """A release nasce rascunho e só vira pública no último passo, depois de os arquivos conferirem."""
        # O job `pypi` vem depois e só lê a release já pública (tests/test_pypi_publish.py).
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
        # Array vazio sob `set -u` no bash 3.2: só a expansão guardada.
        self.assertIn('${PRERELEASE[@]+"${PRERELEASE[@]}"}', release)
        self.assertIsNone(re.search(r'(?<!\+)"\$\{PRERELEASE\[@\]\}"(?!\})', release))

    def test_release_workflow_smoke_tests_the_files_it_publishes(self):
        """O smoke instala os arquivos do build; o mesmo conjunto é atestado, enviado e conferido."""
        release = WORKFLOW.read_text(encoding="utf-8")
        assets_job = release.split("\n  assets:\n", 1)[1]
        steps = assets_job.split("\n      - ")[1:]
        (smoke,) = (step for step in steps if "test_wheel_install.py" in step)
        self.assertIn("GB_TEST_WHEEL_DIST: ${{ runner.temp }}/dist", smoke)
        self.assertIn("GB_REQUIRE_WHEEL_TESTS: '1'", smoke)
        self.assertEqual(1, assets_job.count("uv build"))
        self.assertIn(
            'uv build --build-constraints packaging/build-constraints.txt -o "$RUNNER_TEMP/dist" .', assets_job
        )
        # Nenhuma outra instalação do wheel fora do próprio smoke.
        self.assertNotIn("uv pip install", assets_job)
        self.assertNotIn("GB_TEST_WHEEL_PYTHON", assets_job)
        order = [
            assets_job.index('sha256sum "$SDIST_NAME" "$WHEEL_NAME"'),
            assets_job.index("test_wheel_install.py"),
            assets_job.index('sha256sum -c "$RUNNER_TEMP/dist.sha256"'),
            assets_job.index("actions/attest-build-provenance@"),
            assets_job.index("https://uploads.github.com/"),
        ]
        self.assertEqual(sorted(order), order)
        # Atesta só os dois arquivos conferidos, pelos sha256 gravados: um glob da pasta de saída do build
        # pegaria também o `.gitignore` que o `uv build` grava lá.
        self.assertIn("subject-checksums: ${{ runner.temp }}/dist.sha256", assets_job)
        self.assertNotIn("subject-path", assets_job)
        self.assertIn('for name in "$SDIST_NAME" "$WHEEL_NAME"', assets_job)
        self.assertIn('--data-binary "@$RUNNER_TEMP/dist/$name"', assets_job)


@unittest.skipIf(os.name == "nt", "os blocos run: do release rodam no bash do runner Linux")
class ReleaseWorkflowSimulationTests(unittest.TestCase):
    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gb-release-sim-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)

    def each_shell(self):
        shells = _shells()
        self.assertTrue(shells, "sem bash para executar os passos")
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
        names = [step.name for step in steps["release"] + steps["assets"]]
        for name in (*NOT_SIMULATED, BUILD_STEP, UPLOAD_STEP, VERIFY_STEP, PUBLISH_STEP):
            self.assertIn(name, names)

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
            (create,) = run.calls("create")
            self.assertIn("--draft", create["argv"])
            self.assertIn("--verify-tag", create["argv"])
            self.assertNotIn("--prerelease", create["argv"])
            self.assertEqual(1, len(run.calls("edit")))
            self.assert_no_upload_to_a_published_release(run)

    def test_a_prerelease_version_cannot_pass_the_real_version_gate(self):
        """O preflight e o `bump_version` de verdade recusam versão com sufixo: pré-lançamento não publica."""
        tag_version = "2.7.0-rc.1"
        bump = subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "bump_version.py"), tag_version, "--check"],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(2, bump.returncode, bump.stdout + bump.stderr)
        self.assertIn("versão inválida", bump.stderr)
        shell = shutil.which("bash")
        if not shell:
            self.skipTest("bash ausente no PATH")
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
        self.assertIn("PREFLIGHT FALHOU: versão coerente", preflight.stderr)

    def test_prerelease_tag_is_created_as_a_draft_prerelease(self):
        # Defesa em profundidade: se o preflight deixasse passar uma versão com sufixo, a release sairia marcada
        # como pré-lançamento (e o job pypi não roda: ver `stable` em test_pypi_publish).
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
            self.assertTrue(release["draft"], "release ficou pública sem os arquivos")
            self.assertEqual([sdist], release["assets"])
            self.assertEqual([], run.calls("edit"))
            self.assertEqual([], run.calls("download"))

    def test_rerun_after_a_failed_upload_publishes_without_a_second_release(self):
        for run in self.each_shell():
            run.set_fail_upload(_names(VERSION)[1])
            self.assertFalse(run.workflow())
            run.set_fail_upload(None)
            self.assertTrue(run.workflow(), run.results)
            self.assertIn("reaproveitado", run.output("Create or reuse the draft release"))
            (release,) = run.gh_state()["releases"]
            self.assertFalse(release["draft"])
            self.assertEqual(run.files(), run.assets(release))
            self.assertEqual(1, len(run.calls("create")))
            self.assertEqual(1, len(run.calls("edit")))
            # O sdist íntegro fica no rascunho e só o wheel é reenviado.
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
            self.assertIn("já estava publicada", run.output(PUBLISH_STEP))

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
            self.assertIn("não são os testados e atestados", output)
            self.assertIn("nada foi alterado", output)
            self.assertNotIn("apague", output)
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
            # O erro diz o que fazer: tirar o arquivo a mais do rascunho e rodar de novo.
            output = run.output(VERIFY_STEP)
            self.assertIn("remova apenas anexos extras ou divergentes", output)
            self.assertIn("rode este workflow de novo", output)
            self.assertTrue(run.gh_state()["releases"][0]["draft"])
            self.assertEqual([], run.calls("edit"))

    def test_extra_asset_named_after_the_sdist_does_not_count_as_the_sdist(self):
        for run in self.each_shell():
            sdist, wheel = _names(VERSION)
            run.seed(draft=True, assets={f"{sdist}.bak": b"x\n"})
            self.assertFalse(run.workflow())
            self.assertEqual(VERIFY_STEP, run.failed_step())
            # O nome é comparado inteiro: o anexo extra não dispensa o envio do sdist.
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

    def test_main_rewritten_after_the_download_stops_before_the_release_is_published(self):
        for run in self.each_shell():
            save_state(run.state, {**run.gh_state(), "after_download": "main"})
            self.assertFalse(run.workflow())
            self.assertEqual(PUBLISH_STEP, run.failed_step(), run.results)
            self.assertIn("não está na main", run.output(PUBLISH_STEP))
            self.assertEqual([], run.calls("edit"))
            self.assertTrue(run.gh_state()["releases"][0]["draft"])

    def test_a_rerun_of_the_assets_job_rechecks_main_before_touching_the_draft(self):
        for run in self.each_shell():
            sdist, _wheel = _names(VERSION)
            run.seed(draft=True, assets={sdist: run.files()[sdist]})
            save_state(run.state, {**run.gh_state(), "compare": "diverged"})
            self.assertFalse(run.workflow())
            self.assertEqual("Read the release state", run.failed_step(), run.results)
            self.assertEqual([], run.calls("upload"))
            self.assertEqual([], run.calls("edit"))

    def test_an_older_commit_of_main_still_publishes(self):
        for run in self.each_shell():
            save_state(run.state, {**run.gh_state(), "compare": "behind"})
            self.assertTrue(run.workflow(), run.results)
            self.assertFalse(run.gh_state()["releases"][0]["draft"])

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
            # O anexo com o nome do wheel e outro digest para já no envio, com o passo de recuperação.
            self.assertEqual(UPLOAD_STEP, run.failed_step())
            self.assertIn("remova só o anexo " + _names(VERSION)[1], run.output(UPLOAD_STEP))
            self.assertEqual(original, run.assets(run.gh_state()["releases"][0]))
            self.assertEqual([], run.calls("upload"))
            self.assertEqual([], run.calls("edit"))

    def test_a_partially_uploaded_asset_is_not_skipped_by_its_name_on_a_rerun(self):
        for run in self.each_shell():
            sdist, wheel = _names(VERSION)
            run.seed(draft=True, assets={sdist: run.files()[sdist], wheel: b"wheel by"})
            self.assertFalse(run.workflow())
            self.assertEqual(UPLOAD_STEP, run.failed_step())
            output = run.output(UPLOAD_STEP)
            self.assertIn(wheel, output)
            self.assertIn("rode este workflow de novo", output)
            self.assertEqual([], run.calls("upload"))
            # Feita a recuperação indicada (só o anexo incompleto sai do rascunho), a reexecução envia e publica.
            state = run.gh_state()
            state["releases"][0]["assets"].remove(wheel)
            save_state(run.state, state)
            self.assertTrue(run.workflow(), run.results)
            (release,) = run.gh_state()["releases"]
            self.assertFalse(release["draft"])
            self.assertEqual(run.files(), run.assets(release))

    def test_an_asset_without_a_digest_is_not_skipped_by_its_name(self):
        for run in self.each_shell():
            sdist, _wheel = _names(VERSION)
            run.seed(draft=True, assets={sdist: run.files()[sdist]})
            save_state(run.state, {**run.gh_state(), "missing_digest": [sdist]})
            self.assertFalse(run.workflow())
            self.assertEqual(UPLOAD_STEP, run.failed_step())
            self.assertIn("missing", run.output(UPLOAD_STEP))
            self.assertEqual([], run.calls("upload"))

    def test_build_with_unexpected_files_stops_before_any_upload(self):
        for run in self.each_shell():
            built = {**run.files(), "getbrolls-0.0.1-py3-none-any.whl": b"old\n"}
            self.assertFalse(run.workflow(built))
            self.assertEqual("Check the built files and record their SHA-256", run.failed_step())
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
                "GH_TOKEN": "token-de-teste",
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
            self.assertIn("não conferidos", done.stderr)
            self.assertEqual([], run.calls("edit"))
            self.assertTrue(run.gh_state()["releases"][0]["draft"])

    def test_create_step_runs_on_bash_3_without_prerelease(self):
        old = [shell for shell in _shells() if _bash_major(shell) < BASH_WITH_SAFE_EMPTY_ARRAYS]
        if not old:
            self.skipTest("sem bash 3.x nesta máquina (o /bin/bash do macOS é 3.2)")
        run = Run(self.tmp, old[0])
        self.assertTrue(run.workflow(), run.results)
        self.assertNotIn("unbound variable", "".join(output for *_rest, output in run.results))
        self.assertEqual(1, len(run.calls("create")))


def _git(cwd: Path, *args: str) -> str:
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(cwd),
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "reviewer",
        "GIT_AUTHOR_EMAIL": "reviewer@example.invalid",
        "GIT_COMMITTER_NAME": "reviewer",
        "GIT_COMMITTER_EMAIL": "reviewer@example.invalid",
    }
    done = subprocess.run(
        ["git", "-c", "init.defaultBranch=main", *args],
        cwd=cwd,
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=env,
        timeout=60,
        check=True,
    )
    return done.stdout.strip()


def _evaluate_condition(condition: str, context: dict[str, str]) -> bool:
    """Um `if:` de job no único formato que o workflow usa: `${{ a == 'x' && b == 'y' }}`, avaliado como o runner."""
    found = re.fullmatch(r"\$\{\{\s*(.+?)\s*\}\}", condition)
    assert found is not None, condition
    result = True
    for clause in found.group(1).split("&&"):
        comparison = re.fullmatch(r"\s*([a-z_.]+) == '([^']*)'\s*", clause)
        assert comparison is not None, clause  # outro operador exigiria outro avaliador
        result = result and context[comparison.group(1)] == comparison.group(2)
    return result


@unittest.skipUnless(shutil.which("git"), "git ausente")
@unittest.skipIf(os.name == "nt", "os blocos run: do release rodam no bash do runner Linux")
class ReleaseOriginGuardTests(unittest.TestCase):
    """A guarda do job release, de verdade, num clone de um remoto git local com `main` e um ramo sem revisão."""

    def setUp(self):
        self.tmp = Path(tempfile.mkdtemp(prefix="gb-release-guard-"))
        self.addCleanup(shutil.rmtree, self.tmp, True)
        work = self.tmp / "work"
        work.mkdir()
        # O nome da branch é dado aqui, sem depender do `init.defaultBranch` nem do `git switch` da versão instalada.
        _git(work, "init", "-q")
        _git(work, "symbolic-ref", "HEAD", "refs/heads/main")
        _git(work, "commit", "-q", "--allow-empty", "-m", "base")
        self.base = _git(work, "rev-parse", "HEAD")
        _git(work, "checkout", "-q", "-b", "side")
        _git(work, "commit", "-q", "--allow-empty", "-m", "unmerged")
        self.side = _git(work, "rev-parse", "HEAD")
        _git(work, "checkout", "-q", "main")
        self.assertEqual("main", _git(work, "rev-parse", "--abbrev-ref", "HEAD"))
        self.remote = self.tmp / "remote.git"
        _git(self.tmp, "clone", "-q", "--bare", str(work), str(self.remote))
        self.work = work
        # O checkout do job: um clone cuja `origin/main` local ainda é a do momento do clone.
        self.checkout = self.tmp / "checkout"
        _git(self.tmp, "clone", "-q", str(self.remote), str(self.checkout))

    def guard(self, sha: str, repository: str = CANONICAL) -> subprocess.CompletedProcess:
        (step,) = (step for step in workflow_steps(WORKFLOW)["release"] if step.name == GUARD_STEP)
        return subprocess.run(
            [shutil.which("bash") or "/bin/bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", step.run],
            cwd=self.checkout,
            capture_output=True,
            text=True,
            encoding="utf-8",
            env={
                "PATH": os.environ.get("PATH", ""),
                "HOME": str(self.tmp),
                "GIT_CONFIG_NOSYSTEM": "1",
                "GITHUB_REPOSITORY": repository,
                "GITHUB_SHA": sha,
                "GITHUB_REF_NAME": "v9.9.9",
            },
            timeout=60,
            check=False,
        )

    def test_a_tag_on_a_commit_of_main_passes(self):
        done = self.guard(self.base)
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)

    def test_an_older_commit_still_reachable_from_main_passes_after_main_moved_on(self):
        # Igualdade com a ponta da main não bastaria: o commit da tag é um ancestral, não a ponta.
        _git(self.work, "commit", "-q", "--allow-empty", "-m", "later")
        _git(self.work, "push", "-q", str(self.remote), "main")
        self.assertNotEqual(self.base, _git(self.remote, "rev-parse", "refs/heads/main"))
        done = self.guard(self.base)
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)

    def test_a_commit_that_is_not_an_ancestor_of_main_is_refused_after_main_moved_on(self):
        _git(self.work, "commit", "-q", "--allow-empty", "-m", "later")
        _git(self.work, "push", "-q", str(self.remote), "main")
        done = self.guard(self.side)
        self.assertNotEqual(0, done.returncode)
        self.assertIn(self.side, done.stderr)

    def test_a_tag_on_a_commit_outside_main_is_refused(self):
        done = self.guard(self.side)
        self.assertNotEqual(0, done.returncode)
        self.assertIn(self.side, done.stderr)

    def test_any_other_repository_is_refused_before_touching_git(self):
        self.remote.rename(self.tmp / "gone.git")
        done = self.guard(self.base, repository="someone/get-brolls")
        self.assertNotEqual(0, done.returncode)
        self.assertIn("someone/get-brolls", done.stderr)

    def test_main_is_fetched_from_the_remote_instead_of_trusting_the_checkout(self):
        _git(self.work, "merge", "-q", "--ff-only", "side")
        _git(self.work, "push", "-q", str(self.remote), "main")
        done = self.guard(self.side)
        self.assertEqual(0, done.returncode, done.stdout + done.stderr)

    def test_the_guard_runs_first_on_a_full_history_checkout(self):
        steps = workflow_steps(WORKFLOW)["release"]
        names = [step.name for step in steps]
        self.assertEqual(1, names.index(GUARD_STEP), names)
        self.assertEqual("0", steps[0].with_.get("fetch-depth"))
        self.assertIn("git fetch --no-tags origin +refs/heads/main:refs/remotes/origin/main", steps[1].run)

    def test_the_guard_describes_only_what_it_checks(self):
        # Repositório e ancestralidade na main; quem pode criar a tag e aprovar o ambiente fica nas regras do
        # repositório, não nesta verificação.
        (step,) = (step for step in workflow_steps(WORKFLOW)["release"] if step.name == GUARD_STEP)
        self.assertIn("ancestral", step.run)
        self.assertNotRegex(step.run, r"(?i)revisad|mergead|review|procedência garantida")
        self.assertIn("não prova", step.run)

    def test_the_pypi_job_also_requires_the_canonical_repository(self):
        job = WORKFLOW.read_text(encoding="utf-8").split("\n  pypi:\n", 1)[1]
        self.assertIn(f"github.repository == '{CANONICAL}'", job.split("    steps:\n", 1)[0])

    def test_the_pypi_job_condition_as_a_truth_table(self):
        job = WORKFLOW.read_text(encoding="utf-8").split("\n  pypi:\n", 1)[1].split("    steps:\n", 1)[0]
        (condition,) = re.findall(r"(?m)^    if: (.+)$", job)
        cases = {
            (CANONICAL, "true"): True,
            (CANONICAL, "false"): False,
            (CANONICAL, ""): False,
            ("someone/get-brolls", "true"): False,
            (f"{CANONICAL}-fork", "true"): False,
            ("someone/get-brolls", "false"): False,
        }
        for (repository, stable), expected in cases.items():
            context = {"github.repository": repository, "needs.release.outputs.stable": stable}
            with self.subTest(repository=repository, stable=stable):
                self.assertEqual(expected, _evaluate_condition(condition, context))


if __name__ == "__main__":
    unittest.main()
