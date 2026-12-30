"""`search` and `resolve`: search in the sources, record of the candidates and the spoken summary of the search."""

import logging
import re

from . import _paths, labels, logs
from .empty_searches import record_empty_searches
from .errors import PrerequisiteError
from .fetch_commands import fill_remote_metadata
from .file_type import UNSUPPORTED_PHOTO, file_kind, name_mismatch, sniff_suffix, unsupported_photo
from .ledger import digest
from .media import check_whole, probe
from .models import candidate
from .redaction import one_line
from .runtime import record_warning
from .status_report import retired_beat_message
from .summaries import _count, provider_error_text

_log = logs.get("commands")


# Limit of words that a search sends to the source. Above it the query is a sentence, and a
# video API matches by word: the whole sentence comes back empty without explaining why.
SEARCH_QUERY_TOKENS = 6


# How many titles the spoken search summary shows before it says "(+N in the list)".
SEARCH_SUMMARY_PREVIEW_TITLES = 3


# `--shot` means the same in `search` and in `resolve`: the beat becomes a suffix of the id.
SHOT_RE = r"[A-Za-z0-9_-]{1,80}"


HDR_WARNING = (
    "This file is HDR: the preview shows it without color conversion, greyer than the source, so judge the framing "
    "and not the colors. The final clip is 8-bit and keeps the HDR mark. If you have an SDR version, import that one."
)


def _search_row(c):
    """The copy that goes out in the JSON: the candidate plus what the source knows and the manifest does not keep.

    A shallow copy on purpose. `channel`/`uploader` and `duration_s` are reading
    shortcuts for whoever consumes the search; putting them in the stored candidate would change the
    schema of the manifest without need.
    """
    from .models import shown_title

    row = {**c, "title": shown_title(c)}
    channel = ((c.get("creator") or {}).get("name") or "").strip()
    if channel:
        row["channel"] = channel
        row["uploader"] = channel
    duration = (c.get("media") or {}).get("duration_s")
    if duration is not None:
        row["duration_s"] = duration
    return row


def search_summary_line(  # noqa: PLR0913, PLR0917 - existing size; one field per fact the spoken summary line reports
    rows,
    excluded,
    errors,
    dry_run,
    query_used=None,
    retry=None,
):  # pylint: disable=too-many-arguments,too-many-positional-arguments
    # Legacy: an occurrence that already existed (body identical to the code before 2.6.0).
    """How many came and which are the first three: the summary that fits in one spoken line.

    Zero candidates never goes out silently: the line says which query the source received and, if
    the query was shortened automatically, that this happened.
    """
    if not rows:
        line = "This search returned no candidates."
        if query_used:
            line += f' The source searched for "{query_used}".'
        if retry:
            line += " " + retry["note"]
        else:
            line += " Try shorter terms (entity + action), or record the URL directly with `resolve --url`."
    else:
        titles = [one_line(r.get("title") or r.get("id")) for r in rows[:SEARCH_SUMMARY_PREVIEW_TITLES]]
        line = f"{_count(len(rows), 'candidate', 'candidates')}: " + ", ".join(titles) + "."
        if len(rows) > SEARCH_SUMMARY_PREVIEW_TITLES:
            line += f" (+{len(rows) - SEARCH_SUMMARY_PREVIEW_TITLES} in the list)"
    if excluded:
        line += f" {_count(excluded, 'left out by the rules', 'left out by the rules')}."
    if errors:
        line += f" {_count(len(errors), 'source failed', 'sources failed')}."
    if dry_run:
        line += " Dry run: nothing was recorded in the project."
    if rows and retry:
        line += " " + retry["note"]
    return line


def _refuse_retired_shot(project, shot):
    """`--shot` of a retired beat does not link new footage to it: refuse before searching or downloading."""
    from getbrolls.brief import retired_beat_ids

    if shot in retired_beat_ids(project):
        raise ValueError(retired_beat_message(shot))


def _beat_search_names(project, shot, rules, provider, names):
    """Sources that `search --shot` can query: the ones that the beat in BRIEF.md allows.

    Without a valid BRIEF.md, or with a `--shot` that is not one of its beats, nothing changes: a free
    beat still works as before. With the beat in the brief, a source outside
    `allowed_sources` is refused with the right list, instead of becoming a candidate linked
    to the beat as if the person had allowed that origin.
    """
    from getbrolls.brief import beat_sources
    from getbrolls.brief import searchable as searchable_sources

    _refuse_retired_shot(project, shot)
    allowed = beat_sources(project, shot, rules)
    if allowed is None:
        return names
    searchable = [name for name in allowed if name in searchable_sources()]
    if provider != "auto":
        if provider in allowed:
            return names
        route = (
            f"Search with --provider {searchable[0]} (or --provider auto, which stays within the sources of the beat)."
            if searchable
            else f"None of these sources has a search API: record the footage with "
            f"`resolve --url PUBLIC_URL --shot {shot}` or `resolve --file FILE --shot {shot}`."
        )
        raise ValueError(
            f'The beat "{shot}" in BRIEF.md only accepts footage from {", ".join(allowed)}, and {provider} '
            f"is not in that list. {route} If {provider} also works for this shot, "
            "add the source to allowed_sources of the beat and run `brief --validate`."
        )
    chosen = [name for name in names if name in allowed] or searchable
    if not chosen:
        raise ValueError(
            f'The beat "{shot}" in BRIEF.md only accepts {", ".join(allowed)}, and none of these '
            f"sources has a search API: record the footage with `resolve --url PUBLIC_URL "
            f"--shot {shot}` or `resolve --file FILE --shot {shot}`."
        )
    return chosen


class _SearchContext:  # pylint: disable=too-few-public-methods
    # A simple state container, not an object with behavior.
    """Shared state of one `search` call: request, rules, ledger and chosen sources."""

    def __init__(  # noqa: PLR0913, PLR0917 -- pylint: disable=too-many-arguments,too-many-positional-arguments
        self, args, rules, ledger, names, shot, dry_run
    ):
        self.args = args
        self.rules = rules
        self.ledger = ledger
        self.names = names
        self.shot = shot
        self.dry_run = dry_run
        # Ids that the rules blocked, adding up the whole sentence and the shortened retry: the short
        # query is broader and usually returns the same blocked ones, which count only once.
        self.excluded = set()


def _search_keep_candidates(ctx, candidates):
    """Filter and decorate the candidates of a source; return (kept items, how many were recorded).

    The ones blocked by the rules go to `ctx.excluded`.
    """
    from getbrolls.rules import allowed, format_report

    args, rules, ledger = ctx.args, ctx.rules, ctx.ledger
    kept_items = []
    registered = 0
    for c in candidates:
        if not allowed(c, rules):
            ctx.excluded.add(c["id"])
            continue
        c["format"] = format_report(c, rules)
        c["match"] = {
            "kind": args.intent,
            "reason": "Search candidate: the visual match must be reviewed.",
        }
        if ctx.shot:
            c["id"] += ":shot:" + ctx.shot
            c["shot"] = ctx.shot
        if ctx.dry_run:
            # A dry run does not go into the manifest: the count in `status`
            # belongs to the video, not to what the agent tried out.
            kept_items.append(c)
            continue
        # Already recorded: what is in the manifest counts. The source may have edited the
        # title since then, and `add` would refuse the new provenance and bring down the
        # whole search halfway, with half of it already written. `resolve` still refuses.
        known = next((x for x in ledger.data["items"] if x["id"] == c["id"]), None)
        added = known if known is not None else ledger.add(c)
        ledger.save("search", added)
        kept_items.append(added)
        registered += 1
    return kept_items, registered


def _search_record_provider_failure(ctx, name, query, exc):
    """Record the failure of a source in the search and, outside --dry-run, in the library as a `miss`."""
    from getbrolls import library

    record_warning("PROVIDER_FAILED", provider_error_text(name, exc))
    # A source that failed is cheap and honest learning; it is marked
    # as `auto` because nobody typed this record. In `--dry-run`,
    # no: a dry run does not write anywhere, and a
    # failure while trying things out cannot become the user's editorial memory.
    if ctx.dry_run:
        return
    try:
        library.learn_query(query, name, "miss", note=str(exc), auto=True, project=ctx.args.project)
    except (ValueError, OSError) as failure:
        record_warning("LIBRARY_WRITE_FAILED", labels.reason(failure))


def _search_one_provider(ctx, name, query, so_far, retry):
    """Search a single source; return (kept items, error or None, how many were recorded)."""
    from getbrolls import providers

    args = ctx.args
    try:
        candidates = providers.search(name, query, args.limit - so_far, media=getattr(args, "media", "any"))
    except ValueError as exc:
        _search_record_provider_failure(ctx, name, query, exc)
        return [], {"provider": name, "error": str(exc)}, 0
    # ledger.add/save stay outside the provider try: a disk/write error here is not the
    # provider's fault and must not be attributed to it as a search failure.
    kept_items, registered = _search_keep_candidates(ctx, candidates)
    logs.event(
        _log,
        logging.INFO,
        "search",
        provider=name,
        media=getattr(args, "media", "any"),
        intent=args.intent,
        shot=ctx.shot,
        query_words=len(query.split()),
        results=len(kept_items),
        retry=retry,
    )
    return kept_items, None, registered


def _search_sweep(ctx, query, retry=False):
    """One sweep through the chosen sources, with this exact query."""
    args = ctx.args
    items, errors = [], []
    answered = []
    for name in ctx.names:
        if len(items) >= args.limit:
            break
        kept_items, error, registered = _search_one_provider(ctx, name, query, len(items), retry)
        items.extend(kept_items)
        if error is not None:
            errors.append(error)
            continue
        answered.append((name, query, registered))
    return items, errors, answered


def _search_with_shortening(ctx):
    """Sweep with the query asked for; if it comes back empty and is long, try once more with it shortened."""
    args = ctx.args
    query_used = args.query
    items, errors, answered = _search_sweep(ctx, query_used)
    # A whole sentence becomes the query and comes back empty: the APIs match by word, and a
    # sentence of twelve words does not match any title. Instead of silently returning
    # `items: []`, shorten it once and say what was done.
    retry = None
    tokens = args.query.split()
    if not items and not errors and len(tokens) > SEARCH_QUERY_TOKENS:
        # The same cut that `brief --beat` uses to build the query of the beat: it takes out the
        # words that do not narrow anything and keeps the first ones that are left.
        from getbrolls.brief import search_query

        short = search_query({"target": args.query, "queries": []}, SEARCH_QUERY_TOKENS)
        # Returned but blocked is not "returned nothing": the note says which of the two happened.
        outcome = "returned only footage blocked by the rules" if ctx.excluded else "returned nothing"
        items, errors, retry_answered = _search_sweep(ctx, short, retry=True)
        answered = answered + retry_answered
        retry = {
            "from": args.query,
            "to": short,
            "note": (
                f'The search for "{args.query}" {outcome}, so it was repeated once '
                f'with the first {SEARCH_QUERY_TOKENS} words ("{short}"): '
                "stock libraries and YouTube match by word, not by whole sentence."
            ),
        }
        query_used = short
    return {
        "query_used": query_used,
        "items": items,
        "errors": errors,
        # What the rules blocked for the whole sentence stays blocked after the retry.
        "excluded": len(ctx.excluded),
        "retry": retry,
        "answered": answered,
    }


def _build_search_result(ctx, outcome):
    """Build the response envelope of `search`: summary, dry-run note and hints from the library."""
    from getbrolls import library
    from getbrolls.rules import domain_matches

    args, rules, dry_run = ctx.args, ctx.rules, ctx.dry_run
    query_used, items, errors, excluded, retry = (
        outcome["query_used"],
        outcome["items"],
        outcome["errors"],
        outcome["excluded"],
        outcome["retry"],
    )
    items.sort(key=lambda c: not domain_matches(c.get("source_url"), rules["preferred_domains"]))
    shown = [_search_row(c) for c in items]
    result = {
        # Verdict first: whoever reads the JSON wants to know what came up before
        # opening the whole list.
        "summary": {"line": search_summary_line(shown, excluded, errors, dry_run, query_used, retry)},
        "items": shown,
        "errors": errors,
        "excluded_by_rules": excluded,
        "editorial_rules": rules["editorial_rules"],
        "dry_run": dry_run,
        "query": args.query,
        # What the source actually received: without this the shortening would be invisible.
        "query_used": query_used,
    }
    if retry:
        result["retry"] = retry
    if dry_run:
        result["note"] = (
            "Dry run: nothing was recorded in the project. Run it again without "
            "`--dry-run` to keep the candidates that you want."
        )
    # Hints from the library are editorial memory, not permission: each one
    # repeats `rights_not_transferable` and none of them touches the candidate.
    found = library.hints(args.query, project=args.project)
    if found:
        result["library_hints"] = found
    return result


def _search_names(args, rules, shot):
    """List of sources to sweep: the ones that the user prefers, or only one if --provider was explicit."""
    names = rules["preferred_providers"][args.intent] if args.provider == "auto" else [args.provider]
    if shot:
        names = _beat_search_names(args.project, shot, rules, args.provider, names)
    if not names:
        raise ValueError("No source is set up: use resolve --file, Commons/NASA or set the key of a stock library.")
    return names


def _execute_search(args, rules, ledger):
    """`search`: sweep the chosen sources, with the automatic shortening of a long sentence."""
    if "video" not in rules["asset_types"]:
        return {
            "items": [],
            "errors": [],
            "note": (
                "The current APIs search for videos. For an image or a news story, use a local import or browser-plan."
            ),
        }
    args.provider = {"pixel": "pexels", "getbrolls": "auto"}.get(args.provider, args.provider)
    if not 1 <= args.limit <= 50:  # noqa: PLR2004 - matches the "--limit from 1 to 50" message below
        raise ValueError("Use a --limit from 1 to 50.")
    shot = (getattr(args, "shot", None) or "").strip() or None
    # The same rule as `resolve --shot`: the beat becomes a suffix of the id, and that is what
    # links the candidate to BRIEF.md without having to record it again by URL later.
    if shot and not re.fullmatch(SHOT_RE, shot):
        raise ValueError("--shot: use 1–80 letters, numbers, hyphens or underscores.")
    dry_run = bool(getattr(args, "dry_run", False))
    names = _search_names(args, rules, shot)
    ctx = _SearchContext(args, rules, ledger, names, shot, dry_run)
    outcome = _search_with_shortening(ctx)
    # A source that answered with nothing for this beat: the ladder does not suggest it again.
    # Only the final result counts: if the shortening found something, the search was not empty.
    # Shots that the person already rejected are nothing either: the same search would bring only them again.
    # The record takes the query that was asked for, which is the one that the ladder would suggest again.
    found = [c for c in outcome["items"] if (c.get("approval") or {}).get("status") != "rejected"]
    if shot and not found and not dry_run:
        empty = [(name, args.query) for name, _query, _kept in outcome["answered"]]
        if empty:
            record_empty_searches(ledger, shot, empty)
    if not outcome["items"] and outcome["errors"]:
        raise ValueError("; ".join(provider_error_text(e["provider"], e["error"]) for e in outcome["errors"]))
    return _build_search_result(ctx, outcome)


def _resolve_build_candidate(args):
    """Create the candidate from --file (local import) or --url (remote source)."""
    from getbrolls import providers

    if args.file:
        path = labels.real_path(args.file)
        if not _paths.strict_is_file(path):
            raise ValueError(_paths.not_a_file(path, "--file") or "The local file does not exist.")
        if unsupported_photo(path):
            raise ValueError(UNSUPPORTED_PHOTO)
        if getattr(args, "referer", None):
            raise ValueError("--referer only applies with --url (the direct link to the video).")
        sha = digest(path)
        c = candidate("local", sha[:16], path.name)
        c["local_path"] = str(path)
        c["local_sha256"] = sha
        c["media"] = probe(path)
        check_whole(path, c["media"])
        mismatch = name_mismatch(path)
        if mismatch:
            record_warning("FILE_TYPE_MISMATCH", mismatch)
        if "color_transfer" in c["media"]:
            record_warning("PREVIEW_LIMITATION", HDR_WARNING)
        c["acquisition"] = {
            "status": "available",
            "method": "local",
            "evidence": [],
        }
        c["preview"]["seek_mode"] = "local"
        return c
    c = providers.resolve(args.url, referer=getattr(args, "referer", None))
    fill_remote_metadata(c)
    return c


def _resolve_context_files(c, args):
    """Attach --context-image/--full-preview-file to the candidate, with hash and media."""
    for argument, field, option in (
        (args.context_image, "context_image", "--context-image"),
        (args.full_preview_file, "full_preview", "--full-preview-file"),
    ):
        if not argument:
            continue
        # The frame of the person works with any source; the finished composition has to match the local file.
        if field == "full_preview" and not args.file:
            raise ValueError("The finished composition needs a local B-roll in --file.")
        auxiliary = labels.real_path(argument)
        if not _paths.strict_is_file(auxiliary):
            raise ValueError(_paths.not_a_file(auxiliary, option) or "The context/composition file was not found.")
        c[field + "_path"] = str(auxiliary)
        c[field + "_sha256"] = digest(auxiliary)
        try:
            c[field + "_media"] = probe(auxiliary)
            check_whole(auxiliary, c[field + "_media"])
        except PrerequisiteError:
            raise  # a missing ffprobe belongs to the installation (exit 4), not to the file
        except ValueError as error:
            raise ValueError(f"{option}: {error}") from error
        if field == "context_image" and sniff_suffix(auxiliary, None) not in (".png", ".jpg", ".webp"):
            raise ValueError("--context-image must be a PNG/JPG/WebP image.")


def _resolve_local_metadata(c, args):
    """Infer or validate asset-type, title and capture date for a `resolve --file`."""
    if not args.file:
        if args.asset_type or args.title or args.captured_at:
            raise ValueError("Local metadata needs --file.")
        return
    path = labels.real_path(args.file)
    inferred = file_kind(path)
    c["asset_type"] = args.asset_type or inferred
    if (c["asset_type"] == "video") != (inferred == "video"):
        raise ValueError("asset-type does not match the format of the file.")
    c["media"]["kind"] = "video" if c["asset_type"] == "video" else "image"
    if args.title:
        c["title"] = args.title
    if args.captured_at:
        from datetime import datetime

        try:
            datetime.fromisoformat(args.captured_at)
        except ValueError:
            raise ValueError(
                "--captured-at needs a date such as 2026-09-14 (with the time, if you know it: 2026-09-14T10:30)."
            ) from None
        c["captured_at"] = args.captured_at


def _resolve_source_info(c, args):
    """Write `--source-url`, which only applies with `--file`, and `--creator`, the name that the person gives.

    With `--url`, that name takes the place of the one that the page says; the address of its account stays."""
    if args.source_url:
        if not args.file:
            raise ValueError("--source-url only applies with --file: with --url, the link is already the source.")
        from getbrolls.http import public_url

        url = public_url(args.source_url)
        if not url:
            raise ValueError("The source must be a public HTTPS URL without credentials.")
        c["source_url"] = url
    if (args.creator or "").strip():
        c["creator"]["name"] = args.creator


def _resolve_shot_suffix(c, args):
    """Add the beat as a suffix to the id of the candidate, when --shot was given."""
    if not args.shot:
        return
    if not re.fullmatch(SHOT_RE, args.shot):
        raise ValueError("--shot: use 1–80 letters, numbers, hyphens or underscores.")
    c["id"] += ":shot:" + args.shot
    c["shot"] = args.shot


def _keep_recorded_title(ledger, c):
    """The same file, recorded with the title that an older version gave it, is not a file with other metadata."""
    from .models import shown_title

    old = next((item for item in ledger.data["items"] if item["id"] == c["id"]), None)
    if old is not None and shown_title(old) == c.get("title"):
        c["title"] = old["title"]


def _execute_resolve(args, rules, ledger):
    """`resolve`: record a candidate from a public URL or a local file that is already authorized."""
    from getbrolls.rules import allowed, format_report

    for flag, value in (("--file", args.file), ("--url", args.url)):
        if value is not None and not value.strip():
            raise ValueError(f"{flag} cannot be empty: give the real path or URL.")
    if args.shot:
        # Before reading the file or the URL: nothing new goes into a retired beat.
        _refuse_retired_shot(args.project, args.shot)
    c = _resolve_build_candidate(args)
    # The same record that `search` makes: the intent belongs to the person, and without it the
    # candidate from a URL always went in as "literal", even when it was not.
    c["match"]["kind"] = getattr(args, "intent", None) or c["match"].get("kind") or "literal"
    _resolve_context_files(c, args)
    _resolve_local_metadata(c, args)
    _resolve_source_info(c, args)
    _resolve_shot_suffix(c, args)
    if c.get("asset_type") in ("news_screenshot", "web_screenshot") and not c.get("source_url"):
        raise ValueError("A screenshot needs --source-url to keep its origin.")
    if not allowed(c, rules):
        raise ValueError("This source or asset type is blocked by your rules.")
    c["format"] = format_report(c, rules)
    _keep_recorded_title(ledger, c)
    c = ledger.add(c, creator_given=bool((args.creator or "").strip()))
    ledger.save("resolve", c)
    logs.event(
        _log,
        logging.INFO,
        "resolve",
        provider=c["provider"],
        candidate=c["id"],
        kind="file" if args.file else "url",
    )
    # The same flat shortcuts that the search returns (`channel`, `uploader`,
    # `duration_s`): whoever lists C2 reads both commands the same way. They belong only
    # to the response: in the manifest they are still in `creator.name` and `media.duration_s`.
    return _search_row(c)
