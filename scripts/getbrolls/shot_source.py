"""Is the file that `fetch` would collect an approved shot from still there? `status` asks it before it says `fetch`."""

from pathlib import Path

from . import delivery_plan, layout, logs
from .ledger import digest
from .models import approval_in_force

# Up to this size the bytes are compared, which takes a moment. A larger file is left for `fetch` to read, and
# `status` goes by what the manifest says.
QUICK_TO_READ = 64 * 1024 * 1024


def clip_lost(project, c):
    """Is the clip that was collected for this shot no longer in the project as it was approved?"""
    output = c.get("output") or {}
    if not output.get("path"):
        return False
    if delivery_plan.of_another_file(c):
        return True
    return layout.clip_state(project, output, compare=not output.get("verified")) in ("missing", "changed")


def lost_sources(ledger):
    """`{id: reason}` of the approved shots that `fetch` would refuse because the file that it needs is gone.

    The reasons are `original_missing`, `original_edited` and `original_changed` (another shot has the new version)
    for a file of the person; `copy_missing` and `copy_changed` for the one that `preview` brought from a source.
    """
    from .fetch_commands import reads_the_source

    recorded, read, lost = _recorded(ledger.data["items"]), {}, {}
    for c in ledger.data["items"]:
        if not (c.get("local_path") and approval_in_force(c)):
            continue
        if (c.get("output") or {}).get("path") and not clip_lost(ledger.root.parent, c):
            continue
        reason = _reason(c, recorded[c["local_path"]], read)
        if reason and reads_the_source(ledger, c):
            lost[c["id"]] = reason
    return lost


def _recorded(items):
    """`{path: sha256 of each shot of that file}`, in the order of the manifest."""
    recorded = {}
    for c in items:
        if c.get("local_path"):
            recorded.setdefault(c["local_path"], []).append(c.get("local_sha256"))
    return recorded


def _reason(c, versions, read):
    path, approved = c["local_path"], c.get("local_sha256")
    if path not in read:
        read[path] = _now(path)
    # A file that nobody read has the content of the last shot that was recorded from it.
    there = read[path] or versions[-1]
    if there == approved:
        return None
    if there == "missing":
        return "original_missing" if c["provider"] == "local" else "copy_missing"
    if c["provider"] != "local":
        return "copy_changed"
    return "original_changed" if there in versions else "original_edited"


def _now(path):
    """The sha256 of the file, `missing`, or None for one that is large or that the system does not let anybody read."""
    try:
        with logs.handled():
            return digest(path) if Path(path).stat().st_size <= QUICK_TO_READ else None
    except (FileNotFoundError, NotADirectoryError):
        return "missing"
    except (OSError, ValueError):
        return None
