"""Staging folders of `install`/`update`/`remove` in `plugins/`: names, sweep of leftovers and hiding their names.

Every staging folder starts with a dot (`.install-*`, `.old-*`, `.removed-*`), so the `loader` ignores it while
it exists. The age comes from the epoch in the folder's NAME, never from `st_mtime`. The sweep puts back in place
the only copy of a plugin left by an interrupted `update` and deletes the rest, without ever aborting its caller.
"""

import contextlib
import re
import time
import uuid

from .. import effects, runtime
from . import loader
from .contracts import NAME_RE
from .manifest import read_manifest

# An `.old-*`/`.install-*` newer than this can be a concurrent `install`/`update`
# still in progress (it has not finished running its own `finally`); we only touch
# what is already past this time.
STALE_STAGING_MAX_AGE_S = 3600


# The creation epoch goes in the NAME of the staging folder; it is not read from its
# `st_mtime`: `os.replace`/`shutil.copytree` preserve the timestamp of the source
# content (a plugin installed long ago, moved or copied now,
# still has the old `st_mtime` of its own content), so a staging folder that was
# just created could "look" old enough for the sweep to touch it in the
# middle of a concurrent `install`/`update`, deleting the staging of another
# process still running (a raw `FileNotFoundError` when that process, later,
# tried its own swap). The name is the only source of truth for the age.
_INSTALL_STAGING_RE = re.compile(r"^\.install-(\d+)-[0-9a-f]{32}$")
_OLD_STAGING_RE = re.compile(r"^\.old-(\d+)-(.+)-[0-9a-f]{32}$")
# Folder of a `plugins --action remove` (moved out of place before it is deleted). It never
# reuses the `.old-*` prefix: the sweep puts that one back in place when the plugin is gone,
# and a plugin removed on purpose would come back by itself. A leftover `.removed-*` is always deleted.
_REMOVED_STAGING_RE = re.compile(r"^\.removed-(\d+)-[0-9a-f]{32}$")


# Only `.install-*`: the `.old-*` of a swap that failed halfway is named on purpose
# (it is where the previous content stayed).
_STAGING_NAME_RE = re.compile(r"\.install-\d+-[0-9a-f]{32}")


def hide_staging_names(text):
    """`text` without the name of a staging folder (`.install-<epoch>-<hash>`…): "Plugin
    .install-…: x" becomes "Plugin from the origin: x"; the name is an internal detail, not something
    that the person can find or fix."""
    text = re.sub(r"Plugin " + _STAGING_NAME_RE.pattern + ":", "Plugin from the origin:", str(text))
    return _STAGING_NAME_RE.sub("(temporary folder)", text)


@contextlib.contextmanager
def _staging_names_hidden():
    """Rewrite the `ValueError` that leaves the block without the name of the staging folder."""
    try:
        yield
    except ValueError as exc:
        clean = hide_staging_names(exc)
        if clean == str(exc):
            raise
        try:
            replacement = type(exc)(clean)
        except TypeError:
            replacement = ValueError(clean)
        raise replacement from exc


def _new_install_staging_name():
    return f".install-{int(time.time())}-{uuid.uuid4().hex}"


def new_removed_staging_name():
    """Name of the folder that `remove` moves the plugin to before deleting it."""
    return f".removed-{int(time.time())}-{uuid.uuid4().hex}"


def _new_old_staging_name(plugin_id):
    return f".old-{int(time.time())}-{plugin_id}-{uuid.uuid4().hex}"


def _sweep_stale_install(entry, name, now):
    match = _INSTALL_STAGING_RE.match(name)
    if not match or now - int(match.group(1)) < STALE_STAGING_MAX_AGE_S:
        return  # unrecognized name (earlier version/junk) or too young: left alone
    runtime.force_rmtree(entry)


def _sweep_stale_removed(entry, name, now):
    match = _REMOVED_STAGING_RE.match(name)
    if not match or now - int(match.group(1)) < STALE_STAGING_MAX_AGE_S:
        return  # unrecognized name or too young (a `remove` still deleting): left alone
    runtime.force_rmtree(entry)


def _known_ids():
    """Ids that `plugins.json` still keeps (pin, last pin or origin); `None` if it is unreadable."""
    try:
        state = loader.read_state()
    except (ValueError, OSError):
        return None
    return {*state.get("enabled", {}), *state.get("last_pins", {}), *state.get("sources", {})}


def _sweep_stale_old(root, entry, name, now, known):
    match = _OLD_STAGING_RE.match(name)
    if not match:
        return  # unrecognized name: no way to know the age with confidence, so it is left alone
    epoch, plugin_id = int(match.group(1)), match.group(2)
    if now - epoch < STALE_STAGING_MAX_AGE_S:
        return
    if not NAME_RE.fullmatch(plugin_id):
        return  # corrupted/unexpected name: never use it as a path without validating it first
    if known is None:
        return  # unreadable plugins.json: no way to know if the plugin was removed, so it is left alone
    target = root / plugin_id
    try:
        # Only a plugin that plugins.json still knows goes back in place: a `remove --yes`
        # after an interrupted update took the id out of there, and the `.old-*` is only a leftover.
        # lenient: sweep of stale .old-* folders; best effort
        if not target.exists() and plugin_id in known and _restorable(entry, plugin_id):
            effects.replace(entry, target)
        else:
            runtime.force_rmtree(entry)
    except OSError:
        # A race with another process (the folder no longer exists, or the
        # destination showed up between the `exists()` and the `replace()`) can never
        # abort the caller of `install`/`update`: at worst, this leftover
        # folder stays for the next sweep.
        pass


def _restorable(entry, plugin_id):
    """An `.old-*` only goes back in place if it really is that plugin: a readable manifest
    with the same id as the name. A folder that is empty, partial or of another plugin is a
    leftover: restoring it would block a future `install` with a broken plugin."""
    try:
        return read_manifest(entry, require_folder_match=False)["id"] == plugin_id
    except (ValueError, OSError):
        return False


def _sweep_one_stale_entry(root, entry, now, known):
    # lenient: stale-entry sweep; an entry it cannot stat is left for a later sweep
    if not entry.is_dir():
        return
    name = entry.name
    if name.startswith(".install-"):
        _sweep_stale_install(entry, name, now)
    elif name.startswith(".old-"):
        _sweep_stale_old(root, entry, name, now, known)
    elif name.startswith(".removed-"):
        _sweep_stale_removed(entry, name, now)


def _sweep_stale_staging():
    """An `.install-*`/`.old-*`/`.removed-*` folder left by an earlier process that died
    halfway (with no chance to run its own `finally`) must not keep piling up
    on disk or confuse a future read of `plugins/`. Two caveats, and one
    never-break rule (see `_sweep_one_stale_entry`):

    - A folder newer than `STALE_STAGING_MAX_AGE_S` (by the epoch in the NAME,
      not by `st_mtime`) can belong to a concurrent `install`/`update` still
      in progress: touching it now would corrupt that process instead of
      cleaning up a real leftover.
    - If `plugins/<id>` no longer exists and an old `.old-<epoch>-<id>-<uuid>`
      is left, it is because the process died right between the two swaps of `update`
      (after taking the original folder out, before putting the new one in place):
      that `.old-*` is the ONLY copy left of the plugin, and deleting it would destroy
      the whole plugin. We put it back in place instead of deleting it, but only if
      `plugins.json` still keeps the id: without it, the plugin was removed on
      purpose (`remove --yes`) and the `.old-*` is a leftover, deleted.

    No file system error on a single entry can abort
    the caller of `install`/`update`: the worst acceptable case is to leave that
    leftover folder for the next sweep."""
    root = loader.plugins_root()
    # lenient: sweep of stale staging; best effort
    if not root.is_dir():
        return
    now = time.time()
    try:
        entries = list(root.iterdir())
    except OSError:
        return
    known = _known_ids()
    for entry in entries:
        try:
            _sweep_one_stale_entry(root, entry, now, known)
        except OSError:
            continue


def _staging():
    root = loader.plugins_root()
    effects.mkdir(root, parents=True, exist_ok=True)
    # Starts with a dot: `loader.entries()` ignores the folder while it exists.
    return root / _new_install_staging_name()
