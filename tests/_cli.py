"""The one wrapper that runs `scripts/gb.py` as a subprocess in the tests.

It gathers the pattern now repeated in `test_brief.py`, `test_approve_chat.py`,
`test_env_paths.py`, `test_init_rules_flags.py`, `test_library.py` and
`test_permit_declaration.py`: it builds `[sys.executable, CLI, *args]`, runs it with
`capture_output=True, text=True, encoding="utf-8"`, checks the exit code
and returns the JSON: from `stdout` when the expected code is 0 (success), from
`stderr` for any other code (an error handled by the CLI, which prints its error
JSON there).

`env` merges variables into the inherited environment, as in `test_env_paths.py` and
`test_library.py`. `project` is a convenience: when given, it adds
`--project <project>` to the end of the arguments, so that callers do not repeat the
pair in every call.

`doctor` and `setup` are the exception to the exit code: with `expect=0`, they exit 0 when
`ready` is true and 4 when something is missing (the JSON goes to stdout in both cases).
`ready_exit(payload)` says which of the two the result requires; `run_cli` checks it.
"""

import json
import os
import subprocess

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _paths import CLI_ARGV, suggested_argv

# Commands whose result with `"ready": false` exits with 4, not with 0.
READY_COMMANDS = ("doctor", "setup")
NOT_READY = 4


def ready_exit(payload):
    """Exit code that a `doctor`/`setup` result requires: 0 when ready, 4 with open items."""
    return 0 if payload.get("ready") else NOT_READY


def run_cli(*args, project=None, expect=0, env=None):
    command_args = list(args)
    if project is not None:
        command_args += ["--project", str(project)]

    environment = None
    if env is not None:
        environment = dict(os.environ)
        environment.update(env)

    done = subprocess.run(
        [*CLI_ARGV, *map(str, command_args)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=environment,
        check=False,
    )
    if expect == 0 and any(arg in READY_COMMANDS for arg in command_args) and done.returncode == NOT_READY:
        payload = json.loads(done.stdout)
        assert ready_exit(payload) == NOT_READY, done.stdout
        return payload
    assert done.returncode == expect, done.stderr or done.stdout
    return json.loads(done.stdout if expect == 0 else done.stderr)


def run_suggested(command, cwd, env=None, expect=0):
    """Run a command that the CLI suggested, as written, with `cwd` as the current folder (not the checkout)."""
    done = subprocess.run(
        [*CLI_ARGV, *suggested_argv(command)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        cwd=cwd,
        env={**os.environ, **(env or {})},
        check=False,
    )
    assert done.returncode == expect, done.stderr or done.stdout
    return json.loads(done.stdout if expect == 0 else done.stderr)
