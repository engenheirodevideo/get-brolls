"""Explicit editorial reference history, separate from media permission."""

# pylint: disable=missing-function-docstring
# Legacy: pre-existing occurrence (body identical to the code before 2.6.0).

import errno
import json

from . import effects, json_read, versioning
from ._paths import strict_exists
from .models import now, signature
from .sdk import jsonschema, schemas

REFERENCES_FILE = "references.json"

INVALID_REFERENCES = f"{REFERENCES_FILE} is not valid or not compatible. Keep the file and restore a valid copy."


def load_references(root):
    """`references.json` of `root` (the `brolls/` folder); absent = `{"items": []}`. Only reads.

    A file from before `schema_version` loads as version 1; one from a newer version
    is refused, and the file stays as it is.
    """
    path = root / REFERENCES_FILE
    if not strict_exists(path):
        return {"items": []}
    try:
        data = json_read.read(path)
    except json_read.JsonReadError as exc:
        if exc.reason == "not_regular":
            # A folder or a FIFO in place of the file is I/O (IO_ERROR), as in a direct read.
            raise OSError(errno.EINVAL, "not a regular file", str(path)) from None
        raise ValueError(INVALID_REFERENCES) from None
    if not isinstance(data, dict):
        raise ValueError(INVALID_REFERENCES)  # noqa: TRY004 - CLI contract: invalid data is ValueError (INVALID_DATA)
    versioning.read_version(data, REFERENCES_FILE, schemas.version("references"), invalid=INVALID_REFERENCES)
    if not isinstance(data.get("items"), list) or jsonschema.errors(data, schemas.load("references")):
        raise ValueError(INVALID_REFERENCES)
    return data


def remember(ledger, c, decision, reason, by):
    if not reason.strip() or not by.strip():
        raise ValueError("A reference needs a reason and the person responsible.")
    if decision == "approved" and (
        c["approval"]["status"] != "approved" or c["approval"].get("signature") != signature(c)
    ):
        raise ValueError("Approve this shot before you keep it as a positive reference.")
    path = ledger.root / REFERENCES_FILE
    data = versioning.stamp(load_references(ledger.root), schemas.version("references"))
    entry = {
        "id": c["id"],
        "signature": signature(c),
        "source_url": c["source_url"],
        "title": c["title"],
        "asset_type": c.get("asset_type", "video"),
        "format": c.get("format", {}),
        "narration": c.get("narration"),
        "decision": decision,
        "reason": reason,
        "by": by,
        "at": now(),
    }
    data["items"].append(entry)
    temp = path.with_suffix(".tmp")
    with effects.op("fs.write", path):
        temp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8", newline="\n")
        temp.replace(path)
    ledger.save("remember", c)
    return entry
