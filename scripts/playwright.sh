#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# `setup --where tools` says which one is in use: $GB_HOME/runtime, GB_RUNTIME_DIR or the PATH.
source "$ROOT/scripts/getbrolls/tools/youtube/_runtime.sh"
CLI="$(gb_where_executable tools)" || CLI=""
if [ -z "$CLI" ] || [ ! -x "$CLI" ]; then
  printf 'The Playwright CLI is missing. Run python3 "%s/scripts/gb.py" setup\n' "$ROOT" >&2
  exit 1
fi
exec "$CLI" "$@"
