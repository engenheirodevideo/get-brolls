#!/usr/bin/env python3
"""Download and merge pairs of curl configs for the video/audio of Instagram Reels.

An authorized browser captures direct CDN URLs as curl config files, one video-only config and
one audio-only config. This script downloads or reuses the parts, merges them with ffmpeg and
verifies the streams and the audio hash of the output.

It never prints signed CDN URLs. Batches are paced (a random pause between stems, a limit per
run) and stop at the first HTTP 401/403/429, so that an account is never hammered while the CDN
is already refusing. There are three cases, because waiting helps only one of them: a 429 is a
rate limit (cooldown: wait and go back to the same scope); a 403 whose signed URL has an `oe` in
the past is an expired URL (the item fails; recapture through the same authorized route); any other
401/403 is a refusal (the batch ends, with no cooldown and no time to come back: diagnose).
"""

# pylint: disable=missing-function-docstring,too-many-arguments,too-many-locals
# pylint: disable=raise-missing-from,too-many-statements,broad-exception-caught,unnecessary-lambda-assignment

from __future__ import annotations

import argparse
import contextlib
import json
import logging
import random
import sys
import time
from pathlib import Path

if __package__:
    from . import effects, logs
    from ._paths import strict_exists
    from .instagram_common import (
        PACE_RE,
        STEM_RE,
        CollectError,
        _safe_item_id,
        die,
        parse_pace,
        run,
        sh_quote,
    )
    from .instagram_media import (
        BLOCKED_RE,
        OE_SKEW_S,
        _log_pair_stage,
        audio_hash,
        download_or_reuse,
        ensure_tool,
        ffprobe_json,
        merge_parts,
        publish_exclusive,
        signed_url_expired,
        verify_output,
    )
    from .instagram_queue import (
        RECORD_LOCK_WAIT_S,
        QueueNotRecordedError,
        QueueRecordBusyError,
        _queue_hold,
        record_queue_cooldown,
        record_queue_refusal,
    )
    from .instagram_urls import (
        CURL_ADDRESS_LIST,
        HOST_RE,
        OUTPUT_RE,
        URL_RE,
        curl_config_input,
        infer_output_for_stem,
        pair_configs,
        parse_curl_config,
        resolve_config_output,
        validate_media_url,
    )
    from .runtime import redact
    from .sdk import schemas
else:  # Run directly as `python3 scripts/getbrolls/instagram_pairs.py`, per docs/GUIDE.md.
    # It also runs as `python -m getbrolls.instagram_pairs`; this branch is only the script mode.
    # When it runs as a file, the folder of this module goes into `sys.path`, and the `queue.py`/`http.py`
    # of the package would shadow the stdlib ones (`logging.handlers` imports `queue`).
    # Only this module, the entry point, makes this adjustment: the `instagram_*` siblings are always loaded
    # as `getbrolls.instagram_*` and use simple relative imports.
    _package_dir = Path(__file__).resolve().parent
    sys.path[:] = [entry for entry in sys.path if Path(entry or ".").resolve() != _package_dir]
    sys.path.insert(0, str(_package_dir.parent))
    from getbrolls import effects, logs
    from getbrolls._paths import strict_exists
    from getbrolls.instagram_common import (
        PACE_RE,
        STEM_RE,
        CollectError,
        _safe_item_id,
        die,
        parse_pace,
        run,
        sh_quote,
    )
    from getbrolls.instagram_media import (
        BLOCKED_RE,
        OE_SKEW_S,
        _log_pair_stage,
        audio_hash,
        download_or_reuse,
        ensure_tool,
        ffprobe_json,
        merge_parts,
        publish_exclusive,
        signed_url_expired,
        verify_output,
    )
    from getbrolls.instagram_queue import (
        RECORD_LOCK_WAIT_S,
        QueueNotRecordedError,
        QueueRecordBusyError,
        _queue_hold,
        record_queue_cooldown,
        record_queue_refusal,
    )
    from getbrolls.instagram_urls import (
        CURL_ADDRESS_LIST,
        HOST_RE,
        OUTPUT_RE,
        URL_RE,
        curl_config_input,
        infer_output_for_stem,
        pair_configs,
        parse_curl_config,
        resolve_config_output,
        validate_media_url,
    )
    from getbrolls.runtime import redact
    from getbrolls.sdk import schemas

# Importing `logs` (above) registers a NullHandler on the shared `getbrolls` logger at
# module import time (see logs.py), which is what keeps Python's own "handler of last
# resort" from ever printing a bare record to stderr before `logs.configure()` runs (or
# when it never runs, e.g. this script invoked without --project). Verified in
# tests/test_logging_social.py: nothing reaches stderr from logging alone when
# unconfigured, at any level.
_log = logs.get("instagram_pairs")

# Public surface of this module: names that moved to the `instagram_*` siblings (re-exported here, still importable)
# plus the few defined here (process_one, build_parser, write_summary, run_batch, refuse_when_stopped, main, DEFAULT_*).
# Patch a moved function in the module that defines it: this module's copy of the name is only the one its own
# callers read.
__all__ = [
    "BLOCKED_RE",
    "CURL_ADDRESS_LIST",
    "DEFAULT_MAX_PER_RUN",
    "DEFAULT_PACE",
    "HOST_RE",
    "OE_SKEW_S",
    "OUTPUT_RE",
    "PACE_RE",
    "RECORD_LOCK_WAIT_S",
    "STEM_RE",
    "URL_RE",
    "CollectError",
    "QueueNotRecordedError",
    "QueueRecordBusyError",
    "audio_hash",
    "build_parser",
    "curl_config_input",
    "die",
    "download_or_reuse",
    "ensure_tool",
    "ffprobe_json",
    "infer_output_for_stem",
    "main",
    "merge_parts",
    "pair_configs",
    "parse_curl_config",
    "parse_pace",
    "process_one",
    "publish_exclusive",
    "record_queue_cooldown",
    "record_queue_refusal",
    "refuse_when_stopped",
    "resolve_config_output",
    "run",
    "run_batch",
    "sh_quote",
    "signed_url_expired",
    "validate_media_url",
    "verify_output",
    "write_summary",
]

DEFAULT_PACE = "20-60"
DEFAULT_MAX_PER_RUN = 25


def process_one(  # noqa: PLR0913 - existing size; one field per stem/config/output path the pair processor needs
    *,
    stem: str,
    video_config: Path,
    audio_config: Path,
    output: Path,
    parts_dir: Path,
    config_output_root: Path,
    force_download: bool,
    prefer_config_output: bool,
    copy_streams: bool,
    compute_audio_hash: bool = True,
) -> dict:
    if not STEM_RE.fullmatch(stem) or ".." in stem:
        die(f"unsafe config stem: {stem}")
    if strict_exists(output):
        die(f"the output already exists; nothing was overwritten: {output}")
    safe_stem = stem
    video_part = parts_dir / f"{safe_stem}_video.mp4"
    audio_part = parts_dir / f"{safe_stem}_audio.mp4"
    video_action = download_or_reuse(
        cfg_path=video_config,
        part_path=video_part,
        config_output_root=config_output_root,
        force_download=force_download,
        prefer_config_output=prefer_config_output,
        stage="video",
    )
    audio_action = download_or_reuse(
        cfg_path=audio_config,
        part_path=audio_part,
        config_output_root=config_output_root,
        force_download=force_download,
        prefer_config_output=prefer_config_output,
        stage="audio",
    )
    effects.mkdir(output.parent, parents=True, exist_ok=True)
    with effects.temp_dir(folder=output.parent) as stage:
        pending = Path(stage) / "merged.mp4"
        merge_started = time.monotonic()
        try:
            merge_parts(video_part, audio_part, pending, copy_streams=copy_streams)
        except BaseException:
            _log_pair_stage("merge", merge_started, status="error")
            raise
        # lenient: log field only: merged size, or None when the file is absent
        _log_pair_stage("merge", merge_started, status="ok", size=pending.stat().st_size if pending.exists() else None)
        validate_started = time.monotonic()
        try:
            verification = verify_output(pending, compute_audio_hash=compute_audio_hash)
        except BaseException:
            _log_pair_stage("validation", validate_started, status="error")
            raise
        _log_pair_stage("validation", validate_started, status="ok", size=verification.get("size"))
        publish_exclusive(pending, output)
    verification["output"] = str(output)
    verification.update(
        {
            "stem": stem,
            "video_config": str(video_config),
            "audio_config": str(audio_config),
            "video_part_action": video_action,
            "audio_part_action": audio_action,
        }
    )
    return verification


def _add_source_arguments(parser: argparse.ArgumentParser) -> None:
    """The config inputs and the single-pair output paths."""
    group = parser.add_mutually_exclusive_group(required=True)
    group.add_argument("--config-dir", type=Path, help="Folder with pairs of *_video.conf and *_audio.conf")
    group.add_argument("--video-config", type=Path, help="curl config of a single video")
    parser.add_argument("--audio-config", type=Path, help="curl config of its audio; required with --video-config")
    parser.add_argument("--output", type=Path, help="Single output mp4; required with --video-config")
    parser.add_argument("--output-dir", type=Path, help="Output folder of the batch; required with --config-dir")


def _add_location_arguments(parser: argparse.ArgumentParser) -> None:
    """Where the parts, the config outputs and the queue live, and the output layout."""
    parser.add_argument(
        "--parts-dir",
        type=Path,
        default=Path("work/instagram_parts"),
        help="Temporary/reused folder of the video/audio parts",
    )
    parser.add_argument(
        "--config-output-root",
        type=Path,
        default=Path.cwd(),
        help="Root used to resolve the (relative) output= lines of the curl configs",
    )
    parser.add_argument(
        "--project",
        type=Path,
        default=None,
        help=(
            "Root of the project that keeps work/queue.json; records the cooldown (429) or the stop (401/403) and, "
            "when the queue is stopped, keeps the batch from starting"
        ),
    )
    parser.add_argument(
        "--layout",
        choices=["auto", "flat", "student"],
        default="auto",
        help="Layout of the batch output; auto keeps one folder per user for stems '<username>_<rank>_<code>'",
    )


def _add_processing_arguments(parser: argparse.ArgumentParser) -> None:
    """Reuse, stream copy, the duplicate-audio check and the summary file."""
    parser.add_argument(
        "--force-download",
        action="store_true",
        help="Ignore config output files and existing parts; download from the signed URLs",
    )
    parser.add_argument(
        "--no-prefer-config-output",
        action="store_true",
        help="Do not reuse files that output= already points to in the curl configs",
    )
    parser.add_argument(
        "--copy",
        action="store_true",
        help="Copy the video/audio streams instead of normalizing to h264 yuv420p + aac",
    )
    parser.add_argument(
        "--fail-on-duplicate-audio",
        action="store_true",
        help="Fail the batch if two outputs have the same sha256 of the extracted AAC",
    )
    parser.add_argument("--summary-json", type=Path, help="Write the summary as JSON; rewritten at every stem")


def _add_pace_arguments(parser: argparse.ArgumentParser) -> None:
    """Pacing, the per-run cap and what a failed stem does to the batch."""
    parser.add_argument(
        "--pace",
        default=DEFAULT_PACE,
        help=(
            "Random pause in seconds between stems, as MIN-MAX (default 20-60); "
            "0 turns it off; never before the first stem"
        ),
    )
    parser.add_argument(
        "--max-per-run",
        type=int,
        default=DEFAULT_MAX_PER_RUN,
        help="Process at most N stems per run (default 25); the rest is recorded as skipped",
    )
    parser.add_argument(
        "--continue-on-error",
        action="store_true",
        help=(
            "Record a stem that failed and continue instead of stopping the batch; "
            "HTTP 401/403/429 always stops the batch"
        ),
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser of the pairs command."""
    parser = argparse.ArgumentParser(
        description=(
            "Download/merge pairs of video+audio curl configs of Instagram Reels without printing signed URLs."
        ),
        epilog=(
            "Large batches: use --pace MIN-MAX (default 20-60 s) and --max-per-run (default 25) to split "
            "the batch into smaller runs and keep the pacing. The summary in --summary-json is always written "
            "step by step, with or without --continue-on-error; the flag only changes what happens after an ordinary "
            "failure: without it the batch stops (401/403/429 always stops it, with or without the flag); with it, "
            "the batch goes on to the next stem. "
            'See the section "Instagram: browser/Playwright, two streams and MP4" in docs/GUIDE.md.'
        ),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    _add_source_arguments(parser)
    _add_location_arguments(parser)
    _add_processing_arguments(parser)
    _add_pace_arguments(parser)
    return parser


def write_summary(path: Path | None, summary: dict) -> None:
    """Write the incremental summary; an OSError becomes a WARNING and does not stop the batch."""
    if path is None:
        return
    try:
        effects.mkdir(path.parent, parents=True, exist_ok=True)
        effects.write_text(path, json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        print(f"WARNING: could not write --summary-json ({redact(exc)})", file=sys.stderr)


def _build_summary(
    total: int, results: list[dict], stopped_by: str | None, *, refusal_not_recorded: bool = False
) -> dict:
    counts = {"done": 0, "failed": 0, "skipped": 0}
    for item in results:
        counts[item["status"]] = counts.get(item["status"], 0) + 1
    return {
        "schema_version": schemas.version("instagram_summary"),
        "count": total,
        **counts,
        "results": list(results),
        "stopped_by": stopped_by,
        # True when a 401/403/429 could not be written to work/queue.json (the project was busy, or the
        # write failed: disk full, read-only folder): the next run would not know about the refusal.
        "refusal_not_recorded": refusal_not_recorded,
    }


def _skip(results: list[dict], stem: str, reason: str) -> None:
    results.append({"stem": stem, "status": "skipped", "reason": reason})


def _pause_before(stem: str, low: int, high: int) -> None:
    """Random pause, so that the batch never hits the CDN at the pace of a machine."""
    pause = random.uniform(low, high)  # noqa: S311 - pacing jitter, not security
    print(f"-- pacing: waiting {pause:.1f}s before {stem}", file=sys.stderr)
    logs.event(_log, logging.DEBUG, "pace", wait_s=round(pause, 1))
    time.sleep(pause)


def _collect_one(stem: str, video_config: Path, audio_config: Path, output: Path, args) -> dict:
    return process_one(
        stem=stem,
        video_config=video_config,
        audio_config=audio_config,
        output=output,
        parts_dir=args.parts_dir,
        config_output_root=args.config_output_root,
        force_download=args.force_download,
        prefer_config_output=args.prefer_config_output,
        copy_streams=args.copy,
        compute_audio_hash=args.fail_on_duplicate_audio,
    )


def _recorded(args, record, *what):
    """Run a `record_queue_*` call; a refusal left out of the queue (busy lock, failed write) marks the batch
    (`args.queue_unrecorded`) and returns None."""
    try:
        return record(getattr(args, "project", None), *what)
    except QueueNotRecordedError as exc:
        args.queue_unrecorded = True
        print(
            f"ERROR: the refusal was NOT recorded in work/queue.json ({exc.cause}); "
            "record it by hand (queue --action mark --failed) before you run the batch again",
            file=sys.stderr,
        )
        return None


def _record_failure(
    results: list[dict], stem: str, exc: BaseException, args
) -> tuple[str | None, BaseException | None]:
    """Record the failed stem and say whether (and why) the rest of the batch stops."""
    if isinstance(exc, CollectError):
        reason = exc.message
        cooldown = exc.cooldown
    else:
        # An unexpected exception (not a CollectError) must not bring down the summary: record it
        # with the type name and treat it like any other failure.
        reason = redact(f"{type(exc).__name__}: {exc}")
        cooldown = False
    results.append({"stem": stem, "status": "failed", "reason": reason})
    if getattr(exc, "refused", False):
        # Access refusal: the batch ends by the same path as any fatal error, with or without
        # --continue-on-error. The queue gets a stop, never a cooldown or a time.
        status = getattr(exc, "http_status", None)
        stopped_at = _recorded(args, record_queue_refusal, reason, f"http_{status}")
        logs.event(_log, logging.WARNING, "refused", http_status=status, stop_recorded=bool(stopped_at))
        if stopped_at:
            print("-- stop recorded in queue.json (no cooldown: waiting does not bring access back)", file=sys.stderr)
        return "aborted", exc
    if cooldown:
        until = _recorded(args, record_queue_cooldown, reason)
        logs.event(
            _log,
            logging.WARNING,
            "blocked",
            http_status=getattr(exc, "http_status", None),
            cooldown_recorded=bool(until),
        )
        if until:
            print(f"-- cooldown recorded in queue.json until {until}", file=sys.stderr)
        return "cooldown", None
    if not args.continue_on_error:
        return "aborted", exc
    if getattr(exc, "expired", False):
        # URLs captured together expire together: the rest waits for the recapture, without one request per item.
        return "recapture", None
    return None, None


def _fail_repeated_audio(results: list[dict]) -> None:
    """`--fail-on-duplicate-audio`: a finished pair with the audio of an earlier one is `failed`, with both files."""
    seen: dict[str, str] = {}
    for item in results:
        digest = item.get("audio_hash_sha256")
        if item["status"] != "done" or not digest:
            continue
        if digest not in seen:
            seen[digest] = item["output"]
            continue
        item["status"] = "failed"
        item["reason"] = (
            f"duplicate audio hash found: {item['output']} and {seen[digest]} share {digest}. Two posts can use "
            "the same sound; if these do not, one of them received the audio of the other: capture its pair again"
        )
        print(f"ERROR: {item['reason']}", file=sys.stderr)


def run_batch(pairs, *, output_for, args) -> dict:  # noqa: C901, PLR0912, PLR0915 - pace/cap/hold/summary loop
    """Process stems in order with pacing, a limit per run, an incremental summary and block detection."""
    # pylint: disable=too-many-branches  # the same loop the noqa above names
    low, high = parse_pace(args.pace)
    if args.max_per_run < 1:
        die("--max-per-run must be at least 1")
    results: list[dict] = []
    stop_reason: str | None = None
    stopped_by: str | None = None
    fatal: BaseException | None = None
    processed = 0

    def snapshot() -> dict:
        return _build_summary(
            len(pairs), results, stopped_by, refusal_not_recorded=bool(getattr(args, "queue_unrecorded", False))
        )

    try:
        # Check that the summary path is writable before the first stem.
        write_summary(args.summary_json, snapshot())
        for stem, video_config, audio_config in pairs:
            if stop_reason:
                _skip(results, stem, stop_reason)
                continue
            if processed >= args.max_per_run:
                stopped_by = stopped_by or "max-per-run"
                _skip(results, stem, "max-per-run")
                write_summary(args.summary_json, snapshot())
                continue
            item_id = _safe_item_id(stem)
            logs.event(_log, logging.INFO, "pair_item_start", shortcode=item_id)
            result: dict = {}
            try:
                # Before the pause and the per-run slot: an unsafe stem (`die`) fails this item
                # at once, like any other per-item error, instead of aborting the whole batch.
                output = output_for(stem)
                if processed and high > 0:
                    _pause_before(stem, low, high)
                # Right before the request, after the pause: another process may have written a stop or a
                # cooldown to queue.json since the last item.
                held = _queue_hold(args) if processed else None
                if held is None:
                    processed += 1
                    print(f"== {stem} -> {output} ==", file=sys.stderr)
                    result = _collect_one(stem, video_config, audio_config, output, args)
            except Exception as exc:  # noqa: BLE001 - one item's failure must not kill the batch
                stop_reason, fatal = _record_failure(results, stem, exc, args)
                if stop_reason in ("cooldown", "recapture"):
                    stopped_by = stop_reason
                logs.event(_log, logging.INFO, "pair_item_end", shortcode=item_id, status="failed")
            else:
                if held is not None:
                    stop_reason, fatal = held[0], CollectError(held[1])
                    stopped_by = "cooldown" if stop_reason == "cooldown" else stopped_by
                    _skip(results, stem, stop_reason)
                    logs.event(_log, logging.INFO, "pair_item_end", shortcode=item_id, status="skipped")
                else:
                    results.append({**result, "status": "done"})
                    logs.event(_log, logging.INFO, "pair_item_end", shortcode=item_id, status="done")
            write_summary(args.summary_json, snapshot())
    finally:
        if args.fail_on_duplicate_audio:
            _fail_repeated_audio(results)
        write_summary(args.summary_json, snapshot())
    summary = snapshot()
    if fatal is None and summary["refusal_not_recorded"]:
        fatal = CollectError("the refusal was not recorded in work/queue.json; the batch ends with a failure")
    logs.event(
        _log,
        logging.INFO,
        "pair_batch_summary",
        count=summary["count"],
        done=summary["done"],
        failed=summary["failed"],
        skipped=summary["skipped"],
        stopped_by=stopped_by,
    )
    if fatal is not None:
        raise fatal
    return summary


def refuse_when_stopped(pairs, args) -> None:
    """Read `work/queue.json` (read-only) before any request: a stop or cooldown in effect holds the batch.

    An unreadable queue, or an unavailable queue module, also refuses: without knowing, it sends no request.
    """
    held = _queue_hold(args)
    if held is None:
        return
    kind, message = held
    results = [{"stem": stem, "status": "skipped", "reason": kind} for stem, _video, _audio in pairs]
    write_summary(args.summary_json, _build_summary(len(pairs), results, "cooldown" if kind == "cooldown" else None))
    die(message)


def _plan(args):
    """The tools the batch needs, then its `(stem, video, audio)` pairs and where each output goes."""
    ensure_tool("curl")
    ensure_tool("ffmpeg")
    ensure_tool("ffprobe")
    if args.video_config:
        if not args.audio_config or not args.output:
            die("--audio-config and --output are required with --video-config")
        stem = args.video_config.name.removesuffix("_video.conf")
        return [(stem, args.video_config, args.audio_config)], lambda _stem: args.output
    if not args.output_dir:
        die("--output-dir is required with --config-dir")
    return pair_configs(args.config_dir), lambda stem: infer_output_for_stem(stem, args.output_dir, args.layout)


def _main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.project is not None:
        # Standalone entry point (also the shared entry when driven programmatically as
        # `getbrolls.instagram_pairs.main()`): only configure logging when the project
        # root is known and this run is never read-only (it always writes media). With
        # no --project, the logger stays unconfigured — safe per logs.py's own
        # NullHandler guard (see the module docstring above), no file/stderr side effects.
        logs.configure(str(args.project), read_only=False)
    args.prefer_config_output = not args.no_prefer_config_output

    try:
        # Inside the `try`: a missing tool or argument ends like any batch error (exit 1 and
        # the message), never as a traceback.
        pairs, output_for = _plan(args)
        refuse_when_stopped(pairs, args)
        summary = run_batch(pairs, output_for=output_for, args=args)
    except CollectError as exc:
        print(f"-- batch stopped: {exc.message}", file=sys.stderr)
        return exc.code
    except Exception as exc:  # noqa: BLE001 - batch must end with a clean message, not a raw traceback
        print(f"-- batch stopped: {type(exc).__name__}: {redact(str(exc))}", file=sys.stderr)
        return 1

    stopped_by = summary.get("stopped_by")
    print(
        f"-- batch finished: {summary['done']} done, {summary['failed']} failed, "
        f"{summary['skipped']} skipped; stopped by: {stopped_by or 'nothing (the whole batch ran)'}",
        file=sys.stderr,
    )
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 1 if summary["failed"] else 0


def main(argv: list[str] | None = None) -> int:
    """Run the batch and release the log file when it ends, however it ends."""
    for stream in (sys.stdout, sys.stderr):
        # UTF-8 like `getbrolls` itself: a Windows pipe defaults to cp1252, and the paths in the
        # output can have characters outside it. TextIO does not declare `reconfigure`.
        with contextlib.suppress(AttributeError, OSError):
            stream.reconfigure(encoding="utf-8")  # pyright: ignore[reportAttributeAccessIssue]
    try:
        return _main(argv)
    finally:
        logs.shutdown()


if __name__ == "__main__":
    raise SystemExit(main())
