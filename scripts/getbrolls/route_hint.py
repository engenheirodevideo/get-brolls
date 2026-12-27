"""The `suggested_route` of a `resolve` refusal: the video that the page shows and the next command.

Only the HTML already read goes in (no extra request), with a limit on the number of matches and on the
size of each snippet: the cost stays linear in the size of the page. What is looked for: a direct
`.m3u8`/`.mp4` link (HTTPS or with no scheme), a player `<iframe>` and the embedded player. The direct link
and the `<iframe>` of a host that a getbrolls source already serves (`url_hosts` of the registry, asked
through `source_for_host`) become `next_command`; the rest becomes a hint in `alternatives`. Nothing here goes to a log.
"""

import itertools
import re
from urllib.parse import parse_qs, urlsplit, urlunsplit

from .http import public_url

# How many matches of each kind are looked at, and the maximum size of a snippet (URL or attributes).
SCAN_LIMIT = 256
SNIPPET_MAX = 2048
# How many candidate addresses (already with the suffix asked for) are checked, accepted or not.
EXAMINE_LIMIT = 4 * SCAN_LIMIT

DEVTOOLS_HINT = (
    "Open the page in the browser, open DevTools > Network, filter by m3u8 (or mp4), press play and give the "
    "direct link of the request with `resolve --url LINK --referer PAGE`."
)
SEARCH_HINT = (
    "If the page has no video, use the search of a stock library (`search --provider SOURCE`) or the local original."
)
FILE_HINT = "Ask whoever published it for the original file and import it with `resolve --file`."
OFFICIAL_CLIP_HINT = (
    "Find the trailer or an official clip of the same video on YouTube or Instagram and give that link "
    "with `resolve --url`."
)

# Address found in the text: the scheme (optional) and the rest up to a separator of attributes or of text.
_URL = re.compile(
    r"(https?:)?//([A-Za-z0-9.-]{1,253}(?::[0-9]{1,5})?/[^\s\"'<>\\()]{0,2048})", re.IGNORECASE | re.ASCII
)
# Shell metacharacter in a suggested link: `next_command` is an argv, but an agent may join it into a shell
# line without quotes. A link with one of these is not suggested (`&` too: getbrolls does not accept a query).
_SHELL_META = frozenset("`$;&|!*{}^[]~")
_ASCII_URL = re.compile(r"[\x21-\x7e]+")
_IFRAME = re.compile(r"<iframe\b", re.IGNORECASE | re.ASCII)
# The `src` attribute of the tag, and not `data-src` (lazy loading) or another name that ends in `src`.
_SRC = re.compile(r"(?<![A-Za-z0-9_:.-])src\s*=\s*[\"']([^\"']{1,2048})[\"']", re.IGNORECASE | re.ASCII)
_ID = r"[A-Za-z0-9_-]"
_YOUTUBE_EMBED = re.compile(rf"/embed/({_ID}{{11}})(?:[/?#]|$)", re.ASCII)
_INSTAGRAM_EMBED = re.compile(rf"/(p|reel|tv)/({_ID}{{1,64}})/embed", re.ASCII)

# An `<iframe>` of a host that no source serves only counts when the address looks like a video player.
_PLAYER_WORDS = ("player", "embed", "video")


def route(kind, reason, next_command=None, alternatives=()):
    """The `suggested_route` object: `kind`, `reason` (English), `next_command` (argv or `None`) and `alternatives`."""
    return {
        "kind": kind,
        "reason": reason,
        "next_command": list(next_command) if next_command else None,
        "alternatives": list(alternatives),
    }


def drm():
    """DRM of a CDM (Widevine, FairPlay, PlayReady): there is no command; the way out is another source of the video."""
    return route(
        "drm",
        "The video uses browser DRM (Widevine, FairPlay or PlayReady), and getbrolls does not get around DRM.",
        alternatives=(OFFICIAL_CLIP_HINT, FILE_HINT),
    )


def unknown_host():
    """Host that no source claims, in a call that does not open pages (the queue)."""
    return route(
        "unknown_host",
        "No getbrolls source recognizes this host, and this call does not open pages.",
        alternatives=(DEVTOOLS_HINT, SEARCH_HINT),
    )


def page_unreadable():
    """The page did not open: only the hints, no command."""
    return route(
        "page_unreadable",
        "Could not read the page to look for the video.",
        alternatives=(DEVTOOLS_HINT, SEARCH_HINT),
    )


def referer_for(page_url):
    """The page as a referer: scheme, host and path, without query or fragment."""
    parts = urlsplit(page_url)
    return urlunsplit((parts.scheme, parts.netloc, parts.path or "/", "", ""))


def _https(scheme, rest):
    """The address with `https:`; `None` when it came with `http:` (getbrolls only reads HTTPS)."""
    if scheme and scheme.lower() == "http:":
        return None
    return "https://" + rest


def https_urls(text, suffixes=None):
    """Public HTTPS addresses on 443 found in the text (with or without a scheme), in order and without repeats.

    Only visible ASCII; `http:` is left out (getbrolls only reads HTTPS) and the `\\/` of JSON counts as `/`. With
    `suffixes`, only the paths that end in one of them (ignoring case). Checks at most
    `EXAMINE_LIMIT` candidates and returns at most `SCAN_LIMIT` addresses.
    """
    found, examined = [], 0
    for match in _URL.finditer(text.replace("\\/", "/")):
        path = match.group(2).partition("?")[0].partition("#")[0]
        if suffixes is not None and not path.lower().endswith(suffixes):
            continue
        examined += 1
        if examined > EXAMINE_LIMIT:
            break
        url = _https(match.group(1), match.group(2))
        if url is None or not _ASCII_URL.fullmatch(url):
            continue
        try:
            parts = urlsplit(url)
            port = parts.port
        except ValueError:
            continue
        # Only 443: `resolve` refuses another port.
        if port not in {None, 443} or not public_url(url) or url in found:
            continue
        found.append(url)
        if len(found) >= SCAN_LIMIT:
            break
    return found


def direct_links(text):
    """Public HTTPS `.m3u8`/`.mp4` links on 443, with no shell metacharacter, in order and without repeats."""
    return [url for url in https_urls(text, (".m3u8", ".mp4")) if not _SHELL_META.intersection(url)]


def iframe_sources(text):
    """`src` of the first `SCAN_LIMIT` `<iframe>` tags, each one read only up to the `>` of the tag."""
    sources = []
    for match in itertools.islice(_IFRAME.finditer(text), SCAN_LIMIT):
        attributes = text[match.end() : match.end() + SNIPPET_MAX].partition(">")[0]
        src = _SRC.search(attributes)
        if src:
            sources.append(src.group(1).replace("&amp;", "&"))
    return sources


# A DNS name has at most 253 characters: the registry is not even asked about a longer host.
HOST_MAX = 253


def _source_of(host, source_for_host):
    """The getbrolls source that serves `host` or a domain above it (`a.b.example` → `b.example`), or `None`.

    Each suffix is a slice of the host itself (no `join` per label), and a host above `HOST_MAX` is not
    asked about: the cost per iframe stays limited.
    """
    if source_for_host is None or not host or len(host) > HOST_MAX:
        return None
    start = 0
    while True:
        dot = host.find(".", start)
        if dot < 0:
            return None
        name = source_for_host(host[start:])
        if name:
            return name
        start = dot + 1


def _once_per_host(source_for_host):
    """`source_for_host` with the answer kept per host: the same page does not ask twice."""
    answers = {}

    def lookup(host):
        if host not in answers:
            answers[host] = source_for_host(host)
        return answers[host]

    return lookup


def _canonical(name, parts):
    """The URL that the source `name` resolves from the address of the `<iframe>`, or `None`."""
    if name == "youtube":
        found = _YOUTUBE_EMBED.search(parts.path)
        ident = found.group(1) if found else (parse_qs(parts.query).get("v") or [None])[0]
        if ident and re.fullmatch(_ID + "{11}", ident):
            return "https://www.youtube.com/watch?v=" + ident
    elif name == "instagram":
        found = _INSTAGRAM_EMBED.search(parts.path)
        if found:
            return f"https://www.instagram.com/{found.group(1)}/{found.group(2)}/"
    return None


def _embed(src, source_for_host):
    """`(source_or_None, url_that_getbrolls_resolves_or_None)` of an iframe `src`; `None` if it is not a player.

    The source comes from the registry (`source_for_host`); a host that no source serves only counts when
    the address looks like a video player (`_PLAYER_WORDS`), and it never becomes a command.
    """
    text = src if not src.startswith("//") else "https:" + src
    try:
        parts = urlsplit(text)
    except ValueError:
        return None
    host = (parts.hostname or "").lower()
    name = _source_of(host, source_for_host)
    if name is not None:
        return name, _canonical(name, parts)
    if host and any(word in (host + parts.path).lower() for word in _PLAYER_WORDS):
        return None, None
    return None


def for_page(page_url, html, embedded_player=False, source_for_host=None):
    """The `suggested_route` of a page with no route: direct link, `<iframe>` of a source, embedded player or nothing.

    `embedded_player` says that the page has an embedded player whose video was not found in the public script.
    `source_for_host(host)` gives the name of the getbrolls source that serves the host (the registry), or `None`.
    A direct link comes before everything (it is the video itself); then the `<iframe>` that a source resolves.
    """
    links = direct_links(html)
    if links:
        return route(
            "direct_link",
            "The page has a direct link to a video; getbrolls resolves that link with the page as the referer.",
            ["resolve", "--url", links[0], "--referer", referer_for(page_url)],
            [f"Other direct links on the page: {len(links) - 1}."] if len(links) > 1 else [],
        )
    if source_for_host is not None:
        source_for_host = _once_per_host(source_for_host)
    embeds = [embed for embed in (_embed(src, source_for_host) for src in iframe_sources(html)) if embed]
    for name, supported in embeds:
        if supported:
            return route(
                "player_embed",
                f"The page embeds a video from the source {name}, which getbrolls resolves by its URL.",
                ["resolve", "--url", supported],
            )
    if embedded_player:
        return route(
            "embedded_player",
            "The page has an embedded player, but the address of the video is not in its public script.",
            alternatives=(DEVTOOLS_HINT,),
        )
    for name, _ in embeds:
        if name is not None:
            how = (
                "Open the video on TikTok and give the full URL @user/video/ID with `resolve --url`."
                if name == "tiktok"
                else f"Open the video at the source itself ({name}) and give the URL of its page with `resolve --url`."
            )
            return route(
                "player_embed",
                f"The page embeds a player from the source {name}, which getbrolls does not read "
                "from the player address.",
                alternatives=(how, SEARCH_HINT),
            )
    if embeds:
        return route(
            "player_embed",
            "The page embeds a player from another site, which getbrolls does not read from the page.",
            alternatives=(DEVTOOLS_HINT, SEARCH_HINT),
        )
    return route(
        "no_video",
        "The page has no video link and no player that getbrolls recognizes in the HTML.",
        alternatives=(DEVTOOLS_HINT, SEARCH_HINT),
    )
