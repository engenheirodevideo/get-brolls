"""Write mark of each CLI action (§2 of the contract): what it may write and with which ok.

`L` only reads; `0` writes only in `$GB_HOME/private`; `G` writes without an ok (explicit command, inside the
getbrolls area, never overwrites); `OK` asks for a preview and `--yes --expect`; `OK1` asks for the ok only under the
condition that the contract states; `P` is a human gate (`--by --expect --channel --statement`).
One mark per action: the key is `(command, action)`, with `None` for a command without `--action` and the
mode flag for `setup` (`--check`, `--where`). The table is the contract; the test checks that
it covers the parser's surface, no more and no less.
"""

import argparse

LEVELS = ("L", "0", "G", "OK", "OK1", "P")
# Mode flags: each one is an action with its own mark (`setup --check|--where` × `setup`).
# `--dry-run` is `L` in the sense of the contract: it writes no data and no state. The lock, `getbrolls.log` and the
# project's `diagnostics.jsonl` are still written, as in any command that is not in
# `command_policy.READ_ONLY_*`. `serve --background|--stop` writes `brolls/.serve.pid` and `.serve.log`.
MODE_FLAGS = {
    "setup": ("--check", "--where"),
    "serve": ("--background", "--stop"),
    "deliver": ("--dry-run",),
    "search": ("--dry-run",),
    "export": ("--dry-run",),
}

MARKS: dict[tuple[str, str | None], str] = {
    ("analysis", "check"): "L",
    ("analysis", "list"): "L",
    ("analysis", "register"): "G",
    ("approve", None): "P",
    ("assets", "list"): "L",
    ("assets", "where"): "L",
    ("brief", None): "L",
    # PRD §2 K lists `browser-plan` as read only; the mark follows the real behavior: it takes the lock
    # and writes `brolls/` (`.command.lock`, `manifest.json`, `events.jsonl`, `getbrolls.log`, `candidates/`,
    # `previews/`, `clips/`) and `output/playwright/`. So it is not in `command_policy.READ_ONLY_COMMANDS` either.
    ("browser-plan", None): "G",
    ("capabilities", None): "L",
    ("client", "add"): "OK1",
    ("client", "list"): "L",
    ("client", "remove"): "G",
    ("client", "show"): "L",
    ("deliver", None): "G",
    ("deliver", "--dry-run"): "L",
    ("doctor", None): "L",
    ("environment", "list"): "L",
    ("export", None): "G",
    ("export", "--dry-run"): "L",
    ("fetch", None): "G",
    ("import-review", None): "P",
    ("init", None): "G",
    ("init-brief", None): "G",
    ("init-rules", None): "G",
    ("inspect", None): "G",
    ("learn", None): "G",
    ("library", None): "L",
    ("migrate", "apply"): "OK",
    ("migrate", "plan"): "L",
    ("permit", None): "P",
    # Runs the plugin's `register()` (third-party code, no sandbox): the core cannot prove that it only reads.
    ("plugins", "check"): "G",
    ("plugins", "disable"): "G",
    ("plugins", "enable"): "OK",
    ("plugins", "install"): "OK",
    ("plugins", "list"): "L",
    ("plugins", "marketplace-add"): "G",
    ("plugins", "marketplace-list"): "L",
    ("plugins", "marketplace-remove"): "G",
    ("plugins", "marketplace-update"): "G",
    ("plugins", "new"): "G",
    ("plugins", "remove"): "OK",
    ("plugins", "search"): "L",
    ("plugins", "update"): "OK",
    ("preview", None): "G",
    ("profile", "show"): "L",
    ("profile", "trust"): "OK",
    ("profile", "untrust"): "G",
    ("providers", None): "L",
    ("queue", "add"): "G",
    ("queue", "mark"): "G",
    ("queue", "next"): "G",
    # Human gate (`--by --phrase --expect`): clears `stopped` in `work/queue.json`, records who and their exact words.
    ("queue", "resume"): "P",
    ("queue", "status"): "L",
    ("recipe", "list"): "L",
    ("recipe", "show"): "L",
    ("references", None): "L",
    ("reject", None): "G",
    ("remember", None): "G",
    ("resolve", None): "G",
    ("review", None): "G",
    ("roteiro", "check"): "L",
    ("roteiro", "new"): "G",
    ("roteiro", "plan"): "L",
    ("roteiro", "review"): "P",
    ("roteiro", "sync"): "OK1",
    ("rules", None): "L",
    ("search", None): "G",
    ("search", "--dry-run"): "L",
    # `serve` in the foreground only serves files (the decisions that the person saves on the page go to
    # `reviews/` and only enter the project through `import-review`, which is `P`); the background mode and
    # `--stop` write and delete `brolls/.serve.pid` and `.serve.log`.
    ("serve", None): "L",
    ("serve", "--background"): "G",
    ("serve", "--stop"): "G",
    ("setup", None): "OK",
    ("setup", "--check"): "L",
    ("setup", "--where"): "L",
    ("status", None): "L",
    ("template", "freeze"): "L",
    ("template", "list"): "L",
    ("template", "show"): "L",
    ("verify", None): "G",
    ("x", None): "G",
}


def actions(parser: argparse.ArgumentParser) -> set[tuple[str, str | None]]:
    """`(command, action)` of each action of the surface: the `--action` choices, the modes and the bare command."""
    sub = next(a for a in parser._actions if isinstance(a, argparse._SubParsersAction))  # pylint: disable=protected-access
    found: set[tuple[str, str | None]] = set()
    for name, subparser in sub.choices.items():
        choices = next(
            (a.choices for a in subparser._actions if "--action" in a.option_strings),  # pylint: disable=protected-access
            None,
        )
        if choices:
            found.update((name, str(choice)) for choice in choices)
        else:
            found.add((name, None))
        found.update((name, flag) for flag in MODE_FLAGS.get(name, ()))
    return found
