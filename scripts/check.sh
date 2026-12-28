#!/usr/bin/env bash
# The same quality checks that CI runs in the `quality` job, to run before a commit.
# Install the tools once: python3 -m pip install -r requirements-dev.txt
set -euo pipefail

cd "$(dirname "$0")/.."

# What is checked: the id of the git tree, or nothing when there is something uncommitted.
content() {
  if [ -z "$(git status --porcelain)" ]; then git rev-parse 'HEAD^{tree}'; fi
}
CHECKED="$(content)"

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

echo "==> unittest"
python3 -m unittest discover -s tests

# The receipt that `scripts/pre-push.sh` asks for, only for committed content that did not change during the run.
if [ -n "$CHECKED" ] && [ "$CHECKED" = "$(content)" ]; then
  RECEIPTS="$(git rev-parse --git-common-dir)/getbrolls-checked"
  mkdir -p "$RECEIPTS"
  python3 --version >"$RECEIPTS/$CHECKED"
fi

echo "OK"
