"""Bring a plugin to a staging folder: copy the local folder or materialize the tree of a git commit.

A git repository is never checked out: a normal clone would fill the working tree through content
filters (`clean`/`smudge`, for example a `filter.lfs.smudge` or any filter named in `.gitattributes`), which
is third-party code running before any `--yes`. Instead, this module clones with `--no-checkout` and
materializes the tree itself, one blob at a time, straight from `git ls-tree`/`git cat-file blob` (which never
apply a filter), refusing any entry that is not a regular file (symbolic link, submodule), a name outside NFC,
a Git LFS pointer, bytecode, a nested VCS folder, a name that collides or that Windows would change, and what
goes over the limits of files and bytes. No plugin code runs here: only the manifest is read.
"""

import json
import shutil
import unicodedata
from pathlib import Path

from .. import effects, logs, runtime
from . import git_source, loader
from .files import JUNK_FILENAMES, LFS_POINTER_MAX_BYTES, RESERVED_STEMS, counted_files, is_lfs_pointer
from .manifest import MANIFEST_MAX_BYTES, MANIFEST_NAME, compatibility_problem, read_manifest
from .staging import _new_install_staging_name

_log = logs.get("sdk")


def _refused(reason, exc):
    """Log the refusal of the content (`plugin_content_refused`, with `reason` and `error_code`) and return `exc`.

    Only the reason: the path, the file name and the text of the message never go to the log.
    """
    return logs.refusal(_log, "plugin_content_refused", exc, reason=reason)


# Copy of a local folder: without top-level VCS metadata (a nested VCS is refused before that,
# in `_refuse_nested_vcs`) and without OS junk (`files.JUNK_FILENAMES`), which stays out
# of the hash. Bytecode and symbolic links are not ignored: they are refused.
_COPY_IGNORED = (".git", ".hg", ".svn", *sorted(JUNK_FILENAMES))


def _copy_ignore(directory, names):
    """`ignore=` of `shutil.copytree`: the names in `_COPY_IGNORED` (top-level VCS and OS junk)."""
    return shutil.ignore_patterns(*_COPY_IGNORED)(directory, names)


# Materialized size accepted without extra confirmation: besides a symbolic link or a
# submodule, refused separately, a gigantic plugin (bloated git history, wrong local
# folder) costs too much to copy/read blindly.
# Module level (not a parameter default) on purpose: the test swaps the value with
# `patch.object(materialize, "MAX_FILES", N)`, and the function has to see that
# right away, not a default already resolved at definition time.
MAX_FILES = 2000
MAX_BYTES = 200 * 1024 * 1024

# An entry of `git ls-tree` that is not a regular file: 120000 is a symbolic link
# (the target may point outside the plugin folder), 160000 is a gitlink/submodule
# (it points to another repository; it is not content to materialize here).
_REFUSED_TREE_MODES = {"120000": "a symbolic link", "160000": "a submodule (gitlink)"}
_ALLOWED_TREE_MODES = {"100644", "100755"}


def _run_git(args, cwd=None, ssh=False, binary=False):
    return git_source.run_git(args, cwd=cwd, ssh=ssh, binary=binary)


def _git(args, cwd=None, ssh=False):
    return git_source.git_text(args, cwd=cwd, ssh=ssh)


def _git_blob(dest, sha):
    """Raw content of the blob `sha`, straight from the object database: `cat-file` never
    applies a `clean`/`smudge` filter (unlike a `checkout`)."""
    return _run_git(["cat-file", "blob", sha], cwd=dest, binary=True)


def _refuse_links_and_bytecode(folder, tolerated=frozenset()):
    """A symbolic link or an NTFS junction (content outside the hash) and
    bytecode (it runs in place of the reviewed source) never go into `plugins/`: the loader would
    mark the folder `invalid`. `tolerated`: the installer's bytecode in an example of the package."""
    problem = loader.content_problem(folder, tolerated)
    if problem is not None:
        raise _refused(problem[0], ValueError(loader.content_reason(problem, "run the preview again")))


def _tree_entries(dest, treeish):
    """(mode, sha, path, size) of each entry of `git ls-tree -r -l <treeish>`, which
    includes every blob, recursively, and the submodule entries (which `-r` does not
    expand). `-l` brings the declared size of the object (`-` for a submodule), so the
    size can be checked BEFORE asking for the content (`cat-file blob`): a giant blob
    is never read just to find out that it is over the limit."""
    raw = _git(["ls-tree", "-r", "-l", "-z", treeish], cwd=dest)
    for record in raw.split("\0"):
        if not record:
            continue
        meta, _, path = record.partition("\t")
        mode, _kind, sha, size_text = meta.split()
        try:
            size = int(size_text)
        except ValueError:
            size = None
        yield mode, sha, path, size


# 8.3 short names that NTFS may resolve as an alias of a VCS folder.
_VCS_SHORT_ALIASES = frozenset({"git~1", "hg~1", "svn~1"})


def _refuse_non_nfc(path, where):
    """A file name outside the NFC form (for example, a decomposed accent, common in a folder
    created on HFS+) or that was not UTF-8 (it becomes U+FFFD when read) is refused: the
    same name would become different bytes on another system, and the sha256 of the pin
    would no longer be the same on macOS, Linux and Windows."""
    if "\ufffd" in path or not unicodedata.is_normalized("NFC", path):
        raise _refused(
            "non_nfc",
            ValueError(f"File name not in the Unicode NFC form (or not in UTF-8) {where}: {path!r}. Rename the file."),
        )


def _refuse_lfs_pointer(path, content):
    if is_lfs_pointer(content, len(content)):
        raise _refused(
            "lfs_pointer",
            ValueError(
                f"The plugin has a Git LFS pointer at {path!r}, not the real file, and install does not run Git LFS. "
                "Commit the file without LFS (or remove it from the plugin)."
            ),
        )


def _refuse_git_path_component(path):
    """Refuse any entry whose path has a VCS component (`.git`,
    `.hg` or `.svn`) in any letter case; with extra period(s)/space(s) at the
    end (`.git.`, `.hg `, `.SVN. `), because Windows removes a period and a space at the
    end of the name when it writes to disk, so these variants become the real folder
    without matching an exact comparison; or the 8.3 short name (`GIT~1`, `HG~1`,
    `SVN~1`), which NTFS may resolve as an alias. It also refuses `:` and `\\` in
    any component: `:` opens an NTFS alternate stream (`.git::$INDEX_ALLOCATION`)
    and `\\` becomes a folder separator on Windows. `.hg`/`.svn` materialized from a
    git history would stay out of the hash of the pin; none of them is plugin
    content: at best it is junk, at worst it is planted metadata that another
    tool would treat as special later on."""
    _refuse_non_nfc(path, "in the git history")
    for part in path.split("/"):
        if ":" in part or "\\" in part:
            raise _refused(
                "path_chars", ValueError(f"A path with ':' or '\\' in the git history is not accepted: {path!r}.")
            )
        folded = part.casefold()
        if folded.rstrip(". ") in loader.VCS_DIRNAMES or folded in _VCS_SHORT_ALIASES:
            raise _refused(
                "vcs_path",
                ValueError(
                    f"A path cannot have a version control component (.git, .hg, .svn) in the git history: {path!r}."
                ),
            )


def _refuse_bytecode_path(path):
    parts = path.split("/")
    if any(loader.is_bytecode_name(part, True) for part in parts[:-1]) or loader.is_bytecode_name(parts[-1], False):
        raise _refused(
            "bytecode",
            ValueError(
                f"The plugin has Python bytecode ({path!r}) in the git history; Python can run it in place of the "
                "reviewed source. Remove __pycache__/.pyc/.pyo from the repository."
            ),
        )


def _is_junk(path):
    return path.rsplit("/", 1)[-1] in JUNK_FILENAMES


def _refuse_oversized_blob(path, size):
    if size is not None and size > MAX_BYTES:
        raise _refused(
            "oversized_blob",
            ValueError(
                f"The plugin has a file of more than {MAX_BYTES // (1024 * 1024)} MB ({path!r}), so it was refused."
            ),
        )


def _casefold_path(path):
    """The collision key of `path`: each component without letter case and without the period
    or space at the end, which Windows removes when it writes (`plugin.py.` becomes `plugin.py`)."""
    return "/".join(part.casefold().rstrip(". ") for part in path.split("/"))


def _refuse_windows_name(path):
    """A component that Windows does not write with the same name is refused, in a file or a folder:
    a reserved name (`CON`, `aux.txt`, `Nul.json`, `CONIN$`, `COM¹`: the stem before the
    first period, in any letter case) does not become a file there, and a period or space at the end
    (`README.md.`) disappears on write. The plugin would arrive different from what the preview
    showed, and the sha256 of the content would change only on Windows."""
    for part in path.split("/"):
        if part.split(".", 1)[0].rstrip(" ").upper() in RESERVED_STEMS:
            raise _refused(
                "reserved_name",
                ValueError(
                    f"The plugin has a name reserved by Windows ({path!r}: CON, PRN, AUX, NUL, CONIN$, CONOUT$, "
                    "COM0-9 or LPT0-9, also with ¹ ² ³, with or without an extension). Rename the file or the folder."
                ),
            )
        if part.endswith((".", " ")):
            raise _refused(
                "trailing_dot",
                ValueError(
                    f"The plugin has a name with a period or a space at the end ({path!r}), which Windows removes when "
                    "it writes the file: there the plugin would arrive with another name. Rename the file or the "
                    "folder."
                ),
            )


def _refuse_tree_collisions(paths):
    """Detect, only from the list of paths (from `git ls-tree` or from the plain folder) and never
    from the destination disk, two entries that would collide in a file system that
    does not tell uppercase from lowercase or that removes a period/space at the end of a
    name (Windows): file x file (`plugin.py` and `Plugin.py`, `plugin.py` and
    `plugin.py.`) or file x folder (`Config` and `config/extra.py`). After the collision
    check (which names both paths), it refuses the name that Windows does not write the same
    (`_refuse_windows_name`). It runs BEFORE
    any write and does not depend on whether the real disk tells letter case apart:
    a case-sensitive disk (common in Linux CI) would materialize both entries
    with no error at all, hiding the problem until another tool
    (a real `git checkout`, Windows, a zip/tar that someone opens later)
    treated the two paths as the same one."""
    seen_files = {}
    seen_dir_prefixes = {}
    for path in paths:
        folded = _casefold_path(path)
        if folded in seen_files:
            raise _refused(
                "path_collision",
                ValueError(
                    f"Paths of the plugin collide (uppercase/lowercase, or a period/space at the end): "
                    f"{seen_files[folded]!r} and {path!r}."
                ),
            )
        if folded in seen_dir_prefixes:
            raise _refused(
                "path_collision",
                ValueError(f"Paths of the plugin collide (file x folder): {seen_dir_prefixes[folded]!r} and {path!r}."),
            )
        parts = folded.split("/")
        for i in range(1, len(parts)):
            prefix = "/".join(parts[:i])
            if prefix in seen_files:
                raise _refused(
                    "path_collision",
                    ValueError(f"Paths of the plugin collide (folder x file): {seen_files[prefix]!r} and {path!r}."),
                )
            seen_dir_prefixes.setdefault(prefix, path)
        seen_files[folded] = path
        _refuse_windows_name(path)


def _write_tree_entry(dest, root, path, mode, content):
    """Write `content` to `dest/path`. `_refuse_tree_collisions` already refused
    any letter case collision before this point; this
    `try/except` is only defense in depth for any other `OSError` of the file
    system (full disk, permission), converted into a `ValueError` with the
    path and the reason instead of letting the raw traceback leak."""
    target = (dest / path).resolve()
    if root not in target.parents:
        raise _refused("outside_folder", ValueError(f"Path outside the plugin folder in the git history: {path!r}."))
    try:
        effects.mkdir(target.parent, parents=True, exist_ok=True)
        effects.write_bytes(target, content)
        if mode == "100755":
            target.chmod(target.stat().st_mode | 0o111)
    except OSError as exc:
        raise _refused(
            "write_failed", ValueError(f"Could not write {path!r} from the git history ({type(exc).__name__}).")
        ) from exc


def _materialize_tree(clone, dest, treeish, paths_only=None):
    """Write the content of `treeish` of `clone` (only the object database, no checkout) to `dest`
    (a staging folder SEPARATE from the clone, so no entry of the tree can
    reach the clone's `.git`), one blob at a time, without ever going
    through a `checkout`, and therefore without filter/smudge/hook. It refuses any
    mode that is not a regular file, any path with a VCS component or with
    `:`/`\\`, and any blob (even in the early pass) larger than `MAX_BYTES`, all
    of that BEFORE asking for the content of the blob. In the full pass (`paths_only=None`)
    it also limits the total of files/bytes to `MAX_FILES`/`MAX_BYTES`.

    `paths_only`, when given, materializes only those exact paths. It is used by the
    early validation of the manifest, which does not go through the limit on the total (they
    are at most two small files: the manifest and the `entry`), but goes through the per-blob
    limit like any other entry."""
    effects.mkdir(dest, exist_ok=True)
    root = dest.resolve()
    # OS junk (`.DS_Store`...) stays out of the hash and of the preview list: it is never
    # written, otherwise the file that runs could change without changing the sha256.
    entries = [
        entry
        for entry in _tree_entries(clone, treeish)
        if (paths_only is None or entry[2] in paths_only) and not _is_junk(entry[2])
    ]
    _refuse_tree_collisions(path for _mode, _sha, path, _size in entries)
    total_files = 0
    total_bytes = 0
    for mode, sha, path, size in entries:
        if mode not in _ALLOWED_TREE_MODES:
            reason = _REFUSED_TREE_MODES.get(mode, f"an entry of mode {mode}")
            raise _refused(
                "submodule" if mode == "160000" else "link" if mode == "120000" else "tree_mode",
                ValueError(f"The plugin has {reason} at {path!r} in the git history; that is not accepted."),
            )
        _refuse_git_path_component(path)
        _refuse_bytecode_path(path)
        _refuse_oversized_blob(path, size)
        if paths_only is None:
            total_files += 1
            if total_files > MAX_FILES:
                raise _refused(
                    "too_many_files", ValueError(f"The plugin has more than {MAX_FILES} files, so it was refused.")
                )
            total_bytes += size or 0
            if total_bytes > MAX_BYTES:
                raise _refused(
                    "too_large",
                    ValueError(f"The plugin is over the limit of {MAX_BYTES // (1024 * 1024)} MB, so it was refused."),
                )
        content = _git_blob(clone, sha)
        _refuse_lfs_pointer(path, content)
        _write_tree_entry(dest, root, path, mode, content)


def _peek_entry_name(dest):
    """Name of the `entry` file of the manifest already materialized in `dest`, only to
    know which other file to bring early along with it: `read_manifest` requires the
    `entry` to be on disk, so validating the manifest alone would always fail.
    This is not real validation (that is `_checked_manifest`/`read_manifest`
    right after): an unreadable manifest here only means that the `entry` cannot
    be brought early, and the real validation fails the right way afterwards."""
    try:
        path = dest / MANIFEST_NAME
        if path.stat().st_size > MANIFEST_MAX_BYTES:
            return None
        raw = json.loads(path.read_text(encoding="utf-8-sig"))
    # lenient: optional entry preview: the real manifest check right after raises
    except (OSError, UnicodeDecodeError, ValueError, RecursionError, MemoryError):
        return None
    entry = raw.get("entry") if isinstance(raw, dict) else None
    return entry if isinstance(entry, str) else None


def _validate_manifest_early(clone, dest, treeish, compat=True):
    """Materialize and validate the manifest (and the `entry` that it declares) before
    bringing the rest of the tree, which may be large; fail early, without spending
    time/disk on an incompatible or invalid plugin."""
    _materialize_tree(clone, dest, treeish, paths_only={MANIFEST_NAME})
    entry = _peek_entry_name(dest)
    if entry:
        _materialize_tree(clone, dest, treeish, paths_only={MANIFEST_NAME, entry})
    _checked_manifest(dest, compat)


def _from_git(spec, dest, compat=True):
    """Fetch the commit of `spec` into a staging folder of its own (no checkout),
    materialize the tree (of `spec.subdir`, when there is one) in `dest` (another folder) and
    delete the clone; return the commit."""
    clone = dest.with_name(_new_install_staging_name())
    try:
        commit = git_source.fetch(spec, clone)
        treeish = _subdir_tree(clone, commit, spec.subdir)
        _validate_manifest_early(clone, dest, treeish, compat)
        _materialize_tree(clone, dest, treeish)
    finally:
        runtime.force_rmtree(clone)
    _refuse_links_and_bytecode(dest)
    return commit


def _refuse_nested_vcs(folder):
    """A VCS folder (`.git`, `.hg`, `.svn`) below the top of the plugin folder is
    refused: the hash of the pin leaves out only the top-level `.git`, and a nested folder
    like that would be content that the plugin reads/runs without being metadata of anything."""
    nested = loader.nested_vcs(folder)
    if nested is not None:
        raise _refused(
            "nested_vcs",
            ValueError(f"The plugin has a nested version control folder ({nested}). Remove it before you install."),
        )


def _guard_folder_cap(folder):
    """Tree limit before copying, on the plain folder path: the same selection as `folder_digest`
    (`files.counted_files`), so what counts here is exactly what would be
    materialized by `shutil.copytree` with `_copy_ignore`. As on the git path, it also
    refuses a name outside NFC and a Git LFS pointer."""
    total_bytes = 0
    for total_files, (rel, path) in enumerate(counted_files(folder), start=1):
        if total_files > MAX_FILES:
            raise _refused(
                "too_many_files", ValueError(f"The plugin has more than {MAX_FILES} files, so it was refused.")
            )
        _refuse_non_nfc(rel.as_posix(), "in the folder")
        size = path.stat().st_size
        total_bytes += size
        if total_bytes > MAX_BYTES:
            raise _refused(
                "too_large",
                ValueError(f"The plugin is over the limit of {MAX_BYTES // (1024 * 1024)} MB, so it was refused."),
            )
        if size <= LFS_POINTER_MAX_BYTES:
            _refuse_lfs_pointer(rel.as_posix(), path.read_bytes())


def _subdir_tree(clone, commit, subdir):
    """`<commit>:<subdir>` checked as a folder (`tree`) at the commit; without `subdir`, the commit itself."""
    if not subdir:
        return commit
    entry = git_source.tree_entry(clone, commit, subdir)
    if entry is None:
        raise _refused("subdir_missing", ValueError(f"--subdir {subdir!r} does not exist at the commit {commit[:12]}."))
    if entry[1] != "tree" or entry[0] != "040000":
        raise _refused(
            "subdir_not_folder",
            ValueError(
                f"--subdir {subdir!r} is not a folder at the commit {commit[:12]}. Point it to the plugin folder."
            ),
        )
    return f"{commit}:{subdir}"


def local_repository_warning(commit, ref):
    """Warning of the preview when the origin is a local folder that is a git repository."""
    return (
        f"The folder is a git repository: the commit {commit[:12]} ({ref or 'HEAD'}) is what goes in, not the "
        "working tree. What was not committed is left out."
    )


def _copy_folder(folder, dest, compat=True):
    """Copy the plain folder `folder` to `dest`, with the same refusals as the git path. The bytecode that the
    installer compiled in an example of the package (`loader.shipped_bytecode`) is not copied."""
    _checked_manifest(folder, compat)
    _refuse_nested_vcs(folder)
    shipped = loader.shipped_bytecode(folder)
    _refuse_links_and_bytecode(folder, shipped)
    _guard_folder_cap(folder)
    _refuse_tree_collisions(rel.as_posix() for rel, _path in counted_files(folder) if rel.as_posix() not in shipped)
    ignored = _copy_ignore if not shipped else shutil.ignore_patterns(*_COPY_IGNORED, loader.BYTECODE_DIRNAME)
    try:
        effects.copytree(folder, dest, symlinks=True, ignore=ignored)
    except OSError as exc:
        raise _refused("copy_failed", ValueError(f"Could not copy the plugin folder ({type(exc).__name__}).")) from exc
    _refuse_links_and_bytecode(dest)


def _materialize(spec, dest, compat=True):
    """Bring `spec` (`git_source.Source`) to `dest` (which does not exist) and return
    `(origin, warnings)`; the origin is what `plugins.json` keeps in `sources`.

    A repository (a folder with `.git` or a URL) is never checked out (see the docstring of
    the module); a plain folder with a link or bytecode is refused, and the copy (links
    copied as links, `symlinks=True`, without `.git` or OS junk) is checked
    again: checking the materialized result, not only the origin,
    closes the race between "look" and "copy"."""
    if isinstance(spec, git_source.FolderSource):
        _copy_folder(Path(spec.path), dest, compat)
        return {"source": spec.path, "commit": None}, []
    commit = _from_git(spec, dest, compat)
    # Only for a local folder without --commit: whoever pinned the commit (or the index) already knows what goes in.
    plain_local = not git_source.is_remote(spec.repo) and spec.commit is None
    warnings = [local_repository_warning(commit, spec.ref)] if plain_local else []
    # Pinned commit AND a given ref: the commit must be the tip of that ref, otherwise it may come from a fork.
    tip = git_source.tip_warning(spec, commit) if spec.commit is not None else None
    if tip:
        warnings.append(tip)
    return {"source": spec.repo, "commit": commit, "ref": spec.ref, "subdir": spec.subdir}, warnings


def _checked_manifest(folder, compat=True):
    """Manifest of `folder`; with `compat`, also compatible with this installation."""
    manifest = read_manifest(folder, require_folder_match=False)
    problem = compatibility_problem(manifest) if compat else None
    if problem:
        raise ValueError(f"Plugin {manifest['id']}: {problem}")
    return manifest


def fetch_file(source, path, max_bytes):
    """`(commit, bytes)` of the file `path` (relative to `source.subdir`, when there is one) at the
    commit of `source`, without a checkout: it refuses what is not a regular file and what
    goes over `max_bytes` before reading the content."""
    if not isinstance(source, git_source.GitSource):
        raise _refused("not_git", ValueError("fetch_file only reads from a git repository."))
    git_source.validate_repo_path(path, "path")
    full = f"{source.subdir}/{path}" if source.subdir else path
    tmp = Path(effects.mkdtemp(prefix="gb-fetch-"))
    try:
        clone = tmp / "clone"
        commit = git_source.fetch(source, clone)
        entry = git_source.tree_entry(clone, commit, full)
        if entry is None or entry[0] not in _ALLOWED_TREE_MODES:
            raise _refused(
                "not_regular_file", ValueError(f"{full!r} is not a regular file at the commit {commit[:12]}.")
            )
        if entry[3] is None or entry[3] > max_bytes:
            raise _refused(
                "file_too_large",
                ValueError(
                    f"{full!r} is over the limit of {max_bytes} bytes at the commit {commit[:12]}, so it was refused."
                ),
            )
        return commit, _git_blob(clone, entry[2])
    finally:
        runtime.force_rmtree(tmp)
