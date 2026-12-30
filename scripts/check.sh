#!/usr/bin/env bash
# The same quality checks that CI runs in the `quality` job, and the suite on two versions of Python, to run before a
# commit. The suite runs on `python3` and, at the same time, on the oldest Python that the package accepts, with the
# coverage targets, as in CI. For a receipt, `python3` is the newest Python that CI uses.
# Install the tools once, for each Python: python3 -m pip install -r requirements-dev.txt
set -euo pipefail

cd "$(dirname "$0")/.."

# What is checked: the id of the git tree, or nothing when there is something uncommitted.
content() {
  if [ -z "$(git status --porcelain)" ]; then git rev-parse 'HEAD^{tree}'; fi
}
CHECKED="$(content)"

NEWEST="3.14"
case "$(python3 --version)" in
  "Python $NEWEST."*) ;;
  *)
    echo "==> python3 is $(python3 --version), not Python $NEWEST: this run leaves no receipt"
    CHECKED=""
    ;;
esac

OLDEST="python3.11"
if ! "$OLDEST" -c 'import coverage' >/dev/null 2>&1; then
  echo "==> $OLDEST with coverage is not on the PATH: the suite runs only on $(python3 --version), and this run leaves no receipt"
  echo "    install $OLDEST, then run: $OLDEST -m pip install -r requirements-dev.txt"
  OLDEST=""
  CHECKED=""
fi

# The suite in the background, if this script stops before it does.
COVERAGE=""
COVERAGE_LOG="$(mktemp)"
trap 'if [ -n "$COVERAGE" ]; then kill -- "-$COVERAGE" 2>/dev/null || true; fi; rm -f "$COVERAGE_LOG"' EXIT

echo "==> ruff check"
ruff check .

echo "==> ruff format --check"
ruff format --check .

# Both systems by name: without the option, pyright checks only the system it runs on.
echo "==> pyright (Linux)"
pyright --pythonplatform Linux

echo "==> pyright (Windows)"
pyright --pythonplatform Windows

echo "==> pylint"
pylint scripts plugins/examples

echo "==> pylint tests"
PYTHONPATH=scripts:tests pylint --rcfile tests/pylintrc tests

echo "==> gitleaks (every commit)"
if command -v gitleaks >/dev/null 2>&1; then
  gitleaks git --redact=100 --no-banner --log-opts="--remerge-diff HEAD" .
else
  CHECKED=""
  echo "    gitleaks is not installed here; the quality job of CI runs it"
fi

echo "==> gen_skill_mirror --check"
python3 scripts/gen_skill_mirror.py --check

echo "==> check_anchors"
python3 scripts/check_anchors.py

# First what depends on the network: a service that is down shows before the long suite.
echo "==> unittest (PyPI, npm and YouTube)"
python3 tests/run_suite.py network

if [ -n "$OLDEST" ]; then
  echo "==> unittest on $OLDEST with the coverage targets, in the background: its output comes after the next suite"
  set -m # a process group of its own, so that the trap reaches every process of that suite
  "$OLDEST" scripts/check_coverage.py >"$COVERAGE_LOG" 2>&1 </dev/null &
  COVERAGE=$!
  set +m
fi

echo "==> unittest"
FAILED=""
python3 -m unittest discover -s tests || FAILED="the suite on $(python3 --version)"
if [ -n "$COVERAGE" ]; then
  wait "$COVERAGE" || FAILED="${FAILED:+$FAILED, and }the suite on $OLDEST with the coverage targets"
  COVERAGE=""
  echo "==> unittest on $OLDEST with the coverage targets"
  cat "$COVERAGE_LOG"
fi
if [ -n "$FAILED" ]; then
  echo "FAILED: $FAILED" >&2
  exit 1
fi

# The receipt that `scripts/pre-push.sh` asks for, only for committed content that did not change during the run.
if [ -n "$CHECKED" ] && [ "$CHECKED" = "$(content)" ]; then
  RECEIPTS="$(git rev-parse --git-common-dir)/getbrolls-checked"
  mkdir -p "$RECEIPTS"
  { python3 --version && "$OLDEST" --version; } >"$RECEIPTS/$CHECKED"
  echo "OK"
else
  echo "OK, with no receipt: scripts/pre-push.sh needs committed content, gitleaks, Python $NEWEST as python3, and python3.11 with coverage"
fi
