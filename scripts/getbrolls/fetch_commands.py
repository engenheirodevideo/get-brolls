"""Collection and verification of the cuts (`fetch`, `verify`), the poster of the references and the preview files."""

import contextlib
import logging
import time
from pathlib import Path

from . import _paths, delivery_plan, delivery_sweep, effects, labels, layout, logs
from .acquisition import candidate_arg, record_photo_size
from .errors import PrerequisiteError
from .file_type import refuse_photo_as_video
from .ledger import digest
from .media import cut, probe, run
from .models import cut_source, id_stem, now, require_fetch, undecided
from .previewing import original_digest
from .rendering import render
from .runtime import record_warning

_log = logs.get("commands")


# --- Audit-trail logging helpers -------------------------------------------
# Pure, defensive readers used only to build fields for `logs.event()` calls.
# Each one swallows its own failure and returns a safe default instead of
# raising, so a logging call site can never change command behavior.


def _safe_size(path):
    """File size in bytes, or None when the file is missing/unreadable."""
    try:
        return Path(path).stat().st_size
    # lenient: log field only: file size or None, so a logging call never raises
    except OSError:
        return None


def _sha256_prefix(value):
    """First 12 chars of a sha256 hex digest, or None."""
    return value[:12] if isinstance(value, str) and value else None


def _refuse_changed_original(c, sha256):
    """Refuse when `sha256` is not the one of the local original that the person approved."""
    if sha256 != c["local_sha256"] and c["provider"] != "local":
        raise ValueError(
            f"The working copy `{Path(c['local_path']).name}` of {c['id']} changed after it was downloaded. Move that "
            f"file out of `.getbrolls-sources/`, run `preview --candidate {candidate_arg(c)}` with the same options as "
            "before to download it again, and then run `fetch` again."
        )
    if sha256 != c["local_sha256"]:
        raise ValueError(
            "The local original changed. If the new version is the one to use, record it with `resolve --file`, "
            "generate its preview, approve it, and then run "
            f"`reject --candidate {candidate_arg(c)}` for the old one. If not, put the file that was approved back in "
            "its place and run `fetch` again."
        )


def _fetch_local_source(c):
    """Confirm that the imported local original still matches the recorded hash."""
    _refuse_changed_original(c, original_digest(c))
    return c["local_path"]


def _changed_clips(ledger, c):
    """Files that have the name of the clip of `c` and are not that clip: a new `fetch` moves them aside.

    `verify` found them changed, or a rejection took the clip out of the record and they are not it
    (`_rejected_clip_back`). While the record still says `verified` (only `verify` reports a change, but anybody sees
    a link), and when a copy has the recorded sha256 (the person put the file back), the clip is there and `fetch`
    refuses as always: only a link to a file that is gone moves aside then, because the clip is missing. A photo that
    is not the approved one is never the clip, whatever the record says.
    """
    output, project = c["output"], ledger.root.parent
    if not output["path"]:
        return [path for _, path in _clips_of_the_range(project, c)]
    found = layout.clip_copies(project, output["path"], broken_links=True)
    if delivery_plan.of_another_file(c):
        return found
    if layout.clip_state(project, output, compare=not output["verified"]) != "changed":
        return [path for path in found if not _paths.strict_exists(path)]
    return found


def _clips_of_the_range(project, c):
    """The files with the name that the clip of this range has, as (logical path, file), in every clip folder."""
    suffix = ".*" if c.get("media", {}).get("kind") == "image" else ".mp4"
    names = layout.existing_clips(project, id_stem(c["id"]) + f"-r{c['segment']['revision']}" + suffix)
    return [(rel, path) for rel in names for path in layout.clip_copies(project, rel, broken_links=True)]


def _clip_of_a_rejection(ledger, c):
    """The logical path of the clip that a rejection took out of the record and that is still there, or None.

    Only a file with the recorded sha256 counts, cut from the file that the person approved now (a source may give
    another video under the same address): any other one with that name is moved aside when the new clip is ready.
    """
    sha256 = c["output"]["sha256"]
    if c["output"]["path"] or not sha256 or c["output"].get("cut_from") != cut_source(c):
        return None
    if delivery_plan.of_another_file(c):
        return None
    found = _clips_of_the_range(ledger.root.parent, c)
    return next((rel for rel, path in found if _paths.strict_is_file(path) and digest(path) == sha256), None)


def _rejected_clip_back(ledger, c):
    """Put back in the record the clip that a rejection took out of it; say whether it is there again.

    The person approved the same range again, so neither the source nor its license is used again.
    """
    rel = _clip_of_a_rejection(ledger, c)
    if rel is None:
        return False
    c["output"] = {"path": rel, "sha256": c["output"]["sha256"], "verified": True}
    c["state"] = "verified"
    return True


def reads_the_source(ledger, c):
    """Would `fetch` need the file that this shot comes from? Not while its clip, or a copy in `entrega/`, is there."""
    return _clip_of_a_rejection(ledger, c) is None and _delivered_copy(ledger, c, _changed_clips(ledger, c)) is None


def _set_aside(project, path):
    """Rename a file that has the name of a clip and is not it to `<name>-changed[-N].<ext>`, in the same folder."""
    kept = effects.move_aside(path)
    record_warning(
        "CLIP_KEPT_ASIDE",
        f"`{layout.clip_label(project, path)}` is not the clip of this shot (it may be your edit, or another "
        f"file that the source gave), so it was not overwritten: it is now `{layout.clip_label(project, kept)}`, and "
        "the clip was collected again under its own name.",
    )


def _taken(ledger, rel, changed):
    """Does a collected clip already have the name `rel`? One of the `changed` clips is about to leave it."""
    if any(layout.CLIPS_PREFIX + path.name == rel for path in changed):
        return False
    return bool(layout.clip_taken(ledger.root.parent, rel))


def _delivered_copy(ledger, c, changed):
    """The file of `entrega/` that still has the bytes recorded for this clip, when the clip is missing or `changed`."""
    if not c["output"]["path"] or delivery_plan.of_another_file(c):
        return None
    if not changed and layout.clip_state(ledger.root.parent, c["output"], compare=False) != "missing":
        return None
    delivered = delivery_sweep.delivered_name(c)
    root = ledger.root.parent / delivery_sweep.DELIVERY_DIR
    # Behind a folder turned into a link, the file is not in the delivery.
    if delivered is None or not delivery_sweep.confined(root / delivered, root):
        return None
    path = root / delivered
    try:
        return path if _paths.strict_is_file(path) and digest(path) == c["output"]["sha256"] else None
    # A delivered file that cannot be read is not offered: the clip is collected from its source.
    except OSError:
        return None


def _fetch_routed_check_existing(ledger, c):
    """Refuse the plugin route if the current revision was already collected (without spending license/quota)."""
    if _changed_clips(ledger, c):
        return
    stem = id_stem(c["id"]) + f"-r{c['segment']['revision']}"
    project = ledger.root.parent
    if c.get("media", {}).get("kind") == "image":
        # Every clips folder of the layout: in layout 1, the old `brolls/clips/` too.
        existing = layout.existing_clips(project, stem + ".*")
        if existing:
            # Refuse before spending license/quota on a revision already collected,
            # whatever extension the collected image used.
            raise ValueError(_already_collected(existing[0]))
        return
    planned = "clips/" + stem + ".mp4"
    if layout.clip_taken(project, planned):
        # Refuse before spending license/quota on a revision already collected.
        raise ValueError(_already_collected(planned))


def _fetch_routed_record_license(c, routed, reacquire):
    """Record that the plugin route consumed/reacquired a license; return whether anything changed."""
    from .acquisition import license_evidence

    changed = False
    if reacquire and not routed.reused and c["acquisition"].get("route_consumed_at"):
        # A new acquisition confirmed by the person: the first date stays, and this one
        # joins the list, so the ledger shows that the license was consumed again.
        c["acquisition"].setdefault("route_reacquired_at", []).append(now())
        logs.event(_log, logging.INFO, "route_reacquired", candidate=c["id"], plugin=routed.plugin)
        changed = True
    if routed.license:
        # Extra evidence, written after the human permit, never in its place.
        evidence = license_evidence(routed.plugin, routed.license)
        # Versions up to 2.6.5 stored this same evidence in Portuguese.
        old = evidence.replace("License recorded by the plugin", "Licença registrada pelo plugin", 1)
        if evidence not in c["rights"]["evidence"] and old not in c["rights"]["evidence"]:
            c["rights"]["evidence"].append(evidence)
            changed = True
    if not c["acquisition"].get("route_consumed_at"):
        c["acquisition"]["route_consumed_at"] = now()
        changed = True
    return changed


def _fetch_routed_validate_format(c, routed):
    """Check the format of the image, or the minimum duration of the video, that the plugin route delivered."""
    if c.get("media", {}).get("kind") == "image":
        # The format is only checked AFTER the cache and the license are already
        # written (above): an image in a format that is not recognized is refused without
        # costing the route (and the license) again on each retry; the cache already exists.
        # The extension comes from the content, as for a photo from the built-in sources
        # (`media.image_suffix`), never from the name that the plugin gave the file.
        from .media import SNIFFED_IMAGE_SUFFIXES, image_suffix

        try:
            image_suffix(routed.path)
        except ValueError:
            from .http import ProviderError

            raise ProviderError(
                f"Plugin {routed.plugin}: the route returned an image in a format that is not recognized. "
                f"Deliver one of: {', '.join(SNIFFED_IMAGE_SUFFIXES)}."
            ) from None
        return
    if routed.duration_s is not None and c["segment"]["end_s"] > routed.duration_s + 0.1:
        raise ValueError(
            f"The source delivered {routed.duration_s:g} s, but the approved range goes up to "
            f"{c['segment']['end_s']:g} s: the real duration is shorter. Generate the preview with a "
            "range inside it (preview --reference-only), approve it and run fetch again; "
            "the file already downloaded is reused."
        )


def _fetch_routed_source(args, ledger, c):
    """Plugin source: reusable private cache, recorded license and checked format."""
    from .acquisition import fetch_routed_source

    # Plugin route: it runs only here, after approval + permit (require_fetch before the
    # call). The plugin brings the file; the cut, the hash and the ledger stay with the core.
    _fetch_routed_check_existing(ledger, c)
    # The file of the route goes to the private cache (outside `brolls/`) and is
    # reused if this `fetch` fails later: the license is consumed only once.
    reacquire = bool(getattr(args, "reacquire", False))
    routed = fetch_routed_source(ledger, c, reacquire=reacquire)
    if _fetch_routed_record_license(c, routed, reacquire):
        # Write now, before the cut: if the cut fails, the consumed license and the
        # marker stay in the ledger (the route does not run again on the next fetch).
        ledger.save("fetch-route", c)
    _fetch_routed_validate_format(c, routed)
    return routed.path


def _fetch_downloaded_source(ledger, c):
    """No local original and no plugin route: download straight from the provider to a temporary file."""
    from getbrolls import providers
    from getbrolls.http import download_rendition

    # Re-resolve from the provider to refresh temporary variant URLs.
    fresh = providers.refresh(c)
    url = fresh.get("media_url")
    if not url:
        raise ValueError(
            "This source did not offer a file through an allowed transport; "
            f"run first: preview --candidate {candidate_arg(c)} --start START --end END"
        )
    temp = ledger.root / "previews" / ("download-" + id_stem(c["id"]) + ".part")
    # Leftover of a `fetch` killed halfway (SIGTERM): the download opens with "xb" and
    # would refuse the name that already exists. `reference_poster` takes the same care.
    effects.unlink(temp, missing_ok=True)
    download_rendition(fresh, temp)
    return temp


def _fetch_source(args, ledger, c):
    """Resolve where the file of `fetch` comes from: local, plugin route or direct download.

    Returns {src, temp, routed_remote}. `temp` is the temporary file to delete afterwards
    (only for a download); `routed_remote` marks the plugin route for the final log.
    """
    from .acquisition import route_name

    if c.get("local_path"):
        return {"src": _fetch_local_source(c), "temp": None, "routed_remote": False}
    if route_name(c) is not None:
        return {"src": _fetch_routed_source(args, ledger, c), "temp": None, "routed_remote": True}
    temp = _fetch_downloaded_source(ledger, c)
    return {"src": temp, "temp": temp, "routed_remote": False}


def _fetch_image_output(ledger, c, source):
    """Copy the downloaded/routed/local image to clips/, with the extension from the real content."""
    from .file_type import file_kind, format_suffix, image_suffix
    from .media import copy_image

    src, temp = source["src"], source["temp"]
    # The download arrives as `.part` (and an old copy in the cache as `.mp4`), and the
    # plugin route names the file as it likes: the extension in `clips/` (and, from it,
    # the one in `entrega/`) comes from the real content, only for known formats; anything
    # else is refused and never inherits the one from the URL or the name. Only the local
    # original that the person imported, with another name of that format (`.jpeg`), stays as it is.
    suffix = Path(src).suffix.lower()
    try:
        if c["provider"] == "local" and file_kind(src) != "image":
            raise ValueError(
                "This item was imported as a picture, but its file is a video. "
                "Import the file again with `resolve --file` and another --shot, and review it again."
            )
        if c["provider"] != "local" or format_suffix(src) != image_suffix(src):
            suffix = image_suffix(src)
        rel = "clips/" + id_stem(c["id"]) + f"-r{c['segment']['revision']}" + suffix
        dest = layout.clip_file(ledger.root.parent, rel, for_write=True)
        if _taken(ledger, rel, source["changed"]):
            raise ValueError(_already_collected(rel))
        staged = _staged_clip(dest)
        copy_image(src, staged)
    finally:
        if temp:
            effects.unlink(temp, missing_ok=True)
    sha256 = digest(staged)
    if c.get("local_path"):
        # The copy, and not only its source: the file can change after `_fetch_local_source` read it.
        try:
            _refuse_changed_original(c, sha256)
        except ValueError:
            effects.unlink(staged, missing_ok=True)
            raise
    else:
        record_photo_size(c, staged)
    c["output"] = {"path": rel, "sha256": sha256, "verified": True}
    c["state"] = "verified"
    return staged, dest


def _staged_clip(dest):
    """Provisional name of the clip, in the same folder: the final name only comes after the journal.

    A leftover with the same name from an interrupted `fetch` is deleted first.
    """
    staged = layout.staged_clip(dest)
    effects.unlink(staged, missing_ok=True)
    return staged


def _drop_staged_leftovers(ledger, c):
    """Delete the provisional file that a killed `fetch` (SIGKILL) left for this revision.

    It runs before everything else: the "already collected" refusal of the plugin route looks at `<name>.*`
    and would take the leftover for a clip. An unusable clips folder is left for the writing code to refuse.
    """
    stem = id_stem(c["id"]) + f"-r{c['segment']['revision']}"
    try:
        folder = layout.clips_dir(ledger.root.parent)
    except ValueError:
        return
    # lenient: cleanup of staged leftovers from an interrupted fetch
    if folder.is_dir():
        for leftover in folder.glob(stem + layout.STAGED_CLIP_MARK + ".*"):
            effects.unlink(leftover, missing_ok=True)


def _publish_clip(ledger, c, staged, changed=()):
    """Write the `fetch` journal with the final name of the clip; the ledger renames the provisional file.

    The files in `changed` (`_changed_clips`) leave that name first, kept under another one. What is in `entrega/`
    is from before this clip: with no `method` in its record, `status` asks for `deliver` again.

    The rename runs inside the transaction, after the journal and before the manifest. A SIGKILL at any
    point leaves the journal for the next command to finish: the manifest never names a clip that does not
    exist. If it stops before the journal, the manifest does not know the cut and the provisional file goes away.
    """
    if c.get("delivery"):
        # How the file there was made still says which link in its place is from `deliver`.
        if made := c["delivery"].get("method"):
            c["delivery"]["last_method"] = made
        c["delivery"]["method"] = None
    try:
        for path in changed:
            _set_aside(ledger.root.parent, path)
        ledger.save("fetch", c, publish=[c["output"]["path"]])
    except BaseException:
        # lenient: inside except BaseException of a failed save; must not mask that error
        if not ledger.pending.exists():
            effects.unlink(staged, missing_ok=True)
        raise


def _fetch_finish_image(ledger, c, source, fetch_started_at):
    """Write and log the `fetch` of an image; return the candidate (early return of the pipeline)."""
    staged, dest = _fetch_image_output(ledger, c, source)
    _publish_clip(ledger, c, staged, source["changed"])
    render(ledger)
    logs.event(
        _log,
        logging.INFO,
        "fetch",
        candidate=c["id"],
        kind="remote" if c["provider"] != "local" else "local",
        bytes=_safe_size(dest),
        sha256_prefix=_sha256_prefix(c["output"]["sha256"]),
        ms=round((time.monotonic() - fetch_started_at) * 1000),
    )
    return c


def _fetch_video_output(ledger, c, source):
    """Cut the video into clips/, refusing to overwrite a revision already collected."""
    src, temp = source["src"], source["temp"]
    rel = "clips/" + id_stem(c["id"]) + f"-r{c['segment']['revision']}.mp4"
    try:
        dest = layout.clip_file(ledger.root.parent, rel, for_write=True)
    except ValueError:
        if temp:
            effects.unlink(temp, missing_ok=True)
        raise
    # The delivered file is born read-only (delivery_files._freeze freezes the shared
    # inode): without this check, ffmpeg would fail on permissions without saying
    # why. Refusing here, before spending the source, explains what to do.
    if _taken(ledger, rel, source["changed"]):
        if temp:
            effects.unlink(temp, missing_ok=True)
        raise ValueError(_already_collected(rel))
    staged = _staged_clip(dest)
    try:
        refuse_photo_as_video(c, src)
        offset = c.get("local_start_s", 0)
        start = c["segment"]["start_s"] - offset
        end = c["segment"]["end_s"] - offset
        if start < 0 or (c.get("local_duration_s") is not None and end > c["local_duration_s"] + 0.1):
            raise ValueError("Generate a new preview for this range before you collect it.")
        cut(src, staged, start, end)
    finally:
        if temp:
            effects.unlink(temp, missing_ok=True)
    c["output"] = {
        "path": rel,
        "sha256": digest(staged),
        "verified": True,
    }
    c["state"] = "verified"
    c["output_media"] = probe(staged)
    return staged, dest


def _fetch_finish_video(ledger, c, source, fetch_started_at):
    """Cut, write and log the `fetch` of a video; return the candidate."""
    staged, _ = _fetch_video_output(ledger, c, source)
    _publish_clip(ledger, c, staged, source["changed"])
    render(ledger)
    with contextlib.suppress(Exception):  # logging must never break a command
        logs.event(
            _log,
            logging.INFO,
            "fetch",
            candidate=c["id"],
            kind="remote" if source["temp"] or source["routed_remote"] else "local",
            bytes=_safe_size(layout.clip_file(ledger.root.parent, c["output"]["path"], for_write=True))
            if c["output"].get("path")
            else None,
            sha256_prefix=_sha256_prefix(c["output"].get("sha256")),
            ms=round((time.monotonic() - fetch_started_at) * 1000),
        )
    return c


def _fetch_from_delivery(ledger, c, delivered, changed):
    """Bring the clip back from its intact copy in `entrega/`: the same bytes, without the source or a new cut."""
    staged = _staged_clip(layout.clip_file(ledger.root.parent, c["output"]["path"], for_write=True))
    # A copy, never a link: the file in `entrega/` may be an independent one, made to be edited.
    effects.copy_file(delivered, staged)
    c["output"]["verified"] = True
    c["state"] = "verified"
    _publish_clip(ledger, c, staged, changed)


def _fetch_finish_back(ledger, c, kind, fetch_started_at):
    """Log a `fetch` that needed neither the source nor a new cut; return the candidate."""
    render(ledger)
    logs.event(
        _log,
        logging.INFO,
        "fetch",
        candidate=c["id"],
        kind=kind,
        bytes=_safe_size(layout.clip_file(ledger.root.parent, c["output"]["path"], sha256=c["output"]["sha256"])),
        sha256_prefix=_sha256_prefix(c["output"]["sha256"]),
        ms=round((time.monotonic() - fetch_started_at) * 1000),
    )
    return c


def _apply_fetch(args, ledger, c):
    """Apply `fetch` in full (local/plugin/download route, cut, hash) and return the saved candidate."""
    fetch_started_at = time.monotonic()
    require_fetch(c)
    _drop_staged_leftovers(ledger, c)
    if _rejected_clip_back(ledger, c):
        ledger.save("fetch", c)
        return _fetch_finish_back(ledger, c, "rejected", fetch_started_at)
    changed = _changed_clips(ledger, c)
    delivered = _delivered_copy(ledger, c, changed)
    if delivered is not None:
        _fetch_from_delivery(ledger, c, delivered, changed)
        return _fetch_finish_back(ledger, c, "delivered", fetch_started_at)
    source = {**_fetch_source(args, ledger, c), "changed": changed}
    if c.get("media", {}).get("kind") == "image":
        return _fetch_finish_image(ledger, c, source, fetch_started_at)
    return _fetch_finish_video(ledger, c, source, fetch_started_at)


def _clip_changed(c, name):
    """What `verify` says of a file that is no longer the collected one, with the way back to the clip."""
    return (
        f"File changed after collection: {c['id']} (`{name}`). It may be your edit, so it was left as it is. "
        f"To have the collected clip back, run `fetch --candidate {candidate_arg(c)}`: it collects the clip again and "
        "keeps this file next to it, under another name. If you have the original file, you can also put it back in "
        "its place and run `verify`."
    )


def _clip_linked(c, name):
    """The same for a link in the place of the clip, which `deliver` and `export` refuse."""
    return (
        f"File changed after collection: the clip `{name}` of {c['id']} is a link now, and only the file itself is "
        f"delivered. Put the file in the place of the link, or run `fetch --candidate {candidate_arg(c)}` to collect "
        "the clip again (the link is kept next to it, under another name)."
    )


def _clip_missing(c, name):
    """The same for a clip that is no longer on disk."""
    return (
        f"The clip of {c['id']} is missing: `{name}` was collected, but the file is not there. "
        f"Run `fetch --candidate {candidate_arg(c)}` to bring it back. If you have the file somewhere else, you can "
        "also put it back in its place and run `verify`."
    )


def _clip_unreadable(c, name):
    """The same for a file with the right bytes that does not play: the words of the tool stay in the log."""
    return (
        f"The clip `{name}` of {c['id']} is the file that was collected, but it does not play to its end. "
        "Move that file out of the project and run "
        f"`fetch --candidate {candidate_arg(c)}` to collect it again."
    )


def _verify_failure_result(exc, existed):
    """Classify the verification failure (missing/mismatch/undecodable) for the log."""
    if not existed:
        return "missing"
    if isinstance(exc, OSError):
        return "unreadable"
    if "File changed after collection" in str(exc):
        return "mismatch"
    return "undecodable"


def _verify_clip_failure(ledger, c, exc, existed):
    """React to a verification failure: drop `verified` (if it was true) and log it."""
    # A clip that no longer matches what was recorded, or that does not decode,
    # cannot stay marked as verified: whoever delivers later would trust
    # an old hash. `sha256` stays as it is (it is the proof of what was
    # collected); only `verified` drops (and the state goes back to
    # `approved`), and a new successful `verify` marks it again.
    if c["output"]["verified"]:
        c["output"]["verified"] = False
        if c["state"] == "verified":
            c["state"] = "approved"
        ledger.save("verify", c)
    _log_verify_failure(c, exc, existed)


def _log_verify_failure(c, exc, existed):
    with contextlib.suppress(Exception):  # logging must never break a command
        logs.event(_log, logging.WARNING, "verify", candidate=c["id"], result=_verify_failure_result(exc, existed))


def _verify_clip_success(ledger, c, info):
    """Record the successful verification and return the entry for `checked`."""
    # Probe, hash and decoding matched: if an earlier verification had
    # dropped the flag (file changed and then restored), it goes back to True.
    if not c["output"]["verified"]:
        c["output"]["verified"] = True
        if c["state"] == "approved":
            c["state"] = "verified"
        ledger.save("verify", c)
    logs.event(_log, logging.INFO, "verify", candidate=c["id"], result="ok")
    is_hd = min(info["width"], info["height"]) >= 1080  # noqa: PLR2004 - short side of 1080p, the usual floor for "HD"
    return {"id": c["id"], "media": info, "hd": is_hd}


def _play(c, path, name):
    """`probe` of the clip after it decodes from beginning to end; the refusal names the clip."""
    try:
        info = probe(path)
        run(["ffmpeg", "-v", "error", "-i", str(path), "-f", "null", "-"])
    except PrerequisiteError:
        raise
    except ValueError as exc:
        raise ValueError(_clip_unreadable(c, name)) from exc
    return info


def _verify_one_clip(ledger, c):
    """Check a collected clip again: return (entry for `checked`, failure exception); at most one is not None."""
    if not c["output"]["path"]:
        return None, None
    try:
        # Layout 1 reads `broll/` and the old `brolls/clips/`; the recorded sha256 breaks
        # the tie when both have the same name, and with no tie-break the failure names both.
        path = layout.output_file(ledger.root.parent, c["output"]["path"], sha256=c["output"].get("sha256"))
    except ValueError as exc:
        _verify_clip_failure(ledger, c, exc, True)
        return None, exc
    name = layout.clip_label(ledger.root.parent, path)
    existed = True
    try:
        # The file and its bytes come before the tools: for a missing or changed clip, the text of ffprobe says
        # nothing about what happened to it.
        existed = _paths.strict_exists(path)
        if not existed:
            raise ValueError(_clip_missing(c, name))
        if layout.is_linked_file(path):
            raise ValueError(_clip_linked(c, name))
        if not _paths.strict_is_file(path) or digest(path) != c["output"]["sha256"]:
            raise ValueError(_clip_changed(c, name))
        info = _play(c, path, name)
    except PrerequisiteError:
        # A missing ffprobe/ffmpeg is a fault of the installation, not of the clip: never
        # drop `verified` from a clip that nobody was able to check.
        raise
    except OSError as exc:
        # The same for a clip that the system did not let anybody read (permission, disk).
        _log_verify_failure(c, exc, existed)
        return None, exc
    except ValueError as exc:
        _verify_clip_failure(ledger, c, exc, existed)
        return None, exc
    return _verify_clip_success(ledger, c, info), None


def reference_poster(ledger, c):
    """Create the still poster of the reference: the source thumbnail, or the first local frame.

    It does not download the video and does not choose a range: it only makes sure that there is an
    image file for the person to look at (and for `status` to count as a preview). A failure here is
    acceptable: it becomes a warning, not an error, because the reference is still valid without an image.
    """
    from .media import image_preview

    if c["preview"].get("poster_path"):
        return c["preview"]["poster_path"]
    stem = id_stem(c["id"]) + "-ref"
    previews = ledger.root / "previews"
    effects.mkdir(previews, parents=True, exist_ok=True)
    source = c.get("local_path")
    temp = None
    try:
        if not source:
            url = (c.get("preview") or {}).get("poster_url")
            if not url:
                record_warning(
                    "REFERENCE_POSTER_MISSING",
                    "The source offered no public thumbnail; the reference has no image.",
                )
                return None
            from .http import download

            temp = previews / (stem + ".part")
            effects.unlink(temp, missing_ok=True)
            download(url, temp, max_bytes=32 * 1024 * 1024)
            source = temp
        result = image_preview(source, previews, stem)
    except (OSError, ValueError, RuntimeError) as error:
        record_warning(
            "REFERENCE_POSTER_MISSING",
            f"Could not make the still poster of this reference ({labels.reason(error)}).",
        )
        return None
    finally:
        if temp is not None:
            effects.unlink(temp, missing_ok=True)
    c["preview"]["poster_path"] = result["poster_path"]
    return result["poster_path"]


def _already_collected(rel):
    """The same refusal for image and video: a cut of this revision already exists, and it is not overwritten."""
    return (
        f"The final file already exists and was not overwritten: `{rel}`. This revision of the "
        "shot is already collected. Run `verify` to check it, or generate a new preview "
        "(with another `preview --start` and `--end`) if you want another cut."
    )


# Pages where yt-dlp reads title, channel and duration without downloading media. Instagram is
# left out: its route is the browser, and a stray request there only risks a block.
METADATA_PROVIDERS = ("youtube", "tiktok")


def fill_remote_metadata(c):
    """Fill in title, creator and duration at `resolve` time, with a single request.

    Without this, the candidate came in with `title: "TikTok · 7312…"`, `creator: null` and
    `duration_s: null`, and C2 ("title, channel, duration") had nothing to list.
    Nothing here is required: the page may refuse, and the URL stays recorded.
    """
    if c.get("provider") not in METADATA_PROVIDERS or not c.get("source_url"):
        return c
    from .social import metadata

    try:
        found = metadata(c["source_url"])
    except (ValueError, OSError):
        return c
    if found.get("title"):
        c["title"] = found["title"]
    # The public handle is what the person recognizes; the display name comes along with it.
    name = found.get("creator") or found.get("handle")
    if name:
        c["creator"]["name"] = name
    if found.get("handle"):
        c["creator"]["handle"] = found["handle"]
    if found.get("creator_url"):
        c["creator"]["url"] = found["creator_url"]
    if found.get("duration_s"):
        c["media"]["duration_s"] = found["duration_s"]
    return c


def warn_missing_creator(c):
    """`CREATOR_MISSING`: the credits and `ORIGEM.md` will say "not provided", and where the person can give the name.

    A file of the person without `--source-url` has no creator to look for."""
    from .providers import capabilities

    local = c["provider"] == "local"
    if (c["creator"].get("name") or "").strip() or (local and not c.get("source_url")):
        return
    if not local and not capabilities().get(c["provider"], {}).get("resolve_url"):
        how = "If you know the name, write it in the credits of your video."
    elif undecided(c) and not local:
        same_shot = f" and the same `--shot {c['shot']}`" if c.get("shot") else ""
        how = (
            "If you know the name, give it before the approval: run `resolve --url URL --creator NAME` "
            f"with the same link{same_shot}."
        )
    else:
        # The approval signs the name, and an imported file is never recorded again over itself.
        again = (
            "`resolve --file FILE --source-url URL --creator NAME --shot NEW_SHOT`"
            if local
            else "`resolve --url URL --creator NAME --shot NEW_SHOT`"
        )
        how = f"If you know the name, record a new insert with {again}, and preview and approve that one."
    record_warning(
        "CREATOR_MISSING", f'Nobody is named as the creator, so the credits will say "Creator: not provided". {how}'
    )


def preview_files(ledger, c):
    """Absolute paths of the preview artifacts that the Storyboard embeds for this item."""
    files = {}
    for key, name in (
        ("contact_sheet_path", "contact_sheet"),
        ("poster_path", "poster"),
        ("gif_path", "gif"),
    ):
        rel = c["preview"].get(key)
        files[name] = str((ledger.root / rel).resolve()) if rel else None
    files["review"] = str((ledger.root / "review.html").resolve())
    return files
