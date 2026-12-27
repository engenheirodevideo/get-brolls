"""Where this installation lives: data, CLI, runtime and `.env`.

Scope: installation only. The project layout (0 = `brolls/clips`, 1 = `project.json`/
`analysis/`/`broll/`) lives in its own module, never here.

The origin comes only from sentinels: `_data/MANIFEST` next to the package (wheel) or the
repository files above `scripts/getbrolls` (checkout). Without either of them, the origin
is `unknown` and nothing is guessed by `exists()` in a neighboring folder.
"""

import contextlib
import errno
import functools
import hashlib
import json
import os
import re
import shutil
import stat
import sys
import unicodedata
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from . import __version__, json_read, quoting, versioning
from .errors import DataRootError, UsageError

# What `stat` answers when the path is proven not to be there: it does not exist, one part of it
# is not a folder, a bad descriptor or a loop of links. And, on Windows, a drive that is not ready,
# an invalid name and a name that does not resolve.
_ABSENT_ERRNOS = frozenset({errno.ENOENT, errno.ENOTDIR, errno.EBADF, errno.ELOOP})
# `ERROR_CANT_RESOLVE_FILENAME`: what Windows answers to a link loop (it has no `ELOOP`), also used by `cli`.
WINERROR_CANT_RESOLVE_FILENAME = 1921
_ABSENT_WINERRORS = frozenset({21, 123, WINERROR_CANT_RESOLVE_FILENAME})


def _stat_or_none(path, *, follow_symlinks=True):
    try:
        return Path(path).stat(follow_symlinks=follow_symlinks)
    except ValueError:
        return None
    except OSError as exc:
        if exc.errno in _ABSENT_ERRNOS or getattr(exc, "winerror", None) in _ABSENT_WINERRORS:
            return None
        raise


def strict_exists(path):
    """Does `path` exist? A folder that cannot be seen (EACCES) raises the `OSError`.

    Up to Python 3.13, `Path.exists()`/`is_dir()`/`is_file()` re-raise EACCES; from 3.14 on
    they answer `False` to any `OSError`. Where a folder without permission has to be an I/O error
    for the person (`IO_ERROR`), and not absence, use the `strict_*` functions: they answer the same
    in every version."""
    return _stat_or_none(path) is not None


def strict_is_dir(path):
    """Is `path` a folder? Like `strict_exists`, it raises EACCES instead of saying `False`."""
    info = _stat_or_none(path)
    return info is not None and stat.S_ISDIR(info.st_mode)


def strict_is_file(path, *, follow_symlinks=True):
    """Is `path` a file? Like `strict_exists`, it raises EACCES instead of saying `False`.

    With `follow_symlinks=False` it looks at the item itself (`lstat`): a link, live or broken, is not a file."""
    info = _stat_or_none(path, follow_symlinks=follow_symlinks)
    return info is not None and stat.S_ISREG(info.st_mode)


def not_a_file(path, source) -> str | None:
    """The refusal of `path`, given in `source` (a flag or a variable), when something that is not a file is there: a
    folder is not "a file that does not exist". `None` when there is nothing at `path`."""
    if strict_is_dir(path):
        return f"{source} points to a folder, not to a file. Check the path."
    return f"{source} points to something that is not a regular file. Check the path." if strict_exists(path) else None


def strict_lexists(path):
    """Is there anything at `path`, even a broken link? It is `exists() or is_symlink()` (and
    `os.path.lexists`, which says `False` to any error on every Python), but EACCES raises."""
    return _stat_or_none(path, follow_symlinks=False) is not None


def plain_name(text) -> bool:
    """Is `text` the name of one file or folder, on every system: no separator, no drive, no way out of its folder?

    For a name that a file of the project gives: the project may have been written on another system."""
    return isinstance(text, str) and text not in ("", ".", "..") and not any(mark in text for mark in "/\\:\0")


def _lexical(path) -> Path:
    """`path` absolute, with `.` and `..` collapsed by text (never by following links)."""
    return Path(os.path.normpath(Path(path).absolute()))


def _identity(path):
    """`(st_dev, st_ino)` of the folder `path` names (links followed), or `None` when it does not stat."""
    try:
        info = Path(path).stat()
    # lenient: a folder that does not stat is compared by its resolved text instead (`_real_text`)
    except (OSError, ValueError):
        return None
    return (info.st_dev, info.st_ino)


def _real_text(path) -> str:
    """Resolved spelling for a folder that does not exist (yet): what `identity` cannot compare."""
    try:
        text = str(Path(path).resolve())
    except (OSError, RuntimeError, ValueError):
        text = str(path)
    return os.path.normcase(unicodedata.normalize("NFC", text))  # NFD and NFC name the same folder


def _anchor_folder(chain, root):
    """The folder of `chain` (the path and its parents, as written) that IS `root`, or `None`.

    Same folder means same `st_dev`/`st_ino`, so a link spelling (macOS `/var` → `/private/var`)
    and a case-only difference on a case-insensitive disk both match, while a link from
    outside that points INTO `root` never does: it is not `root` itself.
    """
    wanted = _identity(root)
    real = None if wanted is not None else _real_text(_lexical(root))
    for folder, seen in chain:
        if wanted is not None and seen == wanted:
            return folder
        if wanted is None and _real_text(folder) == real:
            return folder
    return None


def label(path, anchors) -> str | None:
    """`path` for a message, as `<tag>/<relative>` under the deepest anchor that holds it.

    `anchors` is a sequence of `(root, tag)` — `(project, "<project>")`, `(client_root,
    "<client>")`… —; a `None` root is skipped. `.` and `..` are collapsed first, so a path
    that leaves every anchor gets no label. A folder of the path (as written) holds the path
    when it is the same folder as the root (`_anchor_folder`). With nested anchors (a project
    inside a client folder inside `$GB_HOME`), the deepest real folder wins, whatever the order
    and the spelling; a tie keeps the first. `None` outside every anchor: the caller decides
    the fallback. Never raises.
    """
    try:
        target = _lexical(path)
    except (TypeError, ValueError, OSError):
        return None  # not a path (`None`, an embedded NUL): nothing to label
    chain = [(folder, _identity(folder)) for folder in (target, *target.parents)]
    best_depth, best = -1, None
    for root, tag in anchors:
        if root is None:
            continue
        folder = _anchor_folder(chain, root)
        if folder is None:
            continue
        depth = len(Path(_real_text(folder)).parts)
        if depth > best_depth:
            rest = target.relative_to(folder).as_posix()
            best_depth, best = depth, tag if rest == "." else f"{tag}/{rest}"
    return best


# Sorted; must be equal to the manifest (`packaging/data_manifest.txt`).
REQUIRED_DATA: tuple[str, ...] = (
    "assets/brand-logo.png",
    "assets/playwright/package-lock.json",
    "assets/playwright/package.json",
    "assets/review.css",
    "assets/review.js",
    "assets/storyboard.css",
    "assets/storyboard.js",
    "docs/BRIEF.md",
    "docs/RULES.md",
    "examples/plans/reels.plan.json",
    "plugins/bridges/hyperframes/README.md",
    "plugins/bridges/hyperframes/getbrolls-plugin.json",
    "plugins/bridges/hyperframes/plugin.py",
    "requirements-bootstrap.txt",
    "requirements.txt",
    "schemas/analysis_index.schema.json",
    "schemas/brief.schema.json",
    "schemas/candidate.schema.json",
    "schemas/capabilities.schema.json",
    "schemas/client.schema.json",
    "schemas/clients.schema.json",
    "schemas/components.schema.json",
    "schemas/draft.schema.json",
    "schemas/export_marker.schema.json",
    "schemas/export_plan.schema.json",
    "schemas/handoff.schema.json",
    "schemas/handoff_return.schema.json",
    "schemas/instagram_summary.schema.json",
    "schemas/library_index.schema.json",
    "schemas/manifest.schema.json",
    "schemas/markers.schema.json",
    "schemas/marketplace_index.schema.json",
    "schemas/marketplaces.schema.json",
    "schemas/media.schema.json",
    "schemas/pending_transaction.schema.json",
    "schemas/plugin_manifest.schema.json",
    "schemas/plugins_state.schema.json",
    "schemas/profile_toml.schema.json",
    "schemas/project.schema.json",
    "schemas/queue.schema.json",
    "schemas/recipe.schema.json",
    "schemas/recipe_lock.schema.json",
    "schemas/references.schema.json",
    "schemas/review_decisions.schema.json",
    "schemas/roteiro_state.schema.json",
    "schemas/rules_block.schema.json",
    "schemas/runtime_marker.schema.json",
    "schemas/scenes.schema.json",
    "schemas/silence.schema.json",
    "schemas/source_index.schema.json",
    "schemas/speakers.schema.json",
    "schemas/transcript.schema.json",
    "schemas/trusted_profiles.schema.json",
    "schemas/visual.schema.json",
)
WHEEL_MANIFEST = "_data/MANIFEST"  # relative to the package folder
CHECKOUT_MANIFEST = "packaging/data_manifest.txt"  # relative to the repository root
_REPO_SENTINELS = ("docs/RULES.md", "assets/brand-logo.png")

REPO_URL = "https://github.com/engenheirodevideo/get-brolls"
# The package comes from PyPI, with no pinned version: `uv tool` keeps the constraint of a pinned installation and
# `uv tool upgrade` does not move past it; without the pin, the same command reinstalls and later updates.
INSTALL_SOURCE = "getbrolls"
# A repository file missing from a checkout (or from the plugin's copy) only comes back with the copy of the tag.
CHECKOUT_RESTORE = (
    f"Restore the copy of tag v{__version__}: clone it again (`git clone --branch v{__version__} {REPO_URL}`) "
    "or, if this is the plugin's copy, reinstall the plugin."
)
# Reinstalling is the only way to put back the data files of an installed package (by `uv tool` or by `pipx`).
# `REINSTALL_COMMAND` goes into `commands` and runs as it is; the pipx alternative only shows up in the text.
REINSTALL_COMMAND = f"uv tool install --reinstall --python 3.13 {INSTALL_SOURCE}"
# pipx does not download Python: it uses the `python3` in PATH (on Windows, `py` finds the `--python 3.13`).
REINSTALL_PIPX = f"pipx install --force --python python3 {INSTALL_SOURCE}"
REINSTALL_HINT = (
    f"Reinstall with `{REINSTALL_COMMAND}` (with pipx, `{REINSTALL_PIPX}`, with a `python3` from 3.11 to 3.14 "
    "in PATH; on Windows, `--python 3.13`)"
)
DATA_REINSTALL = f"{REINSTALL_HINT}, or run it from the repository (`python3 scripts/gb.py`)."
_DATA_ROOT_MISSING = f"The getbrolls data files are not next to the package. {DATA_REINSTALL}"
_ENV_FLAG_MISSING = "The file given in --env-file does not exist. Check the path."
_ENV_VAR_MISSING = "GB_ENV_FILE points to a file that does not exist. Check the path or remove the variable."


@dataclass(frozen=True)
class Install:
    """Origin of the installation and the folders that it determines."""

    origin: str  # "wheel", "checkout" or "unknown"
    package_dir: Path
    data_root: Path | None
    checkout_root: Path | None


@dataclass(frozen=True)
class RuntimePart:
    """Runtime folder (`.venv` or `.tools`) and where it came from."""

    path: Path
    source: str  # "GB_RUNTIME_DIR", "profile", "gb_home" or "checkout"


@dataclass(frozen=True)
class EnvChoice:
    """The chosen `.env`, the ones left out and everything that was searched."""

    path: Path | None
    source: str | None
    ignored: tuple[Path, ...]
    searched: tuple[Path, ...]


def detect(package_dir: Path | None = None) -> Install:
    """Classify the installation by the sentinels; never guesses."""
    pkg = package_dir if package_dir is not None else Path(__file__).resolve().parent
    # lenient: installation sniffing: an install it cannot read is reported as unknown or broken (exit 4)
    if (pkg / WHEEL_MANIFEST).is_file():
        return Install("wheel", pkg, pkg / "_data", None)
    root = pkg.parent.parent
    # lenient: installation sniffing: an install it cannot read is reported as unknown or broken (exit 4)
    if pkg.parent.name != "scripts" or not (root / "scripts/gb.py").is_file():
        return Install("unknown", pkg, None, None)
    # The manifest identifies a copy without the logo or the rules. The two sentinels cover copies without a manifest.
    # lenient(2): installation detection only, missing data is reported in the inventory
    if (root / CHECKOUT_MANIFEST).is_file() or all((root / name).is_file() for name in _REPO_SENTINELS):
        return Install("checkout", pkg, root, root)
    return Install("unknown", pkg, None, None)


@functools.cache
def install() -> Install:
    """The installation of this process, detected once."""
    return detect()


def origin() -> str:
    """`wheel`, `checkout` or `unknown`; never raises."""
    return install().origin


def data_root() -> Path:
    """Folder of the package data; `DataRootError` when it does not exist."""
    root = install().data_root
    if root is None:
        raise DataRootError(_DATA_ROOT_MISSING)
    return root


def data_path(*parts: str) -> Path:
    """Path of a package data file; `DataRootError` when it is missing.

    Without the file, the error names only the relative entry (never the path on this machine):
    it is a prerequisite of the installation (exit 4), not the `FileNotFoundError` of an operation.
    """
    path = data_root().joinpath(*parts)
    # lenient: package data file: unreadable is a broken install, the hint is to reinstall (exit 4)
    if not path.is_file():
        raise DataRootError(f"The getbrolls data file {'/'.join(parts)} is missing. {data_repair_hint()}")
    return path


def data_repair_hint() -> str:
    """How to recover missing data: restore the copy of the tag in a checkout; outside one, reinstall the package."""
    return CHECKOUT_RESTORE if origin() == "checkout" else DATA_REINSTALL


def manifest_entries(inst: Install | None = None) -> tuple[str, ...]:
    """Entries of the data manifest (wheel or checkout), without comments."""
    inst = inst if inst is not None else install()
    if inst.origin == "wheel":
        manifest = inst.package_dir / WHEEL_MANIFEST
    elif inst.checkout_root is not None:
        manifest = inst.checkout_root / CHECKOUT_MANIFEST
    else:
        raise DataRootError(_DATA_ROOT_MISSING)
    lines = (line.strip() for line in manifest.read_text(encoding="utf-8").splitlines())
    return tuple(line for line in lines if line and not line.startswith("#"))


def data_inventory() -> tuple[list[str], list[str]]:
    """(missing, without read permission) among the entries of `REQUIRED_DATA`, in its order.

    An entry that cannot be checked (a folder without permission on the way, or another I/O error)
    never counts as missing: `doctor` gives the right reason, and not "reinstall"."""
    root = data_root()
    missing, unreadable = [], []
    for entry in REQUIRED_DATA:
        try:
            if not strict_is_file(root / entry):
                missing.append(entry)
        except OSError:
            unreadable.append(entry)
    return missing, unreadable


def verify_data() -> list[str]:
    """Entries of `REQUIRED_DATA` that cannot be used (missing or do not open); `[]` when everything is there."""
    missing, unreadable = data_inventory()
    return [entry for entry in REQUIRED_DATA if entry in missing or entry in unreadable]


def gb_home() -> Path:
    """Personal folder: `GB_HOME`, then `~/.getbrolls` (without resolve).

    A raw `~` at the start (in quotes in a `.env`, or coming from PowerShell) is expanded: without that,
    the personal folder became `./~/…`, relative to the current folder.
    """
    return Path(os.environ.get("GB_HOME") or Path.home() / ".getbrolls").expanduser()


# Parts of the runtime and the folder of each one inside the root.
RUNTIME_PARTS: dict[str, str] = {"venv": ".venv", "tools": ".tools"}
# Files that define the version of each part: `npm ci` requires the two npm files to agree, and the venv
# is the pip of `requirements-bootstrap.txt` plus the set of `requirements.txt`.
PART_FILES: dict[str, tuple[str, ...]] = {
    "venv": ("requirements-bootstrap.txt", "requirements.txt"),
    "tools": ("assets/playwright/package.json", "assets/playwright/package-lock.json"),
}
# Marker of each part, at its root (next to `.venv`/`.tools`). The installer writes
# `building` first and `ready` last: a reader only accepts a shared part that is `ready`.
RUNTIME_MARKER = ".getbrolls-runtime-{part}.json"
# Version of the marker: a startup constant (the runtime is resolved before the data folder exists),
# equal to the one in `schemas/runtime_marker.schema.json` (the registry test checks both).
MARKER_SCHEMA_VERSION = 1
MARKER_STATUSES = ("building", "upgrading", "ready")
_RUNTIME_CONFLICT = (
    "{source} points to a runtime folder built by another version of getbrolls ({part}). "
    "Folders you set yourself are not replaced automatically: use one folder per version, or delete this one by hand."
)
# The shared folder (`$GB_HOME/runtime/<sha>`) with the marker of a newer version: never built over.
_RUNTIME_NEWER = (
    "The shared runtime folder ({part}) was built by a newer version of getbrolls; "
    "update getbrolls or point GB_RUNTIME_DIR to another folder."
)

# Keys that the profile applied to the environment, with the value applied (see `note_profile_env`).
_PROFILE_ENV: dict[str, str] = {}
# Per part: (signature of the files by mtime/size, computed sha).
_SHA_CACHE: dict[str, tuple[tuple, str]] = {}


# A folder spelling counts only as a whole path. Before it, no letter or digit: `/a/x/gb` is not
# `/x/gb` (nor `/private/var/…` the `/var/…` inside it), but `file:///x/gb`, `-/x/gb` and `~/x/gb` are.
# After it, the end, a separator or punctuation (`%` too: `%2F` is an encoded separator): `/x/gb2`
# and `/x/gb-copy` are other folders. A final `.` ends a sentence, not a name.
_BEFORE = r"(?<!\w)"
_AFTER = r"(?=$|[/\\\s\"'`),;:\]}%]|\.(?![\w\-]))"
# A relative spelling only starts a path: never after a name, a `/` or a `\`, and always before a separator.
_BEFORE_RELATIVE = r"(?<![\w.~\-/\\])"
_AFTER_RELATIVE = r"(?=[/\\])"
_PRIVATE = ("/private/var/", "/private/tmp/")
# Where the disk ignores case (macOS, Windows), so does the match: `/Users/Reviewer` is `/users/reviewer`.
_CASELESS = sys.platform in ("darwin", "win32")


def _encoded(spelling):
    """`spelling` in each form a text carries it (`_forms`), for each of its variants: NFC and NFD (a
    name typed on one system, read on another), and a Windows `\\` spelling also with `/` (`C:/Users/…`,
    the way `file:///C:/…` writes it)."""
    variants = {unicodedata.normalize("NFC", spelling), unicodedata.normalize("NFD", spelling)}
    variants |= {variant.replace("\\", "/") for variant in variants if "\\" in variant}
    return {form for variant in variants for form in _forms(variant)}


def _forms(spelling):
    """Raw; JSON (`\\/`, `\\\\/`, `\\u002f`, `\\u005c`, doubled `\\`, `\\uXXXX`); URL (`/` kept, `/` encoded, the
    hex in lowercase, encoded twice) and `file://` (`Path.as_uri`, drive letter kept)."""
    import urllib.parse  # local: only messages and log lines need it

    quoted = urllib.parse.quote(spelling, safe="")
    forms = {
        spelling,
        spelling.replace("/", "\\/"),
        spelling.replace("/", "\\\\/"),
        spelling.replace("/", "\\u002f"),
        spelling.replace("\\", "\\u005c"),
        json.dumps(spelling)[1:-1],
        json.dumps(spelling, ensure_ascii=False)[1:-1],
        urllib.parse.quote(spelling),
        urllib.parse.quote(spelling, safe=""),
        _lower_hex(quoted),
        urllib.parse.quote(quoted, safe=""),
    }
    # The `file://` URI as `Path.as_uri` writes it (`PurePath.as_uri` is deprecated from 3.14): the drive
    # letter and the separators kept, the rest percent-encoded.
    if _WINDOWS_DRIVE.match(spelling):
        forms.add("file:///" + urllib.parse.quote(spelling.replace("\\", "/"), safe="/:"))
    else:
        forms.add("file://" + urllib.parse.quote(spelling, safe="/"))
    return forms


_WINDOWS_DRIVE = re.compile(r"[A-Za-z]:[\\/]")


def _lower_hex(text):
    return re.sub(r"%[0-9A-F]{2}", lambda found: found.group(0).lower(), text)


def replace_spellings(text, spellings, tag, *, ignore_case=False, slashes=False) -> str:
    """`text` with each of `spellings`, in every form of `_encoded`, replaced by `tag`, only as a whole
    path (`_BEFORE`/`_AFTER`): `/Users/reviewer` never inside `/Users/reviewerx`. Without case where the
    disk ignores it, or with `ignore_case` (a Windows folder seen from another system). With `slashes`, the
    names that follow a Windows folder (`\\brolls\\a`) are written with `/` like a label (`<project>/brolls/a`)."""
    value = str(text)
    flags = re.IGNORECASE if ignore_case or _CASELESS else 0
    probed: dict[str, bool] = {}  # the sibling checks of this call (`_ends_here`): each name asked once
    # No order to keep: one form never matches inside another (the boundaries refuse it).
    for spelling in spellings:
        for form in _encoded(spelling):
            raw = form == spelling
            pattern = _compiled(form, flags, slashes)
            value = pattern.sub(lambda found, raw=raw: _swapped(found, raw, probed, tag), value)
    return value


def _swapped(found, raw, probed, tag):
    """What replaces one match of `_compiled`: the tag, and the rest of a Windows path (`\\brolls\\a`) written
    with `/` as the label always does; the match itself when the folder goes on into a longer name."""
    if not _ends_here(found, raw, probed):
        return found.group(0)
    return tag + _BACKSLASHES.sub("/", found.group("tail") or "")


# What follows a Windows folder in a text: `\name` after `\name`, up to a blank, a `/`, a quote or any
# character a name cannot hold. A name with a blank ends the run (the rest of the text is left as it came).
# The separator depends on how the text writes a backslash. Plain text (`C:\\x\\a`, `\\\\host\\share`): any run
# of them, so a folder called `new` or `uni` is a folder. JSON text (`C:\\\\x\\\\a`, the backslash doubled): exactly
# two, because a single one there is an escape (`\n`, `\t`, `\"`, `\u00e9`) and ends the path.
_PLAIN_TAIL = r"(?P<tail>(?:\\+[^\s\\/'\"`<>|:]+)*)"
_JSON_TAIL = r"(?P<tail>(?:\\\\[^\s\\/'\"`<>|:]+)*)"
_NO_TAIL = "(?P<tail>)"
_BACKSLASHES = re.compile(r"\\+")
# Starts like a Windows path in any of its spellings: a drive (`C:\`, `C:/`, `C:\\`) or a UNC share.
_WINDOWS_START = re.compile(r"(?:[A-Za-z]:[\\/]|(?:\\\\){1,2}[^\\/])")


# A `\uXXXX` escape: `\u` and exactly four hex digits. A folder called `users` is no escape.
_UNICODE_ESCAPE = re.compile(r"\\u[0-9A-Fa-f]{4}")


def _tail_of(form):
    """The pattern of the names that may follow `form` (see above); none unless `form` is a Windows
    spelling. The `\\u005c` form and the escaped forms of a POSIX folder (`\\u002f`, `\\/`) take none."""
    if _WINDOWS_START.match(form) is None or _UNICODE_ESCAPE.search(form):
        return _NO_TAIL
    return _JSON_TAIL if "\\\\" in form.lstrip("\\") else _PLAIN_TAIL


@functools.lru_cache(maxsize=4096)
def _compiled(form, flags, slashes=False):
    """The pattern of one form, compiled once per process: a literal between two fixed-width
    assertions, so a search is linear in the text (no nested quantifier, nothing to backtrack). With
    `slashes`, a Windows spelling also takes the names that follow it (`_tail_of`): they alternate with
    the `\\` they start with, so there is still nothing to backtrack."""
    return re.compile(_BEFORE + re.escape(form) + _AFTER + (_tail_of(form) if slashes else _NO_TAIL), flags)


# After a space, `,`, `:`, `;`, `)` or `'` a folder name can still go on (`Project 2/x`, `gb,v2/x`): it does
# when a separator comes before the next blank. Otherwise the text goes on, and the folder ends here.
# The look-ahead stops after one folder name (255 characters, the longest a disk allows): checking each
# match costs at most that, never the rest of a long line.
_CONTINUES = re.compile(r"[ ,:;)\]}'][^\s/\\\"`]{0,255}[/\\]")
_NAME_DELIMITERS = " ,:;)]}'"


# How many sibling names one text may ask the disk about (`_ends_here`): a slow disk (a network `$GB_HOME`)
# costs at most this per log line. Past it, the match is the folder (the label side).
_SIBLING_PROBES = 16


def _ends_here(found, raw, probed):
    """The match is the whole folder: the text does not go on into a longer name (`_CONTINUES`) and, for a
    raw spelling, no existing sibling starts with it (`Project 2` next to `Project`). `probed` holds the
    answers of this text: each candidate name is asked once, at most `_SIBLING_PROBES` in all."""
    string, end = found.string, found.start("tail")
    if end >= len(string) or string[end] not in _NAME_DELIMITERS:
        return True
    if _CONTINUES.match(string, end):
        return False
    if raw:
        cut = string[end : end + 200]
        for index in range(1, len(cut) + 1):
            if not (index == len(cut) or cut[index] in _NAME_DELIMITERS):
                continue
            name = cut[:index]
            if any(char in name for char in "/\\\n\r\t\0"):
                break  # past the end of a name: nothing longer can be a sibling either
            candidate = string[found.start() : end] + name
            if candidate not in probed:
                if len(probed) >= _SIBLING_PROBES:
                    break
                # lenient: a sibling it cannot see is not there for a message; the label is the safe side
                probed[candidate] = os.path.lexists(candidate)
            if probed[candidate]:
                return False
    return True


def with_linked(spellings) -> set[str]:
    """`spellings` and, for each one resolved under `/private/var` or `/private/tmp`, the same folder written
    without `/private` (macOS: `/var` and `/tmp` are links to `/private/…`, so one folder has two spellings)."""
    found = set(spellings)
    return found | {spelling[len("/private") :] for spelling in found if spelling.startswith(_PRIVATE)}


def replace_folder(text, folder, tag) -> str:
    """`text` with each spelling of `folder` (absolute as written, resolved, and without the macOS
    `/private`) replaced by `tag` (`replace_spellings`). A relative `folder` also matches its own
    spelling, but only as the start of a path (followed by a separator): `gbh/plugins.json`, never
    the word `gbh`."""
    spellings = {str(_lexical(folder))}
    with contextlib.suppress(OSError, RuntimeError, ValueError):
        spellings.add(str(Path(folder).resolve()))
    value = replace_spellings(text, with_linked(spellings), tag, slashes=True)
    if not Path(folder).is_absolute() and str(folder) not in ("", "."):
        pattern = _BEFORE_RELATIVE + re.escape(os.path.normpath(folder)) + _AFTER_RELATIVE
        value = re.sub(pattern, lambda _found: tag, value)
    return value


def gb_home_label(path) -> str | None:
    """`path` as `$GB_HOME/…` when it lives in `$GB_HOME`; `None` outside it (or without a readable `$GB_HOME`)."""
    try:
        home = gb_home()
    except (OSError, RuntimeError, ValueError):
        return None
    return label(path, [(home, "$GB_HOME")])


def note_profile_env(applied: Mapping[str, str]) -> None:
    """Record the keys that the profile put in the environment, to name `profile` as the origin.

    The only record of the process: `profile` writes here and reads from here (`profile_env`).
    """
    _PROFILE_ENV.update(applied)


def profile_env() -> dict[str, str]:
    """Copy of the record: `GB_*` key → value that the profile put in the environment."""
    return dict(_PROFILE_ENV)


def forget_profile_env() -> None:
    """Empty the record (a new activation of the profile, or tests)."""
    _PROFILE_ENV.clear()


def from_profile(key: str) -> bool:
    """Did the key come from the profile, and nobody changed it afterwards?"""
    return key in _PROFILE_ENV and os.environ.get(key) == _PROFILE_ENV[key]


def part_sha(part: str) -> str | None:
    """Version of a runtime part from the files that define it; `None` without them.

    Cached by the mtime and size of the files: it only reads again when one of them changes. The line
    ending does not count: a Windows checkout (`text=auto`) brings these files with CRLF, and
    the same version of the runtime needs the same key on any system.
    """
    try:
        files = [data_root() / name for name in PART_FILES[part]]
        signature = tuple((str(path), info.st_mtime_ns, info.st_size) for path, info in ((p, p.stat()) for p in files))
        cached = _SHA_CACHE.get(part)
        if cached is not None and cached[0] == signature:
            return cached[1]
        blob = b"\0".join(path.read_bytes().replace(b"\r\n", b"\n") for path in files)
    # lenient: runtime version probe: unreadable dependency files mean no sha, setup reports it
    except (DataRootError, OSError):
        return None
    sha = hashlib.sha256(blob).hexdigest()[:16]
    _SHA_CACHE[part] = (signature, sha)
    return sha


def _explicit_root() -> tuple[Path, str] | None:
    explicit = os.environ.get("GB_RUNTIME_DIR")
    if not explicit:
        return None
    return Path(explicit), "profile" if from_profile("GB_RUNTIME_DIR") else "GB_RUNTIME_DIR"


def runtime_root(part: str) -> tuple[Path, str]:
    """Root of a part and its origin: the explicit folder or `$GB_HOME/runtime/<sha of the part>`.

    In an explicit folder (`GB_RUNTIME_DIR` or the profile's `runtime_dir`) the two parts
    share the root and there is no guarantee of an atomic swap: a reader uses whatever is there.
    """
    explicit = _explicit_root()
    if explicit is not None:
        return explicit
    # Without the data there is no version of the part; the shared folder gets a fixed name.
    return gb_home() / "runtime" / (part_sha(part) or "unknown"), "gb_home"


def runtime_target(part: str) -> RuntimePart:
    """Where the part would be installed; never the checkout folder."""
    root, source = runtime_root(part)
    return RuntimePart(root / RUNTIME_PARTS[part], source)


def marker_path(part: str, root: Path) -> Path:
    """Marker file of a part, at its root."""
    return root / RUNTIME_MARKER.format(part=part)


def read_marker(part: str, root: Path) -> dict | None:
    """Content of the marker, or `None` (missing, unreadable, not an object); never raises."""
    try:
        # A marker has few fields: 64 KiB is already more than enough; a refusal from `json_read` is a `ValueError`.
        # `write_marker` writes `python` as an ASCII escape, including a surrogate from a non-UTF-8 path.
        marker = json_read.read(marker_path(part, root), max_bytes=64 * 1024, allow_lone_surrogates=True)
    except (OSError, ValueError):
        return None
    return marker if isinstance(marker, dict) else None


def marker_supported(marker: Mapping) -> bool:
    """The marker is of a version that this one reads: no `schema` (counts as 1) or int up to `MARKER_SCHEMA_VERSION`.

    A newer marker (or one with an unreadable `schema`) is from another version of getbrolls: the part is not ready
    and does not belong to this one. The installer refuses (`runtime_conflict`) instead of building over it."""
    version = marker.get("schema", versioning.FIRST_VERSION)
    return type(version) is int and 1 <= version <= MARKER_SCHEMA_VERSION


def venv_python(folder: Path) -> Path:
    """The Python of the `.venv` itself (`bin/python`, or `Scripts/python.exe` on Windows)."""
    return folder / ("Scripts/python.exe" if os.name == "nt" else "bin/python")


def _venv_base_exists(venv: Path) -> bool:
    """Does the base Python of the `.venv` (`home` in `pyvenv.cfg`) still exist?"""
    try:
        lines = (venv / "pyvenv.cfg").read_text(encoding="utf-8").splitlines()
    except (OSError, ValueError):
        return False
    for line in lines:
        key, sep, value = line.partition("=")
        if sep and key.strip().lower() == "home":
            # lenient: runtime readiness probe: not ready sends the user to setup, which raises on a locked folder
            return bool(value.strip()) and Path(value.strip()).is_dir()
    return False


def _venv_intact(folder: Path, marker: Mapping) -> bool:
    """The `.venv` still has Python: the base that created it (marker and `pyvenv.cfg`) and its own.

    `Path.exists` follows links: `bin/python` → `python3.X` → a removed Python counts
    as missing, even with the `home` folder of `pyvenv.cfg` still there (`/usr/bin` on Debian).
    """
    base = marker.get("python")
    # lenient: runtime readiness probe: not ready sends the user to setup, which raises on a locked folder
    if not isinstance(base, str) or not base or not Path(base).exists():
        return False
    # lenient: runtime readiness probe: not ready sends the user to setup, which raises on a locked folder
    return venv_python(folder).exists() and _venv_base_exists(folder)


def part_ready(part: str, root: Path) -> bool:
    """The part in `root` is ready: a `ready` marker of the current version and an intact folder.

    It only looks at files (cheap, called on every resolution); the probe that runs the Python of
    the venv (`bootstrap.venv_health`) belongs to `setup`, `setup --check` and `doctor`.
    """
    marker = read_marker(part, root)
    sha = part_sha(part)
    if marker is None or not marker_supported(marker) or sha is None:
        return False
    if marker.get("status") != "ready" or marker.get("sha") != sha:
        return False
    folder = root / RUNTIME_PARTS[part]
    if part == "venv":
        return _venv_intact(folder, marker)
    # lenient: runtime readiness probe: not ready sends the user to setup, which raises on a locked folder
    return folder.is_dir()


def runtime_conflict(part: str) -> str | None:
    """Message when the folder of the part is from another version of getbrolls; `None` when it is from this one.

    Two versions sharing an explicit folder would reinstall over each other forever; the installer
    refuses instead of deleting. A marker that did not reach `ready` is an interrupted build.
    A marker of a newer version (`marker_supported` false) is always from another version,
    ready or not, and in the shared folder too: never "missing, build over it".
    """
    explicit = _explicit_root()
    if explicit is None:
        root = runtime_root(part)[0]
        marker = read_marker(part, root)
        return _RUNTIME_NEWER.format(part=part) if marker is not None and not marker_supported(marker) else None
    root, source = explicit
    marker = read_marker(part, root)
    if marker is None:
        return None
    if marker_supported(marker) and (marker.get("status") != "ready" or marker.get("sha") == part_sha(part)):
        return None
    return _RUNTIME_CONFLICT.format(
        source=source if source == "GB_RUNTIME_DIR" else "The profile's runtime_dir", part=part
    )


def newer_marker_message(part: str, root: Path) -> str:
    """The refusal for the part in `root` with the marker of a newer version: the runtime conflict."""
    conflict = runtime_conflict(part) if runtime_root(part)[0] == root else None
    return conflict or _RUNTIME_NEWER.format(part=part)


def _runtime_part(part: str) -> RuntimePart:
    root, source = runtime_root(part)
    shared = RuntimePart(root / RUNTIME_PARTS[part], source)
    if source != "gb_home" or part_ready(part, root):
        return shared
    inst = install()
    local = inst.checkout_root / RUNTIME_PARTS[part] if inst.origin == "checkout" and inst.checkout_root else None
    # lenient: checkout runtime fallback: one it cannot see falls back to the shared runtime
    if local is not None and local.is_dir():
        return RuntimePart(local, "checkout")
    return shared


def venv_dir() -> RuntimePart:
    """`.venv` of the runtime (yt-dlp)."""
    return _runtime_part("venv")


def tools_dir() -> RuntimePart:
    """`.tools` of the runtime (Playwright)."""
    return _runtime_part("tools")


def _part_info(part: str, found: RuntimePart) -> dict:
    marker = read_marker(part, found.path.parent)
    return {
        "path": str(found.path),
        "source": found.source,
        "managed": found.source != "checkout" and part_ready(part, found.path.parent),
        "marker": marker.get("status") if marker is not None else None,
        "conflict": runtime_conflict(part),
    }


def runtime_info() -> dict:
    """Summary of the runtime for diagnostics."""
    return {
        "shas": {part: part_sha(part) for part in RUNTIME_PARTS},
        "venv": _part_info("venv", venv_dir()),
        "tools": _part_info("tools", tools_dir()),
        "explicit": bool(os.environ.get("GB_RUNTIME_DIR")),
    }


def env_file(flag: str | None = None) -> EnvChoice:
    """The `.env` in effect: the flag, `GB_ENV_FILE`, the one in the checkout and, last, the one in `gb_home()`."""
    if flag:
        path = Path(flag)
        if not strict_is_file(path):
            raise UsageError(not_a_file(path, "--env-file") or _ENV_FLAG_MISSING, reason="env_missing")
        return EnvChoice(path, "flag", (), (path,))
    variable = os.environ.get("GB_ENV_FILE")
    if variable:
        path = Path(variable)
        if not strict_is_file(path):
            raise UsageError(not_a_file(path, "GB_ENV_FILE") or _ENV_VAR_MISSING, reason="env_missing")
        return EnvChoice(path, "GB_ENV_FILE", (), (path,))
    home_env = gb_home() / ".env"
    inst = install()
    searched: list[Path] = []
    if inst.origin == "checkout" and inst.checkout_root is not None:
        checkout_env = inst.checkout_root / ".env"
        searched.append(checkout_env)
        if strict_is_file(checkout_env):
            ignored = (home_env,) if strict_is_file(home_env) else ()
            return EnvChoice(checkout_env, "checkout", ignored, (checkout_env, home_env))
    searched.append(home_env)
    if strict_is_file(home_env):
        return EnvChoice(home_env, "gb_home", (), tuple(searched))
    return EnvChoice(None, None, (), tuple(searched))


def _os_name(os_name: str | None = None) -> str:
    return os_name if os_name is not None else os.name


def _interpreter(os_name: str | None = None) -> str:
    """Name of Python to show in a checkout command."""
    return "python" if _os_name(os_name) == "nt" else "python3"


def _gb_script(inst: Install) -> Path | None:
    return inst.checkout_root / "scripts" / "gb.py" if inst.origin == "checkout" and inst.checkout_root else None


def cli_argv() -> list[str]:
    """A fresh argv to run the CLI as a subprocess."""
    script = _gb_script(install())
    if script is not None:
        return [sys.executable, str(script)]
    return [sys.executable, "-P", "-m", "getbrolls"]


def _started_from(found: Path) -> bool:
    """On Windows: is `found`, a `getbrolls(.exe)`, the file that started this process?"""
    if not sys.argv or not sys.argv[0]:
        return False
    started = Path(sys.argv[0]).resolve()
    names = {started, started.with_suffix("") if started.suffix.lower() == ".exe" else started.with_suffix(".exe")}
    return str(found).lower() in {str(name).lower() for name in names}


def which(name: str) -> str | None:
    """`shutil.which`, but only from the absolute folders of the `PATH`, and always with an absolute answer.

    Windows looks in the current folder first, and an empty or relative entry of the `PATH` does the same on every
    system: the folder of a project could hold a program with the name of a tool.
    """
    found = shutil.which(name)
    if not found or Path(found).is_absolute():
        return found
    endings = os.environ.get("PATHEXT", ".COM;.EXE;.BAT;.CMD").split(";") if os.name == "nt" else [""]
    folders = [folder for folder in map(Path, os.get_exec_path()) if folder.is_absolute()]
    tools = (shutil.which(str(folder / (name + ending))) for folder in folders for ending in endings)
    return next(filter(None, tools), None)


def _console_script_is_ours(os_name: str | None = None) -> bool:
    """`getbrolls` from PATH only counts if it is the script of this same interpreter.

    On Windows the `getbrolls.exe` that started this process also counts: `uv tool` puts the
    executable in a folder of its own in PATH, far from the python of the tool's environment.
    """
    found = which("getbrolls")
    if not found:
        return False
    found_path = Path(found).resolve()
    if found_path.parent == Path(sys.executable).parent.resolve():
        return True
    return _os_name(os_name) == "nt" and _started_from(found_path)


def cli_command(os_name: str | None = None) -> list[str]:
    """argv to show to the person (the prefix of the suggested commands)."""
    script = _gb_script(install())
    if script is not None:
        return [_interpreter(os_name), str(script)]
    if _console_script_is_ours(os_name):
        return ["getbrolls"]
    if _os_name(os_name) == "nt" and Path(which("python") or "") == Path(sys.executable):
        # PowerShell does not run a line that starts with a path in quotes; the bare name runs in every terminal.
        return module_invocation(os_name)
    return [sys.executable, "-P", "-m", "getbrolls"]


def module_invocation(os_name: str | None = None) -> list[str]:
    """`python -P -m getbrolls` without a machine path (`-P` isolates the package from the current folder)."""
    return [_interpreter(os_name), "-P", "-m", "getbrolls"]


def portable_cli_argv(os_name: str | None = None) -> list[str]:
    """argv of the CLI for a manifest or document: it runs, but names no path of this machine.

    In a checkout, relative to the repository root; in the package, the `getbrolls` from PATH only when
    it is the one of this interpreter, otherwise the isolated module.
    """
    if origin() == "checkout":
        return [_interpreter(os_name), "scripts/gb.py"]
    if _console_script_is_ours(os_name):
        return ["getbrolls"]
    return module_invocation(os_name)


def cli_prefix_text(os_name: str | None = None) -> str:
    """Prefix of the suggested commands; in a POSIX checkout, identical to the one in 2.5."""
    script = _gb_script(install())
    if script is not None:
        # Double quotes, unless a terminal reads something of the folder name inside them (on Windows, `quoting` says).
        read = not quotes_keep(str(script), os_name)
        read = read or (_os_name(os_name) != "nt" and any(mark in str(script) for mark in '$`"!\\'))
        return f"{_interpreter(os_name)} " + (quote_arg(str(script), os_name) if read else f'"{script}"')
    return " ".join(quote_arg(arg, os_name) for arg in cli_command(os_name))


def program_in(text: str) -> str | None:
    """The program of the suggested commands (`cli_prefix_text`), when `text` names it; never raises."""
    if "gb.py" not in text and "getbrolls" not in text:
        return None  # the common case, without looking for the installation
    try:
        program = cli_prefix_text()
    except (OSError, RuntimeError, ValueError):
        return None
    return program if program in text else None


def quote_arg(value: str, os_name: str | None = None) -> str:
    """One argument ready to paste in the system's terminal; `?` marks what Windows has no quotes for (`quoting`)."""
    return quoting.quote(value, windows=_os_name(os_name) == "nt")


def option_arg(name: str, value: str, os_name: str | None = None, *, words: bool = False) -> str:
    """`--name value` for a free text. `words`: a search, where a space can replace what the terminal would read."""
    windows = _os_name(os_name) == "nt"
    if words:
        value = " ".join(quoting.without_active(value, " ", windows=windows).split())
    return quoting.option(name, value, windows=windows)


def quotes_keep(value: str, os_name: str | None = None) -> bool:
    """Does `quote_arg` give back exactly this value to the command?"""
    return quoting.without_active(value, "?", windows=_os_name(os_name) == "nt") == value


def cli_hint(*args: str) -> str:
    """Command to suggest, with each argument quoted: it runs as written, from any folder.

    In a checkout it names the whole path of `scripts/gb.py`, which a message keeps (`labels.message_of`) and a log
    line replaces by a label. For a text that leaves this machine (a README), name the subcommand alone.
    """
    return " ".join((cli_prefix_text(), *(quote_arg(arg) for arg in args)))


def installer_hint() -> str:
    """How to install the runtime dependencies in this installation: in a checkout, the command of this system."""
    inst = install()
    if inst.origin == "checkout" and inst.checkout_root is not None:
        scripts = inst.checkout_root / "scripts"
        if _os_name() == "nt":
            return "powershell -ExecutionPolicy RemoteSigned -File " + quote_arg(str(scripts / "install.ps1"))
        return "bash " + quote_arg(str(scripts / "install.sh"))
    return "run `getbrolls setup` (installs yt-dlp and Playwright in $GB_HOME/runtime)"
