#!/usr/bin/env bash
# Thin wrapper: checks the system and calls `gb.py setup`, which installs in $GB_HOME/runtime/<version>/
# (or GB_RUNTIME_DIR).
# Dependencies are installed from PyPI/npm on the recipient's computer, never vendored; `setup` installs the
# Python ones with --require-hashes (every file must match a sha256 listed in the requirements files).
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
case "${1:-}" in ''|--check) ;; *) printf 'Usage: bash scripts/install.sh [--check]\n'; exit 2;; esac
# Python comes first: below 3.11 getbrolls cannot even be imported, so this exits with 4 (prerequisite)
# and a readable message.
if command -v python3 >/dev/null 2>&1 \
  && ! python3 -c 'import sys; sys.exit(0 if sys.version_info >= (3, 11) else 1)' 2>/dev/null; then
  python_version="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || printf '?')"
  printf 'getbrolls needs Python 3.11 or newer; you have %s.\n' "$python_version" >&2
  exit 4
fi
# `setup` refuses a Python above the range of the package (requires-python in pyproject.toml): say so here, before it.
if command -v python3 >/dev/null 2>&1 \
  && ! python3 -c 'import sys; sys.exit(0 if sys.version_info < (3, 15) else 1)' 2>/dev/null; then
  python_version="$(python3 -c 'import sys; print("%d.%d" % sys.version_info[:2])' 2>/dev/null || printf '?')"
  printf 'getbrolls runs on Python 3.11 to 3.14; you have %s. Put a python3 in that range first on the PATH and try again.\n' "$python_version" >&2
  exit 4
fi
missing=0
for tool in python3 ffmpeg ffprobe curl bash awk node npm npx; do
  if ! command -v "$tool" >/dev/null 2>&1; then
    printf 'MISSING: %s\n' "$tool"; missing=1
  fi
done
if command -v node >/dev/null 2>&1; then
  node_version="$(node --version)"
  node_major="${node_version#v}"; node_major="${node_major%%.*}"
  if ! [[ "$node_major" =~ ^[0-9]+$ ]] || [ "$node_major" -lt 22 ]; then
    printf 'MISSING: Node 22+ (found %s)\n' "$node_version"; missing=1
  fi
fi
if [ "$missing" -ne 0 ]; then
  printf 'Install the executables as docs/GUIDE.md explains, and try again.\n'; exit 1
fi
# The whole list is read before the search: with pipefail, a `grep -q` that stops at the match fails the pipe.
ffmpeg_filters="$(ffmpeg -hide_banner -filters 2>/dev/null || true)"
if [[ "$ffmpeg_filters" != *' drawtext '* ]]; then
  printf 'WARNING: this FFmpeg does not have the drawtext filter (libfreetype), so the contact sheet has no number or timecode in the cells. Install an FFmpeg with freetype (Homebrew: brew install ffmpeg-full, then put its bin folder first on the PATH; Ubuntu: apt install ffmpeg).\n'
fi
if [ "${1:-}" = "--check" ]; then
  printf 'The prerequisites of the installer were found. The check does not install anything and does not test the network or any sign-in.\n'
  exit 0
fi
# setup exits with 4 when a system item is missing (FFmpeg, Node…): the runtime was built all the same.
setup_status=0
python3 "$ROOT/scripts/gb.py" setup || setup_status=$?
if [ "$setup_status" -ne 0 ] && [ "$setup_status" -ne 4 ]; then
  printf 'setup failed (code %s); see the message above.\n' "$setup_status" >&2
  exit "$setup_status"
fi
if [ "$setup_status" -eq 0 ]; then bash "$ROOT/scripts/playwright.sh" --version; fi
# doctor exits with 4 when summary.missing is not empty (items are missing), with the JSON on stdout.
status=0
doctor_json="$(python3 "$ROOT/scripts/gb.py" doctor)" || status=$?
printf '%s\n' "$doctor_json"
if [ "$status" -eq 4 ]; then
  printf '\ndoctor found open items (code 4: items are missing). What is missing and how to fix it, from summary.missing:\n' >&2
  printf '%s' "$doctor_json" \
    | python3 -c 'import json, sys; [print("- %s: %s" % (m["item"], m["fix"])) for m in json.load(sys.stdin)["summary"]["missing"]]' >&2 || true
fi
if [ "$status" -ne 0 ]; then
  exit "$status"
fi
if [ "$setup_status" -ne 0 ]; then
  printf '\nsetup did not install everything (code %s), even though doctor found the tools on the PATH; see the message of setup above.\n' "$setup_status" >&2
  exit "$setup_status"
fi
printf '\nThe dependencies are in $GB_HOME/runtime/ (or GB_RUNTIME_DIR), shared between installations and outside the repository.\n'
printf 'Existing browser: follow docs/GUIDE.md to reuse the authorized session.\n'
