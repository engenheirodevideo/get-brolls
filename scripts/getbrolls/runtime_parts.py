"""Writing the marker of a part of the runtime (`venv`, `tools`).

Reading the marker and its format live in `_paths`; writing uses `effects`, which imports `_paths`, so this module is
one layer above.
"""

import json
import sys
from collections.abc import Mapping
from pathlib import Path

from . import _paths, effects


def write_marker(part: str, root: Path, status: str, extra: Mapping[str, object] | None = None) -> Path:
    """Write the marker of the part (atomic swap of the file); return the path.

    It records the version of the part and, in the `.venv`, the base Python that created it; `extra` adds informative
    fields (the `upgraded` of `setup --upgrade`, for example).
    """
    if status not in _paths.MARKER_STATUSES:
        raise ValueError(f"unknown marker status: {status}")
    from . import __version__  # late import: avoids a cycle with the package

    python = getattr(sys, "_base_executable", None) or sys.executable
    marker = {
        "schema": _paths.MARKER_SCHEMA_VERSION,
        "part": part,
        "sha": _paths.part_sha(part),
        "status": status,
        "python": python if part == "venv" else None,
        "getbrolls": __version__,
        **(extra or {}),
    }
    path = _paths.marker_path(part, root)
    effects.mkdir(root, parents=True, exist_ok=True)
    temporary = path.with_name(path.name + ".tmp")
    with effects.op("fs.write", path):
        temporary.write_text(json.dumps(marker, indent=2) + "\n", encoding="utf-8", newline="\n")
        temporary.replace(path)
    return path
