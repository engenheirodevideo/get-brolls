"""Single spelling of the extension types that this version of the SDK loads.

The manifest uses the plural (`contributes.providers`); the CLI, the registry and the scaffold
use the singular (`provider`). Every place that needs one of the two takes it from here.
Standard library only: a leaf module, importable by any other one of the SDK.
"""

from collections.abc import Mapping

SINGULAR_TO_PLURAL: dict[str, str] = {
    "provider": "providers",
    "preset": "presets",
    "route": "routes",
    "command": "commands",
    "exporter": "exporters",
    "resolver": "resolvers",
    "environment": "environments",
}
PLURAL_TO_SINGULAR: dict[str, str] = {plural_kind: kind for kind, plural_kind in SINGULAR_TO_PLURAL.items()}
SUPPORTED_SINGULAR: tuple[str, ...] = tuple(SINGULAR_TO_PLURAL)
SUPPORTED_PLURAL: tuple[str, ...] = tuple(SINGULAR_TO_PLURAL.values())
# Types that only an official plugin contributes in this version: a third-party manifest, `plugins new` and the
# marketplace index refuse them (opening them to third parties is for another version, with a security review).
OFFICIAL_ONLY_SINGULAR: tuple[str, ...] = ("environment",)
THIRD_PARTY_SINGULAR: tuple[str, ...] = tuple(kind for kind in SUPPORTED_SINGULAR if kind not in OFFICIAL_ONLY_SINGULAR)


def plural(kind: str) -> str:
    """`provider` → `providers`; `ValueError` for a type that the SDK does not load."""
    try:
        return SINGULAR_TO_PLURAL[kind]
    except (KeyError, TypeError):
        raise ValueError(f"unknown extension type: {kind!r}; use {', '.join(SUPPORTED_SINGULAR)}.") from None


def singular(kind: str) -> str:
    """`providers` → `provider`; `ValueError` for a type that the SDK does not load."""
    try:
        return PLURAL_TO_SINGULAR[kind]
    except (KeyError, TypeError):
        raise ValueError(f"unknown extension type: {kind!r}; use {', '.join(SUPPORTED_PLURAL)}.") from None


def contributed(contributes: Mapping[str, list[str]]) -> list[str]:
    """Types (in the singular, in alphabetical order) with at least one name in `contributes`.

    Types reserved for future versions (`analyzers`, `catalogs`…) are left out:
    this version of the SDK does not load them."""
    return sorted(
        PLURAL_TO_SINGULAR[kind] for kind, names in contributes.items() if kind in PLURAL_TO_SINGULAR and names
    )
