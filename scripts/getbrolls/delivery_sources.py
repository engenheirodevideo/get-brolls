"""`entrega/`: the files of the project that one of its files may be a copy of, or another name of.

What `deliver` takes out of `entrega/` has to be somewhere else: the clip in the clips folder, and the contact sheet
with the previews. A link that leads back into `entrega/` is no other copy (`only_copies`): the file there is the only
one.

It only reads.
"""

from pathlib import Path

from . import layout, logs
from ._paths import strict_is_file
from .delivery_sweep import DELIVERY_DIR, confined


def sheet_file(ledger, c):
    """The contact sheet of this item, or `None`: only a file that is really inside `brolls/`."""
    rel = (c.get("preview") or {}).get("contact_sheet_path")
    if not isinstance(rel, str) or not rel:
        return None
    path = ledger.root / rel
    if not strict_is_file(path) or layout.is_linked_file(path):
        return None
    return path if ledger.root.resolve() in path.resolve().parents else None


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
    """The files of `entrega/` that a clip or a contact sheet of the project is only a link to."""
    root, found = (ledger.root.parent / DELIVERY_DIR).resolve(), set()
    for c in items:
        for key, name in (("output", "path"), ("preview", "contact_sheet_path")):
            path = _path_in_brolls(ledger, (c.get(key) or {}).get(name))
            if path and layout.is_linked_file(path) and root in (target := path.resolve()).parents:
                found.add(target)
    return found


def mirrored_sources(ledger, items, alone):
    """Clips of `brolls/` that the media of `entrega/` may mirror: every file of the clip folders.

    Not only the current `output.path`: `reject`, a new cut, a change of format and the
    `fetch` of another revision take the path out of the manifest, but the clip never leaves
    `brolls/`, and the link (or the copy) left over from it in `entrega/` is still ours.
    Also the manifest path, for an `output.path` outside `clips/`; one that is only a link to a file of `entrega/`
    (`alone`, from `only_copies`) is left out. A generator: it is only walked if there is media to compare.
    """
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
        if path and path.resolve() not in alone:
            yield path
