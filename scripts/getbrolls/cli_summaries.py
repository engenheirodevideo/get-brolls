"""Subcommand summaries and the exit codes of the command line."""

# Named so a caller (script, test, or someone scripting the CLI) never has to hardcode a
# number. Which error leaves with which code is decided in one place: `runtime.ERROR_EXIT`.
EXIT_OK = 0
EXIT_OPERATION_ERROR = 1
EXIT_USAGE_ERROR = 2
EXIT_INTERNAL_ERROR = 3
EXIT_PREREQUISITE = 4
EXIT_INTERRUPTED = 130
EXIT_CODES = (
    (EXIT_OK, "ok", "It worked"),
    (EXIT_OPERATION_ERROR, "operation", "Operation or data error"),
    (EXIT_USAGE_ERROR, "usage", "Usage error: command, flag or configuration"),
    (EXIT_INTERNAL_ERROR, "internal", "Internal error (bug); details only in diagnostics.jsonl"),
    (EXIT_PREREQUISITE, "prerequisite", "An installation prerequisite is missing"),
    (EXIT_INTERRUPTED, "interrupted", "Interrupted (Ctrl+C)"),
)

# One line per subcommand: what it does in the flow collection → review → delivery.
SUMMARIES = {
    "providers": "List the available sources, their transport and the configured keys",
    "doctor": "Diagnose dependencies, pinned paths and usable sources",
    "plugins": (
        "List, install (from a folder, git or a marketplace), update, remove, create, enable, disable or validate "
        "SDK plugins ($GB_HOME/plugins, default ~/.getbrolls/plugins), search the marketplaces and manage them"
    ),
    "capabilities": (
        "Describe in JSON the commands, flags, exit codes and plugin commands of this installation (for agents)"
    ),
    "environment": (
        "List the bridges that come with getbrolls (official bridges, today HyperFrames): version, provenance and "
        "state, without running their code"
    ),
    "client": (
        "Register, list, show or unregister client folders (shelf in assets/, projetos/) in $GB_HOME/clients.json"
    ),
    "template": "Old command for the recipes: list and show name the new one (recipe); freeze has no replacement yet",
    "recipe": "List and show the clients' sealed recipes, checking that each file is intact (read-only)",
    "x": (
        "Run a command of an enabled plugin (x --list shows which ones exist); it only reads the project, "
        "except for analysis/ when the plugin has that permission"
    ),
    "profile": (
        "Show the getbrolls.toml profile in effect (value and origin of each field), trust it or stop trusting it"
    ),
    "setup": (
        "Install the runtime of the installation (yt-dlp in a venv and Playwright through npm) into "
        "$GB_HOME/runtime; --check only checks; --where shows the folders; FFmpeg and Node are only checked"
    ),
    "status": "Summarize where the project is, stage by stage, without changing files",
    "search": (
        "Search a source for candidates and record them in the project (--shot links them to the beat; --dry-run "
        "writes nothing)"
    ),
    "resolve": "Record a candidate from a public URL or a local file",
    "inspect": "Analyze the source (duration, chapters, captions) before you collect",
    "preview": "Generate a preview (GIF/contact sheet) of the chosen range",
    "approve": "Record a human approval already received for the current range",
    "permit": "Record the real conditions of use of the shot before you collect it",
    "reject": "Mark candidates as rejected and invalidate their reviews (--candidate can be repeated)",
    "fetch": "Produce the approved and permitted final cut (broll/ in layout 1, brolls/clips/ in layout 0)",
    "verify": "Check that the collected files are intact and playable",
    "review": "Generate the local Storyboard in brolls/review.html",
    "import-review": "Import the decisions JSON saved from the Storyboard",
    "init": (
        "Create a new project in layout 1: project.json, aroll/, assets/, broll/ and analysis/ (--recipe: from a "
        "recipe of the client)"
    ),
    "migrate": (
        "Adopt layout 1 in an old project: it only adds project.json, without moving anything (--action plan shows "
        "it first; apply writes it)"
    ),
    "init-rules": "Create an editable RULES.md in the project (--format changes the target format)",
    "rules": "Show the editorial rules in effect in the project",
    "init-brief": "Create an editable BRIEF.md with the plan of this video",
    "brief": "Show the beats of the video and the command to run for each one",
    "remember": "Record an approved or rejected reference in the project memory",
    "references": "Look up the references saved in the project",
    "learn": "Save a search, a preference or a useful shot in the cross-project library",
    "library": "Look up the cross-project library before you search the sources",
    "browser-plan": "Plan the capture of a page through the authorized browser",
    "queue": "Queue social URLs and set the pacing of the batch (add, next, mark, status, resume)",
    "serve": "Serve brolls/review.html on 127.0.0.1 to open the Storyboard in the browser",
    "deliver": "Organize the collected clips in entrega/, one folder per beat",
    "roteiro": "Create, check, review and sync ROTEIRO.md with the beats of BRIEF.md",
    "assets": "List the project components (brand, titles, sfx, music, image, compositions, A-ROLL) and resolve names",
    "export": (
        "Turn the reviewed script into an editing project through a third-party plugin exporter, in a new folder in "
        "exports/"
    ),
    "analysis": "Register the project's media in analysis/ (id from the content) and list or check the analysis files",
}
