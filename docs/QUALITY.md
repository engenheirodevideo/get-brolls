---
type: documentation
status: current
created: 2026-09-15
updated: 2026-12-28
tags: [get-brolls, quality, qa, evidence]
---

# Quality and evidence: GET B-ROLLS 2.6.7

This document says how the quality of the current version is checked: the automatic gates, the guarantees they cover, what they leave out and where the real runs are kept. A live result is a dated record, not a promise of future availability or an editorial approval.

## Automatic gates

The current version is measured by automatic gates, without an API key and, apart from the tests named under [Real runs](#real-runs), offline:

- **The whole suite on Python 3.11 and 3.14.** `python3 -m unittest discover -s tests`, with `GB_HOME` in a temporary folder. Both versions must pass before a push: `scripts/check.sh` runs `python3` and `python3.11` at the same time. CI runs the same suite on macOS, Windows and Linux, with Python 3.11, 3.13 and 3.14, following the matrix in `.github/workflows/test.yml`.
- **No test that never runs.** A test that does not apply to a system is skipped there. Each job of CI writes down which tests ran, and the job `every test runs` fails and names a test that every one of them skipped.
- **Lint and types at zero errors.** `ruff check`, `ruff format --check`, `pyright`, `pylint scripts plugins/examples` and `pylint tests` (rules in `tests/pylintrc`). `bash scripts/check.sh` runs all the checks.
- **Mirror and anchors.** `scripts/gen_skill_mirror.py --check` confirms that `skills/get-brolls/SKILL.md` mirrors the root `SKILL.md`, and `scripts/check_anchors.py` confirms that every anchor and relative link in the documents resolves.
- **The 2.5 golden.** `tests/test_golden_v25.py` repeats, byte for byte, the matrix of outputs recorded from 2.5; only the closed list of accepted differences passes. So people who do not migrate see no change outside that list.
- **Coverage of the strict modules.** `scripts/check_coverage.py` runs the suite under `coverage` and fails if any target of `[tool.getbrolls.coverage]` (in `pyproject.toml`) is missed, naming the file and the gap.

What the gates do not measure: source availability, Windows on a real machine (only the CI matrix) and the agent's behavior. The last one is covered by the blind tests below.

## Provenance guarantees

The suite proves the guards that prevent a collection without a human decision: `require_fetch` requires human approval, a checked signature and rights that are permitted, with evidence; `signature()` invalidates the review when the range or the context changes; `validate_manifest` limits the media paths in the manifest to `previews/` and `clips/`. No command fills in `rights.evidence` or `approval` without an explicit action by a person, and the library shared between projects answers with `rights_not_transferable: true`.

## Blind tests

The automated suite answers whether the program works; the **blind test** answers whether the skill delivers what it promises to a content creator. The method and the corpus of 16 cases are in [eval/README.md](../eval/README.md); the score per beat and the targets are in [eval/rubric.md](../eval/rubric.md). It is an editorial measurement, kept out of CI on purpose: it needs network, a session and agent time, and every report separates **environment** (URL down, session, quota) from **behavior** (stock nobody asked for, an invented license, approval by the agent itself).

Each run produces a report from [eval/runs/TEMPLATE.md](../eval/runs/TEMPLATE.md).

## Real runs

A run against a real source (YouTube, Instagram, TikTok, stock libraries) stays outside the default suite and outside the skill folder: it records the public URL, the version used, the result, the dimensions and duration, and the limits of the run. A dated run does not certify the whole platform or future versions, and a URL or session failure is not proof of permanent unavailability.

- **Tests with the network.** `tests/test_inspect_network.py` requests a real video from YouTube, with `GB_EVAL_NETWORK=1`; `tests/test_setup_real.py` installs from PyPI and npm, with `GB_REAL_SETUP_TESTS=1`. `scripts/check.sh` runs both before each push, in a step of their own (`python tests/run_suite.py network`), with the yt-dlp that this version installs. CI runs only the second one, on the three systems, because YouTube often refuses the addresses of its machines. Without the variables, the suite's yt-dlp is an offline substitute (`tests/_offline.py`).
- **`doctor --live`** makes limited searches and refreshes on the configured sources and may use quota; it does not test Instagram or TikTok capture.
- **Known limits.** The pacing and the batch cooldown of Instagram are covered only by mocks. Windows is exercised by the CI matrix, not by a real machine. Automatic discovery of the skill in new agent sessions depends on the installation of the receiving agent.

To repeat the local verification in the skill folder:

```sh
bash scripts/install.sh --check
python3 -m unittest discover -s tests -v
bash scripts/check.sh
```

In Windows PowerShell, use `scripts/install.ps1 -Check` and `python` instead of `python3`.
