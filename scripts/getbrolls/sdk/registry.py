"""Typed registry of the extensions: the core registers itself first and always wins."""

import dataclasses
import logging
from typing import cast

from . import registry_state
from .contracts import (
    CORE,
    MATCH_KINDS,
    MEDIA_KINDS,
    NAME_RE,
    RESOLVER_KINDS,
    ROUTE_STAGES,
    CommandSpec,
    EnvironmentSpec,
    ExporterSpec,
    Preset,
    Provider,
    ProviderCapabilities,
    ResolverSpec,
    Route,
)
from .errors import RegistryError
from .kinds import SUPPORTED_SINGULAR

KINDS = SUPPORTED_SINGULAR
HELP_MAX_CHARS = 200
# How the text of a preset ends, before `: <url>`: the documented form first, then the one of plugins written for 2.6.x.
PRESET_ENDINGS = ("check the source page", "verifique a página da fonte")


def _check_name(kind: str, name: object) -> None:
    # `type(...) is str`, never `isinstance`: a str subclass from the plugin kept as a
    # dictionary key would run its own `__eq__`/`__hash__` in every lookup of the core.
    if type(name) is not str or not NAME_RE.fullmatch(name):
        raise RegistryError(
            f"The {kind} name is not valid: {name!r}; use 2–32 characters a-z, 0-9 and _, starting with a letter."
        )


_BOOL_FIELDS = ("search", "resolve_url", "download")
_TEXT_FIELDS = ("match_kind", "transport", "seek")
_TUPLE_FIELDS = ("media_kinds", "url_hosts")
_OPTIONAL_TEXT_FIELDS = ("env_key", "route")
TEXT_FIELD_MAX_CHARS = 200


def _texts(value: object) -> tuple[str, ...] | None:
    if type(value) not in (tuple, list):
        return None
    items = tuple(cast("tuple[object, ...]", value))
    if any(type(item) is not str or not item or len(item) > TEXT_FIELD_MAX_CHARS for item in items):
        return None
    return cast("tuple[str, ...]", items)


def _plain_capabilities(name: str, caps: ProviderCapabilities) -> ProviderCapabilities:
    """Copy with core types only, checked field by field.

    Read a single time, inside the isolation of `register()`: after that the core only
    reads this copy, never again the object of the plugin (which can have a property that
    changes, raises or returns `bytes`/`NaN`/int where text or a bool is expected)."""
    values: dict[str, object] = {}
    for field in dataclasses.fields(ProviderCapabilities):
        # lenient: dynamic getattr over dataclass field names, not an existence check on a path
        values[field.name] = getattr(caps, field.name)
    problems = [key for key in _BOOL_FIELDS if type(values[key]) is not bool]
    problems += [
        key
        for key in _TEXT_FIELDS
        if type(values[key]) is not str or not values[key] or len(cast("str", values[key])) > TEXT_FIELD_MAX_CHARS
    ]
    problems += [
        key
        for key in _OPTIONAL_TEXT_FIELDS
        if values[key] is not None
        and (type(values[key]) is not str or not values[key] or len(cast("str", values[key])) > TEXT_FIELD_MAX_CHARS)
    ]
    for key in _TUPLE_FIELDS:
        texts = _texts(values[key])
        if texts is None:
            problems.append(key)
        else:
            values[key] = texts
    if problems:
        raise RegistryError(
            f"Provider {name!r}: capabilities.{problems[0]} has the wrong type "
            "(bool for search/resolve_url/download, text for the others, a tuple of texts for "
            "media_kinds/url_hosts, None or text for env_key/route)."
        )
    return ProviderCapabilities(**values)  # type: ignore[arg-type] - types checked above


class PluginProvider:
    """What the core keeps of a plugin provider: the name and capabilities copied at
    registration, and the methods already bound. Calling `search`/`resolve`/`refresh` still
    runs plugin code, so the caller always goes through `guard.call`/`guard.rows`."""

    __slots__ = ("_refresh", "_resolve", "_search", "capabilities", "name")

    def __init__(self, name: str, capabilities: ProviderCapabilities, provider: object) -> None:
        self.name = name
        self.capabilities = capabilities
        self._search = getattr(provider, "search", None)
        self._resolve = getattr(provider, "resolve", None)
        self._refresh = getattr(provider, "refresh", None)

    def search(self, query: str, limit: int, media: str) -> list[dict]:
        """Pass the search on to the `search` method of the plugin."""
        return self._search(query, limit, media)  # type: ignore[misc] - only called inside the guard

    def resolve(self, url: str) -> dict | None:
        """Pass the URL on to the `resolve` method of the plugin."""
        return self._resolve(url)  # type: ignore[misc] - only called inside the guard

    def refresh(self, item: dict) -> dict:
        """Pass the candidate on to the `refresh` method of the plugin."""
        return self._refresh(item)  # type: ignore[misc] - only called inside the guard

    def bound(self, method: str) -> object:
        """The method of the plugin captured at registration (`None` if it was missing), for `check`."""
        return {"search": self._search, "resolve": self._resolve, "refresh": self._refresh}.get(method)


class Registry:  # pylint: disable=too-many-public-methods  # one register/look-up pair per extension type
    """Registered sources, presets, routes, commands, exporters and resolvers, with the owner of each one.

    The core registers first; a name (or host) already taken refuses the next registration."""

    def __init__(self) -> None:
        self._items: dict[str, dict[str, object]] = {kind: {} for kind in KINDS}
        self._owners: dict[str, dict[str, str]] = {kind: {} for kind in KINDS}
        self._hosts: dict[str, str] = {}
        # Stage read once at registration: the core decides by what was registered, without
        # reading an attribute of a plugin object again outside the guard.
        self._stages: dict[str, str] = {}
        # Roots of `permissions.paths` of the owner of each resolver, resolved at registration.
        self._roots: dict[str, tuple[str, ...]] = {}
        # Resolvers whose owner had a root ignored because it did not match the pin recorded by `enable`.
        self._roots_changed: set[str] = set()
        # plugin id → inventory row (status, reason); filled in by the loader.
        self.plugins: dict[str, dict] = {}

    def _claim(self, kind: str, name: str, owner: str) -> None:
        current = self._owners[kind].get(name)
        if current is not None:
            raise RegistryError(
                f"{kind} {name!r} is already registered by {current}; the registration by {owner} was refused."
            )

    def add_provider(self, provider: Provider, owner: str = CORE) -> None:
        """Register a source and its hosts; one from a plugin becomes a `PluginProvider` with checked capabilities."""
        name = getattr(provider, "name", None)
        _check_name("provider", name)
        name = cast("str", name)
        caps = getattr(provider, "capabilities", None)
        if not isinstance(caps, ProviderCapabilities):
            raise RegistryError(f"Provider {name!r}: capabilities must be ProviderCapabilities.")
        if owner != CORE:
            caps = _plain_capabilities(name, caps)
            provider = cast("Provider", PluginProvider(name, caps, provider))
        if caps.match_kind not in MATCH_KINDS or not set(caps.media_kinds) <= set(MEDIA_KINDS):
            raise RegistryError(f"Provider {name!r}: match_kind or media_kinds does not match the contract.")
        self._claim("provider", name, owner)
        taken = [host for host in caps.url_hosts if host in self._hosts]
        if taken:
            raise RegistryError(
                f"Host {taken[0]} already belongs to the source {self._hosts[taken[0]]}; {name!r} was refused."
            )
        self._items["provider"][name] = provider
        self._owners["provider"][name] = owner
        for host in caps.url_hosts:
            self._hosts[host] = name

    def provider(self, name: str) -> Provider | None:
        """The source `name`, or `None`."""
        return self._items["provider"].get(name)  # type: ignore[return-value]

    def provider_names(self) -> tuple[str, ...]:
        """Names of the sources, in registration order."""
        return tuple(self._items["provider"])

    def provider_for_host(self, host: str) -> Provider | None:
        """The source that owns `host` (from `url_hosts`), or `None`."""
        name = self._hosts.get(host)
        return self.provider(name) if name else None

    def add_preset(self, name: str, url: str, text: str, owner: str = CORE) -> None:
        """Register a preset of conditions; the text must end by pointing to the source page."""
        _check_name("preset", name)
        if type(url) is not str:
            raise RegistryError(f"Preset {name!r}: url must be text.")
        if type(text) is not str or not text.rstrip().endswith(tuple(f"{end}: {url}" for end in PRESET_ENDINGS)):
            raise RegistryError(f'Preset {name!r}: the text must end with "{PRESET_ENDINGS[0]}: {url}".')
        self._claim("preset", name, owner)
        self._items["preset"][name] = Preset(name, url, text)
        self._owners["preset"][name] = owner

    def preset(self, name: str) -> Preset | None:
        """The preset `name`, or `None`."""
        return self._items["preset"].get(name)  # type: ignore[return-value]

    def preset_names(self) -> tuple[str, ...]:
        """Names of the presets, in registration order."""
        return tuple(self._items["preset"])

    def add_route(self, route: Route, owner: str = CORE) -> None:
        """Register a route; the stage (`preview` or `fetch`) is read once, here."""
        name = getattr(route, "name", None)
        _check_name("route", name)
        name = cast("str", name)
        stage = getattr(route, "stage", None)
        if type(stage) is not str or stage not in ROUTE_STAGES:
            raise RegistryError(f'Route {name!r}: stage must be "preview" or "fetch".')
        if not callable(getattr(route, "prepare", None)):
            raise RegistryError(f"Route {name!r}: the method prepare(item, workdir) is missing.")
        self._claim("route", name, owner)
        self._items["route"][name] = route
        self._owners["route"][name] = owner
        self._stages[name] = cast("str", stage)

    def route(self, name: str) -> Route | None:
        """The route `name`, or `None`."""
        return self._items["route"].get(name)  # type: ignore[return-value]

    def route_stage(self, name: str) -> str | None:
        """The registered stage of the route `name`, or `None`."""
        return self._stages.get(name)

    def route_names(self) -> tuple[str, ...]:
        """Names of the routes, in registration order."""
        return tuple(self._items["route"])

    def add_command(self, spec: CommandSpec, owner: str) -> None:
        """Register a command in the space of the plugin that owns it (`getbrolls x <plugin> <command>`)."""
        if not isinstance(spec, CommandSpec):
            raise RegistryError("The command must be a CommandSpec.")
        name, help_text, handler = spec.name, spec.help, spec.handler
        _check_name("command", name)
        if type(help_text) is not str or not 0 < len(help_text.strip()) <= HELP_MAX_CHARS:
            raise RegistryError(f"Command {name!r}: help is required, with up to {HELP_MAX_CHARS} characters.")
        if not callable(handler):
            raise RegistryError(f"Command {name!r}: handler must be callable.")
        # Plain copy: the core never again reads an attribute of a CommandSpec (or subclass) of the plugin.
        spec = CommandSpec(name, help_text, handler)
        # Commands live in the space of the plugin (`getbrolls x <plugin> <command>`): the key
        # carries the owner, so two plugins can have a "sync" command each.
        key = f"{owner}:{spec.name}"
        self._claim("command", key, owner)
        self._items["command"][key] = spec
        self._owners["command"][key] = owner

    def command(self, plugin_id: str, name: str) -> CommandSpec | None:
        """The command `name` of the plugin `plugin_id`, or `None`."""
        return self._items["command"].get(f"{plugin_id}:{name}")  # type: ignore[return-value]

    def command_keys(self) -> tuple[tuple[str, str], ...]:
        """`(plugin, command)` of each registered command."""
        return tuple(tuple(key.split(":", 1)) for key in self._items["command"])  # type: ignore[return-value]

    def add_exporter(self, spec: ExporterSpec, owner: str) -> None:
        """Register an exporter."""
        if not isinstance(spec, ExporterSpec):
            raise RegistryError("The exporter must be an ExporterSpec.")
        name, description, export = spec.name, spec.description, spec.export
        _check_name("exporter", name)
        if type(description) is not str or not 0 < len(description.strip()) <= HELP_MAX_CHARS:
            raise RegistryError(f"Exporter {name!r}: description is required, with up to {HELP_MAX_CHARS} characters.")
        if not callable(export):
            raise RegistryError(f"Exporter {name!r}: export must be callable.")
        # Plain copy: the core never again reads an attribute of the object that the plugin delivered.
        spec = ExporterSpec(name, description, export)
        self._claim("exporter", name, owner)
        self._items["exporter"][name] = spec
        self._owners["exporter"][name] = owner

    def add_environment(self, spec: EnvironmentSpec, owner: str) -> None:
        """Register an environment bridge."""
        if not isinstance(spec, EnvironmentSpec):
            raise RegistryError("The bridge must be an EnvironmentSpec.")
        name, description = spec.name, spec.description
        _check_name("bridge", name)
        if type(description) is not str or not 0 < len(description.strip()) <= HELP_MAX_CHARS:
            raise RegistryError(f"Bridge {name!r}: description is required, with up to {HELP_MAX_CHARS} characters.")
        if not callable(spec.package) or not callable(spec.readback):
            raise RegistryError(f"Bridge {name!r}: package and readback must be callable.")
        # Plain copy: the core never again reads an attribute of the object that the plugin delivered.
        spec = EnvironmentSpec(name, description, spec.package, spec.readback)
        self._claim("environment", name, owner)
        self._items["environment"][name] = spec
        self._owners["environment"][name] = owner

    def environment(self, name: str) -> EnvironmentSpec | None:
        """The bridge `name`, or `None`."""
        return self._items["environment"].get(name)  # type: ignore[return-value]

    def environment_names(self) -> tuple[str, ...]:
        """Names of the registered bridges, in registration order."""
        return tuple(self._items["environment"])

    def exporter(self, name: str) -> ExporterSpec | None:
        """The exporter `name`, or `None`."""
        return self._items["exporter"].get(name)  # type: ignore[return-value]

    def exporter_names(self) -> tuple[str, ...]:
        """Names of the exporters, in registration order."""
        return tuple(self._items["exporter"])

    def add_resolver(
        self, spec: ResolverSpec, owner: str, roots: tuple[str, ...], *, roots_changed: bool = False
    ) -> None:
        """Register a resolver with the roots of `permissions.paths` of its owner.

        `roots_changed`: some root of the owner was left out because it did not match the pin
        recorded by `enable` (the refusal of a resolver with no root says this, not "no folder is valid")."""
        if not isinstance(spec, ResolverSpec):
            raise RegistryError("The resolver must be a ResolverSpec.")
        name, kinds, resolve = spec.name, spec.kinds, spec.resolve
        _check_name("resolver", name)
        items = _texts(kinds)
        if not items or len(set(items)) != len(items) or not set(items) <= set(RESOLVER_KINDS):
            raise RegistryError(
                f"Resolver {name!r}: kinds must be a non-empty list, without repetition, "
                f"of: {', '.join(RESOLVER_KINDS)}."
            )
        if not callable(resolve):
            raise RegistryError(f"Resolver {name!r}: resolve must be callable.")
        if type(roots) is not tuple or any(type(root) is not str or not root for root in roots):
            raise RegistryError(f"Resolver {name!r}: roots must be a tuple of paths.")
        spec = ResolverSpec(name, items, resolve)
        self._claim("resolver", name, owner)
        self._items["resolver"][name] = spec
        self._owners["resolver"][name] = owner
        self._roots[name] = roots
        if roots_changed:
            self._roots_changed.add(name)

    def resolver(self, name: str) -> ResolverSpec | None:
        """The resolver `name`, or `None`."""
        return self._items["resolver"].get(name)  # type: ignore[return-value]

    def resolver_roots(self, name: str) -> tuple[str, ...]:
        """Roots kept with the resolver `name` (empty if there are none)."""
        return self._roots.get(name, ())

    def resolver_roots_changed(self, name: str) -> bool:
        """Was any root of the owner of the resolver `name` left out because it did not match the pin?"""
        return name in self._roots_changed

    def resolvers_for(self, kind: str) -> list[tuple[str, ResolverSpec]]:
        """`(owner, spec)` of the resolvers of `kind`: by owner id and, within one owner, in
        registration order (`sorted` is stable), so the order is the same in every run."""
        found = [
            (self._owners["resolver"][name], cast("ResolverSpec", spec))
            for name, spec in self._items["resolver"].items()
            if kind in cast("ResolverSpec", spec).kinds
        ]
        return sorted(found, key=lambda pair: pair[0])

    def owned_by(self, owner: str) -> dict[str, list[str]]:
        """Names (keys, for commands) registered by `owner`, by kind."""
        return {kind: [name for name, who in self._owners[kind].items() if who == owner] for kind in KINDS}

    def owner(self, kind: str, name: str) -> str | None:
        """Owner (`core` or the plugin id) of `name` in `kind`, or `None`."""
        return self._owners[kind].get(name)

    def remove_owner(self, owner: str) -> None:
        """Remove from the registry everything that `owner` registered (a plugin that failed to load)."""
        for kind in KINDS:
            for name in [n for n, o in self._owners[kind].items() if o == owner]:
                del self._owners[kind][name]
                del self._items[kind][name]
        self._hosts = {host: name for host, name in self._hosts.items() if name in self._items["provider"]}
        self._stages = {name: stage for name, stage in self._stages.items() if name in self._items["route"]}
        self._roots = {name: roots for name, roots in self._roots.items() if name in self._items["resolver"]}
        self._roots_changed &= set(self._items["resolver"])


def get_registry() -> Registry:
    """Registry of the process; built on the first lookup (the start-up of the CLI stays fast).

    An enabled plugin that fails to load is left out (and shows up in `doctor`);
    the built-ins always go in.

    Returns:
        The registry with the built-ins and the enabled plugins.
    """
    registry = registry_state.current()
    if registry is None:
        from . import loader

        registry = _builtins_only()
        # Building the plugin registry never takes down the built-ins (providers/doctor/rules/search).
        try:
            loader.load_enabled(registry)
        except BaseException as exc:  # pylint: disable=broad-exception-caught  # deliberate isolation of plugins
            if type(exc) is KeyboardInterrupt:
                raise
            from .. import logs
            from .guard import safe_type_name

            logs.event(logs.get("sdk"), logging.WARNING, "plugin_failed", plugin="-", error=safe_type_name(exc))
            registry = _builtins_only()
        registry_state.remember(registry)
    return registry


def _builtins_only() -> Registry:
    from .. import presets, providers

    registry = Registry()
    providers.register_builtins(registry)
    presets.register_builtins(registry)
    return registry


def reset_registry() -> None:
    """Discard the registry already built: `plugins enable/disable` and tests start again from zero."""
    registry_state.forget()


def built_registry() -> Registry | None:
    """The registry of the process if it was already built, without building it as a side
    effect (`get_registry()` builds it and runs the enabled plugins on the first lookup).
    Used by callers that only want to reuse a registry that another part of the command
    already built, without forcing plugin code to load."""
    return registry_state.current()


def _build() -> Registry:
    """`get_registry()` read at the time of the call (a test that replaces `get_registry` takes effect here too)."""
    return get_registry()


# `registry_state.get()` builds the registry through here: the modules that this one imports for
# the built-ins (`presets`) ask for the registry without importing `registry` back.
registry_state.set_builder(_build)
