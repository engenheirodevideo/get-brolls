"""References (`ref`): one parser and one formatter for every ref that enters or leaves the core.

Valid ones are the catalog ref `cat:<engine>/<type>/<id>@<version>` (a recipe is
`cat:getbrolls/recipe/<owner>.<slug>@<N>`) and the local refs `asset:<type>:<name>`,
`handoff:<bridge>/<NNN>`, `seg:<id>` and `media:<id>`. The other local ones (`scene:`,
`beat:`…) already have a reserved name and are refused with a clear message.

Encoding of `id` and `version`: the text is normalized to NFC and each `%` `:` `/`
`\\` `@` `#` `?`, every space (`str.isspace()`), C0/C1 control and DEL becomes `%XX` (UTF-8
bytes, uppercase hexadecimal). The rest, including accents and non-Latin letters, stays
literal. On reading, lowercase `%xx` is accepted; a literal reserved character is an error.

A leaf on import: only stdlib and the slug rule of the script frontmatter. The component
name (`assets.valid_name`) and the bridge name (`sdk.names.NAME_RE`) only come in during the
check, through a late import.
"""

import re
import unicodedata
from dataclasses import dataclass

from .roteiro_frontmatter import SLUG_MAX, SLUG_RE, fold

LOCAL_KINDS = (
    "scene", "beat", "candidate", "clip", "aroll", "asset", "export", "doc", "task", "handoff", "seg", "media",
)  # fmt: skip
# The local refs that already work; the others have the name reserved and refuse with the list of these.
ACCEPTED_LOCAL = ("asset", "handoff", "seg", "media")
CATALOG = "cat"
MAX_REF = 512
MAX_VALUE = 200
RECIPE_ENGINE = "getbrolls"
RECIPE_TYPE = "recipe"
# Owner of the recipes in the personal folder (`pessoal.<slug>`); `client add` never accepts this slug.
PERSONAL_OWNER = "pessoal"

_RESERVED = frozenset("%:/\\@#?")
_NAME_RE = re.compile(r"[a-z][a-z0-9_-]{0,31}")
_PCT_RE = re.compile(r"%[0-9A-Fa-f]{2}")
_CATALOG_PARTS = 3  # engine, type, id
_RECIPE_PIECES = 2  # owner and slug
_VERSION_NUMBER_RE = re.compile(r"[1-9][0-9]{0,8}")
_VERSION_MAX = 999_999_999  # the highest that `_VERSION_NUMBER_RE` accepts
_HANDOFF_NUMBER_RE = re.compile(r"[0-9]{3,9}")
_SEG_RE = re.compile(r"seg_[0-9a-f]{10}")
_MEDIA_RE = re.compile(r"[0-9a-f]{16}")
_SHAPE = "use type:value or cat:engine/type/id@version"
_LATER = (
    'the ref "{kind}:" is not accepted yet; accepted: cat:engine/type/id@version, asset:, handoff:, seg: and media:'
)
_RECIPE_SHAPE = "use <slug>[@N], <owner>.<slug>[@N] or cat:getbrolls/recipe/<owner>.<slug>@<N>"
_ECHO_MAX = 80


@dataclass(frozen=True)
class Ref:
    """Ref already decoded: `kind` is `cat` or one of `LOCAL_KINDS` (only those in `ACCEPTED_LOCAL` are accepted)."""

    kind: str
    parts: tuple[str, ...]  # cat = (engine, type, id), decoded values
    version: str | None = None  # only in `cat`


def _needs_escape(char):
    # `Cc` is exactly C0 (U+0000–U+001F), DEL and C1 (U+007F–U+009F).
    return char in _RESERVED or char.isspace() or unicodedata.category(char) == "Cc"


def encode(value: str) -> str:
    """`value` in NFC with the reserved characters, spaces and controls as uppercase `%XX`."""
    text = unicodedata.normalize("NFC", value)
    return "".join(
        "".join(f"%{byte:02X}" for byte in char.encode("utf-8")) if _needs_escape(char) else char for char in text
    )


def decode(text: str) -> str:
    """Inverse of `encode`; `ValueError` with the reason for an invalid `%XX` or a literal reserved character."""
    out = bytearray()
    index = 0
    while index < len(text):
        char = text[index]
        if char == "%":
            if not _PCT_RE.match(text, index):
                raise ValueError("a %XX sequence is not valid")
            out.append(int(text[index + 1 : index + 3], 16))
            index += 3
            continue
        if _needs_escape(char):
            shown = char if char.isprintable() and not char.isspace() else f"U+{ord(char):04X}"
            raise ValueError(f'"{shown}" must be written as %XX')
        out.extend(char.encode("utf-8"))
        index += 1
    try:
        decoded = out.decode("utf-8")
    except UnicodeDecodeError:
        raise ValueError("a %XX sequence is not valid") from None
    return unicodedata.normalize("NFC", decoded)


def _echo(text):
    shown = str(text)
    return shown if len(shown) <= _ECHO_MAX else shown[: _ECHO_MAX - 1] + "…"


def _invalid(text, reason):
    return ValueError(f'The reference "{_echo(text)}" is not valid: {reason}.')


def _check_value(value, label):
    """Reason why a decoded id or version is not valid; `None` when it is."""
    if not value:
        return "empty value"
    if len(value) > MAX_VALUE:
        return f"{label} has more than {MAX_VALUE} characters"
    return None


def _check_catalog(engine, tipo, ident, version):
    for label, name in (("engine", engine), ("type", tipo)):
        if not isinstance(name, str) or not _NAME_RE.fullmatch(name):
            return f'{label} "{_echo(name)}" must have 1 to 32 characters a-z, 0-9, _ or -, starting with a letter'
    for label, value in (("id", ident), ("version", version)):
        if not isinstance(value, str):
            return f"{label} must be text"
        problem = _check_value(value, label)
        if problem:
            return problem
    return None


def _split_local(kind, body):
    """The still encoded pieces of the body of a local ref; `ValueError` with the reason."""
    if kind == "asset":
        tipo, colon, name = body.partition(":")
        if not colon:
            raise ValueError("use asset:<type>:<name>")
        return tipo, name
    if kind == "handoff":
        env, slash, number = body.partition("/")
        if not slash:
            raise ValueError("use handoff:<bridge>/<NNN>")
        return env, number
    return (body,)


def _local_problem(kind, parts):  # noqa: PLR0911 - one return per ref kind rule
    # pylint: disable=too-many-return-statements  # one return per ref kind rule
    """Reason why a decoded local ref breaks the rule of its type; `None` when it is valid."""
    from .assets import valid_name  # late import: assets pulls in roteiro; this module stays a leaf on import
    from .sdk.names import NAME_RE  # late import: the sdk package loads the registry

    expected = 2 if kind in ("asset", "handoff") else 1
    if len(parts) != expected or not all(isinstance(part, str) and part for part in parts):
        return "empty value"
    if kind == "asset":
        tipo, name = parts
        if not _NAME_RE.fullmatch(tipo):
            return f'type "{_echo(tipo)}" must have 1 to 32 characters a-z, 0-9, _ or -, starting with a letter'
        if name != name.strip() or not valid_name(name):
            return "the component name uses letters, numbers, spaces, - or _, up to 80 characters"
        return None
    if kind == "handoff":
        env, number = parts
        if not NAME_RE.fullmatch(env):
            return f'bridge "{_echo(env)}" must have 2 to 32 characters a-z, 0-9 and _, starting with a letter'
        if not _HANDOFF_NUMBER_RE.fullmatch(number):
            return "the hand-off number has 3 to 9 digits (example: 003)"
        return None
    pattern, example = (_SEG_RE, "seg_3f9a1c2b7d") if kind == "seg" else (_MEDIA_RE, "0123456789abcdef")
    return None if pattern.fullmatch(parts[0]) else f"the id has the form {example}"


def _parse_local(text, kind, body):
    try:
        parts = tuple(decode(piece) for piece in _split_local(kind, body))
    except ValueError as exc:
        raise _invalid(text, str(exc)) from None
    problem = _local_problem(kind, parts)
    if problem:
        raise _invalid(text, problem)
    return Ref(kind, parts)


def parse(text: str) -> Ref:
    """The ref of `text`, decoded; `ValueError` (`The reference "<ref>" is not valid: <reason>.`)."""
    if not isinstance(text, str):
        raise _invalid(text, _SHAPE)
    if len(text) > MAX_REF:
        raise _invalid(text, f"it has more than {MAX_REF} characters")
    kind, colon, body = text.partition(":")
    if not colon or not kind:
        raise _invalid(text, _SHAPE)
    if kind in ACCEPTED_LOCAL:
        return _parse_local(text, kind, body)
    if kind in LOCAL_KINDS:
        raise _invalid(text, _LATER.format(kind=kind))
    if kind != CATALOG:
        raise _invalid(text, f'type "{_echo(kind)}" does not exist')
    pieces = body.split("/")
    if len(pieces) != _CATALOG_PARTS or pieces[2].count("@") != 1:
        raise _invalid(text, _SHAPE)
    engine, tipo, tail = pieces
    raw_ident, _, raw_version = tail.partition("@")
    try:
        ident, version = decode(raw_ident), decode(raw_version)
    except ValueError as exc:
        raise _invalid(text, str(exc)) from None
    problem = _check_catalog(engine, tipo, ident, version)
    if problem:
        raise _invalid(text, problem)
    return Ref(CATALOG, (engine, tipo, ident), version)


def format_ref(ref: Ref) -> str:
    """Canonical text of `ref`; `ValueError` when it is not a valid ref."""
    if ref.kind in ACCEPTED_LOCAL:
        parts = tuple(unicodedata.normalize("NFC", part) if isinstance(part, str) else part for part in ref.parts)
        problem = _local_problem(ref.kind, parts)
        if problem:
            raise _invalid(f"{ref.kind}:", problem)
        if ref.kind == "asset":
            return f"asset:{parts[0]}:{encode(parts[1])}"
        if ref.kind == "handoff":
            return f"handoff:{parts[0]}/{parts[1]}"
        return f"{ref.kind}:{parts[0]}"
    if ref.kind in LOCAL_KINDS:
        raise _invalid(f"{ref.kind}:", _LATER.format(kind=ref.kind))
    if ref.kind != CATALOG or len(ref.parts) != _CATALOG_PARTS:
        raise _invalid(f"{ref.kind}:", _SHAPE)
    engine, tipo, ident = ref.parts
    ident = unicodedata.normalize("NFC", ident) if isinstance(ident, str) else ident
    version = unicodedata.normalize("NFC", ref.version) if isinstance(ref.version, str) else ref.version
    problem = _check_catalog(engine, tipo, ident, version)
    shown = f"cat:{engine}/{tipo}/…"
    if problem:
        raise _invalid(shown, problem)
    # `_check_catalog` already made sure both are text; `str()` only tells pyright the type.
    text = f"{CATALOG}:{engine}/{tipo}/{encode(str(ident))}@{encode(str(version))}"
    if len(text) > MAX_REF:
        raise _invalid(shown, f"it has more than {MAX_REF} characters")
    return text


def canonical(text: str) -> str:
    """`format_ref(parse(text))`: the same ref, in the canonical spelling."""
    return format_ref(parse(text))


def catalog_ref(engine: str, tipo: str, ident: str, version: str) -> str:
    """Canonical ref `cat:<engine>/<type>/<id>@<version>`, with id and version encoded."""
    return format_ref(Ref(CATALOG, (engine, tipo, ident), version))


def same(a: str, b: str) -> bool:
    """Are both refs the same? `asset` compares type and folded name (`Logo` = `logo`); the rest, the canonical form."""
    left, right = parse(a), parse(b)
    if left.kind == right.kind == "asset":
        return left.parts[0] == right.parts[0] and fold(left.parts[1]) == fold(right.parts[1])
    return format_ref(left) == format_ref(right)


def _recipe_problem(owner, slug, number):
    """Reason why the owner, slug or version of a recipe breaks the rule; a `None` owner or version is not checked."""
    for label, value in (("owner", owner), ("slug", slug)):
        if value is None and label == "owner":
            continue
        if not isinstance(value, str) or len(value) > SLUG_MAX or not SLUG_RE.fullmatch(value):
            return (
                f"the {label} of the recipe must be a slug: lowercase letters, numbers and -, "
                f"up to {SLUG_MAX} characters"
            )
    if number is not None and (type(number) is not int or not 1 <= number <= _VERSION_MAX):
        return f"the version of the recipe must be a whole number from 1 to {_VERSION_MAX}"
    return None


def recipe_ref(owner: str, slug: str, number: int) -> str:
    """`cat:getbrolls/recipe/<owner>.<slug>@<n>`; `ValueError` when owner, slug or version breaks the rule."""
    if owner is None:
        raise _invalid("cat:getbrolls/recipe/…", "the owner is missing: the canonical ref has <owner>.<slug>")
    if number is None:
        raise _invalid("cat:getbrolls/recipe/…", "the version is missing: the canonical ref has @<N>")
    problem = _recipe_problem(owner, slug, number)
    if problem:
        raise _invalid(f"cat:{RECIPE_ENGINE}/{RECIPE_TYPE}/{_echo(owner)}.{_echo(slug)}@{number}", problem)
    return catalog_ref(RECIPE_ENGINE, RECIPE_TYPE, f"{owner}.{slug}", str(number))


def recipe_parts(text: str) -> tuple[str | None, str, int | None]:
    """`(owner or None, slug, version or None)` of `<slug>[@N]`, `<owner>.<slug>[@N]` or of the canonical ref.

    Without an owner, the caller uses the client of the project; without `@N`, the version it chooses. The canonical
    ref is checked after decoding (SPEC2 §2): `%2E` counts as the dot between owner and slug
    (`a%2Ex` is `a.x`), but `%2F` never becomes a piece of a path, because owner and slug go through the
    slug rule.
    """
    if not isinstance(text, str) or not text or len(text) > MAX_REF:
        raise _invalid(text, _RECIPE_SHAPE)
    if ":" in text:
        ref = parse(text)
        if ref.kind != CATALOG or ref.parts[:2] != (RECIPE_ENGINE, RECIPE_TYPE):
            raise _invalid(text, f"a recipe is cat:{RECIPE_ENGINE}/{RECIPE_TYPE}/<owner>.<slug>@<version>")
        ident, raw_number = ref.parts[2], ref.version or ""
        if "." not in ident:
            raise _invalid(
                text, f"the canonical ref includes the owner: cat:{RECIPE_ENGINE}/{RECIPE_TYPE}/<owner>.<slug>@<N>"
            )
    else:
        ident, at, raw_number = text.partition("@")
        if at and not raw_number:
            raise _invalid(text, _RECIPE_SHAPE)
    if raw_number and not _VERSION_NUMBER_RE.fullmatch(raw_number):
        raise _invalid(text, "the version of the recipe must be a whole number of 1 or more")
    pieces = ident.split(".")
    if len(pieces) > _RECIPE_PIECES:
        raise _invalid(text, "a recipe has at most one dot, between the owner and the slug")
    owner, slug = (None, pieces[0]) if len(pieces) == 1 else (pieces[0], pieces[1])
    number = int(raw_number) if raw_number else None
    problem = _recipe_problem(owner, slug, number)
    if problem:
        raise _invalid(text, problem)
    return owner, slug, number
