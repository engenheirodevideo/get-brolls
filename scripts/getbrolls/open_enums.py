"""Open enums: a value that this version does not know becomes the warning `ENUM_UNKNOWN`, never an error.

Open (format contract, §5): component type, level, bridge, `origin.class`, scene
role, transition, analysis, `stages`, `needs_human.kind` and `reason_code`. Closed: `exec`,
review channel, `licence`, `rights_basis` and `media.role`. Each open field goes into
`OPEN_FIELDS` when the code starts to read it; the warning comes out once per process, field and value,
and the caller skips the item.
"""

import logging

from . import logs

_log = logs.get("open_enums")

# Field → what the message calls it.
OPEN_FIELDS = {"component_kind": "component type", "tier": "level"}
_SEEN: set[tuple[str, str]] = set()


def known(field: str, value: str, allowed) -> bool:
    """Is `value` in `allowed`? If not, `ENUM_UNKNOWN` (once) and `False`: the caller skips the item."""
    if value in allowed:
        return True
    if (field, value) not in _SEEN:
        _SEEN.add((field, value))
        from . import runtime  # late import: the runtime brings in logs and http

        label = OPEN_FIELDS.get(field, field)
        runtime.record_warning(
            "ENUM_UNKNOWN",
            f'This version of getbrolls does not know the {label} "{value}": this item is not used. Update getbrolls.',
        )
        logs.event(_log, logging.INFO, "enum_unknown", field=field)
    return False


def reset() -> None:
    """Forget the warnings already given (tests in the same process)."""
    _SEEN.clear()
