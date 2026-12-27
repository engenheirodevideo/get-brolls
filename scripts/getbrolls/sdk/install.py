"""`plugins --action install|update`: bring a plugin from a folder or from a git repository.

Two steps, like `enable`: without `--yes` it only shows what would arrive (id, version,
permissions, contributions, origin, commit and the sha256 of the content already materialized)
and nothing stays in `plugins/`; with `--yes` **and** an `--expect <sha256>` that matches that
preview, it moves the plugin to `plugins/<id>`, enables it with a hash pin and records origin/commit
in `plugins.json`. No plugin code runs here: only the manifest is read.

The materialization (the copy of the folder and the git tree, which is never checked out) lives in `materialize`.
"""

import logging
import os
from pathlib import Path
from typing import NamedTuple

from .. import effects, labels, logs, runtime
from .._paths import strict_exists, strict_is_dir
from . import git_source, loader, materialize, registry_state
from .files import counted_files
from .manifest import read_manifest
from .materialize import _checked_manifest, _materialize
from .staging import (
    _new_old_staging_name,
    _staging,
    _staging_names_hidden,
    _sweep_stale_staging,
)

_log = logs.get("sdk")

fetch_file = materialize.fetch_file  # the marketplace and the tests read `install.fetch_file`


# How many file names the install/update preview lists (the total is always there).
PREVIEW_FILES_MAX = 50


def _file_list(folder):
    """Files that the pin will cover, for the preview: total and names (`PREVIEW_FILES_MAX` at most)."""
    names = [rel.as_posix() for rel, _path in counted_files(folder)]
    return {"count": len(names), "names": names[:PREVIEW_FILES_MAX], "truncated": len(names) > PREVIEW_FILES_MAX}


def _summary(manifest, origin, content, files, warnings=()):
    """Preview of install/update: manifest, origin (with commit and ref), sha256, files
    and, when the plugin declares `permissions.paths`, the resolved roots that the pin will
    record. `warnings` joins the warnings of the materialization to those of the permissions."""
    warnings = [*warnings, *loader.permission_warnings(manifest)]
    summary = {
        **loader.manifest_summary(manifest),
        "source": origin["source"],
        "commit": origin["commit"],
        "ref": origin.get("ref"),
        "subdir": origin.get("subdir"),
        "sha256": content.sha,
        "files": files,
    }
    if manifest["permissions"]["paths"]:
        summary[loader.ROOTS_FIELD] = content.roots
    if warnings:
        summary["warnings"] = warnings
    return summary


def _as_spec(source):
    if isinstance(source, git_source.GitSource | git_source.FolderSource):
        return source
    return git_source.parse_source(source)


def content_digest(source):
    """`(sha256 of the content, manifest)` of `source` (`GitSource`, `FolderSource` or
    `--source`), without installing anything: the same sha256 that the `install` preview would show.

    It materializes into a temporary folder of the system (never in `plugins/`), always
    deleted at the end, and only reads the manifest: no plugin code runs. It does not check
    compatibility with this installation (`platforms`, `requires_getbrolls`): whoever
    builds an index may be on another system."""
    spec = _as_spec(source)
    tmp = Path(effects.mkdtemp(prefix="gb-digest-"))
    try:
        dest = tmp / "plugin"
        _materialize(spec, dest, compat=False)
        return loader.folder_digest(dest), read_manifest(dest, require_folder_match=False)
    finally:
        # by attribute (as in staging/materialize) so the Windows retry test can patch it;
        # remove/marketplace/git_source bind the name
        runtime.force_rmtree(tmp)


def check_expect(expect, sha, *, action, plugin_id, announce=True):
    """`loader.check_expect` (shared with the `enable` of a suspended plugin), with the log of the confirmation.

    A refusal becomes `plugin_confirm_refused` (`expect_missing` or `expect_mismatch`, with the `error_code`);
    passing becomes `plugin_confirmed`, unless `announce=False` (the marketplace checks a derived
    value first and the sha256 of the content later: there is only one confirmation).
    """
    try:
        loader.check_expect(expect, sha)
    except ValueError as exc:
        reason = "expect_mismatch" if expect else "expect_missing"
        logs.refusal(_log, "plugin_confirm_refused", exc, action=action, plugin=plugin_id, reason=reason)
        raise
    if announce:
        logs.event(_log, logging.INFO, "plugin_confirmed", action=action, plugin=plugin_id, sha256=sha[:12])


# Keys that a caller (the marketplace) can add to the recorded origin.
ORIGIN_EXTRA_KEYS = ("marketplace", "tier", "index_commit")


def _with_extra(origin, origin_extra):
    extra = dict(origin_extra or {})
    unknown = set(extra) - set(ORIGIN_EXTRA_KEYS)
    if unknown:
        raise ValueError(f"origin_extra only accepts {', '.join(ORIGIN_EXTRA_KEYS)}, not {', '.join(sorted(unknown))}.")
    if any(value is not None and not isinstance(value, str) for value in extra.values()):
        raise ValueError("origin_extra only accepts text or None.")
    return {**origin, **extra}


def _origin_kind(origin):
    """Where the plugin came from, for the log: `marketplace`, `git` (repository) or `folder` (regular folder)."""
    if origin.get("marketplace"):
        return "marketplace"
    return "git" if origin.get("commit") else "folder"


def _log_preview(action, manifest, origin, preview, current=None):
    """`plugin_preview` (INFO): what the preview showed, in ids and counts (never a path, a URL or a file name)."""
    added = loader.permissions_added(current["permissions"] if current else None, manifest["permissions"])
    logs.event(
        _log,
        logging.INFO,
        "plugin_preview",
        action=action,
        plugin=manifest["id"],
        version=manifest["version"],
        source=_origin_kind(origin),
        marketplace=origin.get("marketplace"),
        commit=(origin.get("commit") or "-")[:12],
        files=preview["files"]["count"],
        permissions_added=sum(len(items) for items in added.values()),
        warnings=len(preview.get("warnings", ())),
    )


def install(  # noqa: PLR0913 - keyword-only pin options, one per CLI flag
    source, confirm, expect=None, *, commit=None, ref=None, subdir=None
):  # pylint: disable=too-many-arguments  # keyword-only pin options, one per CLI flag
    """Preview (without `confirm`) or installation of a plugin from a local folder or a git URL.

    `commit` pins the commit (otherwise `ref`, `HEAD` when absent, is resolved at the
    origin); `subdir` is the folder of the plugin inside the repository. Confirming needs the
    sha256 of the preview in `expect`; the plugin ends up installed and enabled."""
    spec = git_source.parse_source(source, commit=commit, ref=ref, subdir=subdir)
    return install_from(spec, confirm, expect)


def install_from(spec, confirm, expect=None, *, verify=None, origin_extra=None):
    """`install` from a `git_source.Source` that is already built.

    `verify(manifest, sha256)` runs after materializing and before the preview; a
    `ValueError` from it refuses the install and the staging is deleted. `origin_extra`
    adds `marketplace`/`tier`/`index_commit` to the recorded origin."""
    with _staging_names_hidden():
        return _install_from(spec, confirm, expect, (verify, origin_extra))


def _install_from(spec, confirm, expect, hooks):
    verify, origin_extra = hooks
    loader.read_state()  # a corrupted plugins.json refuses before any mutation.
    _sweep_stale_staging()
    staging = _staging()
    try:
        origin, warnings = _materialize(spec, staging)
        origin = _with_extra(origin, origin_extra)
        manifest = _checked_manifest(staging)
        target = loader.plugins_root() / manifest["id"]
        if strict_exists(target):
            raise logs.refusal(
                _log,
                "plugin_refused",
                ValueError(
                    f"Plugin {manifest['id']} is already installed; use plugins --action update --id {manifest['id']}."
                ),
                action="install",
                plugin=manifest["id"],
                reason="already_installed",
            )
        content = loader.PinContent(*loader.pin_digests(staging), loader.pinned_roots(manifest))
        if verify is not None:
            verify(manifest, content.sha)
        preview = _summary(manifest, origin, content, _file_list(staging), warnings)
        if not confirm:
            _log_preview("install", manifest, origin, preview)
            return {"installed": False, "plugin": preview, "note": loader.EXPECT_NOTE}
        check_expect(expect, content.sha, action="install", plugin_id=manifest["id"])
        with effects.op("plugin.install", manifest["id"]):
            pinned_sha, _ = _pin_then_move(manifest, origin, content, lambda: effects.replace(staging, target))
    finally:
        runtime.force_rmtree(staging)
    logs.event(
        _log,
        logging.INFO,
        "plugin_installed",
        plugin=manifest["id"],
        version=manifest["version"],
        source=_origin_kind(origin),
        marketplace=origin.get("marketplace"),
    )
    return {"installed": True, "plugin": {**preview, "sha256": pinned_sha}, "note": loader.DONE_NOTE}


def _pin_then_move(manifest, origin, content, move, *, enabled=True):
    """Write the pin (of the content checked in the staging) and only then put the folder in `plugins/<id>` (`move()`).

    It applies to `install` and to `update`. In this order, a `plugins.json` that cannot be written (full disk)
    leaves no folder without a pin, which `install` would call "already installed" and `update` "not installed
    by install", and no new code with the old pin (suspended, without the content from before). If the swap of
    the folder fails, `plugins.json` goes back to what it was. `enabled` as in `loader.pin`. Returns
    `(recorded sha256, what move() returned)`."""
    previous = loader.read_state()
    pinned_sha = loader.pin(manifest, loader.plugins_root() / manifest["id"], origin, enabled=enabled, content=content)
    try:
        moved = move()
    except BaseException:
        try:
            loader.write_state(previous)
        except OSError:
            logs.event(_log, logging.ERROR, "plugin_swap_failed", plugin=manifest["id"], rolled_back=False)
        else:
            logs.event(_log, logging.WARNING, "plugin_swap_failed", plugin=manifest["id"], rolled_back=True)
        registry_state.forget()
        raise
    return pinned_sha, moved


def _diff(old_folder, old_manifest, new_folder, new_manifest):
    before = loader.file_digests(old_folder)
    after = loader.file_digests(new_folder)
    old_permissions = old_manifest["permissions"] if old_manifest else None
    added = loader.permissions_added(old_permissions, new_manifest["permissions"])
    return {
        "version": {"from": old_manifest["version"] if old_manifest else None, "to": new_manifest["version"]},
        "permissions": loader.permissions_diff(old_permissions, new_manifest["permissions"]),
        "permissions_added": added,
        "permissions_increased": any(added.values()),
        "files": loader.files_diff(before, after),
    }


class _Staged(NamedTuple):
    """What `update` materialized in the staging and checked, before swapping the folder."""

    origin: dict
    manifest: dict
    content: "loader.PinContent"
    preview: dict
    diff: dict


def _stage_update(plugin_id, spec, staging, installed, hooks):
    """Materialize `spec` into `staging`, check the manifest and build the preview with the diff.

    `installed` is `(folder, manifest)` of the installed plugin; `hooks`, `(verify, origin_extra)`."""
    folder, current = installed
    verify, origin_extra = hooks
    origin, warnings = _materialize(spec, staging)
    origin = _with_extra(origin, origin_extra)
    manifest = _checked_manifest(staging)
    if manifest["id"] != plugin_id:
        raise logs.refusal(
            _log,
            "plugin_refused",
            ValueError(f"The origin now has the plugin {manifest['id']}, not {plugin_id}; nothing was replaced."),
            action="update",
            plugin=plugin_id,
            reason="id_mismatch",
        )
    content = loader.PinContent(*loader.pin_digests(staging), loader.pinned_roots(manifest))
    if verify is not None:
        verify(manifest, content.sha)
    preview = _summary(manifest, origin, content, _file_list(staging), warnings)
    diff = _diff(folder, current, staging, manifest)
    return _Staged(origin, manifest, content, preview, diff)


def _swap_in(plugin_id, folder, staging):
    """Swap the installed folder `folder` for the content of `staging` and return where the old one is
    (`.old-*`), which the caller deletes after the pin is written."""
    with effects.op("plugin.install", plugin_id):
        retired = folder.with_name(_new_old_staging_name(plugin_id))
        effects.replace(folder, retired)
        try:
            effects.replace(staging, folder)
        except OSError as exc:
            # The real swap failed halfway: put the old content back in its
            # place instead of leaving the plugin with no folder at all.
            try:
                effects.replace(retired, folder)
            except OSError as rollback_exc:
                logs.event(_log, logging.ERROR, "plugin_swap_failed", plugin=plugin_id, rolled_back=False)
                raise ValueError(
                    f"Replacing {plugin_id} failed ({type(exc).__name__}), and undoing it also failed "
                    f"({type(rollback_exc).__name__}). The previous content may be in {labels.shown(retired)}, "
                    f"not in {labels.shown(folder)}. Check both folders by hand before you try again."
                ) from rollback_exc
            logs.event(_log, logging.WARNING, "plugin_swap_failed", plugin=plugin_id, rolled_back=True)
            raise
        return retired


def update(plugin_id, confirm, expect=None, *, commit=None):
    """Preview (with the diff) or swap of an installed plugin for the version at the recorded origin.

    Without `commit`, the recorded ref (`HEAD` when absent) is resolved again at the origin;
    with `commit`, that commit is pinned (an earlier one too, to go back).
    Confirming needs the sha256 of the preview in `expect`; a disabled plugin stays
    disabled."""
    origin = _recorded_origin(plugin_id, loader.read_state())
    return update_from(plugin_id, recorded_spec(plugin_id, origin, commit), confirm, expect)


def _origin_refused(plugin_id, reason, message):
    return logs.refusal(_log, "plugin_refused", ValueError(message), action="update", plugin=plugin_id, reason=reason)


def _origin_gone(plugin_id, source, problem):
    """The recorded origin no longer works: the plugin only comes back from another origin."""
    return _origin_refused(
        plugin_id,
        "origin_unavailable",
        f"The recorded origin of the plugin {plugin_id} ({source}) no longer works for the update: {problem}. "
        f"To bring the plugin from another origin, run plugins --action remove --id {plugin_id} --yes and then "
        "plugins --action install --source <folder or git URL>.",
    )


def _check_recorded_folder(plugin_id, origin, commit):
    """The folder recorded in `origin` has to work the way the installation recorded it.

    Each refusal says the right fix: only a folder that is gone (or is no longer the repository
    of the installation) needs another origin. A broken `.git` is fixed in place, and a
    `--commit` on a regular folder is an error of the flag, not of the origin."""
    source = origin["source"]
    folder = Path(source).expanduser()
    if not strict_is_dir(folder):
        raise _origin_gone(plugin_id, source, "the folder no longer exists")
    folder = folder.resolve()
    if git_source.is_repository(folder):
        return
    # lenient: repository sniffing after is_repository; the copy raises on a locked folder
    if os.path.lexists(folder / ".git"):
        raise _origin_refused(
            plugin_id,
            "origin_invalid_worktree",
            f"The recorded origin of the plugin {plugin_id} ({source}) has a .git that is neither the folder of a "
            "repository nor the gitfile of a worktree or submodule of this folder (a link, or a copied or broken "
            "gitfile). Fix the .git (in a worktree, git worktree repair) or remove the .git to copy the folder as a "
            "regular folder, and run the update again.",
        )
    if origin.get("ref") is not None or origin.get("subdir") is not None:
        raise _origin_gone(plugin_id, source, "the folder is no longer the git repository that it was at installation")
    if commit is not None:
        raise _origin_refused(
            plugin_id,
            "pin_flags_on_folder",
            f"--commit only applies to a plugin installed from a git repository, and the recorded origin of the "
            f"plugin {plugin_id} ({source}) is a regular folder: run plugins --action update --id {plugin_id} "
            "without --commit.",
        )


def recorded_spec(plugin_id, origin, commit=None):
    """The recorded origin of `plugin_id` (`sources.<id>` of plugins.json) as a `git_source.Source`.

    It goes through the same validation as a new `--source`, but the refusal talks about the recorded origin and
    the fix (`_check_recorded_folder`): the person typed no `--source` in `update`. Only `commit` (the
    `--commit` of update) is theirs, and it is checked first, with its own message.
    A recorded URL (or ref/subfolder) that today's validation no longer accepts also leaves the
    `git_source_refused` line with the rule that failed."""
    if commit is not None:
        git_source.validate_commit(commit)
    source = origin["source"]
    if not git_source.is_remote(source):
        _check_recorded_folder(plugin_id, origin, commit)
    try:
        return git_source.parse_source(source, commit=commit, ref=origin.get("ref"), subdir=origin.get("subdir"))
    except ValueError as exc:
        problem = (
            "the URL is no longer accepted"
            if git_source.is_remote(source)
            else "the recorded ref or subfolder is no longer accepted"
        )
        raise _origin_gone(plugin_id, source, problem) from exc


def _recorded_origin(plugin_id, state):
    origin = (state.get("sources") or {}).get(plugin_id)
    if origin is None:
        raise logs.refusal(
            _log,
            "plugin_refused",
            ValueError(
                f"Plugin {plugin_id} was not installed by plugins --action install. "
                "Update the folder by hand and run enable."
            ),
            action="update",
            plugin=plugin_id,
            reason="no_recorded_origin",
        )
    return origin


def update_from(  # noqa: PLR0913 - keyword-only hooks, as in install_from
    plugin_id, spec, confirm, expect=None, *, verify=None, origin_extra=None
):  # pylint: disable=too-many-arguments  # keyword-only hooks, as in install_from
    """`update` of `plugin_id` from a `git_source.Source` that is already built.

    `verify` and `origin_extra` as in `install_from`. The plugin must have been
    installed by `install` (recorded origin)."""
    with _staging_names_hidden():
        return _update_from(plugin_id, spec, confirm, expect, (verify, origin_extra))


def _update_from(plugin_id, spec, confirm, expect, hooks):
    state = loader.read_state()  # a corrupted plugins.json refuses before any mutation.
    _recorded_origin(plugin_id, state)
    was_enabled = plugin_id in state.get("enabled", {})
    _sweep_stale_staging()
    _, folder, current = loader.find(plugin_id)
    staging = _staging()
    try:
        staged = _stage_update(plugin_id, spec, staging, (folder, current), hooks)
        if not confirm:
            _log_preview("update", staged.manifest, staged.origin, staged.preview, current)
            return {"updated": False, "plugin": staged.preview, "diff": staged.diff, "note": loader.EXPECT_NOTE}
        check_expect(expect, staged.content.sha, action="update", plugin_id=plugin_id)
        # Pin before the swap, as in `install`. Updating the content does not turn a plugin that was
        # disabled back on: only one that was already enabled leaves here with a new pin (otherwise the pin is gone).
        sha_after, retired = _pin_then_move(
            staged.manifest,
            staged.origin,
            staged.content,
            lambda: _swap_in(plugin_id, folder, staging),
            enabled=was_enabled,
        )
        runtime.force_rmtree(retired)
    finally:
        runtime.force_rmtree(staging)
    logs.event(
        _log,
        logging.INFO,
        "plugin_updated",
        plugin=plugin_id,
        version=staged.manifest["version"],
        commit=(staged.origin["commit"] or "-")[:12],
        source=_origin_kind(staged.origin),
        marketplace=staged.origin.get("marketplace"),
    )
    result = {
        "updated": True,
        "plugin": {**staged.preview, "sha256": sha_after},
        "diff": staged.diff,
        "enabled": was_enabled,
        "note": loader.DONE_NOTE,
    }
    if not was_enabled:
        result["note"] = (
            "Plugin updated, but it is still disabled (it already was before the update). "
            f"Run `plugins --action enable --id {plugin_id} --yes` to enable it."
        )
    return result
