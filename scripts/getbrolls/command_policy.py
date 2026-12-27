"""Which commands read, which write, and the shared state of the command in progress.

The tables here decide the lock a command takes (`runtime.audited`), whether it opens the installation
log and which errors come out without a recovery hint. They are plain data, so every layer can read them
without importing the runtime."""

import contextvars

ACTIVE: contextvars.ContextVar[dict | None] = contextvars.ContextVar("getbrolls_operation", default=None)


# Commands that only read the project: no exclusive lock and the tree is not created.
# `brief` is here because it only reads BRIEF.md, RULES.md and the manifest that already exists.
# `doctor` accepts `--project` to be uniform with the rest of the CLI, but it diagnoses the
# installation: it cannot create `brolls/` in a folder that may not even be a project.
# `capabilities` only describes the parser and the manifest of the plugins, with no project.
# `setup` never receives or touches a project; it installs only in `$GB_HOME/runtime` or `GB_RUNTIME_DIR`.
# `x` runs a plugin command, which only reads the project through copies (CommandContext).
# `profile` only writes `$GB_HOME/trusted-profiles.json` (trust/untrust), never a project.
# `rules` only shows the rules in effect; `library --search` only queries the personal library
# (`$GB_HOME/library`); `references` only reads the references already decided in the project. `providers`
# only lists the sources and what is configured, with no project.
READ_ONLY_COMMANDS = (
    "status",
    "serve",
    "brief",
    "doctor",
    "setup",
    "x",
    "capabilities",
    "profile",
    "rules",
    "library",
    "references",
    "providers",
    "environment",
)
# (command, action) that only reads, besides the whole commands above: `queue --action status` only reads
# queue.json (same contract as `status`) and must never take the exclusive lock. `roteiro --action check|plan`
# and `assets` also only read: scene plan, simulated sync and component inventory, with no lock and no new
# tree. `client --action list|show` only reads `$GB_HOME/clients.json` and the `client.json` of each folder;
# `recipe --action list|show` only reads the recipe folders of the registered clients, and `template --action
# freeze|list|show` only refuses and names the new command. `migrate --action plan` only shows the `project.json`
# that `apply` would write. `analysis --action list|check` only reads `analysis/`, without creating the folder.
# `plugins --action list` only reads the inventory. `plugins --action check` stays out: it runs the plugin's
# `register()` (third-party code, no sandbox), and the core does not guarantee that this code writes nothing.
READ_ONLY_ACTIONS = {
    ("analysis", "check"),
    ("analysis", "list"),
    ("client", "list"),
    ("client", "show"),
    ("migrate", "plan"),
    ("recipe", "list"),
    ("recipe", "show"),
    ("template", "freeze"),
    ("template", "list"),
    ("template", "show"),
    ("queue", "status"),
    ("roteiro", "check"),
    ("roteiro", "plan"),
    ("assets", "list"),
    ("assets", "where"),
    ("plugins", "list"),
    ("plugins", "marketplace-list"),
    ("plugins", "search"),
}

# (command, action) that writes only under its own lock, never under the project's: `analysis
# --action register` computes the sha256 of a large media file without holding the project, and only the
# replacement of the files of `analysis/` happens inside `analysis/.lock`.
OWN_LOCK_ACTIONS = {("analysis", "register")}

# Commands that create the project (or `project.json`) and only take its lock after they
# validate everything: a refused `init` (unknown client, tampered template, wrong flag)
# or a `migrate` in a folder that does not exist cannot leave behind the project folder,
# `brolls/.command.lock` or a log. The audit log is only
# written when `brolls/` already exists (that is, after the command itself created it).
SELF_LOCKED_COMMANDS = ("init", "migrate")

# Stage commands: they work on candidates that `search`/`resolve` already recorded. A typo
# in the `--project` of one of them (a folder that does not exist) is refused before the lock and the log:
# it never creates an empty project. In a folder that already exists, even without `brolls/`, they run as
# always (`review` builds the empty Storyboard). `search`, `resolve`, `init*`, `roteiro` and `queue`
# still create the project, folder included.
_DECISION_STAGES = ("preview", "approve", "permit", "reject", "review", "import-review", "remember")
_FILE_STAGES = ("fetch", "verify", "deliver")
STAGE_COMMANDS = _DECISION_STAGES + _FILE_STAGES


# Commands that handle an unreadable `project.json` in their own way (`status` shows it as a layout problem; `init`
# and `migrate` refuse it by name); in the others it is an I/O error, never a project without components.
LAYOUT_TOLERANT = frozenset({"status", "init", "migrate"})


# Actions that write to `$GB_HOME` (plugins/, plugins.json, marketplaces): one at a time,
# under `$GB_HOME/.plugins.lock`. The preview is included too: it builds the staging in plugins/.
WRITING_ACTIONS = frozenset(
    {"enable", "disable", "install", "update", "remove", "marketplace-add", "marketplace-remove", "marketplace-update"}
)


# (command, action) without a project that changes the state of the installation (`$GB_HOME`): only these write
# the app log of the installation (`$GB_HOME/logs/getbrolls.log`), just as only a command that writes to a project
# writes `brolls/getbrolls.log`. `plugins` uses the actions that already take the plugins lock, and `setup`/`profile`
# are decided by flag and action (see `writes_installation`); `list`, `show`, `check`, `search`, `doctor` and the
# rest only read.
INSTALLATION_WRITES = frozenset({("client", "add"), ("client", "remove")})


def writes_installation(args):
    """Does the command change the installation (plugins, marketplaces, clients, trusted profile, `setup`)?

    Only such a command opens the app log of the installation; a command that only reads does not create the
    file. The preview of `profile --action trust` (without `--yes`) only reads getbrolls.toml, and the old
    positional form (`legacy`) only refuses: `trust --yes` and `untrust` are what write `trusted-profiles.json`.
    """
    command = args.command
    if command == "plugins":
        return getattr(args, "action", None) in WRITING_ACTIONS
    if command == "setup":
        return not (getattr(args, "check", False) or getattr(args, "where", None))
    if command == "profile":
        action = getattr(args, "action", None)
        if getattr(args, "legacy", None):
            return False  # the old form only refuses (`renamed`): it writes nothing, not even the log
        return action == "untrust" or (action == "trust" and bool(getattr(args, "yes", False)))
    return (command, getattr(args, "action", None)) in INSTALLATION_WRITES


# Commands whose error comes out without the recovery hint (no error shows the person a traceback
# or a repr; those stay only in diagnostics.jsonl).
QUIET_ERROR_COMMANDS = ("plugins", "x", "export", "assets", "client", "analysis", "template", "recipe")
