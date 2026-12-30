"""Storyboard and credits generated from the canonical manifest."""

# pylint: disable=missing-function-docstring
# Legacy: pre-existing occurrences in `safe_preview_url`, `segment_label`,
# `source_domain` and `script_bubble` (body identical to the code before 2.6.0).

import html
from datetime import date
from urllib.parse import quote

from . import layout, logs
from .models import is_media_path, shown_review, shown_title, signature
from .redaction import one_line, visible
from .review import decided_at, review_epoch
from .storyboard import TrustedHtml, render_page


def safe_preview_url(value):
    """The URL of an image or a clip for the page: a public `https://` one, or a file of the project, encoded."""
    from .http import public_url

    if not isinstance(value, str):
        return None
    if value.startswith("https://"):
        return public_url(value)
    return quote(value) if is_media_path(value) else None


# Three buttons: "another source" became an option inside "Ask for changes". The exported value
# (`alternative`) is still the same; only the way to it got shorter.
# Reject on the left and Approve on the right, icon only; the name is in the `aria-label` and in the mouse tooltip.
ICON_APPROVE = '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="m5 12.5 4.5 4.5L19 7.5"/></svg>'
ICON_REJECT = '<svg class="icon" viewBox="0 0 24 24" aria-hidden="true"><path d="m6.5 6.5 11 11m0-11-11 11"/></svg>'
REVIEW_PANEL = (
    '<section class="review-panel"><h2>Does this shot work?</h2>'
    '<div class="review-actions">'
    '<button data-decision="rejected" data-key="R" aria-keyshortcuts="R" aria-pressed="false"'
    ' aria-label="Reject" title="Reject: drops this shot. It will not be downloaded.">'
    f"{ICON_REJECT}</button>"
    '<button data-decision="changes" data-key="J" aria-keyshortcuts="J" aria-pressed="false"'
    ' title="You write what to change (another part of the video, or another video) and the agent redoes it.">'
    "Ask for changes</button>"
    '<button data-decision="approved" data-key="A" aria-keyshortcuts="A" aria-pressed="false"'
    ' aria-label="Approve" title="Approve: marks this shot as approved. It is downloaded to your folder later.">'
    f"{ICON_APPROVE}</button>"
    "</div>"
    '<button class="comment-toggle" type="button" aria-expanded="false">Comment</button>'
    '<div class="review-fields" hidden>'
    '<label class="want-other" hidden><input type="checkbox" data-alternative>'
    " Not this video: find another one</label>"
    '<label>What to change<textarea data-comment rows="3"'
    ' placeholder="Say in one line what you wanted…"></textarea></label>'
    '<label class="other-url" hidden>Found another video? Paste the link (optional)'
    '<input data-suggestion type="url" placeholder="https://…"></label>'
    '<button class="confirm-review" type="button" hidden>Confirm the change request</button>'
    "</div>"
    '<p data-review-status class="feedback" role="status"></p></section>'
)


def timecode(seconds):
    """Seconds → MM:SS.ff, the Storyboard's interval notation."""
    minutes, rest = divmod(float(seconds), 60)
    return f"{int(minutes):02d}:{rest:05.2f}"


def segment_label(c):
    if c["segment"]["start_s"] is not None:
        return f"{timecode(c['segment']['start_s'])}–{timecode(c['segment']['end_s'])}"
    if is_still(c):
        return "Still image"
    return "Whole video"


def source_domain(url):
    from urllib.parse import urlsplit

    host = urlsplit(url).hostname or ""
    return host.removeprefix("www.")


def is_still(c):
    """Is this shot a photo, a screenshot or another still image? It never has a moving preview."""
    return c.get("media", {}).get("kind") == "image"


def no_image_text(c, source):
    """What the source card says in the place of its image. It only sends the person to a link that is there."""
    text = "No preview yet." if is_still(c) or not source else "No moving preview."
    return text + (" See the original at the link." if source else "")


def starts_a_line(text):
    """`text` with a capital first letter, for a line of its own; in the middle of a sentence it stays as it is.

    A first word that is a name or an address (`iPhone`, `https://…`) keeps its letters.
    """
    text = str(text or "")
    first = text.split(maxsplit=1)[0].rstrip(".,;:!?") if text.strip() else ""
    return text[:1].upper() + text[1:] if first.isalpha() and first.islower() else text


def source_card(c, source, sheet, poster, esc):
    """The collected source as a card: thumbnail (sheet when it exists), identity and link."""
    # The card shows the poster; the full contact sheet follows inline below it.
    thumb = poster or sheet
    image = (
        f'<img class="source-thumbnail" src="{esc(thumb)}" alt="" loading="lazy">'
        if thumb
        # The detail panel is where the long sentence fits: the gallery only says "No preview yet",
        # and here the person learns what to do about it.
        else f'<span class="source-thumbnail placeholder">{no_image_text(c, source)}</span>'
    )
    usage = {
        "unknown": "not checked yet",
        "permitted": "you noted that you can use it",
        "restricted": "restricted use",
    }.get(c["rights"]["status"], c["rights"]["status"])
    # The id is a hash: it comes after the title, out of the prime spot of the card.
    details = [
        f"<strong>{esc(shown_title(c))}</strong>",
        f'<code title="Internal id of this shot">{esc(c["id"])}</code>',
    ]
    if c["segment"]["start_s"] is not None:
        details.append(f"<p>{esc(starts_a_line(cut_label(c)))}</p>")
        duration = c.get("media", {}).get("duration_s")
        if duration:
            left = max(0.0, min(100.0, 100 * c["segment"]["start_s"] / duration))
            width = max(0.5, min(100.0 - left, 100 * (c["segment"]["end_s"] - c["segment"]["start_s"]) / duration))
            details.append(
                f'<span class="cut-position" role="img" aria-label="Position of the cut in the video">'
                f'<span style="left:{left:.2f}%;width:{width:.2f}%"></span></span>'
            )
    if c.get("creator", {}).get("name"):
        details.append(f"<p>Creator: {esc(c['creator']['name'])}</p>")
    if c.get("captured_at"):
        details.append(f"<p>Captured on: {esc(c['captured_at'])}</p>")
    reason = c.get("match", {}).get("reason") or "not recorded yet"
    details.append(f"<p>Why this one: {esc(starts_a_line(reason))}</p>")
    credit = c["rights"].get("attribution")
    if credit and credit != c.get("creator", {}).get("name"):
        details.append(f"<p>Credit: {esc(credit)}</p>")
    details.append(
        f"<p>Can you use it? {esc(starts_a_line(usage))}. You check the source's license before you publish.</p>"
    )
    info = '<div class="source-link-info">'
    if source:
        info += f'<span class="source-domain">{esc(source_domain(source))}</span>'
    info += '<div class="source-details">' + "".join(details) + "</div>"
    info += (
        '<span class="source-link-label">Open the original source ↗</span>'
        if source
        else '<span class="source-link-label">Your own recording · no external source</span>'
    )
    info += "</div>"
    if source:
        return (
            f'<a class="source-link-card" href="{html.escape(source)}" target="_blank" rel="noopener noreferrer">'
            f"{image}{info}</a>"
        )
    return f'<div class="source-link-card">{image}{info}</div>'


def script_bubble(narration, esc):
    if not narration:
        return ""
    return (
        '<div class="caption-content review-script"><span class="script-label">Script line</span>'
        f'<blockquote tabindex="0" role="region" aria-label="Script line">“{esc(narration)}”</blockquote></div>'
    )


def format_seconds(value):
    """Seconds as a short label: 7 → "7.0 s", 7.417 → "7.4 s"."""
    return f"{value:.1f} s"


def cut_label(candidate):
    """Where the cut sits in the source: 'cut 0:59.0–1:05.0 of 2:02.4'."""
    from .media import clock

    seg = candidate["segment"]
    if seg["start_s"] is None:
        return "cut not set yet"
    text = f"cut {clock(seg['start_s'])}–{clock(seg['end_s'])}"
    duration = candidate.get("media", {}).get("duration_s")
    if duration:
        text += f" of {clock(duration)}"
    return text


def contact_sheet_figure(candidate, sheet, esc):
    """Inline contact sheet with a per-cell time legend when ffmpeg drew no labels."""
    preview = candidate["preview"]
    times = preview.get("frame_times_s") or []
    grid = preview.get("sheet_grid") or []
    caption = f"Frames of the shot ({len(times)})" if times else "Frames of the shot"
    if len(grid) == 2:  # noqa: PLR2004 - `grid` is [columns, rows]
        caption += f" · {grid[0]}×{grid[1]} grid"
    caption += " · " + cut_label(candidate)
    legend = ""
    if times and not preview.get("sheet_labels"):
        cells = " · ".join(f"{i + 1} = {format_seconds(t)}" for i, t in enumerate(times))
        legend = f'<p class="sheet-legend">{esc(cells)}</p>'
    return (
        f'<figure class="contact-sheet"><a href="{esc(sheet)}" target="_blank" rel="noopener">'
        f'<img src="{esc(sheet)}" alt="Frames of the shot" loading="lazy"></a>'
        f"<figcaption>{esc(caption)} · open full size</figcaption>{legend}</figure>"
    )


def _render_credits_header():
    """Frontmatter and title of credits.md, with today's local date."""
    today = date.today().isoformat()  # noqa: DTZ011 - local date; tz-aware would shift day near midnight
    return [
        "---",
        "type: credits",
        "status: current",
        "created: " + today,
        "updated: " + today,
        "tags: [get-brolls, credits]",
        "---",
        "",
        "# Collection credits",
        "",
    ]


def _credit_path(ledger, c):
    """Where the collected file of `c` is, for credits.md; `None` without one.

    In layout 0 it is the recorded path, which starts next to credits.md. In layout 1 the clips are outside
    `brolls/`, so it is the real path from the project folder, the same one that `ORIGEM.md` gives.
    """
    path, project = c["output"]["path"], ledger.root.parent
    if not is_media_path(path):
        return None
    try:
        with logs.handled():
            if layout.clip_roots(project) == (ledger.root / "clips",):
                return path
            found = layout.output_file(project, path, sha256=c["output"]["sha256"])
            return found.relative_to(project).as_posix()
    except (OSError, ValueError):
        # Two different files with this name, or a folder that cannot be read: `verify` and `deliver` report it,
        # and the page is still written.
        return path


def _render_credit_lines(c, out):
    """Credit lines of this item for credits.md, when there is a collected file."""
    # `one_line`: no value of the candidate breaks the line and forges another field.
    from .delivery_render import evidence_line, inert, plugin_label, source_label

    plugin = plugin_label(c)
    return [
        f"## {one_line(c['id'])}",
        f"- File: {one_line(out)}",
        # Plugin source: the title of the file at the source (for example, the file name in
        # the local folder) goes in too; a built-in source still has no such line.
        *([f"- Title at the source: {inert(shown_title(c) or 'not provided', plugin)}"] if plugin else []),
        f"- Source: {one_line(source_label(c, plugin))}",
        f"- Creator: {inert(c['creator'].get('name') or 'not provided', plugin)}",
        f"- License: {inert(c['rights'].get('license_name') or 'see the evidence', plugin)}",
        f"- License URL: {inert(c['rights'].get('license_url') or 'not provided', plugin)}",
        f"- Evidence: {evidence_line(c['rights']['evidence'], plugin)}",
        "",
    ]


def _person_in_scene(c):
    """The frame of the person that goes into the composed scene, or None.

    A ready composition (`full`) already has the person in the image, and without a local preview
    there is no B-roll to compose: in those cases the frame is only context.
    """
    if c["preview"].get("scope") == "full" or not c["preview"].get("poster_path"):
        return None
    return safe_preview_url(c["preview"].get("context_path"))


def _render_item_content(c, esc):
    """HTML of this item's panel: script line, source with the contact sheet and, below, the decision."""
    p = safe_preview_url(c["preview"].get("poster_path") or c["preview"].get("poster_url"))
    sheet = safe_preview_url(c["preview"].get("contact_sheet_path"))
    source = safe_preview_url(c["source_url"])
    context = safe_preview_url(c["preview"].get("context_path"))
    content = source_card(c, source, sheet, p, esc)
    if context and not _person_in_scene(c):
        content += (
            f'<figure class="context-still"><img src="{esc(context)}" alt="Frame of the person, '
            'for context" loading="lazy"><figcaption>You on camera (context)</figcaption></figure>'
        )
    if sheet:
        content += contact_sheet_figure(c, sheet, esc)
    if c["preview"].get("warning"):
        content += f'<p role="status">{esc(c["preview"]["warning"])}</p>'
    if not c.get("local_path"):
        content += (
            '<p class="source-note">'
            + ("Only the source's image is available here." if p or sheet else "Nothing from the source is here yet.")
            + ("" if is_still(c) else " A moving preview needs the original file on your computer.")
            + "</p>"
        )
    # The decision comes last: `review.js` pins it to the bottom of the screen, always at hand.
    return TrustedHtml(
        script_bubble(c.get("narration"), esc)
        + f'<section class="review-source"><h2>Source</h2>{content}</section>'
        + REVIEW_PANEL
    )


def _render_item_record(c, source, p, context):
    """The record (`records[]`) of this item for the Storyboard, review state included."""
    when = decided_at(c)
    review = shown_review(c) | ({"decided_at": when} if when else {})
    return {
        "id": c["id"],
        "signature": signature(c),
        "state": "pending",
        "title": visible(shown_title(c)),
        "segment": c["segment"],
        "asset_type": c.get("asset_type", "video"),
        "captured_at": visible(c.get("captured_at")),
        "source": source,
        "narration": visible(c.get("narration")),
        "collection_reason": visible(c.get("match", {}).get("reason")),
        "creator": visible(c.get("creator", {}).get("name")),
        "poster": p,
        "context_poster": context,
        # What the page was given: every saved file brings it back, and only a difference from it is a decision.
        "review": {**review, "comment": visible(review["comment"])} if review.get("comment") else review,
        "reviewEpoch": review_epoch(c),
    }


def _image_label(c, image, has_preview):
    """What the big image of the shot is."""
    if not image:
        return "No preview yet"
    if is_still(c):
        return "Still image"
    return "Shot from the video" if has_preview else "Source image · no moving preview"


def _render_item(ledger, c, esc):
    """The record, the Storyboard item and the credit lines (if there is a file) of a candidate."""
    p = safe_preview_url(c["preview"].get("poster_path") or c["preview"].get("poster_url"))
    gif = safe_preview_url(c["preview"].get("gif_path"))
    source = safe_preview_url(c["source_url"])
    has_preview = bool(c["preview"].get("poster_path"))
    context = safe_preview_url(c["preview"].get("context_path"))
    content = _render_item_content(c, esc)
    record = _render_item_record(c, source, p, context)
    story_item = {
        "title": shown_title(c),
        "content": content,
        "presenter": p,
        "person": _person_in_scene(c),
        "presenterLabel": _image_label(c, p, has_preview),
        "no_preview": not has_preview,
        "gif": gif,
        "poster": None,
        "time": segment_label(c),
        "status": c["state"],
        # The script line is already in the details panel as a bubble; nothing to repeat.
        "narration": None,
    }
    out = _credit_path(ledger, c)
    credit_lines = _render_credit_lines(c, out) if out else []
    return record, story_item, credit_lines


# Layout 1 keeps the final clip in `broll/`, outside `brolls/`: the page opened straight
# from disk does not reach that folder, and only `serve` can find the clip by its logical path.
FILE_NOTICE = (
    '<div id="gb-file-notice" hidden style="position:sticky;top:0;z-index:9;padding:10px 16px;'
    'background:#fff3cd;color:#3d2c00;font:14px/1.4 system-ui,sans-serif;border-bottom:1px solid #e0c36b">'
    "This Storyboard belongs to a project with <code>project.json</code> (layout 1), which keeps the final clips "
    "in <code>broll/</code>: opened straight from disk, the page does not show them. "
    "Open it with the <code>serve</code> command of getbrolls."
    "</div>"
    '<script>if (location.protocol === "file:") '
    'document.getElementById("gb-file-notice").hidden = false;</script>'
)


def _with_file_notice(page, ledger):
    """The layout 1 page warns, when opened through `file://`, that it needs `serve`; the layout 0 page is unchanged."""
    if layout.info(ledger.root.parent).version != 1:
        return page
    head, sep, rest = page.partition("<body")
    if not sep:
        return page.replace("</body>", FILE_NOTICE + "</body>", 1)
    tag_end = rest.find(">")
    if tag_end < 0:
        return page
    return head + sep + rest[: tag_end + 1] + FILE_NOTICE + rest[tag_end + 1 :]


def render(ledger):
    """Regenerate review.html and credits.md from the manifest; return the path of review.html."""
    records = []
    story_items = []
    credits_lines = _render_credits_header()

    def esc(s):
        return html.escape(visible(str(s or "")))

    for c in ledger.data["items"]:
        record, story_item, credit_lines = _render_item(ledger, c, esc)
        records.append(record)
        story_items.append(story_item)
        credits_lines += credit_lines
    from .ledger import atomic_write
    from .review import enhance

    page = enhance(render_page(story_items), ledger, records)
    atomic_write(ledger.root / "review.html", _with_file_notice(page, ledger))
    atomic_write(ledger.root / "credits.md", "\n".join(credits_lines))
    return str(ledger.root / "review.html")
