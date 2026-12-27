"""Sweep of `entrega/`: deletes only what the generator wrote and is no longer in the plan.

Separate from `delivery` so that one module alone holds what decides "this is ours": the names
that the generator uses (and the `.part` of a copy that did not finish), the symlink that points
to a clip folder of the project, the physical confinement inside `entrega/` before any
`unlink`/`rmdir` and, for media, the proof that the file is still a clip of `brolls/` (same
inode or same bytes): a copy that the person edited is never deleted, and its `ORIGEM.md`
stays next to it.
"""

import logging
import os
import re
import stat
from collections import namedtuple
from pathlib import Path

from . import effects, labels, logs
from ._paths import plain_name, strict_is_dir
from .runtime import record_warning

log = logs.get("delivery")

# Derived folder, at the project root: next to `brolls/`, never inside it.
DELIVERY_DIR = "entrega"
INDEX = "README.md"
# Only what the generator writes can be deleted when it becomes an orphan.
GENERATED = re.compile(r"^(ORIGEM(-\d+)?\.md|contact-sheet(-\d+)?\.[a-z0-9]+)$")
SHEET_NAME = re.compile(r"^contact-sheet(-\d+)?\.[a-z0-9]+$")
# The number of the beat: two digits up to 99, three from 100 to 999. Never four: `2026-notes` belongs to the person.
BEAT_DIR_RE = re.compile(r"^(?:\d{2}|[1-9]\d{2})-[a-z0-9-]*$")
# Leftover of a copy through `<destination>.part` that a forced kill (or a power cut)
# did not let finish: it is never the person's work and never the whole file.
PART_SUFFIX = ".part"
# Only on Windows does a link have its own read-only attribute that blocks `unlink`; on POSIX its mode does not count.
LINK_ATTRIBUTES = os.name == "nt"


def thaw_unlink(path):
    """Delete what this generator froze, on Windows too.

    `_freeze` takes away the write bit; on Windows that becomes the read-only attribute
    and `unlink` raises `PermissionError`. Giving write access back first is the only way for
    `deliver` to generate `entrega/` again after a beat is renamed.
    """
    path = Path(path)
    with effects.op("fs.unlink", path) as first:
        try:
            path.unlink()
            return
        except PermissionError:
            # Read-only (Windows): this attempt fails as expected and the one below, thawed, deletes.
            first.skip(fallback="eacces")
    with effects.op("fs.unlink", path):
        # `chmod` follows the link: on a link, it would give write access back to the clip in `brolls/` and nobody
        # would take it away again. The link itself is thawed (`_thaw_link`), without reaching the clip.
        # lenient: link test of the path being thawed; a stat failure falls to the chmod/unlink below
        if not path.is_symlink():
            path.chmod(stat.S_IWRITE | stat.S_IREAD)
        elif LINK_ATTRIBUTES:
            _thaw_link(path)
        path.unlink()


def _thaw_link(path):
    """Take the read-only attribute off the link itself on Windows, without following it to the clip in `brolls/`.

    On Windows before 3.13, `chmod` acts on the link itself (that is how `_freeze` left it read-only, and the
    attribute blocks `unlink`); from 3.13 on it follows the link, and `follow_symlinks=False` keeps it on the link.
    """
    if os.chmod in os.supports_follow_symlinks:
        path.chmod(stat.S_IWRITE | stat.S_IREAD, follow_symlinks=False)
    else:
        path.chmod(stat.S_IWRITE | stat.S_IREAD)


def unlink_keeping_mode(dest, src):
    """Delete the name `dest`, of the same inode as `src`, without unlocking the clip.

    On Windows, `unlink` of a read-only file fails and `thaw_unlink` gives write access back
    to the inode before it deletes, and that inode is the one of the clip in `brolls/`. The mode
    of the clip goes back to what it was; without that, the clip would no longer be frozen and `export`
    would start to clone it instead of linking it. It also goes back when `unlink` fails again after the
    thaw (the editor holds the file open) or a Ctrl+C lands in the middle: the name that stayed
    in `entrega/` is the same inode, and nothing may leave it editable.
    """
    try:
        mode = stat.S_IMODE(src.stat().st_mode)
    # lenient: mode to restore after a thaw is optional: without it the sweep restores nothing
    except OSError:
        mode = None
    try:
        thaw_unlink(dest)
    finally:
        if mode is not None:
            _restore_mode(src, mode)


def _restore_mode(src, mode):
    """Give `mode` back to `src` if it changed; a failure becomes a warning, never the exception of the caller."""
    try:
        if stat.S_IMODE(src.stat().st_mode) != mode:
            src.chmod(mode)
    except OSError as exc:
        record_warning(
            "DELIVERY_FREEZE_FAILED",
            f"Could not make {labels.shown(src)} read-only again ({labels.reason(exc)}): the collected clip "
            "stayed editable.",
        )


def _symlink_targets_brolls(path, brolls_root):
    """A symlink is only ours when it points to a clip inside the `brolls/` of this project.

    `brolls_root` is a folder or a list of them: in layout 1 the clip lives in `broll/`,
    a sibling of `brolls/`, and the link to it is also from the generator. A link that the person
    created (to their own media, a shortcut, another folder) does not match this and must not be
    treated as an orphan of the generator.
    """
    roots = (brolls_root,) if isinstance(brolls_root, (str, Path)) else tuple(brolls_root or ())
    try:
        target = path.resolve()
        reals = [Path(root).resolve() for root in roots]
    except OSError:
        return False
    return any(target == real or real in target.parents for real in reals)


def media_tail(name, folder):
    """The `-N` of a generated media file (`<beat folder>[-N].<ext>`): `""` for the first, `None` if it is not media."""
    if not BEAT_DIR_RE.match(folder):
        return None
    found = re.fullmatch(re.escape(folder) + r"(-\d+)?\.[A-Za-z0-9]+", name)
    return None if found is None else found.group(1) or ""


def _ours(rel, path, owned, brolls_root):
    """Only what this generator wrote is an orphan; the rest belongs to the person and stays.

    Three signatures are recognized: a path that the manifest itself records in
    `c["delivery"]`, the names that the generator uses (`README.md`, `ORIGEM*.md`,
    `contact-sheet*.*` and the media, which repeats the name of the beat folder, also with the
    `.part` of an interrupted copy) and, only when the name already matched one of these
    signatures, a symlink that resolves to inside `brolls/`. A note, or a link, that the
    person left inside the folder matches none of this and is preserved.
    """
    if rel in owned or rel == INDEX:
        return True
    name = path.name.removesuffix(PART_SUFFIX)
    name_matches = bool(GENERATED.match(name)) or media_tail(name, path.parent.name) is not None
    if not name_matches:
        return False
    # lenient: link test of a swept entry, which the sweep already stat'ed with strict_is_dir
    if path.is_symlink():
        return _symlink_targets_brolls(path, brolls_root)
    return True


def delivered_name(c):
    """`<beat folder>/<file>`: where the record of `c` says that its media is inside `entrega/`; otherwise `None`.

    Only the shape that `deliver` writes counts: a record that leads anywhere else (a manifest written by hand, or that
    came with the folder of another person) names nothing that may be read, kept or removed.
    """
    record = c.get("delivery")
    value = record.get("path") if isinstance(record, dict) else None
    top, _, rel = value.partition("/") if isinstance(value, str) else ("", "", "")
    folder, _, name = rel.partition("/")
    return rel if top == DELIVERY_DIR and plain_name(folder) and plain_name(name) else None


def confined(path, real_root):
    """Deleting is only safe when the real location of `path` is inside `real_root`.

    `entrega/` itself was already refused as a symlink in `build_delivery`, but a beat folder
    turned into a link by hand could still take `rglob` out of the project: this
    check confirms the physical path before any `unlink`/`rmdir`.
    """
    try:
        parent_real = path.parent.resolve()
    except OSError:
        return False
    return parent_real == real_root or real_root in parent_real.parents


class Pristine:
    # A predicate with a cache: it only reads the disk when there is something to check.
    """Say whether a file in `entrega/` is still one of the collected files (`sources`).

    Same inode (hardlink) or same bytes (sha256) as one of them: deleting loses
    nothing, the original is still in `brolls/`. `sources` is only walked on the first
    question (it can be a generator that lists the clip folders), and the sha of each original
    is only computed when the size matches, and only once. The sweep asks about the
    orphans; `deliver`, about the planned file that is still from another revision.
    """

    def __init__(self, sources):
        self._sources = sources or ()
        self._stats = None
        self._digests = {}

    def _known(self):
        if self._stats is None:
            self._stats = []
            for path in dict.fromkeys(Path(p) for p in self._sources):
                try:
                    self._stats.append((path, path.stat()))
                # lenient: a source it cannot stat is not offered as pristine, so its mirror is kept
                except OSError:
                    continue
        return self._stats

    def _digest_of(self, path):
        from .ledger import digest

        if path not in self._digests:
            self._digests[path] = digest(path)
        return self._digests[path]

    def __call__(self, path):
        return self.match(path) is not None

    def match(self, path):
        """`(original, same_inode)` of the collected file that `path` still is; otherwise `None`."""
        from .ledger import digest

        try:
            info = path.stat()
            known = self._known()
            for source, other in known:
                if os.path.samestat(info, other):
                    return source, True
            same_size = [source for source, other in known if other.st_size == info.st_size]
            if not same_size:
                return None
            mine = digest(path)
            return next(((source, False) for source in same_size if mine == self._digest_of(source)), None)
        # lenient: without reading the file there is no proof it is ours: kept, never removed
        except OSError:
            # Without being able to read it, there is no proof that it is ours: it stays.
            return None


# `linked`: {path: clip} of the media outside the plan that is still a hardlink of a clip in `brolls/`.
# `known_sheet(path)`: is it a contact sheet that `deliver` left there?
_SweepContext = namedtuple(
    "_SweepContext", "expected dry_run owned brolls_root real_root pristine known_sheet linked gone"
)


def _is_empty(path, rel, ctx):
    """The folder is empty, or will be: a dry run removes nothing, so what it already marked as gone counts."""
    if not ctx.dry_run:
        return not any(path.iterdir())
    return all(f"{rel}/{child.name}" in ctx.gone for child in path.iterdir())


def _sweep_empty_directory(path, rel, ctx):
    """One orphaned-beat-directory candidate for `_sweep`: `"removed"`, `"kept"`, or
    `None` (not a candidate at all — same gate `_sweep` used to apply inline).

    A symlinked "directory" needs its own removal path: `rmdir` on a symlink to an
    empty directory raises `NotADirectoryError` on POSIX, and blindly removing it
    could take someone else's folder with it. It is only `unlink()`'d (never
    `rmdir()`'d) when the same rules that already cover a symlinked FILE — `_ours`
    and `_symlink_targets_brolls` — recognize it as this generator's own; otherwise
    it is foreign and stays. A real empty directory that fails to `rmdir`
    (permissions, a race) is left in place and reported as a warning, never an
    aborted delivery.
    """
    if not (
        BEAT_DIR_RE.match(path.name)
        and _is_empty(path, rel, ctx)
        and rel not in ctx.expected
        and confined(path, ctx.real_root)
    ):
        return None
    # lenient: link test of a swept entry, which the sweep already stat'ed with strict_is_dir
    if path.is_symlink():
        if not _ours(rel, path, ctx.owned, ctx.brolls_root):
            return "kept"
        if not ctx.dry_run:
            thaw_unlink(path)
        return "removed"
    if not ctx.dry_run:
        try:
            effects.rmdir(path)
        except OSError as exc:
            record_warning(
                "DELIVERY_SWEEP_RMDIR_FAILED",
                f"Could not delete the empty folder {labels.shown(path)} ({labels.reason(exc)}); "
                "it is still in entrega/.",
            )
            return None
    return "removed"


def _mirrors_a_clip(rel, path, owned):
    """Delivered media (a plain file, not a link): mirrors a clip in `brolls/` and only goes if it is still equal to it.

    `ORIGEM.md` is a derived file that the generator makes again: it goes by name. The contact sheet goes
    when it is one that `deliver` left (`_edited_sheet`).
    """
    # lenient: link test of a swept entry, which the sweep already stat'ed with strict_is_dir
    if path.is_symlink():
        return False
    return rel in owned or media_tail(path.name, path.parent.name) is not None


def _edited_sheet(path, ctx):
    """A contact sheet that is not one that `deliver` left: the notes of the person on it stay, as in the plan."""
    # lenient: link test of a swept entry; a link that is ours leads to the preview itself
    if ctx.known_sheet is None or not SHEET_NAME.match(path.name) or path.is_symlink():
        return False
    try:
        return not ctx.known_sheet(path)
    except OSError:
        # A sheet that cannot be read is not proved to be ours: kept, never removed.
        return True


def _verdict(path, rel, ctx):
    """A file outside the plan, reading only: `"remove"`, `"kept"` (the person's) or `"edited"` (ours, but changed)."""
    if not (_ours(rel, path, ctx.owned, ctx.brolls_root) and confined(path, ctx.real_root)):
        return "kept"
    if path.name.endswith(PART_SUFFIX):
        # A copy that did not finish: deleting loses nothing, the whole file never got here.
        return "remove"
    if _edited_sheet(path, ctx):
        return "kept"
    if _mirrors_a_clip(rel, path, ctx.owned):
        match = ctx.pristine.match(path)
        if match is None:
            return "edited"
        clip, same_inode = match
        if same_inode:
            # Deleting this name must not unlock the clip that shares the inode.
            ctx.linked[rel] = clip
    return "remove"


def _origins_beside(edited):
    """The `ORIGEM[-N].md` of each edited media file: it stays with it, with the origin and the conditions of use."""
    found = set()
    for rel in edited:
        folder, _, name = rel.rpartition("/")
        tail = media_tail(name, folder.rpartition("/")[2])
        if tail is not None:
            found.add(f"{folder}/ORIGEM{tail}.md")
    return found


def _verdicts(paths, ctx):
    """{path: verdict} of each file outside the plan, reading only.

    It comes before any `unlink`: in reverse order `ORIGEM.md` shows up before the
    media, and it stays (`"kept"`) when the media next to it is an edited copy.
    """
    found = {
        rel: _verdict(path, rel, ctx) for path, rel in paths if rel not in ctx.expected and not strict_is_dir(path)
    }
    beside = _origins_beside(rel for rel, verdict in found.items() if verdict == "edited")
    return {rel: "kept" if verdict == "remove" and rel in beside else verdict for rel, verdict in found.items()}


def _remove(path, linked):
    """Delete a file outside the plan; the hardlink of a clip (`linked`) goes without unlocking the clip."""
    if linked is None:
        thaw_unlink(path)
    else:
        unlink_keeping_mode(path, linked)


def sweep(  # noqa: PLR0913 - one input per rule the sweep applies
    root, expected, dry_run, owned=(), brolls_root=None, *, sources=(), edited=None, known_sheet=None
):  # pylint: disable=too-many-arguments,too-many-locals
    """Delete only what this generator wrote and is no longer in the plan.

    `sources` are the clips in `brolls/` that the media in `entrega/` can mirror. Media
    with a name of the generator only goes if it is still one of them, by inode or by bytes; the one
    that the person edited stays in `kept`, with its `ORIGEM.md` next to it, and, if `edited` is a
    list, goes into it too, so that the caller can treat it as a conflict. `known_sheet` says whether a
    contact sheet is one that `deliver` left; without it, a sheet goes by name.
    """
    removed, kept = [], []
    if not strict_is_dir(root):
        return removed, kept
    ctx = _SweepContext(
        expected, dry_run, set(owned), brolls_root, root.resolve(), Pristine(sources), known_sheet, {}, set()
    )
    paths = [(path, path.relative_to(root).as_posix()) for path in sorted(root.rglob("*"), reverse=True)]
    verdicts = _verdicts(paths, ctx)
    for path, rel in paths:
        outcome = verdicts.get(rel)
        if outcome:
            if outcome == "remove":
                if not dry_run:
                    _remove(path, ctx.linked.get(rel))
                outcome = "removed"
        elif rel in expected or not strict_is_dir(path):
            continue
        else:
            outcome = _sweep_empty_directory(path, rel, ctx)
        if outcome == "removed":
            removed.append(rel)
            ctx.gone.add(rel)
        elif outcome in ("kept", "edited"):
            kept.append(rel)
            if outcome == "edited" and edited is not None:
                edited.append(rel)
    logs.event(log, logging.INFO, "sweep", removed=len(removed), kept_foreign=len(kept))
    return removed, kept
