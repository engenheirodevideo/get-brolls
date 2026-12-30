"""`entrega/`: the files of the project that one of its files may be a copy of, or another name of.

What `deliver` takes out of `entrega/` has to be somewhere else: the clip in the clips folder, and the contact sheet
with the previews. A link that leads back into `entrega/` is no other copy (`only_copies`): the file there is the only
one, and its place is where that link is.

It only reads.
"""

from pathlib import Path

from . import labels, layout, logs
from ._paths import strict_is_file
from .delivery_slot import OnlyLinkError
from .delivery_sweep import DELIVERY_DIR, confined


def real(path):
    """The file that `path` leads to; `None` when there is none, or nobody can say it (a circle, a closed folder)."""
    try:
        return path.resolve(strict=True)
    except (OSError, RuntimeError):
        return None


def label(ledger, path):
    """`path` relative to the project, for the message; `None` for one that is not in it."""
    try:
        # The folder, and not the file: a link in the place of the clip is named, and not where it leads.
        return (path.parent.resolve() / path.name).relative_to(ledger.root.parent.resolve()).as_posix()
    except (OSError, RuntimeError, ValueError):
        return None


def clip_label(ledger, c, source):
    """Where the clip should be, relative to the project, for the message."""
    return label(ledger, source) or f"brolls/{c['output']['path']}"


def sheet_file(ledger, c):
    """The contact sheet of this item, or `None`: only a file that is really inside `brolls/`."""
    rel = (c.get("preview") or {}).get("contact_sheet_path")
    if not isinstance(rel, str) or not rel:
        return None
    path = ledger.root / rel
    if not strict_is_file(path) or layout.is_linked_file(path):
        return None
    return path if ledger.root.resolve() in path.resolve().parents else None


def is_current(ledger, c):
    """Is the contact sheet of the project still the one that the record says that was delivered?

    One that nobody can read proves nothing.
    """
    from .ledger import digest

    try:
        sheet = sheet_file(ledger, c)
        return sheet is not None and digest(sheet) == c["delivery"].get("sheet_sha256")
    except OSError:
        return False


def read_sheet(path):
    """sha256 of the contact sheet that goes in; one that cannot be read is a conflict of the item."""
    from .ledger import digest

    try:
        return digest(path)
    except OSError as exc:
        raise ValueError(
            f"Could not read the contact sheet {labels.shown(path)} ({labels.reason(exc)}). Check the permissions "
            "and that the file is available, and run `deliver` again."
        ) from exc


def clip_link_roots(ledger):
    """Folders that a symlink of `entrega/` made by us may point to: `brolls/` and the clip folders."""
    try:
        with logs.handled():
            return (ledger.root, *layout.clip_roots(ledger.root.parent))
    except ValueError:
        # Clips folder refused (a link): only `brolls/` counts, and no link to outside is ours.
        return (ledger.root,)


def _path_in_brolls(ledger, value):
    """The file of a path of the manifest; `None` for one with `..` or a backslash, or that leads out of `brolls/`."""
    plain = isinstance(value, str) and value and "\\" not in value and ".." not in Path(value).parts
    path = ledger.root / value if plain else None
    return path if path and confined(path, ledger.root.resolve()) else None


def only_copies(ledger, items):
    """The files of `entrega/` that a clip or a contact sheet of the project is only a link to.

    `{file: {link: is it the one of a contact sheet?}}`. The links of the clips come from their folders, because a
    rejected shot, or an earlier cut, has no path of a clip on record; and from the record, for a folder that opens
    each file by its name and does not let anybody list it.
    """
    root, found = (ledger.root.parent / DELIVERY_DIR).resolve(), {}
    clips = [path for folder in clip_link_roots(ledger)[1:] for path in _files_of(folder)]
    clips += [_path_in_brolls(ledger, (c.get("output") or {}).get("path")) for c in items]
    previews = [_path_in_brolls(ledger, (c.get("preview") or {}).get("contact_sheet_path")) for c in items]
    for path, sheet in [*((path, False) for path in clips), *((path, True) for path in previews)]:
        target = real(path) if path and _is_link(path) else None
        if target and root in target.parents:
            found.setdefault(target, {})[path] = sheet
    return found


def links_to(alone, path, *, sheet=False):
    """The clips of the project, or the previews with `sheet`, that are only a link to this file of `entrega/`."""
    return sorted(link for link, of_sheet in alone.get(real(path), {}).items() if of_sheet is sheet)


def only_link(ledger, alone, path, *, sheet=False):
    """`OnlyLinkError` when a clip of the project, or a preview with `sheet`, is only a link to `path`, or `None`."""
    links = links_to(alone, path, sheet=sheet)
    return OnlyLinkError(labels.shown(path), label(ledger, links[0]) or links[0].name) if links else None


def _files_of(folder):
    """What is in a folder of the clips; one that cannot be read has nothing that anybody could name."""
    try:
        return list(folder.iterdir())
    except OSError:
        return []


def _is_link(path):
    """Is it a link? In a folder that is closed nobody can say it, and the check of the clip names that folder."""
    try:
        return layout.is_linked_file(path)
    except OSError:
        return False


def mirrored_sources(ledger, items):
    """Clips of `brolls/` that the media of `entrega/` may mirror: every file of the clip folders.

    Not only the current `output.path`: `reject`, a new cut, a change of format and the
    `fetch` of another revision take the path out of the manifest, but the clip never leaves
    `brolls/`, and the link (or the copy) left over from it in `entrega/` is still ours.
    Also the manifest path, for an `output.path` outside `clips/`; one that leads into `entrega/` is no other copy of
    the file there, and is left out. A generator: it is only walked if there is media to compare.
    """
    root = (ledger.root.parent / DELIVERY_DIR).resolve()
    for folder in clip_link_roots(ledger)[1:]:
        try:
            # lenient(2): best-effort mirror listing inside try/except OSError (see below)
            if folder.is_dir() and not folder.is_symlink():
                # A source that cannot be checked does not count as untouched: its mirror stays.
                # lenient(2): the except OSError below catches it as on 3.11; its mirror is kept
                yield from (p for p in folder.iterdir() if p.is_file() and not p.is_symlink())
        except OSError:
            continue
    for c in items:
        path = _path_in_brolls(ledger, (c.get("output") or {}).get("path"))
        target = real(path) if path else None
        if target and root not in target.parents:
            yield path
