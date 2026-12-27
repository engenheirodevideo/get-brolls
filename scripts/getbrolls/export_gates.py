"""Gates of `getbrolls export`: only a getbrolls script, reviewed and in sync, becomes an editing project.

Everything here only reads. The order matters: an interrupted write first (never read an old
state), then the text (`load_text` gives the right message for a missing file, a folder,
a broken link or a file that is not UTF-8) and only then `is_roteiro`; BRIEF.md has to be the file
in the project folder; script problems, review and sync close the list.
"""

import os
from pathlib import Path

from . import roteiro, roteiro_ids, roteiro_sync
from ._paths import strict_is_dir, strict_is_file
from .brief import brief_path, load_brief
from .errors import PrerequisiteError
from .roteiro_plan import format_problems, scene_plan
from .roteiro_review import review_state
from .rules import load_rules

NOT_ROTEIRO = "The export needs a getbrolls ROTEIRO.md (frontmatter with type: roteiro)."
BRIEF_OUTSIDE = (
    "The export reads the BRIEF.md in the project folder. Remove GB_BRIEF_FILE from the environment "
    "(or replace the link with a file) and try again."
)
OUT_OF_SYNC = (
    "BRIEF.md does not match the script. Run `roteiro --action plan` and `roteiro --action sync`, and try again."
)
# The simulated sync refused (a BRIEF.md that is invalid after the sync, for example): its text goes along.
SYNC_CHECK_FAILED = "The export could not check BRIEF.md against the script: {} Fix it and run the export again."
# Any of these in the sync plan (without writing) means that BRIEF.md is not the current script yet.
_PENDING_LISTS = ("new", "target_changed", "speech_changed", "retired", "reactivated")
_PENDING_MAPS = ("ids_to_assign", "readopted")


def _brief_file(project):
    """The BRIEF.md of the export: the file in the folder, never `GB_BRIEF_FILE` or a link."""
    local = Path(project).expanduser().resolve() / "BRIEF.md"
    # lenient: link refusal; the strict_is_file below raises for a folder it cannot see
    if os.environ.get("GB_BRIEF_FILE") or local.is_symlink() or brief_path(project) != local:
        raise ValueError(BRIEF_OUTSIDE)
    if not strict_is_file(local):
        raise ValueError(OUT_OF_SYNC)
    return local


def _in_sync(project, plugins):
    if not strict_is_file(roteiro_ids.state_path(project)):
        return False
    try:
        report = roteiro_sync.run(project, write=False, plugins=plugins)
    except PrerequisiteError:
        raise
    except ValueError as exc:
        raise ValueError(SYNC_CHECK_FAILED.format(str(exc).rstrip())) from exc
    if report["refusal"] or report["order_changed"]:
        return False
    return not any(report[key] for key in (*_PENDING_LISTS, *_PENDING_MAPS))


def _manifest(project):
    """The manifest, read without recovering a write (gate 1 already refused a pending journal); it never writes."""
    from .ledger import Ledger

    if not strict_is_dir(Path(project).expanduser().resolve() / "brolls"):
        return {"items": []}
    return Ledger(project, recover=False).data


def check(project, plugins=None):
    """`{"doc", "plan", "items", "project_id"}` of a project ready to export; `ValueError` with the
    first refusal. `project_id` is the id that the manifest already has, or None: the export never creates one."""
    plugins = roteiro.enabled_plugins() if plugins is None else plugins
    roteiro_sync.ensure_no_pending(project)
    text = roteiro.load_text(project)
    if not roteiro.is_roteiro(project):
        raise ValueError(NOT_ROTEIRO)
    _brief_file(project)
    doc = roteiro.parse(text, plugins)
    plan = scene_plan(project, doc)
    problems = plan["problems"] + format_problems(project, doc, load_rules(project), load_brief(project))
    if problems:
        raise ValueError("ROTEIRO.md needs fixing; the export does not start:\n" + "\n".join(problems))
    if not review_state(project, doc)["reviewed"]:
        raise ValueError(roteiro_sync.REVIEW_MISSING)
    if not _in_sync(project, plugins):
        raise ValueError(OUT_OF_SYNC)
    data = _manifest(project)
    project_id = data.get("project_id")
    return {
        "doc": doc,
        "plan": plan,
        "items": data["items"],
        "project_id": project_id if isinstance(project_id, str) else None,
    }
