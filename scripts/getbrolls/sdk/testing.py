"""Checagens de contrato para quem escreve plugin — as mesmas que `plugins --action check` roda.

Cada `check_*` levanta `AssertionError` com uma frase que diz o que corrigir; use
direto no `unittest` do seu plugin, ou `check_plugin(pasta)` para conferir tudo o
que o `register(api)` registra, sem instalar nada. `command_context` monta o mesmo
`CommandContext` que o `x` entrega ao handler, sobre uma pasta de projeto de teste.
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
    """O `CommandContext` que `x <plugin> <comando>` entregaria, para testar um handler.

    Args:
        plugin_id: id do plugin.
        project: pasta do projeto de teste (um temporário), ou `None` como sem `--project`.
        project_write: as áreas aprovadas no pin, como `["analysis"]`; vazio só lê.

    Returns:
        O contexto, com `ctx.analysis` gravando de verdade em `<project>/analysis/`.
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
        return True  # built-in sem assinatura legível: o registro já conferiu que é chamável
    return True


def _named(kind, obj):
    name = getattr(obj, "name", None)
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        _fail(f"{kind}: name must have 2–32 characters a-z, 0-9 and _, starting with a letter; got {name!r}.")
    return name


def check_provider(provider: object) -> None:
    """Confere nome, capabilities e os métodos `search`/`resolve`/`refresh` de uma fonte.

    Args:
        provider: a fonte que o plugin entrega a `api.provider` (ou a guardada no registro).

    Raises:
        AssertionError: com a frase do que corrigir.
    """
    name = _named("Provider", provider)
    if not isinstance(getattr(provider, "capabilities", None), ProviderCapabilities):
        _fail(f"Provider {name}: capabilities must be ProviderCapabilities.")
    from .registry import PluginProvider

    for method, count in (("search", 3), ("resolve", 1), ("refresh", 1)):
        # No registro, o provider de plugin vira um `PluginProvider` (snapshot): o que
        # se confere é o método do plugin capturado ali, não o repasse do snapshot.
        # lenient: dynamic getattr of a provider method name, not an existence check on a path
        fn = provider.bound(method) if isinstance(provider, PluginProvider) else getattr(provider, method, None)
        if not callable(fn) or not _accepts(fn, count):
            _fail(f"Provider {name}: the method {method}() with {count} argument(s) besides self is missing.")


def check_route(route: object) -> None:
    """Confere nome, estágio e o método `prepare(item, workdir)` de uma rota.

    Args:
        route: a rota que o plugin entrega a `api.route`.

    Raises:
        AssertionError: com a frase do que corrigir.
    """
    name = _named("Route", route)
    if getattr(route, "stage", None) not in ROUTE_STAGES:
        _fail(f'Route {name}: stage must be "preview" or "fetch".')
    prepare = getattr(route, "prepare", None)
    if not callable(prepare) or not _accepts(prepare, 2):
        _fail(f"Route {name}: the method prepare(item, workdir) is missing.")


def check_command(spec: object) -> None:
    """Confere nome, ajuda e `handler(args, ctx)` de um comando.

    Args:
        spec: o `CommandSpec` guardado no registro por `api.command`.

    Raises:
        AssertionError: com a frase do que corrigir.
    """
    if not isinstance(spec, CommandSpec):
        _fail("Command: register it with api.command(name, handler, help).")
    _named("Command", spec)
    if not isinstance(spec.help, str) or not spec.help.strip():
        _fail(f"Command {spec.name}: help cannot be empty.")
    if not callable(spec.handler) or not _accepts(spec.handler, 2):
        _fail(f"Command {spec.name}: the handler must accept (args, ctx).")


def check_exporter(spec: object) -> None:
    """Confere a forma do exportador e uma exportação de verdade com o plano de exemplo.

    O plano é o de `exporters.sample_plan()`, e o resultado passa pelo MESMO
    validador do core.

    Args:
        spec: o `ExporterSpec` guardado no registro por `api.exporter`.

    Raises:
        AssertionError: com a frase do que corrigir.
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
    """Confere nome, tipos e `resolve(kind, name)` de um resolvedor.

    Args:
        spec: o `ResolverSpec` guardado no registro por `api.resolver`.

    Raises:
        AssertionError: com a frase do que corrigir.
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
    """Roda as checagens em tudo o que `owner` registrou.

    Args:
        registry: o registro onde o plugin registrou suas extensões.
        owner: id do plugin.

    Returns:
        Os nomes conferidos, por tipo (`providers`, `presets`, `routes`, `commands`,
        `exporters`, `resolvers`).

    Raises:
        AssertionError: com a frase do que corrigir, na primeira checagem que falhar.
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
    """Manifesto de `folder`, recusando o que o `install` recusaria: plugin incompatível,
    VCS aninhado, link simbólico e bytecode."""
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
    """Registro descartável só com os built-ins, para pegar colisão de nome."""
    from .. import presets, providers
    from .registry import Registry

    registry = Registry()
    providers.register_builtins(registry)
    presets.register_builtins(registry)
    return registry


def check_plugin(folder: str | os.PathLike[str]) -> dict:
    """Manifesto + `register(api)` num registro descartável + as checagens acima.

    É o `plugins --action check`: valida o manifesto e executa o `register()` contra
    um registro descartável com os built-ins, para pegar colisão de nome sem habilitar
    nada.

    Args:
        folder: pasta do plugin.

    Returns:
        A prévia do plugin (manifesto, permissões, sha256, avisos) com `ok`,
        `manifest_file`, os nomes conferidos em `contracts` e, em `requires`, o que
        o `requires` do manifesto pede e o que falta nesta instalação
        (`requirements.report`; não muda o `ok`).

    Raises:
        ManifestError: manifesto ausente ou fora do formato.
        ValueError: plugin incompatível, com conteúdo que o `install` recusaria, que
            falhou no `register()` ou na checagem de contrato.
    """
    from . import guard, loader, requirements
    from .manifest import MANIFEST_NAME

    folder = Path(folder).resolve()
    manifest = _checked_folder(folder)
    registry = _builtins_registry()
    plugin_id = manifest["id"]
    loader.disable_bytecode()
    # Mesmo isolamento do carregamento (BaseException, tipo seguro, sem cadeia). Aqui,
    # e só aqui, o texto de um tipo embutido exato (RuntimeError('boom')) também aparece:
    # `check` é a ferramenta de quem escreve o plugin, rodando a pasta que ele apontou.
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
