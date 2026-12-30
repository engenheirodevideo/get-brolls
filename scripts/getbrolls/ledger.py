"""Local manifest with recoverable writes and derived candidate snapshots."""

# pylint: disable=missing-function-docstring,too-many-branches,missing-class-docstring
# Legacy: occurrences that already existed (body identical to the code before 2.6.0).

import errno
import hashlib
import json
import uuid
from pathlib import Path
from typing import Any

from . import effects, json_read, versioning
from ._paths import plain_name, strict_exists, strict_is_file, strict_lexists
from .models import MEDIA_NAME_RULE, change_asked, id_stem, invalidate_approval, is_media_path, now, undecided
from .sdk import jsonschema, schemas


def digest(path):
    # lenient: the test for a pipe, which would wait for ever; opening the file raises for everything else
    if Path(path).is_fifo():
        raise OSError(errno.EINVAL, "It is a pipe, not a file", str(path))
    h = hashlib.sha256()
    with Path(path).open("rb") as f:
        for block in iter(lambda: f.read(1024 * 1024), b""):
            h.update(block)
    return h.hexdigest()


def atomic_write(path, text, *, unique=False):
    """Write all of `text` in one step (temporary file + replacement), in UTF-8 and with `\\n` as it is.

    It is `effects.write_atomic` (one `fs.write` line in getbrolls.log). Without `newline="\\n"`,
    Windows would change each `\\n` into `\\r\\n`: the file would differ from macOS and Linux. Whoever
    wants the original line ending (the CRLF of the reviewed ROTEIRO.md) puts it back in `text`. `unique=True` gives
    the temporary file a name that only this process has (`<name>.<uuid>.tmp`): two writers at the same time
    never write to the same temporary file."""
    effects.write_atomic(path, text, unique=unique)


def _published_name(name):
    """`clips/<file>` of a final clip: a single folder, without `..` and without the provisional mark."""
    from .layout import CLIPS_PREFIX, STAGED_CLIP_MARK

    tail = name.removeprefix(CLIPS_PREFIX) if isinstance(name, str) and name.startswith(CLIPS_PREFIX) else ""
    return plain_name(tail) and STAGED_CLIP_MARK not in tail


_INVALID_MANIFEST = (
    "manifest.json is not valid or not compatible. Keep the file and restore a valid copy; no data was reset."
)


_INVALID_JOURNAL = (
    "The recovery journal is not valid. Keep .pending-transaction.json and restore the project before you continue."
)

_INVALID_EVENTS = "events.jsonl is not valid. The history was kept; restore the log to finish the recovery."

_NOT_JSON = "manifest.json is not valid JSON. Keep the file and restore a valid copy."

_NOT_FINITE = (
    "manifest.json has a value that is not a number (NaN or Infinity). Keep the file and put the real number back, "
    "or restore a valid copy."
)

# Room for far more candidates than a project ever has: the limit is for a file that is not a manifest at all.
_STATE_MAX_BYTES = 256 * 1024 * 1024


def _read_state(path, refusal, non_finite=None) -> Any:
    """JSON of a state file of the project through the single reader; a refused document is `ValueError(refusal)`.

    A folder or a FIFO in place of the file is an I/O problem (IO_ERROR), as in a direct read."""
    try:
        return json_read.read_document(path, max_bytes=_STATE_MAX_BYTES)
    except json_read.JsonReadError as exc:
        raise ValueError(non_finite if non_finite and exc.reason == "non_finite" else refusal) from None


_PREVIEW_FILES = ("poster_path", "gif_path", "contact_sheet_path", "context_path")


def _check_media_paths(c):
    """Every file that the record names is one the Storyboard can show; the clip is one file of the clip folder."""
    from .layout import CLIPS_PREFIX

    files = {f"preview.{name}": (c["preview"].get(name), "a file in previews/ or in clips/") for name in _PREVIEW_FILES}
    files["output.path"] = (c["output"]["path"], "clips/<file>, one file name with no folder")
    for field, (path, place) in files.items():
        if path is None or (
            is_media_path(path) and (field != "output.path" or (path.startswith(CLIPS_PREFIX) and path.count("/") == 1))
        ):
            continue
        raise ManifestPathError(
            f"manifest.json is not valid: in the record {c['id']!r}, `{field}` is {path!r}, and it must be {place}. "
            f"{MEDIA_NAME_RULE}. Put the right name back, or restore a valid copy; no data was reset."
        )


class ManifestPathError(ValueError):
    """A record that names a file no page can show. The message says which one, so that it can be corrected."""


_MOST_SECONDS = 1e9


def _is_seconds(value):
    """A real, finite number: neither `true`, nor a text, nor the NaN that `json` accepts."""
    return type(value) in (int, float) and -_MOST_SECONDS < value < _MOST_SECONDS


def validate_manifest(data):  # noqa: C901, PLR0912 - existing size; validator with one check per manifest field
    # A manifest from before the field loads (missing = 1); one of a newer version is refused with its
    # own message, and any other value with the generic one.
    if isinstance(data, dict):
        versioning.read_version(data, "manifest.json", schemas.version("manifest"), invalid=_INVALID_MANIFEST)
    # A wrong type raises `TypeError` and a wrong value, `ValueError`: the `except` below
    # treats both (and `KeyError`) as the same refusal, with the usual message.
    try:
        if not isinstance(data, dict) or not isinstance(data.get("items"), list):
            raise TypeError
        # The manifest schema covers only the top; each item is still read by this validator (2.5, hand edits).
        if jsonschema.errors(data, schemas.load("manifest")):
            raise ValueError
        seen = set()
        for c in data["items"]:
            if not isinstance(c, dict) or not isinstance(c.get("id"), str) or not c["id"] or c["id"] in seen:
                raise ValueError
            seen.add(c["id"])
            for field in ("provider", "source_id", "title", "state"):
                if not isinstance(c.get(field), str):
                    raise TypeError
            # Older manifests on disk predate this field: only refuse a value that is
            # present and unrecognized, never its absence. Same strictness as the
            # top-level check above: `True == 1` and `1.0 == 1` must not pass as the
            # int `1`.
            if "schema_version" in c and (
                type(c["schema_version"]) is not int or c["schema_version"] != schemas.version("candidate")
            ):
                raise ValueError
            for field in (
                "media",
                "preview",
                "segment",
                "rights",
                "acquisition",
                "approval",
                "output",
                "creator",
                "match",
            ):
                if not isinstance(c.get(field), dict):
                    raise TypeError
            if not isinstance(c.get("delivery"), (dict, type(None))):
                raise TypeError
            for field in ("start_s", "end_s", "revision"):
                if field not in c["segment"]:
                    raise ValueError
            # They go into a suggested command, into FFmpeg and into sums: a text or a NaN there is a damaged manifest.
            times = [c["segment"]["start_s"], c["segment"]["end_s"], c.get("local_start_s"), c.get("local_duration_s")]
            if not all(value is None or _is_seconds(value) for value in times):
                raise ValueError
            if type(c["segment"]["revision"]) is not int or c["segment"]["revision"] < 0:
                raise ValueError
            if not isinstance(c["rights"].get("evidence"), list) or any(
                not isinstance(v, str) for v in c["rights"]["evidence"]
            ):
                raise ValueError
            for field in ("path", "sha256", "verified"):
                if field not in c["output"]:
                    raise ValueError
            delivery = c.get("delivery") or {}
            if any(
                not isinstance(value, (str, type(None)))
                for value in (c["output"]["sha256"], delivery.get("sha256"), delivery.get("sheet_sha256"))
            ):
                raise TypeError
            _check_media_paths(c)
    except ManifestPathError:
        raise
    except (ValueError, TypeError, KeyError):
        raise ValueError(_INVALID_MANIFEST) from None
    return data


_OTHER_METADATA = (
    "This insert already exists with different metadata. Use another --shot to record the new origin/context."
)


def _default_title(c):
    """The title of `c` for comparison: the Portuguese default of a direct link (2.6.x) reads as the English one."""
    from .providers import DIRECT_LABELS

    title = c.get("title")
    labels = DIRECT_LABELS.get(c.get("provider"))
    if labels is None or not isinstance(title, str) or not title.startswith(f"{labels[1]} · "):
        return title
    return labels[0] + title.removeprefix(labels[1])


def _same_title(old, new):
    """The title of `new` is the one that `old` has, or one of them is only the `YouTube · ID` that `resolve` writes
    while the page does not answer: the real one stays, and enters `old` while nothing was decided."""
    if _default_title(old) == _default_title(new):
        return True
    waiting = [
        c["provider"] in ("youtube", "tiktok", "instagram") and str(c.get("title")).endswith(f" · {c['source_id']}")
        for c in (old, new)
    ]
    if waiting[0] and undecided(old):
        old["title"] = new["title"]
        return True
    return waiting[1]


# The person's files that an item points to: where each one is and the hash that says which file it is.
_HASHED_FILES = tuple((f"{name}_path", f"{name}_sha256") for name in ("local", "context_image", "full_preview"))


def _follow_moved_files(old, new):
    """Give `old` the paths of `new` whose hash is the one already recorded: the same file, in another place.

    The path is not part of the signature of the approval, so the decisions stay."""
    for path, sha256 in _HASHED_FILES:
        if new.get(path) and new.get(sha256) and new[sha256] == old.get(sha256):
            old[path] = new[path]


def _type_read_from_the_name(old, new):
    """2.6.5 went by the name of the file: a photo named `.tif` or `.jfif` was a video for it, a video `.png` a photo.

    The same bytes are the same insert, and the content says what it is. Any other difference of type is another
    insert: the person chose it."""
    sha256 = old.get("local_sha256")
    return (
        old["provider"] == "local"
        and {old.get("asset_type"), new.get("asset_type")} == {"video", "image"}
        and sha256 is not None
        and sha256 == new.get("local_sha256")
    )


def _correct_type(old, new):
    """Make `old` the photo or the video that `new` says it is, and tell the person what happens to a decision.

    A photo has no range, and the preview is another one. An approval was about what the page showed: it has to be
    asked again. So does the answer to a request of the person, whose words stay. A rejection was about the picture,
    and nothing changes it."""
    from .runtime import record_warning

    is_photo = new["asset_type"] == "image"
    kind, was, how = ("photo", "video", "without a range") if is_photo else ("video", "photo", "with a range")

    status, asked, review = old["approval"]["status"], change_asked(old), old.get("review")
    if status == "rejected":
        said = "It is still rejected, as it was."
    else:
        invalidate_approval(old)
        if review:
            old["review"] = review
        said = f"Run `preview` on it again, {how}, show it to the person and ask for a decision."
        if status == "approved":
            said = f"The approval that it had was about the {was}, and no longer counts. " + said
        elif asked:
            said = f"What the person asked for on the Storyboard was about the {was}: the comment is kept. " + said
    old.update(asset_type=new["asset_type"], media=new["media"], preview=new["preview"])
    old["segment"] = {**new["segment"], "revision": old["segment"]["revision"] + 1}
    for measured in ("scan", "output_media"):
        old.pop(measured, None)
    record_warning(
        "FILE_TYPE_CORRECTED",
        f"{old['id']} is a {kind}, and version 2.6.5 or older recorded it as a {was}. The record was corrected. {said}",
    )


def _same_creator(old, new, given):
    """`new` names the creator that `old` has; `old` then gets what it did not have. `False` for another creator.

    A file of the person is compared whole. A source may leave a field out, which says nothing about the creator, and
    versions up to 2.6.5 read less of it: only one part of the NASA name, and the number of the TikTok account as the
    handle. `given`: the person typed the name (`--creator`), so it is never read as a better spelling of the old one.
    """
    was, found = old["creator"], new["creator"]
    if was == found or old["provider"] == "local":
        return was == found
    name, said = was.get("name"), found.get("name")
    if said and said != name:
        from .providers import names_part

        better = not given and old["provider"] == "nasa" and names_part(said, str(name).strip())
        if not (better if name else undecided(old)):
            return False
    if str(was.get("handle") or "").isdigit():
        was.pop("handle")
    if any(was.get(field) and found.get(field) not in (None, was[field]) for field in ("url", "handle")):
        return False
    was.update({field: found[field] for field in ("url", "handle") if found.get(field)})
    # The approval signs the name, and so does the page that is open: with a preview on show, only a missing one enters.
    on_show = old["segment"]["start_s"] is not None or old["preview"].get("poster_path")
    if said and undecided(old) and not (name and on_show):
        was["name"] = said
        if old["rights"].get("attribution") == name:
            old["rights"]["attribution"] = new["rights"].get("attribution")
    return True


class Ledger:
    def __init__(self, project, recover=True):
        """recover=False opens the manifest without creating folders or finishing pending writes."""
        self.root = Path(project).resolve() / "brolls"
        if recover:
            for directory in ("candidates", "previews"):
                effects.mkdir(self.root / directory, parents=True, exist_ok=True)
            self._make_clips_dir()
        self.path = self.root / "manifest.json"
        self.pending = self.root / ".pending-transaction.json"
        self.recovered = strict_exists(self.pending)
        if self.recovered and recover:
            self._finish_transaction()
            from .runtime import record_recovered, record_warning

            # The write finished here belongs to an earlier command, not to this one.
            record_recovered()
            record_warning(
                "RECOVERED_WRITE",
                "An interrupted write was recovered; the manifest, candidates and events are in sync.",
            )
        self.data = versioning.stamp(
            validate_manifest(_read_state(self.path, _NOT_JSON, _NOT_FINITE))
            if strict_exists(self.path)
            else {"items": []},
            schemas.version("manifest"),
        )
        self._approved = self._approvals()

    def _approvals(self):
        """The approvals in force, by id: the history keeps each one that a write takes away or replaces."""
        return {c["id"]: dict(c["approval"]) for c in self.data["items"] if c["approval"].get("status") == "approved"}

    def _replaced_approval(self, c):
        """The approval that this write takes from `c`, for its line of the history: name, words, channel and date."""
        was = self._approved.get(c["id"]) if c else None
        return {"replaced_approval": was} if was and was != c["approval"] else {}

    def get(self, ident):
        for c in self.data["items"]:
            if c["id"] == ident:
                return c
        raise ValueError("Candidate not found in this project.")

    def add(self, c, *, creator_given=False):
        if any(x["id"] == c["id"] for x in self.data["items"]):
            old = self.get(c["id"])
            photo = _type_read_from_the_name(old, c)
            # An import rerun must not silently discard new provenance.
            for field in (
                "source_url",
                "asset_type",
                "captured_at",
                "context_image_sha256",
                "full_preview_sha256",
            ):
                if c.get(field) != old.get(field) and not (photo and field == "asset_type"):
                    raise ValueError(_OTHER_METADATA)
            if not (_same_title(old, c) and _same_creator(old, c, creator_given)):
                raise ValueError(_OTHER_METADATA)
            _follow_moved_files(old, c)
            if photo:
                _correct_type(old, c)
            return old
        self.data["items"].append(c)
        return c

    def save(self, operation, c=None, *, publish=()):
        self.save_many(operation, [c] if c else [], publish=publish)

    def save_many(self, operation, candidates, *, publish=()):
        """Write the journal and finish the transaction.

        `publish` are clip names (`clips/<file>`) whose provisional cut (`<name>.staged<ext>`)
        receives the final name inside the transaction, after the journal and before the manifest: a SIGKILL
        at any point leaves the replacement to whoever opens the project next.
        """
        validate_manifest(self.data)
        ident = str(uuid.uuid4())
        events = [
            {
                "transaction": ident + ":" + str(i),
                "at": now(),
                "operation": operation,
                "id": c["id"] if c else None,
                "revision": c["segment"]["revision"] if c else None,
                "state": c["state"] if c else None,
                **self._replaced_approval(c),
            }
            for i, c in enumerate(candidates or [None])
        ]
        journal = versioning.stamp(
            {"data": self.data, "events": events, **({"publish": list(publish)} if publish else {})},
            schemas.version("pending_transaction"),
        )
        try:
            text = json.dumps(journal, ensure_ascii=False, indent=2, allow_nan=False)
        except ValueError:
            # Writing it would leave a manifest that no command can open.
            raise ValueError(
                "Nothing was written: a value of this candidate is not a number (NaN or Infinity). "
                "Check the range and what the source says about the duration and the size."
            ) from None
        atomic_write(self.pending, text)
        from .runtime import record_commit

        record_commit()  # Journal is durable, even if completing snapshots fails.
        self._approved = self._approvals()
        self._finish_transaction()

    def _make_clips_dir(self):
        """Create the folder of final clips of the layout (`brolls/clips/` in 0, `broll/` in 1).

        A clips folder that cannot be used (a link, a broken `project.json`) does not stop
        the command here: what writes the clip (`fetch`) is what refuses, saying the reason.
        """
        from . import layout, logs

        try:
            with logs.handled():  # a refusal here does not stop the command: only `fetch` really refuses
                folder = layout.clips_dir(self.root.parent)
        except ValueError:
            return
        effects.mkdir(folder, parents=True, exist_ok=True)

    def _publish_clips(self, names, data):
        """Give each provisional cut the final name that the journal recorded, never over a file that is there.

        It redoes without error what a SIGKILL left halfway: without a provisional file, the new name was
        already given (or the clip is gone, and `verify` drops the item); with both, the final file is the cut when
        it has the digest that `data`, the manifest of the journal, records. Any other file with that name is not
        ours to replace: it stays, with the cut and the journal, until the person moves it.
        """
        from . import layout

        digests = {c["output"]["path"]: c["output"]["sha256"] for c in data["items"]}
        for name in names:
            final = layout.clip_file(self.root.parent, name, for_write=True)
            staged = layout.staged_clip(final)
            if not strict_lexists(staged):
                continue
            if not strict_is_file(staged, follow_symlinks=False):  # a link (live or broken) or something else
                raise ValueError(
                    "The recovery journal was refused: the provisional cut in clips/ is not a regular "
                    "file (it is a link or something else). Keep .pending-transaction.json, restore "
                    "the project and run the command again."
                )
            if strict_is_file(final, follow_symlinks=False) and digest(final) == digests.get(name):
                effects.unlink(staged)
                continue
            try:
                effects.move_new(staged, final, operation="fs.replace")
            except FileExistsError:
                shown = layout.clip_label(self.root.parent, final)
                raise ValueError(
                    f"An interrupted write has to give the name `{shown}` to the clip that it collected, but another "
                    f"file has that name now. Nothing was overwritten. Move `{shown}` to another folder, or give it "
                    f"another name, and run the command again. Leave `{staged.name}` and .pending-transaction.json "
                    "where they are: they are the collected clip and the rest of the write."
                ) from None

    def _finish_transaction(self):
        transaction = _read_state(self.pending, _INVALID_JOURNAL)
        # A 2.5 journal does not have the field (counts as 1); a newer version gets its own message and stays in place.
        if isinstance(transaction, dict):
            versioning.read_version(
                transaction,
                ".pending-transaction.json",
                schemas.version("pending_transaction"),
                invalid=_INVALID_JOURNAL,
            )
        try:
            # The schema already requires `events` to be a list of objects with `transaction` as text.
            if jsonschema.errors(transaction, schemas.load("pending_transaction")):
                raise ValueError
            data = validate_manifest(transaction["data"])
            events = transaction["events"]
            publish = transaction.get("publish", [])
            if not isinstance(publish, list) or not all(_published_name(name) for name in publish):
                raise ValueError
        except (KeyError, ValueError, TypeError):
            raise ValueError(_INVALID_JOURNAL) from None
        # The final name of the clip comes before the manifest and outside `ledger.commit`: the new name writes
        # its own `fs.replace` line, and a failure in it does not go into the `count` of the batch.
        self._publish_clips(publish, data)
        # One `ledger.commit` line for the manifest, the candidates, the events and the end of the journal
        # (`count` = files written and deleted): a large project rewrites every candidate.
        with effects.batch("ledger.commit", self.path):
            atomic_write(self.path, json.dumps(data, ensure_ascii=False, indent=2))
            for c in data["items"]:
                path = self.root / "candidates" / (id_stem(c["id"]) + ".json")
                atomic_write(path, json.dumps(c, ensure_ascii=False, indent=2))
            event_path = self.root / "events.jsonl"
            try:
                prior = event_path.read_text(encoding="utf-8") if strict_exists(event_path) else ""
                known = {json.loads(line).get("transaction") for line in prior.split("\n") if line.strip()}
            except (ValueError, AttributeError):
                raise ValueError(_INVALID_EVENTS) from None
            extra = "".join(json.dumps(e, ensure_ascii=False) + "\n" for e in events if e["transaction"] not in known)
            if extra:
                atomic_write(
                    event_path,
                    prior + ("\n" if prior and not prior.endswith("\n") else "") + extra,
                )
            effects.unlink(self.pending)


def existing_project_id(project):
    """Project id: the one from `project.json` when valid, otherwise the `project_id` of the manifest
    if it is a valid uuid; otherwise `None`.

    It never creates a `project_id` and never raises: a manifest that is corrupted, unreadable or without
    the field returns `None`, because this is used for logging and a log can never break
    the command. A value that is not a uuid (for example, an old id written by hand) also
    returns `None`, so that arbitrary data from the manifest never goes into the log.
    """
    from . import layout

    try:
        declared = layout.project_id(project)
    except (OSError, ValueError):
        declared = None
    if declared is not None:
        return declared
    try:
        project_id = Ledger(project, recover=False).data.get("project_id")
    except (OSError, ValueError):
        return None
    if not isinstance(project_id, str):
        return None
    try:
        uuid.UUID(project_id)
    except ValueError:
        return None
    return project_id
