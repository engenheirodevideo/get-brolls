"""Plugin marketplaces: indexes pinned by commit, read only from the local cache.

A marketplace is a git repository with `getbrolls-marketplace.json` at the root
(`marketplace_index`). `plugins --action marketplace-add --source <repo>` fetches the
index at a commit (the one of `--commit` or the one of `--ref`, default `HEAD`), validates it and
writes:

- `$GB_HOME/marketplaces.json`: `{"schema": "getbrolls.marketplaces/1",
  "marketplaces": {<name>: {source, ref, commit, index_sha256, added_at, updated_at}}}`;
- `$GB_HOME/marketplaces/<name>/getbrolls-marketplace.json`: the bytes of the index
  at that commit. Every read checks the sha256 against the recorded one; a difference is an error.

`marketplace-list` and `search` only read this cache (no network). `marketplace-update`
fetches the recorded ref again (or the `--commit` asked for) and shows what changed.

Policy (ceiling of marketplaces): by default `profile.marketplace_ceiling()` applies,
read at each check: `None` does not restrict; a set (even an empty one) is the ceiling.
`set_policy(allowed)` replaces that ceiling with the given set (or `None`, no restriction)
until `set_policy(PROFILE_POLICY)` gives the decision back to the profile. A marketplace outside the
ceiling cannot be added or updated by name, disappears from `pinned_indexes` and from
`search`, and appears with `allowed: false` in `marketplace-list`.
"""

import errno
import hashlib
import json
import logging
import os
import uuid
from collections.abc import Collection
from datetime import UTC, datetime
from pathlib import Path
from typing import NamedTuple

from .. import _paths, effects, json_read, labels, logs, versioning
from ..errors import UsageError
from ..rules import home_dir
from ..runtime import force_rmtree, record_warning, scrub_home, usage_errors
from . import git_source, install, jsonschema, loader, schemas
from .files import is_link
from .guard import plain_line
from .manifest import line_problem
from .marketplace_index import (
    INDEX_MAX_BYTES,
    INDEX_NAME,
    SELF_REPO,
    SHA256_RE,
    MarketplaceIndexError,
    parse_index,
    resolve_rename,
    validate_marketplace_name,
)

_log = logs.get("sdk")

STATE_FAMILY = "marketplaces"
STATE_NAME = "marketplaces.json"
CACHE_DIRNAME = "marketplaces"
# Read limit of marketplaces.json: each marketplace takes a few hundred bytes, so thousands
# fit easily in 1 MiB, well below the default limit of `json_read` (the worst case for memory drops with it).
STATE_MAX_BYTES = 1024 * 1024
REMOVE_NOTE = (
    "The plugins already installed from this marketplace stay installed and enabled. "
    "To remove one, use plugins --action remove --id ID."
)
RECORD_KEYS = ("source", "ref", "commit", "index_sha256", "added_at", "updated_at")


# The official index: the name alone is not enough (any repository can use it); the pinned origin
# has to be one of these repositories, and only its entries inside the line of this version
# (`manifest.line_problem`) come out with `tier_verified: true`. This line has no remote official index (the
# published index targets newer lines), so the tuple is empty and no marketplace is verified:
# what this version guarantees are the plugins of the package, pinned by `official_pins`.
OFFICIAL_INDEX_NAME = "getbrolls-plugins"
OFFICIAL_INDEX_REPOS: tuple[str, ...] = ()
TIER_NOT_VERIFIED = "declared by the marketplace, not verified"
TIER_LABEL_SUFFIX = "declared, not verified"
NOT_OFFICIAL_WARNING = (
    "This marketplace is not an official index of this version of getbrolls: the tier of each plugin is declared "
    "by the marketplace, not verified, and it never changes the installation rules."
)


class Pin(NamedTuple):
    """A recorded marketplace: origin, ref asked for, pinned commit and sha256 of the index."""

    name: str
    source: str
    ref: str | None
    commit: str
    index_sha256: str


# `PROFILE_POLICY`: the ceiling comes from `profile.marketplace_ceiling()` at the time of each check.
PROFILE_POLICY = object()
_policy: object = PROFILE_POLICY


def set_policy(names: object) -> None:  # Collection[str], None or PROFILE_POLICY
    """Set the ceiling of marketplaces: a set of names, `None` (no restriction) or
    `PROFILE_POLICY` (reads `profile.marketplace_ceiling()` again, the default)."""
    global _policy  # noqa: PLW0603  # pylint: disable=global-statement  # one ceiling per process
    if names is None or names is PROFILE_POLICY:
        _policy = names
        return
    if isinstance(names, str) or not isinstance(names, Collection):
        raise TypeError("set_policy accepts a set of names, None or PROFILE_POLICY.")
    _policy = frozenset(names)


def _ceiling():
    if _policy is PROFILE_POLICY:
        from .. import profile

        return profile.marketplace_ceiling()
    return _policy


def allowed(name: str) -> bool:
    """Does the current ceiling allow the marketplace `name`?"""
    ceiling = _ceiling()
    return ceiling is None or name in ceiling  # type: ignore[operator]  # a set of names


def _profile_hint():
    return f"see `{_paths.cli_hint('profile', '--action', 'show')}`"


def _refused(action, reason, exc, **fields):
    """Log the refusal (`marketplace_refused`: action, reason and the `error_code` of the error) and return `exc`."""
    return logs.refusal(_log, "marketplace_refused", exc, action=action, reason=reason, **fields)


def not_allowed(name: str, action: str | None = None) -> ValueError:
    """Refusal of a marketplace outside the ceiling of the profile, with the command that shows the profile."""
    error = ValueError(f"The workspace profile does not allow the marketplace {name}; {_profile_hint()}.")
    return _refused(action, "not_allowed", error, marketplace=name)


def portable_text(text: object) -> str:
    """`text` without a machine path, for `capabilities`, the `problem` of the marketplace and `doctor`: the
    same labels as in every message (`labels.text`: `<project>/…`, `$GB_HOME/…`, `$TMPDIR/…`, `~/…`) and,
    outside all of them, `<folder outside the project>/#<hash>`.

    Both spellings count (as written and resolved: on macOS `/var/…` is `/private/var/…`),
    but only as a whole path: `/x/gb2` does not become `$GB_HOME2`. A suggested command keeps its program."""
    return labels.around_program(str(text), lambda part: scrub_home(labels.text(part)))


def state_path() -> Path:
    """`$GB_HOME/marketplaces.json`."""
    return home_dir() / STATE_NAME


def cache_path(name: str) -> Path:
    """`$GB_HOME/marketplaces/<name>/getbrolls-marketplace.json` (the name is validated first)."""
    with usage_errors():
        validate_marketplace_name(name)
    return home_dir() / CACHE_DIRNAME / name / INDEX_NAME


def _state_schema():
    return versioning.schema_name(STATE_FAMILY, schemas.version(STATE_FAMILY))


def _empty_state():
    return {"schema": _state_schema(), "marketplaces": {}}


def _valid_record(record):
    return (
        isinstance(record, dict)
        and set(record) == set(RECORD_KEYS)
        and isinstance(record["source"], str)
        and (record["ref"] is None or isinstance(record["ref"], str))
        and isinstance(record["commit"], str)
        and git_source.COMMIT_RE.fullmatch(record["commit"]) is not None
        and isinstance(record["index_sha256"], str)
        and SHA256_RE.fullmatch(record["index_sha256"]) is not None
        and isinstance(record["added_at"], str)
        and isinstance(record["updated_at"], str)
    )


def _valid_name(name):
    try:
        validate_marketplace_name(name)
    except MarketplaceIndexError:
        return False
    return True


def read_state() -> dict:
    """`marketplaces.json` as a dict (empty without a file); content that is not valid becomes `ValueError`.

    A file that cannot be read (no permission, disk) and a folder, FIFO or device in its place are
    `OSError` (IO_ERROR), without hanging on a FIFO: the file may be fine, and the refusal does not say to delete it."""
    path = state_path()
    if not _paths.strict_exists(path):
        return _empty_state()
    invalid = (
        f"marketplaces.json is not valid at {labels.shown(path)}. Fix or delete the file to start again without "
        "marketplaces."
    )
    try:
        data = json_read.read(path, max_bytes=STATE_MAX_BYTES)
    except json_read.JsonReadError as exc:
        if exc.reason == "not_regular":
            raise _refused(
                "state", "state_unreadable", OSError(errno.EINVAL, "not a regular file", str(path))
            ) from None
        raise _refused("state", "state_invalid", ValueError(invalid)) from None
    except OSError as exc:
        raise _refused("state", "state_unreadable", exc) from None
    if not isinstance(data, dict) or set(data) != {"schema", "marketplaces"}:
        raise _refused("state", "state_invalid", ValueError(invalid))
    versioning.read_schema(data, STATE_FAMILY, schemas.version(STATE_FAMILY), label=STATE_NAME, invalid=invalid)
    markets = data["marketplaces"]
    if (
        not isinstance(markets, dict)
        or not all(_valid_name(name) and _valid_record(record) for name, record in markets.items())
        or jsonschema.errors(data, schemas.load(STATE_FAMILY))
    ):
        raise _refused("state", "state_invalid", ValueError(invalid))
    return data


def _write_state(data):
    effects.mkdir(home_dir(), parents=True, exist_ok=True)
    ordered = {
        "schema": _state_schema(),
        "marketplaces": dict(sorted(data["marketplaces"].items())),
    }
    _atomic_write_bytes(state_path(), (json.dumps(ordered, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))


def _atomic_write_bytes(path, data):
    """Write `data` as it is (temporary file + replacement), with no line ending translation.
    The temporary file has a unique name (`<name>.<uuid>.tmp`): two writers never share one."""
    temp = path.with_name(f"{path.name}.{uuid.uuid4().hex}.tmp")
    with effects.op("fs.write", path):
        try:
            with temp.open("wb") as handle:
                effects.keep_ours(handle)
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def _now():
    return datetime.now(UTC).isoformat(timespec="seconds")


def _pin(name, record):
    return Pin(name, record["source"], record["ref"], record["commit"], record["index_sha256"])


def spec_for_add(source, ref, commit):
    """`--source`/`--ref`/`--commit` of `marketplace-add` as a `GitSource`; a regular folder is refused."""
    spec = git_source.parse_source(source, commit=commit, ref=ref)
    if not isinstance(spec, git_source.GitSource):
        raise _refused(
            "add",
            "source_not_git",
            ValueError(
                "--source of a marketplace must be a git repository (an https:// URL, git@host:path or a local "
                "folder with .git). A regular folder does not pin a commit."
            ),
        )
    return spec


def _recorded_spec(pin, commit):
    """The recorded origin as a `GitSource` again, checked as it was when it was added."""
    if git_source.is_remote(pin.source):
        return git_source.GitSource(git_source.validate_url(pin.source), commit, pin.ref)
    folder = Path(pin.source)
    if not _paths.strict_is_dir(folder) or not git_source.is_repository(folder):
        raise _refused(
            "update",
            "origin_unavailable",
            ValueError(
                f"The origin of the marketplace {pin.name} is no longer a git repository that can be accessed. Remove "
                f"it with plugins --action marketplace-remove --marketplace {pin.name} and add it again."
            ),
            marketplace=pin.name,
        )
    return git_source.GitSource(str(folder), commit, pin.ref)


# (marketplace, position, id, reason) of the incompatible entries already warned about in this process.
_NOTED: set[tuple[str, int, str | None, str]] = set()


def incompatible_entry(index, plugin_id):
    """The `incompatible` row of the index for `plugin_id`, or `None`."""
    return next((row for row in index.get("incompatible", []) if row["id"] == plugin_id), None)


def incompatible_message(name, plugin_id, row):
    """The sentence for an entry that this version of getbrolls cannot read."""
    return (
        f"The entry {plugin_id} of the marketplace {name} does not work in this version of getbrolls "
        f"({row['reason']}). Update getbrolls or talk to whoever maintains the marketplace."
    )


def _note_incompatible(index):
    """`MARKETPLACE_ENTRY_INCOMPATIBLE` (once per process) for each entry that this version does not read."""
    for row in index.get("incompatible", []):
        key = (index["name"], row["position"], row["id"], row["reason"])
        if key in _NOTED:
            continue
        _NOTED.add(key)
        label = plain_line(row["id"] or f"#{row['position']}", limit=40)
        record_warning(
            "MARKETPLACE_ENTRY_INCOMPATIBLE",
            f"Marketplace {index['name']}: the entry {label} was left out, because this version of getbrolls "
            f"does not understand it ({row['reason']}).",
        )
    return index


def _fetch_index(spec):
    """`(commit, bytes, index)` of the `getbrolls-marketplace.json` at the commit of `spec`."""
    commit, data = install.fetch_file(spec, INDEX_NAME, INDEX_MAX_BYTES)
    return commit, data, _note_incompatible(parse_index(data))


def _write_cache(name, data):
    folder = cache_path(name).parent
    if is_link(folder):
        raise _refused(
            "cache",
            "cache_link",
            ValueError(f"{labels.shown(folder)} is a link, so it was refused. Delete the link and run it again."),
            marketplace=name,
        )
    # Never writable by the group: a profile with its own `home` would refuse the folder.
    effects.mkdir(folder.parent, mode=0o755, parents=True, exist_ok=True)
    effects.mkdir(folder, mode=0o755, exist_ok=True)
    _atomic_write_bytes(cache_path(name), data)


def is_official(name: str, source: str | None) -> bool:
    """Is the marketplace `name`, pinned to the origin `source`, the official index?"""
    return name == OFFICIAL_INDEX_NAME and source in OFFICIAL_INDEX_REPOS


def official_entry(pin: Pin, entry: dict) -> bool:
    """Does the entry come from the official index (`is_official`) and stay inside the line of this version?"""
    return is_official(pin.name, pin.source) and line_problem(entry["requires_getbrolls"]) is None


def official_marketplace(name: str | None) -> bool:
    """Is `name` a marketplace recorded here that is the official index? An invalid or unreadable state is `False`."""
    if not name:
        return False
    try:
        record = read_state()["marketplaces"].get(name)
    except (ValueError, OSError):
        return False
    return record is not None and is_official(name, record["source"])


def tier_view(tier: str | None, official: bool) -> dict:
    """`tier` as the index declares it, `tier_verified` (only in the official index) and, outside it, the label.

    `tier_label` is what a summary for people shows: the tier alone only when it is verified;
    otherwise, with the caveat ("official (declared, not verified)"). `tier` does not change.
    """
    verified = bool(official and tier is not None)
    return {
        "tier": tier,
        "tier_verified": verified,
        "tier_note": None if verified or tier is None else TIER_NOT_VERIFIED,
        "tier_label": None if tier is None else tier if verified else f"{tier} ({TIER_LABEL_SUFFIX})",
    }


def _summary(name, record, plugins=None):
    return {
        "name": name,
        **record,
        "allowed": allowed(name),
        "official": is_official(name, record["source"]),
        "plugins": plugins,
    }


def add(source: str, ref: str | None = None, commit: str | None = None) -> dict:
    """Add the marketplace of `source` pinned at the commit (the one of `commit` or the one of `ref`)."""
    state = read_state()  # a corrupted marketplaces.json refuses before any network or change.
    spec = spec_for_add(source, ref, commit)
    if _ceiling() == frozenset():
        raise _refused(
            "add",
            "ceiling_empty",
            ValueError(f"The workspace profile does not allow any marketplace; {_profile_hint()}."),
        )
    pinned, data, index = _fetch_index(spec)
    name = index["name"]
    if name in state["marketplaces"]:
        raise _refused(
            "add",
            "already_exists",
            ValueError(
                f"The marketplace {name} already exists; use plugins --action marketplace-update --marketplace {name} "
                "(or remove the old one first)."
            ),
            marketplace=name,
        )
    if not allowed(name):
        raise not_allowed(name, "add")
    now = _now()
    record = {
        "source": spec.repo,
        "ref": spec.ref,
        "commit": pinned,
        "index_sha256": hashlib.sha256(data).hexdigest(),
        "added_at": now,
        "updated_at": now,
    }
    _write_cache(name, data)
    state["marketplaces"][name] = record
    _write_state(state)
    count = len(index["plugins"])
    official = is_official(name, record["source"])
    logs.event(
        _log,
        logging.INFO,
        "marketplace_added",
        marketplace=name,
        plugins=count,
        official=official,
        host=git_source.repo_host(spec.repo),
        commit=pinned[:12],
    )
    warnings = [] if official else [NOT_OFFICIAL_WARNING]
    return {"added": True, "marketplace": _summary(name, record, count), "plugins": count, "warnings": warnings}


def _record(state, name):
    # A name in the wrong format is a usage error (exit 2), as in the `cache_path` of remove: the
    # `--marketplace` that the person typed is wrong, not the content of anything.
    with usage_errors():
        try:
            validate_marketplace_name(name)
        except MarketplaceIndexError as exc:
            raise _refused("lookup", "invalid_name", ValueError(str(exc))) from None
    record = state["marketplaces"].get(name)
    if record is None:
        raise _refused(
            "lookup",
            "not_found",
            ValueError(f"Marketplace {name} not found; see plugins --action marketplace-list."),
            marketplace=name,
        )
    return record


def _read_cache(pin):
    path = cache_path(pin.name)
    stale = f"run plugins --action marketplace-update --marketplace {pin.name}."
    if is_link(path) or is_link(path.parent) or not _paths.strict_is_file(path):
        raise _refused(
            "read",
            "cache_missing",
            ValueError(f"The cached index of the marketplace {pin.name} is gone or is not a file; {stale}"),
            marketplace=pin.name,
        )
    data = path.read_bytes()
    if hashlib.sha256(data).hexdigest() != pin.index_sha256:
        raise _refused(
            "read",
            "cache_changed",
            ValueError(
                f"The cached index of the marketplace {pin.name} changed after the commit {pin.commit[:12]} "
                f"(the sha256 does not match); {stale}"
            ),
            marketplace=pin.name,
        )
    return _note_incompatible(parse_index(data))


def load_index(name: str) -> tuple[Pin, dict]:
    """`(Pin, index)` of the marketplace `name`, read from the cache with the sha256 checked."""
    pin = _pin(name, _record(read_state(), name))
    return pin, _read_cache(pin)


def pinned_indexes() -> list[tuple[Pin, dict]]:
    """`(Pin, index)` of each marketplace that the ceiling allows, in name order."""
    state = read_state()
    return [
        (pin, _read_cache(pin))
        for pin in (_pin(name, record) for name, record in sorted(state["marketplaces"].items()))
        if allowed(pin.name)
    ]


def readable_indexes() -> tuple[list[tuple[Pin, dict]], list[dict]]:
    """Like `pinned_indexes`, but a cache that does not match does not bring down the others: it becomes
    `{marketplace, problem}` in the second list (like `problem` in `marketplace-list`)."""
    state = read_state()
    indexes, problems = [], []
    for name, record in sorted(state["marketplaces"].items()):
        pin = _pin(name, record)
        if not allowed(name):
            continue
        try:
            indexes.append((pin, _read_cache(pin)))
        except ValueError as exc:
            problems.append({"marketplace": name, "problem": str(exc)})
    return indexes, problems


def listing() -> dict:
    """Recorded marketplaces, in name order, with no network: each one with `allowed`,
    `plugins` (how many in the index) and `problem` (a cache that does not match, or `None`)."""
    rows = []
    for name, record in sorted(read_state()["marketplaces"].items()):
        try:
            plugins, problem = len(_read_cache(_pin(name, record))["plugins"]), None
        except ValueError as exc:
            plugins, problem = None, str(exc)
        rows.append({**_summary(name, record, plugins), "problem": problem})
    return {"state": labels.shown(state_path()), "marketplaces": rows}


def summary() -> list[dict]:
    """`[{name, commit, plugins, allowed, official, problem}]` in name order, with no network and no machine
    path (for `capabilities` and `doctor`). Raises `ValueError` (state that is not valid) or `OSError`
    (state that cannot be read)."""
    rows = [
        {key: row[key] for key in ("name", "commit", "plugins", "allowed", "official", "problem")}
        for row in listing()["marketplaces"]
    ]
    return [{**row, "problem": None if row["problem"] is None else portable_text(row["problem"])} for row in rows]


def _installed_from(name):
    """Installed ids that came from the marketplace `name` (by the origin recorded in plugins.json)."""
    sources = loader.read_state().get("sources", {})
    return sorted(plugin_id for plugin_id, origin in sources.items() if origin.get("marketplace") == name)


def _delete_cache(folder):
    """Delete the cache folder `folder` (or the link in its place). `None` when all of it is gone;
    otherwise, the class of the error (or `"incomplete"`, when something was left without an error).

    A folder above that cannot be looked into (EACCES) does not count as "gone": neither the removal nor the
    check can see the cache, and the error goes back to the caller, which reports what was left."""
    error = None
    try:
        if is_link(folder):
            effects.unlink(folder)
        elif _paths.strict_exists(folder):
            force_rmtree(folder)
    except OSError as exc:
        error = type(exc).__name__
    try:
        if not _paths.strict_lexists(folder):
            return None
    except OSError as exc:
        return error or type(exc).__name__
    return error or "incomplete"


def remove(name: str) -> dict:
    """Take the marketplace `name` out of the state and delete its cache; installed plugins stay.

    A cache that is not fully deleted does not undo the removal (the state was already written): the answer
    has `leftover`, the `note` says what to delete, and the log gets `marketplace_cache_leftover`."""
    folder = cache_path(name).parent
    if is_link(folder.parent):
        # Deleting through a link would leave $GB_HOME: refuse before touching anything.
        raise _refused(
            "remove",
            "cache_parent_link",
            ValueError(
                f"$GB_HOME/{CACHE_DIRNAME} is a link; getbrolls does not delete anything through links. "
                "Replace the link with the real folder and try again."
            ),
        )
    state = read_state()
    record = _record(state, name)
    del state["marketplaces"][name]
    # State first: if it cannot be written, the record and the cache stay together. After it,
    # a leftover cache is trash that nothing else reads, but a `marketplace-add` with the same name
    # refuses a link in its place: the answer and the log say that something was left.
    _write_state(state)
    error = _delete_cache(folder)
    note = REMOVE_NOTE
    if error is not None:
        logs.event(_log, logging.WARNING, "marketplace_cache_leftover", marketplace=name, error=error)
        note = (
            f"{REMOVE_NOTE} Could not delete {labels.shown(folder)} (the cached index), so it is still there. "
            "Delete it by hand."
        )
    installed = _installed_from(name)
    logs.event(_log, logging.INFO, "marketplace_removed", marketplace=name, installed_plugins=len(installed))
    return {
        "removed": True,
        "marketplace": {"name": name, **record},
        "installed_plugins": installed,
        "leftover": None if error is None else f"{CACHE_DIRNAME}/{name}",
        "note": note,
    }


def _source_view(entry):
    """Commit and sha256 of an entry: what changes when the content changes and the version does not."""
    return {"commit": entry["source"]["commit"], "content_sha256": entry["content_sha256"]}


def _diff(old, new):
    before = {entry["id"]: entry for entry in (old or {}).get("plugins", [])}
    after = {entry["id"]: entry for entry in new["plugins"]}
    updated = [
        {"id": plugin_id, "from": before[plugin_id]["version"], "to": after[plugin_id]["version"]}
        for plugin_id in sorted(set(before) & set(after))
        if (before[plugin_id]["version"], before[plugin_id]["content_sha256"])
        != (after[plugin_id]["version"], after[plugin_id]["content_sha256"])
    ]
    changed = [
        {
            "id": plugin_id,
            "from": _source_view(before[plugin_id]),
            "to": _source_view(after[plugin_id]),
        }
        for plugin_id in sorted(set(before) & set(after))
        if _source_view(before[plugin_id]) != _source_view(after[plugin_id])
    ]
    return {
        "added": sorted(set(after) - set(before)),
        "removed": sorted(set(before) - set(after) - {row["id"] for row in new.get("incompatible", [])}),
        "updated": updated,
        "changed": changed,
        "yanked": sorted(
            plugin_id
            for plugin_id, entry in after.items()
            if entry["yanked"] and not before.get(plugin_id, {}).get("yanked", False)
        ),
    }


def installed_pin(plugin_id: str, state: dict | None = None) -> dict | None:
    """The pin of `plugin_id` in plugins.json: the enabled one or, after a `disable`, the last one."""
    state = loader.read_state() if state is None else state
    return state.get("enabled", {}).get(plugin_id) or state.get("last_pins", {}).get(plugin_id)


def installed_content(plugin_id: str, state: dict | None = None) -> dict | None:
    """`{version, sha256}` of what is installed, for "is there an update?": the pin (`installed_pin`)
    or, with no pin at all (an old plugins.json, or one edited by hand), the version of the manifest and the sha256
    of the folder in `plugins/<id>`. `None` when not even the folder can be read."""
    pinned = installed_pin(plugin_id, state)
    if pinned is not None:
        return pinned
    folder = loader.plugins_root() / plugin_id
    try:
        version = loader.read_manifest(folder)["version"]
        return {"version": version, "sha256": loader.folder_digest(folder)}
    except (ValueError, OSError):
        return None


def has_update(installed: dict | None, entry: dict) -> bool:
    """Does the entry of the index have content different from what is installed (`installed_content`)?

    The only answer to "is there an update?" (`marketplace-update`, `update --id` and `update --all`):
    the content decides, the version and `content_sha256` of the entry against the installed ones. A commit
    alone is not an update (the same content at another commit changes nothing). With nothing readable
    installed, there is no way to confirm that the content is the same: it counts as an update."""
    if installed is None:
        return True
    return (installed["version"], installed["sha256"]) != (entry["version"], entry["content_sha256"])


def _installed_updates(name, index):
    """Installed ids of this marketplace whose current entry has other content (and was not withdrawn)."""
    state = loader.read_state()
    entries = {entry["id"]: entry for entry in index["plugins"]}
    found = []
    for plugin_id in _installed_from(name):
        entry = entries.get(plugin_id)
        if entry is None or entry["yanked"]:
            continue
        if has_update(installed_content(plugin_id, state), entry):
            found.append(plugin_id)
    return found


def _refresh_one(state, name, commit, allow_rollback=False):
    record = _record(state, name)
    pin = _pin(name, record)
    try:
        with logs.handled():
            old = _read_cache(pin)
    except ValueError:
        old = None  # altered or missing cache: the update puts it back; the diff starts from empty.
    spec = _recorded_spec(pin, commit)
    pinned, data, index = _fetch_index(spec)
    if index["name"] != name:
        raise _refused(
            "update",
            "name_changed",
            ValueError(
                f"The index of the marketplace {name} is now called {index['name']} in the commit {pinned[:12]}, so it "
                "was refused. If the name change is expected, remove the marketplace and add it again."
            ),
            marketplace=name,
        )
    rollback = not git_source.descends_from(spec, record["commit"], pinned)
    if rollback and not allow_rollback:
        raise _refused(
            "update",
            "rollback",
            UsageError(
                f"The commit {pinned[:12]} of the index of the marketplace {name} does not descend from the one pinned "
                f"today ({record['commit'][:12]}): it goes back, or the history was rewritten. If that is what you "
                "want, run it again with --allow-rollback."
            ),
            marketplace=name,
        )
    sha = hashlib.sha256(data).hexdigest()
    changed = (pinned, sha) != (record["commit"], record["index_sha256"]) or old is None
    if changed:
        _write_cache(name, data)
        state["marketplaces"][name] = {**record, "commit": pinned, "index_sha256": sha, "updated_at": _now()}
        _write_state(state)  # one at a time: the written cache and the state go together
    result = {
        "name": name,
        "allowed": True,
        "from": record["commit"],
        "to": pinned,
        "changed": changed,
        "rollback": rollback,
        "diff": _diff(old, index),
        "installed_updates": _installed_updates(name, index),
    }
    logs.event(
        _log,
        logging.INFO,
        "marketplace_updated",
        marketplace=name,
        from_commit=record["commit"][:12],
        to_commit=pinned[:12],
        changed=changed,
        rollback=rollback,
        added=len(result["diff"]["added"]),
        removed=len(result["diff"]["removed"]),
        updated=len(result["diff"]["updated"]),
        yanked=len(result["diff"]["yanked"]),
        installed_updates=len(result["installed_updates"]),
    )
    return result


def refresh(name: str | None = None, commit: str | None = None, allow_rollback: bool = False) -> dict:
    """Fetch the recorded ref (or `commit`) of one marketplace or of all of them again and move the pin.

    Returns, per marketplace, `from`/`to` (commits), `changed`, `rollback`, the `diff` of the
    index (`added`, `removed`, `updated` [{id, from, to}], `changed` [{id, from, to} with the
    commit and sha256 of each entry whose origin changed], `yanked`) and `installed_updates`
    (installed plugins from it that have new content). A commit that does not descend from the pinned one
    (going back, rewritten history) only passes with `allow_rollback`. Without `name`, the ones that the
    ceiling does not allow are left out (`skipped: true`) and the error of one marketplace does not stop the
    others: it comes out in `error` in its row, and the name in `failed`. If all the allowed ones
    fail, it is a `ValueError` with the error of each one (the command exits with 1)."""
    if commit is not None and name is None:
        raise _refused(
            "update",
            "commit_needs_marketplace",
            UsageError("--commit in marketplace-update needs --marketplace NAME."),
        )
    if commit is not None:
        with usage_errors():  # `git_source_refused` comes out with the USAGE_ERROR that the CLI returns
            git_source.validate_commit(commit)
    state = read_state()
    if name is not None:
        _record(state, name)
        if not allowed(name):
            raise not_allowed(name, "update")
        return {"marketplaces": [_refresh_one(state, name, commit, allow_rollback)], "failed": []}
    results, failed = [], []
    for current in sorted(state["marketplaces"]):
        if not allowed(current):
            results.append({"name": current, "allowed": False, "skipped": True})
            continue
        try:
            with logs.handled():
                results.append(_refresh_one(state, current, None, allow_rollback))
        except (ValueError, OSError) as exc:
            # A disk that does not write the cache of one marketplace does not stop the others either.
            failed.append(current)
            logs.event(
                _log, logging.WARNING, "marketplace_update_failed", marketplace=current, error=type(exc).__name__
            )
            error = labels.os_message(exc) if isinstance(exc, OSError) else str(exc)
            results.append({"name": current, "allowed": True, "changed": False, "error": error})
    if failed and len(failed) == sum(1 for row in results if row["allowed"]):
        # None of the allowed ones was updated: the command failed, it is not a partial success.
        errors = "; ".join(f"{row['name']}: {row['error']}" for row in results if "error" in row)
        raise _refused(
            "update",
            "all_failed",
            ValueError(f"No marketplace was updated. {errors}"),
            failed=len(failed),
        )
    return {"marketplaces": results, "failed": failed}


def resolve_repo(entry_repo: str, pin: Pin) -> str:
    """`source.repo` of an entry as a git origin: `"."` is the repository of the marketplace itself."""
    return pin.source if entry_repo == SELF_REPO else entry_repo


def _installed():
    """`{id: {"version", "marketplace"}}` of the plugins with a folder in `plugins/`, by plugins.json (runs nothing)."""
    state = loader.read_state()
    root = loader.plugins_root()
    found = {}
    for plugin_id in {*state.get("enabled", {}), *state.get("last_pins", {}), *state.get("sources", {})}:
        if not _paths.strict_is_dir(root / plugin_id):
            continue
        pinned = state.get("enabled", {}).get(plugin_id) or state.get("last_pins", {}).get(plugin_id) or {}
        origin = state.get("sources", {}).get(plugin_id) or {}
        found[plugin_id] = {"version": pinned.get("version"), "marketplace": origin.get("marketplace")}
    return found


def _install_hint(plugin_id, name):
    return _paths.cli_hint("plugins", "--action", "install", "--id", f"{plugin_id}@{name}")


def _matches(needle, entry):
    haystack = [entry["id"], entry["description"] or "", *entry["contributes"]]
    return any(needle in text.casefold() for text in haystack)


def _row(pin, entry, installed):
    return {
        "id": entry["id"],
        "marketplace": pin.name,
        "version": entry["version"],
        "description": entry["description"],
        **tier_view(entry["tier"], official_entry(pin, entry)),
        "contributes": entry["contributes"],
        "yanked": entry["yanked"],
        "deprecated": entry["deprecated"],
        "installed": installed.get(entry["id"]),
        "renamed_to": None,
        "install": None if entry["yanked"] else _install_hint(entry["id"], pin.name),
    }


def _renamed_row(pin, old, new, installed):
    return {
        "id": old,
        "marketplace": pin.name,
        "version": None,
        "description": None,
        **tier_view(None, False),
        "contributes": [],
        "yanked": False,
        "deprecated": None,
        "installed": installed.get(old),
        "renamed_to": new,
        "install": _install_hint(new, pin.name),
    }


def search(query: str, marketplace: str | None = None) -> dict:
    """Search for `query` (case-insensitive) in the `id`, `description` and `contributes`
    of the entries of the cached indexes, never on the network.

    Only marketplaces that the ceiling allows; `marketplace` limits it to one. Results in
    `(id, marketplace)` order, with `installed`, `tier`, `yanked`, `deprecated`, the
    `install` command (none for a withdrawn entry) and, for an old id of
    `renames`, `renamed_to` with the current id. Without `marketplace`, a cache that does not match
    is left out with the reason in `problems`; the others go on."""
    needle = query.strip().casefold() if isinstance(query, str) else ""
    if not needle:
        raise _refused(
            "search",
            "empty_query",
            UsageError("--query is required in plugins --action search (a part of the id or of the description)."),
        )
    problems = []
    if marketplace is not None:
        pin, index = load_index(marketplace)
        if not allowed(pin.name):
            raise not_allowed(pin.name, "search")
        indexes = [(pin, index)]
    else:
        indexes, problems = readable_indexes()
    installed = _installed()
    results = []
    for pin, index in indexes:
        results += [_row(pin, entry, installed) for entry in index["plugins"] if _matches(needle, entry)]
        results += [
            _renamed_row(pin, old, resolve_rename(index, old) or new, installed)
            for old, new in index["renames"].items()
            if needle in old.casefold()
        ]
    results.sort(key=lambda row: (row["id"], row["marketplace"]))
    return {
        "query": query,
        "marketplaces": [pin.name for pin, _ in indexes],
        "results": results,
        "problems": problems,
    }
