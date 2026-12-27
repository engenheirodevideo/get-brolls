"""Discovery and loading of the plugins in $GB_HOME/plugins, always opt-in.

A plugin runs Python code with the permissions of whoever uses the skill: it is not a sandbox.
That is why it only loads what was enabled by id, and `enable` writes the hash of the
folder: if the content changed, the plugin is suspended until a new `enable`, the same way
an approval is dropped when the shot changes.
"""

import logging
import os
import sys
import types

from .. import _paths, effects, labels, logs
from .._paths import gb_home as home_dir
from . import guard, plugin_digest, plugin_state, registry_state
from .api import PluginApi
from .contracts import official_claim
from .guard import without_prefix
from .manifest import ManifestError, compatibility_problem, read_manifest

# The names of the hash and the pin moved to `plugin_digest`; they can still be read here (same objects).
from .plugin_digest import (  # noqa: F401  # pylint: disable=unused-import
    BYTECODE_DIRNAME,
    DIGEST_FORMAT,
    MAP_OMITTED_NOTE,
    OFFICIAL_DIRS,
    PREVIEW_FILES_MAX,
    ROOTS_FIELD,
    VCS_DIRNAMES,
    DigestLimitError,
    PinContent,
    _is_link,
    _pinned_files,
    check_expect,
    content_problem,
    content_reason,
    current_format,
    file_digests,
    files_diff,
    folder_digest,
    installer_bytecode,
    is_bytecode_name,
    nested_vcs,
    official_digest,
    permissions_added,
    permissions_diff,
    pin_digests,
    pin_entry,
    pinned_roots,
    shipped_bytecode,
)

# `plugins.json` lives in `plugin_state`; it can still be read here (same objects).
from .plugin_state import (  # noqa: F401  # pylint: disable=unused-import
    STATE_MAX_BYTES,
    read_state,
    state_path,
    write_state,
)

_log = logs.get("sdk")

NOT_SANDBOX = "The plugin runs Python code with the person's permissions: it is not a sandbox."
# Preview of `enable` for a plugin that was never pinned: `--yes` is enough (the content has no
# previous pin to compare with).
SANDBOX_NOTE = (
    "Show the manifest and the permissions to the person. If they agree, run it again with --yes. " + NOT_SANDBOX
)
# Preview of `install`/`update`, and of `enable` for a plugin whose content changed since the
# pin: `--yes` alone is refused; the sha256 of this preview has to come back in `--expect`.
EXPECT_NOTE = (
    "Show the manifest, the permissions and what changed to the person. If they agree, run it again with "
    "--yes --expect SHA256 (the sha256 of this preview). " + NOT_SANDBOX
)
# Success answers: nothing to run again.
DONE_NOTE = "Done. " + NOT_SANDBOX
GB_PLUGINS_REASON = (
    "turned off by GB_PLUGINS (the variable chooses the plugins of this session, without changing plugins.json)"
)
# The same filter, when it was set by the `plugins` ceiling of a trusted getbrolls.toml.
PROFILE_PLUGINS_REASON = (
    "turned off by the workspace profile (getbrolls.toml `plugins`), which chooses the plugins of this session "
    "without changing plugins.json"
)
SELECTION_REASONS = (GB_PLUGINS_REASON, PROFILE_PLUGINS_REASON)
# `GB_PLUGINS` only FILTERS: it chooses, among the enabled plugins with a valid pin,
# the ones of this session. It never loads a plugin with no pin, never enabled or tampered with.
GB_PLUGINS_UNPINNED_REASON = (
    "GB_PLUGINS only chooses among plugins that are already enabled; enable it with plugins --action enable --id {id}."
)


def plugins_root():
    """Folder of the installed plugins: `$GB_HOME/plugins`."""
    return home_dir() / "plugins"


def _write_state(data):
    plugin_state.write_state(data)


# Pin from before 2.6.0 (no `digest`): the old sha256 does not bind the content, so it is not even checked.
OLD_FORMAT_REASON = (
    "The pin of this plugin uses the old format of the folder hash (from before 2.6.0), which does not bind the "
    "content. Review it and enable it again with plugins --action enable --id {id} (the file diff in the preview may "
    "be empty: what changed was the format of the pin)."
)
OLD_FORMAT_NOTE = (
    "The previous pin uses the old format of the folder hash (from before 2.6.0): the sha256 changed even if no "
    "file changed, and that is why the file diff may be empty. Check the plugin folder before you confirm."
)


def env_selection():
    """Ids chosen by `GB_PLUGINS` (`off` = none), or `None` without the variable."""
    raw = os.environ.get("GB_PLUGINS")
    if raw is None:
        return None
    if raw.strip().lower() == "off":
        return set()
    return {part.strip() for part in raw.split(",") if part.strip()}


def _status(manifest, folder, selection, state):
    problem = compatibility_problem(manifest)
    if problem:
        return "incompatible", problem
    pinned = state.get(manifest["id"])
    if not pinned:
        chosen = selection is not None and manifest["id"] in selection
        return "disabled", GB_PLUGINS_UNPINNED_REASON.format(id=manifest["id"]) if chosen else None
    if not current_format(pinned):
        return "suspended", OLD_FORMAT_REASON.format(id=manifest["id"])
    if pinned.get("sha256") != folder_digest(folder):
        return "suspended", "The plugin's content changed after it was enabled. Review it and enable it again."
    if selection is not None and manifest["id"] not in selection:
        return "disabled", selection_reason()
    return "enabled", None


def selection_source():
    """Who chooses the session's plugins: `profile` (ceiling of getbrolls.toml), `GB_PLUGINS` or `plugins.json`."""
    if env_selection() is None:
        return "plugins.json"
    return "profile" if _paths.from_profile("GB_PLUGINS") else "GB_PLUGINS"


def selection_reason():
    """Reason of `disabled` for a plugin left out of the session's selection, with the right origin."""
    return PROFILE_PLUGINS_REASON if selection_source() == "profile" else GB_PLUGINS_REASON


def selection_blocks(plugin_id):
    """Warning when the session's selection (profile or GB_PLUGINS) will leave `plugin_id` off; otherwise None."""
    selection = env_selection()
    if selection is None or plugin_id in selection:
        return None
    if selection_source() == "profile":
        return (
            f"The plugin {plugin_id} was installed and enabled, but the workspace profile (getbrolls.toml `plugins`) "
            "does not include it: it stays off in this session until you add it there (and trust the profile again "
            "with profile --action trust)."
        )
    return (
        f"The plugin {plugin_id} was installed and enabled, but GB_PLUGINS does not include it: it stays off in "
        "this session until you add it to the variable (or remove the variable from the environment)."
    )


def _invalid_row(ident, reason):
    return {"id": ident, "folder": ident, "version": None, "status": "invalid", "reason": reason, "contributes": {}}


# A folder in `$GB_HOME/plugins/` with the id of an official plugin (local leftover, a copy made by hand):
# it never loads and never takes the place of the official one, and the row says how to remove it.
IMPOSTOR_REASON = (
    "The folder plugins/{name} uses an id reserved for official getbrolls plugins ({official}): it never loads and "
    "does not take the place of the official one. Remove it with plugins --action remove --id {name}."
)


def _user_manifest(folder):
    """`(manifest, None)` or `(None, reason of invalid)` of a folder of `$GB_HOME/plugins`."""
    official = official_claim(folder.name)
    if official is not None:
        return None, IMPOSTOR_REASON.format(name=folder.name, official=official)
    try:
        return read_manifest(folder), None
    except ManifestError as exc:
        return None, str(exc)
    except OSError as exc:
        return None, f"Could not read the plugin {folder.name}: {type(exc).__name__}."


def _user_entry(folder, selection, state):
    """`(row, folder, manifest or None)` of a folder of `$GB_HOME/plugins`, without running code."""
    manifest, invalid = _user_manifest(folder)
    if manifest is None:
        return _invalid_row(folder.name, invalid), folder, None
    try:
        nested = nested_vcs(folder)
        problem = None if nested is not None else content_problem(folder)
    except OSError as exc:
        nested, problem = f"({type(exc).__name__})", None
    if nested is not None:
        reason = (
            f"The plugin has a nested version control folder ({nested}), which is outside the pin hash. "
            "Remove it from the plugin folder and enable the plugin again."
        )
        return _invalid_row(manifest["id"], reason), folder, None
    if problem is not None:
        return _invalid_row(manifest["id"], content_reason(problem, "enable it again")), folder, None
    try:
        status, reason = _status(manifest, folder, selection, state)
    except DigestLimitError as exc:
        status, reason = "suspended", str(exc)
    except OSError as exc:
        reason = f"Could not check the content of the plugin {manifest['id']}: {type(exc).__name__}."
        return _invalid_row(manifest["id"], reason), folder, None
    row = {
        "id": manifest["id"],
        "folder": folder.name,
        "version": manifest["version"],
        "status": status,
        "reason": reason,
        "contributes": {k: v for k, v in manifest["contributes"].items() if v},
    }
    return row, folder, manifest


def entries():
    """`(inventory row, folder, manifest or None)` of each folder in `plugins/`,
    with status and reason, without running plugin code. The official plugins are in `official`."""
    root = plugins_root()
    if not _paths.strict_is_dir(root):
        return []
    selection = env_selection()
    state = read_state()["enabled"]
    return [
        _user_entry(folder, selection, state)
        for folder in sorted(p for p in root.iterdir() if _paths.strict_is_dir(p) and not p.name.startswith((".", "_")))
    ]


def inventory():
    """The inventory rows of `entries()`."""
    return [row for row, _, _ in entries()]


def declared(kind):
    """Names in `contributes.<kind>` of the enabled plugins."""
    return [
        name
        for row, _, manifest in entries()
        if manifest and row["status"] == "enabled"
        for name in manifest["contributes"][kind]
    ]


def _import(folder, manifest):
    """Compile and run the plugin's source on the spot, never through `importlib`/`exec_module`.

    The normal `import` loader reads (and may write) a `.pyc` in `__pycache__`
    next to the source; a `.pyc` planted there would run with no reason for the
    `sha256` of the pin to change (bytecode is not the source). Compiling `source_bytes`
    directly and running it with `exec()` never reads or writes bytecode: only the source,
    already covered by `folder_digest`, decides what runs.
    """
    entry_path = folder / manifest["entry"]
    source = entry_path.read_bytes()
    name = f"getbrolls_plugins.{manifest['id']}"
    module = types.ModuleType(name)
    module.__file__ = str(entry_path)
    sys.modules[name] = module
    try:
        code = compile(source, str(entry_path), "exec", dont_inherit=True)
        # Running the plugin is the purpose of the loader; it only gets here with status "enabled"
        # (explicit opt-in) and the hash checked on the spot. One `plugin.load` line with the id.
        with effects.load_plugin(manifest["id"]):
            exec(code, module.__dict__)  # noqa: S102  # pylint: disable=exec-used  # running the plugin is the purpose of the loader
    except BaseException:
        sys.modules.pop(name, None)
        raise
    return module


def register_plugin(folder, manifest, registry, pinned=None, *, official=False):
    """Run the plugin's source and its `register(api)` against `registry`, and check what it registered.

    `pinned` is the plugin's entry in `plugins.json` (the normal load passes it; `check` does not): it gives
    the path that each root of `permissions.paths` resolved to at enable. `official`: the
    official bridge, with a data folder of its own (`plugin-data/_official/<id>`)."""
    module = _import(folder, manifest)
    try:
        register = module.register
    except AttributeError:
        register = None
    if not callable(register):
        raise ManifestError(f"Plugin {manifest['id']}: {manifest['entry']} does not define register(api).")
    api = PluginApi(manifest, registry, pin=pinned, official=official)
    register(api)
    api.finish()


def _pin_mismatch_reason(row, folder, pinned):
    """Check the hash of the folder again now, right before the `exec` (it does not reuse the
    hash that `entries()` computed earlier), to close the window between listing
    and loading (TOCTOU): content replaced in the meantime becomes suspended, it does not run."""
    try:
        current = folder_digest(folder)
    except DigestLimitError as exc:
        return str(exc)
    except OSError as exc:
        return f"Could not check the plugin's content again before loading it: {type(exc).__name__}."
    entry = pinned.get(row["id"]) or {}
    if not current_format(entry) or entry.get("sha256") != current:
        return "The plugin's content changed after it was enabled. Review it and enable it again."
    return None


def _load_one(row, folder, manifest, pinned, registry):
    if manifest is None or row["status"] != "enabled":
        logs.event(_log, logging.DEBUG, "plugin_skipped", plugin=row["id"], status=row["status"])
        return row

    def load():
        reason = _pin_mismatch_reason(row, folder, pinned)
        if reason is not None:
            return reason
        register_plugin(folder, manifest, registry, pinned.get(row["id"]) or {})
        return None

    # Plugin code is third-party: any failure (including a SystemExit from a sys.exit()
    # in the import, a custom BaseException, a hostile `__str__`) turns off only that
    # plugin, never the process. The reason keeps only the type, or the text of a refusal
    # from the core/`PluginError`, already sanitized; never the plugin's `str(exc)`.
    outcome = guard.attempt(manifest["id"], load)
    failure = outcome.failure
    if failure is not None:
        registry.remove_owner(manifest["id"])
        logs.event(_log, logging.WARNING, "plugin_failed", plugin=row["id"], error=failure.type_name)
        reason = failure.text or f"The plugin failed to load, in the import or in register() ({failure.type_name})."
        return {**row, "status": "failed", "reason": reason}
    if outcome.value is not None:
        logs.event(_log, logging.DEBUG, "plugin_skipped", plugin=row["id"], status="suspended")
        return {**row, "status": "suspended", "reason": outcome.value}

    owned = registry.owned_by(manifest["id"])
    logs.event(
        _log,
        logging.INFO,
        "plugin_loaded",
        plugin=row["id"],
        version=row["version"],
        providers=",".join(manifest["contributes"]["providers"]) or "-",
        presets=",".join(manifest["contributes"]["presets"]) or "-",
        routes=len(owned["route"]),
        commands=len(owned["command"]),
        exporters=len(owned["exporter"]),
        resolvers=len(owned["resolver"]),
    )
    return row


def disable_bytecode():
    """A plugin that imports a sibling module (`sys.path` + `import`) would make the normal
    `import` write `__pycache__` in its folder, which changes the hash and suspends the
    plugin itself after the first use. Turned off for the whole process before
    any plugin code runs (late imports, inside `search`, too)."""
    sys.dont_write_bytecode = True


def load_enabled(registry):
    """Build the registry of enabled plugins; never let a corrupted `plugins.json`
    or an unreadable folder bring down the built-ins: the worst case is
    loading no plugin, recorded as `plugin_failed` with `plugin="-"`.

    `disable_bytecode()` only runs when there really is an `enabled` row to
    load (right before the first `_load_one` that will import), not at the top
    of this function unconditionally: in an installation with no plugin at all,
    `providers`/`search`/`doctor` (which build the registry anyway) had
    no reason to turn off the `.pyc` cache of the core's own modules,
    imported lazily afterwards."""
    try:
        rows = entries()
    except (ValueError, OSError) as exc:
        logs.event(_log, logging.WARNING, "plugin_failed", plugin="-", error=type(exc).__name__)
        return

    try:
        pinned = read_state()["enabled"]
    except (ValueError, OSError) as exc:
        logs.event(_log, logging.WARNING, "plugin_failed", plugin="-", error=type(exc).__name__)
        return

    for row, folder, manifest in rows:
        if row["status"] == "enabled":
            disable_bytecode()
        stored_row = _load_one(row, folder, manifest, pinned, registry)
        registry.plugins[stored_row["id"]] = stored_row


def find(plugin_id):
    """The `entries()` entry of the plugin `plugin_id`; a missing one becomes `ValueError`."""
    for entry in entries():
        if entry[0]["id"] == plugin_id:
            return entry
    raise ValueError(f"Plugin {plugin_id} not found in {labels.shown(plugins_root())}. Check the folder name.")


def declared_by(name, kind="providers"):
    """Status row of the installed plugin that declares `name` in
    `contributes.<kind>` (providers or presets), or `None` if none declares it.

    It prefers `registry.built_registry().plugins`, when whoever called this already
    built the registry: that reflects the real load (a plugin
    whose pin matches but whose `register()` raised appears as "failed", not
    "enabled"). It only looks at that registry if it already exists; it never builds one from
    scratch here, which would run plugin code as a side effect of a
    simple question, "who declares this name?". With no registry built (or without
    the row in it), it falls back to the inventory from before the load (`entries()`, only
    manifest/pin); a corrupted `plugins.json` in that fallback becomes "I cannot
    say the reason" (`None`), not a crash of the caller."""
    registry = registry_state.current()
    if registry is not None:
        for row in registry.plugins.values():
            if name in (row.get("contributes") or {}).get(kind, []):
                return row
    try:
        rows = entries()
    except (ValueError, OSError):
        return None
    return next((row for row, _, manifest in rows if manifest and name in manifest["contributes"][kind]), None)


def status_phrase(row):
    """`which is <status>[: <reason>]` for sentences like "Source X belongs to the plugin Y, …".

    No final period (the caller ends the sentence) and no repeat of the `Plugin <id>:` that the
    reason sometimes already brings: a `reason` ends in "." and pasting it before ". Run…"
    or "; it was removed…" gave "..", ".;" and "Plugin X: Plugin X:"."""
    reason = (row.get("reason") or "").strip()
    reason = without_prefix(row["id"], reason).rstrip(" .")
    return f"which is {row['status']}" + (f": {reason}" if reason else "")


def status_hint(row, default):
    """What to do with an unavailable plugin: outside `GB_PLUGINS`, the way out is the
    variable (`enable` does not solve it); when the ceiling came from the `plugins` of getbrolls.toml,
    the way out is the profile; in the other cases, `default`."""
    if row.get("status") == "disabled" and row.get("reason") in SELECTION_REASONS:
        if row.get("reason") == PROFILE_PLUGINS_REASON or _paths.from_profile("GB_PLUGINS"):
            return (
                f"The getbrolls.toml profile of this workspace does not include {row['id']} in `plugins`. Add it there "
                "(and trust the profile again with profile --action trust) to use it in this session; enabling it "
                "again does not change this selection."
            )
        return (
            f"Include {row['id']} in GB_PLUGINS (or remove GB_PLUGINS from the environment) to use it in this "
            "session; enabling it again does not change this selection."
        )
    return default


def permission_warnings(manifest):
    """Warnings (not refusals) for the enable/install preview and for `plugins check`:
    `permissions.env` with a variable of the core, of a system tool, from the namespace
    of another installed plugin or outside the namespace of the plugin itself (`.env` does not
    hand it over); another installed plugin that asks for a variable from the namespace of this one;
    and `permissions.paths` that, on this system, is too broad and is ignored."""
    from .. import config
    from .api import ignored_paths

    plugin_id = manifest["id"]
    installed = config.installed_env()
    others = [other for other in installed if other != plugin_id]
    own = plugin_id.upper() + "_"
    warnings = []
    for key in manifest["permissions"]["env"]:
        owner = config.env_namespace_owner(key, [*others, plugin_id])
        if config.core_env_key(key):
            warnings.append(
                f"permissions.env asks for {key}, a variable of the getbrolls core: the plugin would read the core "
                "configuration. Check that this makes sense before you confirm."
            )
        elif config.toolchain_env_key(key):
            warnings.append(
                f"permissions.env asks for {key}, a variable that system tools read (loader, git, ssh, proxy, "
                "certificates, shell): .env never hands it to a plugin. Check it before you confirm."
            )
        elif owner is not None and owner != plugin_id:
            warnings.append(
                f"permissions.env asks for {key}, from the namespace of the plugin {owner} ({owner.upper()}_...): "
                "the plugin would read a variable of another plugin. Check it before you confirm."
            )
        elif not key.startswith(own):
            warnings.append(
                f"permissions.env asks for {key}, outside the namespace {own}...: .env does not hand this variable to "
                "the plugin, only the process environment does."
            )
    # The other side: a plugin already installed that asks for a variable from this namespace
    # (for example, `banco` asking for `BANCO_HTTP_TOKEN` when `banco_http` arrives).
    warnings.extend(
        f"The installed plugin {other} asks for {key}, from the namespace of this plugin ({own}...): "
        f"it would read a variable that belongs to {plugin_id}. Check {other} before you confirm."
        for other in sorted(others)
        for key in installed[other]
        if config.env_namespace_owner(key, [*others, plugin_id]) == plugin_id
    )
    warnings.extend(
        f"permissions.paths {raw} is, on this system, the root of a disk, a mount point, the home folder or a "
        "folder above it: api.local_file ignores it. Use a specific folder."
        for raw in ignored_paths(manifest)
    )
    return warnings


def manifest_summary(manifest):
    """Id, name, version, non-empty contributions and permissions: the start of every preview."""
    return {
        "id": manifest["id"],
        "name": manifest["name"],
        "version": manifest["version"],
        "contributes": {k: v for k, v in manifest["contributes"].items() if v},
        "permissions": manifest["permissions"],
    }


def plugin_preview(manifest, folder, sha=None):
    """What the `enable`/`check` preview shows: manifest, permissions, sha256 and warnings."""
    preview = {**manifest_summary(manifest), "sha256": sha if sha is not None else folder_digest(folder)}
    warnings = permission_warnings(manifest)
    if warnings:
        preview["warnings"] = warnings
    return preview


def _pin_diff(pinned, manifest, files):
    """The `diff` of the `enable` preview for content that changed since the pin `pinned`: version,
    permissions and files, with a note when the pin uses the old hash format or did not store something."""
    before = _pinned_files(pinned)
    too_many = pinned.get("files_omitted") is True or len(files) > plugin_digest.PIN_MAP_MAX_FILES
    previous = pinned.get("permissions")
    diff = {
        "version": {"from": pinned.get("version"), "to": manifest["version"]},
        "permissions": permissions_diff(previous if isinstance(previous, dict) else None, manifest["permissions"]),
        "files": files_diff(before, files) if before is not None and not too_many else None,
    }
    notes = [OLD_FORMAT_NOTE] if not current_format(pinned) else []
    if too_many:
        notes.append(MAP_OMITTED_NOTE.format(limit=plugin_digest.PIN_MAP_MAX_FILES))
    elif before is None:
        notes.append(
            "The previous pin did not store the list of files (old version). Check the plugin folder "
            "before you confirm."
        )
    elif not isinstance(previous, dict):
        notes.append(
            "The previous pin did not store the permissions (old version). Check permissions in this preview "
            "before you confirm."
        )
    if notes:
        diff["note"] = " ".join(notes)
    return diff


def _enable_preview(manifest, folder, content):
    """Preview of `enable`: the one of `plugin_preview`, the files that the pin covers and, when the
    plugin declares `permissions.paths`, the resolved roots that the pin will write, exactly as they are."""
    preview = plugin_preview(manifest, folder, content.sha)
    names = sorted(content.files)
    preview["files"] = {
        "count": len(names),
        "names": names[:PREVIEW_FILES_MAX],
        "truncated": len(names) > PREVIEW_FILES_MAX,
    }
    if manifest["permissions"]["paths"]:
        preview[ROOTS_FIELD] = content.roots
    return preview


def enable(plugin_id, confirm, expect=None):
    """Preview (without `confirm`) or pin of the current content as enabled.

    A plugin never pinned (or pinned with the same content): `--yes` is enough, as
    always. A plugin with a pin whose content changed (the `suspended` of "changed after it
    was enabled"): the preview brings the `diff` of the files against the map stored in the pin, and
    confirming requires `--expect SHA256` from this preview: the same as install/update,
    without blindly pinning again whatever is on disk."""
    row, folder, manifest = find(plugin_id)
    if manifest is None:
        raise ValueError(row["reason"])
    problem = compatibility_problem(manifest)
    if problem:
        raise ValueError(f"Plugin {plugin_id}: {problem}")
    sha, files = pin_digests(folder)
    roots = pinned_roots(manifest)
    preview = _enable_preview(manifest, folder, PinContent(sha, files, roots))
    state = read_state()
    # The current pin or, after a `disable`, the last pin stored: turning it off and changing
    # the folder must not become a shortcut to pin again blindly with only `--yes`.
    pinned = state["enabled"].get(plugin_id) or state.get("last_pins", {}).get(plugin_id)
    changed = pinned is not None and (not current_format(pinned) or pinned.get("sha256") != sha)
    extra = {"diff": _pin_diff(pinned, manifest, files)} if pinned is not None and changed else {}
    if not confirm:
        return {"enabled": False, "plugin": preview, **extra, "note": EXPECT_NOTE if changed else SANDBOX_NOTE}
    if changed or expect:
        check_expect(expect, sha)
    state["enabled"][plugin_id] = pin_entry(manifest, sha, files, roots)
    state.get("last_pins", {}).pop(plugin_id, None)
    _write_state(state)
    registry_state.forget()
    logs.event(_log, logging.INFO, "plugin_enabled", plugin=plugin_id, version=manifest["version"])
    return {"enabled": True, "plugin": preview, **extra, "note": DONE_NOTE}


def pin(manifest, folder, origin=None, enabled=True, content=None):
    """Write the hash pin of `folder` as the plugin `manifest["id"]` and, when it comes from
    `install`/`update`, the origin (`{"source", "commit"}`) in `plugins.json`.

    `enabled=False` (used by the `update` of a plugin that was already disabled)
    only updates `sources`, without creating/changing the entry in `enabled`: updating the
    content does not turn back on a plugin that the person turned off on purpose. Its
    `last_pins`, if there is one, becomes this content: the person already approved it
    in the update (`--expect`), so turning it on again later takes only `--yes`.

    `content` (a `PinContent` already computed) comes from `install`/`update`: the pin writes
    exactly the content (and the resolved roots) that the person confirmed in staging,
    not a new hash of the folder after the swap; if someone changes it in between, the plugin
    is suspended."""
    plugin_id = manifest["id"]
    if content is None:
        content = PinContent(*pin_digests(folder), pinned_roots(manifest))
    state = read_state()
    entry = pin_entry(manifest, content.sha, content.files, content.roots)
    last_pins = state.get("last_pins", {})
    if enabled:
        state["enabled"][plugin_id] = entry
        last_pins.pop(plugin_id, None)
    elif plugin_id in last_pins:
        last_pins[plugin_id] = entry
    if origin is not None:
        state.setdefault("sources", {})[plugin_id] = origin
    _write_state(state)
    registry_state.forget()
    return content.sha


def disable(plugin_id):
    """Remove the plugin's pin, keeping it in `last_pins`, and discard the built registry."""
    state = read_state()
    last = state["enabled"].pop(plugin_id, None)
    was = last is not None
    if was:
        # Keep the last pin: an `enable` after the folder changes shows the diff and
        # requires `--expect`; the same content turns on again with only `--yes`.
        state.setdefault("last_pins", {})[plugin_id] = last
        _write_state(state)
    registry_state.forget()
    logs.event(_log, logging.INFO, "plugin_disabled", plugin=plugin_id, was_enabled=was)
    return {"disabled": True, "id": plugin_id, "was_enabled": was}
