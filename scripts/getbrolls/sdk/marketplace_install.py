"""`plugins --action install --id <id>@<marketplace>`: instalar pela entrada do índice fixado.

O índice em cache (`marketplace.load_index`, sha256 conferido) diz de onde vem o
plugin (`source`: repositório, commit, subpasta) e o que ele tem que ser
(`content_sha256` e os campos do manifesto). Nada aqui relaxa o fluxo de dois
passos do `install`:

- sem `--yes` a resposta é sempre a prévia, mesmo com `--expect`; o índice só
  pré-preenche o `expect` e o comando `next`, que a pessoa (ou o agente, depois de
  mostrar a prévia a ela) roda numa chamada separada;
- o sha256 do conteúdo materializado diferente do `content_sha256` da entrada é
  recusa dura (sem prévia nova), assim como um manifesto que diverge da entrada
  em `id`, `version`, `sdk_api`, `requires_getbrolls`, `permissions`,
  `contributes`, `requires`, `platforms` ou `license`; divergência só na
  `description` vira aviso;
- entrada retirada (`yanked`) é recusada; `deprecated` vira aviso; um id antigo
  de `renames` é recusado com o comando do id atual (nunca troca sozinho);
- `sdk_api`, `requires_getbrolls` e `platforms` da entrada são conferidos antes
  de buscar qualquer coisa; o teto de marketplaces do perfil vale antes de tudo.

O `tier` da entrada é o que o índice DECLARA: só o índice oficial (nome e origem
fixada, `marketplace.is_official`) sai com `tier_verified: true`; nos outros a saída
diz "declared by the marketplace, not verified". Nunca afrouxa nenhuma regra.

Um plugin que pede qualquer permissão só é confirmado com um valor derivado (o sha256
do conteúdo amarrado às permissões), que o índice não traz e só a prévia mostra — o
mesmo do update que acrescenta permissão. Limite conhecido: esse valor é derivado,
não secreto; um agente pode calculá-lo. Ele atrapalha quem copia o sha do índice,
mas não garante leitura humana: a prévia em chamada separada e a skill orientam
mostrá-la à pessoa antes de confirmar. Plugin sem permissão confirma com o sha do índice.
"""

import hashlib
import json
import logging

from .. import _paths, labels, logs
from ..errors import UsageError
from . import git_source, loader, marketplace
from . import install as plugin_install
from .manifest import compatibility_problem
from .marketplace import not_allowed
from .marketplace_index import BATCH_TIERS, manifest_mismatches, manifest_warnings, parse_plugin_ref, resolve_rename

_log = logs.get("sdk")

INSTALL_PERMISSIONS_NOTE = (
    "The plugin asks for permissions (see permissions_added). Show them to the person with the origin, the commit "
    "and the files. The --expect of this preview is a derived value that the index does not carry: it gets in the "
    "way of copying the sha from the index, but it does not guarantee that a person read the preview. If they "
    "agree, run the command in next. " + loader.NOT_SANDBOX
)
PREVIEW_NOTE = (
    "Show this preview to the person (permissions, origin, commit and files) before you confirm: --expect comes "
    "filled in from the index, and copying it without showing the preview skips the human review. If they agree, "
    "run the command in next. " + loader.NOT_SANDBOX
)


def _refused(action, reason, exc, **fields):
    """Registra a recusa (`marketplace_plugin_refused`: ação, motivo e o `error_code` do erro) e devolve `exc`."""
    return logs.refusal(_log, "marketplace_plugin_refused", exc, action=action, reason=reason, **fields)


def _search_hint(plugin_id):
    return _paths.cli_hint("plugins", "--action", "search", "--query", plugin_id)


def find_entry(index, plugin_id, name):
    """A entrada de `plugin_id` no índice; id renomeado ou ausente vira `ValueError` com a dica."""
    for entry in index["plugins"]:
        if entry["id"] == plugin_id:
            return entry
    incompatible = marketplace.incompatible_entry(index, plugin_id)
    if incompatible is not None:
        raise _refused(
            "install",
            "incompatible",
            ValueError(marketplace.incompatible_message(name, plugin_id, incompatible)),
            plugin=plugin_id,
            marketplace=name,
        )
    current = resolve_rename(index, plugin_id)
    if current is not None:
        raise _refused(
            "install",
            "renamed",
            ValueError(
                f"The plugin {plugin_id} was renamed to {current} in the marketplace {name}; use "
                + _paths.cli_hint("plugins", "--action", "install", "--id", f"{current}@{name}")
                + "."
            ),
            plugin=plugin_id,
            marketplace=name,
        )
    raise _refused(
        "install",
        "absent",
        ValueError(
            f"The marketplace {name} does not have the plugin {plugin_id}; search with {_search_hint(plugin_id)}."
        ),
        plugin=plugin_id,
        marketplace=name,
    )


def _yanked(plugin_id, name):
    return _refused(
        "install",
        "yanked",
        ValueError(
            f"The plugin {plugin_id} was withdrawn (yanked) from the marketplace {name}; "
            "it is not installed or updated from it."
        ),
        plugin=plugin_id,
        marketplace=name,
    )


def entry_warnings(entry):
    """Avisos que a entrada carrega por si (hoje, `deprecated`)."""
    deprecated = entry.get("deprecated")
    if not deprecated:
        return []
    replacement = f" Suggested replacement: {deprecated['replacement']}." if deprecated.get("replacement") else ""
    return [f"The plugin {entry['id']} is deprecated in the index: {deprecated['reason']}.{replacement}"]


def check_compatible(entry, action="install", marketplace_name=None):
    """`sdk_api`, `requires_getbrolls` e `platforms` da entrada, conferidos antes de qualquer busca."""
    problem = compatibility_problem(
        {
            "sdk_api": entry["sdk_api"],
            "requires_getbrolls": entry["requires_getbrolls"],
            "platforms": entry["platforms"],
        }
    )
    if problem:
        raise _refused(
            action,
            "incompatible",
            ValueError(f"Plugin {entry['id']}: {problem}"),
            plugin=entry["id"],
            marketplace=marketplace_name,
        )


def entry_spec(entry, pin, action="install"):
    """A origem git da entrada; `"."` é o repositório do próprio marketplace."""
    source = entry["source"]
    spec = git_source.parse_source(
        marketplace.resolve_repo(source["repo"], pin),
        commit=source["commit"],
        ref=source["ref"],
        subdir=source["subdir"],
    )
    if not isinstance(spec, git_source.GitSource):
        raise _refused(
            action,
            "entry_not_git",
            ValueError(
                f"The origin of the plugin {entry['id']} in the marketplace {pin.name} is no longer a git repository; "
                f"run plugins --action marketplace-update --marketplace {pin.name}."
            ),
            plugin=entry["id"],
            marketplace=pin.name,
        )
    return spec


def origin_extra(entry, pin):
    """O que a origem gravada em `plugins.json` ganha de quem instala pelo marketplace."""
    return {"marketplace": pin.name, "tier": entry["tier"], "index_commit": pin.commit}


def verifier(entry, warnings, extra_check=None, *, action="install", marketplace_name=None):
    """`verify(manifest, sha256)` do `install_from`/`update_from`: o conteúdo materializado
    tem que ser o da entrada. Os avisos (`description`) entram em `warnings`."""
    who = {"plugin": entry["id"], "marketplace": marketplace_name}

    def verify(manifest, sha):
        if sha != entry["content_sha256"]:
            raise _refused(
                action,
                "content_mismatch",
                ValueError(
                    f"The content of the plugin {entry['id']} at the commit {entry['source']['commit'][:12]} does not "
                    f"match the content_sha256 of the index (index {entry['content_sha256'][:12]}…, content "
                    f"{sha[:12]}…), so it was refused. Tell whoever maintains the marketplace."
                ),
                **who,
            )
        mismatches = manifest_mismatches(entry, manifest)
        if mismatches:
            raise _refused(
                action,
                "manifest_mismatch",
                ValueError(
                    f"The manifest of the plugin {entry['id']} does not match the entry in the index, so it was "
                    "refused. " + "; ".join(mismatches)
                ),
                fields=len(mismatches),
                **who,
            )
        warnings.extend(
            f"Difference from the index (warning only): {item}" for item in manifest_warnings(entry, manifest)
        )
        if extra_check is not None:
            extra_check(manifest, sha)

    return verify


def resolve(ref):
    """`(plugin_id, Pin, entrada)` de `<id>@<marketplace>`, com teto, índice e entrada conferidos."""
    plugin_id, name = parse_plugin_ref(ref)
    if not marketplace.allowed(name):
        raise not_allowed(name, "install")
    pin, index = marketplace.load_index(name)
    entry = find_entry(index, plugin_id, name)
    if entry["yanked"]:
        raise _yanked(plugin_id, name)
    check_compatible(entry, "install", name)
    return plugin_id, pin, entry


def market_block(entry, pin):
    """O bloco `marketplace` da resposta: nome, commit do índice e tier da entrada (declarado,
    com `tier_verified` só no índice oficial)."""
    return {"name": pin.name, "commit": pin.commit, **marketplace.tier_view(entry["tier"], _official(pin, entry))}


def _official(pin, entry):
    return marketplace.official_entry(pin, entry)


def with_warnings(plugin, warnings):
    """`plugin` com `warnings` somados aos avisos que ele já traz."""
    if warnings:
        plugin = {**plugin, "warnings": [*plugin.get("warnings", []), *warnings]}
    return plugin


def install(ref: str, confirm: bool, expect: str | None) -> dict:
    """Prévia (sem `confirm`, mesmo com `expect`) ou instalação de `<id>@<marketplace>`.

    Plugin que pede permissão: o `expect` exigido é o derivado de `_confirmation(entry, None)`
    (o sha do índice sozinho é recusado); sem permissão, o sha do índice."""
    _plugin_id, pin, entry = resolve(ref)
    required, added, increased = _confirmation(entry, None)
    if confirm:
        _check_update_expect(expect, required, entry, increased, installing=True)
    warnings = entry_warnings(entry)
    result = plugin_install.install_from(
        entry_spec(entry, pin, "install"),
        confirm,
        entry["content_sha256"] if confirm else None,
        verify=verifier(entry, warnings, action="install", marketplace_name=pin.name),
        origin_extra=origin_extra(entry, pin),
    )
    result = {**result, "plugin": with_warnings(result["plugin"], warnings), "marketplace": market_block(entry, pin)}
    if not confirm:
        result["expect"] = required
        result["permissions_added"] = added
        result["next"] = _paths.cli_hint("plugins", "--action", "install", "--id", ref, "--yes", "--expect", required)
        result["note"] = INSTALL_PERMISSIONS_NOTE if increased else PREVIEW_NOTE
    return result


def reject_source_with_ref(args_source, pin_flags):
    """`--source`/`--commit`/`--ref`/`--subdir` junto com `--id <id>@<marketplace>` é erro de uso."""
    used = [f"--{name}" for name, value in pin_flags.items() if value is not None]
    if args_source:
        used.insert(0, "--source")
    if used:
        raise UsageError(
            f"{', '.join(used)} cannot be used with --id ID@MARKETPLACE: the origin and the commit come from the "
            "pinned index."
        )


# --- update -----------------------------------------------------------------

PERMISSIONS_NOTE = (
    "The permissions increase in this update (see diff.permissions_added). Show the diff to the person. The "
    "--expect of this preview is a derived value that the index does not carry: it gets in the way of copying the "
    "sha from the index, but it does not guarantee that a person read the preview. If they agree, run the command "
    "in next. " + loader.NOT_SANDBOX
)
UPDATE_ALL_NOTE = (
    "Preview only: nothing was updated. Run the command of each plugin (its preview shows the diff), show that "
    "preview to the person and confirm one at a time with --yes --expect. Applying in a batch is left for a future "
    "version."
)
_PERMISSIONS_DOMAIN = "getbrolls.permissions_increase/1"


def marketplace_of(plugin_id: str) -> str | None:
    """O marketplace gravado na origem de `plugin_id`, ou `None` (instalado por `--source` ou à mão)."""
    origin = (loader.read_state().get("sources") or {}).get(plugin_id) or {}
    return origin.get("marketplace")


def _update_target(plugin_id, origin, action="update"):
    """`(Pin, entrada, spec)` da atualização de `plugin_id` pelo marketplace da origem gravada."""
    name = origin["marketplace"]
    who = {"plugin": plugin_id, "marketplace": name}
    if not marketplace.allowed(name):
        raise not_allowed(name, action)
    if name not in marketplace.read_state()["marketplaces"]:
        raise _refused(
            action,
            "marketplace_removed",
            ValueError(
                f"The plugin {plugin_id} came from the marketplace {name}, which was removed. "
                f"Add the marketplace again with plugins --action marketplace-add, reinstall the plugin from another "
                f"origin, or remove it with plugins --action remove --id {plugin_id}."
            ),
            **who,
        )
    pin, index = marketplace.load_index(name)
    entry = next((item for item in index["plugins"] if item["id"] == plugin_id), None)
    if entry is None:
        odd = marketplace.incompatible_entry(index, plugin_id)
        if odd is not None:
            raise _refused(
                action, "incompatible", ValueError(marketplace.incompatible_message(name, plugin_id, odd)), **who
            )
        current = resolve_rename(index, plugin_id)
        if current is not None:
            raise _refused(
                action,
                "renamed",
                ValueError(
                    f"The plugin {plugin_id} was renamed to {current} in the marketplace {name}, and the update never "
                    f"changes the id. To follow the new id, run plugins --action remove --id {plugin_id} and then "
                    + _paths.cli_hint("plugins", "--action", "install", "--id", f"{current}@{name}")
                    + "."
                ),
                **who,
            )
        raise _refused(
            action,
            "no_longer_listed",
            ValueError(
                f"The marketplace {name} no longer lists the plugin {plugin_id}; the installed one stays as it is."
            ),
            **who,
        )
    if entry["yanked"]:
        raise _refused(
            action,
            "yanked",
            ValueError(
                f"The plugin {plugin_id} was withdrawn (yanked) from the marketplace {name}: there is no update from "
                f"it, and the installed version stays. Consider plugins --action remove --id {plugin_id}."
            ),
            **who,
        )
    check_compatible(entry, action, name)
    return pin, entry, entry_spec(entry, pin, action)


def _same_content(plugin_id, entry):
    """O instalado já tem o conteúdo da entrada? O mesmo `marketplace.has_update` do
    `marketplace-update`: commit novo com o mesmo conteúdo não é update."""
    return not marketplace.has_update(marketplace.installed_content(plugin_id), entry)


def _installed_manifest(plugin_id):
    _row, _folder, manifest = loader.find(plugin_id)
    return manifest


def _permissions_token(sha, added):
    text = f"{_PERMISSIONS_DOMAIN}\n{sha}\n{json.dumps(added, sort_keys=True, ensure_ascii=False)}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _confirmation(entry, current):
    """`(expect exigido, permissions_added, aumentou?)`: com permissão nova (no install, `current`
    é `None` e toda permissão declarada conta), o `expect` é um valor derivado que o índice não
    traz e a prévia mostra (amarra o sha256 do conteúdo às permissões acrescentadas). É
    derivado, não secreto: quem tem o índice consegue calculá-lo."""
    added = loader.permissions_added(current["permissions"] if current else None, entry["permissions"])
    increased = any(added.values())
    sha = entry["content_sha256"]
    return (_permissions_token(sha, added) if increased else sha), added, increased


def _check_update_expect(expect, required, entry, increased, installing=False):
    action = "install" if installing else "update"
    if expect and increased and expect == entry["content_sha256"]:
        what = "This plugin asks for permissions" if installing else "This update adds permissions"
        raise _refused(
            action,
            "expect_derived",
            ValueError(
                f"{what}: the sha256 of the index is not enough to confirm. Run the preview (without --yes), show the "
                "permissions to the person and confirm with the --expect that the preview shows."
            ),
            plugin=entry["id"],
        )
    # A confirmação é anunciada uma vez só, pelo `install`/`update` que confere o sha256 do conteúdo depois.
    plugin_install.check_expect(expect, required, action=action, plugin_id=entry["id"], announce=False)


def update(plugin_id: str, confirm: bool, expect: str | None) -> dict:
    """Prévia (com o diff) ou atualização de um plugin instalado pelo marketplace, pela entrada
    do índice fixado (rode `marketplace-update` antes para ver novidade; nada de rede até materializar)."""
    origin = (loader.read_state().get("sources") or {}).get(plugin_id) or {}
    if not origin.get("marketplace"):
        raise _refused(
            "update",
            "not_from_marketplace",
            ValueError(f"The plugin {plugin_id} was not installed from a marketplace."),
            plugin=plugin_id,
        )
    pin, entry, spec = _update_target(plugin_id, origin)
    current = _installed_manifest(plugin_id)
    block = market_block(entry, pin)
    if _same_content(plugin_id, entry):
        logs.event(
            _log,
            logging.INFO,
            "marketplace_plugin_current",
            plugin=plugin_id,
            marketplace=pin.name,
            version=current["version"] if current else None,
        )
        return {
            "updated": False,
            "up_to_date": True,
            "plugin": {"id": plugin_id, "version": current["version"] if current else None},
            "marketplace": block,
        }
    required, _added, increased = _confirmation(entry, current)
    if confirm:
        _check_update_expect(expect, required, entry, increased)
    warnings = entry_warnings(entry)
    result = plugin_install.update_from(
        plugin_id,
        spec,
        confirm,
        entry["content_sha256"] if confirm else None,
        verify=verifier(entry, warnings, action="update", marketplace_name=pin.name),
        origin_extra=origin_extra(entry, pin),
    )
    result = {**result, "plugin": with_warnings(result["plugin"], warnings), "marketplace": block}
    if not confirm:
        result["expect"] = required
        result["next"] = _paths.cli_hint(
            "plugins", "--action", "update", "--id", plugin_id, "--yes", "--expect", required
        )
        result["note"] = PERMISSIONS_NOTE if increased else PREVIEW_NOTE
    return result


def _plan_row(plugin_id, origin):
    pin, entry, _spec = _update_target(plugin_id, origin, "update_all")
    if _same_content(plugin_id, entry):
        return None
    current = _installed_manifest(plugin_id)
    _required, added, increased = _confirmation(entry, current)
    return {
        "id": plugin_id,
        "marketplace": pin.name,
        "from": current["version"] if current else None,
        "to": entry["version"],
        **marketplace.tier_view(entry["tier"], _official(pin, entry)),
        "permissions_added": added,
        "permissions_increased": increased,
        "auto_update_eligible": entry["tier"] in BATCH_TIERS and _official(pin, entry) and not increased,
        "warnings": entry_warnings(entry),
        "command": _paths.cli_hint("plugins", "--action", "update", "--id", plugin_id),
    }


def update_all(confirm: bool, expect: str | None) -> dict:
    """Prévia das atualizações de todos os plugins instalados por marketplace, sem rede nem mudança.

    Nesta versão só lista: cada linha traz versão de/para, tier, permissões
    acrescentadas e o comando da prévia por id. `auto_update_eligible` é a política
    exibida (tier `official`/`verified` verificado — só no índice oficial — e nenhuma
    permissão nova); a comunidade e o tier só declarado nunca são elegíveis. Confirmar
    em lote (`--yes`/`--expect`) é erro de uso."""
    if confirm or expect:
        raise _refused(
            "update_all",
            "batch_confirm",
            UsageError(
                "plugins --action update --all only shows the preview in this version. Confirm each plugin with "
                "plugins --action update --id ID (preview) and then --yes --expect."
            ),
        )
    sources = loader.read_state().get("sources") or {}
    plugins, up_to_date, skipped, outside = [], [], [], []
    for plugin_id in sorted(sources):
        origin = sources[plugin_id] or {}
        if not origin.get("marketplace"):
            outside.append(plugin_id)
            continue
        try:
            row = _plan_row(plugin_id, origin)
        except ValueError as exc:
            skipped.append({"id": plugin_id, "marketplace": origin["marketplace"], "reason": str(exc)})
            continue
        except OSError as exc:
            # `marketplaces.json` que não dá para ler vira linha `skipped` com o motivo de E/S: a prévia continua.
            reason = marketplace.portable_text(labels.os_message(exc))
            skipped.append({"id": plugin_id, "marketplace": origin["marketplace"], "reason": reason})
            continue
        if row is None:
            up_to_date.append(plugin_id)
        else:
            plugins.append(row)
    logs.event(
        _log,
        logging.INFO,
        "marketplace_update_all",
        plugins=len(plugins),
        up_to_date=len(up_to_date),
        skipped=len(skipped),
        outside=len(outside),
    )
    return {
        "applied": False,
        "plugins": plugins,
        "up_to_date": up_to_date,
        "skipped": skipped,
        "outside_marketplace": outside,
        "note": UPDATE_ALL_NOTE,
    }


# --- origem gravada (list e doctor) ---------------------------------------------

ORIGIN_VIEW_KEYS = ("source", "commit", "ref", "subdir", "marketplace", "tier", "index_commit")


def _unlisted_notice(index, plugin_id, name):
    """O aviso de um plugin instalado que não está em `plugins` do índice: incompatível, renomeado ou sumido."""
    odd = marketplace.incompatible_entry(index, plugin_id)
    if odd is not None:
        return marketplace.incompatible_message(name, plugin_id, odd)
    current = resolve_rename(index, plugin_id)
    if current is not None:
        return f"Renamed to {current} in the marketplace {name}; the update does not change the id."
    return f"The marketplace {name} no longer lists this plugin."


def _marketplace_notice(plugin_id, name):
    """O que o índice fixado diz hoje do plugin instalado: retirado, obsoleto, renomeado, sumido."""
    try:
        if name not in marketplace.read_state()["marketplaces"]:
            return f"The marketplace {name} was removed; the plugin stays installed, with no updates from it."
        _pin, index = marketplace.load_index(name)
    except ValueError as exc:
        return marketplace.portable_text(exc)
    except OSError as exc:
        # `marketplaces.json` que não dá para ler (pasta, FIFO, sem permissão) vira aviso de E/S, sem mandar
        # apagar: o plugin continua listado no `list` e no `doctor`.
        return marketplace.portable_text(labels.os_message(exc))
    entry = next((item for item in index["plugins"] if item["id"] == plugin_id), None)
    if entry is None:
        return _unlisted_notice(index, plugin_id, name)
    if entry["yanked"]:
        return f"Withdrawn (yanked) from the marketplace {name}; consider plugins --action remove --id {plugin_id}."
    warnings = entry_warnings(entry)
    return warnings[0] if warnings else None


def plugin_origins() -> dict:
    """`{id: origem}` dos plugins instalados por `install`: as chaves de `ORIGIN_VIEW_KEYS`
    (`None` quando não há) e `marketplace_notice` (o aviso do índice fixado, sem rede).
    Lê só `plugins.json` e o cache dos índices; nunca roda código de plugin."""
    sources = loader.read_state().get("sources") or {}
    views = {}
    for plugin_id, origin in sources.items():
        view = {key: origin.get(key) for key in ORIGIN_VIEW_KEYS}
        name = view["marketplace"]
        view.update(marketplace.tier_view(view["tier"], marketplace.official_marketplace(name)))
        view["marketplace_notice"] = _marketplace_notice(plugin_id, name) if name else None
        views[plugin_id] = view
    return views
