#!/usr/bin/env bash
# Release check, local or in CI: runs the same steps against the working tree
# or against a specific commit (--ref), so that the content checked is exactly
# the content of the commit.
# Usage: bash scripts/preflight.sh [--ref <commit-ish>] [--version X.Y.Z]
#
# Without --ref, it runs against the working tree. With --ref, it resolves the
# ref to a full commit, makes a local clone (`git clone --no-hardlinks`) and
# checks that commit out in a temporary folder, and runs the steps there. The
# check is then about what the tag points to (with the full history and `.git`),
# not about the local HEAD. It installs nothing and does not touch the network.
#
# The suite runs on one Python, the `python3` of the PATH. The other versions are the job of `scripts/check.sh`, before
# the push, and of the Tests workflow, which the release waits for.
set -euo pipefail

REPO_ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$REPO_ROOT"

REF=""
VERSION=""

while [ $# -gt 0 ]; do
  case "$1" in
    --ref)
      REF="${2:-}"
      if [ -z "$REF" ]; then
        echo "preflight: --ref needs a value" >&2
        exit 1
      fi
      shift 2
      ;;
    --version)
      VERSION="${2:-}"
      if [ -z "$VERSION" ]; then
        echo "preflight: --version needs a value" >&2
        exit 1
      fi
      shift 2
      ;;
    *)
      echo "usage: bash scripts/preflight.sh [--ref <commit-ish>] [--version X.Y.Z]" >&2
      exit 1
      ;;
  esac
done

WORKDIR="$REPO_ROOT"
CLEANUP_DIR=""

if [ -n "$REF" ]; then
  RESOLVED_REF="$(git -C "$REPO_ROOT" rev-parse --verify "${REF}^{commit}" 2>/dev/null)" || {
    echo "preflight: --ref \"$REF\" does not resolve to a commit" >&2
    exit 1
  }
  TMP_DIR="$(mktemp -d)"
  CLEANUP_DIR="$TMP_DIR"
  trap 'rm -rf "$CLEANUP_DIR"' EXIT
  git clone -q --no-hardlinks "$REPO_ROOT" "$TMP_DIR/repo"
  git -C "$TMP_DIR/repo" checkout -q --detach "$RESOLVED_REF"
  WORKDIR="$TMP_DIR/repo"
fi

cd "$WORKDIR"
export PYTHONPATH="tests"

read_init_version() {
  python3 - <<'PY'
import re
import sys
from pathlib import Path

path = Path("scripts/getbrolls/__init__.py")
if not path.is_file():
  sys.exit("preflight: scripts/getbrolls/__init__.py does not exist")
source = path.read_text(encoding="utf-8")
found = re.search(r'__version__\s*=\s*"([^"]+)"', source)
if not found:
  sys.exit("preflight: __version__ not found in scripts/getbrolls/__init__.py")
print(found.group(1))
PY
}

INIT_VERSION="$(read_init_version)"

if [ -z "$VERSION" ]; then
  VERSION="$INIT_VERSION"
fi

REF_LABEL="${REF:-worktree}"

fail() {
  echo "PREFLIGHT FAILED: $1" >&2
  exit 1
}

echo "==> 1/6 version coherence"
if [ ! -f "tests/test_version_coherence.py" ]; then
  fail "version coherence (tests/test_version_coherence.py does not exist yet)"
fi
if [ ! -f "scripts/bump_version.py" ]; then
  fail "version coherence (scripts/bump_version.py does not exist yet)"
fi
python3 -m unittest tests.test_version_coherence || fail "version coherence (tests.test_version_coherence)"
if [ "$INIT_VERSION" != "$VERSION" ]; then
  fail "version coherence (--version $VERSION != __version__ $INIT_VERSION)"
fi

echo "==> 2/6 frontmatter"
python3 - <<'PY' || fail "frontmatter"
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(".").resolve()
tracked = (
    subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, check=True, capture_output=True)
    .stdout.decode("utf-8")
    .split("\0")
)

try:
    import yaml

    mode = "PyYAML"
except ImportError:
    yaml = None
    mode = "syntax only (without PyYAML)"

print(f"    mode: {mode}")

FRONT_RE = re.compile(r"\A---\n(.*?)\n---\n", re.DOTALL)
problems = []

for path in tracked:
    if not path.endswith(".md"):
        continue
    file_path = ROOT / path
    if not file_path.is_file():
        continue
    text = file_path.read_text(encoding="utf-8", errors="replace")
    match = FRONT_RE.match(text)
    if not match:
        continue
    block = match.group(1)
    if yaml is not None:
        try:
            yaml.safe_load(block)
        except yaml.YAMLError as exc:
            problems.append(f"{path}: {exc}")
        continue
    # Without PyYAML: the same syntax rule as tests/test_skill_mirror.py. Every
    # top-level value with `: ` or ` #` must be in quotes, and open quotes must
    # close on the same line. A "flow" list or map (`tags: [a, b]`,
    # `meta: {a: 1}`) is accepted when it opens and closes on the same line:
    # it cannot be mistaken for a loose YAML mapping.
    for line in block.splitlines():
        if not line or line.startswith((" ", "\t")) or ":" not in line:
            continue
        key, value = line.split(":", 1)
        value = value.strip()
        if not value:
            continue
        if value[0] in "'\"":
            if value[-1] != value[0]:
                problems.append(f"{path}: unclosed quotes in {key}")
            continue
        if value[0] in "[{":
            closing = "]" if value[0] == "[" else "}"
            if value[-1] != closing:
                problems.append(f"{path}: {key} opens {value[0]!r} and does not close it on the same line")
            continue
        if ": " in value or " #" in value or value[0] in "&*!|>%@`":
            problems.append(f"{path}: unquoted value in {key}")

if problems:
    for problem in problems:
        print(problem, file=sys.stderr)
    sys.exit(1)
PY

echo "==> 3/6 tracked entries"
python3 -m unittest tests.test_repository.RepositoryDocumentationTests.test_tracked_top_level_entries_are_known \
  || fail "tracked entries (test_tracked_top_level_entries_are_known)"

echo "==> 4/6 skill mirror"
python3 scripts/gen_skill_mirror.py --check || fail "skill mirror (gen_skill_mirror.py --check)"

echo "==> 5/6 anchors"
python3 scripts/check_anchors.py || fail "anchors (check_anchors.py)"

echo "==> 6/6 suite"
# Offline for uv too: the wheel test builds only when the build tools are already in its cache.
UV_OFFLINE=1 python3 -m unittest discover -s tests || fail "suite (unittest discover -s tests)"

echo "PREFLIGHT OK $VERSION $REF_LABEL"
