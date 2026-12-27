"""Refusals written by the core of the SDK itself, in a leaf module.

`api`, `registry` and `guard` import from here: `guard` has to recognize these
types (their text belongs to the core and may reach the person) without importing the modules that
import it. The names are still reachable as `api.ApiError` and `registry.RegistryError`.
"""


class ApiError(ValueError):
    """Refusal written by `PluginApi` itself (wrong use of the API): the text belongs to the core,
    so it reaches the person even when the plugin lets the exception through."""


class RegistryError(ValueError):
    """Registration refused by the `Registry` (a name that is not valid, repeated or outside the contract)."""
