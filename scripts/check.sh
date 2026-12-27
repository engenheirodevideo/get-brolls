#!/usr/bin/env bash
# The same quality checks that CI runs in the `quality` job, to run before a commit.
# Install the tools once: python3 -m pip install -r requirements-dev.txt
set -euo pipefail

cd "$(dirname "$0")/.."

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

echo "==> gen_skill_mirror --check"
python3 scripts/gen_skill_mirror.py --check

echo "==> check_anchors"
python3 scripts/check_anchors.py

echo "==> unittest"
python3 -m unittest discover -s tests

echo "OK"
