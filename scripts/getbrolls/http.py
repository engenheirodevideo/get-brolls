"""Bounded HTTPS JSON transport. Cache is private and never part of reports."""

# pylint: disable=missing-class-docstring,arguments-renamed,unused-argument,protected-access,cyclic-import
# Legado: ocorrências pré-existentes (corpo idêntico ao código anterior à 2.6.0). `arguments-renamed`
# e `unused-argument` vêm de `_PinnedHTTPSHandler.https_open`/`connect_pinned`, que
# seguem a assinatura fixa de `urllib.request`/`http.client`; `protected-access` é o
# `_create_connection` interno de `HTTPSConnection`, trocado de propósito para pinar
# o IP resolvido sem repetir a validação de TLS/hostname. `ProviderError` mora em `errors`
# e continua acessível aqui (`http.ProviderError`, a mesma classe).

import contextlib
import email.utils
import hashlib
import http.client
import ipaddress
import json
import logging
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from datetime import UTC, datetime
from pathlib import Path

from . import __version__, effects, labels, logs
from .config import cache_root
from .errors import ProviderError
from .runtime import record_warning, redact, secret_name, stderr_tail

_logger = logs.get("http")


def _host_of(url):
    """Hostname only, for logging; never the path or query string."""
    try:
        return urllib.parse.urlsplit(url).hostname or "-"
    except ValueError:
        return "-"


class DownloadTooLargeError(ProviderError):
    """O arquivo passa do teto de download: quem tem versão menor da mesma mídia tenta ela."""


SECRET_NAMES = {
    "key",
    "api_key",
    "apikey",
    "token",
    "access_token",
    "authorization",
    "signature",
    "sig",
}


def _normalize_key(name):
    """`name` em minúsculas, sem "-"/"_"/espaço/qualquer separador — para comparar
    `access_token`, `accessToken` e `X-Api-Key` como o MESMO nome. Casar só
    snake_case exato deixaria passar `accessToken`, `x-api-key`,
    `aws_secret_access_key`, `x-amz-security-token`, `jwt` e `credentials`:
    formato real de API não é sempre snake_case."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


# Nome de chave de JSON descartado só no
# scrub estrito (`_scrub(strict=True)`, só o caminho de plugin), além de
# `SECRET_NAMES` acima (que já vale para todo mundo). Cada item aqui é usado com
# `str.endswith` sobre `_normalize_key(k)`, o que cobre IGUALDADE exata (o nome
# normalizado bate o marcador inteiro, ex.: `jwt`, `secret`, `credentials`) E
# nome composto de verdade (`aws_secret_access_key` normalizado termina em
# `secretaccesskey`; `x-api-key` termina em `apikey`; `x-amz-security-token`
# termina em `securitytoken`). Uma lista explícita, não `runtime.SECRET_NAME_RE`
# (o regex amplo usado para nome de QUERY de URL, em `_secret_query_name`): esse
# regex casa qualquer nome que só TERMINE em "key"/"token"/"policy" sozinho, o
# que derrubava chave de paginação ou id de plugin sem ser credencial nenhuma
# (`next_page_token`, `page_token`, `continuation_token`, `sort_key`,
# `cursor_key`, `cursor`...). Por isso nenhum marcador aqui é um sufixo genérico
# como "key"/"token" isolado — só combinações fortes de credencial.
STRICT_JSON_SECRET_KEY_MARKERS = (
    "accesstoken",
    "refreshtoken",
    "idtoken",
    "authtoken",
    "sessiontoken",
    "securitytoken",
    "bearertoken",
    "apikey",
    "apitoken",
    "apisecret",
    "clientsecret",
    "secretkey",
    "secretaccesskey",
    "privatekey",
    "signingkey",
    "encryptionkey",
    "password",
    "passwd",
    "credentials",
    "jwt",
    "secret",
)


# Nomes curtos demais para valer como sufixo (`pwd` acabaria em qualquer coisa que
# termine assim; `hmac` em `sha256hmac`, legítimo ou não): só o nome normalizado
# INTEIRO conta.
STRICT_JSON_SECRET_EXACT = frozenset({"pwd", "hmac"})


def _strict_secret_key(name):
    if not isinstance(name, str):
        return False
    normalized = _normalize_key(name)
    return normalized in STRICT_JSON_SECRET_EXACT or normalized.endswith(STRICT_JSON_SECRET_KEY_MARKERS)


# Rótulo que um leitor de IPv4 ao estilo `inet_aton` aceitaria: decimal, octal (`0177`) ou hexadecimal (`0x7f`).
_NUMERIC_LABEL = re.compile(r"(?:0x[0-9a-f]*|[0-9]+)", re.IGNORECASE)


def ambiguous_numeric_host(hostname):
    """Host todo numérico que não é um IPv4 canônico (`0177.0.0.1`, `0x7f.1`, `2130706433`, `127.0.0.1.`).

    O `getaddrinfo` do macOS lê `0177` como decimal e o `inet_aton` (curl, navegador) como octal:
    o mesmo texto chega a endereços diferentes conforme a ferramenta. Nome de verdade nunca é
    todo numérico (não existe TLD numérico), então a recusa não pega domínio nenhum.
    """
    bare = hostname.removesuffix(".")
    if not bare or not all(_NUMERIC_LABEL.fullmatch(label) for label in bare.split(".")):
        return False
    try:
        return str(ipaddress.IPv4Address(hostname)) != hostname
    except ValueError:
        return True


# Prefixos IPv6 que embutem ou traduzem um IPv4 qualquer, inclusive interno, recusados mesmo quando o IPv4 de
# dentro é público: uma pilha ou tradutor que roteia o prefixo alcança o IPv4, e o `ipaddress` muda de resposta
# entre versões (o mapeado `::ffff:a.b.c.d` é privado no 3.11 e segue o IPv4 no 3.13+). NAT64 (RFC 6052
# `64:ff9b::/96` e RFC 8215 `64:ff9b:1::/48`), o IPv4-compatível obsoleto (`::a.b.c.d`, `::/96`), o mapeado
# (`::ffff:0:0/96`), o SIIT (`::ffff:0:a.b.c.d`, `::ffff:0:0:0/96`), o 6to4 (`2002::/16`, RFC 3056) e o
# Teredo (`2001::/32`, RFC 4380).
_EMBEDDED_IPV4 = (
    ipaddress.ip_network("64:ff9b::/96"),
    ipaddress.ip_network("64:ff9b:1::/48"),
    ipaddress.ip_network("::/96"),
    ipaddress.ip_network("::ffff:0:0/96"),
    ipaddress.ip_network("::ffff:0:0:0/96"),
    ipaddress.ip_network("2002::/16"),
    ipaddress.ip_network("2001::/32"),
    # SIDs de SRv6 (RFC 9602): o IANA os marca como não alcançáveis globalmente, mas `ipaddress` os conta como globais.
    ipaddress.ip_network("5f00::/16"),
)
# O relay anycast do 6to4 (RFC 7526): o lado IPv4 do túnel de `2002::/16`, que `ipaddress` conta como global.
_TUNNEL_IPV4 = (ipaddress.ip_network("192.88.99.0/24"),)


def public_address(address):
    """O endereço é destino público: `is_global`, não multicast e fora de `_EMBEDDED_IPV4` e `_TUNNEL_IPV4`.

    A regra única de toda saída: o transporte interno, o proxy de saída conferida e o pin do curl do
    Instagram. `ValueError` quando o texto não é endereço IP.
    """
    ip = ipaddress.ip_address(address)
    if not ip.is_global or ip.is_multicast:
        return False
    refused = _EMBEDDED_IPV4 if isinstance(ip, ipaddress.IPv6Address) else _TUNNEL_IPV4
    return not any(ip in net for net in refused)


def public_url(url, allow_signed=False, strict=False):
    """Accept credential-free HTTPS references; drop signed URLs rather than break them.

    `allow_signed=True` skips only the signed-query filter (a plugin route downloading
    a presigned file); scheme, userinfo and private/loopback hosts are still refused.
    `strict=True` (only URLs a plugin provided: guard, `PluginApi`, strict scrub) also
    drops any query name that ends in a secret word (`runtime.SECRET_NAME_RE`); the
    built-in paths keep the 2.5.0 filter — exact `SECRET_NAMES` plus S3/GCS
    signatures — so a TikTok `x-signature`, an Instagram `ig_cache_key` or a
    `page_token`/`sort_key` query from a built-in source survives as before.
    """
    if not isinstance(url, str):
        return None
    p = _split(url)
    if p is None or p.scheme != "https" or not p.hostname or p.username or p.password:
        return None
    if not _public_host(p.hostname):
        return None
    signed = not allow_signed and any(_secret_query_name(key, strict) for key, _ in urllib.parse.parse_qsl(p.query))
    return None if signed else url


def _split(url):
    """`urlsplit(url)`; `None` com colchete sem fechar ou IPv6 inválido (`https://[::1/`, `[zz]`), que ele recusa."""
    try:
        return urllib.parse.urlsplit(url)
    except ValueError:
        return None


def _public_host(hostname):
    """O host serve como destino público: IP global, ou nome válido que não é `localhost`, `.local` nem numérico."""
    if not _dns_labels_ok(hostname):
        return False
    try:
        return public_address(hostname)
    except ValueError:
        lowered = hostname.lower()
        return not (lowered == "localhost" or lowered.endswith(".local") or ambiguous_numeric_host(hostname))


def _secret_query_name(key, strict=False):
    """Nome de query que carrega credencial: os nomes exatos de sempre e os prefixos
    de assinatura S3/GCS; com `strict` (URL de plugin), também qualquer nome que
    termine numa palavra secreta (`password`, `hmac`, `jwt`, `client_secret`,
    `auth_token`, Akamai `__token__`/`hdnts`/`hdnea`, CloudFront `Policy`/
    `Key-Pair-Id` — ver `runtime.SECRET_NAME_RE`)."""
    lowered = key.lower()
    if lowered in SECRET_NAMES or lowered.startswith(("x-amz-", "x-goog-")):
        return True
    return strict and secret_name(key)


# Characters RFC 3986 lets a URL path carry unescaped. "%" joins them so a path that
# is already percent-encoded is recognised as fine and never encoded a second time.
PATH_SAFE = "/~:@!$&'()*+,;=-._"
_PATH_OK = re.compile("[A-Za-z0-9" + re.escape(PATH_SAFE + "%") + "]*")


def encoded_url(url):
    """Percent-encode the path of `url`; scheme, host and query are left untouched.

    The NASA archive publishes ids with spaces in them, so its file URLs arrive with
    raw spaces in the path. `http.client` refuses those outright ("URL can't contain
    control characters"), which turned a valid item into a dead end at download time.
    """
    if not isinstance(url, str):
        return url
    parts = urllib.parse.urlsplit(url)
    if _PATH_OK.fullmatch(parts.path):
        return url
    return urllib.parse.urlunsplit(parts._replace(path=urllib.parse.quote(parts.path, safe=PATH_SAFE + "%")))


def _port(parts):
    """A porta da URL; `-1` quando ela não é número ou passa de 65535 (o `urlsplit` levanta `ValueError`)."""
    try:
        return parts.port
    except ValueError:
        return -1


# Limites de um nome DNS (RFC 1035): o nome inteiro e cada rótulo entre pontos.
DNS_NAME_MAX = 253
DNS_LABEL_MAX = 63


def _dns_labels_ok(hostname):
    """Nome com rótulos de 1 a 63 caracteres (um ponto final é aceito); IPv6 literal não tem rótulos.

    O `getaddrinfo` codifica o nome em `idna` e levanta `UnicodeError` em rótulo vazio ou longo
    (`a..b.example`): a recusa vem antes, com o mesmo motivo de destino inválido.
    """
    if ":" in hostname:
        return True
    parts = hostname.removesuffix(".").split(".")
    return len(hostname) <= DNS_NAME_MAX and all(0 < len(part) <= DNS_LABEL_MAX for part in parts)


class InvalidTargetError(ProviderError):
    """O endereço não é um destino HTTPS válido (esquema, credencial, porta, nome); não é o DNS que recusou."""


def _refuse_target(host):
    logs.event(_logger, logging.WARNING, "request_refused", host=host or "-", reason="invalid_target")
    return InvalidTargetError("Public HTTPS is required")


def _network_url(url):
    p = _split(url)
    if p is None:
        raise _refuse_target("-")
    hostname = p.hostname
    bad_host = not hostname or ambiguous_numeric_host(hostname) or not _dns_labels_ok(hostname)
    if p.scheme != "https" or bad_host or p.username or p.password or _port(p) not in (None, 443):
        raise _refuse_target(hostname if hostname and _dns_labels_ok(hostname) else "-")
    return p


# Texto da recusa de destino privado/local; `providers` o troca por uma frase sobre o link.
PRIVATE_DESTINATION = "Network destination not allowed"


def _safe_network(url):
    p = _network_url(url)
    try:
        addresses = socket.getaddrinfo(p.hostname, 443, type=socket.SOCK_STREAM)
    except (UnicodeError, ValueError):
        # O nome não vira `idna` (rótulo que só a codificação recusa): destino inválido, sem consulta feita.
        raise _refuse_target(p.hostname) from None
    except OSError:
        logs.event(_logger, logging.WARNING, "request_refused", host=p.hostname, reason="dns_resolution_failed")
        raise ProviderError("Could not resolve the address of the source") from None
    if not addresses or any(not public_address(row[4][0]) for row in addresses):
        logs.event(_logger, logging.WARNING, "request_refused", host=p.hostname, reason="private_address")
        raise ProviderError(PRIVATE_DESTINATION)
    return addresses


class _PinnedHTTPSHandler(urllib.request.HTTPSHandler):
    """Resolve once per request; connect to those IPs with normal hostname TLS.

    `on_connect`, quando dado, recebe o socket já com TLS logo depois de conectar: `web_text`
    o usa para fechar a conexão no prazo total da leitura.
    """

    def __init__(self, *args, on_connect=None, **kwargs):
        super().__init__(*args, **kwargs)
        self._on_connect = on_connect

    def https_open(self, request):
        addresses = _safe_network(request.full_url)

        # `address` é ignorado de propósito: casa a assinatura de `_create_connection`.
        def connect_pinned(address, timeout=30, source_address=None):  # noqa: ARG001
            # Do not call create_connection(): it performs another DNS lookup.
            last_error = None
            for family, kind, protocol, _, sockaddr in addresses:
                # effect-exempt: pinned TCP connect of the opener; get_json and download log it (net.get/download)
                sock = socket.socket(family, kind, protocol)
                try:
                    sock.settimeout(timeout)
                    if source_address:
                        sock.bind(source_address)
                    sock.connect(sockaddr)
                    return sock
                except OSError as error:
                    last_error = error
                    sock.close()
                except BaseException:
                    sock.close()
                    raise
            raise last_error or OSError("No public address available")

        def connection(host, **kwargs):
            # effect-exempt: connection of the pinned opener; get_json and download log it (net.get/download)
            conn = http.client.HTTPSConnection(host, **kwargs)
            # HTTPSConnection still performs certificate/hostname validation and
            # uses the original hostname for SNI; only TCP resolution is replaced.
            conn._create_connection = connect_pinned  # pyright: ignore[reportAttributeAccessIssue]
            if self._on_connect is not None:
                plain_connect, on_connect = conn.connect, self._on_connect

                def connect():
                    plain_connect()
                    on_connect(conn.sock)

                conn.connect = connect
            return conn

        return self.do_open(connection, request, context=self._context)  # pyright: ignore[reportAttributeAccessIssue]


def _opener():
    # Environment proxies would bypass the checked destination. This transport
    # connects directly; redirects remain forbidden.
    return urllib.request.build_opener(urllib.request.ProxyHandler({}), _PinnedHTTPSHandler(), _NoRedirect())


# As variáveis de proxy que entram em `install.proxy`. `NO_PROXY` conta como posta. O aviso só vale para as que o
# `curl` e o `yt-dlp` aplicam às transferências HTTPS do getbrolls (`HTTPS_PROXY` e `ALL_PROXY`): `HTTP_PROXY` só vale
# para endereços `http://`.
PROXY_VARIABLES = ("HTTP_PROXY", "HTTPS_PROXY", "ALL_PROXY", "NO_PROXY")
HINT_VARIABLES = ("HTTPS_PROXY", "ALL_PROXY")
PROXY_HINT = (
    "curl and yt-dlp use the proxy from the environment for HTTPS transfers; the browser follows the system proxy, "
    "not the one in the environment; the internal HTTP transport connects directly"
)


def proxy_report():
    """O que `doctor` mostra em `install.proxy`, ou `None` quando nenhuma variável de proxy está posta.

    Só os nomes das variáveis (ordenados, nunca os valores, que podem levar usuário e senha) e quem as respeita.
    Este transporte ignora todas (`_opener`); o `curl`, o `yt-dlp` e o navegador, que o getbrolls só dispara, leem do
    ambiente. Com `HTTPS_PROXY` ou `ALL_PROXY` posta, `hint` diz quem a respeita. Nunca levanta."""
    found = sorted(key for key, value in os.environ.items() if key.upper() in PROXY_VARIABLES and value.strip())
    if not found:
        return None
    report: dict[str, list[str] | str] = {
        "env": found,
        "honored_by": ["curl", "yt-dlp", "browser"],
        "ignored_by": ["http"],
    }
    if any(key.upper() in HINT_VARIABLES for key in found):
        report["hint"] = PROXY_HINT
    return report


def proxy_install_entry():
    """`{"proxy": proxy_report()}` para somar a `install` do `doctor`; `{}` sem variável de proxy."""
    report = proxy_report()
    return {} if report is None else {"proxy": report}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    # pylint: disable=too-many-arguments,too-many-positional-arguments
    # Legado: assinatura fixa de `HTTPRedirectHandler.redirect_request` (corpo idêntico ao código anterior à 2.6.0).
    def redirect_request(self, req, fp, code, msg, headers, newurl):  # noqa: ARG002, PLR0913, PLR0917
        logs.event(_logger, logging.WARNING, "request_refused", host=_host_of(req.full_url), reason="redirect_refused")
        raise ProviderError("API redirect not allowed")


_EMBEDDED_URL = re.compile(r"(?i)https?://[^\s\"'<>]+")


def _scrub(value, keep_signed=False, strict=False):
    """Limpa a resposta JSON: chave de segredo some, URL assinada/insegura vira `None`.

    `strict=True` (só o caminho de plugin, `PluginApi.get_json`) vai além, sem mudar
    nada para os built-ins: casa o esquema sem diferenciar maiúsculas (`HTTPS://`),
    troca por "[URL omitida]" uma URL assinada que venha no meio de um texto e
    descarta toda chave de JSON cujo nome normalizado (`_normalize_key`: minúsculo,
    sem "-"/"_"/espaço) bate ou termina num marcador forte de credencial
    (`STRICT_JSON_SECRET_KEY_MARKERS`: `refresh_token`/`refreshToken`,
    `client_secret`, `x-api-key`, `aws_secret_access_key`, `password`...), não só
    os nomes exatos de `SECRET_NAMES`. Chave de paginação/id (`next_page_token`,
    `sort_key`, `cursor_key`, `cursor`...) não é credencial e sobrevive."""
    if isinstance(value, dict):
        return {
            k: _scrub(v, keep_signed, strict)
            for k, v in value.items()
            if k.lower() not in SECRET_NAMES and not (strict and _strict_secret_key(k))
        }
    if isinstance(value, list):
        return [_scrub(v, keep_signed, strict) for v in value]
    if not isinstance(value, str):
        return value
    prefix = value[:8].lower() if strict else value[:8]
    if prefix.startswith(("http://", "https://")):
        parsed = urllib.parse.urlsplit(value)
        if parsed.scheme == "http" and parsed.netloc == "images-assets.nasa.gov":
            value = urllib.parse.urlunsplit(parsed._replace(scheme="https"))
        return public_url(value, allow_signed=keep_signed, strict=strict)
    if strict and not keep_signed:
        return _EMBEDDED_URL.sub(
            lambda m: m.group(0) if public_url(m.group(0), strict=True) else "[URL omitted]", value
        )
    return value


RETRY_AFTER_CAP_S = 60

# `get_json` tenta 3 vezes (`for attempt in range(3)`); o índice da última tentativa
# (0-based) é quando parar de tentar de novo e propagar o erro.
LAST_ATTEMPT_INDEX = 2


def _retry_after_seconds(value, cap: int | None = RETRY_AFTER_CAP_S):
    """Retry-After as whole seconds (delta or HTTP-date), capped; None when absent/unparsable."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    limit = (lambda n: n) if cap is None else (lambda n: min(n, cap))
    if text.isdigit():
        return limit(int(text))
    try:
        moment = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError, IndexError):
        # Since Python 3.10 an unparsable date raises here instead of returning None.
        return None
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=UTC)
    delta = (moment - datetime.now(UTC)).total_seconds()
    return limit(max(0, int(delta + 0.999)))


_NO_CACHE = object()  # sentinel: distingue "sem cache utilizável" de um valor cacheado igual a None


def _get_json_from_cache(cache_path, cache_ttl, host):
    """Lê o cache local se ainda válido; devolve os dados, ou `_NO_CACHE` se não há cache utilizável."""
    # lenient: HTTP response cache: an unusable cache means a fresh request
    if not (cache_ttl and cache_path.is_file() and time.time() - cache_path.stat().st_mtime < cache_ttl):
        return _NO_CACHE
    cache_started = time.monotonic()
    try:
        text = cache_path.read_text(encoding="utf-8")
        data = json.loads(text)
    except (ValueError, OSError) as error:
        record_warning(
            "CACHE_UNAVAILABLE",
            f"The local cache is not readable ({type(error).__name__}). "
            "It was ignored, and the source is asked instead.",
        )
        return _NO_CACHE
    logs.event(
        _logger,
        logging.DEBUG,
        "request",
        host=host,
        op="json",
        status=None,
        bytes=len(text),
        ms=round((time.monotonic() - cache_started) * 1000),
        cache="hit",
        attempt=0,
    )
    return data


def _get_json_request_headers(headers):
    """Cabeçalhos padrão da requisição, com os do chamador sobrepostos por cima."""
    request_headers = {
        "User-Agent": f"Get-Brolls/{__version__} (video research; contact: local operator)",
        "Accept": "application/json",
    }
    request_headers.update(headers or {})
    return request_headers


def _transport_detail(error, quiet):
    """`Tipo: motivo` de uma falha de transporte do `get_json`, para a mensagem.

    O texto de uma `HTTPException` vem do servidor (`BadStatusLine` traz a linha de status
    crua, de até 64 KB e com CR/LF): vai redigido, numa linha e cortado, e com `quiet`
    (`quiet_errors`) fica só o tipo."""
    name = type(error).__name__
    if isinstance(error, http.client.HTTPException):
        detail = "" if quiet else stderr_tail(str(error))
        return f"{name}: {detail}" if detail else name
    return f"{name}: {getattr(error, 'reason', None) or error}"


def get_json(  # noqa: C901, PLR0912, PLR0913, PLR0915, PLR0917
    url, params=None, headers=None, cache_ttl=0, keep_signed=False, quiet_errors=False, strict_scrub=False
):
    # Legado: um parâmetro por opção do transporte; dividir muda a API usada pelo SDK.
    # pylint: disable=too-many-arguments,too-many-branches,too-many-locals
    # pylint: disable=too-many-positional-arguments,too-many-statements
    """`quiet_errors=True` drops the HTTPError response body from the message (the
    SDK sets this on every plugin call; built-in providers never set it, so their
    error messages are unchanged even when they pass `headers`, e.g. Pexels'
    Authorization). `keep_signed=True` implies it: a signed URL kept in the
    response is exactly the kind of call whose error body might reflect it back.
    `strict_scrub=True` (also SDK-only) applies `_scrub(strict=True)`.

    Existing size (request/cache/retry/error handling for one endpoint call);
    `quiet_errors`/`strict_scrub` are caller-facing knobs set only by the SDK,
    not incidental complexity.
    """
    if keep_signed and cache_ttl:
        raise ProviderError("keep_signed needs the cache off (cache_ttl=0): a signed URL is not written to disk.")
    quiet_errors = quiet_errors or keep_signed
    _network_url(url)
    if params:
        url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    host = _host_of(url)
    cache_path = cache_root() / (hashlib.sha256(url.encode()).hexdigest() + ".json")
    cached = _get_json_from_cache(cache_path, cache_ttl, host)
    if cached is not _NO_CACHE:
        return cached
    cache_mode = "miss" if cache_ttl else "off"
    request_headers = _get_json_request_headers(headers)
    opener = _opener()
    waited_for_quota = False
    data = None
    status_code = None
    raw_len = 0
    started = time.monotonic()
    for attempt in range(3):
        try:
            # opener guards via `_safe_network` in `https_open`
            request = urllib.request.Request(url, headers=request_headers)  # noqa: S310
            with effects.op("net.get", url) as fetching, opener.open(request, timeout=30) as response:
                raw = response.read(8 * 1024 * 1024 + 1)
                if len(raw) > 8 * 1024 * 1024:
                    raise ProviderError("The response is over the limit of 8 MB")
                status_code = getattr(response, "status", None)
                raw_len = len(raw)
                fetching.set(bytes=raw_len)
                data = _scrub(json.loads(raw), keep_signed, strict_scrub)
                break
        except urllib.error.HTTPError as error:
            code = error.code
            retry_after = (getattr(error, "headers", None) or {}).get("Retry-After")
            body = b""
            with contextlib.suppress(OSError, ValueError):
                body = error.read(300)
            error.close()
            detail = ""
            if body and not quiet_errors:
                # `quiet_errors` (set only by the SDK, never by a built-in provider):
                # an authenticated/presigned plugin request's error body can otherwise
                # echo back part of the credential (e.g. a fake key in a 403 body), so
                # it never reaches the message in that case. Built-in providers keep
                # their exact previous message, even the ones that pass `headers`
                # (e.g. Pexels' Authorization) — "sem plugins, saída idêntica".
                detail = stderr_tail(body.decode("utf-8", errors="replace"))
            suffix = f": {detail}" if detail else ""
            if code in (401, 403):
                logs.event(
                    _logger,
                    logging.WARNING,
                    "request",
                    host=host,
                    op="json",
                    status=code,
                    bytes=None,
                    ms=round((time.monotonic() - started) * 1000),
                    cache=cache_mode,
                    attempt=attempt + 1,
                )
                raise ProviderError(
                    "The source refused the request because of authentication, "
                    f"permission or quota (HTTP {code}){suffix}"
                ) from None
            if code == 429:  # noqa: PLR2004 - HTTP 429 Too Many Requests
                # Honour a short Retry-After once; never sleep past the CLI budget.
                wait = _retry_after_seconds(retry_after, cap=None) if retry_after else None
                if wait is not None and wait <= RETRY_AFTER_CAP_S and not waited_for_quota:
                    waited_for_quota = True
                    logs.event(
                        _logger, logging.WARNING, "retry", host=host, attempt=attempt + 1, wait_s=wait, reason=429
                    )
                    time.sleep(wait)
                    continue
                logs.event(
                    _logger,
                    logging.WARNING,
                    "request",
                    host=host,
                    op="json",
                    status=code,
                    bytes=None,
                    ms=round((time.monotonic() - started) * 1000),
                    cache=cache_mode,
                    attempt=attempt + 1,
                )
                if wait is not None:
                    raise ProviderError(
                        f"Quota reached (HTTP 429); the source asks you to wait {wait} s before you try again"
                    ) from None
                raise ProviderError("Quota reached (HTTP 429); wait for the source's limit to pass") from None
            # 500: first of the provider-side 5xx statuses
            if code < 500 or attempt == LAST_ATTEMPT_INDEX:  # noqa: PLR2004
                logs.event(
                    _logger,
                    logging.WARNING,
                    "request",
                    host=host,
                    op="json",
                    status=code,
                    bytes=None,
                    ms=round((time.monotonic() - started) * 1000),
                    cache=cache_mode,
                    attempt=attempt + 1,
                )
                raise ProviderError(f"The source returned HTTP {code}{suffix}") from None
            logs.event(
                _logger,
                logging.WARNING,
                "retry",
                host=host,
                attempt=attempt + 1,
                wait_s=round(0.5 * (2**attempt), 1),
                reason=code,
            )
        # `HTTPException` covers a truncated body (IncompleteRead), a garbled status line
        # (BadStatusLine) and an oversized header (LineTooLong): transport failures like
        # the others, retried and surfaced as ProviderError, as `download` already does.
        except (urllib.error.URLError, TimeoutError, OSError, http.client.HTTPException) as error:
            if attempt == LAST_ATTEMPT_INDEX:
                logs.event(
                    _logger,
                    logging.WARNING,
                    "request",
                    host=host,
                    op="json",
                    status=None,
                    bytes=None,
                    ms=round((time.monotonic() - started) * 1000),
                    cache=cache_mode,
                    attempt=attempt + 1,
                )
                raise ProviderError(
                    f"The source is not available after three attempts ({_transport_detail(error, quiet_errors)})"
                ) from None
            logs.event(
                _logger,
                logging.WARNING,
                "retry",
                host=host,
                attempt=attempt + 1,
                wait_s=round(0.5 * (2**attempt), 1),
                reason=type(error).__name__,
            )
        except ProviderError:
            raise
        except (ValueError, UnicodeError):
            logs.event(
                _logger,
                logging.WARNING,
                "request",
                host=host,
                op="json",
                status=None,
                bytes=None,
                ms=round((time.monotonic() - started) * 1000),
                cache=cache_mode,
                attempt=attempt + 1,
            )
            raise ProviderError("The JSON response of the source is not valid") from None
        time.sleep(0.5 * (2**attempt))
    if data is None:
        # Defensive: every branch above should already raise before the loop is exhausted;
        # this guards against a future edit silently turning that into a bare None return.
        raise ProviderError("The source did not answer with valid data after the attempts.")
    logs.event(
        _logger,
        logging.INFO,
        "request",
        host=host,
        op="json",
        status=status_code,
        bytes=raw_len,
        ms=round((time.monotonic() - started) * 1000),
        cache=cache_mode,
        attempt=attempt + 1,
    )
    # Cache write is not part of the network transaction: a full disk must not look like a
    # provider outage, and must not trigger a network retry.
    if cache_ttl and data is not None:
        try:
            effects.mkdir(cache_path.parent, parents=True, exist_ok=True, mode=0o700)
            temp = cache_path.with_suffix(".tmp")
            with effects.op("fs.write", cache_path):
                # Created empty and exclusive (a leftover of a run that died is removed first), private, then written.
                temp.unlink(missing_ok=True)
                with open(  # noqa: PTH123 - wraps an os.open() fd (O_EXCL and mode), no Path equivalent
                    os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8", newline="\n"
                ) as stream:
                    effects.make_private(temp)
                    stream.write(json.dumps(data, ensure_ascii=False))
                temp.chmod(0o600)
                temp.replace(cache_path)
        except OSError:
            # Not mirrored via record_warning (that channel is for the read-side
            # CACHE_UNAVAILABLE case above); logged directly so a full-disk
            # condition on the write side is still visible in getbrolls.log.
            logs.event(_logger, logging.WARNING, "cache_write_failed", host=host, reason="write_error")
    return data


def public_destination(url):
    """Recusa a URL cujo host não é HTTPS público na porta 443 ou resolve para endereço privado/local."""
    _safe_network(url)


def download_rendition(fresh, target, **kwargs):
    """Baixa `media_url`; acima do teto, tenta as versões menores de `media_url_fallbacks`.

    Só a fonte que publica versões da mesma mídia (foto da NASA) traz fallbacks; para
    as outras, o erro de teto sai igual ao de `download`. Devolve a URL usada.
    """
    *larger, last = [fresh["media_url"], *(fresh.get("media_url_fallbacks") or [])]
    for url in larger:
        try:
            download(url, target, **kwargs)
        except DownloadTooLargeError:
            logs.event(_logger, logging.INFO, "download_fallback", host=_host_of(url), reason="size_cap")
            continue
        return url
    # A menor versão: acima do teto também, o erro de teto sai para quem chamou.
    download(last, target, **kwargs)
    return last


DOWNLOAD_MAX_BYTES = 512 * 1024 * 1024


def _download_write_body(response, output, target, max_bytes, too_big):
    """Copia a resposta para `output` em blocos, abortando se passar do teto; devolve os bytes recebidos."""
    received = 0
    while True:
        chunk = response.read(min(1024 * 1024, max_bytes - received + 1))
        if not chunk:
            break
        received += len(chunk)
        if received > max_bytes:
            raise too_big(received)
        try:
            output.write(chunk)
        except OSError as error:
            raise ProviderError(
                f"Could not write the file (errno {error.errno}): {labels.shown(error.filename or target)}"
            ) from error
    return received


def download(  # noqa: C901, PLR0912, PLR0915
    url, target, max_bytes=DOWNLOAD_MAX_BYTES, headers=None, allow_signed=False
):
    # pylint: disable=too-many-branches,too-many-statements,too-many-locals
    # Legado (parcial): fluxo de erro/retry idêntico ao código anterior à 2.6.0; só os
    # parâmetros/knobs mudaram. Existing size; streaming download with cleanup
    # on every failure path.
    """Stream only public HTTPS to an exclusive file; remove partials on failure.

    `headers` (e.g. a plugin's Authorization) go only into the request: never into a
    log line or an error message. `allow_signed` is forwarded to `public_url`.
    """
    if not public_url(url, allow_signed=allow_signed):
        logs.event(_logger, logging.WARNING, "request_refused", host=_host_of(url), reason="not_public_url")
        raise ProviderError("A public media URL without credentials is required")
    host = _host_of(url)
    # Defensive for every host, not only NASA: a path with a space (or any other
    # character outside RFC 3986) would otherwise reach http.client and be refused.
    url = encoded_url(url)
    target = Path(target)
    if max_bytes <= 0:
        raise ProviderError("The byte limit is not valid")

    def too_big(size=None):
        """Diz o tamanho e o teto, em MB, e o que fazer — não manda ler RULES.md.

        O teto de download não vem das regras editoriais: é limite de transporte.
        Mandar a pessoa abrir `docs/RULES.md` a fazia procurar um ajuste que não
        existe lá, e a mensagem não dizia nem quanto o arquivo tinha.
        """
        cap = max_bytes / (1024 * 1024)
        actual = f"{size / (1024 * 1024):.1f} MB" if size else "over the limit"
        logs.event(_logger, logging.WARNING, "download_aborted", host=host, reason="size_cap", limit_mb=round(cap))
        return DownloadTooLargeError(
            f"The media is over the download limit: the file size is {actual} and the limit of this "
            f"collection is {cap:.0f} MB. Choose a shorter range with `preview --start` and `--end` "
            "before `fetch`, or use a lower resolution variant of the same source."
        )

    created = False
    success = False
    started = time.monotonic()
    status_code = None
    received_bytes = 0
    header_error = None
    try:
        request_headers = {"User-Agent": f"Get-Brolls/{__version__}"}
        request_headers.update(headers or {})
        request = urllib.request.Request(  # noqa: S310 - opener guards via `_safe_network` in `https_open`
            url, headers=request_headers
        )
        with effects.op("net.download", url) as fetching, _opener().open(request, timeout=30) as response:
            status_code = getattr(response, "status", None)
            length = response.headers.get("Content-Length")
            if length and int(length) > max_bytes:
                raise too_big(int(length))
            try:
                output = target.open("xb")
            except OSError as error:
                raise ProviderError(
                    f"Could not write the file (errno {error.errno}): {labels.shown(error.filename or target)}"
                ) from error
            with output:
                created = True
                received_bytes = _download_write_body(response, output, target, max_bytes, too_big)
                fetching.set(bytes=received_bytes)
                if not received_bytes:
                    raise ProviderError("The media is empty")
                if length and received_bytes != int(length):
                    raise ProviderError("The download is incomplete")
        success = True
        logs.event(
            _logger,
            logging.INFO,
            "request",
            host=host,
            op="download",
            status=status_code,
            bytes=received_bytes,
            ms=round((time.monotonic() - started) * 1000),
            cache="off",
            attempt=1,
        )
    except ProviderError:
        raise
    except urllib.error.HTTPError as error:
        body = b""
        with contextlib.suppress(OSError, ValueError):
            body = error.read(300)
        error.close()
        detail = ""
        if body and not headers and not allow_signed:
            # Only when the request carried no plugin header and was not a signed URL:
            # an authenticated/presigned request's error body can otherwise echo back
            # part of the credential (e.g. a fake AWSAccessKeyId in a bucket's 403), so
            # it never reaches the message in that case.
            detail = stderr_tail(body.decode("utf-8", errors="replace"))
        suffix = f": {detail}" if detail else ""
        logs.event(
            _logger,
            logging.WARNING,
            "request",
            host=host,
            op="download",
            status=error.code,
            bytes=None,
            ms=round((time.monotonic() - started) * 1000),
            cache="off",
            attempt=1,
        )
        raise ProviderError(f"The source returned HTTP {error.code} for the media download{suffix}") from None
    except (urllib.error.URLError, TimeoutError) as error:
        reason = getattr(error, "reason", None) or error
        logs.event(
            _logger,
            logging.WARNING,
            "request",
            host=host,
            op="download",
            status=None,
            bytes=None,
            ms=round((time.monotonic() - started) * 1000),
            cache="off",
            attempt=1,
        )
        raise ProviderError(f"Network failure while downloading the media ({type(error).__name__}: {reason})") from None
    except ValueError as error:
        logs.event(
            _logger,
            logging.WARNING,
            "request",
            host=host,
            op="download",
            status=None,
            bytes=None,
            ms=round((time.monotonic() - started) * 1000),
            cache="off",
            attempt=1,
        )
        if headers:
            # A header name/value that reached `http.client` was rejected (e.g. CR/LF
            # injection past a caller who skipped the SDK's own validator); `str(error)`
            # from the stdlib echoes the raw value, so only the exception type name
            # crosses this boundary. Recorded here and raised only after the whole
            # try/except/finally below (`header_error`), not with `raise ... from
            # None` right here: that alone still leaves `__context__` set to `error`,
            # so `repr(exc.__context__)` would still carry the header value.
            header_error = type(error).__name__
        else:
            raise ProviderError(
                f"Could not get the public file ({type(error).__name__}: {redact(str(error))})"
            ) from error
    except (http.client.HTTPException, OSError) as error:
        # Only real transport/IO failures land here (broken connections, TLS errors...).
        # Programming bugs (KeyError/TypeError/AttributeError) are deliberately NOT
        # caught: they must propagate so runtime.audited() reports them as
        # INTERNAL_ERROR instead of being misclassified as a provider/network problem.
        logs.event(
            _logger,
            logging.WARNING,
            "request",
            host=host,
            op="download",
            status=None,
            bytes=None,
            ms=round((time.monotonic() - started) * 1000),
            cache="off",
            attempt=1,
        )
        raise ProviderError(f"Could not get the public file ({type(error).__name__}: {redact(str(error))})") from error
    finally:
        # Runs for any exception, including BaseException (e.g. KeyboardInterrupt), which the
        # except clauses above deliberately do not catch.
        if created and not success:
            effects.unlink(target, missing_ok=True)
    if header_error is not None:
        # Raised only here, after the try/except/finally above has fully exited: no
        # exception is "in flight" at this point, so `__context__` is None too, not
        # just `__cause__` — see the comment on the `except ValueError` branch.
        raise ProviderError(f"Could not send the headers to the source ({header_error})") from None
    return target
