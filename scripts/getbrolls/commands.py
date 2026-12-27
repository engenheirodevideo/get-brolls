"""Existing workflow command handlers; CLI parsing and reporting live separately."""

# pylint: disable=cyclic-import
# `cyclic-import`: `_execute_toolchain` imports `cli_parser.build_parser` and `capabilities` late (it only runs
# with everything loaded); pylint only allows suppressing R0401 in the module.

import contextlib
import copy
import json
import logging
import os
import re
from pathlib import Path

from . import _paths, effects, labels, logs, unfinished
from .brief_report import brief_report
from .candidate_commands import (  # noqa: F401 -- reexported: importers and tests keep reading these here; pylint: disable=unused-import
    _execute_candidate_command,
    mark_rejected,
    reject_all,
)
from .doctor import (  # pylint: disable=unused-import
    _doctor_plugin_inventory,  # noqa: F401 -- reexported: importers and tests keep reading this here
    _execute_providers_or_doctor,
)
from .fetch_commands import (  # pylint: disable=unused-import
    _verify_one_clip,
    preview_files,  # noqa: F401 -- reexported: importers and tests keep reading this here
)
from .inspect_commands import (  # noqa: F401 -- reexported: importers and tests keep reading these here; pylint: disable=unused-import
    clamp_windows,
    inspect_source,
    inspect_summary,
    inspect_warnings,
    scan_candidate,
)
from .ledger import Ledger, atomic_write
from .presets import PERMIT_PRESETS  # noqa: F401 -- tests import it from here; pylint: disable=unused-import
from .queue import execute as queue_execute
from .queue import hint as queue_hint
from .readiness import (  # noqa: F401 -- reexported: importers and tests keep reading these here; pylint: disable=unused-import
    PLUGIN_PROBLEM_STATUSES,
    REQUIRED_EXECUTABLES,
    SYSTEM_TOOLS,
    _local_playwright,
    doctor_plugin_problems,
    doctor_summary,
)
from .rendering import render
from .runtime import record_warning
from .search_commands import (  # noqa: F401 -- reexported: importers and tests keep reading these here; pylint: disable=unused-import
    _beat_search_names,
    _execute_resolve,
    _execute_search,
    _resolve_build_candidate,
)
from .status_report import (  # noqa: F401 -- reexported: importers and tests keep reading these here; pylint: disable=unused-import
    _flow_next,
    _flow_state,
    _preview_is_image,
    _reference_only,
    _step_candidates,
    _uninspected,
    brief_state,
    deliver_report,
    record_empty_searches,
    status_journal,
    status_references,
    status_report,
)
from .summaries import (  # noqa: F401 -- reexported: importers and tests keep reading these here; pylint: disable=unused-import
    EMPTY_STORYBOARD,
    FLOW_SUMMARIES,
    STATUS_LADDER,
    STATUS_STAGES,
    _has_preview,
    _plugin_reference_note,
    provider_error_text,
    status_next,
    summary_next,
    with_summary,
)

_log = logs.get("commands")

# Commands that only query the project: `inspect` writes `media.duration_s` at most
# and `references` writes nothing; neither changes a format or an approval.
READ_ONLY_CONSULTS = ("references", "inspect")
# Commands with `--dry-run`: the dry run writes nothing, not even through the format gate
# (`sync_formats`) or through the recovery of an interrupted write.
DRY_RUN_COMMANDS = ("deliver", "search")


def _rules_block(text):
    """The single ```json block of a RULES.md: (raw text, data)."""
    from getbrolls.rules import BLOCK_NOT_OBJECT, BLOCK_SYNTAX

    blocks = re.findall(r"```json\s*\n(.*?)\n```", text, re.DOTALL)
    if len(blocks) != 1:
        raise ValueError("RULES.md must have exactly one ```json block.")
    try:
        data = json.loads(blocks[0])
    except json.JSONDecodeError:
        raise ValueError(BLOCK_SYNTAX) from None
    if not isinstance(data, dict):
        raise ValueError(BLOCK_NOT_OBJECT)  # noqa: TRY004 - CLI contract: invalid data is ValueError (INVALID_DATA)
    return blocks[0], data


def _missing_copyright(video_format):
    """Refusal of `init-rules --force` on a RULES.md without `copyright`, with the command ready to run."""
    shown = f" --format {video_format}" if video_format else ""
    return (
        'This RULES.md does not have the "copyright" block, and every project RULES.md needs it: '
        "the one in the global RULES.md does not count here. Nothing was written. Choose the mode in the same command: "
        f"`init-rules --force --mode per_item_evidence{shown} --project PROJECT` (you check "
        'source by source) or `--mode user_declaration --responsible "YOUR NAME" --declaration "..."` '
        "(you take responsibility)."
    )


def rules_from_flags(  # noqa: PLR0913, PLR0917 - one parameter per init-rules flag, plus the template
    template, mode, responsible, declaration, video_format=None, model=None
):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    """Rewrite only the ```json block of the template, keeping all the prose of the file.

    `--format` touches only `video_format`; `copyright` changes only with `--mode`,
    `--responsible` or `--declaration`. A layer RULES.md may have no
    `copyright`: with one of those flags, it is created from the block of `model` (the template of the
    installation); with none, the rewrite is refused, because `copyright` never comes
    from the global one and the file would still not load.
    """
    raw, data = _rules_block(template)
    if video_format is not None:
        # The only field that `--format` touches: the rest of the rules stays the way the
        # person left it. This was the gap that left the brief×rules conflict stuck.
        data["video_format"] = video_format
    if any(value is not None for value in (mode, responsible, declaration)):
        if not isinstance(data.get("copyright"), dict):
            data["copyright"] = copy.deepcopy(_rules_block(model if model is not None else template)[1]["copyright"])
        rights = data["copyright"]
        rights["mode"] = mode or ("user_declaration" if (responsible or declaration) else rights.get("mode"))
        if responsible is not None:
            rights["responsible_person"] = responsible.strip() or None
        if declaration is not None:
            rights["declaration"] = declaration.strip() or None
        if rights["mode"] == "user_declaration" and not (
            (rights.get("responsible_person") or "").strip() and (rights.get("declaration") or "").strip()
        ):
            raise ValueError("The user_declaration mode needs --responsible NAME and --declaration TEXT.")
    if not isinstance(data.get("copyright"), dict):
        raise ValueError(  # noqa: TRY004 - CLI contract: invalid data is ValueError (INVALID_DATA)
            _missing_copyright(video_format)
        )
    return (
        template.replace(raw, json.dumps(data, ensure_ascii=False, indent=2), 1),
        data.get("copyright"),
    )


def library_command(args):
    """`learn` and `library`: editorial memory across projects; no rights come with it."""
    from getbrolls import library

    if args.command == "library":
        if not 1 <= args.limit <= 20:  # noqa: PLR2004 - matches the "--limit from 1 to 20" message below
            raise ValueError("Use a --limit from 1 to 20.")
        return library.search(args.search, limit=args.limit, project=args.project)
    given = [
        flag
        for flag, value in (
            ("--query", args.query),
            ("--preference", args.preference),
            ("--from-candidate", args.from_candidate),
        )
        if value
    ]
    if len(given) != 1:
        raise ValueError(
            "Say what to learn, one thing at a time: --query (with --provider and "
            '--outcome), --preference "sentence" or --from-candidate ID.'
        )
    if args.query:
        return library.learn_query(args.query, args.provider, args.outcome, note=args.note, project=args.project)
    if args.preference:
        return library.learn_preference(args.preference, by=args.by, project=args.project)
    return library.learn_from_candidate(args.project, args.from_candidate, shot=args.shot)


# --- Audit-trail logging helpers -------------------------------------------
# Pure, defensive readers used only to build fields for `logs.event()` calls.
# Each one swallows its own failure and returns a safe default instead of
# raising, so a logging call site can never change command behavior.


def _rules_project_present(args):
    """Whether the target project already has a RULES.md, for the `config` event."""
    project = getattr(args, "project", None)
    if not project:
        return False
    try:
        # lenient: telemetry field, inside try/except OSError
        return (Path(project).expanduser() / "RULES.md").is_file()
    except OSError:
        return False


def _brief_present(args):
    """Whether the target project already has a BRIEF.md, for the `config` event."""
    project = getattr(args, "project", None)
    if not project:
        return False
    try:
        from getbrolls.brief import brief_path

        # lenient: telemetry field, inside try/except (ValueError, OSError)
        return brief_path(project).is_file()
    except (ValueError, OSError):
        return False


def _provider_keys_set():
    """Comma list of which provider API keys are SET in the environment, never their values."""
    names = (("pexels", "PEXELS_API_KEY"), ("pixabay", "PIXABAY_API_KEY"), ("youtube", "YOUTUBE_API_KEY"))
    return ",".join(name for name, key in names if os.environ.get(key))


_TOOLCHAIN_RUNNERS = {
    "profile": "getbrolls.profile",
    "client": "getbrolls.clients",
    "template": "getbrolls.templates",
    "recipe": "getbrolls.recipes",
    "setup": "getbrolls.bootstrap",
    "plugins": "getbrolls.sdk.cli",
    "x": "getbrolls.sdk.plugin_commands",
    "environment": "getbrolls.sdk.environments",
}


def _execute_toolchain(args):
    """`plugins`/`x` go to the SDK, `setup` to `bootstrap`, `capabilities` to the manifest, `profile` to the profile,
    `client` to the client registry and `template` and `recipe` to the recipes; none of them touches a project."""
    if args.command == "capabilities":
        from getbrolls import capabilities
        from getbrolls.cli_parser import build_parser

        return capabilities.describe(build_parser())
    # lenient: dynamic import of a toolchain runner module, never os or os.path
    return effects.import_module(_TOOLCHAIN_RUNNERS[args.command], operation="code.import").run(args)


def _execute_serve(args):
    """`serve`: starts/stops the local Storyboard server in the background, or runs in the foreground."""
    from getbrolls import serve as serve_module

    port = getattr(args, "port", None) or serve_module.DEFAULT_PORT
    if getattr(args, "stop", False):
        return serve_module.stop(args.project)
    if getattr(args, "background", False):
        return serve_module.start_background(args.project, port)
    return serve_module.run(args.project, port)


def _execute_init(args):
    """`init`: creates a new layout 1 project (`project.json` and the working folders)."""
    from getbrolls import project_init

    return project_init.run(args)


def _execute_migrate(args):
    """`migrate`: adopts layout 1 without moving files (`plan` only shows, `apply` writes `project.json`)."""
    from getbrolls import migrate

    return migrate.run(args)


def _execute_init_rules(args):
    """`init-rules`: creates RULES.md from the template, or rewrites only the JSON block with --force."""
    dest = Path(args.project) / "RULES.md"
    effects.mkdir(dest.parent, parents=True, exist_ok=True)
    video_format = getattr(args, "video_format", None)
    has_flags = bool(args.mode or args.responsible or args.declaration or video_format)
    if _paths.strict_exists(dest) and not args.force:
        raise ValueError(
            "RULES.md already exists; edit it without overwriting your rules. "
            "Use --force with --mode/--responsible/--declaration/--format to rewrite only the JSON block."
        )
    if args.force and not has_flags:
        raise ValueError("--force only rewrites the JSON block: give --mode, --responsible, --declaration or --format.")
    template = _paths.data_path("docs", "RULES.md")
    if has_flags:
        from getbrolls.brief import read_utf8

        # Rewriting keeps what the user already chose: the base is their file.
        source = dest if _paths.strict_exists(dest) else template
        text, rights = rules_from_flags(
            read_utf8(source),
            args.mode,
            args.responsible,
            args.declaration,
            video_format=video_format,
            model=template.read_text(encoding="utf-8"),
        )
        # Temporary file + swap: a disk that fills up in the middle never leaves RULES.md truncated. RULES.md
        # can be a link (an Obsidian note): it writes to the real file and the link stays a link.
        atomic_write(dest.resolve(), text)
        result = {"rules": str(dest), "copyright": rights}
        if video_format:
            result["video_format"] = video_format
        return result
    effects.copy_file(template, dest)
    return {"rules": str(dest)}


def _execute_status_or_queue(cmd, args):
    """`status`/`queue`: read RULES.md; only `queue next` refuses an invalid one (pacing is what it sets)."""
    from getbrolls.rules import load_rules

    if cmd == "status":
        # Read only: nothing is created, not the project tree and not open items.
        project = Path(args.project).expanduser().resolve()
        if not _paths.strict_is_dir(project / "brolls"):
            # The folder as the person typed it: resolved, a link in the path would change the spelling.
            typed = getattr(args, "project_typed", None) or args.project
            raise ValueError(f"Project not found at {typed}; no file was created.")
        rules = None
        rules_error = None
        try:
            rules = load_rules(args.project)
        except (ValueError, OSError) as exc:
            rules_error = labels.reason(exc)
        from getbrolls import recipe_init

        recipe_init.record_lock_warnings(project)
        return status_report(Ledger(project, recover=False), rules, rules_error, queue_hint(project))
    rules = None
    try:
        rules = load_rules(args.project)
    except (ValueError, OSError) as exc:
        if getattr(args, "action", None) == "next":
            # Handing out an item paces the next request: with the rules unreadable, the faster default
            # pacing would be a silent loosening. An absent RULES.md is not an error (load_rules reads defaults).
            raise ValueError(
                "RULES.md is not valid; `queue next` does not hand out an item without its pacing: "
                f"{labels.reason(exc)}"
            ) from exc
        record_warning("RULES_UNAVAILABLE", f"RULES.md was ignored for the pacing: {labels.reason(exc)}")
    return queue_execute(args, rules)


def _execute_init_brief(args):
    """`init-brief`: creates BRIEF.md from the template, refusing to overwrite an existing one."""
    from getbrolls.brief import brief_path

    # The file that counts is the same one that `brief` will read, GB_BRIEF_FILE included:
    # creating a BRIEF.md that nobody reads would be worse than refusing.
    dest = brief_path(args.project)
    effects.mkdir(dest.parent, parents=True, exist_ok=True)
    if _paths.strict_exists(dest):
        raise ValueError(
            f"{labels.shown(dest)} already exists; edit the plan of this video without overwriting what "
            "you already answered. Run `brief --validate --project PROJECT` to check it."
        )
    template = _paths.data_path("docs", "BRIEF.md")
    from getbrolls.roteiro_frontmatter import is_roteiro, roteiro_format

    if not is_roteiro(args.project):
        effects.copy_file(template, dest)
        return {
            "brief": str(dest),
            "summary": {"line": "Created BRIEF.md from the template: fill in the plan and the beats."},
        }
    # With a getbrolls ROTEIRO.md, the beats come from the sync and the format is the one of the script:
    # no sample beat, and no "native" against a 9:16 script.
    text = template.read_text(encoding="utf-8")
    block = re.findall(r"```json\s*\n(.*?)\n```", text, re.DOTALL)[0]
    data = json.loads(block)
    video_format = roteiro_format(args.project)
    if video_format:
        data["video"]["delivery"]["format"] = video_format
    data["beats"] = []
    effects.write_text(dest, text.replace(block, json.dumps(data, ensure_ascii=False, indent=2), 1), encoding="utf-8")
    shown = f'"{video_format}" from ROTEIRO.md' if video_format else "of the template"
    return {
        "brief": str(dest),
        "summary": {
            "line": (
                f"Created BRIEF.md with the format {shown} and no beats: the beats come from "
                "roteiro --action sync, after the review."
            )
        },
    }


def _execute_roteiro_or_assets(args):
    """`roteiro`/`assets`: content organization, with no format gate: `roteiro` checks the
    aspect ratio against RULES.md/BRIEF.md on its own."""
    from getbrolls import roteiro_commands

    return roteiro_commands.run(args)


def _execute_analysis(args):
    """`analysis`: media index by content and files of `analysis/`, with a lock of its own."""
    from getbrolls import analysis

    return analysis.run(args)


def _execute_export(args):
    """`export`: hands over to the chosen exporter; no format gate, no `sync_formats`, no
    recovery of the manifest (the gates refuse a pending write before that)."""
    from getbrolls import export

    return export.run(args)


# Administrative commands that do not touch the video's `rules`/`ledger`. `learn`/`library` are the
# personal library, which lives outside the project and does not depend on its rules.
_ADMIN_COMMAND_HANDLERS = {
    "init": _execute_init,
    "migrate": _execute_migrate,
    "init-rules": _execute_init_rules,
    "init-brief": _execute_init_brief,
    # Read only, like status: it guides the collection without creating anything in the project.
    "brief": brief_report,
    "learn": library_command,
    "library": library_command,
    "roteiro": _execute_roteiro_or_assets,
    "assets": _execute_roteiro_or_assets,
    "export": _execute_export,
    "analysis": _execute_analysis,
}


def _execute_config_free_command(cmd, args):
    """Commands that do not depend on `rules`/`ledger`: status, queue and the administrative ones."""
    if cmd in ("status", "queue"):
        return _execute_status_or_queue(cmd, args)
    handler = _ADMIN_COMMAND_HANDLERS.get(cmd)
    return handler(args) if handler else None


def _execute_read_only_project_command(cmd, args, config, rules, ledger):
    """Queries and `deliver`: with `rules`/`ledger` already loaded, but they do not act on one specific candidate."""
    if cmd == "deliver":
        return deliver_report(ledger, rules, getattr(args, "dry_run", False))
    if cmd == "browser-plan":
        from getbrolls.browser import plan

        return plan(ledger, args.url, rules)
    if cmd == "references":
        from getbrolls.memory import load_references

        return load_references(ledger.root)
    if cmd == "inspect":
        return inspect_source(ledger, args, config)
    return None


def _execute_verify(args, rules, ledger):
    """`verify`: checks the hash/decoding of each collected clip again and tries to rebuild entrega/."""
    checked = []
    # Every collected clip is checked even after one fails: stopping at the first
    # would leave a second altered clip marked as verified, and `deliver` would
    # ship it. The first failure is raised once the whole list has been flagged.
    first_failure = None
    for c in ledger.data["items"]:
        entry, failure = _verify_one_clip(ledger, c)
        if entry is not None:
            checked.append(entry)
        if failure is not None and first_failure is None:
            first_failure = failure
    if first_failure is not None:
        raise first_failure
    # `entrega/` is a derived layer: rebuilding it can never fail the check of the
    # canonical files. If the system does not allow a link/copy, that becomes a warning.
    from getbrolls import delivery as delivery_module

    try:
        delivery_module.build_delivery(
            args.project, ledger=ledger, for_human=lambda: _flow_next(ledger, rules), rules=rules
        )
    except (ValueError, OSError) as exc:
        record_warning(
            "DELIVERY_LINK_FAILED",
            f"The files are intact, but entrega/ could not be rebuilt: {labels.reason(exc)}",
        )
    return {"verified": checked, "count": len(checked)}


def _execute_review_command(cmd, args, rules, ledger):
    """`import-review`/`review`/`verify`: publishes or checks the page; none of them acts on one specific candidate."""
    if cmd == "import-review":
        from getbrolls.review import import_review

        result = import_review(ledger, args.file, args.by, rules)
        render(ledger)
        return result
    if cmd == "review":
        page = render(ledger)
        if not any(_has_preview(c) for c in ledger.data["items"]):
            # Publishing a page with nothing to decide sends the person to open a URL
            # for nothing. The warning shows up here and in `status`, with the same code.
            record_warning("EMPTY_STORYBOARD", EMPTY_STORYBOARD)
        return {"review": page}
    if cmd == "verify":
        return _execute_verify(args, rules, ledger)
    return None


def _execute_project_command(cmd, args, config, rules, ledger):
    """Commands that already have `rules`/`ledger` loaded and went through the format gate."""
    read_only = _execute_read_only_project_command(cmd, args, config, rules, ledger)
    if read_only is not None:
        return read_only
    if cmd == "search":
        return _execute_search(args, rules, ledger)
    if cmd == "resolve":
        return _execute_resolve(args, rules, ledger)
    review_result = _execute_review_command(cmd, args, rules, ledger)
    if review_result is not None:
        return review_result
    return _execute_candidate_command(cmd, args, config, rules, ledger)


def execute(args):
    """Prepare the environment/config and send the command to the right handler, in order of increasing dependency."""
    from getbrolls.config import settings
    from getbrolls.env_loader import load_environment

    # `UsageError` when `--env-file` or `GB_ENV_FILE` point to a file that does not exist,
    # or when getbrolls.toml is not valid for this command (see `profile.activate`).
    choice = load_environment(args, warn=True)
    config = settings()
    with contextlib.suppress(Exception):
        logs.event(
            _log,
            logging.DEBUG,
            "config",
            env_file_present=bool(getattr(args, "env_file", None)),
            env_file_source=choice.source,
            rules_project=_rules_project_present(args),
            brief_present=_brief_present(args),
            provider_keys=_provider_keys_set(),
        )
    if args.command == "capabilities" or args.command in _TOOLCHAIN_RUNNERS:
        return _execute_toolchain(args)
    if args.command in ("providers", "doctor"):
        return _execute_providers_or_doctor(args, config)
    cmd = args.command
    if cmd == "serve":
        return _execute_serve(args)
    config_free = _execute_config_free_command(cmd, args)
    if config_free is not None:
        return config_free
    from getbrolls.rules import load_rules, sync_formats

    rules = load_rules(args.project)
    if cmd == "rules":
        return rules
    dry_run = cmd in DRY_RUN_COMMANDS and bool(getattr(args, "dry_run", False))
    # `references` runs without the project lock (READ_ONLY_COMMANDS) and only reads
    # `references.json`, and the dry run does not write: both open the manifest without creating
    # folders and without finishing the pending write of whoever holds the lock.
    ledger = Ledger(args.project, recover=not (dry_run or cmd == "references"))
    # Queries (`references`, `inspect`) decide nothing about format: like
    # `status`, they can never be stopped by the `--confirm-format-change` gate.
    # `deliver --dry-run` and `search --dry-run` are a dry run: they cannot rewrite the
    # manifest, not even indirectly.
    if cmd not in READ_ONLY_CONSULTS and not dry_run:
        sync_formats(ledger, rules, confirm=getattr(args, "confirm_format_change", False))
    if cmd in unfinished.COMMANDS:
        unfinished.sweep(ledger.root)
    return _execute_project_command(cmd, args, config, rules, ledger)
