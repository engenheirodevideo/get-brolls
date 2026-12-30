"""`entrega/`: which files the record of an item (`c["delivery"]`) speaks of, at their place and where they were before.

The record names the place of the last delivery. When a beat gets another name, or a clip another number, the sweep
takes the files of the earlier place away, and a file that the person changed stops it: the message names that file, and
the others of the same clip stay with it. `old_files` keeps the media and the contact sheet that are still there, each
with the sha256 that `deliver` left and the way it was made. So the next runs still know which files are of `deliver`,
and which one is changed, whatever happens to the shot, to its `ORIGEM.md` or to the preview in the meantime. Never the
folder as a whole: another file that the person puts there is theirs.

The record is saved at the end of a run. `placing` says before the first file goes in which ones are about to: when the
run is cut short, the next one still knows that they are of `deliver`. It says what may be there, and never that it is:
it stays on record, as it was, until a run gets the clip in or finds none of these files.
"""

import stat
from pathlib import PurePath

from ._paths import strict_is_dir
from .delivery_sweep import (
    DELIVERY_DIR,
    can_open,
    delivered_name,
    is_origin,
    is_sheet,
    names_in,
    out_of_date,
    slot_of,
)

OLD_FILES = "old_files"
PLACING = "placing"
STOPPED = "stopped"
# What the end of a run writes again (`settle`).
_OF_THE_RUN = (OLD_FILES, PLACING, STOPPED)
ORIGIN, SHEET = "ORIGEM", "contact-sheet"


def _text(value):
    return value if isinstance(value, str) else None


def delivered_slot(c):
    """(beat folder, `-N`) where the record of `c` says that it was delivered, or `None`."""
    rel = delivered_name(c)
    return slot_of(rel) if rel else None


def old_files(c):
    """`{<beat folder>/<file>: {"sha256", "method"}}` of what `deliver` left for `c` where it was before.

    Only names that `deliver` writes count: the manifest may have been edited by hand, or come from another person.
    """
    record = c.get("delivery")
    old = record.get(OLD_FILES) if isinstance(record, dict) else None
    if not isinstance(old, dict):
        return {}
    return {
        rel: {key: _text(said.get(key)) for key in ("sha256", "method")}
        for rel, said in old.items()
        if isinstance(rel, str) and isinstance(said, dict) and slot_of(rel) and not is_origin(rel)
    }


def _emptied_before(c):
    """The beat folders, each as its `ORIGEM.md`, that a run emptied for `c` and that the system did not let go."""
    record = c.get("delivery")
    old = record.get(OLD_FILES) if isinstance(record, dict) else None
    return {rel for rel in old if isinstance(rel, str) and is_origin(rel)} if isinstance(old, dict) else set()


def owned(ctx, items):
    """Paths relative to `entrega/` that the manifest says that were delivered, now or before: media and sheets.

    And the `ORIGEM.md` of a folder that is empty since then: the folder is of `deliver`, and no file that somebody
    saves in it.
    """
    before = {rel for left in ctx.left_before.values() for rel in left}
    before |= {rel for files in ctx.placing_before.values() for rel, _sha256 in files}
    before |= {rel for c in items for rel in _emptied_before(c)}
    return {delivered_name(c) for c in items} - {None} | set(ctx.delivered) | before


def placing(c):
    """`[(<beat folder>/<file>, sha256)]` of what a run that was cut short was about to put in `entrega/` for `c`.

    More than one for the same name when more than one run was. Without a sha256, the file may have a note of the
    person. As in `old_files`, only names of `deliver` count.
    """
    record = c.get("delivery")
    files = record.get(PLACING) if isinstance(record, dict) else None
    files = files if isinstance(files, list) else ()
    said = [(_text(f.get("path")), _text(f.get("sha256"))) for f in files if isinstance(f, dict)]
    return [(rel, sha256) for rel, sha256 in said if rel and slot_of(rel) and not is_origin(rel)]


def _as_saved(files):
    """`files`, in the form of `placing`, as the record keeps them."""
    return [{"path": rel, **({"sha256": sha256} if sha256 else {})} for rel, sha256 in files]


def announce(c, files):
    """Add `files`, `[(<beat folder>/<file>, sha256)]`, to `placing`: they are about to go in."""
    record, before = c.get("delivery") or {"path": None, "method": None}, placing(c)
    c["delivery"] = {**record, PLACING: _as_saved([*before, *(file for file in files if file not in before)])}


def slot_files(root, slot):
    """Paths (relative to `entrega/`) of the generated files that are in this slot now, as far as anybody can see.

    Never a folder: `deliver` makes none with these names, so it is the person's.
    """
    folder, stems = root / slot[0], {f"{stem}{slot[1]}" for stem in (ORIGIN, SHEET, slot[0])}
    # lenient: link test after strict_is_dir on the same line
    if not strict_is_dir(folder) or folder.is_symlink():
        return set()
    try:
        # A folder that shows the names of its files, and nothing else of them, is one that cannot be read.
        there = names_in(folder) if can_open(folder) else {}
    except PermissionError:
        return set()  # `deliver` puts nothing in a folder that it cannot read, takes nothing out of it, and names it
    files = {name for name, is_folder in there.items() if not is_folder}
    found = [f"{slot[0]}/{name}" for name in files if name.rpartition(".")[0] in stems]
    # A contact sheet that the person renamed only in upper or lower case has the name of the record here.
    other = {name.casefold() for name in files if name.rpartition(".")[0].casefold() == f"{SHEET}{slot[1]}"} - files
    found += [f"{slot[0]}/{name}" for name in other if still_there(folder, name)]
    return {rel for rel in found if slot_of(rel) == slot}


def collected_again(root, c):
    """`fetch` writes the clip of `c` now, so what is in `root` (`entrega/`) is from before it.

    A symbolic link that `deliver` left goes with the clip when it is the file of the same revision, which may have
    other bytes now. The record has to say these: after one more cut, nothing else would tell them from a change of the
    person.
    """
    out_of_date(c)
    record, output = c["delivery"], c["output"]
    said = {rel: record[OLD_FILES][rel] for rel in old_files(c)}
    if name := delivered_name(c):
        said[name] = record
    for rel, of_it in said.items():
        made = of_it.get("method") or of_it.get("last_method")
        if made == "symlink" and _leads_to(root / rel, PurePath(output["path"]).name):
            of_it["sha256"] = output["sha256"]


def _leads_to(link, name):
    """Is it a link to a file with this name? Not when nobody can see it: `fetch` brings the clip back all the same."""
    try:
        # lenient: link test of a file that may be gone; the except OSError below is the answer of 3.14
        return link.is_symlink() and link.readlink().name == name
    except OSError:
        return False


def delivered_sheet(root, c, is_current):
    """The contact sheet that the record of `c` says that `deliver` left in `entrega/` (relative to it), or `None`.

    The record has no name for it. It is the one of the preview, unless the preview has another extension since then.
    When that one is gone, a sheet with another extension is a file of the person: every version makes a `.jpg`, and a
    preview that is still the one on record (`is_current(c)`) has the name that it had.
    """
    slot = delivered_slot(c)
    if not slot or not c["delivery"].get("sheet_sha256"):
        return None
    suffix = PurePath(str((c.get("preview") or {}).get("contact_sheet_path") or "")).suffix or ".jpg"
    name = f"{slot[0]}/{SHEET}{slot[1]}{suffix}"
    there = sorted(rel for rel in slot_files(root, slot) if is_sheet(rel))
    if not there or still_there(root, name) or suffix == ".jpg" or is_current(c):
        return name
    return there[0]


def sheets_there(root, c):
    """The contact sheets that are where the record of `c` says that it was delivered, with or without a sha256."""
    slot = delivered_slot(c)
    return {rel for rel in slot_files(root, slot) if is_sheet(rel)} if slot else set()


def delivered_files(root, c):
    """Paths (relative to `entrega/`) of what was already delivered of this item: media, ORIGEM and contact sheet."""
    media, slot = delivered_name(c), delivered_slot(c)
    return ({media} if media else set()) | (slot_files(root, slot) if slot else set())


def files_left(root, c, is_current):
    """`old_files` of `c`, and the media and the `delivered_sheet` at the place that its record names."""
    before = old_files(c)
    if not delivered_slot(c):
        return before
    record, sheet = c["delivery"], delivered_sheet(root, c, is_current)
    method = record.get("method") or record.get("last_method")
    left = {delivered_name(c): {"sha256": record.get("sha256"), "method": method}}
    if sheet:
        left[sheet] = {"sha256": record["sheet_sha256"], "method": method}
    return {**before, **left}


def still_there(root, rel):
    """Is there still a file (or a link) with this name, in a folder that is no link? One that nobody can see counts.

    In any letters, on a disk that ignores the case: `_taker` tells when it is the file of another name.
    """
    path = root / rel
    try:
        return not (stat.S_ISLNK(path.parent.lstat().st_mode) or stat.S_ISDIR(path.lstat().st_mode))
    except (FileNotFoundError, NotADirectoryError):
        return False
    # lenient: a file that cannot be seen now is still on record, for when its folder can be read again
    except OSError:
        return True


def _emptied(root, rels):
    """The beat folders of `rels` that are there with nothing in them, as `old_files`: the system did not let them go.

    Each one as its `ORIGEM.md`, which is there no more either: a clip that somebody saves there since then is theirs.
    """

    def empty(folder):
        # lenient: link test after strict_is_dir on the same line
        return strict_is_dir(folder) and not folder.is_symlink() and can_open(folder) and not names_in(folder)

    folders = {rel.partition("/")[0] for rel in rels}
    return {f"{name}/{ORIGIN}.md": {"sha256": None, "method": None} for name in sorted(folders) if empty(root / name)}


def _taker(root, placed, rel):
    """The name in `placed` that the file `rel` has now, or `None`: `.MP4` took the place of `.mp4`, or is that file.

    `placed` is `{name in small letters: name}`. On a disk that tells the letters apart, both may be there.
    """
    name = placed.get(rel.casefold())
    if name in (None, rel):
        return name
    taken, file = root / name, root / rel
    if not still_there(root, rel) or not taken.parent.samefile(file.parent):
        return None
    two = taken.name != file.name and {taken.name, file.name} <= names_in(file.parent).keys()
    return None if two else name


def record_delivery(entry):
    """Write what was delivered into `c["delivery"]`. Returns whether the record changed.

    `sha256` is the one of the clip that was delivered: another one in `output` means that the file in `entrega/` is
    not the current cut. A record of an earlier version has none.
    """
    c = entry.c
    # `settle` says what becomes of these two at the end of the run.
    kept = {key: value for key, value in (c.get("delivery") or {}).items() if key in (OLD_FILES, STOPPED)}
    record = {"path": f"{DELIVERY_DIR}/{entry.media}", "method": entry.method, **kept}
    if c["output"].get("sha256"):
        record["sha256"] = c["output"]["sha256"]
    if entry.sheet_sha:
        # What proves, in the next run, that the sheet in `entrega/` is still the one we delivered.
        record["sheet_sha256"] = entry.sheet_sha
    changed = c.get("delivery") != record
    c["delivery"] = record
    return changed


def add_conflict(acc, message, name, note=None):
    """A conflict for the error of the command (`message`) and for the README (`name` of the file and the reason)."""
    if message not in acc["conflicts"]:  # the same folder can be in the way of all the clips of a beat
        acc["conflicts"].append(message)
    acc["conflicted"].append((name, note) if note else name)


def note_change(changed, *items):
    """Add each of `items` to the ones to save, once."""
    for c in items:
        if all(c is not other for other in changed):
            changed.append(c)


def settle(ctx, acc, as_judged):
    """Make each record say where the files of its item are after the sweep. Returns the items whose record changed.

    `stopped` marks an item whose files wait for the person: something was in the way of them, or the clip is out of
    the plan (rejected, no longer verified, of a beat that left the script) and stayed there because it was changed.
    `status` then asks for `deliver`, and names the file. An item out of the plan whose media is not in `entrega/`, or
    whose name went to another clip, has no place any more: with a record of a file that does not exist, the flow
    would never offer `deliver` for it again. What stayed under any other name goes into `old_files`, as this run
    judged it: `as_judged(file, what the record said of it)`. So does what was in a folder that is empty and still
    there: with no name on record, the next run would take the folder for one of the person. What an earlier run
    announced stays in `placing` while there is a file with that name, and none that this run delivered; next to the
    clip itself, it is what was there.
    """
    changed, placed = [], {name.casefold(): name for name in acc["placed"]}

    def stayed(rel):
        return not _taker(ctx.root, placed, rel) and still_there(ctx.root, rel)

    for c in ctx.ledger.data["items"]:
        if not c.get("delivery"):
            continue
        left = {rel: said for rel, said in sorted(ctx.left_before[c["id"]].items()) if stayed(rel)}
        said, slot = [file for file in ctx.placing_before[c["id"]] if stayed(file[0])], delivered_slot(c)
        near = {rel: {"sha256": sha256, "method": None} for rel, sha256 in said if sha256 and slot_of(rel) == slot}
        left = {**near, **left}
        of_c = {**acc, "taker": acc["placed"].get(_taker(ctx.root, placed, delivered_name(c) or "")), PLACING: said}
        of_c["emptied"] = _emptied(ctx.root, {*ctx.left_before[c["id"]], *_emptied_before(c)})
        sheet = delivered_sheet(ctx.root, c, ctx.is_current)
        new = _judged(_settled(c, left, of_c, sheet), left, sheet, as_judged)
        if new != c["delivery"]:
            changed.append(c)
            if new:
                c["delivery"] = new
            else:
                del c["delivery"]
    return changed


def _judged(new, left, sheet, as_judged):
    """The `new` record, if any, saying of each file that stays what this run took it for (`as_judged`)."""
    if not new:
        return None
    if OLD_FILES in new:
        new[OLD_FILES] = {rel: as_judged(rel, said) for rel, said in new[OLD_FILES].items()}
    if new.get(STOPPED) and sheet in left and new.get("sheet_sha256") == left[sheet]["sha256"]:
        # The contact sheet of another clip may be there, and the record of that clip may go away in this run.
        new["sheet_sha256"] = as_judged(sheet, left[sheet])["sha256"]
    return new


def _settled(c, left, acc, sheet):
    """The record of `c` when these files were `left` where they were; `None` when it has nothing more to say.

    The record speaks of its clip and of its contact sheet (`sheet`): one with another extension is an old file too.
    `acc["taker"]` is the id of the clip that has its name now, `acc[PLACING]` what a run that was cut short may have
    left, and `acc["emptied"]` what was in a folder that is empty now.
    """
    name, planned, said = delivered_name(c), c["id"] in acc["planned"], acc[PLACING]
    lost = name is None or acc["taker"] not in (None, c["id"])
    lost = lost or (not planned and name not in left)
    old = {rel: said for rel, said in {**acc["emptied"], **left}.items() if lost or rel not in (name, sheet)}
    if lost and not old and not said:
        return None
    kept = {key: value for key, value in c["delivery"].items() if key not in _OF_THE_RUN}
    waits = c["id"] in acc["stopped"] or not (planned or lost)
    return {
        **({"path": None, "method": None} if lost else kept),
        **({STOPPED: True} if waits else {}),
        **({OLD_FILES: old} if old else {}),
        **({PLACING: _as_saved(said)} if said else {}),
    }
