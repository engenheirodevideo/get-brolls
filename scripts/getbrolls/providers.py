"""Discovery adapters: yt-dlp for YouTube and official stock APIs."""

# pylint: disable=cyclic-import
# Legado: o ciclo (getbrolls.providers <-> getbrolls.social) já existia antes
# da 2.6.0: `_youtube` importa `social` tardiamente (dentro de função)
# exatamente para quebrar esse ciclo em tempo de execução.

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
        raise ProviderError(f"Set {KEYS[provider]} to search on {provider}")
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
    return html.unescape(re.sub("<[^>]+>", "", str(raw or ""))).strip()


MEDIA_CHOICES = ("image", "video", "any")
# Fontes que publicam foto e vídeo no mesmo acervo; nas outras `--media` não muda nada.
MEDIA_AWARE = ("nasa", "commons")

# `youtube-nocookie.com` é o host de embed do YouTube (o `embed_url` que o próprio getbrolls grava).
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
        media_kinds=("video", "image"),
        transport="commons",
        url_hosts=("commons.wikimedia.org", "commons.m.wikimedia.org"),
    ),
    "nasa": ProviderCapabilities(
        search=True,
        media_kinds=("video", "image"),
        transport="nasa",
        url_hosts=("images.nasa.gov", "www.images.nasa.gov"),
    ),
    "local": ProviderCapabilities(seek="local", transport="local"),
    # Sem `url_hosts`: valem para o host que nenhuma outra fonte (nem plugin) reclama.
    # Rota `open_web`: `direct_stream` é o link de vídeo (.m3u8/.mp4); `embedded_player` é a página com player embutido.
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
    """Fonte embutida no registro. A função de busca é resolvida pelo nome na hora
    da chamada: `patch.object(providers, "_youtube")` continua valendo nos testes."""

    def __init__(self, name):
        self.name = name
        self.capabilities = BUILTIN_CAPABILITIES[name]

    def search(self, query, limit, media):
        """Busca na função embutida deste nome, ciente de mídia quando a fonte suportar."""
        fn = globals()[BUILTIN_SEARCH[self.name]]
        return fn(query, limit, media) if self.name in MEDIA_AWARE else fn(query, limit)

    def resolve(self, url):
        """Resolve a URL na fonte embutida correspondente."""
        return _resolve_builtin(url)

    def refresh(self, item):
        """Renova a URL de mídia temporária do item na fonte embutida."""
        return _refresh_builtin(item)


def register_builtins(registry):
    """Registra cada fonte embutida no registro, com o core como dono."""
    for name in BUILTIN_CAPABILITIES:
        registry.add_provider(_Builtin(name), owner=CORE)


def _registry():
    """Registro carregado do SDK (fontes embutidas mais as de plugins habilitados)."""
    from .sdk.registry import get_registry

    return get_registry()


def capabilities():
    """Capacidades de cada fonte carregada: busca, resolução, transporte e configuração."""
    reg = _registry()
    result = {}
    for name in reg.provider_names():
        caps = reg.provider(name).capabilities  # type: ignore[union-attr] - name veio de provider_names()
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
    """Fonte não registrada: se for de um plugin instalado (só não carregado agora),
    a mensagem nomeia o plugin e o status; senão, mantém o "fonte desconhecida" de hoje."""
    from .sdk import loader

    row = loader.declared_by(name)
    if row is None:
        return ProviderError("This source has no search; give a URL or a local file")
    hint = loader.status_hint(row, "Run plugins --action list / doctor.")
    return ProviderError(f"Source {name} belongs to the plugin {row['id']}, {loader.status_phrase(row)}. {hint}")


def search(provider, query, limit=8, media="any"):
    """Busca candidatos na fonte pedida, validando limite e query antes de despachar."""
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
    # YouTube e os bancos só devolvem vídeo: pedir imagem ali não é erro do usuário,
    # é fonte errada — e quem escolhe a fonte é o beat, não esta função.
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
    """Maior variante cujo lado maior não passe de `cap`; sem isso, a maior de todas."""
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


def _commons(query, limit, media="any"):
    kinds = {"image": "bitmap", "video": "video"}.get(media)
    data = get_json(
        "https://commons.wikimedia.org/w/api.php",
        {
            "action": "query",
            "format": "json",
            "generator": "search",
            "gsrsearch": query + (f" filetype:{kinds}" if kinds else " filetype:video|bitmap"),
            "gsrnamespace": 6,
            "gsrlimit": limit,
            "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata",
            "iiurlwidth": 640,
        },
    )
    wanted = {"image": ("image/",), "video": ("video/",)}.get(media, ("video/", "image/"))
    out = []
    for row in data.get("query", {}).get("pages", {}).values():
        info = (row.get("imageinfo") or [{}])[0]
        if not info.get("mime", "").startswith(wanted):
            continue
        out.append(_commons_item(row, info))
    return out


def _commons_item(row, info):
    """Um arquivo do Commons vira candidato: mesma leitura na busca e na página dele."""
    item = _base("commons", row["pageid"], row["title"], info.get("descriptionurl"))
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
    mime = str(info.get("mime") or "")
    duration = None
    if mime.startswith("image/"):
        item["media"]["kind"] = "image"
        item["asset_type"] = "image"
    elif mime.startswith("video/"):
        item["media"]["kind"] = "video"
        # `iiprop=size` já traz a duração do vídeo: com ela, `inspect` não precisa
        # baixar o arquivo inteiro só para descobrir quanto tempo ele tem.
        raw = info.get("duration")
        if isinstance(raw, (int, float)) and not isinstance(raw, bool) and raw > 0:
            duration = float(raw)
    _poster(item, info.get("thumburl"))
    return _media(item, info.get("url"), info.get("width"), info.get("height"), duration)


def _commons_file(title):
    """`commons.wikimedia.org/wiki/File:…` vira candidato pela mesma API pública da busca.

    Recusar a página enquanto `search --provider commons` existe deixava quem já tem o
    link do arquivo sem rota nenhuma — e o Commons é onde mora a foto histórica literal.
    """
    data = get_json(
        "https://commons.wikimedia.org/w/api.php",
        {
            "action": "query",
            "format": "json",
            "titles": title,
            "prop": "imageinfo",
            "iiprop": "url|size|mime|extmetadata",
            "iiurlwidth": 640,
        },
        cache_ttl=86400,
    )
    pages = list((data.get("query") or {}).get("pages", {}).values())
    row = pages[0] if pages else {}
    info = (row.get("imageinfo") or [{}])[0]
    if row.get("missing") is not None or not info.get("url") or not row.get("pageid"):
        raise ProviderError(f"Commons does not have the file {title!r}; check the address of the page.")
    mime = str(info.get("mime") or "")
    if not mime.startswith(("video/", "image/")):
        raise ProviderError(f"The file {title!r} is not a video or an image; Commons also keeps sound and documents.")
    return _commons_item(row, info)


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
        item["creator"]["name"] = meta.get("secondary_creator") or meta.get("center")
        # Sem isto o relatório da busca mostrava `media.kind: None` para todo item da NASA.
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


# Arquivos de imagem que o acervo da NASA publica para um mesmo item.
NASA_IMAGE_SUFFIXES = (".jpg", ".jpeg", ".png", ".tif", ".tiff")
# Versões de uma foto no acervo, da maior para a menor.
NASA_IMAGE_RENDITIONS = ("~orig", "~large", "~medium", "~small", "~thumb")


def _nasa_image_rank(url):
    """Foto: JPG/PNG antes de qualquer TIFF; dentro de cada formato, da original para a menor."""
    path = urlsplit(url).path.lower()
    rank = next((i for i, tag in enumerate(NASA_IMAGE_RENDITIONS) if tag in path), len(NASA_IMAGE_RENDITIONS))
    return (path.endswith((".tif", ".tiff")), rank, len(url))


def _nasa_asset_urls(ident, suffixes):
    """Arquivos públicos deste item na ordem de uso.

    Foto sai na versão original (a `~medium` tem 1280 px e era entregue mesmo com a
    `~orig` publicada). Vídeo segue com a `~medium.mp4` primeiro: é o arquivo de
    trabalho leve da fonte, e a `~orig` fica por último.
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
        urls.sort(key=lambda u: ("~orig" in u, "~medium" not in u, len(u)))
    return urls


def _nasa_details(ident):
    """`images.nasa.gov/details/<id>` vira candidato pela mesma API pública da busca.

    Recusar esta página enquanto `search --provider nasa` existe deixava o beat de
    foto estática sem rota nenhuma: a pessoa tem o link do item e não consegue usá-lo.
    """
    data = get_json("https://images-api.nasa.gov/search", {"nasa_id": ident}, cache_ttl=86400)
    rows = data.get("collection", {}).get("items", [])
    meta = (rows[0].get("data") or [{}])[0] if rows else {}
    if not meta.get("nasa_id"):
        raise ProviderError(f"The NASA archive has no item with the id {ident!r}; check the address of the page.")
    nasa_id = str(meta["nasa_id"])
    kind = meta.get("media_type")
    if kind not in ("image", "video"):
        # O acervo também publica áudio: virar candidato de foto daria um "arquivo" que
        # não abre como imagem. Só foto e vídeo saem desta página.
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
    item["creator"]["name"] = meta.get("secondary_creator") or meta.get("center")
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
            # "shorts/<id>" ou "embed/<id>": exatamente 2 partes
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


# Caminho que termina num arquivo de vídeo que o yt-dlp lê direto (HLS ou MP4).
DIRECT_SUFFIXES = (".m3u8", ".mp4")


# Default title of a direct link, `<label> · <host>`: (what is written now, what 2.6.x wrote). `ledger.add` reads both.
DIRECT_LABELS = {
    "direct_stream": ("Direct video", "Vídeo direto"),
    "embedded_player": ("embedded player", "player embutido"),
}


def _direct_item(url, provider="direct_stream", ident=None, referer=None):
    """Link de vídeo num host público vira candidato do yt-dlp; `referer` é a página de onde ele veio."""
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
    """Nome da fonte que atende `host` pelos `url_hosts` do registro (embutida ou de plugin), ou `None`."""
    source = _registry().provider_for_host(host)
    return source.name if source else None


def _resolve_open_web(url, read_pages=True, referer=None):
    """Host que nenhuma fonte reclama: link direto de vídeo, ou página com player embutido.

    Com `read_pages=False` (a fila, que só aceita fontes conhecidas) a página nunca é aberta. A
    página que não tem rota levanta `RouteRefusal` com o `suggested_route` do que ela mostra. O HLS
    achado na página é conferido já aqui (`stream_check.vet`): o DRM de CDM para o `resolve`, com rota.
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
    """O `--referer` do `resolve`: página HTTPS pública, guardada sem query nem fragmento."""
    if referer is None:
        return None
    if not public_url(referer):
        raise ProviderError("`--referer` must be the public HTTPS page of the video, without credentials.")
    return route_hint.referer_for(referer)


def resolve(url, read_pages=True, referer=None):
    """Resolve a URL na fonte cujo host bate, embutida ou de plugin.

    Host que ninguém reclama: link direto de vídeo, ou a página lida atrás de um
    player embutido; `read_pages=False` recusa a página sem abri-la. `referer` (o `--referer`) só vale
    para o link direto, e vai para `acquisition.referer`.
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
    """Arquivo atual do item da NASA; foto traz as versões menores como plano B."""
    image = (current.get("media") or {}).get("kind") == "image"
    urls = _nasa_asset_urls(ident, NASA_IMAGE_SUFFIXES if image else (".mp4",))
    if not urls:
        raise ProviderError("The file is no longer available at the source")
    current["media_url"] = urls[0]
    if image:
        # Acima do teto de download, a coleta cai para a próxima versão menor.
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
        data = get_json(
            "https://commons.wikimedia.org/w/api.php",
            {
                "action": "query",
                "format": "json",
                "pageids": ident,
                "prop": "imageinfo",
                "iiprop": "url|mime",
            },
        )
        pages = data.get("query", {}).get("pages", {})
        info = (pages.get(ident, {}).get("imageinfo") or [{}])[0]
        # A busca devolve foto e vídeo; o arquivo renovado precisa ser do mesmo tipo
        # que a pessoa viu e aprovou. Só `video/*` deixava toda foto incoletável.
        wanted = "image/" if (item.get("media") or {}).get("kind") == "image" else "video/"
        media_url = public_url(info.get("url")) if info.get("mime", "").startswith(wanted) else None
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
