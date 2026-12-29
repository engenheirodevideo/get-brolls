"""Sweep of `entrega/`: deletes only what the generator wrote and is no longer in the plan.

Separate from `delivery` so that one module alone holds what decides "this is ours". The place comes first: a name
of the generator (`slot_of`), one level down, in a beat folder that `deliver` made (`_made_folders`); the same name
anywhere else is the person's. Then
the proof that nobody changed the file: media is still a clip of `brolls/` (same inode or same bytes) and the one that
`deliver` left there, a contact sheet is one that `deliver` left, an `ORIGEM.md` still has the mark of its own text, and
a link is one that `deliver` made. A file that fails the proof is never deleted, and the other files of its clip stay
with it. Last, the physical place inside `entrega/` is checked before any `unlink`/`rmdir`.
"""

import logging
import os
import re
import stat
import uuid
from collections import namedtuple
from pathlib import Path

from . import delivery_render, effects, labels, logs
from ._paths import plain_name, strict_is_dir, strict_is_file
from .runtime import record_warning

log = logs.get("delivery")

# Derived folder, at the project root: next to `brolls/`, never inside it.
DELIVERY_DIR = "entrega"
INDEX = "README.md"
# What the generator writes next to the media. A `contact-sheet.psd` is not one: previews are images.
_ORIGIN_NAME = re.compile(r"ORIGEM(-\d+)?\.md")
_SHEET_NAME = re.compile(r"contact-sheet(-\d+)?\.(?:jpe?g|png|webp)")
# The number of the beat: two digits up to 99, three from 100 to 999. Never four: `2026-notes` belongs to the person.
BEAT_DIR_RE = re.compile(r"^(?:\d{2}|[1-9]\d{2})-[a-z0-9-]*$")
# A copy that is not whole yet: a forced kill (or a power cut) leaves it there.
PART_SUFFIX = ".part"
# The old file while the new one is put in its place (`delivery_slot`). One that a killed run left has the same proof
# to pass as under its own name: the person may have saved it at that very moment.
OLD_SUFFIX = ".old" + PART_SUFFIX
# What `effects.write_atomic` writes a text under, before it has its name.
TEXT_SUFFIX = ".tmp"
# `<name>.<token><suffix>`: the token, new in each run, makes the name one that no other program gives, so `deliver`
# never writes over a file of the person and never needs a name that they took. Up to 2.6.6 there was no token, and a
# browser gives `<name>.part` to a download too.
_UNFINISHED = re.compile(r"(.+?)(?:\.([0-9a-f]{8}|[0-9a-f]{32}))?(\.tmp|\.old\.part|\.part)")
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


def targets_brolls(path, brolls_root):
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


def is_origin(rel):
    """Is `<beat folder>/<file>` the name of an `ORIGEM.md`?"""
    return bool(_ORIGIN_NAME.fullmatch(rel.rpartition("/")[2]))


def is_sheet(rel):
    """Is `<beat folder>/<file>` the name of a contact sheet?"""
    return bool(_SHEET_NAME.fullmatch(rel.rpartition("/")[2]))


def slot_of(rel):
    """(beat folder, `-N`) of a path that has a name of the generator, `""` for the first clip; otherwise `None`.

    Only `<beat folder>/<file>`, one level down: the media repeats the name of the folder. A note that the person left
    there, and a copy of the whole folder in another place, match none of this and are preserved.
    """
    folder, _, name = rel.partition("/")
    if not BEAT_DIR_RE.match(folder):
        return None
    media = re.compile(re.escape(folder) + r"(-\d+)?\.[A-Za-z0-9]+")
    found = _ORIGIN_NAME.fullmatch(name) or _SHEET_NAME.fullmatch(name) or media.fullmatch(name)
    return (folder, found.group(1) or "") if found else None


def _is_text(rel):
    """Is it one of the texts that `deliver` writes: an `ORIGEM.md` or the index?"""
    return is_origin(rel) or rel == INDEX


def unfinished(dest, suffix):
    """A new name for the file that is on its way to `dest`, or out of it (`_UNFINISHED`)."""
    return dest.with_name(f"{dest.name}.{uuid.uuid4().hex[:8]}{suffix}")


def split_unfinished(rel):
    """`(name, suffix, token)` of a file that `deliver` did not finish; `(rel, "", None)` for every other one.

    Only a text is written through `.tmp`, and only a copy through `.part`.
    """
    found = _UNFINISHED.fullmatch(rel)
    whole, token, suffix = found.groups() if found else (rel, None, "")
    text = _is_text(whole)
    if not found or not (text or slot_of(whole)) or (suffix != OLD_SUFFIX and (suffix == TEXT_SUFFIX) != text):
        return rel, "", None
    return whole, suffix, token


def out_of_date(c):
    """Take the `method` out of the delivery record: `status` asks for `deliver` again. Returns whether it changed.

    How the file in `entrega/` was made still says which link in its place is from `deliver` (`last_method`).
    """
    made = c["delivery"].get("method")
    c["delivery"].update({"method": None, **({"last_method": made} if made else {})})
    return bool(made)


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

    def same_file(self, path):
        """Is `path` another name of a collected file, on the same inode?"""
        try:
            info = path.stat()
        # lenient: without its inode the file is not proved to be ours, and the sweep keeps it
        except OSError:
            return False
        return any(os.path.samestat(info, other) for _source, other in self._known())

    def starts(self, path):
        """Is `path` the beginning of a collected file, as a copy that was cut short leaves it?"""
        try:
            info = path.lstat()
            return stat.S_ISREG(info.st_mode) and any(
                other.st_size >= info.st_size and _same_start(path, source) for source, other in self._known()
            )
        # lenient: a file without read permission is not proved to be ours, and it is kept
        except OSError:
            return False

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


def _same_start(part, whole):
    """Does `whole` begin with all the bytes of `part`?"""
    with part.open("rb") as left, whole.open("rb") as right:
        while block := left.read(1024 * 1024):
            if block != right.read(len(block)):
                return False
    return True


# `owned`: the media and the contact sheets that the manifest says that were delivered.
# `known_sheet(path)`: is it a contact sheet that `deliver` left there? `previews`: the `Pristine` of the sheets of the
# project, for a copy of one that did not finish.
# `left`: which files are not the ones that `deliver` left there (`delivery_left.Left`), or `None`.
# `linked`: {path: clip} of the media outside the plan that is still a hardlink of a clip in `brolls/`.
# `folders`: the beat folders that `deliver` made (`_made_folders`).
_SweepContext = namedtuple(
    "_SweepContext",
    "expected dry_run owned brolls_root real_root pristine previews known_sheet left linked gone folders",
)


def _made_folders(paths, named, pristine):
    """The beat folders of `deliver`: the ones that the plan or the records name, and the ones with a proof inside.

    The proof is for a run that was cut short and for an earlier version, which left no record of the folder
    (`_proof`). A folder that the person duplicated and renamed (`01-opening-backup`) has the same texts and sheets,
    and its `ORIGEM.md` is about a file of the other one: everything in it is theirs, whatever else is there. So is a
    clip that they copied into a folder of theirs.
    """
    named, made, theirs = {rel.partition("/")[0] for rel in named}, set(), set()
    for path, rel in paths:
        name = split_unfinished(rel)
        slot = slot_of(name[0])
        if not slot or slot[0] in named:
            continue
        media = delivery_render.media_named(path) if is_origin(name[0]) else None
        if media and slot_of(f"{slot[0]}/{media}") != slot:
            theirs.add(slot[0])
        elif _proof(path, name, pristine):
            made.add(slot[0])
    return (made - theirs) | named


def _proof(path, name, pristine):
    """Does this file, whose name has these parts (`split_unfinished`), show that `deliver` made the folder where it is?

    An `ORIGEM.md` as `deliver` wrote it, a clip that it did not finish, or a hardlink of a clip. Not a copy, a
    symbolic link, an edited text or a contact sheet: duplicating a folder makes them too, also with what a run that
    was cut short left in it. Nor a `.part` that is not the start of a clip: it can be a download.
    """
    whole, suffix, token = name
    # lenient: link test of a file that the caller found there
    if path.is_symlink() or not strict_is_file(path) or is_sheet(whole):
        return False
    if is_origin(whole):
        return delivery_render.untouched(path, delivery_render.ORIGIN_TYPE)
    if token:
        return True
    return _started(path, pristine) if suffix == PART_SUFFIX else pristine.same_file(path)


def _started(path, pristine):
    """Is `path` the start of a clip? An empty one is the start of anything, so it shows nothing."""
    return path.stat().st_size > 0 and pristine.starts(path)


def _is_empty(path, rel, ctx):
    """The folder is empty, or will be: a dry run removes nothing, so what it already marked as gone counts.

    `None` when nobody can say it: the folder cannot be read."""
    try:
        return all(ctx.dry_run and f"{rel}/{child.name}" in ctx.gone for child in path.iterdir())
    except PermissionError:
        return None  # it is kept, and named when `deliver` made it


def _sweep_empty_directory(path, rel, ctx):
    """One empty folder: `"removed"`, `"kept"` or `None` (not a candidate at all).

    Only the folder of a beat that this sweep emptied, or that the manifest names: an empty folder that the person
    made is theirs, whatever its name, and so is a link (the generator never makes a folder that is a link). A folder
    that fails to `rmdir` (permissions, a race) is left in place and reported as a warning, never an aborted delivery.
    One that cannot be read may still have what `deliver` left there: `"edited"`, a conflict.
    """
    if "/" in rel or not BEAT_DIR_RE.match(rel) or rel in ctx.expected or not confined(path, ctx.real_root):
        return None
    empty = _is_empty(path, rel, ctx)
    # lenient: link test of a swept entry, which the sweep already stat'ed with strict_is_dir
    if path.is_symlink():
        return "kept" if empty else None
    if empty is False or not any(name.startswith(rel + "/") for name in (*ctx.gone, *ctx.owned)):
        return None
    if empty is None:
        return "edited"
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


def _known(path, ctx):
    """`ctx.known_sheet(path)`; a sheet that cannot be read is not proved to be ours."""
    try:
        return ctx.known_sheet is not None and ctx.known_sheet(path)
    except OSError:
        return False


def _our_link(path, whole, ctx):
    """Did `deliver` make this link? Never one in the place of a text, which it always writes as a file."""
    if is_origin(whole):
        return False
    return ctx.left.link(path) if ctx.left else targets_brolls(path, ctx.brolls_root)


def _leftover(path, whole, token, ctx):
    """Is it a text or a copy that a run did not finish? Without a token, only what is in it tells (`_UNFINISHED`)."""
    # lenient: link test of a swept entry, which the sweep already stat'ed with strict_is_dir
    if path.is_symlink() or not strict_is_file(path):
        return False
    if token:
        return True
    if _is_text(whole):
        return delivery_render.untouched(
            path, delivery_render.INDEX_TYPE if whole == INDEX else delivery_render.ORIGIN_TYPE
        )
    return _started(path, ctx.previews if is_sheet(whole) else ctx.pristine)


def _of_deliver(rel, whole, suffix, ctx):
    """Is the file at a place that `deliver` writes to: by its record, or in a beat folder that it made?"""
    slot = slot_of(whole)
    return rel in ctx.owned or (whole == INDEX and bool(suffix)) or (slot is not None and slot[0] in ctx.folders)


def _verdict(path, rel, ctx):
    """A file outside the plan, reading only: `"remove"`, `"kept"` (the person's) or `"edited"` (ours, but changed)."""
    whole, suffix, token = split_unfinished(rel)
    if not _of_deliver(rel, whole, suffix, ctx) or not confined(path, ctx.real_root):
        return "kept"
    changed = "edited" if rel in ctx.owned else "kept"
    if suffix in (PART_SUFFIX, TEXT_SUFFIX):
        ours = _leftover(path, whole, token, ctx)
    # lenient: link test of a swept entry, which the sweep already stat'ed with strict_is_dir
    elif path.is_symlink():
        ours = _our_link(path, whole, ctx)
    elif is_origin(whole):
        ours, changed = delivery_render.untouched(path, delivery_render.ORIGIN_TYPE), "kept"
    elif is_sheet(whole):
        # With no record that says that `deliver` left one here, a changed one is a file of the person.
        ours = _known(path, ctx)
    else:
        clip, same_inode = ctx.pristine.match(path) or (None, False)
        ours = clip is not None and not (ctx.left and ctx.left.foreign(path, clip))
        changed = "edited" if whole == rel else "kept"
        if same_inode:
            # Deleting this name must not unlock the clip that shares the inode.
            ctx.linked[rel] = clip
    return "remove" if ours else changed


def _verdicts(paths, ctx):
    """{path: verdict} of each file outside the plan, reading only.

    It comes before any `unlink`: a clip whose media or contact sheet the person edited keeps all its files
    (`"kept"`), with the origin and the conditions of use.
    """
    found = {
        rel: _verdict(path, rel, ctx) for path, rel in paths if rel not in ctx.expected and not strict_is_dir(path)
    }
    whole = {slot_of(rel) for rel, verdict in found.items() if verdict == "edited"} - {None}
    return {rel: "kept" if verdict == "remove" and slot_of(rel) in whole else verdict for rel, verdict in found.items()}


def _remove(path, rel, ctx):
    """Delete a file outside the plan: `"removed"`, or `"kept"` with a warning when the system refuses."""
    linked = ctx.linked.get(rel)
    try:
        if ctx.dry_run:
            pass
        elif linked is None:
            thaw_unlink(path)
        else:
            unlink_keeping_mode(path, linked)
    except OSError as exc:
        record_warning(
            "DELIVERY_SWEEP_UNLINK_FAILED",
            f"Could not delete {labels.shown(path)}, which is no longer in the delivery plan ({labels.reason(exc)}). "
            "If it is open in an editor, close it and run `deliver` again.",
        )
        return "kept"
    return "removed"


def _delete(paths, verdicts, ctx):
    """Delete what may go, the media of each clip first: when it cannot be deleted, its origin and its sheet stay.

    The `ORIGEM.md` goes last: while one file of the clip is there, it says that `deliver` made the folder."""
    files = [(path, rel) for path, rel in paths if verdicts.get(rel) == "remove"]
    stuck = set()
    for path, rel in sorted(files, key=lambda item: 2 * is_origin(item[1]) + is_sheet(item[1])):
        slot = slot_of(rel)
        verdicts[rel] = "kept" if slot and slot in stuck else _remove(path, rel, ctx)
        if verdicts[rel] == "kept":
            stuck.add(slot)


def _in_other_letters(root, paths, expected):
    """The names on disk that are planned ones in other letters: the same file, on a disk that ignores the case.

    A photo collected again as `.JPG` stays there as the `.jpg` that it was: taking that name away takes the file.
    """
    names = {rel for _, rel in paths}
    # lenient: a planned name that cannot be checked is no other name of a file that is there
    planned = {rel.casefold() for rel in expected if rel not in names and os.path.lexists(root / rel)}
    return {rel for rel in names if rel.casefold() in planned}


def sweep(  # noqa: PLR0913 - one input per rule the sweep applies
    root,
    expected,
    dry_run,
    owned=(),
    brolls_root=None,
    *,
    sources=(),
    previews=None,
    edited=None,
    known_sheet=None,
    left=None,
):  # pylint: disable=too-many-arguments,too-many-locals
    """Delete only what this generator wrote and is no longer in the plan.

    `sources` are the clips in `brolls/` that the media in `entrega/` can mirror. Media
    with a name of the generator only goes if it is still one of them, by inode or by bytes; the one
    that the person edited stays in `kept`, with the other files of its clip, and, if `edited` is a
    list, goes into it too, so that the caller can treat it as a conflict. `known_sheet` says whether a
    contact sheet is one that `deliver` left, and `previews` is the `Pristine` of the ones of the project;
    `owned` is what the manifest says that was delivered, and `left`, what `deliver` left under each name.
    An `OSError` comes before any deletion.
    """
    removed, kept = [], []
    if not strict_is_dir(root):
        return removed, kept
    paths = [(path, path.relative_to(root).as_posix()) for path in sorted(root.rglob("*"), reverse=True)]
    expected = {*expected, *_in_other_letters(root, paths, expected)}
    pristine = Pristine(sources)
    ctx = _SweepContext(
        expected,
        dry_run,
        set(owned),
        brolls_root,
        root.resolve(),
        pristine,
        previews or Pristine(()),
        known_sheet,
        left,
        {},
        set(),
        _made_folders(paths, (*expected, *owned), pristine),
    )
    verdicts = _verdicts(paths, ctx)
    _delete(paths, verdicts, ctx)
    for path, rel in paths:
        outcome = verdicts.get(rel)
        if not outcome:
            if rel in expected or not strict_is_dir(path):
                continue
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
