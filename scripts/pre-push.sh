#!/usr/bin/env bash
# Git hook: refuses a push of a commit that did not pass the checks of this repository.
#
# Install it once per clone (it then covers every worktree of that clone):
#   install -m 755 scripts/pre-push.sh "$(git rev-parse --git-common-dir)/hooks/pre-push"
#
# For each branch or tag that is pushed:
#   1. gitleaks finds no secret in any commit that it contains;
#   2. `scripts/check.sh` passed on exactly this content (it leaves a receipt with the id of the git tree,
#      so a merge that changes nothing needs no second run);
#   3. the new commits have no machine path and no tool signature in the message;
#   4. the new commits have none of the private words of this machine: one extended regular expression per
#      line in `info/private-words` of the git folder, which is never part of the repository.
# What is missing is a refusal too: without gitleaks, nothing is pushed.
set -euo pipefail

REMOTE="${1:-origin}"
COMMON="$(cd "$(git rev-parse --git-common-dir)" && pwd)"
PRIVATE_WORDS="$COMMON/info/private-words"
MESSAGE_PATTERN='^co-authored-by:|generated with|/(users|home)/[a-z]'

refuse() {
  printf 'pre-push: refused, %s\n' "$1" >&2
  exit 1
}

command -v gitleaks >/dev/null 2>&1 || refuse 'gitleaks is not installed, so nothing can be checked (brew install gitleaks).'

# Git gives one line per ref: <local ref> <local id> <remote ref> <remote id>.
while read -r local_ref local_id _remote_ref _remote_id; do
  case "$local_id" in
    *[!0]*) ;;
    *) continue ;; # only zeros: the push deletes a branch, there is no content to check
  esac
  name="${local_ref#refs/heads/}"

  gitleaks git --redact=100 --no-banner --log-opts="$local_id" . >&2 </dev/null \
    || refuse "gitleaks did not pass on $name."

  tree="$(git rev-parse --verify "$local_id^{tree}")"
  [ -f "$COMMON/getbrolls-checked/$tree" ] \
    || refuse "$name did not pass the checks: with that commit checked out and nothing uncommitted, run bash scripts/check.sh"

  # The whole text is read before the search: with pipefail, a `grep -q` that stops at the match fails the pipe.
  messages="$(git log --format='%B' "$local_id" --not --remotes="$REMOTE")"
  if grep -Eiq "$MESSAGE_PATTERN" <<<"$messages"; then
    refuse "a commit message of $name has a machine path or a tool signature."
  fi

  if [ -s "$PRIVATE_WORDS" ]; then
    added="$(git log -p --no-color --format='+%B' "$local_id" --not --remotes="$REMOTE" | grep '^+' || true)"
    if grep -Eiq -f "$PRIVATE_WORDS" <<<"$added"; then
      refuse "the new commits of $name have a private word of this machine (list in $PRIVATE_WORDS)."
    fi
  fi
done
