"""The registry already built in this process, or none: the state that `registry` and `loader` share.

Leaf module. `registry` builds the registry by calling `loader`; `loader`, after
`enable`/`pin`/`disable`, discards the built registry from here, without importing `registry`.
Core modules that `registry` imports to register the built-ins (`presets`) ask for the
registry through `get()`, also without importing `registry`.
"""

from collections.abc import Callable
from typing import Any


def _not_installed() -> Any:
    """Builder while `getbrolls.sdk.registry` has not been imported (it installs its own when it is imported)."""
    raise RuntimeError("getbrolls.sdk.registry has not been imported yet.")


_STATE: dict[str, Any] = {"registry": None, "build": _not_installed}


def current() -> Any:
    """The built registry, or `None` if none was built since the last discard."""
    return _STATE["registry"]


def remember(registry: Any) -> None:
    """Keep `registry` as the registry of the process."""
    _STATE["registry"] = registry


def forget() -> None:
    """Discard the built registry: the next query builds a new one."""
    _STATE["registry"] = None


def set_builder(build: Callable[[], Any]) -> None:
    """Keep the function that returns the registry of the process (`registry` installs it when it is imported)."""
    _STATE["build"] = build


def get() -> Any:
    """The registry of the process, built on the first query (`registry.get_registry`).

    Raises:
        RuntimeError: no function installed, that is, `getbrolls.sdk.registry` has not been imported yet.
            Importing only `getbrolls.sdk` is not enough (the names are resolved on demand); the first access to
            `getbrolls.sdk.get_registry`, or the direct import of `getbrolls.sdk.registry`, installs the function.
    """
    return _STATE["build"]()
