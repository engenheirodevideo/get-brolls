"""Contract checks for plugin authors: the same ones that `plugins --action check` runs.

Each `check_*` raises `AssertionError` with a sentence that says what to fix; use them
directly in the `unittest` of your plugin, or `check_plugin(folder)` to check everything
that `register(api)` registers, without installing anything. `command_context` builds the same
`CommandContext` that `x` gives to the handler, over a test project folder.
"""

import inspect
import os
from pathlib import Path
from typing import TYPE_CHECKING, NoReturn

from .contracts import (
    NAME_RE,
    RESOLVER_KINDS,
    ROUTE_STAGES,
    CommandContext,
    CommandSpec,
    ExporterSpec,
    ProviderCapabilities,
    ResolverSpec,
)
from .kinds import SUPPORTED_SINGULAR, plural

if TYPE_CHECKING:
    from .registry import Registry


def command_context(
    plugin_id: str, project: str | os.PathLike[str] | None = None, *, project_write: tuple | list = ()
) -> CommandContext:
    """The `CommandContext` that `x <plugin> <command>` would give, to test a handler.

    Args:
        plugin_id: id of the plugin.
        project: folder of the test project (a temporary one), or `None`, as when `--project` is not passed.
        project_write: the areas approved in the pin, such as `["analysis"]`; empty means it only reads.

    Returns:
        The context, with `ctx.analysis` really writing to `<project>/analysis/`.
    """
    root = Path(project).expanduser().resolve() if project is not None else None
    return CommandContext(plugin_id, root, permissions={"project_write": list(project_write)})


def _fail(message: str) -> NoReturn:
    raise AssertionError(message)


def _accepts(fn, count):
    try:
        inspect.signature(fn).bind(*range(count))
    except TypeError:
        return False
    except ValueError:
        return True  # built-in without a readable signature: the registry already checked that it is callable
    return True


def _named(kind, obj):
    name = getattr(obj, "name", None)
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        _fail(f"{kind}: name must have 2–32 characters a-z, 0-9 and _, starting with a letter; got {name!r}.")
    return name


def check_provider(provider: object) -> None:
    """Check the name, the capabilities and the `search`/`resolve`/`refresh` methods of a source.

    Args:
        provider: the source that the plugin gives to `api.provider` (or the one kept in the registry).

    Raises:
        AssertionError: with a sentence that says what to fix.
    """
    name = _named("Provider", provider)
    if not isinstance(getattr(provider, "capabilities", None), ProviderCapabilities):
        _fail(f"Provider {name}: capabilities must be ProviderCapabilities.")
    from .registry import PluginProvider

    for method, count in (("search", 3), ("resolve", 1), ("refresh", 1)):
        # In the registry, a plugin provider becomes a `PluginProvider` (snapshot): what
        # is checked is the plugin method captured there, not the forwarding of the snapshot.
        # lenient: dynamic getattr of a provider method name, not an existence check on a path
        fn = provider.bound(method) if isinstance(provider, PluginProvider) else getattr(provider, method, None)
        if not callable(fn) or not _accepts(fn, count):
            _fail(f"Provider {name}: the method {method}() with {count} argument(s) besides self is missing.")


def check_route(route: object) -> None:
    """Check the name, the stage and the `prepare(item, workdir)` method of a route.

    Args:
        route: the route that the plugin gives to `api.route`.

    Raises:
        AssertionError: with a sentence that says what to fix.
    """
    name = _named("Route", route)
    if getattr(route, "stage", None) not in ROUTE_STAGES:
        _fail(f'Route {name}: stage must be "preview" or "fetch".')
    prepare = getattr(route, "prepare", None)
    if not callable(prepare) or not _accepts(prepare, 2):
        _fail(f"Route {name}: the method prepare(item, workdir) is missing.")


def check_command(spec: object) -> None:
    """Check the name, the help and the `handler(args, ctx)` of a command.

    Args:
        spec: the `CommandSpec` kept in the registry by `api.command`.

    Raises:
        AssertionError: with a sentence that says what to fix.
    """
    if not isinstance(spec, CommandSpec):
        _fail("Command: register it with api.command(name, handler, help).")
    _named("Command", spec)
    if not isinstance(spec.help, str) or not spec.help.strip():
        _fail(f"Command {spec.name}: help cannot be empty.")
    if not callable(spec.handler) or not _accepts(spec.handler, 2):
        _fail(f"Command {spec.name}: the handler must accept (args, ctx).")


def check_exporter(spec: object) -> None:
    """Check the form of the exporter and a real export with the sample plan.

    The plan is that of `exporters.sample_plan()`, and the result goes through the SAME
    validator as the core.

    Args:
        spec: the `ExporterSpec` kept in the registry by `api.exporter`.

    Raises:
        AssertionError: with a sentence that says what to fix.
    """
    from .exporters import ExportValidationError, sample_plan, validate_export_result

    if not isinstance(spec, ExporterSpec):
        _fail("Exporter: register it with api.exporter(name, export, description).")
    _named("Exporter", spec)
    if not isinstance(spec.description, str) or not spec.description.strip():
        _fail(f"Exporter {spec.name}: description cannot be empty.")
    if not callable(spec.export) or not _accepts(spec.export, 2):
        _fail(f"Exporter {spec.name}: export must accept (plan, options).")
    plan = sample_plan()
    result = spec.export(plan, {"args": {}})
    try:
        validated = validate_export_result(result)
    except ExportValidationError as exc:
        _fail(f"Exporter {spec.name}: with the sample plan, {exc}")
    from ..export_folder import RESERVED_NAMES

    reserved = sorted(path for path in validated.files if path.casefold() in RESERVED_NAMES)
    if reserved:
        _fail(f"Exporter {spec.name}: uses a name reserved by getbrolls in the export folder: {', '.join(reserved)}.")


def check_resolver(spec: object) -> None:
    """Check the name, the kinds and the `resolve(kind, name)` of a resolver.

    Args:
        spec: the `ResolverSpec` kept in the registry by `api.resolver`.

    Raises:
        AssertionError: with a sentence that says what to fix.
    """
    if not isinstance(spec, ResolverSpec):
        _fail("Resolver: register it with api.resolver(name, resolve, kinds).")
    _named("Resolver", spec)
    kinds = spec.kinds
    if (
        not kinds
        or not isinstance(kinds, tuple)
        or not set(kinds) <= set(RESOLVER_KINDS)
        or len(set(kinds)) != len(kinds)
    ):
        _fail(
            f"Resolver {spec.name}: kinds must be a non-empty list, without repetition, "
            f"of: {', '.join(RESOLVER_KINDS)}."
        )
    if not callable(spec.resolve) or not _accepts(spec.resolve, 2):
        _fail(f"Resolver {spec.name}: resolve must accept (kind, name).")


def check_registry(registry: "Registry", owner: str) -> dict[str, list[str]]:
    """Run the checks on everything that `owner` registered.

    Args:
        registry: the registry where the plugin registered its extensions.
        owner: id of the plugin.

    Returns:
        The names checked, by type (`providers`, `presets`, `routes`, `commands`,
        `exporters`, `resolvers`).

    Raises:
        AssertionError: with a sentence that says what to fix, at the first check that fails.
    """
    owned = registry.owned_by(owner)
    for name in owned["provider"]:
        check_provider(registry.provider(name))
    for name in owned["route"]:
        check_route(registry.route(name))
    for key in owned["command"]:
        check_command(registry.command(*key.split(":", 1)))
    for name in owned["exporter"]:
        check_exporter(registry.exporter(name))
    for name in owned["resolver"]:
        check_resolver(registry.resolver(name))
    names = {**owned, "command": [key.split(":", 1)[1] for key in owned["command"]]}
    return {plural(kind): names[kind] for kind in SUPPORTED_SINGULAR}


def _checked_folder(folder):
    """Manifest of `folder`, refusing what `install` would refuse: an incompatible plugin,
    a nested VCS, a symbolic link and bytecode."""
    from . import loader
    from .manifest import compatibility_problem, read_manifest

    manifest = read_manifest(folder, require_folder_match=False)
    problem = compatibility_problem(manifest)
    if problem:
        raise ValueError(f"Plugin {manifest['id']}: {problem}")
    nested = loader.nested_vcs(folder)
    if nested is not None:
        raise ValueError(
            f"Plugin {manifest['id']}: nested version control folder ({nested}); remove it from the folder."
        )
    content = loader.content_problem(folder, loader.shipped_bytecode(folder))
    if content is not None:
        raise ValueError(f"Plugin {manifest['id']}: {loader.content_reason(content, 'run the check again')}")
    return manifest


def _builtins_registry():
    """Disposable registry with only the built-ins, to catch a name collision."""
    from .. import presets, providers
    from .registry import Registry

    registry = Registry()
    providers.register_builtins(registry)
    presets.register_builtins(registry)
    return registry


def check_plugin(folder: str | os.PathLike[str]) -> dict:
    """Manifest + `register(api)` in a disposable registry + the checks above.

    This is `plugins --action check`: it validates the manifest and runs `register()` against
    a disposable registry with the built-ins, to catch a name collision without enabling
    anything.

    Args:
        folder: folder of the plugin.

    Returns:
        The preview of the plugin (manifest, permissions, sha256, warnings) with `ok`,
        `manifest_file`, the names checked in `contracts` and, in `requires`, what
        the `requires` of the manifest asks for and what is missing in this installation
        (`requirements.report`; it does not change `ok`).

    Raises:
        ManifestError: the manifest is absent or not in the format.
        ValueError: the plugin is incompatible, has content that `install` would refuse, or
            failed in `register()` or in the contract check.
    """
    from . import guard, loader, requirements
    from .manifest import MANIFEST_NAME

    folder = Path(folder).resolve()
    manifest = _checked_folder(folder)
    registry = _builtins_registry()
    plugin_id = manifest["id"]
    loader.disable_bytecode()
    # Same isolation as loading (BaseException, safe type, no chain). Here,
    # and only here, the text of an exact built-in type (RuntimeError('boom')) also appears:
    # `check` is the tool of the plugin author, running the folder they pointed to.
    failure = guard.attempt(plugin_id, loader.register_plugin, folder, manifest, registry, builtin_text=True).failure
    if failure is not None:
        detail = f": {guard.without_prefix(plugin_id, failure.text)}" if failure.text else "."
        raise ValueError(f"Plugin {plugin_id}: {failure.type_name}{detail}") from None
    checked = guard.attempt(plugin_id, check_registry, registry, plugin_id, builtin_text=True)
    if checked.failure is not None:
        detail = checked.failure.text or f"the check failed ({checked.failure.type_name})."
        raise ValueError(f"Plugin {plugin_id}: contract: {guard.without_prefix(plugin_id, detail)}") from None
    return {
        "ok": True,
        **loader.plugin_preview(manifest, folder),
        "manifest_file": MANIFEST_NAME,
        "contracts": checked.value,
        "requires": requirements.report(manifest),
    }
