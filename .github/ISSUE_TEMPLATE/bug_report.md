---
name: Report a bug
about: A failure you can reproduce in the CLI, the installer, the review or the delivery
title: ''
labels: bug
assignees: ''
---

## Environment

- Operating system and version:
- Python version (`python3 --version`):
- Installation: package (`uv tool install`, `pipx install` or `npx getbrolls`), clone as a skill (Codex) or Claude Code plugin:

## Doctor output

Run `doctor` of the installation where the problem happened, even if another one is on the same machine: for the package, `getbrolls doctor`; for a clone or the plugin, `python3 <installation folder>/scripts/gb.py doctor` (on Windows, `python`). Copy only the values below. The whole output has the folders of your machine, so do not paste it here.

- `get_brolls` and `python`:
- `install.origin`:
- `ready`:
- The `item` names in `summary.missing`:

## Project log

Since 2.5.0 each project writes `brolls/getbrolls.log`. Paste the lines of the command that failed (the error envelope has the path in `app_log`). The log does not record names, approval phrases, search text or URLs, only the host; even so, read it again before you paste it. For more detail, run the command again with `GB_LOG_LEVEL=DEBUG`.

```text

```

## Internal error (exit code 3)

Only when the message says `Unexpected internal error (bug)`: open the `diagnostics.jsonl` that it names, find the line of that run and paste its `type` and its `traceback`. Never attach the file: it keeps names of people, titles and lines of the script. Take those out of what you paste, too.

```text

```

## Steps to reproduce

1.
2.
3.

Include the exact commands, without keys, signed URLs, cookies, client data or the path of your folders (write `PROJECT` in their place).

## Expected result

## Actual result

The full error message, if there is one, without the path of your folders. If the failure comes from a source, say whether the URL opens in the browser on the same machine.
