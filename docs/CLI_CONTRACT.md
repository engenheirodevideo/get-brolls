---
type: documentation
status: current
created: 2026-09-30
updated: 2026-12-27
tags: [getbrolls, cli, contract]
---

# getbrolls CLI contract

This document describes what a script, an agent or a plugin can expect from any
`getbrolls` command: where the result goes, where the error goes, what the exit codes
and error codes are, what is read-only and what changes between versions. The tests in
the repository (`tests/test_cli_contract_doc.py`) check the tables below against the
code: a new exit, error or warning code only goes in together with its row here.

The command is `getbrolls …` in the installed package and `python3 scripts/gb.py …` in the checkout
and in the Claude Code plugin; both have the same contract. `getbrolls capabilities
--json` says which form applies in the current installation (see
[`capabilities`](#capabilities---json)).

The formats of the files that the CLI writes are in [SCHEMAS.md](SCHEMAS.md).
[MANUAL.md](MANUAL.md) explains each command step by step.

## Output: stdout and stderr

- **stdout** carries only the result of the command: one JSON document, indented, in
  UTF-8. Nothing else is written there, neither warnings nor progress. A command that
  succeeded always leaves valid JSON on stdout. In the result and in the error, a character that
  nobody sees, or that turns the direction of a text around (such as U+202E), comes out as
  `\uXXXX`: the data is the same, and it cannot change what a terminal shows.
- **stderr** carries the error (one JSON line, see [Operation error](#operation-error))
  and, when there are any, progress lines and the mirror of the log:
  - the progress of a long operation comes out as one JSON line with the key `progress`
    (for example, `{"progress": "analysis_register", "path": …, "size_bytes": …,
    "message": …}` before the sha256 of a large media file is calculated);
  - `setup` writes the progress of each step as text (`getbrolls setup: …`), and the
    output of `pip`/`npm` only goes to stderr when stderr is a terminal;
  - with `GB_LOG_STDERR=1`, the lines of `getbrolls.log` are mirrored on stderr; a `.env` or profile that stops
    the command before the log opens (this never creates a file) appears as `command_refused`, with the `reason` of
    the profile (`untrusted`, `changed`, `invalid`, `requires`…) or of the `.env` (`env_missing`,
    `env_process_only_key`, `env_gb_home`, `env_unreadable`, `env_encoding`); an I/O failure that is not the `.env`
    (a folder without permission on the path of the profile or of `$GB_HOME`) comes out with `reason=io`.
- **Warnings** do not go to stderr: they stay in the JSON of the result (or of the error)
  itself, in the `warnings` list (see [Warnings](#warnings-warnings)).
- **`--json` and `GB_OUTPUT=json`** are valid in every command (flag, environment or `.env`): the output is
  already always JSON, so nothing changes; both are reserved to force JSON once there is a human mode.
  Outside `doctor`, `setup`, `capabilities` and `profile`, the flag does not appear in the help or in `usage`.
- **Deterministic order.** Lists in the result come out in a stable order (by id,
  name or path), so that two runs over the same state give the same output.
- **No machine paths.** In every command, every message for the person (`error`,
  `message`, `hint`, `summary.*`, `warnings[].message`, `problem`, `reason`, `note`…),
  every line of `getbrolls.log` and of `diagnostics.jsonl` and the plain text on stderr name a
  folder of this machine by its label: `<project>/…` (the project of the command), `<client>/…`,
  `$GB_HOME/…`, `$GB_CACHE_DIR/…`, `$GB_RUNTIME_DIR/…`, `$TMPDIR/…` or `~/…` (the deepest one
  that holds the path, in both spellings, as written and resolved) and, outside all of them,
  `<folder outside the project>/#<hash>` plus a known extension, never the name; for a system error, only the reason (`Permission
  denied`), never the Python text that repeats the path. This also holds when the project, the
  client folder or `$GB_HOME` is outside the home folder. The exception is the path that the
  person typed, given back as they typed it: the `--project` of a refusal (a project that
  does not exist, that already exists or that is not a folder), the `--root` of `client add` (plus
  `/<client>`), and the file or folder of `--file`, `--context-image`, `--full-preview-file`, `--path`, `--source`,
  `GB_RULES_FILE` and `GB_BRIEF_FILE` in an error. A suggested command line, in a message or in a field, is the other
  exception: it names the program of this installation, the whole folder of `--project` and, for a `getbrolls.toml` that is
  not trusted, the whole path of the file, each argument quoted, so that it runs as written from any folder; a log line
  keeps none of them. Only two groups stay absolute: the fields in the table [Fields that stay absolute](#fields-that-stay-absolute),
  which are data that the machine uses (to open, to pass back as an argument), and the pinned paths of a
  plugin (`roots_resolved`, the resolved `permissions.paths` of `plugins --action install` and of
  `enable`). `plugins.json` still
  keeps the origin with the real path. In the output of `client`, `registry` is
  `$GB_HOME/clients.json`; the client folder (`root`) comes out in `add`, in `list` and in `show` as the
  person registered it (the `--root` typed in `add`, plus `/<client>`: their own data) and, in `remove` and in
  messages, by its label. `clients.json` keeps both: `root`, resolved (what the machine opens), and
  `root_typed`, as typed (absolute or starting with `~`); a record from before `root_typed` shows the `root` it has. When a link in the typed path later leads to another folder, `list` and `show` keep the typed `root` and say so in `problem`. The test `tests/test_no_machine_paths.py` runs the
  golden matrix and the 2.6 matrix with the home folder, `$GB_HOME`, the project and the temporary
  folder kept apart, and checks this list.

### Fields that stay absolute

Each field is named by its path in the output JSON (`[]` is each item of a list); `tests/test_no_machine_paths.py` checks this table against the guard that runs the matrix.

<!-- absolute-fields -->
| Command | `stdout` fields (JSON) that stay absolute |
|---|---|
| any command, on error | `stderr.app_log`, `stderr.log` |
| `approve` | `context_image_path`, `full_preview_path`, `local_path` |
| `assets list` | `assets[].path` |
| `assets where` | `path` |
| `brief` | `beats[].commands.inspect`, `beats[].commands.preview`, `beats[].commands.resolve`, `beats[].commands.search`, `brief` |
| `browser-plan` | `cwd`, `output` |
| `client add` | `client.root` |
| `client list` | `clients[].root` |
| `client show` | `client.root` |
| `deliver` | `delivery`, `readme` |
| `doctor` | `install.app_log`, `install.cli.argv[]`, `install.cli.command[]`, `install.data_root`, `install.env_file.ignored[]`, `install.env_file.path`, `install.env_file.searched[]`, `install.gb_home`, `install.package_dir`, `install.profile.path`, `install.profile.searched[]`, `install.profile.trust_file`, `install.profile.values.cache_dir.value`, `install.profile.values.home.value`, `install.profile.values.runtime_dir.value`, `install.profile.values.tools.ffmpeg.value`, `install.profile.values.tools.ffprobe.value`, `install.profile.values.tools.ytdlp.value`, `install.runtime.tools.path`, `install.runtime.venv.path`, `plugins[].origin.source`, `resolved.ffmpeg`, `resolved.ffprobe`, `resolved.yt-dlp`, `social.executable`, `summary.missing[].fix`, `summary.missing[].note`, `tool_paths.GB_FFMPEG_PATH`, `tool_paths.GB_FFPROBE_PATH`, `tool_paths.GB_YTDLP_PATH`, `venv.path`, `venv.python` |
| `fetch` | `context_image_path`, `full_preview_path`, `local_path` |
| `import-review` | `file`, `review` |
| `init` | `project`, `summary.do.command` |
| `init-brief` | `brief` |
| `init-rules` | `rules` |
| `migrate plan` | `project` |
| `permit` | `context_image_path`, `full_preview_path`, `local_path` |
| `plugins marketplace-list` | `marketplaces[].source` |
| `plugins marketplace-remove` | `marketplace.source` |
| `plugins new` | `created`, `next` |
| `plugins remove` | `state.source.source` |
| `preview` | `context_image_path`, `files.contact_sheet`, `files.gif`, `files.poster`, `files.review`, `files.scan`, `full_preview_path`, `local_path` |
| `profile show` | `env_file.ignored[]`, `env_file.path`, `env_file.searched[]`, `profile.message`, `profile.path`, `profile.searched[]`, `profile.trust_file`, `profile.values.cache_dir.value`, `profile.values.home.value`, `profile.values.runtime_dir.value`, `profile.values.tools.ffmpeg.value`, `profile.values.tools.ffprobe.value`, `profile.values.tools.ytdlp.value` |
| `profile trust` | `confirm.command`, `path`, `would_set.GB_CACHE_DIR`, `would_set.GB_HOME`, `would_set.GB_RUNTIME_DIR` |
| `profile untrust` | `path` |
| `queue add` | `queue` |
| `queue mark` | `queue` |
| `queue next` | `queue` |
| `queue resume` | `queue`, `summary.do.command` |
| `queue status` | `queue` |
| `recipe show` | `path` |
| `reject` | `context_image_path`, `full_preview_path`, `local_path` |
| `resolve` | `context_image_path`, `full_preview_path`, `local_path` |
| `review` | `review` |
| `roteiro check` | `scenes[].components[].path` |
| `roteiro new` | `backup`, `roteiro`, `rules`, `summary.do.command` |
| `rules` | `sources.asset_types`, `sources.blocked_domains`, `sources.browser`, `sources.copyright`, `sources.editorial_rules`, `sources.preferred_domains`, `sources.preferred_providers`, `sources.version`, `sources.video_format` |
| `serve` | `executable`, `log`, `pid_file` |
| `setup` | `app_log`, `gb_home`, `runtime.tools.path`, `runtime.venv.path`, `steps[].commands[]`, `steps[].found`, `tools.in_use.executable`, `tools.in_use.path`, `tools.path`, `tools.root`, `venv.in_use.executable`, `venv.in_use.path`, `venv.path`, `venv.root` |
| `status` | `log`, `project`, `review_page`, `summary.do.command` |
<!-- /absolute-fields -->

### `serve` in the foreground

`serve` without `--background` or `--stop` holds the terminal while it serves the Storyboard and
has a contract of its own: it prints **one JSON line** with the URLs on stdout and nothing else.
A data error before the server starts also comes out as one JSON line
`{"error", "error_code"}` on stdout (plus `reason_code` when it is a refusal with a reason), with the exit code of
the `error_code`. Ending it with Ctrl+C exits with `0`: that is the normal way to stop the server.

`--port` asks for a port. Without it, `serve` tries the last port that it used for this project, then 8767. A port that
is taken never stops the start: the server uses the last port of the project or, when that one is taken too, a free one.
The last port is kept in the personal folder (`$GB_HOME/ports/`), by the path of the project: no file of the project
chooses it. The `port` and `urls` fields always have the real one.

## Exit codes

| Code | Name | When |
|---|---|---|
| `0` | `ok` | It worked. The result is on stdout. |
| `1` | `operation` | Operation or data error: wrong id, missing approval, unreachable link, invalid file, lock held (`LOCKED`). Also `analysis --action check` with `"ok": false`, and `setup --upgrade` when the update failed and went back to the pinned version. In these two cases the report still comes out on stdout. |
| `2` | `usage` | Usage error: wrong command, flag or value, an `--env-file`/`GB_ENV_FILE` that does not exist, a `.env` that is not in UTF-8 (with or without BOM), a key that a `.env` cannot set, an untrusted or invalid profile. |
| `3` | `internal` | Internal error (bug). The person sees only the type of the error; the traceback stays in `diagnostics.jsonl`. |
| `4` | `prerequisite` | An installation prerequisite is missing: data files, ffmpeg, ffprobe, yt-dlp, a profile `requires` that does not match. `doctor` and `setup` exit with `4` and the result on stdout (`"ready": false`); in the other commands it is a `PREREQUISITE_MISSING` error on stderr. |
| `130` | `interrupted` | Interrupted (Ctrl+C) outside `serve` in the foreground. |

If you only check for "not zero" (`set -e`), you do not need to tell the codes apart.
If you automate, you can treat `1` with `LOCKED` as "try again later" and `4` as
"run `getbrolls setup`".

When the program that reads the output closes the pipe before the end (`| head`), the command exits with
its own code, without a `BrokenPipeError` traceback. The same when the output was already closed (`>&-`, or
a program without a console on Windows): the command runs, what it would print is discarded, and nothing of it
goes to the other stream. When the output is a file on a full disk, the command ended but its result was not
kept: `IO_ERROR`, exit `1`.

## Error codes

Every JSON error carries `error_code`. The table is stable: a new code is additive and
goes in here; an existing code does not change its meaning or its exit code in a
minor version.

| `error_code` | Exit | Origin |
|---|---|---|
| `INVALID_DATA` | `1` | Any data or operation error (`ValueError` after the parse), including one from a plugin command or an exporter. It is the default for whatever does not belong to the other codes. |
| `IO_ERROR` | `1` | File system or network error (`OSError`): permission, disk, a file that disappeared, also when FFmpeg is the one that could not read or write it. Also a `.env` that exists but does not open (no read permission) or a folder without permission on the path of the profile or of `$GB_HOME`, before the command starts. Also a `plugins.json` or a `marketplaces.json` that cannot be read (no permission, or a folder, a FIFO or a device in place of the file): the message says "not a regular file" or the system's reason, it does not tell you to delete anything, and the file may be fine. Bad content (broken JSON, outside the schema) is still `INVALID_DATA`. `plugins --action marketplace-*`, `search` and `install --id <id>@<marketplace>` refuse with `IO_ERROR`; `capabilities` and `doctor` go on and report the reason in `marketplaces_error`; `plugins --action update --all` goes on as a preview and puts the plugin of that marketplace in `skipped`, with the same reason. |
| `LOCKED` | `1` | Another process holds a lock: the one of the project (`brolls/.command.lock`), of `analysis/`, of the runtime (`setup`, `.getbrolls-setup.lock`), of the plugins (`$GB_HOME/.plugins.lock`), of the clients (`$GB_HOME/.clients.lock`), of a client's recipes (`recipes/.lock`), of the trusted profiles (`$GB_HOME/trusted-profiles.json.lock`) or of the personal library index (`$GB_HOME/library/index.lock`). Trying again later solves it. |
| `USAGE_ERROR` | `2` | An argparse error or an explicit `UsageError` (`.env` refused, untrusted profile, invalid combination of flags). |
| `INTERNAL_ERROR` | `3` | Inside a command, any exception other than `ValueError`, `OSError` and `OverflowError` (`KeyError`, `IndexError`, `TypeError`, `AttributeError`, `RuntimeError`…); outside a command, any exception: the sign of a bug. |
| `PREREQUISITE_MISSING` | `4` | `PrerequisiteError`: a tool, a data file or a profile requirement is missing. |
| `INTERRUPTED` | `130` | Ctrl+C. |

A generic `ValueError` after the parse is still `INVALID_DATA` even when, in
practice, it is wrong usage: only an explicit `UsageError` becomes `USAGE_ERROR`.

## Usage error

An argparse error (wrong subcommand, flag or `choices`, required option missing)
exits with code `2` on stderr, in one of two formats, decided by stderr alone:

- **stderr outside a terminal** (agent, script, `2>` to a file): one JSON line
  with these keys (example from `getbrolls status --projct x`; when no
  similar flag was typed, `suggestion` is `null`); an old name refused at this stage also carries
  `operation`, `status`, `at` and `message` (refused after the parse, also with code `2`, it has the
  format of an [operation error](#operation-error)):

  ```json
  {"error": "the following arguments are required: --project", "error_en": "the following arguments are required: --project", "error_code": "USAGE_ERROR", "usage": "usage: getbrolls status [-h] --project PROJECT", "suggestion": "--project", "prog": "getbrolls status"}
  ```

  `error` is the message in English: the argparse messages (required
  arguments, one of several required, invalid choice, unrecognized
  arguments, missing value, invalid value, flags that are not valid together, ambiguous
  option) come out in argparse's own words, with names, values and choices as they
  came. `error_en` is the original argparse
  message, byte for byte, for tools (for an old name, a short sentence with the old and the new name); `usage` is the usage line without colors;
  `prog` is the command (`getbrolls` or `getbrolls <subcommand>`); `suggestion` is the
  name closest to what was typed (`serch` → `search`, `--limt` → `--limit`,
  `--projct` → `--project`) or `null`.
- **stderr in a terminal**: the argparse usage line (`usage: …`) and
  `<prog>: error: <the message in error>` and, when there is a similar name, one more line
  `Did you mean: <name>?`.

The help and the errors call the CLI `getbrolls`, in the checkout too.

## Operation error

Any other error comes out as **one JSON line on stderr**. The fields:

| Field | Content |
|---|---|
| `error` | Message for the person, in English. |
| `error_code` | One of the [error codes](#error-codes). |
| `reason_code` | Only in a data refusal with a stable reason (`error_code` `INVALID_DATA`, exit `1`): the name of the reason, from the section "Refusal reasons". Absent in the other errors. |
| `message` | The same message, as written in the audit event. |
| `operation` | The subcommand that failed. |
| `status` | `error` or `interrupted`. |
| `at` | Date and time when the command started. |
| `state_committed` | `true` when the state was already written before the failure (it is the review page that failed). |
| `recovery_pending` | `true` when a pending write was left (`brolls/.pending-transaction.json`), which the next command resumes. |
| `recovered` | `true` when the command, before it failed, finished the interrupted write of an earlier command (warning `RECOVERED_WRITE`). That write does not belong to the command that failed: it does not set `state_committed`. |
| `warnings` | Warnings collected up to the failure (see [Warnings](#warnings-warnings)). |
| `type` | Class name of the exception, without its text. |
| `log` | Path of the `diagnostics.jsonl` that kept the event, or `null`. |
| `app_log` | Path of the `getbrolls.log` that receives the lines of the command: the project's or, for a command that changes the installation (with `--project` or not), the installation's (`$GB_HOME/logs/getbrolls.log`). A command that does not write a log points to the project's or, without a project, to the installation's. `null` when the file does not exist, cannot be checked or is a link. |
| `suggested_route` | Only when `resolve` (or `inspect --url`, the preview and the `fetch` of the open route) has no route for the URL: the next step for automation, described right below the table. Absent in the other errors. |
| `skipped` | Only when `import-review` recorded nothing from the file: the same list of `{id, reason, detail}` that its result has when only some shots are skipped, with every shot (the message has a limit). Absent in the other errors. |
| `hint` | Only when there is something to do besides fixing the problem and running the command again: with `recovery_pending`, with `state_committed` (run `review`; never in `roteiro`; in `verify`, run `status`; in a `deliver` that failed and named files in conflict, resolve those files and run `deliver` again) or with `recovered` without `state_committed` (the resumed write belonged to another command; this one failed without writing the project state). |

`suggested_route` is an object with four fields, and `error_code` is still the usual one (`INVALID_DATA`, exit `1`):

| Field | Content |
|---|---|
| `kind` | Open enum: `direct_link` (the page mentions an HTTPS `.m3u8`/`.mp4` link), `player_embed` (a player `<iframe>`: from a host that a getbrolls source already serves, by the `url_hosts` in the registry, or from another site, with hints only), `embedded_player` (an embedded player without the video in the public script), `drm` (browser DRM in the playlist: Widevine, FairPlay, PlayReady), `no_video`, `page_unreadable`, `unknown_host` (the queue, which does not open pages). A new value is additive. |
| `reason` | Why there is no route, in English. |
| `next_command` | The argv ready to run, when there is one: the CLI prefix, the subcommand, the `--project` of the command that failed and the rest (`resolve --url <link> --referer <page>` for the direct link; `resolve --url <video>` for embedded YouTube and Instagram). `null` when there is no command (DRM, a player from another site or one that getbrolls cannot read from the `<iframe>` address, a page without video). Run it as argv (a list of arguments, no shell); if you need a shell line, build it with `shlex.join`, never by joining with spaces. The only links suggested are public HTTPS links on port 443 without a shell metacharacter (`` ` `` `$` `;` `&` `|` `!` `*` `{` `}` `^` `[` `]` `~`). |
| `alternatives` | List of hints in English: DevTools > Network with the filter `m3u8` and the direct link, the search of a stock library, the official trailer or clip on YouTube/Instagram (for DRM), the original with `resolve --file`. It can be empty. |

The search uses only the HTML already read, with a limit on matches: it causes no extra request. The link it finds
goes only into this response: `diagnostics.jsonl` and `getbrolls.log` do not keep it (the log of the read records only the host).

The candidate that `resolve` returns for a direct link with `--referer`, or for a page with an embedded player, carries `acquisition.referer`: the page it came from, public HTTPS, without query or fragment, which goes to yt-dlp as `--referer` in the preview, in `inspect` and in `fetch` ([SCHEMAS](SCHEMAS.md)). For the other sources the field does not appear.

An error raised before the command starts (`.env` refused or unreadable, profile or
`$GB_HOME` folder without permission, untrusted profile) comes out with exactly `error`, `error_code`, `message`, `operation` and
`status`. The internal error comes out with `error`, `error_code`, `type`, `log` and
`app_log`, and the message names the type (`[type: KeyError]`).

**There is never a traceback or a `repr` in the error JSON**, in any command: both stay,
with secrets redacted, in the project's `brolls/diagnostics.jsonl` (or in
`$GB_HOME/diagnostics.jsonl` without a project or in a folder that has no `brolls/` yet). The
message of the internal error and the `log` field name the file that really kept the event.
The file keeps text of the project (names of people, titles, lines of the script), so that message
asks for the `type` and the `traceback` of the run in a report, never for the file.

In the commands that do not write to the project manifest (`plugins`, `x`, `export`,
`assets`, `client`, `analysis`, `template` and `recipe`) the error comes out without `hint`: the hint
about resuming or about `review` does not apply to them.

## Refusal reasons (`reason_code`)

Some data refusals (`error_code` `INVALID_DATA`, exit `1`) also carry `reason_code`: a stable name
in UPPERCASE for automation. The text of `error` can change; the reason cannot. It is an open
enum: a new reason is additive, and a script that does not know it treats the refusal like any other. Each reason goes
into this table in the same commit as the command that uses it.

Where the reason appears: in the operation error JSON (`reason_code`, table above), in the error JSON of
[`serve` in the foreground](#serve-in-the-foreground), in the `diagnostics.jsonl` event and in the
`command_end` line of the app log, which carries it as `reason=<REASON>` (only when there is one). A refusal with a reason
raised inside a block that turns `ValueError` into a usage error is still a data refusal: it comes out with
`INVALID_DATA`, code `1` and the `reason_code`, never as `USAGE_ERROR`.

| Reason | Command | When |
|---|---|---|
| `UNSAFE_INPUT` | every command that reads an outside file through the single reader (what comes back from a bridge, a file copied into the project) | the file or a folder on the path is a link or a junction, is not a regular file, is over the size limit, has more than one name on disk (for text), has a refused name, is not UTF-8 text or is not a valid JSON object |

## Queue (`queue`)

`queue --action next` returns `item`, `wait_seconds`, `resume_at` and `reason`. There is a `resume_at` only when what
holds the queue is pacing; a stop caused by a refusal never carries a time, because waiting does not authorize anything.

| `reason` of `next` | What it is | What to do |
|---|---|---|
| `pace`, `max_per_hour`, `max_per_day` | Pacing or limit of the queue. | Wait `wait_seconds` and call `next` again. |
| `cooldown` | Temporary limit of the source (429, `rate limit`). It is pacing, not permission: getting past `resume_at` does not give any access back. | Wait and go back to the same scope; if the block comes back, stop. |
| `active` | An item was already handed out and is waiting for `mark`. | Close the item with `mark`. |
| `empty` | Nothing pending. A stopped provider with nothing pending also gives `empty`; with pending items, `next` refuses (see below). | Nothing to wait for. |

`queue --action next` with an invalid (or unreadable) `RULES.md` refuses: it exits with `1`, `error_code` `INVALID_DATA`, and no
item is handed out, because the pacing in `RULES.md` must not silently become the faster default. Without `RULES.md` the
default pacing applies, as always. `status`, `queue add`, `queue mark`, `queue resume` and `queue status` go on with the warning
`RULES_UNAVAILABLE`.

A `work/queue.json` with a `providers.<provider>` that is not an object, a `cooldown_strikes` that is not an integer or a
timestamp without a time zone is an invalid queue in every queue command: `INVALID_DATA`, exit `1` (in `status`, the
field `queue.error`, with exit `0`).

`mark --failed` and `mark --skipped` read `--reason` as free text and put it into one of three kinds. A refusal
wins over a limit word in the same text: a 403 with an unknown cause does not become "wait and come back".

| `--reason` contains | Kind | Effect on the queue |
|---|---|---|
| `429`, `rate limit`, `request limit`, `too many requests`, `limite de requisições` | pacing limit | Opens the 30 min cooldown, which doubles up to 4 h; `cooldown` in the result, `resume_at` in `next`. |
| `login`, `challenge`, `captcha`, `checkpoint`, `401`, `403`, `unauthorized`, `forbidden`, `access denied`, `signed-in session`, `blocked the IP`, `IP blocked`, `acesso negado`, `sessão de acesso`, `bloqueou o IP`, `IP bloqueado` | access refusal | No cooldown and no `resume_at`: the result carries `cooldown: null` and `stop` (`kind: "access_refused"`, `class`, `at`), and the queue writes `providers.<provider>.stopped` (`at`, `class`, `item`). |
| any other text | plain failure | Only the item fails; nothing else changes. |

With `stopped` written, `next` refuses instead of waiting when the only pending items left belong to that provider: it exits with `1`,
`error_code` `INVALID_DATA` and no `reason_code`, with the message "The `<provider>` queue stopped at `<time>`", and
no item of that provider is handed out (not even an item that was left `active` under it). The other providers go on; the
wait from `next` that applies to one of them carries the key `stopped` (the list of the stopped providers) and says in the line that
the wait does not cover the stopped one. `status` shows `providers.<provider>.stopped`, and the queue line says that it is stopped.
`class` is a coarse bucket (`http_403`, `http_401`, `challenge`, `login`, `ip_block`, `refused`), never the text of the
reason.

The refusal message shows only a template for resuming, with `NAME`, `"EXACT WORDS"` and `STOPPED_AT` to fill in,
never a ready-made command. The person decides and says so in the conversation: only after they confirm that access is back is
the command run, with their name and their exact words:
`queue --action resume --provider PROVIDER --by NAME --phrase "EXACT WORDS" --expect AT`. Its write mark is
`P`: without `--by`, `--phrase` (the person's exact words, kept literally; it is not called `--statement` because `--s` has been the abbreviation of `--skipped` since 2.5) or `--expect`, or with an `--expect`
that is not the `at` of the stop on record now (the one in `status`, at `providers.<provider>.stopped.at`), it refuses
with `INVALID_DATA`, exit `1`, without `reason_code` and without changing anything; this way an old or repeated command does not clear
a new stop. Without `--provider`, or with a provider that is not stopped, it refuses in the same way. The action removes only the
`stopped` key of that provider from `work/queue.json` (cooldown, counts, pacing and items stay as they were),
writes `providers.<provider>.last_resume` (`at`, `by`, `statement` (the stored key is called `statement`, although the flag is `--phrase`), `stopped_at`, `class`: who cleared it and with which
words, in the private `queue.json`) and, in the log, `event=op` of `fs.write` and `event=queue_resume` with the class and
`statement_present=True`, never the words. It returns `action`, `provider`, `by`, `resumed` (`at`, `class`, `item` of the
stop that was removed) and `summary.do`, the `queue --action next` of the same provider; `queue` (the path of
`work/queue.json`) stays absolute, as in the other queue actions. None of this is cryptographic: an agent could
make up the words, and the rule is that the agent never runs this action without that confirmation; the difference is that a violation leaves
a trail (who and with which words) instead of a silent command.

What the stop closes and what it does not. It is a record in the project's `work/queue.json` that holds `next` and,
with `--project`, the collector `instagram_pairs.py` (which reads the queue, without writing, before any request and exits with `1`,
every stem `skipped` with the reason `aborted`). It is not a lock:

| Path | Status |
|---|---|
| Waiting (there is no `resume_at`), `mark --done` of another item, `queue add` of a new batch of the same provider in the same project, a corrupted `stopped` | Closed: the stop stays and `next` refuses (a corrupted `stopped` is an invalid queue, never a free pass). |
| `queue --action resume` | Closed for whoever does not declare `--by`, `--phrase` and the right `--expect`; open for whoever makes up the words (a rule for the agent, with a trail). |
| Editing or deleting `work/queue.json` | Open: `add` creates the queue again without the stop. The agent does not do this. |
| Another project for the same provider | Open: the stop is per project. |
| The collector without `--project` | Open: there is no queue to read, the stop is never written (only the warning "stop not recorded"), and the batch runs outside it. |

The collector `instagram_pairs.py` uses the same three outcomes for a `curl --fail` that comes back with 401, 403 or 429, and the
message never carries the URL:

| CDN response | Result | Batch | Queue |
|---|---|---|---|
| 429 | pacing limit | Stops; `stopped_by` `cooldown`, the rest `skipped` with the reason `cooldown`. | Cooldown recorded. |
| 403 when the `oe` of the signed URL expired more than 300 s ago | expired URL: "recapture it by the same authorized route" | Fails the item and, with `--continue-on-error`, stops there: `stopped_by` `recapture`, the rest `skipped` with the reason `recapture`, without one request per item (without the flag, it ends like any fatal error). | Nothing. |
| 403 without `oe`, with an `oe` that is unreadable, repeated, zero, in the future or expired 300 s ago or less, or 401 | refusal | Ends like any fatal error (the rest `skipped` with the reason `aborted`, exit `1`), with or without `--continue-on-error`. | Stop recorded, without a cooldown. |

`oe` is the moment when the URL stops being valid, in hexadecimal, in Unix seconds. The expiry counts only when `oe` is readable,
unique, not zero and expired more than 300 s ago (the margin covers a clock that runs ahead); without that the 403 is a
refusal, and the conclusion is to stop and diagnose. There is no new `error_code` or
`reason_code`.

The collector with `--project` checks the queue before each request, not only at the start: a stop **or a cooldown still
running** written by another process, even in the middle of the batch, makes it end (exit `1`, the rest `skipped` with the reason
`aborted` for the stop and `cooldown` for the cooldown; `stopped_by` `cooldown` in this case). An unreadable queue, or an
unavailable queue module, also makes it refuse: without knowing, it makes no request. The collector's `curl` does not try again
(no `--retry`): a 429 costs one request per item, not three.

The batch summary (`--summary-json` and the printed JSON) carries the boolean `refusal_not_recorded`. It is `true` when a
401/403/429 could not be written to `work/queue.json`, because another command held the project lock for more than
5 s or because the write failed (any system error: disk full, read-only folder, file held by another
program); the batch then ends with exit `1`, the message says that the refusal was not recorded, and the next batch will not know about it
(confirm the queue with the person before you repeat). Without that problem the field is `false`. There is no new `error_code` or
`reason_code`.

## Warnings (`warnings`)

A warning is an object `{"code": "<CODE>", "message": "<text for the person>"}` in the
`warnings` list of the result (or of the error JSON). The command went on; the warning says
what the person or the agent should know. `getbrolls.log` records only the code.

Some commands also describe what they read in plain sentences, with no code: `brief`, `status`, `roteiro`, `export`,
`profile --action trust`, and the preview of a plugin or of a marketplace in `plugins`. There, an item of `warnings` is
that text; a warning with a code can come in the same list, after the texts (in `export`, as text too). So is the
`warnings` list inside a part of the `setup` result (`installed[].warnings`, `upgrade.warnings`).

| Code | When it appears |
|---|---|
| `APPROVE_ALL_WIDE` | `approve --all` approved several candidates at once. |
| `CACHE_UNAVAILABLE` | The local HTTP cache could not be read; the search went to the source. |
| `CAPTIONS_LANGUAGE` | `inspect --query`: the query and the captions of the source are in different languages. |
| `CLIENT_NAME_KEPT` | `client --action add` found a `client.json` in the folder and kept it, so the `--name` given was not used. |
| `CLIENT_NOT_REGISTERED` | `migrate`: the client of the script or of `--client` is not in `clients.json`. |
| `CLIENT_UNREGISTERED` | `project.json` names a client that is not registered; its components are left out. |
| `CLIP_KEPT_ASIDE` | `fetch` found a file that has the name of the clip and is not the recorded clip (`verify` had found it changed, the shot was rejected and approved again, or the source had given another photo than the approved one): it was not used and not overwritten, and the message gives its new name (`<name>-changed.<ext>`, in the same folder). |
| `CLIP_LEFTOVER_COPY` | The same clip exists in `broll/` and in `brolls/clips/`; the recorded sha256 decided, and the copy that differs is named. |
| `CREATOR_MISSING` | `preview` or `permit` of footage from a source (or of a file imported with `--source-url`) that names no creator: the credits and `ORIGEM.md` will say "not provided". The message shows how to give the name. |
| `DELIVERY_COPY_READ_ONLY` | An independent copy in `entrega/` could not be made editable. |
| `DELIVERY_FREEZE_FAILED` | The delivered file could not be made read-only. |
| `DELIVERY_KEPT_ASIDE` | An `ORIGEM.md` or the `README.md` of `entrega/` was changed after `deliver` wrote it. It is kept in the same folder as `ORIGEM-changed.md` or `README-changed.md` (then `-changed-2`…), and a new one is written. In `deliver --dry-run`, what the real run will do. |
| `DELIVERY_LINK_FAILED` | The files are intact, but `entrega/` could not be rebuilt. |
| `DELIVERY_SWEEP_RMDIR_FAILED` | An empty folder in `entrega/` could not be deleted. |
| `DELIVERY_SWEEP_UNLINK_FAILED` | A text or an unfinished copy in `entrega/` that is no longer in the plan could not be deleted (on Windows, a file open in an editor). It stays until the next `deliver`. A clip or a contact sheet that could not be deleted is a conflict: it stays with the other files of its clip, and the command fails and names it. |
| `DEPRECATED` | Something that still works but goes away in a future version (see [Deprecation](#deprecation)). |
| `EMPTY_STORYBOARD` | `review` generated a Storyboard with no items. |
| `ENUM_UNKNOWN` | An open enum field (component type, level) has a value that this version does not know: that item is not used (but `recipe --action show` checks its bytes like those of the others), and everything else goes on. |
| `ENV_FILE_SHADOWED` | There are two `.env` files; only the first in the order was read. |
| `ENV_GB_HOME_IGNORED` | The `.env` that was read sets `GB_HOME`, but the `home` of the trusted profile already decided the personal folder; the `.env` line was ignored. |
| `ENV_VALUE_IGNORED` | `GB_OUTPUT` has a value other than `json`; it is ignored and the output is still JSON. |
| `FFMPEG_PROBE_FAILED` | The ffmpeg filters could not be probed; `drawtext` is treated as not available. |
| `FILE_TYPE_MISMATCH` | `resolve --file`: the name of the file says one type (`.png`) and its content is another (a video). It was imported by its content. |
| `LIBRARY_INDEX_UNREADABLE` | The library of learnings could not be read; its hints were left out. |
| `LIBRARY_WRITE_FAILED` | A learning could not be written to the library. |
| `LICENCE_NOT_TRANSFERRED` | `init --recipe` copied a component without its license. |
| `LOCAL_COPY_READ` | `inspect`: the source has no public metadata, and the file that a plugin route brought to the private cache was read. |
| `LOG_UNAVAILABLE` | `diagnostics.jsonl` could not be written. |
| `LONG_SOURCE` | `inspect`: the source is long; the message gives the minutes. |
| `MARKETPLACE_ENTRY_INCOMPATIBLE` | An entry in a marketplace index was left out: this version does not understand one of its keys, one of its extension types or its id. The other entries go on. |
| `MEDIA_PROBE_FAILED` | `analysis --action register`: ffprobe did not read the media (the command exits with `1`). |
| `MIGRATE_BROLL_EXISTS` | `migrate`: there is already a `broll/` with files, and it becomes the folder of the final clips. |
| `OLD_SHAPE` | A folder, file or variable in an old shape (`assets/composicoes/` of the project, `components/` and `templates/` of the client, `template.lock.json`, the `GETBROLLS_X` environment variables, these only in `doctor`) is not read. The message gives the fix to do by hand (rename or move the folder, delete the file, or replace `GETBROLLS_X` with `GB_X`); `migrate` only adopts layout 1 and does not move folders. |
| `FILE_TYPE_CORRECTED` | `resolve --file` of a file that version 2.6.5 or older recorded with the wrong type, because it went by the name: a photo named `.tif` or `.jfif` recorded as a video, or a video named `.png` recorded as a photo. The same record now has the right type, with no range and no preview. The message says what happened to the decision that it had: an approval has to be asked again, a rejection stays. |
| `PLUGIN_ENV_TOOLCHAIN` | A plugin variable in the `.env` has a name that system tools read; it reaches only the plugin. |
| `PLUGIN_PATH_CHANGED` | A folder in `permissions.paths` does not match the one recorded in the pin and is ignored. |
| `PLUGIN_SELECTION_BLOCKS` | `plugins --action install` installed and enabled the plugin, but the session selection (`plugins` in the profile or `GB_PLUGINS`) keeps it off. |
| `PLUGIN_PIN_OUTDATED` | The pin of a plugin comes from an old version; run `plugins --action enable` again. |
| `POST_WITHOUT_VIDEO` | `resolve` of a post whose page lists only sound (a photo post with music, for example): the link is recorded, but there is nothing to preview or cut. |
| `PREVIEW_LIMITATION` | The preview was generated with a limitation (only a still reference, for example), or `resolve --file` recorded an HDR file, whose colors the preview does not convert. |
| `PROVIDER_ERROR` | A source failed and the command ended in an error. |
| `PROVIDER_FAILED` | A source failed during the search; the others went on. |
| `RECIPE_CLUTTER` | `recipe --action show` found system clutter in a sealed version (a `.DS_Store`, or the macOS `._<name>` next to a file of the version): it is not opened and does not count in any sha256, and the version is still intact. Any other extra item still counts as a problem. |
| `RECIPE_FREEZE` | Sealing the recipe wrote the version with a caveat (a component that is named but was not found, a file or folder that did not become read-only). |
| `RECIPE_LOCK_DRIFT` | An item found today does not match `recipe.lock.json` (another sha256, it is gone, or the lock is not the one of `project.json`). |
| `RECOVERED_WRITE` | An interrupted write was completed before the command. |
| `REFERENCE_POSTER_MISSING` | The reference has no poster image. |
| `RULES_LAYER_IGNORED` | A layer of `RULES.md` was ignored. |
| `RULES_UNAVAILABLE` | `queue` (`add`, `mark`, `resume`, `status`) went on without `RULES.md` for the pacing; `queue next` refuses (see "Queue"). |
| `SMALLER_VERSION` | `inspect`, `preview` or `fetch`: the file that came is smaller than the best one of the source. The largest version is over the download limit and the next one was used (NASA), or the photo came smaller than the size recorded for it; the message gives both sizes. |
| `SOURCE_CACHE_STALE` | The source cache of a candidate has a different sha and was not reused. |
| `SOURCE_INDEX_UNREADABLE` | The index of private sources was unreadable and was treated as empty. |
| `EMBEDDED_PLAYER_DECOY_POSSIBLE` | `resolve` of a page with an embedded player: the player script shows a sign of anti-download protection, which serves an alternative video to whoever downloads. The candidate was recorded, and the preview must be compared with the video on the page before you approve. |
| `EMBEDDED_PLAYER_GUESSED` | `resolve` of a page with an embedded player: the player script was found only by its file name, with no player element on the page and no `/players/<id>/` folder in the path. The link may be an example link from a player library, and the preview must be compared with the video on the page before you approve. |
| `VIDEO_360` | `inspect`: the title or the tags say that this is a 360° video. |
| `WHOLE_FILE_DOWNLOADED` | `inspect`: the source has no public metadata, so the whole file was downloaded to the private cache; the message gives the size. |
| `YTDLP_WARNING` | A warning passed on from yt-dlp, without its advice to pass cookies or a password. When yt-dlp cannot run YouTube's player code, one short warning takes the place of its JavaScript stack and names the command that updates yt-dlp. |

## Problems of `analysis --action check`

`analysis --action check` returns its own list of `problems`, each with the file (`path`), a
`code` and the place inside the file (`where`). The list is an open enum (a new code is additive):

<!-- analysis-problems -->
| `code` | When |
|---|---|
| `ABSOLUTE_PATH` | A text of the file is a whole path of a machine. |
| `DUPLICATE_ID` | Two markers with the same id, or two media with the same id or path in the index. |
| `DUPLICATE_KEY` | The same key twice in one object. |
| `EXPECTED_OBJECT` | The JSON is not an object. |
| `FILE_TOO_LARGE` | The file is over the size that the reader accepts. |
| `FILE_UNAVAILABLE` | The file could not be opened or read. |
| `IDENTITY_MISMATCH` | The `media_id` does not come from the `sha256` of the media. |
| `INVALID_INTERVAL` | An `end` comes before its `start`. |
| `INVALID_JSON` | The file is empty, is not UTF-8 or is not valid JSON. |
| `INVALID_TIME` | A time is missing, negative or not a number. |
| `MEDIA_ID_MISMATCH` | The file belongs to another media, not to the one of its folder. |
| `MISSING_FILE` | The index names a component whose file is not there. |
| `MISSING_REASON` | A component that failed or was skipped does not say why. |
| `NEWER_SCHEMA` | A newer version of getbrolls wrote the file. |
| `NONFINITE_NUMBER` | `NaN` or `Infinity` in the place of a number. |
| `NOT_REGULAR_FILE` | A folder or a special file in the place of a file. |
| `ORPHAN_MEDIA` | The folder of a media that the index does not name; only the person deletes it. |
| `SCHEMA_MISMATCH` | The file declares the schema of another document. |
| `SCHEMA_VIOLATION` | A field is missing, unknown or of the wrong type. |
| `SECRET_FIELD` | The name of a field says that it holds a secret. |
| `TEXT_TOO_LONG` | A text is over the size that the reader accepts. |
| `TOO_DEEP` | Too many levels of objects and lists. |
| `UNKNOWN_FILE` | A file or folder that does not belong to `analysis/`. |
| `UNKNOWN_SCHEMA` | The `schema` is missing or is not one of getbrolls. |
| `UNKNOWN_SPEAKER` | A turn names a speaker that is not in the list. |
| `UNSAFE_LINK` | A link in the place of a file or folder, or a file with a second name on disk. |
| `UNSAFE_PATH` | A path that is not relative, or that leaves the project. |
| `WORD_COUNT_MISMATCH` | `word_count` is not the number of words. |
<!-- /analysis-problems -->

## `event=op` lines in `getbrolls.log`

Every side effect of the core goes through a single path (`getbrolls.effects`): a file written,
replaced or deleted, a folder created, a process run or stopped, a network request, a local
server, plugin code loaded. Each one leaves **one** `event=op` line in the `getbrolls.log` that
the command already uses (the one of the project or the one of the installation), with the same
redaction and rotation as the other lines. A structural test refuses any primitive that is called
outside that path.

| Field | What it carries |
|---|---|
| `operation` | A short, fixed name `<area>.<verb>`: `fs.write`, `fs.replace`, `fs.rename`, `fs.unlink`, `fs.rmdir`, `fs.rmtree`, `fs.mkdir`, `fs.copy`, `fs.link`, `proc.run`, `proc.spawn`, `proc.kill`, `net.get`, `net.download`, `plugin.load`, `plugin.install`, `plugin.remove`, `code.import`, `server.start`, `server.stop`, `server.save`, `ledger.commit`, `migrate.apply`, `deliver.place`, `export.place`. |
| `target` | The target, redacted (rules below). |
| `outcome` | `ok`, `error` (an I/O error, a tool that failed or a bug), `refused` (the operation refused: invalid data, a lock that is held, wrong usage) or `skipped` (there was nothing to do, or an attempt failed in the expected way and the command went on by another route: a hardlink across volumes that becomes a copy, a name already taken that becomes the next number; the line is then INFO and carries `fallback` with the reason, such as `exdev` or `eexist`). |
| `duration_ms` | Duration in milliseconds. |
| `error_code` | On failure, the code that the exception has in the [Error codes](#error-codes) table: `IO_ERROR` (file, folder, network), `INVALID_DATA` (data refused, or an external tool that failed or timed out, as when the command turns it into a provider error), `LOCKED`, `USAGE_ERROR`, `PREREQUISITE_MISSING`, `INTERRUPTED`; `INTERNAL_ERROR` only for a bug. `-` on success. |
| `error` | On failure, only the class name of the exception, never the message; `-` on success. |
| `command` | The subcommand that ran the operation, to join with `command_start`/`command_end`. |
| extras | Only these, when they make sense: `exit` (exit code of the process), `bytes`, `count`, `errors` (failures inside a set), `fallback`, `sha12`, `pid`, `port`. |

Rules for `target`: a path is shown relative to the project (`brolls/manifest.json`), to
`$GB_HOME` (`$GB_HOME/plugins.json`), to the cache (`$GB_CACHE_DIR/…`) or to an explicit
`$GB_RUNTIME_DIR`. Every part of the path that is not a name the core itself gives
(`brolls`, `entrega`, `manifest.json`, `ORIGEM.md`…) becomes `#` and 8 hexadecimal digits of an
HMAC-SHA256 of that part. The key is drawn at random for each installation
(`$GB_HOME/.log-salt`, 0600, created by the first line that needs it and never written to the
log). So the beat folder made from the title, the clip named after the shot, the candidate id and
the folder of a client never appear (`entrega/#3fa2c1d9/#91bc02e4.mp4`), a dictionary of names
cannot undo the hash without the key, and on the same machine the lines about the same file still
match. Only the last name keeps its extension, and only a known one (`mp4`, `mov`, `jpg`, `json`,
`md`, `srt`…); a folder such as `reviewer.notes` keeps nothing.

The same key makes the hash of the name of a file outside every known folder, in a message, in a
log line or in `diagnostics.jsonl` (`<folder outside the project>/#3fa2c1d9.mp4`), but only when
the key already exists: naming a file never creates the key (a command that only reads, such as
`status` on a locked folder, writes nothing in `$GB_HOME`). Without the key, the process uses one
of its own, without writing it and without a warning, and that hash changes from one run to the
next. In an I/O error, a file inside the `--project` that was typed (or a folder above it) is
shown as the person typed it (`~/locked/proj/brolls`, `~/locked`), and so is the file or the folder of
another option (`--file ~/Downloads/decisions.json`); what is inside that folder goes by its label when it has one.

The key is created by the first line that needs it: if `$GB_HOME` does not exist yet, that line
creates it (0700) only to hold `.log-salt`. When the key is a link (never followed), the folder is
read-only or the system has no way to write the key, the process uses a key of its own and warns,
once for each reason, with
`event=log_salt_unavailable reason=link|readonly|unreadable|nolink|busy|malformed` (plus `last=` and `errno=`, which
say what failed last; the `reason` field belongs to the log and is not a `reason_code` of the contract).
A malformed key gets a warning (`malformed`) and is replaced with a new one (written apart and put in place in
one step), under a lock (the `flock` of `$GB_HOME` itself; on Windows, `$GB_HOME/.getbrolls-salt.lock`),
so that several processes never end up with different keys. A process that loses the race to repair it (on Windows, a sharing or
lock violation while another process replaces the file, or a file caught in the middle of the replacement) reads the file
again, for about 5 s, and ends with the key that was written. Only if that time runs out (`reason=busy`) does it use
one of its own. A failure that is not a wait for another process gives up with the true reason after a few attempts
(`readonly`: the folder does not accept a file; `unreadable`: the file cannot be read). Without hardlinks (exFAT, some
SMB shares), the key is created directly under its final name with `O_EXCL`.
`doctor` shows the state in `install.log_salt` (`ok`, `missing`, `readonly`, `link`, `malformed`, `unreadable`).
`readonly` means that the key does not exist and the folder that would hold it does not accept a file, which `doctor`
checks by creating and deleting a test file.

For a path outside the project, `$GB_HOME`, the cache and an explicit `$GB_RUNTIME_DIR` (the person's media, the
folder of a client, a temporary folder), only the hash of the whole path is shown (`#a3e1d325.mov`). A URL shows only
its host (`api.pexels.com`), as in the whole log: its path can be the credential itself (a webhook, a share link, the id of a
file). A process shows only the name of its executable, without `.exe` (`yt-dlp`), never the
arguments; a command given as a single text (`shell=True`) shows its first word. A plugin shows
its id, and the address of the server shows as `127.0.0.1:<port>`; a text that does not have the
form of an id (with a space, with `=`, too long or that looks like a token, such as `ghp_…` and
`sk-…`) shows only as a hash. File contents, tokens, values of environment variables and the
command line never go in.

`proc.run` with `outcome=ok` means that the process ran; its result is in
`exit`. An operation that changes nothing (a folder that already exists, a file that is already gone)
produces no line. A set of writes made at once (the manifest and each candidate) comes out as
one `ledger.commit` line, with `count`; an operation that fails inside the set gets its own
warning line and counts in `errors`, even when the command goes on. The log never breaks the
operation: if the file cannot be written, the line is dropped and the command goes on. These
produce no `event=op` line: writing `getbrolls.log` itself (it does not record itself), writing
`diagnostics.jsonl` (it is the audit log), and opening and locking the lock files
(`.command.lock`, `.plugins.lock`, `index.lock`…; a lock that is held already shows as
`lock_busy`). Deleting a lock file produces `fs.unlink` like any other: the stale lock of the
library index (`$GB_HOME/library/index.lock`) and the `.command.lock` of a refused `init`.

Duration: every line that measures a time carries `duration_ms`. The `event=op` line carries only that one. The
lines that already carried `ms` (`command_end`, `request`, `subprocess`, `fetch`, `setup_*`,
`git_*` and the others with a duration) carry both, with the same value, in this version (`ms` goes away in
2.7). The lines about waiting for a lock (`lock_busy`, `library_lock`) carry `waited_ms` and also
`duration_ms`. `wait_s` (the planned pause before a request is repeated) is not a measured time and
stays as it is; a line with no time at all does not get the field. `command_end` also gets `outcome`
(`ok`/`error`), next to the usual `status`, and `reason` when the error carries a `reason_code`. `command` is the CLI command, also in the lines
that the `serve` server writes (`command=serve`).

## `event=library` and `event=library_lock` lines

The personal library (`$GB_HOME/library`) leaves two kinds of line of its own in the `getbrolls.log` of the
command (the one of the project or the one of the installation), with the same redaction and rotation as the
others. They carry no search term, note, client or path.

`event=library` (level INFO) comes out once per use of the library:

| Field | What it carries |
|---|---|
| `action` | `learn` (the three forms of `learn`, and the search with no results that `search` saves on its own), `search` (`library --search`) or `hints` (the `library_hints` that `search` attaches). |
| `entries` | How many entries were written (`learn`: `1`) or returned (`search`: assets, searches and preferences added up; `hints`: the number of hints). `0` with the library off. |
| `disabled` | `True` when `GB_LIBRARY=off` turned the library off and nothing was read or written; `False` in normal use. |

`event=library_lock` describes the lock of the index (`$GB_HOME/library/index.lock`). Only the normal
case is at level DEBUG; the rest is worth a look:

| Field | Level | When it comes out |
|---|---|---|
| `waited_ms`, `timeout=False` | DEBUG | The lock was taken; `waited_ms` is the wait (and `duration_ms` repeats the value). |
| `waited_ms`, `timeout=True` | WARNING | 10 s went by without getting the lock: the command ends with `LOCKED`. |
| `stale_swept` | INFO | How many `index.lock.stale.*` leftovers older than 2 minutes were cleaned up by the process that held the lock. |
| `foreign_lock_kept` | WARNING | At release time, the file under that name was already the lock of another process; it was left as it was. |
| `fresh_lock_kept` | WARNING | While this process took over a stale lock, the new lock of another process was removed by mistake, and a third process has already taken the name: the lock of that third process stays where it is. Carries `reason`. |
| `fresh_lock_restored` | WARNING | The new lock of another process went back to its name, recreated with the same age (a system without hardlinks). Carries `reason`. |
| `fresh_lock_aside` | WARNING | The new lock of another process could not go back and was left aside; the command refuses with `LOCKED` instead of going in at the same time. Carries `reason`. |

`reason` is the short description of the system error, without a path. If the lock is held for more than
10 s, wait for the other run to finish and try again; delete `index.lock` only if no
run is in progress.

## Read-only commands

These commands never take the project lock, never create `brolls/` and never write
in the project:

| Command | Note |
|---|---|
| `status` | Opens the manifest without recovering a pending write. |
| `serve` | Only serves files, in the foreground. `serve --background` writes `brolls/.serve.pid` and `.serve.log`, holds `brolls/.serve.lock` while it starts, and `--stop` deletes `.serve.pid`. |
| `brief` | Reads `BRIEF.md`, `RULES.md` and the existing manifest. |
| `doctor` | Diagnoses the installation; `--project` creates nothing. |
| `setup` | Writes only in the runtime (`$GB_HOME/runtime` or `GB_RUNTIME_DIR`), never in a project. |
| `x` | A plugin command, which reads the project through copies. The only write in the project is the plugin's own, in `analysis/` (analysis components and markers, through the SDK API), under the lock of `analysis/`: never the project lock, never `brolls/`. |
| `capabilities` | Describes the parser and the plugin manifests. |
| `profile` | `trust`/`untrust` write only `$GB_HOME/trusted-profiles.json`. |
| `rules` | Shows the rules in effect (the global `RULES.md` and the one of the project). |
| `library` | `--search` looks only in the personal library (`$GB_HOME/library`), in the context of `--project`. In a project with `client` in `project.json` (or, without `project.json`, the `cliente` of `ROTEIRO.md`; if that is not a slug, `learn` refuses and the search stays only in the person's own context), the response carries `scope: "client:<slug>"` and only the entries saved under that client or without a client. Without `client`, the `scope` key does not appear and only the entries that have no client apply. An entry of another client never appears, neither in the `library_hints` of `search` nor in the `providers` counters (the stored counter covers only the entries without a client; the counter of a client is rebuilt from the searches of that client). `learn` writes the project's `client` in the entry (and refuses an unreadable `project.json`, so that the entry does not apply to everyone). |
| `references` | Reads the references already decided in the project, without recovering a pending write. |
| `providers` | Lists the sources and what is configured; does not touch a project. |
| `environment` | `list` reads only the inventory of the official bridges (manifest and pin), without running their code. |

And these actions:

| Command | Actions that only read |
|---|---|
| `analysis` | `list`, `check` |
| `assets` | `list`, `where` |
| `client` | `list`, `show` |
| `migrate` | `plan` |
| `plugins` | `list`, `marketplace-list`, `search` |
| `queue` | `status` |
| `roteiro` | `check`, `plan` |
| `recipe` | `list`, `show` |
| `template` | `freeze`, `list`, `show` (they only refuse: `list` and `show` name the new command, and `freeze` has no replacement yet) |

`plugins --action check` is not in the list: it runs the plugin's `register()` (third-party code, with no
sandbox), and the core does not guarantee that this code does not write. Its mark is `G`.

`analysis --action register` writes only under its own lock (`analysis/.lock`), never
under the project lock. `init` and `migrate` take the lock only after they validate everything: a
refused `init` leaves no folder, no `brolls/` and no lock behind.

The stage commands (`preview`, `approve`, `permit`, `reject`, `fetch`, `verify`,
`review`, `import-review`, `remember` and `deliver`) never create the project folder. With
a `--project` that does not exist (a typo), they refuse with `INVALID_DATA`
("Project not found at … (the folder does not exist); no file was created") before the lock and the
log, and the event goes to `$GB_HOME/diagnostics.jsonl`. In a folder that already exists, even
without `brolls/`, they run as always (`review` builds the empty Storyboard). `search`,
`resolve`, `init`, `init-rules`, `init-brief`, `roteiro` and `queue` still create the
project, the folder included.

`capabilities --json` repeats these lists in `read_only` and `read_only_actions` of
each command.

Each action has a write mark in `scripts/getbrolls/write_marks.py`: `L` (only reads), `0` (only
`$GB_HOME/private`), `G` (writes without an ok, only in a getbrolls area), `OK` (preview and
`--yes --expect`), `OK1` (the ok only in the condition that the command states) and `P` (human gate). A
test checks that every action of the surface has one mark, and only one, and that it agrees with the runtime's
read-only tables in both directions. `browser-plan` takes the lock and writes `brolls/` and
`output/playwright/` (mark `G`), so it is not read-only; `serve --background` and
`serve --stop` write and delete `brolls/.serve.pid` and `.serve.log` (`G`), and the first one creates
`brolls/.serve.lock`; `--dry-run` of `deliver`, `search` and `export` writes no data and no state (`L`).

## No prompts: `--yes` and `--expect`

The CLI **never opens a prompt**. What needs human confirmation is done in two
steps:

1. without `--yes`, the command shows the preview (what would be written, permissions, origin) and
   a sha256 of the content shown, and writes nothing;
2. after the person has seen the preview, the same command with `--yes --expect <sha256>`
   writes, and refuses if the content changed since the preview.

This applies to `plugins --action install|update` (always `--yes --expect`),
`plugins --action enable` (`--yes`; plus `--expect` when the content changed since the
pin), `plugins --action remove` (`--yes`), `profile --action trust`
(`--yes --expect`) and `roteiro --action review` (`--expect` with the `review.sha256` that
`check` and `plan` return). `migrate --action plan` and `--dry-run` (in `export`,
`search` and others) follow the same idea: they show without writing.

An agent never passes `--yes` without showing the preview to the person.

## `capabilities --json`

`getbrolls capabilities --json` describes this installation. It is generated from the parser itself and
from the runtime tables (nothing is written by hand per command), with no network access and no machine path.
Top-level keys:

| Key | Content |
|---|---|
| `schema_version` | Version of this manifest (`1`). |
| `name`, `version`, `prog` | `getbrolls`, the installed version and the name of the program. |
| `invocation` | How to call this installation: `argv` (`python3 scripts/gb.py` in the checkout, `getbrolls` in the package) and `module` (`python3 -P -m getbrolls`, only outside the checkout). |
| `output` | The stream contract in one line. |
| `global_options` | Options that apply to every command. |
| `commands` | One object per command: `name`, `summary`, `requires_project`, `project_alternatives` (groups of flags that replace `--project`, such as `[["--client", "--slug"]]` in `init`), `read_only` (`true`, `false` or `"by_action"`), `read_only_actions`, `options` and `positionals`. Each option carries `flags`, `dest`, `required`, `takes_value`, `repeatable`, `choices`, `default`, `type`, `help` and `hidden`. |
| `exit_codes` | The [exit code table](#exit-codes): `code`, `name`, `meaning`. |
| `error_codes` | The [error code table](#error-codes): `code` and `exit`. |
| `plugin_commands` | Commands of enabled plugins: `plugin`, `command`, `status`, `argv`. |
| `plugins_problems` | Plugins that are neither enabled nor turned off on purpose (invalid, failed, suspended…), with `status` and `reason`. |
| `plugins_error` | Only when the plugin inventory could not be read. |
| `marketplaces` | Pinned marketplaces: name, commit of the index, how many plugins, `allowed` by the profile, `official` (whether it is the official index) and a cache problem, if there is one. |
| `marketplaces_error` | Only when `$GB_HOME/marketplaces.json` could not be read. |
| `environments` | The environment bridges that come with getbrolls (today `hyperframes`): `id`, `version`, `kind` (`bridge`), `readback` (`files`), `origin` (`official`), `sha256` (the core's pin) and `status`; the same list as `environment --action list`, without the reason. |

`capabilities` only adds keys; an existing key does not change its meaning without
a higher `schema_version`.

Without the data files of the installation (schemas, official plugins), `capabilities`
has nothing to describe: it exits with `4` and `error_code: "PREREQUISITE_MISSING"`, like
the other commands. `doctor` still answers and says what to reinstall.
In `setup` and in `setup --check`, each item of `steps[].commands` is a single command that runs
as is in the terminal; the alternative (reinstall with pipx) and what depends on a choice
(clone again or reinstall the plugin) stay in the text of `note`.
A Python outside 3.11 to 3.14 is an item named `python`, the first of `steps` and of `summary.missing` in
`doctor`: `ready` is false, because `setup` refuses to build the runtime with it.
With a venv in use (`GB_VENV_PATH`, `GB_RUNTIME_DIR`) and without those files, the `venv` block of `doctor` carries `status: "skipped"` and `reason: "install_data_missing"`: without the pins there is nothing to compare, and the "installation data" item of `summary.missing` is the one that counts.

## Environment variables

The names are `GB_*`. The only old name that still works is `GETBROLLS_CACHE_DIR` (from 2.5, read only from
the process environment, deprecated). In the `.env`, only the `GB_*` name is accepted.

| Variable | What it is for |
|---|---|
| `GB_HOME` | Personal folder (`~/.getbrolls`): global `RULES.md`, library, plugins, clients, runtime. Set it in the environment; in a `.env` it is deprecated. |
| `GB_ENV_FILE` | Which `.env` to read. Only from the process environment. |
| `GB_PROFILE` | Path of `getbrolls.toml`, or `off`. Only from the process environment. |
| `GB_PROFILE_SHA256` | sha256 of the profile that the parent process checked, passed on to its children. Only from the process environment. |
| `GB_RULES_FILE`, `GB_BRIEF_FILE` | Alternative path of `RULES.md` and of `BRIEF.md`. |
| `GB_LIBRARY` | `off` turns off the global library. |
| `GB_PLUGINS` | List of ids that the session loads, among the enabled ones with a valid pin and the official ones; `off` turns them all off, the official bridge too. |
| `GB_RUNTIME_DIR` | Folder with `.venv/` (yt-dlp) and `.tools/` (Playwright). |
| `GB_CACHE_DIR` | Folder of the local cache (the old name `GETBROLLS_CACHE_DIR` is still read from the environment). |
| `GB_FFMPEG_PATH`, `GB_FFPROBE_PATH`, `GB_YTDLP_PATH`, `GB_VENV_PATH` | Pin executables and the venv: an explicit path always wins over discovery, and an invalid pin is an error. |
| `GB_PREVIEW_MODE`, `GB_GIF_SCOPE`, `GB_GIF_WIDTH`, `GB_GIF_FPS`, `GB_GIF_COLORS`, `GB_GIF_MAX_MB`, `GB_PREVIEW_MAX_SECONDS`, `GB_SCAN_MAX_SECONDS`, `GB_STATIC_FRAMES` | Previews. |
| `GB_FONT_FILE` | TrueType font for the labels of the contact sheet. |
| `GB_PACE_MIN_S`, `GB_PACE_MAX_S`, `GB_MAX_PER_HOUR`, `GB_MAX_PER_DAY`, `GB_YTDLP_SLEEP` | Pacing of the social queue and pauses of yt-dlp. |
| `GB_LOCK_WAIT_S` | Seconds that a command waits for a project that another command is using, before `LOCKED` (0 to 3600; default 0, refuses at once). |
| `GB_DELIVERY_COPY` | `1` makes `deliver` copy the clips instead of creating hardlinks. The contact sheets are always copies. |
| `GB_LOG_LEVEL` | Level of the `getbrolls.log` of the project and of the installation (`DEBUG`, `INFO`, `WARNING`, `ERROR` or `off`). |
| `GB_LOG_STDERR` | `1` mirrors `getbrolls.log` to stderr. |
| `GB_OUTPUT` | `json` forces machine output (today the output is already always JSON); another value changes nothing, but the command warns with `ENV_VALUE_IGNORED`. |
| `PEXELS_API_KEY`, `PIXABAY_API_KEY`, `YOUTUBE_API_KEY` | Optional source keys. |

The values and limits of the settings are in [`.env.example`](../.env.example).

## Precedence: `.env`, profile and default

Which `.env` applies (only one is read):

1. `--env-file <file>`;
2. `GB_ENV_FILE`;
3. the `.env` in the installation folder (checkout);
4. `$GB_HOME/.env`.

With two `.env` files present, the first in the order applies and every command warns with
`ENV_FILE_SHADOWED`. An explicit file that does not exist is a usage error (`2`).

Which `getbrolls.toml` profile applies: `--profile <file>`, then `GB_PROFILE`, then
the first `getbrolls.toml` going up from `--project` and, last, from the current folder;
`off` turns it off. The profile applies only when it is trusted (it came from `GB_PROFILE`, it is
`$GB_HOME/getbrolls.toml` or it was trusted with `profile --action trust`).

Which value wins, field by field:

1. command-line flag;
2. process environment;
3. the `.env` chosen above;
4. the profile;
5. the default.

The `home` of the profile is applied before the `.env` is chosen (it decides which
`$GB_HOME/.env` is read). That is why, only for `GB_HOME`, the `home` of a trusted profile
wins over the `.env`: a `GB_HOME` in a `.env` outside `$GB_HOME` (checkout, `GB_ENV_FILE`,
`--env-file`) is ignored and the command warns with `ENV_GB_HOME_IGNORED`; the process
environment still wins over the profile. `doctor` shows the folder that applied in
`install.gb_home` and where it came from in `install.gb_home_source` (`env`, `env_file`, `profile`
or `default`). `plugins` in the profile is a ceiling: it only narrows `GB_PLUGINS`; a plugin that is
left out appears as `disabled` with the reason "turned off by the workspace profile (getbrolls.toml
`plugins`)" and `plugins --action list` says `"selection": "profile"`.
`profile --action show` shows each value with where it came from (`env`, `env_file`, `profile`,
`default`).

### Proxy in `doctor`

`doctor` carries `install.proxy`, an additive and optional key: it appears only when there is a proxy variable in the environment (readers ignore a key they do not know):

```json
{"env": ["HTTPS_PROXY", "NO_PROXY"], "honored_by": ["curl", "yt-dlp", "browser"], "ignored_by": ["http"],
 "hint": "curl and yt-dlp use the proxy from the environment for HTTPS transfers; the browser follows the system proxy, not the one in the environment; the internal HTTP transport connects directly"}
```

- `env` lists, in alphabetical order, the names that are set (and not empty) among `HTTP_PROXY`, `HTTPS_PROXY`, `ALL_PROXY` and
  `NO_PROXY`, in the spelling they have in the environment (`https_proxy` also works for `curl` and `yt-dlp`). It never carries
  the value, which can hold a user name and password. With none of these variables, the `install.proxy` key does not exist.
- `honored_by` and `ignored_by` are fixed: `curl`, `yt-dlp` and the browser, programs that getbrolls only launches, are the ones
  that can use a proxy; the internal HTTP transport (`http`, the one for the source APIs) ignores the one in the environment on purpose and
  connects directly to the address it checked. The list does not promise that each one uses the variable that is set: `curl` and
  `yt-dlp` apply only `HTTPS_PROXY` and `ALL_PROXY` (in upper or lower case) to the HTTPS transfers of getbrolls, and `HTTP_PROXY` works only
  for `http://` addresses; the browser follows the system proxy, not the one in the environment.
- `hint` exists only when `HTTPS_PROXY` or `ALL_PROXY` (in upper or lower case) is set; `HTTP_PROXY` and `NO_PROXY`, alone,
  appear in `env` without the hint.

The proxy does not change `ready`, `summary` or the exit code of `doctor`, and it creates no `error_code` and no `warnings`.

## Deprecation

- A name that goes away (command, flag, key, variable) still works as an alias for
  **at least one minor version**, and each use of it adds a
  `DEPRECATED` warning to `warnings` that says what to use instead and in which version the alias goes away.
- A change of exit code or of `error_code` goes into the tables of this document
  together with the change in the code; `tests/test_cli_contract_doc.py` checks both.
- A new field in the JSON of a result, of an error or of `capabilities` is additive: readers
  must ignore an unknown key.

Deprecated today: `GB_HOME` set in a `.env` outside `$GB_HOME` (works until 2.7,
with a `DEPRECATED` warning); the name `GETBROLLS_CACHE_DIR` (read from the environment, never from the
`.env`; works until 2.7, with a `DEPRECATED` warning when it is the one that decides the folder); the `ms` key of the `getbrolls.log` lines, which goes away in 2.7 (use `duration_ms`,
already written together with it; the log is not output of the CLI, so there is no `DEPRECATED` warning).

An old name (command, action, flag, key or folder) does not get an alias. It is refused with a message that gives
the new way (or, when the new command does not exist yet, says that there is no replacement in this version). For
what is on disk, the warning is `OLD_SHAPE`, with the fix to do by hand. The
`GETBROLLS_X` variables (except `GETBROLLS_CACHE_DIR`) do not work, as in 2.5; only `doctor` warns with
`OLD_SHAPE`, with the name of each one that is still in the environment.

### Reserved for 2.7

A common envelope for every result, `{"schema_version", "ok", "data", "error"}`,
is reserved and will be added in an additive way. Until then, the result is the JSON of the command
itself, as described above.
