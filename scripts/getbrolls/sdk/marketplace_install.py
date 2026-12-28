"""`plugins --action install --id <id>@<marketplace>`: install through the entry of the pinned index.

The cached index (`marketplace.load_index`, sha256 checked) says where the
plugin comes from (`source`: repository, commit, subfolder) and what it has to be
(`content_sha256` and the fields of the manifest). Nothing here loosens the two-step
flow of `install`:

- without `--yes` the answer is always the preview, even with `--expect`; the index only
  fills in the `expect` and the `next` command, which the person (or the agent, after
  showing them the preview) runs in a separate call;
- a sha256 of the materialized content different from the `content_sha256` of the entry is a
  hard refusal (with no new preview), and so is a manifest that differs from the entry
  in `id`, `version`, `sdk_api`, `requires_getbrolls`, `permissions`,
  `contributes`, `requires`, `platforms` or `license`; a difference only in the
  `description` becomes a warning;
- a withdrawn entry (`yanked`) is refused; `deprecated` becomes a warning; an old id
  of `renames` is refused with the command of the current id (it never switches by itself);
- `sdk_api`, `requires_getbrolls` and `platforms` of the entry are checked before
  anything is fetched; the marketplace ceiling of the profile applies before everything.

The `tier` of the entry is what the index DECLARES: only the official index (name and
pinned origin, `marketplace.is_official`) comes out with `tier_verified: true`; in the others the output
says "declared by the marketplace, not verified". It never loosens any rule.

A plugin that asks for any permission is only confirmed with a derived value (the sha256
of the content tied to the permissions), which the index does not carry and only the preview shows: the
same as an update that adds a permission. Known limit: that value is derived,
not secret; an agent can compute it. It gets in the way of copying the sha from the index,
but it does not guarantee that a person read it: the preview in a separate call and the skill say
to show it to the person before confirming. A plugin without permissions confirms with the sha of the index.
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
    """Log the refusal (`marketplace_plugin_refused`: action, reason and `error_code`) and return `exc`."""
    return logs.refusal(_log, "marketplace_plugin_refused", exc, action=action, reason=reason, **fields)


def _search_hint(plugin_id):
    return _paths.cli_hint("plugins", "--action", "search", "--query", plugin_id)


def find_entry(index, plugin_id, name):
    """The entry of `plugin_id` in the index; a renamed or missing id becomes `ValueError` with the hint."""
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
    """Warnings that the entry itself carries (today, `deprecated`)."""
    deprecated = entry.get("deprecated")
    if not deprecated:
        return []
    replacement = f" Suggested replacement: {deprecated['replacement']}." if deprecated.get("replacement") else ""
    return [f"The plugin {entry['id']} is deprecated in the index: {deprecated['reason']}.{replacement}"]


def check_compatible(entry, action="install", marketplace_name=None):
    """`sdk_api`, `requires_getbrolls` and `platforms` of the entry, checked before anything is fetched."""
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
    """The git origin of the entry; `"."` is the repository of the marketplace itself."""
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
    """What the origin recorded in `plugins.json` gets when the plugin is installed through the marketplace."""
    return {"marketplace": pin.name, "tier": entry["tier"], "index_commit": pin.commit}


def verifier(entry, warnings, extra_check=None, *, action="install", marketplace_name=None):
    """`verify(manifest, sha256)` for `install_from`/`update_from`: the materialized content
    has to be the one of the entry. The warnings (`description`) go into `warnings`."""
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
    """`(plugin_id, Pin, entry)` of `<id>@<marketplace>`, with the ceiling, the index and the entry checked."""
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
    """The `marketplace` block of the answer: name, commit of the index and tier of the entry (declared,
    with `tier_verified` only in the official index)."""
    return {"name": pin.name, "commit": pin.commit, **marketplace.tier_view(entry["tier"], _official(pin, entry))}


def _official(pin, entry):
    return marketplace.official_entry(pin, entry)


def with_warnings(plugin, warnings):
    """`plugin` with `warnings` added to the warnings that it already has."""
    if warnings:
        plugin = {**plugin, "warnings": [*plugin.get("warnings", []), *warnings]}
    return plugin


def install(ref: str, confirm: bool, expect: str | None) -> dict:
    """Preview (without `confirm`, even with `expect`) or installation of `<id>@<marketplace>`.

    A plugin that asks for permission: the required `expect` is the derived one of `_confirmation(entry, None)`
    (the sha of the index alone is refused); without permission, the sha of the index."""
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
    """`--source`/`--commit`/`--ref`/`--subdir` together with `--id <id>@<marketplace>` is a usage error."""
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
    """The marketplace recorded in the origin of `plugin_id`, or `None` (installed with `--source` or by hand)."""
    origin = (loader.read_state().get("sources") or {}).get(plugin_id) or {}
    return origin.get("marketplace")


def _update_target(plugin_id, origin, action="update"):
    """`(Pin, entry, spec)` of the update of `plugin_id` through the marketplace of the recorded origin."""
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
                    "changes the id. To follow the new id, run "
                    + _paths.cli_hint("plugins", "--action", "remove", "--id", plugin_id)
                    + " and then "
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
    """Does the installed plugin already have the content of the entry? The same `marketplace.has_update` as in
    `marketplace-update`: a new commit with the same content is not an update."""
    return not marketplace.has_update(marketplace.installed_content(plugin_id), entry)


def _installed_manifest(plugin_id):
    _row, _folder, manifest = loader.find(plugin_id)
    return manifest


def _permissions_token(sha, added):
    text = f"{_PERMISSIONS_DOMAIN}\n{sha}\n{json.dumps(added, sort_keys=True, ensure_ascii=False)}"
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def _confirmation(entry, current):
    """`(required expect, permissions_added, increased?)`: with a new permission (on install, `current`
    is `None` and every declared permission counts), the `expect` is a derived value that the index does not
    carry and the preview shows (it ties the sha256 of the content to the added permissions). It is
    derived, not secret: whoever has the index can compute it."""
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
    # The confirmation is announced only once, by the `install`/`update` that checks the sha256 of the content later.
    plugin_install.check_expect(expect, required, action=action, plugin_id=entry["id"], announce=False)


def update(plugin_id: str, confirm: bool, expect: str | None) -> dict:
    """Preview (with the diff) or update of a plugin installed through the marketplace, by the entry
    of the pinned index (run `marketplace-update` first to see what is new; no network until it materializes)."""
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
    """Preview of the updates of every plugin installed through a marketplace, with no network and no change.

    In this version it only lists: each row has the from/to version, the tier, the added
    permissions and the command of the preview per id. `auto_update_eligible` is the policy
    shown (a verified `official`/`verified` tier, only in the official index, and no new
    permission); the community tier and a tier that is only declared are never eligible. Confirming
    in a batch (`--yes`/`--expect`) is a usage error."""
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
            # An unreadable `marketplaces.json` becomes a `skipped` row with the I/O reason: the preview goes on.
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


# --- recorded origin (list and doctor) ---------------------------------------------

ORIGIN_VIEW_KEYS = ("source", "commit", "ref", "subdir", "marketplace", "tier", "index_commit")


def _unlisted_notice(index, plugin_id, name):
    """The warning for an installed plugin that is not in `plugins` of the index: incompatible, renamed or gone."""
    odd = marketplace.incompatible_entry(index, plugin_id)
    if odd is not None:
        return marketplace.incompatible_message(name, plugin_id, odd)
    current = resolve_rename(index, plugin_id)
    if current is not None:
        return f"Renamed to {current} in the marketplace {name}; the update does not change the id."
    return f"The marketplace {name} no longer lists this plugin."


def _marketplace_notice(plugin_id, name):
    """What the pinned index says today about the installed plugin: withdrawn, deprecated, renamed, gone."""
    try:
        if name not in marketplace.read_state()["marketplaces"]:
            return f"The marketplace {name} was removed; the plugin stays installed, with no updates from it."
        _pin, index = marketplace.load_index(name)
    except ValueError as exc:
        return marketplace.portable_text(exc)
    except OSError as exc:
        # A `marketplaces.json` that cannot be read (folder, FIFO, no permission) becomes an I/O warning, without
        # saying to delete it: the plugin is still listed in `list` and in `doctor`.
        return marketplace.portable_text(labels.os_message(exc))
    entry = next((item for item in index["plugins"] if item["id"] == plugin_id), None)
    if entry is None:
        return _unlisted_notice(index, plugin_id, name)
    if entry["yanked"]:
        return f"Withdrawn (yanked) from the marketplace {name}; consider plugins --action remove --id {plugin_id}."
    warnings = entry_warnings(entry)
    return warnings[0] if warnings else None


def plugin_origins() -> dict:
    """`{id: origin}` of the plugins installed by `install`: the keys of `ORIGIN_VIEW_KEYS`
    (`None` when there is none) and `marketplace_notice` (the warning of the pinned index, with no network).
    Reads only `plugins.json` and the cache of the indexes; never runs plugin code."""
    sources = loader.read_state().get("sources") or {}
    views = {}
    for plugin_id, origin in sources.items():
        view = {key: origin.get(key) for key in ORIGIN_VIEW_KEYS}
        name = view["marketplace"]
        view.update(marketplace.tier_view(view["tier"], marketplace.official_marketplace(name)))
        view["marketplace_notice"] = _marketplace_notice(plugin_id, name) if name else None
        views[plugin_id] = view
    return views
