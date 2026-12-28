"""What a killed `preview`, `inspect`, `fetch` or `deliver` leaves in the project: the next of them deletes it.

They run with the lock of the project, so what is found here never belongs to a command that is still running.
"""

import contextlib
import re
import time
from pathlib import Path

from . import effects, layout, private_files
from .sdk import files

COMMANDS = ("preview", "inspect", "fetch", "deliver")

# The names that versions before 2.6.6 gave: the ones of `tempfile`, and the folder of a plugin route (as now).
_OLD_WORK = re.compile(r"tmp[a-z0-9_]{8}")
_PLUGIN_WORK = re.compile(r"plugin-.+-[0-9a-f]{32}")
# A person could give a folder a name like that. In the folders that people open, only one that has nothing but the
# files of a preview or of a clip is a leftover.
_OURS = re.compile(r"(poster|sheet|scan)\.jpg|preview\.gif|title\.txt|[0-9a-f]{16}-r\d+\.staged\.\w+")
_CLIP = re.compile(r"[0-9a-f]{16}-r\d+\.staged(\.part)?\.\w+")
_ABANDONED_S = 24 * 60 * 60
_DOWNLOAD = re.compile(r"download-[0-9a-f]{16}\.part|[0-9a-f]{16}-ref\.part")


def _is_work(entry, private):
    if entry.name.startswith(effects.WORK_PREFIX):
        return True
    if private:
        return bool(_OLD_WORK.fullmatch(entry.name) or _PLUGIN_WORK.fullmatch(entry.name))
    return bool(_OLD_WORK.fullmatch(entry.name)) and all(_OURS.fullmatch(inside.name) for inside in entry.iterdir())


def _sweep_folder(folder, provisional, private):
    # A link may lead to a folder of other programs, whose temporary folders have the same kind of name.
    if files.is_link(folder):
        return
    for entry in list(folder.iterdir()):
        # What cannot be seen or deleted (no permission, in use on Windows) stays for the next run.
        with contextlib.suppress(OSError):
            if files.is_link(entry):
                continue
            # lenient: a leftover that cannot be seen stays where it is
            if entry.is_dir():
                if _is_work(entry, private):
                    private_files.force_rmtree(entry, target=folder)
            elif provisional is not None and provisional.fullmatch(entry.name):
                effects.unlink(entry, missing_ok=True, target=folder)


def sweep_old(folder):
    """Delete the leftovers in a folder that no lock protects: only the ones that nothing touched for a day."""
    with contextlib.suppress(OSError):
        for entry in list(Path(folder).glob(effects.WORK_PREFIX + "*")):
            # lenient: a leftover that cannot be seen stays where it is
            if not files.is_link(entry) and entry.is_dir() and time.time() - entry.stat().st_mtime > _ABANDONED_S:
                private_files.force_rmtree(entry, target=folder)


def sweep(root):
    """Delete the leftovers in the project of `root` (its `brolls/`); the caller holds the lock of the project.

    `Ledger` already finished the pending write: a provisional clip that is still here belongs to no journal. It never
    stops the command: a folder that is absent, or that the command cannot use, is for the command to refuse.
    """
    root = Path(root)
    folders = [
        (root, None, False),
        (root / "previews", _DOWNLOAD, False),
        (root.parent / ".getbrolls-sources", None, True),
    ]
    with contextlib.suppress(OSError, ValueError):
        folders += [(folder, _CLIP, False) for folder in layout.clip_roots(root.parent)]
    for folder, provisional, private in folders:
        with contextlib.suppress(OSError):
            _sweep_folder(folder, provisional, private)
