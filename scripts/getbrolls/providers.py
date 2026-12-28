"""Discovery adapters: yt-dlp for YouTube and official stock APIs."""

# pylint: disable=cyclic-import
# Legacy: the cycle (getbrolls.providers <-> getbrolls.social) already existed before
# 2.6.0: `_youtube` imports `social` late (inside a function)
# precisely to break that cycle at run time.

import hashlib
import html
import os
import re
from urllib.parse import parse_qs, quote, unquote, urlsplit

from . import http, page_video, route_hint, stream_check
from .config import env_is_set
from .errors import RouteRefusal
from .http import ProviderError, encoded_url, get_json, public_url
from .models import candidate
from .runtime import record_warning
from .sdk import guard
from .sdk.contracts import CORE, ProviderCapabilities

KEYS = {
    "pexels": "PEXELS_API_KEY",
    "pixabay": "PIXABAY_API_KEY",
}


def _key(provider):
    key = os.environ.get(KEYS[provider])
    if not key:
        raise ProviderError(
            f"Put {KEYS[provider]} in the `.env` file (`$GB_HOME/.env`, default `~/.getbrolls/.env`) or in the "
            f"environment to use {provider}"
        )
    return key


def _base(provider, ident, title, url):
    return candidate(provider, str(ident), title, public_url(url))


def _poster(item, url):
    item["preview"]["poster_url"] = public_url(url)


def _media(item, url, width=None, height=None, duration=None):
    item["media"].update({"width": width, "height": height, "duration_s": duration})
    item["media_url"] = public_url(url)
    if item["media_url"]:
        item["acquisition"].update(
            {
                "status": "available",
                "method": "https",
                "evidence": [item["source_url"]] if item["source_url"] else [],
            }
        )
    return item


def _license(item, name, url, creator=None):
    item["rights"].update(
        {
            "license_name": name,
            "license_url": url,
            "status": "unknown",
            "evidence": [url] if url else [],
            "attribution": creator,
        }
    )


def _text(raw):
    text = str(raw or "")
    # After the last ">" no tag closes: a "<" there would search the rest of the text for nothing.
    end = text.rfind(">") + 1
    return html.unescape(re.sub("<[^>]+>", "", text[:end]) + text[end:]).strip()


MEDIA_CHOICES = ("image", "video", "any")
# Sources that publish photos and videos in the same archive; in the others `--media` changes nothing.
MEDIA_AWARE = ("nasa", "commons")

# `youtube-nocookie.com` is YouTube's embed host (the `embed_url` that getbrolls itself writes).
YOUTUBE_HOSTS = (
    "youtube.com",
    "www.youtube.com",
    "m.youtube.com",
    "youtu.be",
    "youtube-nocookie.com",
    "www.youtube-nocookie.com",
)
BUILTIN_CAPABILITIES = {
    "youtube": ProviderCapabilities(
        search=True,
        resolve_url=True,
        transport="yt-dlp",
        url_hosts=YOUTUBE_HOSTS,
    ),
    "instagram": ProviderCapabilities(
        resolve_url=True,
        transport="browser-cdn-pairs / yt-dlp",
        url_hosts=("instagram.com", "www.instagram.com"),
    ),
    "tiktok": ProviderCapabilities(
        resolve_url=True,
        transport="yt-dlp",
        url_hosts=("tiktok.com", "www.tiktok.com", "m.tiktok.com"),
    ),
    "pexels": ProviderCapabilities(search=True, match_kind="illustrative", env_key=KEYS["pexels"], transport="pexels"),
    "pixabay": ProviderCapabilities(
        search=True, match_kind="illustrative", env_key=KEYS["pixabay"], transport="pixabay"
    ),
    "commons": ProviderCapabilities(
        search=True,
        resolve_url=True,
        media_kinds=("video", "image"),
        transport="commons",
        url_hosts=("commons.wikimedia.org", "commons.m.wikimedia.org"),
    ),
    "nasa": ProviderCapabilities(
        search=True,
        resolve_url=True,
        media_kinds=("video", "image"),
        transport="nasa",
        url_hosts=("images.nasa.gov", "www.images.nasa.gov"),
    ),
    "local": ProviderCapabilities(seek="local", transport="local"),
    # Without `url_hosts`: they serve a host that no other source (or plugin) claims.
    # `open_web` route: `direct_stream` = video link (.m3u8/.mp4); `embedded_player` = page with an embedded player.
    "direct_stream": ProviderCapabilities(resolve_url=True, transport="yt-dlp"),
    "embedded_player": ProviderCapabilities(resolve_url=True, transport="page-reader / yt-dlp"),
}
BUILTIN_SEARCH = {
    "youtube": "_youtube",
    "pexels": "_pexels",
    "pixabay": "_pixabay",
    "commons": "_commons",
    "nasa": "_nasa",
}


class _Builtin:
    """Built-in source in the registry. The search function is resolved by name at the time
    of the call: `patch.object(providers, "_youtube")` still works in the tests."""

    def __init__(self, name):
        self.name = name
        self.capabilities = BUILTIN_CAPABILITIES[name]

    def search(self, query, limit, media):
        """Search with the built-in function of this name, aware of media when the source supports it."""
        fn = globals()[BUILTIN_SEARCH[self.name]]
        return fn(query, limit, media) if self.name in MEDIA_AWARE else fn(query, limit)

    def resolve(self, url):
        """Resolve the URL in the matching built-in source."""
        return _resolve_builtin(url)

    def refresh(self, item):
        """Renew the temporary media URL of the item in the built-in source."""
        return _refresh_builtin(item)


def register_builtins(registry):
    """Register each built-in source in the registry, with the core as the owner."""
    for name in BUILTIN_CAPABILITIES:
        registry.add_provider(_Builtin(name), owner=CORE)


def _registry():
    """The loaded SDK registry (built-in sources plus the ones from enabled plugins)."""
    from .sdk.registry import get_registry

    return get_registry()


def capabilities():
    """Capabilities of each loaded source: search, resolution, transport and configuration."""
    reg = _registry()
    result = {}
    for name in reg.provider_names():
        caps = reg.provider(name).capabilities  # type: ignore[union-attr] - name came from provider_names()
        row = {
            "search": caps.search,
            "resolve_url": caps.resolve_url,
            "account_library": False,
            "embed": False,
            "seek": caps.seek,
            "download": caps.download,
            "transport": caps.transport,
            "configured": not caps.env_key or env_is_set(caps.env_key, reg.owner("provider", name)),
            "env_key": caps.env_key,
        }
        owner = reg.owner("provider", name)
        if owner != CORE:
            row["plugin"] = owner
            row["route"] = caps.route
        result[name] = row
    return result


def _source_unavailable_error(name):
    """Source that is not registered: if it is from an installed plugin (just not loaded now), the
    message names the plugin and the status; otherwise, it lists the sources that have a search."""
    from .sdk import loader

    row = loader.declared_by(name)
    if row is None:
        names = ", ".join(source for source, caps in capabilities().items() if caps["search"])
        return ProviderError(f"Source {name} does not exist. The sources with a search are: {names}.")
    hint = loader.status_hint(row, "Run plugins --action list / doctor.")
    return ProviderError(f"Source {name} belongs to the plugin {row['id']}, {loader.status_phrase(row)}. {hint}")


def search(provider, query, limit=8, media="any"):
    """Search for candidates in the requested source, checking the limit and the query before dispatching."""
    if not isinstance(limit, int) or not 1 <= limit <= 50:  # noqa: PLR2004 - matches the "from 1 to 50" message below
        raise ProviderError("The limit must be from 1 to 50")
    max_query_len = 500
    bad_query = not isinstance(query, str) or not query.strip() or len(query) > max_query_len
    if bad_query:
        raise ProviderError("The query must have from 1 to 500 characters")
    if media not in MEDIA_CHOICES:
        raise ProviderError("--media accepts image, video or any")
    source = _registry().provider(provider)
    if source is None:
        raise _source_unavailable_error(provider)
    if not source.capabilities.search:
        raise ProviderError("This source has no search; give a URL or a local file")
    # YouTube and the stock libraries only return video: asking for an image there is not the person's error,
    # it is the wrong source, and the beat is what chooses the source, not this function.
    owner = _registry().owner("provider", provider)
    if owner == CORE:
        items = source.search(query.strip(), limit, media)
    else:
        materialized = guard.rows(owner, provider, source.search, query.strip(), limit, media, limit=limit)
        route = source.capabilities.route
        items = [
            guard.plugin_candidate(
                row,
                provider,
                owner,
                download=source.capabilities.download,
                route=route,
                route_stage=_registry().route_stage(route) if route else None,
            )
            for row in materialized
        ]
    for item in items:
        item["query"] = query.strip()
        item["match"]["kind"] = source.capabilities.match_kind
    return items[:limit]


def _pick_largest(variants, cap=1920):
    """Largest variant whose longer side does not go over `cap`; without one, the largest of all."""
    fitting = [v for v in variants if max(v.get("width") or 0, v.get("height") or 0) <= cap]
    return max(
        fitting or variants,
        key=lambda v: (v.get("width") or 0) * (v.get("height") or 0),
        default={},
    )


def _pexels(query, limit):
    data = get_json(
        "https://api.pexels.com/v1/videos/search",
        {"query": query, "per_page": limit},
        {"Authorization": _key("pexels")},
    )
    return _pexels_rows(data)


def _pexels_rows(data):
    out = []
    for row in data.get("videos", []):
        item = _base("pexels", row["id"], f"Pexels · {row['id']}", row.get("url"))
        user = row.get("user") or {}
        item["creator"] = {"name": user.get("name"), "url": public_url(user.get("url"))}
        _license(item, "Pexels License", "https://www.pexels.com/license/", user.get("name"))
        _poster(item, row.get("image"))
        files = [
            v for v in row.get("video_files", []) if v.get("file_type") == "video/mp4" and public_url(v.get("link"))
        ]
        file = _pick_largest(files)
        out.append(
            _media(
                item,
                file.get("link"),
                file.get("width"),
                file.get("height"),
                row.get("duration"),
            )
        )
    return out


def _pixabay(query, limit):
    data = get_json(
        "https://pixabay.com/api/videos/",
        {"key": _key("pixabay"), "q": query, "per_page": max(3, limit)},
        cache_ttl=86400,
    )
    return _pixabay_rows(data)


def _pixabay_rows(data):
    out = []
    for row in data.get("hits", []):
        item = _base(
            "pixabay",
            row["id"],
            row.get("tags") or f"Pixabay · {row['id']}",
            row.get("pageURL"),
        )
        item["creator"]["name"] = row.get("user")
        _license(
            item,
            "Pixabay Content License",
            "https://pixabay.com/service/license-summary/",
            row.get("user"),
        )
        variants = [v for v in row.get("videos", {}).values() if public_url(v.get("url"))]
        v = _pick_largest(variants)
        _poster(item, v.get("thumbnail"))
        out.append(_media(item, v.get("url"), v.get("width"), v.get("height"), row.get("duration")))
    return out


def _youtube(query, limit):
    from . import social

    out = []
    for row in social.search(query, limit):
        ident = row.get("id")
        if not isinstance(ident, str) or not re.fullmatch(r"[A-Za-z0-9_-]{11}", ident):
            continue
        item = _resolve_builtin("https://www.youtube.com/watch?v=" + ident)
        item["title"] = row.get("title") or item["title"]
        item["creator"]["name"] = row.get("channel") or row.get("uploader")
        item["media"]["duration_s"] = row.get("duration")
        thumbs = row.get("thumbnails") or []
        _poster(item, thumbs[-1].get("url") if thumbs else None)
        out.append(item)
    return out


def _commons_api(params, cache_ttl=0):
    """Answer of the Commons API. It refuses with HTTP 200 and an `error`: that is not an empty search."""
    data = get_json(
        "https://commons.wikimedia.org/w/api.php", {"action": "query", "format": "json", **params}, cache_ttl=cache_ttl
    )
    refused = data.get("error")
    if refused:
        refused = refused if isinstance(refused, dict) else {"info": refused}
        detail = _text(refused.get("info")) or _text(refused.get("code")) or "no reason given"
        raise ProviderError(f"Wikimedia Commons refused the request: {detail.rstrip('.')}. Try again in a few minutes.")
    return data


def _commons_kind(info):
    """`image`, `video` or `None` (sound, document) for a Commons file. Its MIME for an Ogg video is `application/ogg`,
    the same as for Ogg sound: only `mediatype` tells the two apart."""
    mime = str(info.get("mime") or "")
    if mime.startswith("image/"):
        return "image"
    return "video" if mime.startswith("video/") or info.get("mediatype") == "VIDEO" else None


def _commons(query, limit, media="any"):
    kinds = {"image": "bitmap", "video": "video"}.get(media)
    data = _commons_api(
        {
            "generator": "search",
            "gsrsearch": query + (f" filetype:{kinds}" if kinds else " filetype:video|bitmap"),
            "gsrnamespace": 6,
            "gsrlimit": limit,
            "prop": "imageinfo",
            "iiprop": "url|size|mime|mediatype|extmetadata",
            "iiurlwidth": 640,
        },
    )
    wanted = (media,) if media in ("image", "video") else ("image", "video")
    out = []
    for row in data.get("query", {}).get("pages", {}).values():
        info = (row.get("imageinfo") or [{}])[0]
        if _commons_kind(info) not in wanted:
            continue
        out.append(_commons_item(row, info))
    return out


def _commons_title(page):
    """The title for people of a Commons page: the name of its file, without `File:` and without the extension."""
    name = page.removeprefix("File:")
    stem, _dot, extension = name.rpartition(".")
    if name == page or not stem or not extension.isalnum():
        return name or page
    return stem.strip()


def shown_title(item):
    """The title of `item` for people. Up to version 2.6.6, a Commons file was recorded with the name of its page,
    and the approval signs that title: it stays in the project, and only what is shown changes."""
    title = item.get("title")
    return _commons_title(title) if item.get("provider") == "commons" and isinstance(title, str) else title


def _commons_item(row, info):
    """A Commons file becomes a candidate: the same reading in the search and on its own page."""
    item = _base("commons", row["pageid"], _commons_title(row["title"]), info.get("descriptionurl"))
    metadata = info.get("extmetadata", {})

    def field(key, metadata=metadata):
        return _text(metadata.get(key, {}).get("value")) or None

    item["creator"]["name"] = field("Artist")
    _license(
        item,
        field("LicenseShortName"),
        public_url(field("LicenseUrl")),
        field("Attribution") or field("Artist"),
    )
    kind = _commons_kind(info)
    duration = None
    if kind == "image":
        item["media"]["kind"] = "image"
        item["asset_type"] = "image"
    elif kind == "video":
        item["media"]["kind"] = "video"
        # `iiprop=size` already brings the duration of the video: with it, `inspect` does not have
        # to download the whole file just to find out how long it is.
        raw = info.get("duration")
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
            duration = float(raw)
    _poster(item, info.get("thumburl"))
    return _media(item, info.get("url"), info.get("width"), info.get("height"), duration)


def _commons_file(title):
    """`commons.wikimedia.org/wiki/File:…` becomes a candidate through the same public API as the search.

    Refusing the page while `search --provider commons` exists left whoever already has the link
    of the file with no route at all, and Commons is where the literal historical photo lives.
    """
    data = _commons_api(
        {
            "titles": title,
            "prop": "imageinfo",
            "iiprop": "url|size|mime|mediatype|extmetadata",
            "iiurlwidth": 640,
        },
        cache_ttl=86400,
    )
    pages = list((data.get("query") or {}).get("pages", {}).values())
    row = pages[0] if pages else {}
    info = (row.get("imageinfo") or [{}])[0]
    if row.get("missing") is not None or not info.get("url") or not row.get("pageid"):
        raise ProviderError(f"Commons does not have the file {title!r}; check the address of the page.")
    if _commons_kind(info) is None:
        raise ProviderError(f"The file {title!r} is not a video or an image; Commons also keeps sound and documents.")
    return _commons_item(row, info)


# What the archive writes in a field that names nobody.
_NOBODY = frozenset(("n/a", "na", "none", "unknown", "-"))


def _nasa_name(raw):
    text = _text(raw)
    return "" if text.casefold() in _NOBODY else text


def _nasa_creator(meta):
    """Who the archive credits for the item, with the NASA center that publishes it: `Author (CENTER)`.

    The center alone is not the author: the archive also keeps material of other people (`photographer`,
    `secondary_creator`), which has its own conditions of use."""
    creator, photographer, center = (
        _nasa_name(meta.get(key)) for key in ("secondary_creator", "photographer", "center")
    )
    if names_part(photographer, creator):
        author = photographer
    else:
        author = creator if names_part(creator, photographer) else f"{creator}, {photographer}"
    return (author if names_part(author, center) else f"{author} ({center})" if author else center) or None


def names_part(whole, part):
    """`whole` has `part` as whole words: `NASA/JPL-Caltech` names `JPL`. An empty part is in every name."""
    return not part or re.search(rf"(?<!\w){re.escape(part)}(?!\w)", whole, re.IGNORECASE) is not None


def _nasa(query, limit, media="any"):
    media_type = {"image": "image", "video": "video"}.get(media, "image,video")
    data = get_json(
        "https://images-api.nasa.gov/search",
        {"q": query, "media_type": media_type, "page_size": limit},
    )
    accepted = {"image": ("image",), "video": ("video",)}.get(media, ("image", "video"))
    out = []
    for row in data.get("collection", {}).get("items", []):
        if len(out) >= limit:
            # Avoid an unbounded N+1 of /asset lookups: once we have `limit` valid items,
            # further rows (even if present in the page) don't need a network round-trip.
            break
        meta = (row.get("data") or [{}])[0]
        ident = meta.get("nasa_id")
        kind = meta.get("media_type")
        if not ident or kind not in accepted:
            continue
        item = _base(
            "nasa",
            ident,
            meta.get("title") or ident,
            "https://images.nasa.gov/details/" + quote(ident, safe=""),
        )
        item["creator"]["name"] = _nasa_creator(meta)
        # Without this the search report showed `media.kind: None` for every NASA item.
        item["media"]["kind"] = kind
        if kind == "image":
            item["asset_type"] = "image"
        _license(
            item,
            "Check the NASA conditions and the creator of the item",
            "https://www.nasa.gov/nasa-brand-center/images-and-media/",
            item["creator"]["name"],
        )
        _poster(
            item,
            encoded_url(
                next(
                    (v.get("href") for v in row.get("links", []) if v.get("rel") == "preview"),
                    None,
                )
            ),
        )
        suffixes = (".mp4",) if kind == "video" else NASA_IMAGE_SUFFIXES
        urls = _nasa_asset_urls(ident, suffixes)
        out.append(_media(item, urls[0] if urls else None))
    return out


# Image files that the NASA archive publishes for the same item.
NASA_IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".tif", ".tiff")
# Versions of a photo in the archive, from the largest to the smallest.
NASA_IMAGE_RENDITIONS = ("~orig", "~large", "~medium", "~small", "~thumb")
# Versions of a video in the order of use.
NASA_VIDEO_RENDITIONS = ("~large", "~medium", "~orig", "~small", "~mobile", "~preview")


def _nasa_image_rank(url):
    """Photo: JPG/PNG before any TIFF; within each format, from the original to the smallest."""
    path = urlsplit(url).path.lower()
    rank = next((i for i, tag in enumerate(NASA_IMAGE_RENDITIONS) if tag in path), len(NASA_IMAGE_RENDITIONS))
    return (path.endswith((".tif", ".tiff")), rank, len(url))


def _nasa_video_rank(url):
    path = urlsplit(url).path.lower()
    return next((i for i, tag in enumerate(NASA_VIDEO_RENDITIONS) if tag in path), len(NASA_VIDEO_RENDITIONS)), len(url)


def _nasa_asset_urls(ident, suffixes):
    """Public files of this item in the order of use.

    A photo comes out in the original version (`~medium` is 1280 px and was delivered even with `~orig` published).
    A video comes out in `~large`, the 1080p copy (`~medium` is 720p); `~orig`, often much heavier, comes after them.
    """
    data = get_json("https://images-api.nasa.gov/asset/" + quote(ident, safe=""), cache_ttl=86400)
    urls = [
        encoded_url(v["href"])
        for v in data.get("collection", {}).get("items", [])
        if public_url(v.get("href")) and urlsplit(v["href"]).path.lower().endswith(suffixes)
    ]
    if suffixes == NASA_IMAGE_SUFFIXES:
        urls.sort(key=_nasa_image_rank)
    else:
        urls.sort(key=_nasa_video_rank)
    return urls


def _nasa_details(ident):
    """`images.nasa.gov/details/<id>` becomes a candidate through the same public API as the search.

    Refusing this page while `search --provider nasa` exists left the still photo beat
    with no route at all: the person has the link of the item and cannot use it.
    """
    data = get_json("https://images-api.nasa.gov/search", {"nasa_id": ident}, cache_ttl=86400)
    rows = data.get("collection", {}).get("items", [])
    meta = (rows[0].get("data") or [{}])[0] if rows else {}
    if not meta.get("nasa_id"):
        raise ProviderError(f"The NASA archive has no item with the id {ident!r}; check the address of the page.")
    nasa_id = str(meta["nasa_id"])
    kind = meta.get("media_type")
    if kind not in ("image", "video"):
        # The archive also publishes audio: making it a photo candidate would give a "file" that
        # does not open as an image. Only photos and videos come out of this page.
        what = "is audio" if kind == "audio" else f"is of the type {kind!r}" if kind else "does not say its media type"
        raise ProviderError(
            f"The item {nasa_id!r} in the NASA archive {what}; this source delivers only photos and videos for B-roll."
        )
    video = kind == "video"
    item = _base(
        "nasa",
        nasa_id,
        meta.get("title") or nasa_id,
        "https://images.nasa.gov/details/" + quote(nasa_id, safe=""),
    )
    item["creator"]["name"] = _nasa_creator(meta)
    _license(
        item,
        "Check the NASA conditions and the creator of the item",
        "https://www.nasa.gov/nasa-brand-center/images-and-media/",
        item["creator"]["name"],
    )
    _poster(
        item,
        encoded_url(next((v.get("href") for v in (rows[0].get("links") or []) if v.get("rel") == "preview"), None)),
    )
    item["media"]["kind"] = "video" if video else "image"
    if not video:
        item["asset_type"] = "image"
    urls = _nasa_asset_urls(nasa_id, (".mp4",) if video else NASA_IMAGE_SUFFIXES)
    _media(item, urls[0] if urls else None)
    item["state"] = "candidate"
    return item


# C901 below: existing size; one branch per recognized source host/URL shape
def _resolve_builtin(url, read_pages=True, referer=None):  # noqa: C901
    if not public_url(url):
        raise ProviderError("Give a public HTTPS URL without credentials")
    p = urlsplit(url)
    host = p.hostname.lower()
    path = p.path.strip("/")
    if host in YOUTUBE_HOSTS:
        ident = (
            path
            if host == "youtu.be"
            else (parse_qs(p.query).get("v") or [None])[0]
            if path == "watch"
            else path.split("/")[1]
            # "shorts/<id>" or "embed/<id>": exactly 2 parts
            if path.startswith(("shorts/", "embed/")) and len(path.split("/")) == 2  # noqa: PLR2004
            else None
        )
        if not ident or not re.fullmatch(r"[A-Za-z0-9_-]{11}", ident):
            raise ProviderError("The YouTube video URL is not valid")
        item = _base(
            "youtube",
            ident,
            "YouTube · " + ident,
            "https://www.youtube.com/watch?v=" + ident,
        )
        item["preview"].update(
            {
                "embed_url": "https://www.youtube-nocookie.com/embed/" + ident,
                "seek_mode": "native",
            }
        )
    elif host in ("instagram.com", "www.instagram.com"):
        match = re.fullmatch(r"(?:[A-Za-z0-9_.]+/)?(?:p|reel|reels|tv)/([A-Za-z0-9_-]+)", path)
        if not match:
            raise ProviderError("Give the full URL of the Instagram post/reel")
        item = _base(
            "instagram",
            match[1],
            "Instagram · " + match[1],
            "https://www.instagram.com/" + path + "/",
        )
    elif host in ("images.nasa.gov", "www.images.nasa.gov"):
        match = re.fullmatch(r"details/(.+)", path)
        if not match:
            raise ProviderError("Give the full URL of the item: images.nasa.gov/details/<id>")
        return _nasa_details(unquote(match[1]))
    elif host in ("commons.wikimedia.org", "commons.m.wikimedia.org"):
        match = re.fullmatch(r"wiki/(File:.+)", unquote(path))
        if not match:
            raise ProviderError("Give the full URL of the file: commons.wikimedia.org/wiki/File:<name>")
        return _commons_file(match[1].replace("_", " "))
    elif host in ("tiktok.com", "www.tiktok.com", "m.tiktok.com"):
        match = re.fullmatch(r"@([A-Za-z0-9_.-]+)/video/(\d+)", path)
        if not match:
            raise ProviderError("Give the full TikTok URL @user/video/ID; short links are not expanded")
        item = _base("tiktok", match[2], "TikTok · " + match[2], "https://www.tiktok.com/" + path)
    else:
        return _resolve_open_web(url, read_pages, referer)
    item["state"] = "candidate"
    item["acquisition"].update({"status": "available", "method": "yt-dlp"})
    return item


# Path that ends in a video file that yt-dlp reads directly (HLS or MP4).
DIRECT_SUFFIXES = (".m3u8", ".mp4")


# Default title of a direct link, `<label> · <host>`: (what is written now, what 2.6.x wrote). `ledger.add` reads both.
DIRECT_LABELS = {
    "direct_stream": ("Direct video", "Vídeo direto"),
    "embedded_player": ("embedded player", "player embutido"),
}


def _direct_item(url, provider="direct_stream", ident=None, referer=None):
    """A video link on a public host becomes a yt-dlp candidate; `referer` is the page it came from."""
    try:
        http.public_destination(url)
    except ProviderError as error:
        if str(error) == http.PRIVATE_DESTINATION:
            raise ProviderError(
                "The link points to a private or local network address; use a public link to the video."
            ) from None
        raise
    host = (urlsplit(url).hostname or "").lower()
    ident = ident or hashlib.sha256(url.encode()).hexdigest()[:16]
    label = DIRECT_LABELS[provider][0]
    item = _base(provider, ident, f"{label} · {urlsplit(referer).hostname if referer else host}", url)
    item["media"]["kind"] = "video"
    item["state"] = "candidate"
    item["acquisition"].update({"status": "available", "method": "yt-dlp"})
    if referer:
        item["acquisition"]["referer"] = referer
        item["creator"]["url"] = referer
    return item


def _source_for_host(host):
    """Name of the source that serves `host` by the `url_hosts` of the registry (built-in or plugin), or `None`."""
    source = _registry().provider_for_host(host)
    return source.name if source else None


def _resolve_open_web(url, read_pages=True, referer=None):
    """Host that no source claims: a direct video link, or a page with an embedded player.

    With `read_pages=False` (the queue, which only accepts known sources) the page is never opened. A
    page that has no route raises `RouteRefusal` with the `suggested_route` for what it shows. The HLS
    found on the page is checked right here (`stream_check.vet`): CDM DRM stops `resolve`, with a route.
    """
    if urlsplit(url).path.lower().endswith(DIRECT_SUFFIXES):
        return _direct_item(url, referer=referer)
    if referer is not None:
        raise ProviderError("`--referer` only applies to a direct video link (.m3u8 or .mp4).")
    if not read_pages:
        raise RouteRefusal(
            f"{page_video.UNSUPPORTED}: the page has no player that getbrolls can read. " + page_video.DIRECT_LINK_HINT,
            suggested_route=route_hint.unknown_host(),
        )
    found = page_video.find(url, source_for_host=_source_for_host)
    stream_check.vet(found.media_url)
    if found.decoy:
        record_warning("EMBEDDED_PLAYER_DECOY_POSSIBLE", page_video.DECOY_NOTICE)
    if found.guessed:
        record_warning("EMBEDDED_PLAYER_GUESSED", page_video.GUESSED_NOTICE)
    return _direct_item(found.media_url, provider="embedded_player", ident=found.video_id, referer=found.referer)


def _page_referer(referer):
    """The `--referer` of `resolve`: a public HTTPS page, kept without query or fragment."""
    if referer is None:
        return None
    if not public_url(referer):
        raise ProviderError("`--referer` must be the public HTTPS page of the video, without credentials.")
    return route_hint.referer_for(referer)


def resolve(url, read_pages=True, referer=None):
    """Resolve the URL in the source whose host matches, built-in or from a plugin.

    Host that nobody claims: a direct video link, or the page read in search of an
    embedded player; `read_pages=False` refuses the page without opening it. `referer` (the `--referer`) only
    applies to the direct link, and goes to `acquisition.referer`.
    """
    referer = _page_referer(referer)
    if public_url(url):
        host = (urlsplit(url).hostname or "").lower()
        reg = _registry()
        source = reg.provider_for_host(host)
        owner = reg.owner("provider", source.name) if source else None
        if source is not None and owner != CORE:
            if referer is not None:
                raise ProviderError("`--referer` only applies to a direct video link (.m3u8 or .mp4).")
            item = guard.call(owner, source.name, source.resolve, url)
            if item is None:
                raise ProviderError(f"Plugin {owner}: the URL of {host} was not recognized by {source.name}.")
            route = source.capabilities.route
            return guard.plugin_candidate(
                item,
                source.name,
                owner,
                download=source.capabilities.download,
                route=route,
                route_stage=reg.route_stage(route) if route else None,
            )
    item = _resolve_builtin(url, read_pages, referer)
    if referer is not None and item["provider"] != "direct_stream":
        raise ProviderError("`--referer` only applies to a direct video link (.m3u8 or .mp4).")
    return item


def _nasa_refresh(current, ident):
    """Current file of the NASA item, with the other versions as plan B."""
    image = (current.get("media") or {}).get("kind") == "image"
    urls = _nasa_asset_urls(ident, NASA_IMAGE_SUFFIXES if image else (".mp4",))
    if not urls:
        raise ProviderError("The file is no longer available at the source")
    current["media_url"] = urls[0]
    # Over the download limit, the collection falls back to the next version.
    current["media_url_fallbacks"] = urls[1:]
    return current


def _refresh_builtin(item):
    """Refresh public stock file URLs without changing selection or approval."""
    import copy

    name = item["provider"]
    ident = str(item["source_id"])
    current = copy.deepcopy(item)
    if name == "pexels":
        if not ident.isdigit():
            raise ProviderError("The Pexels id is not valid")
        row = get_json(
            "https://api.pexels.com/v1/videos/videos/" + ident,
            headers={"Authorization": _key(name)},
        )
        rows = _pexels_rows({"videos": [row]})
    elif name == "pixabay":
        if not ident.isdigit():
            raise ProviderError("The Pixabay id is not valid")
        data = get_json(
            "https://pixabay.com/api/videos/",
            {"key": _key(name), "id": ident},
            cache_ttl=86400,
        )
        rows = _pixabay_rows(data)
    elif name == "nasa":
        return _nasa_refresh(current, ident)
    elif name == "commons":
        data = _commons_api({"pageids": ident, "prop": "imageinfo", "iiprop": "url|mime|mediatype"})
        pages = data.get("query", {}).get("pages", {})
        info = (pages.get(ident, {}).get("imageinfo") or [{}])[0]
        # The search returns photos and videos; the renewed file has to be of the same type
        # that the person saw and approved. With only videos, no photo could be collected.
        wanted = "image" if (item.get("media") or {}).get("kind") == "image" else "video"
        media_url = public_url(info.get("url")) if _commons_kind(info) == wanted else None
        if not media_url:
            raise ProviderError("The file is no longer available at the source")
        current["media_url"] = media_url
        return current
    else:
        return current
    match = next((v for v in rows if v["source_id"] == ident), None)
    if not match or not match.get("media_url"):
        raise ProviderError("The file is no longer available at the source")
    current["media_url"] = match["media_url"]
    return current


def refresh(item):
    """Refresh public stock file URLs without changing selection or approval."""
    import copy

    reg = _registry()
    owner = reg.owner("provider", item.get("provider"))
    if owner is None or owner == CORE:
        return _refresh_builtin(item)
    source = reg.provider(item["provider"])
    if source is None:
        return _refresh_builtin(item)
    fresh = guard.call(owner, item["provider"], source.refresh, copy.deepcopy(item))
    return guard.refreshed(copy.deepcopy(item), fresh, owner)
