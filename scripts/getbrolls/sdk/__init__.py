# AGPL-3.0-only. The additional permission for plugins is in PLUGIN_EXCEPTION.md.
"""Extension SDK of getbrolls.

Only what this package exports is a public contract; the rest of `getbrolls` is
internal and can change without notice. `SDK_API` changes only in a major version.

The public names are resolved on demand (PEP 562): importing the package does not
load any submodule. In particular, `getbrolls.sdk.registry`, which installs the
registry builder, is only imported on the first access to `get_registry`.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .contracts import (
        RESOLVER_KINDS,
        SDK_API,
        CommandContext,
        CommandSpec,
        Exporter,
        ExporterSpec,
        ExportResult,
        MediaRequest,
        PluginError,
        Preset,
        Provider,
        ProviderCapabilities,
        Resolver,
        ResolverHit,
        ResolverSpec,
        Route,
        RouteResult,
    )
    from .registry import get_registry

__all__ = [
    "RESOLVER_KINDS",
    "SDK_API",
    "CommandContext",
    "CommandSpec",
    "ExportResult",
    "Exporter",
    "ExporterSpec",
    "MediaRequest",
    "PluginError",
    "Preset",
    "Provider",
    "ProviderCapabilities",
    "Resolver",
    "ResolverHit",
    "ResolverSpec",
    "Route",
    "RouteResult",
    "get_registry",
]


def __getattr__(name):
    if name not in __all__:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    if name == "get_registry":
        from .registry import get_registry as value  # pylint: disable=import-outside-toplevel
    else:
        from . import contracts  # pylint: disable=import-outside-toplevel

        value = contracts.__dict__[name]
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(__all__))
