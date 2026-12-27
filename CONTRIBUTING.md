---
type: documentation
status: current
created: 2026-09-15
updated: 2026-12-15
tags: [get-brolls, documentation]
---

# Contributing

Read [AGENTS](AGENTS.md) before you change the code and [GUIDE](docs/GUIDE.md#installation) to set up the dependencies. The YouTube flow without an API key and the two-channel Instagram process are part of the product contract. Participation follows the [Code of conduct](CODE_OF_CONDUCT.md).

## Changes

Describe the problem, the resulting behavior and the validation you did. For bugs, reproduce the failure and add a relevant regression test. Update the reference of the route you change. Commands of the same project must run one at a time. Code, comments, docstrings and documentation are in English; [`docs/CODE_STYLE.md`](docs/CODE_STYLE.md) lists where Portuguese stays.

Automated tests use synthetic media and mocks, with no secrets or private content. Real platform runs stay outside the skill folder and record a technical result in [QUALITY](docs/QUALITY.md); a network failure must not be hidden by a fixture.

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

Changes to the visual review require checking approval/change request/suggestion, export/import, print and mobile width, according to the impact. Documentation-only changes must validate front matter, links and CLI examples, without repeating downloads needlessly. A change in the CLI contract (exit code, `error_code`, warning) or in a file format updates [`docs/CLI_CONTRACT.md`](docs/CLI_CONTRACT.md) or [`docs/SCHEMAS.md`](docs/SCHEMAS.md) in the same commit; `tests/test_cli_contract_doc.py` and `tests/test_schemas_doc.py` fail when the code and the document differ.

## Lint and type check

The code style (based on the Google Python Style Guide, adapted to this stack) and the items to check before you send a change are in [`docs/CODE_STYLE.md`](docs/CODE_STYLE.md).

`ruff`, `pyright`, `pylint` and `coverage` are the only development dependencies and are pinned in `requirements-dev.txt`; the CLI runtime still has no dependency at all. The first three are configured in `pyproject.toml`: `ruff` with ruff's own default set plus E, F, W, I, B, UP, ISC, ICN, G, LOG, PLE, ERA, RSE, C4, PIE, RET, FURB, PERF, TC, A, N, DTZ, SIM, RUF, BLE, PLW, PTH, S, T20, ARG, C90, PLC and PLR at 120 columns (`extend-select`: the full list, the deliberate exceptions and the reason for the `# noqa: TRY004` are in `[tool.ruff.lint]`), `pyright` in `basic` over `scripts/` and `tests/`, and `pylint` with the rules of `[tool.pylint]` (`tests/pylintrc` for the tests).

```sh
python3 -m pip install -r requirements-dev.txt
bash scripts/check.sh
```

`pyproject.toml` sets `py-version = "3.11"`, but `pylint` infers stdlib signatures from the interpreter that runs the lint, not from that field: for a change that touches platform-conditional code, also run `bash scripts/check.sh` under Python 3.11.

On Windows, `./scripts/check.ps1` runs the same checks. Both run, in order, `ruff check`, `ruff format --check`, `pyright`, `pylint scripts plugins/examples`, `pylint` on the tests (with `PYTHONPATH=scripts:tests` and `--rcfile tests/pylintrc`), `python3 scripts/gen_skill_mirror.py --check` (the mirror of the skill in `skills/get-brolls/SKILL.md` is generated from the root `SKILL.md`; never edit the mirror by hand), `python3 scripts/check_anchors.py` and the test suite.

On Windows, `ruff` does not apply EXE001/EXE002 (a shebang without the executable bit, and the opposite), and a new file enters git as `100644`. The suite checks this on all three systems (`tests/test_repository.py`), by the mode recorded in the index: a `.py` with `#!` on the first line needs `git update-index --chmod=+x <file>`, and one without a shebang needs `--chmod=-x`.

## Coverage

The coverage gate runs the whole suite under `coverage`, also measuring each CLI that the tests start as a subprocess, and fails when a target is not met, naming the file and the missing lines or branches:

```sh
python3 -m pip install -r requirements-dev.txt   # installs the pinned coverage
python3 scripts/check_coverage.py                 # --keep DIR saves the data and coverage.json
```

The targets are in one place only, `[tool.getbrolls.coverage]` in `pyproject.toml`, and apply without rounding: over the whole of `scripts/` (the package and the standalone scripts, such as `bump_version.py`), 95% of the lines and 90% of the branches; each file in `scripts/getbrolls/` (including `sdk/`), 90% and 85%; and the contract modules (`cli`, `runtime`, `errors`, `_paths`, `ledger`, `effects`, `logs`), 100% of the lines and branches. Exit 0 with everything met; 1 with a red suite or a missed target; 2 for an environment error (no `coverage`, invalid configuration, no data written).

Subprocess measurement depends on `COVERAGE_PROCESS_START` reaching the child: a test that builds a closed environment passes that variable on, like `hermetic_env()` in `tests/_golden.py` (it changes nothing in what the golden files record). Code that belongs only to another system (Windows or Linux branches) is tested by simulating the platform, as the tests of `serve`, `runtime` and `logs` do; use `# pragma: no cover` only where simulation is impossible, with the reason on the line. A coverage test checks behavior (output, exit code, file, log event); it never just runs the line.

## Dependencies

Review `requirements.txt` and `package-lock.json` together with dependency changes. `requirements.txt` has hashes (`setup` installs with `--require-hashes --only-binary :all:`) and is not edited by hand: change the pin in `requirements.in` and generate the file again, from the root, keeping the handwritten header (`uv` drops it): `sed '/^# This file was autogenerated/,$d' requirements.txt > header.tmp && uv pip compile --universal --generate-hashes --python-version 3.11 requirements.in -o requirements.txt -q && cat header.tmp requirements.txt > merged.tmp && mv merged.tmp requirements.txt && rm header.tmp`; with no pin changed, the result is identical to the versioned file. The venv's pip comes from `requirements-bootstrap.txt`: when you raise the version, copy the two sha256 values (wheel and sdist) from `https://pypi.org/pypi/pip/<version>/json`. The installers use the recorded set; do not update globally or put libraries into the repository. A dependency update requires a green suite and, when it affects acquisition, a real run of the matching route. `ruff`, `pylint` and `astroid` are raised by hand, together with a new baseline of the suppressions: a bump changes the lint rules (ruff's `extend-select` follows the default set, which grows in the 0.x minors). GitHub Actions are pinned by SHA.

## License

By sending a PR, you agree to license your contribution under [AGPL-3.0-only](LICENSE), as stated in [NOTICE](NOTICE). For the parts of the contribution covered by the [additional permission for plugins](PLUGIN_EXCEPTION.md), you also grant that permission under the terms of section 7 of the AGPL. The project does not require a separate contributor license agreement.

See the [trademark policy](TRADEMARKS.md) for the use of the names and the logo, and the [third-party notices](THIRD_PARTY_NOTICES.md) for the licenses of the dependencies.
