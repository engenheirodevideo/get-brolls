"""Global library of what worked before: an editorial pointer, never a license or an approval.

What lives here crosses projects because it is working memory: which search
paid off, which source failed, which shot already worked and why. Rights and
human approval do **not** cross: they stay per project, per revision and per
range, and every answer from here repeats that in `rights_not_transferable`.

It does not cross a client either: what was saved from a client's project
(`client` of `project.json`) carries the `client` in the entry, and only comes back for projects of the same
client. An entry without a client belongs to the person and applies in any project; an entry of another
client never appears (`search`, `hints`, source counters).
"""

# pylint: disable=missing-function-docstring,too-many-locals
# Legacy: occurrences that already existed (body identical to the code before 2.6.0).

import contextlib
import errno
import hashlib
import json
import logging
import os
import stat
import time
import unicodedata
import uuid
from pathlib import Path

from . import effects, json_read, labels, layout, logs, roteiro_frontmatter, versioning
from ._paths import quote_arg, strict_exists
from .errors import LockedError
from .inspecting import topic_words
from .memory import load_references
from .models import now
from .rules import home_dir
from .sdk import jsonschema, schemas

_log = logs.get(__name__.rsplit(".", 1)[-1])


def empty_index():
    """Empty library, in the current version of the schema (each call returns a new object)."""
    return {
        "schema_version": schemas.version("library_index"),
        "assets": [],
        "queries": [],
        "providers": {},
        "preferences": [],
    }


OFF_NOTE = (
    "The library is turned off by GB_LIBRARY=off: nothing was read from or written to "
    "$GB_HOME/library (by default ~/.getbrolls/library). Delete the variable to use it again."
)


def enabled():
    return (os.environ.get("GB_LIBRARY") or "").strip().lower() != "off"


def library_dir():
    return home_dir() / "library"


def index_path():
    return library_dir() / "index.json"


def _roteiro_names_a_client(project):
    """The ROTEIRO.md of getbrolls has a `cliente:` line with a value that the parser dropped."""
    if not roteiro_frontmatter.is_roteiro(project):
        return False
    try:
        text = roteiro_frontmatter.roteiro_path(project).read_text(encoding="utf-8-sig")
    except (OSError, UnicodeDecodeError):
        return False
    lines = text.replace("\r\n", "\n").split("\n")
    meta, _, errors = roteiro_frontmatter.parse_frontmatter(lines)
    return "cliente" not in meta and any(
        0 < number <= len(lines) and roteiro_frontmatter.frontmatter_key(lines[number - 1]) == "cliente"
        for number, _ in errors
    )


def project_client(project):
    """`(slug, problem)` of the client that the `project.json` of `project` declares.

    Without a project, without `project.json` or without `client` in it, the slug is `None`: the
    person's own context. `problem` is the reason when the file could not be read (the slug is
    `None` and the caller that writes refuses, instead of writing an entry that would apply to everyone).
    A layout 0 project (without `project.json`) has the client in the `cliente` of ROTEIRO.md, as
    `migrate` and `export` read it; a `cliente` that is not a slug is a `problem`, never the person's context.
    """
    if project is None:
        return None, None
    found = layout.info(project)
    if found.problem:
        return None, found.problem
    if found.doc is None:
        from .migrate import _roteiro_client  # local: migrate imports clients and runtime

        declared = _roteiro_client(Path(project))
        if declared is None and _roteiro_names_a_client(Path(project)):
            return (
                None,
                'the "cliente" of ROTEIRO.md is not a valid slug; run `roteiro --action check --project PROJECT`',
            )
    else:
        declared = found.doc.get("client")
    try:
        return layout.check_client(declared, "client"), None
    except ValueError as error:
        return None, str(error)


def _recording_client(project):
    """The client under which a new entry is written; refuses when there is no way to know."""
    client, problem = project_client(project)
    if problem:
        raise ValueError(
            f"The client of this project could not be read from project.json or ROTEIRO.md ({problem.rstrip('.')}). "
            "Fix it before you save to the library: without it there is no way to know which client the entry "
            "belongs to."
        )
    return client


def _visible(item, client):
    """The entry belongs to the person (no client) or to the client of whoever asks."""
    return item.get("client") in (None, client)


def _scope(client):
    """The `scope` field of the answer: it only appears inside a client's project."""
    return {"scope": f"client:{client}"} if client else {}


def answer(**extra):
    """Every answer of the library says plainly that rights do not travel with it."""
    return {"rights_not_transferable": True, "enabled": enabled(), **extra}


def _off(**extra):
    return {**answer(**extra), "note": OFF_NOTE}


def load_index():
    path = index_path()
    if not enabled() or not strict_exists(path):
        return empty_index()
    try:
        data = json_read.read(path)
    except json_read.JsonReadError as exc:
        if exc.reason == "not_regular":
            # A folder or FIFO in place of the index is I/O (IO_ERROR), as in a direct read: no advice to delete it.
            raise OSError(errno.EINVAL, "not a regular file", str(path)) from None
        raise ValueError(
            f"{labels.shown(path)} is not valid JSON. Keep the file and fix it, or "
            "delete it to start a new library; no project depends on it."
        ) from None
    current = schemas.version("library_index")
    invalid = (
        f"{labels.shown(path)} is not a library of version {current}. Keep the "
        "file and fix it, or delete it to start a new library."
    )
    if not isinstance(data, dict):
        raise ValueError(invalid)  # noqa: TRY004 - CLI contract: invalid data is ValueError (INVALID_DATA)
    versioning.read_version(data, labels.shown(path), current, invalid=invalid)
    for key, value in empty_index().items():
        data.setdefault(key, value)
    if jsonschema.errors(data, schemas.load("library_index")):
        raise ValueError(invalid)
    return data


def _write_private(path, text):
    """Atomic write with 0600: the library is personal and is never left half written.

    The temporary file has the pid and a random suffix: two writes at the same time never
    compete for the same file or delete each other's `.tmp`.
    """
    effects.mkdir(path.parent, parents=True, exist_ok=True, mode=0o700)
    temp = path.with_name(f"{path.name}.{os.getpid()}.{uuid.uuid4().hex[:8]}.tmp")
    with effects.op("fs.write", path):
        try:
            with open(  # noqa: PTH123 - wraps an os.open() fd (explicit flags/mode), no Path equivalent
                os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600),
                "w",
                encoding="utf-8",
                newline="\n",
            ) as f:
                effects.make_private(temp)
                f.write(text)
                f.flush()
                os.fsync(f.fileno())
            temp.chmod(0o600)
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)


def save_index(data):
    _write_private(
        index_path(), json.dumps(versioning.stamp(data, schemas.version("library_index")), ensure_ascii=False, indent=2)
    )


# Folder lock: a file created with O_EXCL, which works the same on Windows.
LOCK_TIMEOUT_S = 10.0
STALE_LOCK_S = 60.0
# An `index.lock.stale.*` leftover older than this is one that no process would treat as a fresh lock: whoever renames
# only puts back a lock of up to STALE_LOCK_S, and the slack covers its window and the clock of another machine.
STALE_GRAVE_S = 2 * STALE_LOCK_S
LOCK_NAME = "index.lock"
MAX_QUERIES = 500
MAX_QUERY_CHARS = 200


def _clean_query(query):
    """The search as it goes into the shared index: without control characters or line breaks
    (they become a space, repeated spaces become one) and with at most `MAX_QUERY_CHARS` characters.
    The words of the search stay as the person wrote them."""
    flat = "".join(" " if unicodedata.category(ch) in ("Cc", "Zl", "Zp") else ch for ch in str(query or ""))
    return " ".join(flat.split())[:MAX_QUERY_CHARS].strip()


def _create_lock(path):
    """Create the lock of the index with O_EXCL and return its `(st_dev, st_ino)`; `FileExistsError` if it exists."""
    # effect-exempt: O_EXCL lock file of the library index; a lock that stays busy logs library_lock
    fd = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        created = os.fstat(fd)
    finally:
        os.close(fd)
    return created.st_dev, created.st_ino


def _recreate_lock(path, stamp):
    """Put the lock (an empty file) back at its name with no hardlink, with the age of `stamp`: O_EXCL never overwrites.

    `FileExistsError` means that the name is already taken; any other `OSError` is raised too, and the name stays empty.
    """
    _create_lock(path)
    with contextlib.suppress(OSError):
        os.utime(path, (stamp.st_atime, stamp.st_mtime))


def _restore_fresh(grave, path, stamp):
    """Put back at its name the fresh lock of another process, taken by mistake; return `(error, aside)`.

    With `link` the lock comes back with the same inode. Without it (exFAT, some network folders) it is created again
    with O_EXCL and the same age: its owner releases another inode and does not delete it, so it has no owner until it
    gets old, as the original would (a known limit without a hardlink; only availability, the exclusion holds). If a
    third process already took the name (`FileExistsError`), the other one's lock stays aside in `grave`, never deleted.
    Any other failure leaves the name empty with the owner still inside: `aside` is true and the caller must not create
    the lock.
    """
    try:
        effects.link(grave, path)
    except OSError as error:
        try:
            _recreate_lock(path, stamp)
        except FileExistsError:
            logs.event(_log, logging.WARNING, "library_lock", fresh_lock_kept=True, reason=labels.reason(error))
            return None, False
        except OSError as failed:
            logs.event(_log, logging.WARNING, "library_lock", fresh_lock_aside=True, reason=labels.reason(failed))
            return failed, True
        logs.event(_log, logging.WARNING, "library_lock", fresh_lock_restored=True, reason=labels.reason(error))
    with contextlib.suppress(OSError):
        effects.unlink(grave)
    return None, False


def _take_over_stale(path):
    """Take an old lock out of the way without ever deleting a fresh one; return `(error, aside)`.

    The lock is renamed to a name that only this process has and only then examined again, once: if another process
    replaced it with a fresh lock between the check and the rename, it goes back to its place (`_restore_fresh`) instead
    of being deleted. `error` is the `OSError` that prevented the takeover: a failed rename does not spin, it goes on to
    the deadline. `aside` says that the fresh lock of another process could not go back to its name: entering now would
    break the exclusion.
    """
    grave = path.with_name(f"{path.name}.stale.{os.getpid()}.{uuid.uuid4().hex[:8]}")
    try:
        effects.rename(path, grave)
    except FileNotFoundError:
        return None, False  # another process already took it
    except OSError as error:
        return error, False
    try:
        stamp = grave.stat()
    # lenient: a taken-over lock it cannot stat is treated as the stale one it was taken for
    except OSError:
        stamp = None
    if stamp is not None and time.time() - stamp.st_mtime <= STALE_LOCK_S:
        return _restore_fresh(grave, path, stamp)
    with contextlib.suppress(OSError):
        effects.unlink(grave)
    return None, False


def _sweep_graves(folder):
    """Delete the `index.lock.stale.*` leftovers older than STALE_GRAVE_S; only runs while holding the lock.

    A leftover stays when a process dies between the rename and the delete, or when the fresh lock of another one stayed
    aside. A recent one may be in the middle of another process's takeover, so it stays; an old one would be deleted by
    that process too. Only a regular file, never a folder or a link; one that cannot be deleted stays for the next time.
    """
    try:
        graves = list(folder.glob(f"{LOCK_NAME}.stale.*"))
    except OSError:
        return  # the folder could not be listed: the write goes on, the leftovers stay for the next time
    swept = 0
    now_s = time.time()
    for grave in graves:
        try:
            seen = grave.lstat()
        # lenient: a leftover that vanished or cannot be read is left for the next sweep
        except OSError:
            continue
        if not stat.S_ISREG(seen.st_mode) or now_s - seen.st_mtime <= STALE_GRAVE_S:
            continue
        try:
            effects.unlink(grave)
        except OSError:
            continue
        swept += 1
    if swept:
        logs.event(_log, logging.INFO, "library_lock", stale_swept=swept)


def _lock_identity(path):
    """`(st_dev, st_ino)` of the file at the name, read with `fstat` as at creation (on Windows `stat` differs)."""
    fd = os.open(path, os.O_RDONLY)
    try:
        seen = os.fstat(fd)
    finally:
        os.close(fd)
    return seen.st_dev, seen.st_ino


def _release_lock(path, owned):
    """Delete the lock only if it is still the one this process created (`st_dev`/`st_ino`), never another's by name."""
    try:
        found = _lock_identity(path)
    except OSError:
        return  # gone or cannot be identified: it stays, and expires in STALE_LOCK_S like any other
    if found != owned:
        logs.event(_log, logging.WARNING, "library_lock", foreign_lock_kept=True)
        return
    with contextlib.suppress(OSError):
        effects.unlink(path)


def _is_stale(path):
    """The lock at the name is past STALE_LOCK_S; one that cannot be examined counts as fresh (it ends in LOCKED)."""
    try:
        return time.time() - path.stat().st_mtime > STALE_LOCK_S
    # lenient: stale-lock probe: a lock it cannot stat counts as fresh, so the wait ends in LOCKED
    except OSError:
        return False


@contextlib.contextmanager
def _locked():
    """Serialize read → change → write; without this, two writes lose an entry."""
    path = library_dir() / LOCK_NAME
    effects.mkdir(path.parent, parents=True, exist_ok=True)
    started = time.monotonic()
    deadline = started + LOCK_TIMEOUT_S
    blocked, aside = None, False
    while True:
        # With the fresh lock of another process aside and the name empty, creating the lock here would let both in.
        if not aside:
            try:
                owned = _create_lock(path)
                break
            except FileExistsError:
                if _is_stale(path):
                    # Left by a process that died halfway: nobody renews it.
                    blocked, aside = _take_over_stale(path)
                    if blocked is None:
                        continue
        if time.monotonic() > deadline:
            logs.event(
                _log,
                logging.WARNING,
                "library_lock",
                waited_ms=round((time.monotonic() - started) * 1000),
                timeout=True,
            )
            raise LockedError(
                f"{labels.shown(path)} has been locked for too long by another getbrolls. "
                f"Wait for the other run to finish or delete that file.{_locked_detail(blocked, aside)}"
            ) from None
        time.sleep(0.02)
    logs.event(
        _log,
        logging.DEBUG,
        "library_lock",
        waited_ms=round((time.monotonic() - started) * 1000),
        timeout=False,
    )
    try:
        _sweep_graves(path.parent)
        yield
    finally:
        _release_lock(path, owned)


def _locked_detail(blocked, aside):
    """The reason, at the end of the LOCKED message, when the takeover of an old lock failed."""
    if blocked is None:
        return ""
    if aside:
        return f" The lock of another run could not be put back: {labels.reason(blocked)}."
    return f" Could not remove the old lock: {labels.reason(blocked)}."


def _update(mutate):
    """Apply a change to the whole index under the lock, and return what the change returns."""
    with _locked():
        data = load_index()
        result = mutate(data)
        save_index(data)
    return result


def _write_note(text):
    """A long note becomes a file; the index keeps only the relative path."""
    digest = hashlib.sha256(text.strip().encode("utf-8")).hexdigest()[:16]
    relative = f"notes/{digest}.md"
    _write_private(library_dir() / relative, text.strip() + "\n")
    return relative


def _normalise(text):
    text = unicodedata.normalize("NFKD", str(text or "").lower())
    text = "".join(c for c in text if not unicodedata.combining(c))
    return "".join(c if c.isalnum() else " " for c in text)


def _tokens(text):
    return {t for t in _normalise(text).split() if t}


def _count_provider(data, provider, outcome, at, client):
    """Add to the stored counter of the source. Only the person's own context writes here: the counter of a client
    is rebuilt from its searches (`_provider_counts`), so no search of a client
    stays in the counter after the limit of searches drops it."""
    if client is not None:
        return
    counts = data["providers"].setdefault(provider, {"outcomes": {"hit": 0, "miss": 0}, "last_at": None})
    counts["outcomes"][outcome] = counts["outcomes"].get(outcome, 0) + 1
    counts["last_at"] = at


# pylint: disable-next=too-many-arguments
def learn_query(  # noqa: PLR0913 - the four fields of a search record, `auto`, and the project that names its client
    query, provider, outcome, note=None, auto=False, *, project=None
):
    """Record that a search paid off or not in a source (under the client of the project, if it has one)."""
    query = _clean_query(query)
    if not query:
        raise ValueError("Give the real search text in --query.")
    if outcome not in ("hit", "miss"):
        raise ValueError("--outcome accepts hit or miss.")
    provider = (provider or "").strip()
    if not provider:
        raise ValueError("Give the source in --provider.")
    if not enabled():
        result = _off(entry=None)
        logs.event(_log, logging.INFO, "library", action="learn", entries=0, disabled=True)
        return result
    client = _recording_client(project)
    note_path = _write_note(note) if (note or "").strip() else None

    def mutate(data):
        at = now()
        same = next(
            (
                q
                for q in data["queries"]
                if (q["query"], q["provider"], q["outcome"], bool(q.get("auto")), q.get("client"))
                == (query, provider, outcome, bool(auto), client)
            ),
            None,
        )
        if same is not None:
            # The same search repeated is a counter, not a new line: otherwise the
            # library grows without end and each `search` rewrites the whole index.
            same["count"] = same.get("count", 1) + 1
            same["at"] = at
            same["note"] = note_path or same.get("note")
            entry = same
        else:
            entry = {
                "query": query,
                "provider": provider,
                "outcome": outcome,
                "count": 1,
                "at": at,
                "note": note_path,
            }
            if auto:
                # Marked because nobody typed it: it came from a real provider failure.
                entry["auto"] = True
            if client:
                entry["client"] = client
            data["queries"].append(entry)
        if len(data["queries"]) > MAX_QUERIES:
            # Limit: what nobody typed goes first, from the oldest to the newest.
            order = sorted(
                range(len(data["queries"])),
                key=lambda i: (
                    not data["queries"][i].get("auto"),
                    data["queries"][i].get("at") or "",
                ),
            )
            drop = set(order[: len(data["queries"]) - MAX_QUERIES])
            data["queries"] = [q for i, q in enumerate(data["queries"]) if i not in drop]
        _count_provider(data, provider, outcome, at, client)
        return entry

    result = answer(entry=_update(mutate))
    logs.event(_log, logging.INFO, "library", action="learn", entries=1, disabled=False)
    return result


def learn_preference(text, by=None, project=None):
    """Save an editorial preference said by a person (under the client of the project, if it has one)."""
    text = (text or "").strip()
    if len(text) < 5:  # noqa: PLR2004 - matches the "at least 5 characters" message below
        raise ValueError("Write the preference the way it was said, with at least 5 characters.")
    if not enabled():
        result = _off(entry=None)
        logs.event(_log, logging.INFO, "library", action="learn", entries=0, disabled=True)
        return result
    entry = {"text": text, "by": (by or "").strip() or None, "at": now()}
    client = _recording_client(project)
    if client:
        entry["client"] = client

    def mutate(data):
        data["preferences"].append(entry)
        return entry

    result = answer(entry=_update(mutate))
    logs.event(_log, logging.INFO, "library", action="learn", entries=1, disabled=False)
    return result


def asset_id(source_url, clip_signature):
    return hashlib.sha256(json.dumps([source_url, clip_signature], sort_keys=True).encode()).hexdigest()[:16]


def learn_from_candidate(project, ident, shot=None):
    """Copy the editorial pointer of a candidate already remembered in the project.

    The source is `references.json` (the human decision already recorded by `remember`)
    plus the candidate of the ledger. No `rights.evidence` and no `approval`:
    what goes into the library does not allow anything to be collected anywhere.
    """
    from .ledger import Ledger
    from .review import project_id

    ledger = Ledger(project)
    c = ledger.get(ident)
    items = load_references(ledger.root).get("items", [])
    references = [r for r in items if r.get("id") == ident]
    if not references:
        raise ValueError(
            "This candidate has no decision recorded in the project memory yet. "
            "Run `remember --candidate " + quote_arg(ident) + " --decision approved --reason "
            '"…" --by NAME --project PROJECT` (or `--decision rejected`) before you save it to the library.'
        )
    reference = references[-1]
    if not enabled():
        result = _off(entry=None)
        logs.event(_log, logging.INFO, "library", action="learn", entries=0, disabled=True)
        return result
    from .models import signature

    client = _recording_client(project)
    entry = {
        "asset_id": asset_id(c.get("source_url"), signature(c)),
        "source_url": c.get("source_url"),
        "provider": c.get("provider"),
        "title": c.get("title"),
        "creator": c.get("creator", {}).get("name"),
        "license_name": c.get("rights", {}).get("license_name"),
        "license_url": c.get("rights", {}).get("license_url"),
        # Only the name of the basis declared in the project: it is a clue about where to look for the
        # conditions of use, never the proof of them.
        "rights_basis": c.get("rights", {}).get("basis"),
        "clip": {
            "start_s": c["segment"]["start_s"],
            "end_s": c["segment"]["end_s"],
            "signature": signature(c),
        },
        "tags": sorted(_tokens(c.get("title")) | _tokens(c.get("narration")))[:12],
        "decision": reference["decision"],
        "reason": reference["reason"],
        "by": reference["by"],
        "at": now(),
        "used_by": [],
    }
    if client:
        entry["client"] = client
    use = {"project_id": project_id(ledger), "shot": shot or c.get("shot"), "at": now()}

    def mutate(data):
        for existing in data["assets"]:
            if existing["asset_id"] == entry["asset_id"] and existing.get("client") == client:
                existing["used_by"].append(use)
                existing["decision"] = entry["decision"]
                existing["reason"] = entry["reason"]
                existing["by"] = entry["by"]
                existing["at"] = entry["at"]
                return existing
        entry["used_by"].append(use)
        data["assets"].append(entry)
        return entry

    result = answer(entry=_update(mutate))
    logs.event(_log, logging.INFO, "library", action="learn", entries=1, disabled=False)
    return result


def _score(term_tokens, text):
    found = term_tokens & _tokens(text)
    return len(found) / len(term_tokens) if term_tokens else 0.0


def _provider_counts(data, named, client):
    """Counters of the `named` sources: the stored ones (only the person's own) and, in a client's project,
    also the ones of the visible searches of that client (`data["queries"]` comes already filtered)."""
    counted = {
        name: {"outcomes": dict(counts["outcomes"]), "last_at": counts["last_at"]}
        for name, counts in data["providers"].items()
        if name in named
    }
    for q in data["queries"] if client else ():
        if q.get("client") == client and q.get("provider") in named:
            mine = counted.setdefault(q["provider"], {"outcomes": {"hit": 0, "miss": 0}, "last_at": None})
            mine["outcomes"][q["outcome"]] = mine["outcomes"].get(q["outcome"], 0) + q.get("count", 1)
            mine["last_at"] = max(mine["last_at"] or "", q.get("at") or "") or None
    return counted


def search(term, limit=5, project=None):
    """Look for assets, searches and preferences that already covered this subject.

    It answers only from the context of whoever asks: inside a client's project, what was saved
    under that client or without a client; outside one, only what was saved without a client. The answer has
    `scope: "client:<slug>"` when there is a client; without the key, the context is the person's own.
    """
    term = (term or "").strip()
    if not term:
        raise ValueError("Give the text to search for in --search.")
    # An unreadable project.json reads as the person's own context: what belongs to a client stays hidden.
    client = project_client(project)[0]
    if not enabled():
        result = _off(**_scope(client), assets=[], queries=[], providers={}, preferences=[])
        logs.event(_log, logging.INFO, "library", action="search", entries=0, disabled=True)
        return result
    wanted = topic_words(_tokens(term))
    data = load_index()
    # When the client also saved a shot, the copy without a client is hidden behind the client's copy.
    own = {a.get("asset_id") for a in data["assets"] if client and a.get("client") == client}
    data["assets"] = [
        a for a in data["assets"] if _visible(a, client) and (a.get("client") or a.get("asset_id") not in own)
    ]
    data["queries"] = [q for q in data["queries"] if _visible(q, client)]
    data["preferences"] = [p for p in data["preferences"] if _visible(p, client)]
    assets = sorted(
        (
            (
                a,
                _score(
                    wanted,
                    " ".join(
                        filter(None, [a.get("title"), a.get("reason"), a.get("source_url"), *(a.get("tags") or [])])
                    ),
                ),
            )
            for a in data["assets"]
        ),
        key=lambda pair: -pair[1],
    )
    queries = sorted(
        ((q, _score(wanted, q.get("query"))) for q in data["queries"]),
        key=lambda pair: -pair[1],
    )
    preferences = sorted(
        ((p, _score(wanted, p.get("text"))) for p in data["preferences"]),
        key=lambda pair: -pair[1],
    )

    def keep(pairs):
        return [dict(item, score=round(score, 3)) for item, score in pairs if score][:limit]

    found_assets, found_queries = keep(assets), keep(queries)
    found_preferences = keep(preferences)
    named = {item.get("provider") for item in found_assets + found_queries}
    result = answer(
        **_scope(client),
        term=term,
        assets=found_assets,
        queries=found_queries,
        preferences=found_preferences,
        providers=_provider_counts(data, named, client),
    )
    logs.event(
        _log,
        logging.INFO,
        "library",
        action="search",
        entries=len(found_assets) + len(found_queries) + len(found_preferences),
        disabled=False,
    )
    return result


def hints(query, limit=5, project=None):
    """Short hints to attach to `search`; silent when there is no library.

    Without `reason` and without `by`: those texts were written in another project, sometimes
    about another client. Whoever wants to read them asks on purpose, in `library --search`. The hints
    follow the same scope as `search`: they never bring an entry of another client.
    """
    if not enabled():
        logs.event(_log, logging.INFO, "library", action="hints", entries=0, disabled=True)
        return []
    try:
        found = search(query, limit=limit, project=project)
    except (ValueError, OSError) as error:
        # Non-fatal (hints are advisory), but a corrupted index must not look
        # identical to "nothing found" — surface it on the same warnings channel
        # every other command uses, naming the file so the person can act on it.
        from .runtime import record_warning

        record_warning(
            "LIBRARY_INDEX_UNREADABLE",
            f"The learning library ({labels.shown(index_path())}) could not be read; its hints are ignored in this "
            f"search: {labels.reason(error)}",
        )
        return []
    out = [
        {
            "kind": "asset",
            "source_url": a.get("source_url"),
            "provider": a.get("provider"),
            "title": a.get("title"),
            "decision": a.get("decision"),
            "rights_not_transferable": True,
        }
        for a in found["assets"]
    ]
    out.extend(
        {
            "kind": "query",
            "query": q.get("query"),
            "provider": q.get("provider"),
            "outcome": q.get("outcome"),
            "rights_not_transferable": True,
        }
        for q in found["queries"]
    )
    result = out[:limit]
    logs.event(_log, logging.INFO, "library", action="hints", entries=len(result), disabled=False)
    return result
