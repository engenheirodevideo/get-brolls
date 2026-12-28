"""`environment --action list`: the environment bridges of this installation (only the official ones in this version).

It reads only the inventory of the official origin (`official.entries`): no plugin code runs, nothing is written.
"""

from . import official
from .official_pins import PINS


def rows():
    """One row per official bridge: id, version, kind, how the return is read, origin and status."""
    return [
        {
            "id": row["id"],
            "version": row["version"],
            "kind": "bridge",
            "readback": "files",
            "origin": "official",
            "sha256": PINS[row["id"]],
            "status": row["status"],
            "reason": row["reason"],
        }
        for row, _folder, _manifest in official.entries()
    ]


def run(_args):
    """`environment --action list` (the only action: argparse refuses the others)."""
    return {"environments": rows()}
