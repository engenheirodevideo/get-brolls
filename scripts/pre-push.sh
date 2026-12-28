#!/usr/bin/env bash
# Git hook: refuses a push of a commit that did not pass the checks of this repository.
#
# Install it once per clone (it then covers every worktree of that clone):
#   install -m 755 scripts/pre-push.sh "$(git rev-parse --git-common-dir)/hooks/pre-push"
#
# For each branch or tag that is pushed:
#   1. gitleaks finds no secret in any commit that it contains, merges included;
#   2. `scripts/check.sh` passed on exactly this content, with the suite on the newest and on the oldest Python (it
#      leaves a receipt with the id of the git tree, so a merge that changes nothing needs no second run);
#   3. the messages of the new commits and of the tag have no machine path and no tool signature;
#   4. nothing that goes in (messages, authors, added lines, file names, the name of the branch or tag) has a
#      private word of this machine: one extended regular expression per line in `info/private-words` of the
#      git folder, which is never part of the repository. Capital letters do not matter, accented ones included.
# What is missing is a refusal too: without gitleaks, nothing is pushed.
set -euo pipefail

REMOTE="${1:-origin}"
COMMON="$(cd "$(git rev-parse --git-common-dir)" && pwd)"
PRIVATE_WORDS="$COMMON/info/private-words"
MESSAGE_PATTERN='^co-authored-by:|generated with|/(users|home)/[a-z]'

# The commits that the remote does not have yet. `--remerge-diff` shows what a merge commit changed by itself
# (without it, git shows nothing for a merge) and prints every change too: messages and authors go without it.
NEW_COMMITS=(--not --remotes="$REMOTE" --not)

refuse() {
  printf 'pre-push: refused, %s\n' "$1" >&2
  exit 1
}

# has <locale> <text> <grep options>: only "not found" (1) lets the push go on; an error of grep refuses it.
has() {
  local locale="$1" text="$2" status=0
  shift 2
  LC_ALL="$locale" grep -aEiq "$@" <<<"$text" || status=$?
  [ "$status" -le 1 ] || refuse 'a search failed; check the private list (one extended regular expression per line).'
  return "$status"
}

# The locale `C` reads bytes, so it finds a word next to any binary content but does not know that É is a capital é.
# A name that the system does not have behaves like `C`: what counts is that the search works.
utf8_locale() {
  local name
  for name in C.UTF-8 en_US.UTF-8 "${LC_ALL:-}" "${LANG:-}"; do
    if [ -n "$name" ] && LC_ALL="$name" grep -iq 'é' <<<'É' 2>/dev/null; then
      printf '%s' "$name"
      return 0
    fi
  done
  return 1
}

# has_private_word <text>
has_private_word() {
  local locale readable
  if has C "$1" -f "$PRIVATE_WORDS"; then return 0; fi
  if ! has C "$(<"$PRIVATE_WORDS")" -e '[^[:print:][:space:]]'; then return 1; fi
  locale="$(utf8_locale)" || refuse 'the private list has accented letters and this system has no UTF-8 locale to compare them.'
  # Without the bytes that are not text: grep would refuse the line, or the whole search.
  readable="$(iconv -c -f UTF-8 -t UTF-8 <<<"$1" 2>/dev/null || true)"
  [ -n "$readable" ] || refuse 'the changes could not be read as text (iconv).'
  has "$locale" "$readable" -f "$PRIVATE_WORDS"
}

command -v gitleaks >/dev/null 2>&1 || refuse 'gitleaks is not installed, so nothing can be checked (brew install gitleaks).'

# Git gives one line per ref: <local ref> <local id> <remote ref> <remote id>.
while read -r local_ref local_id remote_ref _remote_id; do
  case "$local_id" in
    *[!0]*) ;;
    *) continue ;; # only zeros: the push deletes a branch, there is no content to check
  esac
  name="${local_ref#refs/heads/}"

  gitleaks git --redact=100 --no-banner --log-opts="--remerge-diff $local_id" . >&2 </dev/null \
    || refuse "gitleaks did not pass on $name."

  tree="$(git rev-parse --verify "$local_id^{tree}")"
  [ -f "$COMMON/getbrolls-checked/$tree" ] \
    || refuse "$name did not pass the checks: with that commit checked out and nothing uncommitted, run bash scripts/check.sh"

  # The whole text is read before the search: with pipefail, a `grep -q` that stops at the match fails the pipe.
  messages="$(git log --no-patch --format='%B' "${NEW_COMMITS[@]}" "$local_id")" || refuse "git could not list the commits of $name."
  # A tag can point to another tag, and each one has its message.
  object="$local_id"
  while kind="$(git cat-file -t "$object")" || refuse "git could not read $name."; [ "$kind" = tag ]; do
    text="$(git cat-file -p "$object")" || refuse "git could not read the tag $name."
    messages+=$'\n'"$text"
    object="${text#object }"
    object="${object%%$'\n'*}"
  done
  if has C "$messages" -e "$MESSAGE_PATTERN"; then
    refuse "a message of $name has a machine path or a tool signature."
  fi

  if [ -s "$PRIVATE_WORDS" ]; then
    # Only what goes in: a commit that removes a word is welcome.
    added="$(git log -p --remerge-diff --text --no-color --format= "${NEW_COMMITS[@]}" "$local_id" | LC_ALL=C sed -n '/^+/p')" \
      || refuse "git could not list the changes of $name."
    # A file that only changes its name, or an empty one, has no added line.
    names="$(git -c core.quotePath=false log --remerge-diff --format= --name-only \
      --no-renames --diff-filter=d "${NEW_COMMITS[@]}" "$local_id")" || refuse "git could not list the files of $name."
    # In a list of its own: with a filter of files, git leaves out the commits that only delete.
    people="$(git log --no-patch --format='%an %ae %cn %ce' "${NEW_COMMITS[@]}" "$local_id")" \
      || refuse "git could not list the authors of $name."
    if has_private_word "$remote_ref"$'\n'"$messages"$'\n'"$people"$'\n'"$names"$'\n'"$added"; then
      refuse "the new commits of $name have a private word of this machine (list in $PRIVATE_WORDS)."
    fi
  fi
done
