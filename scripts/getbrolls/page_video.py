"""Reader of a page with an embedded player: finds the player's public video, without running JavaScript.

No player is recognized by name: what it looks for in the page already read is the shape. A custom
element with `player` in its name (`<x-player id="…">`, with a player id in an attribute) and/or a
public HTTPS script, on 443, that the page loads (`<script src>` or the `.src = "…"` of an inline loader;
a URL only cited in the text does not count), with a path that looks like the package of a player
(`/players/<id>/…/x.js`, or a `.js` file with `player` in its name). With an id in the element, the script that
has that id is used; without it, the script with a `/players/<id>/` folder comes before the one found only by its
file name. When it is found only by name, with no player element or folder, the candidate comes out with a warning
(`guessed`): a player library may cite an example link. At most one script is read (with a size limit and a time
limit, by `web_text`, without leaving its host); from it come the public HTTPS `.m3u8`/`.mp4` links on 443, checked
afterwards by `stream_check` before they go to `direct_stream` with the page as the referer. Safety does not
come from a list of hosts: it comes from the destination checks (`http.public_url`/`public_destination`, only 443),
the checked egress proxy, the limits on every read, `stream_check`, yt-dlp's native downloader and
the cut only on a local file. The player's `drm` key decides nothing: only the CDM DRM declared in the
playlist stops the route (`stream_check`). An obfuscated funnel, which does not put the player in the HTML, is left
out, with the `suggested_route` for what the page shows (`route_hint`).
"""

import itertools
import logging
import re
from typing import NamedTuple
from urllib.parse import urlsplit

from . import logs, route_hint, web_text
from .errors import ProviderError, RouteRefusal, UnreachableError
from .route_hint import referer_for

_log = logs.get("page_video")

PAGE_MAX_BYTES = 2 * 1024 * 1024
PLAYER_MAX_BYTES = 4 * 1024 * 1024

# `re.ASCII` with `IGNORECASE` in every pattern: without it, `ſ` (U+017F) matches `s` and `K` (U+212A) matches `k`.
_ID = r"[A-Za-z0-9_-]{8,64}"
# The opening of an element with `player` in its name; the fixed limits on each side keep the cost per
# position constant. Only the opening is searched; the attributes are read in a short piece (`_element_ids`):
# a single regex up to the `>` scanned the rest of the page again at every tag without `>`, in quadratic time.
_ELEMENT = re.compile(r"<([a-z][a-z0-9-]{0,40}player[a-z0-9-]{0,40})(?![a-z0-9-])", re.IGNORECASE | re.ASCII)
# Attribute that carries the player id: `id`, `player-id`/`playerid` or a `data-…id`.
_ELEMENT_ID = re.compile(
    r"(?<![A-Za-z0-9_-])(?:id|player-?id|data-[a-z0-9-]{0,32}id)\s*=\s*[\"']([A-Za-z0-9_-]{1,96})[\"']",
    re.IGNORECASE | re.ASCII,
)
ELEMENT_LIMIT = 64
ATTRIBUTES_MAX = 2048
# Where the page loads a script: the `src` of a `<script>` tag (read only up to its `>`, with a limit) or the
# `.src = "…"` of an inline loader (`s=document.createElement("script"); s.src="…"`). A URL only cited in the
# text (comment, JSON, link, `data-src`) is not a candidate.
_SCRIPT_OPEN = re.compile(r"<script\b", re.IGNORECASE | re.ASCII)
_SCRIPT_SRC = re.compile(
    r"(?<![A-Za-z0-9_:.-])src\s*=\s*(?:\"([^\"\s<>]{1,2048})\"|'([^'\s<>]{1,2048})'|([^\s\"'<>]{1,2048}))",
    re.IGNORECASE | re.ASCII,
)
_LOADER_SRC = re.compile(r"\.src\s*=\s*[\"']([^\"'\s<>\\]{1,2048})[\"']", re.IGNORECASE | re.ASCII)
SCRIPT_SCAN_LIMIT = route_hint.SCAN_LIMIT
# `player`/`players` folder followed by the id, in the path of the player's package.
_PLAYERS_DIR = re.compile(r"players?", re.IGNORECASE | re.ASCII)
MEDIA_SUFFIXES = (".m3u8", ".mp4")

# The `drm` key (or `isDrm`, `drmEnabled`) turned on: `true`, `"true"`, the `!0` of minified JavaScript, `1`,
# `"1"` or an object that is not empty (`drm:{widevine:…}`). `false`, `!1`, `0`, `null` and `{}` do not turn it on. It
# only goes to the log (`drm_flag`): what stops the route is the CDM DRM in the playlist, not the player's key.
_DRM = re.compile(
    r"[\"']?\b(?:is_?)?drm(?:_?enabled)?[\"']?\s*:\s*"
    r"(?:true\b|[\"'](?:true|1)[\"']|!0(?![0-9])|1(?![0-9.])|\{\s*[^}\s])",
    re.IGNORECASE | re.ASCII,
)
# Sign of the anti-download protection (the alternative video that the player delivers to whoever downloads): only a
# generic key of the player's configuration, with one of these names, turned on or with an address. The names do not
# come from a verified player; a player that uses another name, or a server that swaps the video with no mark in the
# script, cannot be detected without the network (docs/SECURITY.md).
_DECOY = re.compile(
    r"[\"']?\b(?:anti_?download|alternat(?:e|ive)_?video|fake_?video|decoy(?:_?video)?)[\"']?\s*:\s*"
    r"(?:true\b|[\"'](?:true|1|https?:|//)|!0(?![0-9])|1(?![0-9.])|\{\s*[^}\s])",
    re.IGNORECASE | re.ASCII,
)
DECOY_NOTICE = (
    "The player embedded in this page shows a sign of anti-download protection, which can deliver a different "
    "video in place of the original. Compare the preview with the video on the page before you approve."
)

GUESSED_NOTICE = (
    "The player of this page was found only by the file name of the script, with no player element and no "
    "player folder in the path: the link may be an example from a code library, and not the video of the page. "
    "Compare the preview with the video on the page before you approve."
)

DIRECT_LINK_HINT = (
    "If the page shows a video, give its direct link (.m3u8 or .mp4) in place of the page: in the browser, "
    "open DevTools > Network, filter by m3u8 (or mp4), press play and copy the URL of the request. If the page "
    "has no video, use the search of a stock library (`search --provider SOURCE`) or the local original."
)
UNSUPPORTED = "Unsupported URL source"
DRM_REFUSAL = (
    "This video uses browser DRM (Widevine, FairPlay or PlayReady), and getbrolls does not get around DRM. "
    "Ask whoever published it for the original file and import it with `resolve --file`, or choose another source."
)


class PageVideo(NamedTuple):
    """The video found in the page: the link, the page that goes as the referer, the ids and the alternative video sign.

    `player_id` is the player id taken from the path of the script or from the element (`None` without an id). `decoy`
    is the reason (`anti_download_flag`) when the player's configuration has the alternative video key of the
    anti-download protection; `None` without a sign (several renditions in the script do not count). `guessed` says that
    the script was found only by its file name, with no player element in the page and no `/players/<id>/` folder
    in the path.
    """

    media_url: str
    referer: str
    video_id: str | None
    player_id: str | None
    decoy: str | None = None
    guessed: bool = False


def _unescape(text):
    """Text with `\\/` (the escaped slash of JSON) replaced by `/`."""
    return text.replace("\\/", "/")


def _id_tokens(value):
    """The attribute value and each piece after a `-` (`player-abc…` gives itself and `abc…`), if shaped like an id."""
    pieces = [value] + [value.split("-", n)[n] for n in range(1, value.count("-") + 1)]
    return [piece for piece in pieces if re.fullmatch(_ID, piece, re.ASCII)]


def _element_ids(text):
    """`(found_element, ids)`: is there a player element, and the ids of the first `ELEMENT_LIMIT` tags, in order.

    Only a custom element (a name with `-`) with `player` in its name counts. Each tag is read only up to
    its `>`, and at most `ATTRIBUTES_MAX` characters: the cost stays linear in the size of the page.
    """
    seen, ids = False, {}
    matches = (m for m in _ELEMENT.finditer(text) if "-" in m.group(1))
    for match in itertools.islice(matches, ELEMENT_LIMIT):
        seen = True
        attributes = text[match.end() : match.end() + ATTRIBUTES_MAX].partition(">")[0]
        for found in itertools.islice(_ELEMENT_ID.finditer(attributes), 8):
            # Dictionary as an ordered set: no repeats and in order, without scanning a list for each id.
            ids.update(dict.fromkeys(_id_tokens(found.group(1))))
    return seen, list(ids)


def _script_player_id(path):
    """`(is_player_package, id_or_None)` of the path of a script.

    Player package: it ends in `.js` and has a `player`/`players` folder followed by an id, or the file
    name has `player`. The id is the one of the folder, when there is one.
    """
    segments = path.split("/")
    if not segments[-1].lower().endswith(".js"):
        return False, None
    for index, segment in enumerate(segments[:-2]):
        following = segments[index + 1]
        if _PLAYERS_DIR.fullmatch(segment) and re.fullmatch(_ID, following, re.ASCII):
            return True, following
    return "player" in segments[-1].lower(), None


def _script_sources(text):
    """The public HTTPS addresses on 443 that the page loads as a script, in text order and without repeats.

    Only the `src` of the first `SCRIPT_SCAN_LIMIT` `<script>` tags and of the first `.src = "…"`; the whole
    value has to be the address (with `https:` or without a scheme), checked by `route_hint.https_urls`.
    """
    placed = []
    for match in itertools.islice(_SCRIPT_OPEN.finditer(text), SCRIPT_SCAN_LIMIT):
        attributes = text[match.end() : match.end() + ATTRIBUTES_MAX].partition(">")[0]
        src = _SCRIPT_SRC.search(attributes)
        if src:
            placed.append((match.start(), next(group for group in src.groups() if group)))
    placed.extend(
        (match.start(), match.group(1)) for match in itertools.islice(_LOADER_SRC.finditer(text), SCRIPT_SCAN_LIMIT)
    )
    found = {}
    for _, value in sorted(placed):
        expected = "https:" + value if value.startswith("//") else value
        if expected not in found and route_hint.https_urls(value, (".js",)) == [expected]:
            found[expected] = None
    return list(found)


def _scripts(text):
    """`(url, id_or_None, folders)` of each player script that the page loads, in order."""
    found = []
    for url in _script_sources(text):
        path = urlsplit(url).path
        is_player, player_id = _script_player_id(path)
        if is_player:
            found.append((url, player_id, set(path.split("/"))))
    return found


def _pick_player(html):
    """`(found_element, (script_url, player_id) or None)` of the player of the page.

    With ids in the element, the first script whose path has one of them is used; otherwise, the first with a
    `/players/<id>/` folder; otherwise, the first script (found only by its file name).
    """
    text = _unescape(html)
    element, wanted = _element_ids(text)
    scripts = _scripts(text)
    if not scripts:
        return element, None
    for player_id in wanted:
        for url, script_id, segments in scripts:
            if player_id in segments:
                return element, (url, script_id or player_id)
    url, script_id, _ = next((entry for entry in scripts if entry[1] is not None), scripts[0])
    return element, (url, script_id or (wanted[0] if wanted else None))


def _video_id(path):
    """The video id in the path of the link: the folder right above the file, or the file name, if shaped like an id."""
    segments = path.rstrip("/").split("/")
    candidates = [segments[-2]] if len(segments) > 1 else []
    candidates.append(segments[-1].rsplit(".", 1)[0])
    return next((c for c in candidates if re.fullmatch(_ID, c, re.ASCII)), None)


def _media_list(player_js):
    """`(url, video_id)` of each public HTTPS `.m3u8`/`.mp4` link on 443 in the script; HLS first, without repeats."""
    found = route_hint.https_urls(player_js, MEDIA_SUFFIXES)[:ELEMENT_LIMIT]
    found.sort(key=lambda url: not urlsplit(url).path.lower().endswith(".m3u8"))
    return [(url, _video_id(urlsplit(url).path)) for url in found]


def _decoy(player_js):
    """The reason for the alternative video sign (the generic key in the player's configuration), or `None`."""
    return "anti_download_flag" if _DECOY.search(player_js) else None


def _refuse(host, reason, message, suggested_route):
    """`page_video` line of the refusal and the error ready to raise, with the next step for the agent."""
    logs.event(_log, logging.WARNING, "page_video", host=host, result="refused", reason=reason)
    return RouteRefusal(message, suggested_route=suggested_route)


def _read_script(url):
    """The text of the only player script read: limits and checks of `web_text`, without leaving the script's host."""
    script_host = (urlsplit(url).hostname or "").lower()
    return web_text.get_text(url, PLAYER_MAX_BYTES, allowed_hosts=(script_host,))[1]


def find(page_url, source_for_host=None):
    """The video of the player embedded in the page.

    Raises `RouteRefusal` (with `suggested_route`) when the page does not open, has no embedded player or
    the player's script does not have the link of the video. `source_for_host(host)` is the name of the getbrolls
    source that serves a host (for the `<iframe>` of `suggested_route`). The player's `drm` key refuses nothing (it
    goes to the log).
    """
    host = (urlsplit(page_url).hostname or "-").lower()
    try:
        final_url, html = web_text.get_text(page_url, PAGE_MAX_BYTES)
    except ProviderError as error:
        check = f" {error.hint}" if isinstance(error, UnreachableError) else ""
        raise _refuse(
            host,
            "page_unreadable",
            f"{UNSUPPORTED}: could not read the page ({error}).{check} {DIRECT_LINK_HINT}",
            route_hint.page_unreadable(),
        ) from None
    element, player = _pick_player(html)
    if player is None:
        logs.event(_log, logging.INFO, "page_video", host=host, result="none", reason="no_player")
        raise RouteRefusal(
            f"{UNSUPPORTED}: the page has no player that getbrolls can read. {DIRECT_LINK_HINT}",
            suggested_route=route_hint.for_page(final_url, html, element, source_for_host),
        )
    player_url, player_id = player
    guessed = not element and _script_player_id(urlsplit(player_url).path)[1] is None
    try:
        player_js = _read_script(player_url)
    except ProviderError as error:
        raise _refuse(
            host,
            "player_unreadable",
            f"{UNSUPPORTED}: found a player embedded in the page, but could not read its script ({error}). "
            + DIRECT_LINK_HINT,
            route_hint.for_page(final_url, html, True, source_for_host),
        ) from None
    videos = _media_list(player_js)
    if not videos:
        raise _refuse(
            host,
            "no_media",
            f"{UNSUPPORTED}: found a player embedded in the page, but the address of the video is not in its "
            f"public script. {DIRECT_LINK_HINT}",
            route_hint.for_page(final_url, html, True, source_for_host),
        )
    video = _page_video(videos[0], final_url, player_js, player_id, guessed)
    logs.event(
        _log,
        logging.INFO,
        "page_video",
        host=host,
        result="found",
        player="embedded_player",
        drm_flag=bool(_DRM.search(player_js)),
        decoy=video.decoy or "-",
        guessed=guessed,
    )
    return video


def _page_video(media, page_url, player_js, player_id, guessed):
    """The `PageVideo` of the video `media` (link and id) of the player's script, with the page as the referer."""
    media_url, video_id = media
    return PageVideo(media_url, referer_for(page_url), video_id, player_id, _decoy(player_js), guessed)
