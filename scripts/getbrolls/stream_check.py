"""Check an open video link (`open_web` route: `direct_stream` and `embedded_player`) before yt-dlp receives it.

`resolve` checks only the first host. After that, yt-dlp fetches on its
own every address of the playlist: variants, segments, keys (`EXT-X-KEY`) and the init
(`EXT-X-MAP`), following redirects. A hostile playlist on a public host would make the
machine send GETs to the local network. Here the playlist (and one level of variants) is read by
`web_text.get_text`, with the IP checked and each redirect validated again, and every address that it names
must be public HTTPS on 443. The `.mp4` is peeked at (`web_text.peek`): only what starts as a real
MP4 goes on, because HTML, XML or HLS behind an `.mp4` name would also be read by yt-dlp.

The playlist is read the way yt-dlp's native downloader reads it (the reference reader; FFmpeg reads nothing
remote): by its bytes, in UTF-8, without the charset that the response declares, with a line break only at
`\r\n`/`\r`/`\n` (the other breaks of its `splitlines()` and a byte that is not UTF-8 refuse the playlist) and with
the attributes found by `[A-Z0-9-]+=` (`yt_dlp.utils.parse_m3u8_attributes`). One that it would read differently
(a control character, a Unicode separator, a repeated `URI`, an unclosed quote, a backslash inside quotes, an
attribute name outside `[A-Z0-9-]`, such as `X_URI`, `#EXT-X-KEY`/`#EXT-X-MAP` without the `:` that it does not
require, or an address that only it would find) is refused. Only CDM DRM in the playlist (Widevine, FairPlay,
PlayReady) stops the route, with `suggested_route`; AES-128 goes on.

yt-dlp fetches again what was checked: the second fetch goes through the checked egress proxy
(`egress_proxy`), which applies the same destination rule to each connection (docs/SECURITY.md).
"""

import logging
import re
from urllib.parse import urljoin, urlsplit

from . import http, logs, route_hint, web_text
from .errors import ProviderError, RouteRefusal
from .page_video import DRM_REFUSAL

_log = logs.get("stream_check")

PLAYLIST_MAX_BYTES = 2 * 1024 * 1024
# A real master has few variants and renditions; above this, the read is not done.
VARIANT_LIMIT = 16
# Different hosts named in the whole set (each one costs a DNS lookup).
HOST_LIMIT = 8
PEEK_BYTES = 512
# Boxes that open an MP4/MOV file (ISO BMFF): `ftyp` in almost all of them, the others in old files.
MP4_BOXES = (b"ftyp", b"moov", b"mdat", b"free", b"wide", b"skip", b"styp")
MP4_TYPES = ("video/", "application/mp4", "application/octet-stream", "binary/octet-stream")

# yt-dlp's native downloader (the reference reader) breaks the playlist with `str.splitlines()`. Here only
# `\r\n`, `\r` and `\n` break a line, and the other breaks of `splitlines()` (`\x0b`, `\x0c`, `\x1c`-`\x1e`,
# `\x85`, `\u2028`, `\u2029`) refuse the playlist (`_CONTROL`): the two readings never give different lines.
_LINE_BREAK = re.compile(r"\r\n|\r|\n")
# C0 controls (except tab and the breaks above), DEL, C1 controls, the Unicode line and paragraph separators and the
# U+FFFD that `web_text` puts in place of a byte that is not UTF-8: yt-dlp reads the bytes with
# `decode('utf-8', 'ignore')` and simply drops that byte (`#\xffEXT-X-KEY:…` becomes a key for it).
_CONTROL = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\u2028\u2029\ufffd]")
# An address is visible ASCII: a space, Unicode or a control character in it is refused instead of interpreted.
_URI_TEXT = re.compile(r"[\x21-\x7e]+")
# The `URI` attribute (not the `…-URI` of another one), counted in the raw text of the tag: two in one tag are refused.
_URI_NAME = re.compile(r"(?<![A-Za-z0-9-])URI\s*=", re.IGNORECASE | re.ASCII)
_PLAYLIST_TAGS = ("#EXT-X-MEDIA:", "#EXT-X-I-FRAME-STREAM-INF:")
_KEY_TAGS = ("#EXT-X-KEY:", "#EXT-X-SESSION-KEY:")
# The tags that yt-dlp's native downloader finds by the prefix (`line.startswith('#EXT-X-KEY')`) and reads from
# `line[11:]`: character 10 has to be the `:`.
_PREFIX_TAGS = ("#EXT-X-KEY", "#EXT-X-MAP")
_PREFIX_LENGTH = 10
# CDM DRM: Widevine, FairPlay and PlayReady (the `KEYFORMAT` of the key tag, or FairPlay's `skd://`). The
# common AES-128 key (`identity`, or no `KEYFORMAT`) and any other format go on to yt-dlp.
CDM_KEYFORMATS = frozenset(
    {
        "urn:uuid:edef8ba9-79d6-4ace-a3c8-27dcd51d21ed",
        "com.apple.streamingkeydelivery",
        "com.microsoft.playready",
        "urn:uuid:9a04f079-9840-4286-ab92-e65be0885f95",
    }
)

NEXT_STEP = "Use another link to the video, or ask for the original file and import it with `resolve --file`."
NOT_PUBLIC = (
    "The playlist of the video points to an address outside the public internet (a local or private network, "
    "http without the s, or a port other than 443), and getbrolls does not download that video. " + NEXT_STEP
)
MALFORMED = (
    "The playlist of the video has a control character, an address outside ASCII, a repeated `URI`, an "
    "unclosed quote, a backslash inside quotes, an attribute name outside A-Z, 0-9 and hyphen, or a key/init tag "
    "without the `:`, and getbrolls does not read it. " + NEXT_STEP
)


class _MalformedPlaylistError(ProviderError):
    """A playlist that yt-dlp and getbrolls would read in different ways (`MALFORMED`)."""


class _CdmDrmError(ProviderError):
    """A CDM DRM key in the playlist (`DRM_REFUSAL`)."""


def _refuse(host, reason, message):
    """The `stream_check` line of the refusal (only the host) and the error ready to raise."""
    logs.event(_log, logging.WARNING, "stream_check", host=host, result="refused", reason=reason)
    return ProviderError(message)


def _host(url):
    return (urlsplit(url).hostname or "-").lower()


def _port_443(url):
    """The port is the HTTPS one (`443` or none); an invalid port counts as no."""
    try:
        return urlsplit(url).port in (None, 443)
    except ValueError:
        return False


# The reference reader is yt-dlp's native downloader (`yt_dlp.utils.parse_m3u8_attributes`): it finds the
# attributes with `re.findall` of `[A-Z0-9-]+=value`, without requiring the name to start after a comma. A name
# such as `X_URI` becomes `URI` for it and would still be another name for a reader that splits at commas.
_NAME_ALPHABET = re.compile(r"[A-Za-z0-9-]+")
# Literal copy of the regex of `parse_m3u8_attributes` from yt-dlp 2026.08.19 (`yt_dlp/utils/_utils.py`), with the
# anchor `(?:,|$)` and the `[^",]+`. Do not edit it: when yt-dlp is upgraded, check the function again and update the
# version here (the differential test compares with its copy).
_NATIVE_ATTRIBUTE = re.compile(r'(?P<key>[A-Z0-9-]+)=(?P<val>"[^"]+"|[^",]+)(?:,|$)')
# `URI=` inside a quoted value: a reader that got a quote wrong would see an attribute there.
_QUOTED_URI_NAME = re.compile(r"URI\s*=", re.IGNORECASE | re.ASCII)


def _native_attributes(text):
    """The dictionary yt-dlp builds from the attribute list (`parse_m3u8_attributes`): the last repeated name wins."""
    info = {}
    for key, val in _NATIVE_ATTRIBUTE.findall(text):
        info[key] = val[1:-1] if val.startswith('"') else val
    return info


def _is_uri_name(name):
    return name == "URI" or name.endswith("-URI")


def _attributes(text):
    """`[(NAME, value)]` of the attribute list of a tag, read the way yt-dlp reads it (`NAME=value` split by `,`).

    A quoted value runs to the next quote; these raise `_MalformedPlaylistError`: quotes that do not close,
    text after the closing quote without a comma, `URI=` inside the quotes and a backslash inside quotes
    (another HLS reader would read it as an escaped quote or backslash; refusing is simpler than choosing one).
    """
    found, i, size = [], 0, len(text)
    while i < size:
        while i < size and text[i] in " \t,":
            i += 1
        equals = text.find("=", i)
        if i >= size or equals < 0:
            break
        name = text[i:equals].strip(" \t").upper()
        if not _NAME_ALPHABET.fullmatch(name):
            raise _MalformedPlaylistError(MALFORMED)
        i = equals + 1
        if i < size and text[i] == '"':
            close = text.find('"', i + 1)
            if close < 0 or "\\" in text[i + 1 : close] or _QUOTED_URI_NAME.search(text, i + 1, close):
                raise _MalformedPlaylistError(MALFORMED)
            # After the closing quote, only a comma or the end: yt-dlp does not read `URI="a"x` as `URI`.
            if close + 1 < size and text[close + 1] != ",":
                raise _MalformedPlaylistError(MALFORMED)
            found.append((name, text[i + 1 : close]))
            i = close + 1
        else:
            comma = text.find(",", i)
            comma = size if comma < 0 else comma
            found.append((name, text[i:comma].strip(" \t")))
            i = comma
    return found


def _is_cdm_key(attributes):
    """Key tag with CDM DRM: `KEYFORMAT` Widevine/FairPlay/PlayReady or `URI` `skd://` (FairPlay)."""
    for name, value in attributes:
        if name == "KEYFORMAT" and value.strip().lower() in CDM_KEYFORMATS:
            return True
        if name == "URI" and value.strip().lower().startswith("skd:"):
            return True
    return False


def _uri(text):
    """The address as yt-dlp's native downloader reads it; outside visible ASCII, raises `_MalformedPlaylistError`."""
    if not _URI_TEXT.fullmatch(text):
        raise _MalformedPlaylistError(MALFORMED)
    return text


def _tag_uris(line, upper):
    """The addresses of an `#EXT…` tag: the `URI` and `…-URI` attributes, with the CDM key refused.

    yt-dlp's native downloader finds `#EXT-X-KEY` and `#EXT-X-MAP` only by the start of the line, without
    requiring the `:`, and reads the attributes from `line[11:]`: `#EXT-X-KEYXURI=…` is a key for it. Those tags
    without the `:` in place are refused. In every `#EXT` line, each `URI=` of the raw text has to be a `URI`
    attribute found here; what is left over (in an `#EXTINF`, in a tag without `:`) is refused.
    """
    raw_uris = len(_URI_NAME.findall(line))
    if raw_uris > 1 or (upper.startswith(_PREFIX_TAGS) and upper[_PREFIX_LENGTH : _PREFIX_LENGTH + 1] != ":"):
        raise _MalformedPlaylistError(MALFORMED)
    if upper.startswith("#EXTINF:") or ":" not in line:
        if raw_uris:
            raise _MalformedPlaylistError(MALFORMED)
        return []
    attributes = _attributes(line.partition(":")[2])
    if raw_uris != sum(1 for name, _ in attributes if name == "URI"):
        raise _MalformedPlaylistError(MALFORMED)
    if upper.startswith(_KEY_TAGS) and _is_cdm_key(attributes):
        raise _CdmDrmError(DRM_REFUSAL)
    uris = [_uri(value) for name, value in attributes if _is_uri_name(name)]
    _require_native_agreement(line.partition(":")[2], attributes)
    return uris


def _require_native_agreement(text, attributes):
    """Refuse the tag where yt-dlp would find addresses other than the checked ones.

    The checked `URI`/`…-URI` attributes, compared as a dictionary (the last repeated name wins, as in
    yt-dlp), have to be exactly the ones of `parse_m3u8_attributes`, name and value; a repeated address name
    (`KEY-URI` twice) is also refused, because each reader could keep a different one.
    """
    pairs = [(name, value) for name, value in attributes if _is_uri_name(name)]
    checked = dict(pairs)
    native = {key: value for key, value in _native_attributes(text).items() if _is_uri_name(key)}
    if len(checked) != len(pairs) or checked != native:
        raise _MalformedPlaylistError(MALFORMED)


def _entries(text):
    """`(uri, is_playlist)` of each address named: bare lines and the `URI` attributes of the `#EXT` tags.

    Lines break at `\r\n`/`\r`/`\n`, the same ones as yt-dlp's `splitlines()` (its other breaks are refused).
    Raises `_MalformedPlaylistError` for a playlist with a control character, a Unicode separator, a byte that is
    not UTF-8, an address outside ASCII, a repeated `URI` or an unclosed quote, and `_CdmDrmError` for a
    CDM DRM key. `is_playlist` marks a variant and a rendition, which yt-dlp reads as another playlist.
    """
    if _CONTROL.search(text):
        raise _MalformedPlaylistError(MALFORMED)
    after_stream_inf = False
    for raw in _LINE_BREAK.split(text):
        line = raw.strip(" \t")
        if not line:
            continue
        if not line.startswith("#"):
            yield _uri(line), after_stream_inf
            after_stream_inf = False
            continue
        upper = line.upper()
        if upper.startswith("#EXT-X-STREAM-INF:"):
            after_stream_inf = True
            continue
        if not upper.startswith("#EXT"):
            continue
        nested = upper.startswith(_PLAYLIST_TAGS)
        for uri in _tag_uris(line, upper):
            yield uri, nested


def _joined(base, uri):
    """`uri` against `base`; one that cannot be built (`https://[::1/`) comes back empty, refused as not public."""
    try:
        return urljoin(base, uri)
    except ValueError:
        return ""


class _Check:
    """One check: keeps the hosts already resolved so as not to repeat DNS."""

    def __init__(self, origin_host):
        self.origin_host = origin_host
        self.hosts = set()

    def address(self, url):
        """Refuse an address that is not public HTTPS on 443 (also through DNS)."""
        if not http.public_url(url, allow_signed=True) or not _port_443(url):
            raise _refuse(self.origin_host, "uri_not_public", NOT_PUBLIC)
        host = _host(url)
        if host in self.hosts:
            return
        if len(self.hosts) >= HOST_LIMIT:
            raise _refuse(
                self.origin_host,
                "too_many_hosts",
                f"The playlist of the video names more than {HOST_LIMIT} different hosts, and getbrolls does not check "
                "that many. " + NEXT_STEP,
            )
        try:
            http.public_destination(url)
        except ProviderError:
            raise _refuse(self.origin_host, "uri_not_public", NOT_PUBLIC) from None
        self.hosts.add(host)

    def playlist(self, url, nested):
        """Read the playlist at `url`; return `(final_url, variants)` after checking each address."""
        try:
            # By its bytes, in UTF-8, like yt-dlp's native downloader: the declared charset (`utf-16`,
            # `cp037`…) would change the text that is checked.
            final, text = web_text.get_text(url, PLAYLIST_MAX_BYTES, encoding="utf-8")
        except ProviderError as error:
            raise _refuse(
                self.origin_host,
                "playlist_unreadable",
                f"Could not read the playlist of the video ({error}). {NEXT_STEP}",
            ) from None
        if not text.lstrip("﻿ \t\r\n").startswith("#EXTM3U"):
            raise _refuse(self.origin_host, "not_hls", f"The .m3u8 link does not deliver an HLS playlist. {NEXT_STEP}")
        self.address(final)
        variants = []
        try:
            for uri, is_playlist in _entries(text):
                target = _joined(final, uri)
                self.address(target)
                if is_playlist:
                    variants.append(target)
        except _CdmDrmError:
            logs.event(_log, logging.WARNING, "stream_check", host=self.origin_host, result="refused", reason="drm")
            raise RouteRefusal(DRM_REFUSAL, suggested_route=route_hint.drm()) from None
        except _MalformedPlaylistError:
            raise _refuse(self.origin_host, "malformed_playlist", MALFORMED) from None
        if variants and nested:
            raise _refuse(
                self.origin_host,
                "nested_master",
                f"A playlist variant is another playlist of variants, and getbrolls reads only one level. {NEXT_STEP}",
            )
        return final, list(dict.fromkeys(variants))


def _vet_hls(url):
    check = _Check(_host(url))
    final, variants = check.playlist(url, nested=False)
    if len(variants) > VARIANT_LIMIT:
        raise _refuse(
            check.origin_host,
            "too_many_variants",
            f"The playlist of the video has more than {VARIANT_LIMIT} variants, and getbrolls does not check "
            f"that many. {NEXT_STEP}",
        )
    for variant in variants:
        check.playlist(variant, nested=True)
    logs.event(_log, logging.INFO, "stream_check", host=check.origin_host, result="ok", kind="hls")
    return final


def _looks_like_mp4(content_type, head):
    """Video/binary type and the first ISO BMFF box (bytes 4 to 8: a size of 4 bytes, then the name)."""
    return content_type.startswith(MP4_TYPES) and head[4:8] in MP4_BOXES


def _vet_mp4(url):
    host = _host(url)
    try:
        final, content_type, head = web_text.peek(url, PEEK_BYTES)
    except ProviderError as error:
        raise _refuse(host, "mp4_unreadable", f"Could not open the video ({error}). {NEXT_STEP}") from None
    if not _looks_like_mp4(content_type, head):
        raise _refuse(host, "not_mp4", f"The .mp4 link does not deliver an MP4 file. {NEXT_STEP}")
    logs.event(_log, logging.INFO, "stream_check", host=host, result="ok", kind="mp4")
    return final


def vet(url):
    """The URL that yt-dlp may receive (the final one, after the checked redirects).

    `.m3u8`: the playlist and one level of variants are read, and every address named must be
    public HTTPS on 443. Another path (the `.mp4`): the start of the file must be MP4.
    Raises `ProviderError` with the next step when something does not pass.
    """
    if urlsplit(url).path.lower().endswith(".m3u8"):
        return _vet_hls(url)
    return _vet_mp4(url)
