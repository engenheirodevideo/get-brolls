"""Hash of a plugin folder, the pin and what `enable`/`install` show about it.

`folder_digest` ties the content that runs to the content that the person reviewed: bytecode and a
symbolic link (content outside the hash) make the folder invalid, the size limits stop the hash before
it costs memory, and the pin keeps the sha256, the per-file map and the resolved roots of
`permissions.paths`. Nothing here reads or writes `plugins.json` (that belongs to `plugin_state`) or loads a plugin.
`loader` reexports the public names, so `loader.folder_digest` and the others still work.
"""

import hashlib
import os
import re
from pathlib import Path
from typing import NamedTuple

from .. import _paths
from ..errors import UsageError
from .files import TOP_LEVEL_VCS, counted_files, resolved_roots
from .files import is_link as _is_link  # `export_folder`/`export_plan` read `loader._is_link`
from .manifest import PERMISSION_KEYS

# Bytecode next to the source: the `import` of a sibling module reads a `.pyc` from
# `__pycache__` (a `.pyc` with an unchecked hash does not even look at the source), so the code
# that runs would no longer be what the person reviewed. A folder with bytecode, or with a
# symbolic link (content outside the hash), is `invalid` and never loads.
BYTECODE_DIRNAME = "__pycache__"
BYTECODE_SUFFIXES = (".pyc", ".pyo")
# VCS folders. Only the TOP-LEVEL `.git` (`files.TOP_LEVEL_VCS`) stays out of the hash.
# Any VCS folder in another place (`vendor/.hg`, a nested `.svn`, a `.git` inside
# a subfolder) makes the plugin invalid (`nested_vcs`), and a top-level `.hg`/`.svn` counts
# in the hash like any file.
VCS_DIRNAMES = frozenset({".git", ".hg", ".svn"})


def nested_vcs(folder):
    """Relative path (text) of the first VCS folder other than the top-level `.git`, or `None`."""
    for current, dirs, _files in os.walk(folder):
        rel = Path(current).relative_to(folder)
        for name in sorted(dirs):
            if name.casefold() in VCS_DIRNAMES and (rel.parts or name != TOP_LEVEL_VCS):
                return (rel / name).as_posix()
        if not rel.parts and TOP_LEVEL_VCS in dirs:
            dirs.remove(TOP_LEVEL_VCS)
    return None


def is_bytecode_name(name, is_dir):
    """`__pycache__` (folder) or `.pyc`/`.pyo` (file), case-insensitive."""
    folded = name.casefold()
    return folded == BYTECODE_DIRNAME if is_dir else folded.endswith(BYTECODE_SUFFIXES)


# The bytecode that the installer compiles (`pip install`, `uv pip install --compile-bytecode`): a top-level
# `__pycache__/` with only `<name>.<tag>[.opt-N].pyc` of a `<name>.py` in the same folder. Only that is tolerated, and
# only in the plugins that ship in the package (the official ones and the examples): it stays out of the hash and
# nothing reads it, because `_import` compiles the source and runs it with `exec` (never `importlib`) and an official
# plugin does not import a sibling module.
INSTALLER_PYC_RE = re.compile(r"(?P<stem>[A-Za-z0-9_]+)\.[a-z]+-?[0-9]+(?:\.opt-[12])?\.pyc")


def installer_bytecode(folder):
    """Relative paths (POSIX) of the top-level `__pycache__` that the installer left: `frozenset()` without
    it; `None` when it does not follow the pattern (a link, a subfolder, another name, a `.pyc` without its
    source): then `content_problem` reports it as always."""
    cache = Path(folder) / BYTECODE_DIRNAME
    if not _paths.strict_lexists(cache):
        return frozenset()
    if _is_link(cache) or not _paths.strict_is_dir(cache):
        return None
    tolerated = {BYTECODE_DIRNAME}
    for item in sorted(cache.iterdir()):
        match = INSTALLER_PYC_RE.fullmatch(item.name)
        if (
            match is None
            or not _paths.strict_is_file(item, follow_symlinks=False)
            or not _paths.strict_is_file(Path(folder) / f"{match['stem']}.py", follow_symlinks=False)
        ):
            return None
        tolerated.add(f"{BYTECODE_DIRNAME}/{item.name}")
    return frozenset(tolerated)


def content_problem(folder, tolerated=frozenset()):
    """`("link" | "bytecode", relative path)` of the first item that makes the folder
    invalid, or `None`. The top-level `.git` is not walked (it is VCS metadata, outside
    the hash); a link with that name still counts as a link. `tolerated` (from
    `installer_bytecode`) is the installer bytecode paths that do not count."""
    for current, dirs, files in os.walk(folder):
        here = Path(current)
        rel = here.relative_to(folder)
        for name in sorted([*dirs, *files]):
            path = here / name
            if _is_link(path):
                return "link", (rel / name).as_posix()
            if is_bytecode_name(name, name in dirs) and (rel / name).as_posix() not in tolerated:
                return "bytecode", (rel / name).as_posix()
        if not rel.parts and TOP_LEVEL_VCS in dirs:
            dirs.remove(TOP_LEVEL_VCS)
    return None


def content_reason(problem, fix):
    """Readable reason of `content_problem`; `fix` says what to do after cleaning the folder."""
    kind, rel = problem
    if kind == "link":
        return (
            f"The plugin has a symbolic link ({rel}); the content it points to stays outside the hash of the pin. "
            f"Copy the real files into the folder and {fix}."
        )
    return (
        f"The plugin has Python bytecode ({rel}); Python can run it in place of the reviewed source. "
        f"Delete the __pycache__ folder (and any loose .pyc/.pyo) from the plugin folder (that is enough) and {fix}."
    )


# Limits of the folder hash: `folder_digest` runs on every command, for each
# enabled plugin. A huge file left in the folder (a plugin that caches next
# to its `__file__`) must not cost its memory/time on every command: past the
# limit, the plugin is suspended with the reason, never a MemoryError that brings the CLI down.
# `install` already refuses more than 200 MB; the total here leaves room for what grows later.
DIGEST_MAX_FILE_BYTES = 200 * 1024 * 1024
DIGEST_MAX_TOTAL_BYTES = 400 * 1024 * 1024
_DIGEST_CHUNK = 1024 * 1024


class DigestLimitError(ValueError):
    """The plugin folder went past a limit of the hash; the message says which one."""


def _size_label(limit):
    return f"{limit // (1024 * 1024)} MB" if limit >= 1024 * 1024 else f"{limit} bytes"


def _hash_file(path, budget, *into):
    """Add `path` to each hash of `into` (and return the bytes read), in chunks of
    1 MB, without going past `DIGEST_MAX_FILE_BYTES` or the `budget` that is left of the total."""
    limit = DIGEST_MAX_FILE_BYTES
    total = 0
    with path.open("rb") as stream:
        while chunk := stream.read(_DIGEST_CHUNK):
            total += len(chunk)
            if total > limit:
                raise DigestLimitError(
                    f"The plugin has a file over the limit of {_size_label(limit)} for checking the content "
                    f"({path.name}). Remove it from the plugin folder (use api.data_dir) and enable the plugin again."
                )
            if total > budget:
                raise DigestLimitError(
                    f"The plugin folder is over the limit of {_size_label(DIGEST_MAX_TOTAL_BYTES)} for checking the "
                    "content. Remove the large files from it (use api.data_dir) and enable the plugin again."
                )
            for hasher in into:
                hasher.update(chunk)
    return total


# Format of the folder hash, stored next to the sha256 in each pin (`digest`). 2 is the framed per-file
# map (`_tree_digest`); a pin without the key is in the old format (`path\0content\0` per file,
# without a size, in which two different trees gave the same hash) and leaves the plugin `suspended`.
DIGEST_FORMAT = 2
DIGEST_FIELD = "digest"
_DIGEST_DOMAIN = b"getbrolls.plugin_folder/2\0"
_NAME_LENGTH_BYTES = 8


def _tree_digest(files):
    """sha256 of the map `{relative POSIX path: sha256 of the file}`, in the given order (that of `counted_files`).

    A domain label and, per file, the size of the path in 8 bytes, the path in UTF-8 and the 32
    bytes of its sha256: each field has a fixed boundary, so two different trees never give the same
    sequence."""
    whole = hashlib.sha256(_DIGEST_DOMAIN)
    for rel, sha in files.items():
        name = rel.encode()
        whole.update(len(name).to_bytes(_NAME_LENGTH_BYTES, "big"))
        whole.update(name)
        whole.update(bytes.fromhex(sha))
    return whole.hexdigest()


def _digests(folder, skip=frozenset()):
    """`(hash of the folder, {path: sha256})` in a single read: the one calculation behind `folder_digest`,
    `file_digests` and `pin_digests`, which therefore never diverge."""
    files = {}
    budget = DIGEST_MAX_TOTAL_BYTES
    for rel, path in counted_files(folder):
        name = rel.as_posix()
        if name in skip:
            continue
        one = hashlib.sha256()
        budget -= _hash_file(path, budget, one)
        files[name] = one.hexdigest()
    return _tree_digest(files), files


def folder_digest(folder, skip=frozenset()):
    """Hash of every file in the folder, except OS junk (`files.JUNK_FILENAMES`), the
    top-level `.git` and the paths in `skip`; the rest counts without exception. A symbolic link and
    bytecode do not even get here: they make the plugin `invalid` before (`content_problem`).

    It is the sha256 of the framed per-file map (`_tree_digest`, format `DIGEST_FORMAT`).
    It reads in chunks, with a limit per file and in total (`DigestLimitError`, a
    `ValueError`, when it goes past): it never loads a whole file into memory."""
    return _digests(folder, skip)[0]


# Official plugins: the bridges to external tools (`plugins/bridges/<id>/`) and the plugins made for
# getbrolls (`plugins/getbrolls/<id>/`); in the wheel, the same relative path under `getbrolls/_data/`. The two
# folders are the same official origin: trust comes from the `folder_digest` in `official_pins.PINS`.
OFFICIAL_DIRS = ("plugins/bridges", "plugins/getbrolls")


def official_digest(folder):
    """The number that `official_pins.PINS` keeps: `folder_digest` without the installer bytecode."""
    return folder_digest(folder, skip=installer_bytecode(folder) or frozenset())


def shipped_bytecode(folder):
    """The installer bytecode tolerated in `folder` when it is data of the package itself (an example in
    `plugins/examples/`); in any other folder, nothing is tolerated."""
    try:
        inside = Path(folder).resolve().is_relative_to(_paths.data_root().resolve())
    except (OSError, ValueError):
        return frozenset()
    return (installer_bytecode(folder) or frozenset()) if inside else frozenset()


def file_digests(folder):
    """sha256 per file, with the same selection and limits as `folder_digest`: the basis of the `update` diff."""
    return _digests(folder)[1]


def pin_digests(folder):
    """`(folder_digest, file_digests)` in a single read: what the pin stores.

    The per-file map (relative POSIX path → sha256) stays next to the pin in
    plugins.json: it is what lets the `enable` of a suspended plugin show what
    changed. Same calculation (`_digests`) as the two functions above."""
    return _digests(folder)


# Limit of the per-file map in the pin: the same as `install` (`materialize.MAX_FILES`). A
# folder copied by hand does not go through that limit; above it the pin keeps only the total
# sha256 (`files_omitted`), otherwise plugins.json, read again on every command, would bloat.
PIN_MAP_MAX_FILES = 2000
# How many file names the `enable` preview lists (the total always comes), as in install.
PREVIEW_FILES_MAX = 50
MAP_OMITTED_NOTE = (
    "Plugin with many files, diff omitted (more than {limit}); check the plugin folder before you confirm."
)


def permissions_diff(before, after):
    """`{from, to}` block of the permissions (all the keys of `PERMISSION_KEYS`): the same as in the diff of
    `update` and of the `enable` of changed content. `before` is `None` when it is not known."""
    return {"from": before, "to": after}


def permissions_added(before, after):
    """`{permissions key: items of `after` that were not in `before`}`, for
    ALL the keys of `PERMISSION_KEYS`. A new folder in
    `paths` counts even when it only widens one that already existed (`~/Media` in place of
    `~/Media/sfx`): what the plugin can now reach changed. A `before` of `None`
    (unknown) counts everything in `after` as new."""
    before = before or {}
    return {key: [item for item in after.get(key, []) if item not in before.get(key, [])] for key in PERMISSION_KEYS}


ROOTS_FIELD = "roots_resolved"


class PinContent(NamedTuple):
    """What the pin stores of the confirmed content: sha256 of the folder, per-file map and
    the resolved roots of `permissions.paths` (`pinned_roots`)."""

    sha: str
    files: dict
    roots: dict


def pinned_roots(manifest):
    """`{permissions.paths entry as written: resolved path}` of the roots that are valid now.

    It goes into the pin (`roots_resolved`), outside the sha256 of the content: at load time, a root
    that now resolves to another place is ignored. An entry that does not resolve,
    or whose path does not fit in UTF-8, is left out (and is ignored at load time). Whoever
    installs or updates calculates this before touching any folder."""
    try:
        pairs, _ignored = resolved_roots(manifest["permissions"].get("paths", []))
    except (OSError, RuntimeError, ValueError):
        return {}
    return {raw: str(resolved) for raw, resolved in pairs if _utf8_text(raw) and _utf8_text(str(resolved))}


def _utf8_text(text):
    """Does `text` fit in UTF-8? A path with bytes outside UTF-8 (Linux) becomes a `str` with
    surrogates that `plugins.json` cannot store: it stays out of the pin (and is ignored at load time)."""
    try:
        text.encode("utf-8")
    except UnicodeEncodeError:
        return False
    return True


def pin_entry(manifest, sha, files, roots=None):
    """Entry of `enabled`/`last_pins`: version, sha256 (and its format, `digest`), approved permissions, the resolved
    roots of `permissions.paths` (`roots`, or calculated now) and the per-file
    map (if it fits the limit). The stored permissions let the `enable` of changed
    content show what they were before."""
    entry = {
        "version": manifest["version"],
        "sha256": sha,
        DIGEST_FIELD: DIGEST_FORMAT,
        "permissions": manifest["permissions"],
        ROOTS_FIELD: pinned_roots(manifest) if roots is None else roots,
    }
    if len(files) > PIN_MAP_MAX_FILES:
        entry["files_omitted"] = True
    else:
        entry["files"] = files
    return entry


def current_format(entry):
    """Was the pin written with today's hash (`digest` equal to `DIGEST_FORMAT`)? Without the key, it is the old one."""
    return entry.get(DIGEST_FIELD) == DIGEST_FORMAT


def _pinned_files(entry):
    """Per-file map stored in the pin, or `None` in an old (or malformed) pin."""
    files = entry.get("files")
    if isinstance(files, dict) and all(isinstance(k, str) and isinstance(v, str) for k, v in files.items()):
        return files
    return None


def files_diff(before, after):
    """`{added, removed, changed}` between two path → sha256 maps."""
    return {
        "added": sorted(set(after) - set(before)),
        "removed": sorted(set(before) - set(after)),
        "changed": sorted(name for name in set(before) & set(after) if before[name] != after[name]),
    }


def check_expect(expect, sha):
    """`--yes` alone is not enough: the sha256 shown in the preview (of the content
    already materialized, not of a loose manifest) must be given again, or
    the person may be confirming content other than what they saw."""
    if not expect:
        raise UsageError("--yes needs --expect SHA256. Run the preview (without --yes) again and check the value.")
    if expect != sha:
        raise ValueError(
            "The sha256 in --expect does not match the content now: the value was copied wrong, or the origin "
            "changed after the preview. Run the preview again (without --yes) and confirm with its sha256."
        )
