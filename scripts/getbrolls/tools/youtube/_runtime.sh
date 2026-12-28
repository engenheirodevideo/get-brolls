#!/usr/bin/env bash
# Shared yt-dlp runtime for the getbrolls YouTube helpers.
# `setup --where venv` says which yt-dlp is in use: a pin, the venv in $GB_HOME/runtime
# (or GB_RUNTIME_DIR) or the PATH. A GB_PROFILE inherited from getbrolls is kept; run by hand, no
# workspace profile applies (`--profile off`).
GB_RUNTIME_ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../../../.." && pwd)"

# The code of `gb_where_executable` when getbrolls answered that a pin (GB_YTDLP_PATH, GB_VENV_PATH) does not work.
GB_PIN_ERROR=3

# Prints `in_use.executable` of `setup --where <part>` (empty when there is none).
gb_where_executable() (
  set -o pipefail
  local part="$1" json
  local args=(setup --where "$part")
  if [ -z "${GB_PROFILE:-}" ]; then args=(--profile off "${args[@]}"); fi
  if [ -f "$GB_RUNTIME_ROOT/scripts/gb.py" ]; then
    json="$(python3 "$GB_RUNTIME_ROOT/scripts/gb.py" "${args[@]}")" || json=""
  elif command -v getbrolls >/dev/null 2>&1; then
    json="$(getbrolls "${args[@]}")" || json=""
  else
    return 1
  fi
  if [ -z "$json" ]; then
    printf 'getbrolls setup --where %s did not return JSON; check the installation with doctor.\n' "$part" >&2
    return 1
  fi
  printf '%s' "$json" | python3 -c '
import json, sys
try:
    where = json.load(sys.stdin)
except ValueError:
    sys.exit("getbrolls setup --where returned something that is not JSON; check the installation with doctor.")
if where.get("error"):
    print(where["error"], file=sys.stderr)
    sys.exit(int(sys.argv[1]))
print((where.get("in_use") or {}).get("executable") or "")
' "$GB_PIN_ERROR"
)

gb_ytdlp() {
  local exe status=0
  exe="$(gb_where_executable venv)" || status=$?
  # A pin is a promise: with one that does not work, the PATH does not answer in its place.
  if [ "$status" -eq "$GB_PIN_ERROR" ]; then return 1; fi
  if [ "$status" -ne 0 ] && [ -n "${GB_YTDLP_PATH:-}${GB_VENV_PATH:-}" ]; then return 1; fi
  if [ -z "$exe" ]; then exe="yt-dlp"; fi
  # yt-dlp enables Deno by default and prefers it when it supports that version; Node has to be enabled.
  if command -v node >/dev/null 2>&1; then
    "$exe" --js-runtimes node "$@"
  else
    "$exe" "$@"
  fi
}
