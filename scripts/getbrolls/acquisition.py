"""Private working sources for review; final clips remain approval-gated."""

import contextlib
import copy
import json
import logging
import os
import re
import tempfile
import time
import uuid
from pathlib import Path
from typing import NamedTuple

from . import effects, logs, versioning
from ._paths import quote_arg, strict_is_file
from .errors import PrerequisiteError
from .http import DOWNLOAD_MAX_BYTES
from .ledger import digest
from .media import NoVideoError, check_whole, probe
from .models import id_stem, now, undecided
from .runtime import ACTIVE, force_rmtree, record_warning
from .sdk import schemas

INDEX_NAME = "index.json"
ROUTE_PREFIX = "plugin:"
# Same limit as the core download (a single source: `http.DOWNLOAD_MAX_BYTES`): a plugin
# route does not bring a file larger than the core would download.
ROUTE_MAX_BYTES = DOWNLOAD_MAX_BYTES
# Key of the source index for the file that a `stage="fetch"` route already brought: separate
# from the key of the candidate, so `inspect`/`preview` never reuse the licensed file by
# mistake as working media; only `fetch` reads it.
FETCH_INDEX_SUFFIX = "#fetch"
_CACHE_SUFFIX_CHARS = frozenset("abcdefghijklmnopqrstuvwxyz0123456789")

log = logs.get("acquisition")


def _load_index(cache):
    path = cache / INDEX_NAME
    # lenient: optional source cache: one it cannot read means no reuse, the download goes on
    if not path.is_file():
        return {}
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as error:
        record_warning(
            "SOURCE_INDEX_UNREADABLE",
            f"The source index is not readable ({type(error).__name__}); treated as empty.",
        )
        return {}
    try:
        data = json.loads(text)
    except ValueError:
        record_warning(
            "SOURCE_INDEX_UNREADABLE",
            "The source index is corrupted (it is not valid JSON); renamed to .bad and treated as empty.",
        )
        with contextlib.suppress(OSError):
            effects.replace(path, path.with_name(path.name + ".bad"))
        return {}
    if not isinstance(data, dict):
        return {}
    # The version key is not an entry of the id map: it is read and dropped before the map is rebuilt. A newer
    # or malformed one means a file this version cannot read: treated as empty (the cache is rebuilt by the
    # next save), never a refusal, and the file is not renamed.
    try:
        versioning.read_version(data, "The source index", schemas.version("source_index"))
    except ValueError as error:
        record_warning("SOURCE_INDEX_UNREADABLE", f"{error} Treated as empty.")
        return {}
    data = {key: value for key, value in data.items() if key != versioning.FIELD}
    # Valid JSON with the wrong shape (a value that is not a list, an entry that is not an
    # object) would break every reader below on each run: such values and entries are dropped,
    # and the next `_save_index` writes the clean index back.
    return {
        key: [e for e in value if isinstance(e, dict)] if isinstance(value, list) else [] for key, value in data.items()
    }


def _save_index(cache, index):
    """Atomic write via a unique temp file (mkstemp, not a fixed name shared by every writer)."""
    # Only the core calls it, with what `_load_index` returned (always a dict): a wrong type is a bug, not bad data.
    if not isinstance(index, dict):
        raise TypeError("The source index is not valid: expected an object {candidate: [entries]}.")
    path = cache / INDEX_NAME
    document = versioning.stamp(index, schemas.version("source_index"))
    with effects.op("fs.write", path):
        fd, temp_name = tempfile.mkstemp(dir=str(cache), prefix=".index-", suffix=".tmp")
        temp = Path(temp_name)
        try:
            try:
                stream = os.fdopen(fd, "w", encoding="utf-8", newline="\n")
            except BaseException:
                # No stream owns it yet; an open handle would stop the `unlink` below on Windows. `io.open` may have
                # closed it already (it fails after the raw file exists): that `EBADF` must not replace the error.
                with contextlib.suppress(OSError):
                    os.close(fd)
                raise
            with stream:  # the only closer of the descriptor from here on
                effects.make_private(temp)  # on the empty file, before the first byte
                stream.write(json.dumps(document, ensure_ascii=False))
            temp.chmod(0o600)
            temp.replace(path)
        except BaseException:
            # Any failure (a `TypeError` from `json`, Ctrl-C) leaves no temp file; a cleanup that fails (an
            # antivirus holding it on Windows) must not hide the error that got us here.
            with contextlib.suppress(OSError):
                temp.unlink(missing_ok=True)
            raise


def _ensure_private_cache_dir(cache):
    """Create/reuse `.getbrolls-sources/` as 0700, same as `social.py`'s cache.

    `mkdir(exist_ok=True)` only applies `mode` to a directory it actually creates;
    an already-existing (looser) directory from before this fix would stay as-is
    without the explicit `chmod` below.
    """
    effects.mkdir(cache, mode=0o700, exist_ok=True)
    cache.chmod(0o700)


def _covers(entry, start, end):
    entry_start = entry.get("start")
    entry_duration = entry.get("duration")
    if entry_start is None or entry_duration is None:
        return False
    try:
        return entry_start <= start and end <= entry_start + entry_duration + 0.05
    except TypeError:
        return False


def _reuse_from_index(cache, candidate_id, start, end):
    """A prior segment for this candidate — any of them, not just the last one — that already
    covers [start, end]; None when nothing qualifies or the file no longer checks out."""
    index = _load_index(cache)
    for entry in index.get(candidate_id, []):
        if not isinstance(entry, dict) or not _covers(entry, start, end):
            continue
        raw = entry.get("path")
        # A value that is not text (a number, a list) comes from an index edited by hand: just skip it.
        if not isinstance(raw, str) or not raw:
            continue
        path = Path(raw)
        # lenient: optional source cache: one it cannot read means no reuse, the download goes on
        if not path.is_file():
            continue
        if digest(path) != entry.get("sha"):
            record_warning(
                "SOURCE_CACHE_STALE",
                f"The source cache of {candidate_id} has a different sha256; ignored, not reused.",
            )
            logs.event(log, logging.INFO, "source_cache", candidate=candidate_id, result="stale", reason="sha_mismatch")
            continue
        logs.event(log, logging.INFO, "source_cache", candidate=candidate_id, result="hit", reason="covers_range")
        return entry
    logs.event(log, logging.INFO, "source_cache", candidate=candidate_id, result="miss", reason="no_match")
    return None


class RoutedFile(NamedTuple):
    """File that a plugin route brought, already checked by the core."""

    path: Path
    license: str | None
    plugin: str


def route_name(candidate):
    """Name of the plugin route that delivers the file of this candidate; None for the core sources.

    Only reads the candidate: core sources never build the registry (nor run a plugin) here.
    """
    method = (candidate.get("acquisition") or {}).get("method")
    if isinstance(method, str) and method.startswith(ROUTE_PREFIX) and len(method) > len(ROUTE_PREFIX):
        return method[len(ROUTE_PREFIX) :]
    return None


def candidate_arg(candidate):
    """Id of the candidate, ready for a suggested command: quoted for the system's terminal when it needs it."""
    return quote_arg(str(candidate.get("id")))


def fetch_stage_message(candidate):
    """Message for a candidate whose route delivers the file only in `fetch`: how to review it now."""
    # A photo has no range: its reference preview goes without `--start/--end`.
    span = "" if (candidate.get("media") or {}).get("kind") == "image" else " --start START --end END"
    return (
        f"The source {candidate.get('provider')} delivers the file only in `fetch`, after the approval and the "
        "permit (downloading uses a license or quota). To review it now, use "
        f"`preview --candidate {candidate_arg(candidate)}{span} --reference-only`; "
        "then approve, permit and fetch."
    )


def license_evidence(plugin, text):
    """License evidence recorded by the plugin route, with the prefix that says where it came from."""
    from .sdk.guard import LICENSE_EVIDENCE_LABEL, plugin_evidence

    return plugin_evidence(LICENSE_EVIDENCE_LABEL, plugin, text)


def fetch_only(candidate):
    """Does the candidate have a file only in `fetch` (route `stage="fetch"`)? Read from the
    candidate itself (`preview.route_stage`, written by the core during the search), without building
    the registry: `status`/guidance never run plugin code to answer this."""
    return route_name(candidate) is not None and (candidate.get("preview") or {}).get("route_stage") == "fetch"


def _route_for(candidate):
    from .sdk.registry import get_registry

    name = route_name(candidate) or ""
    registry = get_registry()
    route = registry.route(name)
    owner = registry.owner("route", name)
    if route is None or owner is None:
        raise ValueError(
            f"The route {name} is not loaded: its plugin is off, suspended or failed. "
            "Run plugins --action list / doctor."
        )
    if registry.owner("provider", candidate.get("provider")) != owner:
        raise ValueError(f"The route {name} does not belong to the source {candidate.get('provider')}; search again.")
    return owner, name, route, registry.route_stage(name)


def verified_route_file(raw_path, workdir, owner, route):
    """The core checks what the route returned: a real file, inside the workdir, within the
    size limit and that ffprobe reads as a video or an image."""
    from .http import ProviderError

    root = Path(workdir).resolve()
    path = Path(raw_path)
    if not path.is_absolute():
        path = root / path
    # lenient: a link returned or cached in place of a file is refused or not reused, never followed
    if path.is_symlink():
        raise ProviderError(f"Plugin {owner}: the route {route} returned a symbolic link, not the file.")
    real = path.resolve()
    if not real.is_relative_to(root) or not strict_is_file(real):
        raise ProviderError(f"Plugin {owner}: the route {route} returned a file outside the working folder.")
    stat = real.stat()
    if stat.st_nlink != 1:
        raise ProviderError(
            f"Plugin {owner}: the route {route} returned a hardlink; copy the file to the working folder."
        )
    size = stat.st_size
    if not size:
        raise ProviderError(f"Plugin {owner}: the route {route} returned an empty file.")
    if size > ROUTE_MAX_BYTES:
        raise ProviderError(
            f"Plugin {owner}: the route {route} returned {size / (1024 * 1024):.1f} MB; "
            f"the limit is {ROUTE_MAX_BYTES // (1024 * 1024)} MB."
        )
    try:
        probe(real)
    except PrerequisiteError:
        raise  # a missing ffprobe belongs to the installation (exit 4), not to the plugin
    except ValueError as exc:
        raise ProviderError(
            f"Plugin {owner}: the route {route} returned something that is not a video or an image."
        ) from exc
    return real


class _ReportsReturn:  # pylint: disable=too-few-public-methods
    """The plugin route, calling `on_returned` as soon as `prepare` returns.

    From then on the license or the quota is already spent, even if the core refuses what the
    route returned (an invalid `RouteResult`, a file outside the folder, neither video nor image)."""

    def __init__(self, route, on_returned):
        self._route = route
        self._on_returned = on_returned

    def prepare(self, item, workdir):
        """Call the plugin route and then `on_returned`, as soon as the route returns."""
        result = self._route.prepare(item, workdir)
        self._on_returned()
        return result


@contextlib.contextmanager
def plugin_source(ledger, candidate, stage, on_returned=None):  # pylint: disable=too-many-locals
    """Run the plugin route in a folder of its own in `.getbrolls-sources/` and deliver the
    checked file; the folder goes away on exit, with or without an error.

    A `stage="fetch"` route consumes a license or quota: outside `fetch` it is not even called.
    `on_returned` is called as soon as `prepare` of the plugin returns, before the checks
    of the core.
    """
    from .sdk import guard

    owner, name, route, route_stage = _route_for(candidate)
    if route_stage == "fetch" and stage != "fetch":
        raise ValueError(fetch_stage_message(candidate))
    cache = ledger.root.parent / ".getbrolls-sources"
    _ensure_private_cache_dir(cache)
    workdir = cache / f"plugin-{owner}-{uuid.uuid4().hex}"
    effects.mkdir(workdir, mode=0o700)
    started = time.monotonic()
    try:
        called = route if on_returned is None else _ReportsReturn(route, on_returned)
        raw_path, license_text = guard.route_call(owner, name, called, copy.deepcopy(candidate), workdir)
        try:
            path = verified_route_file(raw_path, workdir, owner, name)
        except ValueError as exc:
            logs.event(log, logging.WARNING, "plugin_call_failed", plugin=owner, route=name, error=type(exc).__name__)
            raise
        logs.event(
            log,
            logging.INFO,
            "plugin_route",
            plugin=owner,
            route=name,
            stage=stage,
            bytes=path.stat().st_size,
            ms=round((time.monotonic() - started) * 1000),
        )
        yield RoutedFile(path, license_text, owner)
    finally:
        force_rmtree(workdir)


class FetchedSource(NamedTuple):
    """File that the `fetch` route brought, already in the private cache of the project."""

    path: Path
    license: str | None
    plugin: str
    duration_s: float | None
    reused: bool


def _cache_suffix(path):
    suffix = Path(path).suffix.lower()
    if 1 < len(suffix) <= 9 and set(suffix[1:]) <= _CACHE_SUFFIX_CHARS:  # noqa: PLR2004 - the dot + 1 to 8 characters
        return suffix
    return ".bin"


_CACHE_NAME_RE = re.compile(r"[A-Za-z0-9._-]+")


def _fetched_in_cache(cache, raw):
    """File of a `fetch` entry inside the cache folder of THIS project.

    The entry keeps only the file name (relative to the cache). An old entry with an
    absolute path counts by its file name, looked up here: a project that was moved
    still finds its own file, and a copy of the project never reads the cache of the
    original project."""
    if not isinstance(raw, str) or not raw:
        return None
    name = re.split(r"[\\/]", raw)[-1]
    # Only the name format that the core itself writes (`<stem>-fetch-<sha><ext>`): no
    # `C:x.mp4`, `.`/`..` or other character; and never a symbolic link planted in the cache.
    if name in (".", "..") or not _CACHE_NAME_RE.fullmatch(name):
        return None
    path = cache / name
    # lenient: a link returned or cached in place of a file is refused or not reused, never followed
    if path.is_symlink():
        return None
    return path


def _reuse_fetched(cache, candidate):
    key = candidate["id"] + FETCH_INDEX_SUFFIX
    # `_load_index` already dropped every entry that is not an object.
    for entry in _load_index(cache).get(key, []):
        path = _fetched_in_cache(cache, entry.get("path"))
        # lenient: cached fetch: reused only when it can be read and its sha256 matches
        if path is not None and path.is_file() and digest(path) == entry.get("sha"):
            logs.event(log, logging.INFO, "source_cache", candidate=candidate["id"], result="hit", reason="route_fetch")
            license_text = entry.get("license")
            duration = entry.get("duration")
            return FetchedSource(
                path,
                license_text if isinstance(license_text, str) else None,
                str(entry.get("plugin") or ""),
                duration if isinstance(duration, (int, float)) else None,
                True,
            )
    return None


def route_consumed_message(candidate, consumed_at):
    """Message for a license already consumed whose file is gone from the cache: the route never runs again."""
    return (
        f"The license of the source {candidate.get('provider')} for {candidate.get('id')} was already consumed at "
        f"{consumed_at}, and the licensed file is no longer in the project's private cache "
        "(.getbrolls-sources/). The route was not run again: that would consume another license or quota. "
        "Restore the project's .getbrolls-sources/ folder. Or, if the person confirms a new acquisition, "
        f"run `fetch --candidate {candidate_arg(candidate)} --reacquire`."
    )


def route_started_message(candidate, started_at):
    """Message for a `fetch` route that started and left no file in the cache: it never runs again by itself."""
    return (
        f"The route of the source {candidate.get('provider')} for {candidate.get('id')} started at {started_at} "
        "and the file did not reach the project's private cache: the command was interrupted, or the core refused "
        "what the route returned. The license or quota may already have been consumed, so the route was not run again. "
        f"If the person confirms a new acquisition, run `fetch --candidate {candidate_arg(candidate)} --reacquire`."
    )


def _save_route_mark(ledger, candidate, operation):
    """Write the mark that the route started, without setting `state_committed`.

    The mark is internal control: it does not change the review page. If it counted as a
    write, an error after it would come out with `state_committed=true` and the hint to run
    `review`, with nothing to generate again."""
    current = ACTIVE.get()
    committed = current.get("state_committed") if current is not None else None
    try:
        ledger.save(operation, candidate)
    finally:
        if current is not None:
            current["state_committed"] = committed


@contextlib.contextmanager
def _route_started(ledger, candidate, consumed_at):
    """Write `acquisition.route_started_at` in the ledger before the `fetch` route runs.

    If the process dies between the route consuming the license and the file entering the
    cache, the next `fetch` finds the mark and refuses without calling the route again
    (`--reacquire` allows it). Only an error of the route's own code, before `prepare`
    returns, removes the mark: the route said that it failed, and a retry may call it, as
    before. The returned list gets an item when `prepare` returns: from then on the license
    or the quota is already spent, and the mark stays even if the core refuses what the
    route returned."""
    acquired = candidate["acquisition"]
    before = {key: acquired[key] for key in ("route_started_at", "route_consumed_at") if key in acquired}
    if consumed_at and not acquired.get("route_consumed_at"):
        # `--reacquire` after an interrupted route: the first license counts as consumed,
        # and this acquisition goes into `route_reacquired_at`.
        acquired["route_consumed_at"] = consumed_at
    acquired["route_started_at"] = now()
    _save_route_mark(ledger, candidate, "fetch-route-start")
    returned = []
    try:
        yield returned
    except Exception:
        if not returned:
            for key in ("route_started_at", "route_consumed_at"):
                acquired.pop(key, None)
            acquired.update(before)
            _save_route_mark(ledger, candidate, "fetch-route-undo")
        raise


def fetch_routed_source(ledger, candidate, reacquire=False):  # pylint: disable=too-many-locals
    """The file of the `fetch` route, brought only once.

    The route consumes a license or quota: the checked file goes to the private cache
    `.getbrolls-sources/` (index by candidate + sha, with a key separate from the working
    media) and the license is kept with it, BEFORE this returns, so any later refusal
    (image extension, cut, copy) does not lose that record.
    A `fetch` that fails later is repeated and reuses this file: the route is not called
    again (the extension of the image from the route is only checked by the caller, after
    the cache and the license are already written)."""
    cache = ledger.root.parent / ".getbrolls-sources"
    _ensure_private_cache_dir(cache)
    reused = _reuse_fetched(cache, candidate)
    if reused is not None:
        return reused
    acquired = candidate.setdefault("acquisition", {})
    consumed_at = acquired.get("route_consumed_at")
    # A route that started and never left the file in the cache (Ctrl+C, a killed process, or
    # a file refused by the core after the license was spent) counts as consumed.
    started_at = acquired.get("route_started_at")
    if (consumed_at or started_at) and not reacquire:
        # License already consumed and cache lost (folder deleted, project moved):
        # never call the route again without an explicit `--reacquire`.
        logs.event(log, logging.WARNING, "route_refused", candidate=candidate["id"], reason="license_consumed")
        if consumed_at:
            raise ValueError(route_consumed_message(candidate, consumed_at))
        raise ValueError(route_started_message(candidate, started_at))
    with (
        _route_started(ledger, candidate, consumed_at or started_at) as returned,
        plugin_source(ledger, candidate, "fetch", on_returned=lambda: returned.append(True)) as routed,
    ):
        suffix = _cache_suffix(routed.path)
        info = probe(routed.path)
        sha = digest(routed.path)
        final = cache / (id_stem(candidate["id"]) + "-fetch-" + sha + suffix)
        # lenient: content-addressed cache name: on a locked cache the replace below raises
        if not final.exists():
            effects.make_private(routed.path)  # private before it takes the cache name (its writer made it)
            effects.replace(routed.path, final)
            final.chmod(0o600)
        elif digest(final) != sha:
            raise ValueError("The media cache is inconsistent; it was not overwritten.")
        plugin, license_text = routed.plugin, routed.license
    index = _load_index(cache)
    entries = index.setdefault(candidate["id"] + FETCH_INDEX_SUFFIX, [])
    entries[:] = [e for e in entries if isinstance(e, dict) and e.get("sha") != sha]
    entries.append(
        {
            "path": final.name,
            "sha": sha,
            "duration": info["duration_s"],
            "plugin": plugin,
            "license": license_text,
        }
    )
    _save_index(cache, index)
    return FetchedSource(final, license_text, plugin, info["duration_s"], False)


def direct_media(candidate):
    """Does the source publish the file itself (mp4/jpg) instead of a page for yt-dlp?

    This is the case of the NASA archive and of the stock libraries: `source_url` is the page
    of the item, and sending it to yt-dlp returns "Unsupported URL". A candidate with a `media_url`
    that is not a yt-dlp route is read from the file itself, and so is one with a plugin route:
    the file comes through the route, never through yt-dlp.
    """
    if route_name(candidate) is not None:
        return True
    return bool(candidate.get("media_url")) and (candidate.get("acquisition") or {}).get("method") != "yt-dlp"


def _log_reused(candidate_id, reused_path):
    """Log `source_materialized` for a source reused from the cache (`kind=local`)."""
    logs.event(
        log,
        logging.INFO,
        "source_materialized",
        candidate=candidate_id,
        # lenient: log field only: size of the reused file or None
        bytes=reused_path.stat().st_size if reused_path.is_file() else None,
        ms=0,
        kind="local",
    )


def _move_into_cache(cache, candidate_id, target, sha, suffix):
    """Move `target` to the cache under the name `<id>-<sha><suffix>` and return that path.

    A file with that name and other content is never overwritten: it becomes an error."""
    final = cache / (id_stem(candidate_id) + "-" + sha + suffix)
    # lenient: content-addressed cache name: on a locked cache the replace below raises
    if not final.exists():
        effects.make_private(target)  # private before it takes the cache name (its writer made it)
        effects.replace(target, final)
        final.chmod(0o600)
    elif digest(final) != sha:
        logs.event(
            log, logging.WARNING, "source_cache", candidate=candidate_id, result="stale", reason="digest_mismatch"
        )
        raise ValueError("The media cache is inconsistent; it was not overwritten.")
    return final


def _remember_in_cache(cache, candidate_id, final, entry, started):
    """Log `source_materialized` (`kind=remote`) and keep `final` in the index of the cache.

    `entry` brings the `sha`, `start` and `duration` of the file, in source time."""
    logs.event(
        log,
        logging.INFO,
        "source_materialized",
        candidate=candidate_id,
        bytes=final.stat().st_size,
        ms=round((time.monotonic() - started) * 1000),
        kind="remote",
    )
    index = _load_index(cache)
    entries = index.setdefault(candidate_id, [])
    entries[:] = [e for e in entries if isinstance(e, dict) and e.get("sha") != entry["sha"]]
    entries.append({"path": str(final.resolve()), **entry})
    _save_index(cache, index)


def _direct_download(candidate, refresh):
    """What `cache_direct_media` downloads: the refreshed item (with the other versions of the
    NASA file in `media_url_fallbacks`) or `{"media_url": ...}` from the candidate itself."""
    url = candidate.get("media_url")
    fresh = {}
    if refresh:
        from .providers import refresh as refresh_candidate

        fresh = refresh_candidate(candidate) or {}
        url = fresh.get("media_url") or url
    if not url:
        raise ValueError("The file is no longer available at the source.")
    return fresh if fresh.get("media_url") else {"media_url": url}


def _download_direct(rendition, target):
    """Download `rendition` to `target` and return `target`.

    As in `fetch`: a NASA file brings its other versions in `media_url_fallbacks`,
    and over the download limit the next one is used."""
    from .http import download_rendition

    download_rendition(rendition, target)
    return target


def cache_direct_media(ledger, candidate, refresh=True, stage="inspect"):
    """Download the direct file once to the private cache and return the local path.

    It only touches the cache: nothing is written in the candidate nor in `brolls/`, so `inspect`
    stays read only for the decision, the range and the rights.
    """
    cache = ledger.root.parent / ".getbrolls-sources"
    _ensure_private_cache_dir(cache)
    reused = _reuse_from_index(cache, candidate["id"], 0, 0)
    if reused is not None:
        _log_reused(candidate["id"], Path(reused["path"]))
        return Path(reused["path"])
    rendition = None if route_name(candidate) is not None else _direct_download(candidate, refresh)
    started = time.monotonic()
    with effects.temp_dir(prefix=effects.WORK_PREFIX, folder=cache) as work, contextlib.ExitStack() as route_stack:
        if rendition is None:
            target = route_stack.enter_context(plugin_source(ledger, candidate, stage)).path
        else:
            target = _download_direct(rendition, Path(work) / "source.bin")
        # Before ffprobe: a photo in an unknown format is refused with the right reason.
        suffix = _cached_suffix(candidate, target)
        info = probe(target)
        check_whole(target, info)
        sha = digest(target)
        final = _move_into_cache(cache, candidate["id"], target, sha, suffix)
    _remember_in_cache(cache, candidate["id"], final, {"sha": sha, "start": 0, "duration": info["duration_s"]}, started)
    return final


# Video containers that the direct file sources publish (Commons serves webm/ogv).
_VIDEO_SUFFIXES = (".mp4", ".webm", ".ogv")


def _cached_suffix(candidate, path):
    """Extension of the copy in the cache, from the content: a photo keeps its own, which `fetch`
    takes to `clips/`, and an unknown photo format is refused; for a video, the only change is that a
    webm is no longer called `.mp4` (the final cut still comes out as `.mp4` through FFmpeg)."""
    from .media import image_suffix, sniff_suffix

    if (candidate.get("media") or {}).get("kind") != "image":
        found = sniff_suffix(path, ".mp4")
        return found if found in _VIDEO_SUFFIXES else ".mp4"
    return image_suffix(path)


def record_photo_size(c, path):
    """Write in `c` the size of the photo that came, and warn when it is smaller than the source said."""
    info = probe(path)
    said, came = c["media"], (info["width"], info["height"])
    # Areas: the source may give the size of a photo lying on its side.
    if came[0] * came[1] < (said.get("width") or 0) * (said.get("height") or 0):
        record_warning(
            "SMALLER_VERSION",
            f"The source delivered this photo in {came[0]}x{came[1]}, smaller than the "
            f"{said['width']}x{said['height']} recorded for it. Look at the picture before you go on; if it is too "
            "small for your video, choose another candidate.",
        )
    c["media"].update(width=came[0], height=came[1])


def _working_media_changed(path):
    """The refusal of a downloaded file that is not the one on record any more, with the way to have it again."""
    return ValueError(
        f"The working media changed: `{Path(path).name}` is not the file that was downloaded. Move it out of "
        "`.getbrolls-sources/` and run `preview` again to download it again."
    )


def prepare_image_source(ledger, candidate, *, stage="preview"):
    """Bring the whole remote photo to the private cache: the photo is the working media.

    A still image has no range; the preview is the poster of the photo itself, and `fetch`
    later copies exactly the bytes that the person saw and approved (the hash goes into the
    signature of the approval through `local_sha256`).
    """
    c = candidate
    path = c.get("local_path")
    # lenient: working copy: one it cannot read is materialized again, which raises on a locked folder
    if path and Path(path).is_file():
        if digest(path) != c["local_sha256"]:
            raise _working_media_changed(path)
        return
    final = cache_direct_media(ledger, c, stage=stage)
    record_photo_size(c, final)
    c.update(local_path=str(Path(final).resolve()), local_sha256=digest(final))


def _ready_locally(candidate, start, end):
    """Does the working media already kept in the candidate cover [start, end]?

    Working media that changed since it was kept becomes an error."""
    path = candidate.get("local_path")
    # lenient: working copy: one it cannot read is materialized again, which raises on a locked folder
    if not (path and Path(path).is_file()):
        return False
    if digest(path) != candidate["local_sha256"]:
        raise _working_media_changed(path)
    offset = candidate.get("local_start_s", 0)
    duration = candidate.get("local_duration_s")
    return duration is not None and start >= offset and end <= offset + duration + 0.05


def _reused_for_range(cache, candidate, start, end):
    """Reuse from the cache a file that already covers [start, end]; `True` if it reused one."""
    reused = _reuse_from_index(cache, candidate["id"], start, end)
    if reused is None:
        return False
    info = probe(reused["path"])
    candidate.update(
        local_path=str(Path(reused["path"]).resolve()),
        local_sha256=reused["sha"],
        local_start_s=reused["start"],
        local_duration_s=reused["duration"],
    )
    candidate["media"].update(width=info["width"], height=info["height"], fps=info["fps"])
    _log_reused(candidate["id"], Path(reused["path"]))
    return True


def _creator_wanted(candidate):
    """The download may also tell who posted: `resolve` did not read it (Instagram) or the page did not answer it.

    The approval signs the name, so it never enters an item that already has a decision."""
    unnamed = candidate["provider"] in ("instagram", "tiktok", "youtube") and not candidate["creator"].get("name")
    return unnamed and undecided(candidate)


def _acquire(candidate, target, span, route_stack, source):
    """Bring the file of the source to `target`; return `(path, extension, start)`.

    `span` is `(start, end)`; `source` is `(ledger, stage)`, for the plugin route."""
    method = candidate["acquisition"].get("method")
    if method == "yt-dlp":
        from .social import download_segment

        # Only a candidate that came from a page (embedded player) carries a referer; the others call as always.
        referer = candidate["acquisition"].get("referer")
        via: dict = {"referer": referer} if referer else {}
        if _creator_wanted(candidate):
            via["creator"] = {}
        download_segment(candidate["source_url"], target, span[0], span[1], **via)
        candidate["creator"].update({field: said for field, said in via.get("creator", {}).items() if said})
        return target, ".mp4", span[0]
    if method == "https":
        from .http import download_rendition
        from .providers import refresh

        fresh = refresh(candidate)
        if not fresh.get("media_url"):
            raise ValueError("The file is no longer available at the source.")
        download_rendition(fresh, target)
        return target, _cached_suffix(candidate, target), 0
    if route_name(candidate) is not None:
        # A plugin route brings the whole file (preview) to the working folder; the rest
        # (ffprobe, sha256, cache, index) goes on as for the other sources.
        ledger, stage = source
        return route_stack.enter_context(plugin_source(ledger, candidate, stage)).path, ".mp4", 0
    raise ValueError(f"This source needs the local original to be imported (method={method!r}).")


def _refuse_a_longer_segment(info, span):
    """Refuse a yt-dlp segment that is longer than asked for by more than 2 frames (or 0.25 s)."""
    from .http import ProviderError

    if info["duration_s"] - (span[1] - span[0]) > max(0.25, 2 / (info["fps"] or 10)):
        raise ProviderError("The downloaded video does not match the requested range.")


def _probe_acquired(candidate, target):
    """`probe(target)`; a post that has only sound says so, and what to do about it."""
    try:
        return probe(target)
    except NoVideoError:
        if candidate["acquisition"].get("method") != "yt-dlp":
            raise
        from .http import ProviderError
        from .social import SOUND_ONLY

        raise ProviderError(f"{SOUND_ONLY} Choose another post for this shot.") from None


def _acquire_into_cache(cache, candidate, span, tolerant, source):
    """Bring the file of the source and keep it in the cache; return `(final, sha, start, probe)`.

    Without `tolerant`, a file shorter than `span` (`(start, end)`) becomes an error, and so
    does a yt-dlp segment longer than `span`: it may have started before `start`, and the
    timeline would be shifted with no warning. The scan (`tolerant`) asks from 0, so there a
    longer segment shifts nothing."""
    with effects.temp_dir(prefix=effects.WORK_PREFIX, folder=cache) as work, contextlib.ExitStack() as route_stack:
        target, suffix, offset = _acquire(candidate, Path(work) / "source.mp4", span, route_stack, source)
        info = _probe_acquired(candidate, target)
        if span[1] - offset > info["duration_s"] + 0.1 and not tolerant:
            raise ValueError("The original does not contain the requested range.")
        if not tolerant and candidate["acquisition"].get("method") == "yt-dlp":
            _refuse_a_longer_segment(info, span)
        sha = digest(target)
        return _move_into_cache(cache, candidate["id"], target, sha, suffix), sha, offset, info


# Six parameters: this is the signature that preview, scan and fetch call.
def prepare_source(  # noqa: PLR0913  # pylint: disable=too-many-arguments  # signature called by the core
    ledger,
    candidate,
    start,
    end,
    tolerant=False,
    *,
    stage="preview",
):
    """Get the working media ready for [start, end] in source time.

    `tolerant=True` accepts a downloaded file shorter than what was asked for: this is the
    case of the scan, which asks for the whole video and cannot fail because the source
    delivered a few seconds less than the duration it announced. A caller that uses
    `tolerant` must read `local_duration_s` again before it builds the grid.
    """
    c = candidate
    if c["provider"] == "local" or _ready_locally(c, start, end):
        return
    cache = ledger.root.parent / ".getbrolls-sources"
    _ensure_private_cache_dir(cache)
    if _reused_for_range(cache, c, start, end):
        return
    started = time.monotonic()
    final, sha, offset, info = _acquire_into_cache(cache, c, (start, end), tolerant, (ledger, stage))
    c.update(
        local_path=str(final.resolve()), local_sha256=sha, local_start_s=offset, local_duration_s=info["duration_s"]
    )
    c["media"].update(width=info["width"], height=info["height"], fps=info["fps"])
    _remember_in_cache(cache, c["id"], final, {"sha": sha, "start": offset, "duration": info["duration_s"]}, started)
