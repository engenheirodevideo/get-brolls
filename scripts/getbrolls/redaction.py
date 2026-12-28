"""Redaction of text that is logged, shown or pasted into a report: secrets, URLs and the home folder.

Everything here is a plain string transform over `str(text)`: idempotent and never raising. The key shapes
come from `_tokens` (shared with the `event=op` line of `effects`). This module reads no file and imports
only `_paths` and `_tokens` from the package, so every layer can redact."""

import os
import re
from pathlib import Path

from . import _paths, _tokens

SENSITIVE_HEADERS = ("Authorization", "Cookie", "Set-Cookie", "X-Api-Key")
# `Name: value` and a quoted/JSON form (`"Name": "value"`, `{'Name': 'value'}`, `=` too); the value stops at a quote
# or newline, so the braces/quotes of a dict repr survive. No nested quantifiers — linear on adversarial input.
_HEADER_PATTERN = re.compile(
    r"(?i)\b(" + "|".join(re.escape(h) for h in SENSITIVE_HEADERS) + r")\s*(?:[\"']\s*)?[:=]\s*[\"']?[^\r\n\"']+"
)
# A Bearer or Basic credential with no header name in front of it: the whole value, whatever its characters,
# up to a blank, a quote or the line end (base64 `+/=`, a JWT, `%`-encoded text).
_BEARER_PATTERN = re.compile(r"(?i)\b(Bearer|Basic)\s+[^\s\"'<>]+")
# Name of a parameter/key that looks like a secret, matched against the WHOLE name
# (`fullmatch`): the secret word ends the name. `auth_token`, `client_secret` and
# `X-Amz-Signature` match; `oauth2_token_id`, `monkey` and `profile_id` do not. The loose
# names at the end cover CDN signatures (Akamai `__token__`/`hdnts`/`hdnea`,
# CloudFront `Key-Pair-Id`) and the S3/GCS signature prefixes.
SECRET_NAME_RE = re.compile(
    r"(?i)(?:[a-z0-9_.-]{0,40}[_.-])?"
    r"(?:api_?key|apikey|access_?token|key|token|secret|signature|sig|password|passwd|pwd|senha|hmac|jwt"
    r"|credentials?|policy|authorization)"
    r"|__token__|hdnts|hdnea|key-pair-id|x-amz-[a-z0-9-]*|x-goog-[a-z0-9-]*"
)


def secret_name(name):
    """`True` when `name` (a JSON key or a query string key) seems to hold a secret."""
    return isinstance(name, str) and SECRET_NAME_RE.fullmatch(name) is not None


def _normalize_key(name):
    """`name` in lowercase, without "-"/"_"/space/any separator, to compare
    `access_token`, `accessToken` and `X-Api-Key` as the SAME name. Matching only
    exact snake_case would let `accessToken`, `x-api-key`,
    `aws_secret_access_key`, `x-amz-security-token`, `jwt` and `credentials` through:
    the real format of an API is not always snake_case."""
    return re.sub(r"[^a-z0-9]", "", name.lower())


# JSON key names dropped only in the
# strict scrub (`http._scrub(strict=True)`, only the plugin path), on top of
# `http.SECRET_NAMES` (which already applies to everyone). Each item here is used with
# `str.endswith` on `_normalize_key(k)`, which covers exact EQUALITY (the normalized
# name matches the whole marker, e.g. `jwt`, `secret`, `credentials`) AND
# a real compound name (`aws_secret_access_key` normalized ends in
# `secretaccesskey`; `x-api-key` ends in `apikey`; `x-amz-security-token`
# ends in `securitytoken`). An explicit list, not `runtime.SECRET_NAME_RE`
# (the broad regex used for a URL QUERY name, in `http._secret_query_name`): that
# regex matches any name that merely ENDS in "key"/"token"/"policy", which
# dropped a pagination key or a plugin id that was no credential at all
# (`next_page_token`, `page_token`, `continuation_token`, `sort_key`,
# `cursor_key`, `cursor`...). That is why no marker here is a generic suffix
# like "key"/"token" alone, only strong credential combinations.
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


# Names too short to count as a suffix (`pwd` would match anything that
# ends that way; `hmac` in `sha256hmac`, legitimate or not): only the WHOLE
# normalized name counts.
STRICT_JSON_SECRET_EXACT = frozenset({"pwd", "hmac"})


def strict_secret_key(name):
    """The JSON key `name` names a credential, by the strict rule (only for what a plugin reads)."""
    if not isinstance(name, str):
        return False
    normalized = _normalize_key(name)
    return normalized in STRICT_JSON_SECRET_EXACT or normalized.endswith(STRICT_JSON_SECRET_KEY_MARKERS)


# Line break or control character: what lets a value "escape" from its own line
# in generated Markdown (ORIGEM.md, credits.md) and forge another line.
_LINE_BREAKING = re.compile(r"[\x00-\x1f\x7f\x85\u2028\u2029]+")
# What nobody sees in a text and still changes what is read: the marks that turn its direction around (with U+202E a
# title shows another text than the one it has), the characters with no width and the tag characters. U+200C and
# U+200D stay, because Persian, Hindi and emojis need them; so do the tags of a flag such as the one of Scotland.
_UNSEEN = re.compile(
    "(\U0001f3f4[\U000e0061-\U000e007a]{4,6}\U000e007f)"
    "|[\u061c\u200b\u200e\u200f\u202a-\u202e\u2060-\u206f\ufeff\U000e0000-\U000e007f]"
)


def visible(value):
    """`value` without the characters that nobody sees, when it is text; line breaks and normal text stay."""
    return _UNSEEN.sub(lambda found: found[1] or "", value) if isinstance(value, str) else value


def visible_json(text):
    """The JSON `text` with those characters written as `\\uXXXX`: the same data, and a terminal shows them."""
    return _UNSEEN.sub(
        lambda found: found[1] or re.sub("(.{4})", r"\\u\1", found[0].encode("utf-16-be").hex()),
        text,
    )


def one_line(value):
    """`value` as `visible` text on a single line: control characters and line breaks become a space.

    Normal text (without control characters) comes back identical: the output of the built-ins does not change."""
    return _LINE_BREAKING.sub(" ", visible(str(value)))


def scrub_home(text):
    """Replace the user's home folder with `~`, only as a whole path (never inside `/Users/reviewerx`). Never raises.

    Only for text nobody acts on: the diagnostics file and the `repr`/`traceback`
    fields, which people paste into bug reports. It is deliberately NOT part of
    `redact()`: error messages name paths the person (or the agent driving the CLI)
    must open or pass back as an argument, and `~` inside quotes is not expanded by a
    shell nor understood by a file reader. Both the raw and the JSON-escaped form of
    the prefix are replaced, so it also works on an already serialized line on Windows —
    escaped both ways: `ensure_ascii=True` (`caf\\u00e9`) and `ensure_ascii=False` (the way
    the diagnostics line is written: only the backslashes escaped).
    """
    value = str(text)
    try:
        home = str(Path.home())
    except RuntimeError:
        # No HOME/USERPROFILE to resolve: nothing to scrub.
        return value
    if home in ("", "/", "\\"):
        return value
    # As written, resolved (a linked HOME) and without `/private`, in every encoding.
    homes = _paths.with_linked({home, os.path.realpath(home)})
    windows = re.match(r"[A-Za-z]:[\\/]", home) is not None  # a Windows home ignores case on any system
    return _paths.replace_spellings(value, homes, "~", ignore_case=windows)


_URL_PATTERN = re.compile(r'https?://[^\s"<>]*')
_HOST_CHAR = re.compile(r"[A-Za-z0-9]")


def _omit_url(match):
    """A real URL becomes "[URL omitted]"; the form cited in a text of our own stays.

    "https://…", "https://," or "https://<host>" have no host at all (no letter or
    digit before the first `/`): they are examples in help text, not data from the caller."""
    url = match.group(0)
    host = url.split("://", 1)[1].split("/", 1)[0]
    return url if _HOST_CHAR.search(host) is None else "[URL omitted]"


REDACT_LIMIT = 1200


def redact(text, limit: int | None = REDACT_LIMIT):
    """Strip provider keys, secret-shaped headers/query values and URLs.

    Idempotent (running it twice yields the same string) and never raises — every
    step is a plain string replace/regex substitution over `str(text)`. Safe for
    user-facing messages: paths are left intact (see `scrub_home` for why). The result
    keeps the first `limit` characters; `limit=None` keeps everything.
    """
    value = _tokens.hide(text)  # keys by shape first: a URL around a key block must not hide its first line
    for key in ("PEXELS_API_KEY", "PIXABAY_API_KEY", "YOUTUBE_API_KEY"):
        secret = os.getenv(key)
        if secret:
            value = value.replace(secret, "[REDACTED]")
    value = _HEADER_PATTERN.sub(lambda m: f"{m.group(1)}: [REDACTED]", value)
    value = _BEARER_PATTERN.sub(lambda m: f"{m.group(1)} [REDACTED]", value)
    value = _tokens.hide_labelled(value)
    value = _URL_PATTERN.sub(_omit_url, value)  # last: every credential is out before the URLs go
    return value if limit is None else value[:limit]


# Pair `'key': 'value'` (dict repr) or `"key": "value"` (JSON), with the value in single or
# double quotes (and `b'…'` for bytes). Each side of the value's alternation excludes what the
# other one starts with (a backslash): no nested backtracking, linear on hostile input.
_QUOTED_PAIR_PATTERN = re.compile(
    r"""(?P<key>(?P<kq>["'])(?P<name>[A-Za-z0-9_.-]{1,80})(?P=kq))(?P<sep>\s*:\s*)b?"""
    r"""(?P<value>'(?:[^'\\\r\n]|\\.)*'|"(?:[^"\\\r\n]|\\.)*")"""
)


def _redact_quoted_pair(match):
    if not secret_name(match["name"]):
        return match.group(0)
    quote = match["value"][0]
    return f"{match['key']}{match['sep']}{quote}[REDACTED]{quote}"


def redact_quoted_pairs(text):
    """`text` with the value of every quoted pair whose key looks secret (`secret_name`) as `[REDACTED]`.

    For a dict `repr` or JSON (`{'access_token': '…'}`): no `=` nor header name in front of the value. The
    braces, quotes and other keys stay. Idempotent and never raises."""
    return _QUOTED_PAIR_PATTERN.sub(_redact_quoted_pair, str(text))
