"""Credentials by their shape: the single source of the secret shapes, for `runtime.redact` and for `event=op`
(`effects`), to catch what nobody put in an `api_key=` or in a header.

Each shape starts with a prefix that the provider documents: `sk-…` keys (OpenAI, Anthropic, DeepSeek), Stripe
(`sk_live_`, `rk_test_`, `whsec_`…), GitHub (`ghp_`, `github_pat_`), GitLab (`glpat-`), Slack (`xoxb-`,
`xapp-`), Google (`AIza`, `ya29.`, `GOCSPX-`), Hugging Face (`hf_`), npm (`npm_`), PyPI (`pypi-`), Twilio
(`SK` + 32 hex), SendGrid (`SG.`), Mailgun (`key-` + 32 hex), DigitalOcean (`dop_v1_`), Shopify (`shpat_`),
AWS (`AKIA…`), JWT, the bot token of Discord and of Telegram, the `AccountKey=` of Azure, `PRIVATE KEY` blocks
and others. Recall only: each shape is a prefix plus a minimum length, with no precision exception at all (no
"looks like a word" and no boundary on the left or on the right), so a name like `sk-learn-pipeline-…`,
`xoxo-…` or `AKIAPRESSRELEASE` also comes out as `[REDACTED]`: redacting a word is acceptable, leaking a key is not.
Every pattern is linear: nothing nested, and the JWT is searched per segment (`_jwt`).
"""

import re

REDACTED = "[REDACTED]"

# The rest of a key whose own part has a fixed length: anything glued to it goes with it (recall first), so a
# key is never cut short and nothing of it is left (`AKIA…EXAMPLEsecret` goes whole).
_REST = r"[A-Za-z0-9_-]*"
_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----(?:(?!-----END )[\s\S]){0,20000}"
    r"(?:-----END [A-Z0-9 ]{0,40}PRIVATE KEY-----)?"
)
# `(prefixes, shape)`: the prefixes are what `event=op` looks for (`secret_shaped`); the shape, what comes out as
# `[REDACTED]`. No prefix: a shape whose start is too common to mark a target on its own (`SK`, `key-`) or that
# has no fixed start (the token of Discord and of Telegram). No shape asks for a boundary on the left: a key glued
# to the text in front of it (`keyghp_…`) goes too.
SHAPES = (
    (("ghp_", "gho_", "ghu_", "ghs_", "ghr_"), r"gh[pousr]_[A-Za-z0-9]{20,}"),
    (("github_pat_",), r"github_pat_[A-Za-z0-9_]{20,}"),
    (
        ("glpat-", "gldt-", "glrt-", "glptt-", "glft-", "glcbt-", "glsoat-"),
        r"gl(?:pat|dt|rt|ptt|ft|cbt|soat)-[A-Za-z0-9_-]{20,}",
    ),
    (("glsa_",), r"glsa_[A-Za-z0-9_]{32,}"),
    (("sk-",), r"sk-[A-Za-z0-9_-]{20,}"),
    (("xoxa-", "xoxb-", "xoxe", "xoxp-", "xoxr-", "xoxs-"), r"xox[a-z]-[A-Za-z0-9_-]{6,}"),
    (("xapp-",), r"xapp-[A-Za-z0-9_-]{10,}"),
    (
        ("akia", "asia", "agpa", "aida", "aroa", "anpa", "anva", "aipa", "abia", "acca"),
        r"(?:AKIA|ASIA|AGPA|AIDA|AROA|ANPA|ANVA|AIPA|ABIA|ACCA)[A-Za-z0-9]{16}" + _REST,
    ),
    (
        ("sk_live_", "sk_test_", "rk_live_", "rk_test_", "pk_live_", "pk_test_"),
        r"(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{10,}",
    ),
    (("whsec_",), r"whsec_[A-Za-z0-9+/=]{20,}"),
    (("aiza",), r"AIza[0-9A-Za-z_-]{35}" + _REST),
    (("ya29.",), r"ya29\.[0-9A-Za-z_-]{20,}"),
    (("gocspx-",), r"GOCSPX-[A-Za-z0-9_-]{20,}"),
    (("hf_",), r"hf_[A-Za-z0-9]{30,}"),
    (("npm_",), r"npm_[A-Za-z0-9]{36}" + _REST),
    (("pypi-",), r"pypi-[A-Za-z0-9_-]{50,}"),
    ((), r"SK[0-9a-fA-F]{32}" + _REST),  # Twilio
    (("sg.",), r"SG\.[A-Za-z0-9_-]{16,}\.[A-Za-z0-9_-]{16,}"),
    ((), r"key-[0-9a-f]{32}" + _REST),  # Mailgun
    (("dop_v1_", "doo_v1_", "dor_v1_"), r"do[por]_v1_[a-f0-9]{64}" + _REST),
    (("shpat_", "shpss_", "shpca_", "shppa_"), r"shp(?:at|ss|ca|pa)_[a-fA-F0-9]{32}" + _REST),
    (("gsk_",), r"gsk_[A-Za-z0-9]{40,}"),
    (("pplx-",), r"pplx-[A-Za-z0-9]{40,}"),
    (("xai-",), r"xai-[A-Za-z0-9]{40,}"),
    (("lin_api_",), r"lin_api_[A-Za-z0-9]{32,}"),
    (("ntn_",), r"ntn_[A-Za-z0-9]{40,}"),
    ((), r"secret_[A-Za-z0-9]{40,}"),  # Notion
    (("pmak-",), r"PMAK-[a-f0-9]{24}-[a-f0-9]{30,}"),
    ((), r"dapi[a-f0-9]{32}" + _REST),  # Databricks
    (("sq0atp-", "sq0csp-"), r"sq0(?:atp|csp)-[A-Za-z0-9_-]{22,}"),
    (("age-secret-key-",), r"AGE-SECRET-KEY-1[0-9A-Z]{50,}"),
    ((), r"[MNO][A-Za-z0-9_-]{23,27}\.[A-Za-z0-9_-]{6,7}\.[A-Za-z0-9_-]{27,40}" + _REST),  # Discord bot
    ((), r"\d{8,10}:[A-Za-z0-9_-]{35}" + _REST),  # Telegram bot
)
_SHAPES = re.compile("|".join(f"(?:{pair[1]})" for pair in SHAPES))
# A JWT: `eyJ` and 8 or more key characters, then two more dotted parts (2 or more, then the signature: any
# length, even none: an unsigned token ends with its last dot). Searched per
# segment of a whole dotted run (`_jwt`): a pattern that could start at every `eyJ` of a long run would rescan
# the run from each of them.
_DOTTED = re.compile(r"(?<![A-Za-z0-9_.-])[A-Za-z0-9_.-]*eyJ[A-Za-z0-9_.-]*")
_JWT_MIN = (8, 2, 0)
# The key of an Azure connection string (`AccountKey=…;`, `SharedAccessKey=…`): only the value goes.
_AZURE_KEY = re.compile(r"((?:Account|SharedAccess)Key=)[A-Za-z0-9+/=]{20,}")
# A DSN or URL with its credentials in it (`mongodb+srv://user:pass@host`, `redis://:pass@host`, any scheme):
# the whole user part goes, the host stays. `http(s)` URLs go whole later; this is for the rest. Every class is
# bounded and none of them takes a `/`, so each start looks no further than 256 characters of its own authority.
# The user stops at the first `:` (no class overlaps the `:` that follows it), so there is nothing to backtrack
# but the password's own `@`. The password may hold spaces (`user:pa ss@host`): it goes up to the LAST `@` of
# the line within the bound.
_DSN = re.compile(r"(?<![A-Za-z0-9+.-])([A-Za-z][A-Za-z0-9+.-]{0,30}://)[^\s/@:'\"<>]{0,256}:[^\r\n/'\"<>]{1,256}@")
# Any identifier ENDING in one of these keywords (`access_token`, `api_key`, `apikey`, `client_secret`,
# `X-Amz-Signature`, `X-Amz-Credential`), plus credential-shaped names that don't (`Key-Pair-Id`), then `=` and a
# value. A full URL is already wiped out whole by the `https?://` pass of `runtime.redact`. No nested quantifiers.
# The value after the `=`/`:`: a quoted one whole, spaces and all (bounded: an unclosed quote must not rescan the
# line from every start), an unclosed quote to the end of its line, or up to a blank, `&` or quote. A value already
# redacted is taken as it is: a second pass leaves what follows it (`, y`) alone.
_VALUE = r"(?:\[REDACTED\]|\"[^\"\r\n]{0,500}\"|'[^'\r\n]{0,500}'|[\"'][^\r\n]*|[^&\s\"'<>]+)"
# Only the keyword is matched, never the name in front of it: a prefix scan (`[A-Za-z0-9_.-]{0,40}`) would try
# 40 steps from every position of a long run of `-`. The keyword must be a whole segment of the name (it cannot
# follow a letter or digit: `monkey=` and `turkey=` are not secrets); what comes before it stays as it is.
_QUERY_SECRET = re.compile(
    r"(?i)(?<![A-Za-z0-9])"
    r"(api[_-]?key|access_?token|key|token|secret|signature|sig|policy|credential|password|passwd|pwd|senha"
    r"|Key-Pair-Id)"
    r"\s*=\s*" + _VALUE
)
# `Token: abc`, `api-key: abc`, `password: 'a b'`: the same names with a colon, for the few that read as a label
# there (`key:`, `policy:` and `signature:` read as prose, so they stay `=` only). A colon is also prose
# (`the token: is required`, `unexpected token: foo`): an unquoted `token`/`api-key` value goes only when it looks
# like a credential (`_looks_secret`); a quoted or already redacted one always goes. A password is short and
# plain (`senha: abc123`), so for the names of `_PASSWORDS` the next word always goes, whatever it looks like,
# except a lowercase word of `_PROSE` (`password: required`).
_LABEL = re.compile(r"(?i)(?<![A-Za-z0-9])(api[_-]?key|token|secret|password|passwd|pwd|senha)\s*:\s*" + _VALUE)
_PASSWORDS = frozenset({"password", "passwd", "pwd", "senha", "secret"})
_PROSE = frozenset(
    {"is", "required", "invalid", "missing", "expired", "empty", "wrong", "incorrect", "absent", "not"}
    | {"must", "cannot", "never", "should", "use", "expected"}
    | {"obrigatória", "obrigatório", "inválida", "inválido", "incorreta", "vazia", "vazio", "não", "ausente", "expirou"}
)
_SECRET_MIN = 8
PREFIXES = tuple(sorted({prefix for pair in SHAPES for prefix in pair[0]} | {"eyj"}))


def _jwt(found):
    """The dotted run `found` with everything from the first `eyJ` that opens a JWT to the end replaced with
    `[REDACTED]`: each segment is looked at once (its first `eyJ` is enough: a later one would have fewer
    characters after it)."""
    run = found.group(0)
    parts = run.split(".")
    offset = 0
    for index, part in enumerate(parts):
        start = part.find("eyJ")
        rest = parts[index + 1 : index + 3]
        if (
            start >= 0
            and len(part) - start - 3 >= _JWT_MIN[0]
            and len(rest) == len(_JWT_MIN) - 1
            and all(len(piece) >= size for piece, size in zip(rest, _JWT_MIN[1:], strict=True))
        ):
            return run[: offset + start] + REDACTED
        offset += len(part) + 1
    return run


def hide(text) -> str:
    """`text` with each credential found by its shape replaced with `[REDACTED]`."""
    value = _PRIVATE_KEY.sub(REDACTED, str(text))
    value = _DOTTED.sub(_jwt, value)
    value = _SHAPES.sub(REDACTED, value)
    value = _AZURE_KEY.sub(lambda found: found.group(1) + REDACTED, value)
    return _DSN.sub(lambda found: f"{found.group(1)}{REDACTED}@", value)


def hide_labelled(text) -> str:
    """`text` with the value of each secret name (`token=…`, `passwd: …`, `password="a b"`) replaced."""
    value = _QUERY_SECRET.sub(lambda found: f"{found.group(1)}={REDACTED}", str(text))
    return _LABEL.sub(_label, value)


def _looks_secret(value) -> bool:
    """`value`, the unquoted word after a `name:`, can be a credential: 8 characters or more, no blank, and not a
    flag (`--token`), a path (`/x`, `~/x`) or a tag (`<x>`)."""
    return len(value) >= _SECRET_MIN and value[0] not in "-/~<" and not any(char.isspace() for char in value)


def _is_prose(value) -> bool:
    """`value`, the word after a `password:`, is a lowercase word of `_PROSE` (`required`, `não`), with or without
    the punctuation that ends a sentence."""
    word = value.split(maxsplit=1)[0].rstrip(".,;)")
    return word in _PROSE


def _label(found):
    """The `name: value` of `_LABEL` with its value redacted, or as it was when the value is prose."""
    value = found.string[found.end(1) : found.end()].lstrip().removeprefix(":").lstrip()
    if value[0] not in "\"'" and value != REDACTED:
        prose = _is_prose(value) if found.group(1).lower() in _PASSWORDS else not _looks_secret(value)
        if prose:
            return found.group(0)
    return f"{found.group(1)}: {REDACTED}"


_PREFIX_SEARCH = re.compile(r"(?i)(?:^|[^a-z0-9])(?:" + "|".join(re.escape(prefix) for prefix in PREFIXES) + ")")


def secret_shaped(text) -> bool:
    """`text` looks like a credential: it starts (or has a word that starts) with a prefix of `SHAPES`, or some
    shape in it would be redacted. This is what makes `event=op` show only the hash of a target."""
    value = str(text)
    return _PREFIX_SEARCH.search(value) is not None or hide(value) != value
