---
type: documentation
status: current
created: 2026-09-26
updated: 2026-09-26
tags: [get-brolls, code-style, python]
---

# Code style

The base is the [Google Python Style Guide](https://google.github.io/styleguide/pyguide.html) (CC BY 3.0), with the adaptations below for the getbrolls stack. All the code in the repository follows this guide. A rule here wins over the Google guide, and the neighboring code wins over both when the topic is not covered: **be consistent**.

## Stack

- **Runtime:** Python 3.11+ and **only the standard library**, with no runtime dependency; the example plugins follow the same rule. External tools (FFmpeg, yt-dlp, Playwright, engine CLIs) are called as a process, never imported.
- **Quality:** `ruff check` (rules in `pyproject.toml`), `ruff format` (the formatter; do not use Black or yapf), `pyright` in `basic` and `pylint` (rules in `[tool.pylint]` of `pyproject.toml`; tests with `tests/pylintrc`). All pinned in `requirements-dev.txt`.
- **Tests:** `unittest`, no network, with synthetic media. `bash scripts/check.sh` runs all the checks.

## Language rules

- **Lint:** code goes in with ruff and pylint clean. A suppression stays **on the line**, names the rule and says why: `# pylint: disable=broad-exception-caught  # isolates the plugin's code` and `# noqa: BLE001 - …`. Module-level suppression is only for legacy code that is already documented.
- **Imports:** `from .module import name` is the convention of the package. An import inside a function is allowed on purpose, because it keeps the CLI fast to start, loads a platform module (`msvcrt`) only where it is needed and, in tests, lets `import _isolation` come before everything. Forbidden: `import *`, an unused import without a reason, reimport.
- **Exceptions:** use the ones from the core (`ValueError`, `PluginError` and the CLI's own) with a message in English for the person. `ValueError` is invalid data (the CLI returns it as `INVALID_DATA`, exit 1) and `TypeError` is a bug (`INTERNAL_ERROR`, exit 3): ruff asks for `TypeError` for a wrong type (TRY004), so where the invalid data is a wrong type the line takes `# noqa: TRY004` with the reason. A bare `except:` is forbidden. `except Exception`/`BaseException` only with a reason on the line, such as the isolation of a third-party plugin. Re-raise with `raise … from` when the cause matters, and with `from None` when the chain would leak an internal detail.
- **Global state:** no mutable globals. Module constants in `UPPERCASE_WITH_UNDERSCORES`.
- **Default value:** never mutable (`[]`, `{}`); use `None` or a tuple.
- **True/false:** implicit false for collections (`if not items:`), `is None` for `None`. `type(x) is dict` is fine when the intent is to refuse `bool` and subclasses while validating JSON; otherwise, `isinstance`.
- **Comprehension:** for simple cases. With more than one `for`, or a condition that takes effort to read, write the loop.
- **Types:** annotations are required in the public API of the SDK (`getbrolls.sdk`) and recommended everywhere else; `pyright` must pass.
- **Advanced features:** no metaclass, no touching another object's `__dict__`, no `exec`. The documented exception is the plugin loader, which exists for that.
- **Processes:** always an argv list, no `shell=True`, with a timeout when the wait can hang, and a minimal environment when the process does not need the CLI's.
- **Imports between modules of the package:** `scripts/getbrolls` is organized in layers (base, core, services, plugin contracts, domain, plugin host, features, commands, entry). A module import points to the same layer or to a lower one, and the graph has no cycle. Going up a layer is only allowed inside a function, as a deliberate deferral, and is recorded with a reason in the allowlist. `tests/test_import_rules.py` checks the rules against the table and the allowlist in `tests/import_rules/`: a new module goes into `layers.txt`, the allowlist and the ratchet can only shrink, and two modules that import each other must be in `pairs_accepted.txt`. Plugins import only `getbrolls.sdk`, and `tests/test_sdk_surface_frozen.py` freezes what the SDK and the CLI expose.

## Style rules

- **Written language:** code, comments, docstrings, messages and documentation are in English. Portuguese stays only in the Portuguese editions (`README.pt-BR.md`, `docs/MANUAL.pt-BR.md`, `.env.example.pt-BR` and the short "Português" sections of other files), in names that are data (such as the `ROTEIRO.md` keys), in text that the code or an agent must recognize (older projects, requests in Portuguese), and in test and eval cases about Portuguese input.
- **Line:** up to 120 columns, the same in ruff and pylint. Break the line, do not suppress the rule; the exception is a URL or a literal that cannot be broken.
- **Docstring:** `"""triple quotes"""`, in English, with **a one-line summary** of what the function does or returns. `Args:`/`Returns:`/`Raises:` only when the contract is not obvious from the name and the types, and they are required in the public API of the SDK. Avoid a docstring that repeats the name ("Function that…").
- **Comment:** in English, short, explains the **why**. Do not leave a loose `TODO`: an open item becomes an issue.
- **Message for the person:** in English, saying what happened and the next step. Never include an absolute machine path, a token or raw exception text.
- **Names:** `snake_case` for modules, functions and variables; `PascalCase` for classes; `_private` for what is internal. No numeric prefix in file names. Domain identifiers follow their neighbors: `roteiro`, `cena` and `beat` stay as they are.
- **Complexity:** a new function fits the pylint limits (branches, variables, statements, arguments). Over the limit, extract small helper functions with names. For legacy code, the exception documented per rule and module applies.
- **`main()`:** an executable script has a `main()` called by `if __name__ == "__main__":`.

## Contracts that style must not break

- **Public API frozen between versions:** names and signatures of `PluginApi`, what `getbrolls.sdk` exports, CLI flags and subcommands, JSON output fields, names of generated files. If a lint rule asks for a change there, the suppression stays on the line with a reason.
- **Export plan contract:** follow the evolution policy in the [SDK](SDK.md). An additive change does not raise `export_version`; removing, renaming or changing the meaning of a field does.
- **A project without a script and without a plugin produces the same output, byte for byte,** after a refactor. Whoever refactors proves it.
- **No machine path** in the repository. `tests/test_repository.py` checks it.
- **What goes into the log** (`brolls/getbrolls.log` and `$GB_HOME/logs/getbrolls.log`): a new event goes out through `logs.event` (or `raise logs.refusal(...)`, which sets the `error_code` that the CLI gives to the same error; code that turns the `ValueError` into a `UsageError` uses `runtime.usage_errors()`, and code that catches it and goes on wraps it in `logs.handled()`, so that the line does not name a code that the CLI does not give), with a name in `snake_case` and low-cardinality fields: plugin and marketplace ids, counts, duration in `duration_ms` (the old `ms` goes out with it only in 2.6), short hash (12 hex) and a stable `reason`. Never a path, a URL (only the host), a client's name or slug, typed text, an error message or a command line; the only exception is the `target` of the `event=op` line, redacted by `effects.redact_target` (a path relative to the project or to `$GB_HOME`, with a hash in every name that is not from the core; outside them, only a hash; a URL only by its host; a process only by its executable). A refusal without a `reason` is a bug; without an `error_code`, only inside `logs.handled()`. Each new event has a test that checks the fields and that nothing sensitive leaked. A side effect (write, replace, delete, create a folder, run a process, network, server, load code) goes through `getbrolls.effects`, with a helper or a `with effects.op(...)` block, which writes the `event=op` line; `test_effects_guard` refuses the primitive called outside it, and the exception (recursion in the log or in the locks, reading with `os.open`) takes `# effect-exempt: <reason>`.

## Tests

- **Name:** describes the behavior (`test_export_refuses_a_machine_path`).
- **Imports:** `import _isolation` comes first and sets `GB_HOME`, with a suppression on the line because the import has an effect.
- **Assertion:** do not change an assertion to make a test pass. A fixed bug gets a regression test.
- **Isolation:** no network, without touching `~/.getbrolls` and without depending on file order (Windows sorts differently).
- The pylint exceptions that belong to tests (docstring, access to internals, mock signature) are in `tests/pylintrc`, each with its reason.

## Before you send a change

1. `bash scripts/check.sh` is green, with ruff, format, pyright, mirror, anchors and suite; `pylint` with zero messages in the files you touched.
2. Each suppression names the rule and says why.
3. Messages for the person are in English, actionable and without a machine path.
4. The public API and the plan contract are intact, or the change is additive and documented.
5. A refactor does not change behavior, proven by tests and by comparing the output.
6. Docs (GUIDE, SDK, references) are updated together with the code.

## New command

Every new CLI action, or new flag of an action, goes through this list in the same commit:

1. `write_marks.MARKS` has its mark (`L`, `0`, `G`, `OK`, `OK1` or `P`); a mode flag (`--dry-run`) goes
   into `write_marks.MODE_FLAGS` under its command.
2. `cli.SUMMARIES` describes the command; a command that only reads goes into `command_policy.READ_ONLY_COMMANDS` (or
   `READ_ONLY_ACTIONS`; `runtime` only re-exports them); `capabilities --json` shows what changed.
3. `tests/fixtures/cli_surface.json` recorded again (`GB_UPDATE_CLI_SURFACE=1`) and the skill mirror in
   sync (`python3 scripts/gen_skill_mirror.py --check`).
4. `docs/CLI_CONTRACT.md`: no new `error_code` (there are seven); a refusal with a stable reason uses
   `errors.Refusal(…, reason_code="NAME")` and gets its line in "Refusal reasons"; a new warning goes into
   "Warnings (`warnings`)". New JSON written to disk has a schema in `schemas/` and a line in `docs/SCHEMAS.md`.
5. Every hint it shows (`do.command`, `hint`, the tail of a `renamed`, a command between backticks in a
   message) names only a subcommand, flag and choice that exist: a place to fill in is in UPPERCASE
   (`NAME`, `PROJECT`) or `"…"` between quotes, never `<name>` or loose ellipses; a flag with a list of
   `choices` takes a real choice, never `a|b`. This also applies to a command built with `+`, to the prefix of the
   CLI, to a command in prose without backticks and to `SKILL.md`, `commands/` and `references/`
   (`tests/test_hints_parse.py`).
