"""`override` for the tests: `typing.override` on 3.12+, a neutral decorator on 3.11."""

import sys

if sys.version_info >= (3, 12):
    from typing import override
else:

    def override(method):
        """Return the method unchanged; it only marks that it overrides the base (name fixed by the stdlib)."""
        return method


__all__ = ["override"]
