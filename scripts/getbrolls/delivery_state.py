"""What `status` asks of `entrega/`: is the clip of a shot there as it is now, and what did a `deliver` leave behind?

It only reads. The rules of what may be replaced or taken away are in `delivery` and `delivery_sweep`.
"""

import os
from pathlib import PurePosixPath

from . import _paths, delivery_record, layout
from .delivery_sweep import DELIVERY_DIR, delivered_name
from .ledger import digest


def project_clips(project):
    """Every file of the clip folders, of any revision; the disk is read only when somebody asks for one."""
    for root in layout.clip_roots(project):
        if _paths.strict_is_dir(root):
            yield from root.iterdir()


def delivered_now(project, c, known):
    """Is the clip that this shot has now the one that its delivery record speaks of?

    The record says so by itself when it holds the sha256 of the clip that went in. One of an earlier version has
    only the path, so the file answers: a clip of an older range (`known`, the clips of the project) is not the
    delivery. A file that is no clip of the project is the person's edit, and it stays as the delivery: `deliver`
    never writes over it.
    """
    record, output = c.get("delivery") or {}, c["output"]
    path = delivered_file(project, record) if record.get("method") and not record.get("stopped") else None
    if path is None:
        return False
    bound = record.get("sha256")
    try:
        if not _paths.strict_is_file(path) or (bound and output.get("sha256") != bound):
            return False
        clip = layout.output_file(project, output["path"], sha256=output.get("sha256"))
        if bound or path.samefile(clip) or digest(path) == output.get("sha256"):
            return True
        match = known.match(path)
        return match is None or match[0] == clip
    except (OSError, ValueError):
        # What cannot be read proves nothing: the record stays as it is.
        return True


def delivered_file(project, record):
    """The media file that a delivery record names; None when it names none, or one outside `entrega/`."""
    path = record.get("path")
    if not isinstance(path, str) or "\\" in path:
        return None
    parts = PurePosixPath(path).parts
    return project.joinpath(*parts) if parts[:1] == (DELIVERY_DIR,) and ".." not in parts else None


def left_behind(project, left_out, items):
    """What an earlier `deliver` could not take out of `entrega/` and is still there, as paths.

    `left_out`: the shots that were rejected, or whose beat left the script. The clip of one of them counts when a
    `deliver` left it there (`stopped`, `delivery_record.settle`).
    """
    root, out = project / DELIVERY_DIR, {c["id"] for c in left_out}
    found = []
    for c in items:
        rels, name = set(delivery_record.old_files(c)), delivered_name(c)
        if name and c["id"] in out and c["delivery"].get("stopped"):
            rels.add(name)
        found += [root / rel for rel in sorted(rels) if delivery_record.still_there(root, rel)]
    return found


def can_be_taken(path):
    """May a `deliver` take this file away? In a folder that nobody can write to, asking again changes nothing."""
    return os.access(path.parent, os.W_OK)
