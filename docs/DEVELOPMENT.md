---
type: documentation
status: current
created: 2026-12-27
updated: 2026-12-28
tags: [get-brolls, documentation]
---

# Development

How to change, test and check the code of GET B-ROLLS: for the maintainer, and for anyone who works on a fork. The repository does not take outside code; [CONTRIBUTING](../CONTRIBUTING.md) says what is welcome.

Read [AGENTS](../AGENTS.md) before you change the code and [GUIDE](GUIDE.md#installation) to set up the dependencies. The YouTube flow without an API key and the two-channel Instagram process are part of the product contract. Participation follows the [Code of conduct](../CODE_OF_CONDUCT.md).

## Changes

Describe the problem, the resulting behavior and the validation you did. For bugs, reproduce the failure and add a relevant regression test. Update the reference of the route you change. Commands of the same project must run one at a time. Code, comments, docstrings and documentation are in English; [`CODE_STYLE.md`](CODE_STYLE.md) lists where Portuguese stays.

Automated tests use synthetic media and mocks, with no secrets or private content. Real platform runs stay outside the skill folder and record a technical result in [QUALITY](QUALITY.md); a network failure must not be hidden by a fixture.

```sh
python3 -m unittest discover -s tests -v
python3 scripts/gb.py doctor
```

In the checkout, `python3 scripts/gb.py` is the command; in the installed package (`uv tool install` or `pipx install`) it is `getbrolls`, with the same subcommands. Developers work in the checkout.

To run a single test file, use the same `discover` with `-p`:
`python3 -m unittest discover -s tests -p "test_x.py"`. The form
`python3 -m unittest tests.test_x` fails at import (`_isolation`), because the
modules in `tests/` import each other by name, with `tests/` in `sys.path`,
which is what `discover -s tests` does.

Changes to the visual review require checking approval/change request/suggestion, export/import, print and mobile width, according to the impact. Documentation-only changes must validate front matter, links and CLI examples, without repeating downloads needlessly. A change in the CLI contract (exit code, `error_code`, warning) or in a file format updates [`CLI_CONTRACT.md`](CLI_CONTRACT.md) or [`SCHEMAS.md`](SCHEMAS.md) in the same commit; `tests/test_cli_contract_doc.py` and `tests/test_schemas_doc.py` fail when the code and the document differ.

## Lint and type check

The code style (based on the Google Python Style Guide, adapted to this stack) and the items to check before a change goes in are in [`CODE_STYLE.md`](CODE_STYLE.md).

`ruff`, `pyright`, `pylint` (with `astroid`) and `coverage` are the only development dependencies and are pinned in `requirements-dev.txt`; the CLI runtime still has no dependency at all. The first three are configured in `pyproject.toml`: `ruff` with ruff's own default set plus E, F, W, I, B, UP, ISC, ICN, G, LOG, PLE, ERA, RSE, C4, PIE, RET, FURB, PERF, TC, A, N, DTZ, SIM, RUF, BLE, PLW, PTH, S, T20, ARG, C90, PLC and PLR at 120 columns (`extend-select`: the full list, the deliberate exceptions and the reason for the `# noqa: TRY004` are in `[tool.ruff.lint]`), `pyright` in `basic` over `scripts/`, `tests/` and `plugins/examples/`, and `pylint` with the rules of `[tool.pylint]` (`tests/pylintrc` for the tests).

```sh
python3 -m pip install -r requirements-dev.txt
bash scripts/check.sh
```

`pyproject.toml` sets `py-version = "3.11"`, but `pylint` infers stdlib signatures from the interpreter that runs the lint, not from that field: for a change that touches platform-conditional code, also run `bash scripts/check.sh` under Python 3.11.

On Windows, `./scripts/check.ps1` runs the same checks. Both run, in order, `ruff check`, `ruff format --check`, `pyright` for Linux and for Windows, `pylint scripts plugins/examples`, `pylint` on the tests (with `PYTHONPATH=scripts:tests` and `--rcfile tests/pylintrc`), gitleaks over every commit if it is installed (the `quality` job of CI always runs it; a value in a test that only looks like a key goes through `joined` of `tests/_fake_secrets.py`), `python3 scripts/gen_skill_mirror.py --check` (the mirror of the skill in `skills/get-brolls/SKILL.md` is generated from the root `SKILL.md`; never edit the mirror by hand), `python3 scripts/check_anchors.py`, the tests that ask YouTube, PyPI and npm for real (they need the network) and the test suite.

`check.sh` runs the suite twice, at the same time: on `python3`, and on `python3.11`, the oldest version that the package accepts, under the [coverage targets](#coverage), as CI does. For that, keep a `python3.11` with the packages of `requirements-dev.txt` on the `PATH`, and Python 3.14, the newest version of CI, as `python3`. Without one of them, the script says so, runs everything else and leaves no receipt for the push hook below. `check.ps1` runs the suite on one Python only and never leaves a receipt.

No commit leaves the machine unchecked: `scripts/pre-push.sh` is a git hook that refuses a push when gitleaks finds something, when `check.sh` did not leave a receipt for that exact content (it passed on both versions of Python, with nothing uncommitted), or when a new commit has a machine path or a word of the private list of the machine (`info/private-words` in the git folder). Install it once per clone:

```sh
install -m 755 scripts/pre-push.sh "$(git rev-parse --git-common-dir)/hooks/pre-push"
```

On Windows, `ruff` does not apply EXE001/EXE002 (a shebang without the executable bit, and the opposite), and a new file enters git as `100644`. The suite checks this on all three systems (`tests/test_repository.py`), by the mode recorded in the index: a `.py` with `#!` on the first line needs `git update-index --chmod=+x <file>`, and one without a shebang needs `--chmod=-x`.

`tests/test_storyboard_browser.py` opens the Storyboard in an installed Chrome, Chromium or Edge, headless, and clicks through it. Without a browser it is skipped. `GB_TEST_BROWSER` points to another executable, and `GB_REQUIRE_BROWSER_TESTS=1` turns the skip into a failure, as one CI job does.

Some tests run the real `yt-dlp` and `uvx`, and are skipped when these are not on the `PATH`. CI runs the suite through `python tests/run_suite.py run REPORT.json`, which is `python -m unittest discover -s tests -v` plus the list of what ran, and its last job, `every test runs`, fails when no job ran a test. An exception goes in `ONLY_BEFORE_A_PUSH`, in `tests/run_suite.py`, with the reason.

When the recorded output of the CLI or the page changes on purpose, record it again with `GB_UPDATE_GOLDEN=1 python3 -m unittest discover -s tests -p test_golden_v25.py` and read the difference: `fluxo/doctor.json` (key of the venv) and the clip hash in `fluxo/fetch.json` depend on the machine and go back to what they were. A difference against v2.5.0 also needs its item in `accepted.json`.

## Coverage

The coverage gate runs the whole suite under `coverage`, also measuring each CLI that the tests start as a subprocess, and fails when a target is not met, naming the file and the missing lines or branches:

```sh
python3 -m pip install -r requirements-dev.txt   # installs the pinned coverage
python3 scripts/check_coverage.py                 # --keep DIR saves the data and coverage.json
```

The targets are in one place only, `[tool.getbrolls.coverage]` in `pyproject.toml`, and apply without rounding: over the whole of `scripts/` (the package and the standalone scripts, such as `bump_version.py`), 95% of the lines and 90% of the branches; each file in `scripts/getbrolls/` (including `sdk/`), 90% and 85%; and the contract modules listed there in `strict_files`, 100% of the lines and branches. Exit 0 with everything met; 1 with a red suite or a missed target; 2 for an environment error (no `coverage`, invalid configuration, no data written).

Subprocess measurement depends on `COVERAGE_PROCESS_START` reaching the child: a test that builds a closed environment passes that variable on, like `hermetic_env()` in `tests/_golden.py` (it changes nothing in what the golden files record). Code that belongs only to another system (Windows or Linux branches) is tested by simulating the platform, as the tests of `serve`, `runtime` and `logs` do; use `# pragma: no cover` only where simulation is impossible, with the reason on the line. A coverage test checks behavior (output, exit code, file, log event); it never just runs the line.

## Dependencies

Review `requirements.txt` and `assets/playwright/package-lock.json` together with dependency changes. `requirements.txt` has hashes (`setup` installs with `--require-hashes --only-binary :all:`) and is not edited by hand: change the pin in `requirements.in` and generate the file again, from the root, keeping the handwritten header (`uv` drops it): `sed '/^# This file was autogenerated/,$d' requirements.txt > header.tmp && uv pip compile --universal --generate-hashes --python-version 3.11 requirements.in -o requirements.txt -q && cat header.tmp requirements.txt > merged.tmp && mv merged.tmp requirements.txt && rm header.tmp`; with no pin changed, the result is identical to the versioned file. The venv's pip comes from `requirements-bootstrap.txt`: when you raise the version, copy the two sha256 values (wheel and sdist) from `https://pypi.org/pypi/pip/<version>/json`. The installers use the recorded set; do not update globally or put libraries into the repository. A dependency update requires a green suite and, when it affects acquisition, a real run of the matching route. `ruff`, `pylint` and `astroid` are raised by hand, together with a new baseline of the suppressions: a bump changes the lint rules (ruff's `extend-select` follows the default set, which grows in the 0.x minors). GitHub Actions are pinned by SHA, and the gitleaks of the `quality` job by version and sha256 (from the checksums file of its release). The tools that build the sdist and the wheel are pinned by version and sha256 in `packaging/build-constraints.txt` (its first lines have the command that renews it), and `test.yml` and `release.yml` install the same exact version of `uv`; both are raised by hand.

Once a week the workflow `pins.yml` runs `python3 scripts/check_pins.py`, which also runs here and needs the network. It asks [OSV](https://osv.dev) about every version pinned in the requirements files, the build tools, the npm lock and the workflows (`uv`), asks [GitHub](https://github.com/advisories?query=ecosystem%3Aactions) about the Actions (the gitleaks binary is not included), and fails when one has a published advisory or when the pinned `yt-dlp` is more than 60 days behind the newest release. No merge waits for it. When it fails, raise the version that it names, as described above.
