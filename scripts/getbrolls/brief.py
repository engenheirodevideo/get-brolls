"""The user's editorial brief: Markdown with a single JSON block, validated by hand.

Same contract as `rules.py`: no YAML, no code execution, errors in English
that say what to do. The brief describes the video and the beats; each beat becomes a
ready command (`search`/`resolve`/`preview`) and is tied to the candidate by `--shot`.
"""

import re
import unicodedata
from pathlib import Path

from . import _paths, brief_source, vocab
from .brief_source import BEAT_ID_RE, load_brief
from .config import env_is_set
from .limits import MAX_HINT_S, MIN_HINT_S
from .sdk import schemas

# Re-export: code that already imported from here (`from .brief import brief_path`, `brief.load_brief`
# etc.) keeps working; the body of this module does not use them (they live in `brief_source`, the
# leaf that `sdk.contracts` reads without opening the cycle `brief <-> sdk.contracts` again).
brief_path = brief_source.brief_path
json_block_spans = brief_source.json_block_spans
read_json_block = brief_source.read_json_block
read_utf8 = brief_source.read_utf8
retired_beat_ids = brief_source.retired_beat_ids

FORMATS = vocab.FORMATS
INTENTS = vocab.MATCH_KINDS
POSTURES = ("per_item_evidence", "user_declaration")

# Word limit of the suggested query, the same as in `search`: a video source matches by
# word, and the `target` is written for people to read, not for the API to search.
QUERY_MAX_TOKENS = 6


def _registry():
    from .sdk.registry import get_registry

    return get_registry()


def sources():
    """Sources accepted in allowed_sources: built-ins and enabled plugins, in registry order."""
    return _registry().provider_names()


def searchable():
    """Sources with search enabled, among the ones loaded in the SDK registry."""
    reg = _registry()
    return tuple(
        n
        for n in reg.provider_names()
        if reg.provider(n).capabilities.search  # type: ignore[union-attr] - name came from provider_names()
    )


def stock_sources():
    """Sources of illustrative search (stock libraries of generic images/videos), among the ones that load."""
    reg = _registry()
    return tuple(
        n
        for n in searchable()
        if reg.provider(n).capabilities.match_kind == "illustrative"  # type: ignore[union-attr]
    )


def still_sources():
    """Search sources that deliver a still image, among the ones that load."""
    reg = _registry()
    return tuple(
        n
        for n in searchable()
        if "image" in reg.provider(n).capabilities.media_kinds  # type: ignore[union-attr] - name from searchable()
    )


# The `target` talks about a still frame, not about a video: the search has to ask for an image. No English word
# holds one of these, so they also count inside another word (`fotos`, `fotográfico`).
STILL_WORDS = ("foto", "fotografia", "imagem", "captura de tela", "screenshot", "retrato")
# `print` and `still` are nouns for it in Portuguese, but English has them inside other words (footprints, distillery)
# and uses `still` as an adverb (man still walking): `print` counts as a whole word and `still` only as a noun, which
# it always is next to a Portuguese word (`still em preto e branco`, `pode ser still`).
_PRINT_OR_STILL = re.compile(
    r"\bprint(?:s|screens?|ad[oa]s?)?\b"
    r"|\bstills\b"
    r"|\bstill (?:of|from|frames?|shots?|life)\b"
    r"|\b(?:a|one) still (?:with|showing|in|on|is|works|would|will)\b"
    r"|(?:^|\b(?:a|one|the|film|movie|video|production|product|press|frame) )still(?=$| ?[^\w\s,]| do\b)"
    r"|\b(?:um|o|no|este|esse|cada|de|em|ser|usar) still\b"
    r"|\bstill (?:\w+(?:[oe]|al) )?(?:de|da|das|dos|em|com|na|para|sem|sobre|mostrando)\b"
    r"|\bstill \w{3,}(?:o|al) do\b",
    re.MULTILINE,
)
# The English nouns count only as whole words (`imagens` and `photoshop` hold one of them), and not when the phrase
# is about footage: a motion picture, picture in picture, a photo shoot, a portrait video.
STILL_NOUNS = ("photo", "photograph", "image", "picture", "portrait", "screen shot", "screen grab", "screen capture")
_STILL_NOUN = re.compile(
    r"(?<!motion )(?<!moving )(?<!picture in )(?<!picture-in-)\b(?:" + "|".join(STILL_NOUNS) + r")s?\b"
    r"(?!-)(?! in picture\b)(?! (?:shoot|session|video|clip|footage|format|mode|orientation|frame|booth|studio|album"
    r"|stabili[sz]er|stabili[sz]ation|sensor|editor|editing|photographer|painter)s?\b)"
)
# A photo that somebody makes on screen (`a tourist taking a photo`, `posing for a portrait`), holds or looks at is part
# of an action, and does not ask for a still image. The words between the verb and the photo never cross a preposition
# (`taking off in a photo`). `Showing a photo` alone can be what the video does: it counts only with who sees it.
_NOUNS = "|".join(STILL_NOUNS)
_GAP = r"(?:(?!(?:in|on|from|of|and|with|at|by|as|for|to|near|into)\b)(?:black and white|[\w'-]+) )"
_HANDLED = (
    r"holding|holds|held|sorting|sorts|carrying|carries|hanging|hangs|pinning|tearing|tears|ripping|rips|burning|burns"
    r"|kissing|kisses|touching|touches|hugging|hugs|wiping|wipes|cleaning|cleans|framing|unpacking|packing|arranging"
    r"|organizing|browsing|browses|swiping|examining|examines|studying|studies|admiring|admires|dropping|drops|gluing"
    r"|cutting|cuts|printing|prints|developing|develops|passing|passes|signing|signs"
    r"|(?:looking|looks|staring|stares|gazing|gazes|glancing|glances|pointing|points|smiling|smiles|laughing|laughs) at"
    r"|(?:looking|looks|flipping|flips|flicking|leafing|leafs|going|goes|scrolling|scrolls|browsing|browses|swiping)"
    r" through|crying over|picking up|picks up|putting (?:up|down|away)|puts (?:up|down|away)|taking (?:down|out)"
)
_PHOTO_BEING_MADE = re.compile(
    r"\b(?:tak(?:e|es|ing)|took|shoot(?:s|ing)?|snap(?:s|ping)|captur(?:es|ing)|mak(?:es|ing)|(?:poses|posing|sits"
    r"|sitting) for) (?:(?:lots|plenty|dozens|hundreds|a lot|a couple|a series) of )?"
    rf"{_GAP}{{0,3}}(?:{_NOUNS})s?\b"
    rf"|\b(?:{_HANDLED}) {_GAP}{{0,4}}(?:{_NOUNS})s?\b"
    rf"|\bshow(?:s|ing) {_GAP}{{0,3}}(?:{_NOUNS})s?(?= (?:of (?:[\w'-]+ ){{1,3}})?to\b)"
    r"|\b(?:tirando|batendo|fazendo|posando para|segurando|organizando|folheando|pendurando|rasgando|queimando|beijando"
    r"|limpando|separando|guardando|olhando(?: para)?|vendo|passando|colando|recortando|revelando) "
    r"(?:\w+ ){0,3}(?:fotos?|fotografias?|retratos?|porta-retratos?)\b"
    r"|\bfotografando\b"
)
# `Video only` and `só vídeo` say which media the person wants, and win over a photo that the beat names elsewhere.
# `Not only video`, `photo or video only`, `the only video` and `only video if ...` say something else.
_VIDEO = r"(?:videos?|vídeos?|footage|clips?|filmage(?:m|ns))"
_CLAUSE_END = r"(?=\s*(?:$|[^\w\s](?!\d)))"
_VIDEO_ONLY = re.compile(
    r"(?<!\bnot )(?<!\bno )(?<!\bn[aã]o )(?<!\bsem )(?<!\bor )(?<!\band )(?<!\bou )(?<!\be )"
    r"(?<!\bthe )(?<!\ba )(?<!\bo )"
    rf"(?:\b{_VIDEO}[ -](?:only|apenas|somente|só)(?:{_CLAUSE_END}|(?= (?:no|not|without|please|here|sem|nada|aqui)\b))"
    r"|\b(?:only|just|strictly|só|apenas|somente|exclusivamente) "
    r"(?:(?:use|want|accept|show|em|com|usar|usem?|quero|vale|aceito) )?(?:(?:moving|live|real) )?"
    rf"{_VIDEO}\b(?! (?:if|when|unless|se|quando|or|ou|and|e)\b))",
    re.MULTILINE,
)
# A photo that the person refuses: who denies it (`no`, `avoid`, `sem`), a verb of use (`do not use`, `não quero`), an
# article, which photo, and one photo or a list of them; or the photo first, and then the refusal (`photos are not
# allowed`, `foto não serve`). Any other word between them breaks the match, so that these still ask for a photo: `no
# blurry photos`, `do not crop the photo`, `no logo in the photo`, `not only photos`, `nada além de fotos`.
_KIND = r"(?:stock|ai|ai[ -]generated|generated|old|archive|archival|generic|black[ -]and[ -]white|colou?r|product)"
_DENIED = (
    rf"(?:(?:(?:still|static|frozen|fixed|single|simple|plain|other|such|video|film|press|{_KIND}) ){{0,3}}"
    rf"(?:(?:{_NOUNS}|still|screenshot|print)s?|still (?:frames?|shots?|life)|frames)"
    r"|(?:foto(?:s|grafias?)?|image(?:m|ns)|retratos?|capturas? de telas?)"
    r"(?: (?:parad|est[aá]tic|fix|congelad|antig|ilustrativ)[ao]s?| em preto e branco| de (?:banco|arquivo))?"
    r"(?! (?:borrad|desfocad|tremid|pixelad|escur|fei)[ao]s?\b))\b"
)
_ONE = r"(?:(?:an?|the|any|more|um|uma|as?|os?|umas|uns|nenhuma?|qualquer|quaisquer|mais) ){0,2}"
_DENIED_LIST = (
    rf"{_DENIED}(?:(?:, {_ONE}{_DENIED}){{0,4}},?"
    rf"(?: ?[/&] ?| (?:or|nor|and|ou|nem|e) (?:de )?(?:any |uma? )?){_DENIED}){{0,3}}"
)
_USE = (
    r"(?:(?:us(?:es?|ed|ing|ar|em|o|ando)|want(?:ed)?|need(?:ed)?|includ(?:e|ing)|add|show|accept|take|pick|get"
    r"|(?:give|send)(?: me| us)?|bring|search for|look for|have|be|like|allow"
    r"|utiliz(?:ar|em?)|quer(?:o|emos|ia|er)?|é|são|ser|sejam?|podem?|devem?|precis(?:a|o|amos)|aceit(?:ar|a|o|e|amos)"
    r"|valem?|servem?|inclu(?:ir|a|am)|coloc(?:ar|a|o)|coloquem?"
    r"|mostr(?:ar|em?)|traz(?:er)?|tragam?|busc(?:ar|a|o)|busquem?|mand(?:ar|em?)|t[eê]m|ter|há|o uso)"
    r"(?: (?:to|de|do|of|com))? ){0,3}"
)
_REFUSED = re.compile(
    rf"(?:(?:\bnot(?! an? {_KIND} )|\bcannot|n['’]t|\b(?:do|ca|wo)nt|\bnever|\bwithout|\bzero|\bneither|\bnor|\bfree of"
    r"|\bavoid(?:ing)?|\bexclud(?:es?|ing)|\bskip(?:ping)?|\bomit(?:ting)?|\bban|\bforbid"
    r"|\bignor(?:e|ing|ar)|\binstead of|\brather than|\bother than|\b(?:anything|everything) but"
    r"|\bn[aã]o|\bsem|\bnem|\bnada de|\bnenhuma?|\bnunca|\bjamais|\bevit(?:ar?|em?|o|ando)|\bproibido"
    r"|\bdispens(?:ar?|em?|o)|\bexclu(?:ir|am?|indo)|\bdescart(?:ar|em?)"
    r"|\b(?:em vez|ao inv[eé]s|(?:no|em) lugar) d[eao]s?)"
    rf" {_USE}{_ONE}"
    # `Except a photo of the founder` asks for that one; `pelo menos` (at least) asks for them too.
    r"|(?<!\bpelo )(?<!\bao )\b(?:except(?: for)?|exceto|menos) "
    rf"|\bpref(?:er\w*|ir[oa]) (?:um )?{_VIDEO} (?:to|over|a|do que) {_ONE}"
    # In Portuguese, `no` means "in the" (`no print do site`): it denies only what is English for sure.
    r"|(?<!\bif there is )(?<!\bif there are )\bno[ -](?:(?:need (?:for|of)|use of|more) )?"
    rf"(?!(?:still|print|screenshot)\b(?! (?:{_NOUNS}|frame|shot|life|n?or\b)))"
    # `No text or images`: the photo is the last one of what the person does not want.
    r"|\b(?:no|without|sem) (?:(?!(?:only|just|but|use|want|s[oó]|apenas|somente|mas|usar|quero|fotos?"
    rf"|(?:{_NOUNS})s?)\b)[\w'-]+ ){{1,2}}(?:or|nor|ou|nem) {_ONE}"
    rf"){_DENIED_LIST}"
    rf"|(?:^|(?<=[^\w\s] )|(?<=[^\w\s]))no (?:still|screenshot)\b(?:{_CLAUSE_END}|(?= (?:please|allowed)\b))"
    # The photo first, and then the refusal.
    rf"|{_DENIED_LIST}(?:"
    r"(?:(?: (?:is|are|was|were|do|does|will|wo|would|ca|could|should|must|may)(?: not|n['’]t)"
    r"| can(?:not| not|['’]t)|(?: ?[-–,:])? (?:not|never)) (?:be )?(?:an? )?"
    r"(?:(?:allowed|accepted|acceptable|wanted|needed|necessary|welcome|permitted|work|help|fit|serve)\b"
    rf"|(?:ok|okay|fine|good|useful|usable|used|possible|options?|enough|valid)\b{_CLAUSE_END}))"
    r"| (?:is|are|é|são|est[aá]|estão) (?:forbidden|banned|prohibited|excluded|out|proibid[oa]s?)\b"
    rf"| (?:forbidden|banned|prohibited|excluded|proibid[oa]s?){_CLAUSE_END}"
    r"| (?:n[aã]o|nunca) (?:(?:servem?|valem?|funcionam?|rolam?)\b"
    rf"|(?:podem?|quero|queremos|precisam?|d[aá]|usem?|usar|aceit(?:o|a|amos)|ajudam?|entram?){_CLAUSE_END})"
    rf"|(?: ?[-–,:?])? (?:no|n[aã]o|never|nunca){_CLAUSE_END})",
    re.MULTILINE | re.IGNORECASE,
)
# Words that do not narrow any search; sending them only uses up room in the limit.
# Left out on purpose, because they do narrow some searches: `by` (CC BY), `if` (IF, a school), `about` (the About
# page) and `how` (how to).
QUERY_STOPWORDS = frozenset(
    [
        "a",
        "o",
        "as",
        "os",
        "um",
        "uma",
        "uns",
        "umas",
        "de",
        "do",
        "da",
        "dos",
        "das",
        "em",
        "no",
        "na",
        "nos",
        "nas",
        "ao",
        "aos",
        "à",
        "às",
        "pelo",
        "pela",
        "pelos",
        "pelas",
        "com",
        "sem",
        "por",
        "para",
        "que",
        "e",
        "ou",
        "mas",
        "se",
        "como",
        "onde",
        "quando",
        "sobre",
        "entre",
        "até",
        "durante",
        "um",
        "dos",
        "the",
        "of",
        "and",
        "or",
        "in",
        "on",
        "at",
        "for",
        "with",
        "a",
        "an",
        "to",
        "from",
        "without",
        "that",
        "which",
        "but",
        "where",
        "when",
        "between",
        "until",
        "during",
        "into",
    ]
)


def _text(value, field, required=True):
    if value is None and not required:
        return None
    if not isinstance(value, str) or (required and not value.strip()):
        raise ValueError(
            f'In BRIEF.md, "{field}" must be text in quotes' + ("." if not required else " and cannot be empty.")
        )
    return value


def _number(value, field, low, high, required=True):
    if value is None and not required:
        return None
    if type(value) not in (int, float) or isinstance(value, bool) or not low <= value <= high:
        raise ValueError(
            f'In BRIEF.md, "{field}" must be a number between {low} and {high}' + ("." if required else " (or null).")
        )
    return value


def _flag(value, field):
    if not isinstance(value, bool):
        raise ValueError(  # noqa: TRY004 - CLI contract: invalid data is a ValueError (INVALID_DATA)
            f'In BRIEF.md, "{field}" must be true or false.'
        )
    return value


def _choice(value, field, options):
    if value not in options:
        raise ValueError(f'In BRIEF.md, "{field}" must be ' + " or ".join(f'"{o}"' for o in options) + ".")
    return value


def _plugin_source_hint(name):
    """When `name` is from an installed plugin that is not loaded now (it failed, it is
    suspended, etc.), one more sentence that names the plugin, the status and what to do;
    otherwise, an empty string: the source really is unknown, and the message stays as it is."""
    from .sdk import loader

    row = loader.declared_by(name)
    if row is None:
        return ""
    default = (
        f"Enable it with plugins --action enable --id {row['id']}."
        if row.get("status") == "disabled"
        else "Run plugins --action list / doctor to enable the plugin again or fix it."
    )
    hint = loader.status_hint(row, default)
    return f' The source "{name}" belongs to the plugin {row["id"]}, {loader.status_phrase(row)}. {hint}'


def _sources(value, field):
    if (
        not isinstance(value, list)
        or not value
        or any(not isinstance(v, str) for v in value)
        or len(set(value)) != len(value)
    ):
        raise ValueError(
            f'In BRIEF.md, "{field}" only accepts a list of these sources, without repetition: '
            + ", ".join(sources())
            + "."
        )
    unknown = [v for v in value if v not in sources()]
    if unknown:
        raise ValueError(
            f'In BRIEF.md, "{field}" only accepts a list of these sources, without repetition: '
            + ", ".join(sources())
            + "."
            + _plugin_source_hint(unknown[0])
        )
    return list(value)


def _queries(value, field):
    if value is None:
        return []
    if not isinstance(value, list) or any(not isinstance(v, str) or not v.strip() for v in value):
        raise ValueError(f'In BRIEF.md, "{field}" must be a list of search phrases in quotes.')
    return list(value)


def _dictionary(data, field):
    value = data.get(field)
    if not isinstance(value, dict):
        raise ValueError(  # noqa: TRY004 - CLI contract: invalid data is a ValueError (INVALID_DATA)
            f'In BRIEF.md, "{field}" must be a block in braces with the keys described in docs/BRIEF.md.'
        )
    return value


def resolve_beat(defaults, beat, position):
    """The beat with its gaps filled in by the defaults of the brief; no extra field."""
    where = f"beats[{position}]"
    identifier = _text(beat.get("id"), f"{where}.id") or ""
    if not BEAT_ID_RE.fullmatch(identifier):
        raise ValueError(
            f'In BRIEF.md, the beat id "{identifier}" is not valid: use 1 to 40 characters, '
            "in lowercase letters, numbers and hyphens (it also becomes the value of --shot)."
        )
    allowed_sources = (
        _sources(beat["allowed_sources"], f"{where}.allowed_sources")
        if beat.get("allowed_sources") is not None
        else list(defaults["allowed_sources"])
    )
    stock = _flag(beat["stock"], f"{where}.stock") if beat.get("stock") is not None else defaults["stock"]
    banks = [s for s in allowed_sources if s in stock_sources()]
    if stock and not banks:
        raise ValueError(
            f'The beat "{identifier}" has "stock": true, but there is no stock library '
            "in allowed_sources. Add pexels or pixabay, or set stock to false."
        )
    if not stock and banks:
        raise ValueError(
            f'The beat "{identifier}" allows ' + " and ".join(banks) + ' with "stock": false. '
            "Set stock to true if footage from a stock library can be used, or remove every "
            "stock library from allowed_sources."
        )
    return {
        "id": identifier,
        "narration": _text(beat.get("narration"), f"{where}.narration", required=False),
        "target": _text(beat.get("target"), f"{where}.target"),
        "intent": _choice(beat.get("intent", defaults["intent"]), f"{where}.intent", INTENTS),
        "allowed_sources": allowed_sources,
        "stock": stock,
        "duration_hint_s": _number(
            beat.get("duration_hint_s", defaults["duration_hint_s"]),
            f"{where}.duration_hint_s",
            MIN_HINT_S,
            MAX_HINT_S,
            required=False,
        ),
        "queries": _queries(beat.get("queries"), f"{where}.queries"),
        "notes": _text(beat.get("notes"), f"{where}.notes", required=False),
        # Blocked beat: a fact that only the person has is missing (the company, the date, the
        # link, their own footage). It is not "no candidate yet": it is an open question, and
        # so it leaves the coverage count instead of becoming one more search.
        "blocked_reason": _text(beat.get("blocked_reason"), f"{where}.blocked_reason", required=False),
    }


def _active_beats(defaults, raw_beats, roteiro_owned):
    """Validated beats, in order, without the retired ones (`"retired": true`, written by the script sync).

    Every beat is validated (a retired id stays reserved); only the active ones come back.
    An empty list and `retired` only count when the project has a getbrolls ROTEIRO.md
    (`type: roteiro`): in that case the script is what generates the beats.
    """
    empty = 'In BRIEF.md, "beats" must be a list with at least one beat; each beat needs "id" and "target".'
    if (
        not isinstance(raw_beats, list)
        or (not raw_beats and not roteiro_owned)
        or any(not isinstance(b, dict) for b in raw_beats)
    ):
        raise ValueError(empty)
    beats, seen = [], set()
    for position, raw in enumerate(raw_beats):
        resolved = resolve_beat(defaults, raw, position)
        if resolved["id"] in seen:
            raise ValueError(
                f'The beat id "{resolved["id"]}" appears more than once in BRIEF.md. Each beat '
                "needs a unique id, because it becomes the --shot of the candidate."
            )
        seen.add(resolved["id"])
        # `retired` only exists with a getbrolls ROTEIRO.md: without it, the beat works as it always did.
        if roteiro_owned and _flag(raw.get("retired", False), f"beats[{position}].retired"):
            continue
        beats.append({"id": resolved["id"], "resolved": resolved})
    if not beats and not roteiro_owned:
        raise ValueError(empty)
    return beats


def validate_brief(data, rules=None, project=None):
    """Return (normalized brief, conflicts). Error = brief that cannot be used; conflict = warning.

    `project`: with a getbrolls ROTEIRO.md in that folder, `"beats": []` is valid (the script
    generates the beats) and a `"retired": true` beat leaves the list.
    """
    supported = schemas.version("brief")
    found = data.get("version") if isinstance(data, dict) else None
    if type(found) is not int or found < 1:
        raise ValueError(f'In BRIEF.md, "version" must be the number {supported}. Fix that line.')
    if found > supported:
        raise ValueError(
            f'BRIEF.md was written by a newer version of getbrolls ("version" {found}); update before you continue.'
        )
    video = _dictionary(data, "video")
    delivery = _dictionary(video, "delivery")
    rights = _dictionary(data, "rights")
    defaults = _dictionary(data, "defaults")
    video = {
        "title": _text(video.get("title"), "video.title"),
        "objective": _text(video.get("objective"), "video.objective"),
        "audience": _text(video.get("audience"), "video.audience", required=False),
        "delivery": {
            "format": _choice(delivery.get("format"), "video.delivery.format", FORMATS),
            "duration_s": _number(delivery.get("duration_s"), "video.delivery.duration_s", 1, 36000, required=False),
            "platform": _text(delivery.get("platform"), "video.delivery.platform", required=False),
        },
    }
    rights = {
        "posture": _choice(rights.get("posture"), "rights.posture", POSTURES),
        "stock_allowed": _flag(rights.get("stock_allowed"), "rights.stock_allowed"),
        "notes": _text(rights.get("notes"), "rights.notes", required=False),
    }
    defaults = {
        "allowed_sources": _sources(defaults.get("allowed_sources"), "defaults.allowed_sources"),
        "intent": _choice(defaults.get("intent"), "defaults.intent", INTENTS),
        "duration_hint_s": _number(defaults.get("duration_hint_s"), "defaults.duration_hint_s", MIN_HINT_S, MAX_HINT_S),
        "stock": _flag(defaults.get("stock"), "defaults.stock"),
    }
    roteiro_owned = False
    if project is not None:
        from .roteiro import is_roteiro

        roteiro_owned = is_roteiro(project)
    beats = _active_beats(defaults, data.get("beats"), roteiro_owned)
    conflicts = []
    if not rights["stock_allowed"] and any(b["resolved"]["stock"] for b in beats):
        conflicts.append(
            'The brief says "rights.stock_allowed": false, but there is a beat with "stock": true. '
            "Confirm with the person before you search a stock library."
        )
    if isinstance(rules, dict):
        target = rules.get("video_format")
        if target in FORMATS and target != video["delivery"]["format"]:
            # The message has to fit in one action: without the literal command, agents read
            # this as "the brief is invalid" and stopped the whole flow over a warning.
            conflicts.append(
                f'The brief delivers in "{video["delivery"]["format"]}" and RULES.md is set to '
                f'"{target}". It is not an error in the brief. It is a default in RULES.md that nobody '
                "has aligned yet. Fix it with one of these two, and go on: "
                f"`init-rules --format {video['delivery']['format']} --force --project PROJECT` "
                "aligns the rule with the brief (this is the case when the person named the platform), "
                f'or change "video.delivery.format" to "{target}" in BRIEF.md.'
            )
    # An unreadable or missing RULES.md is not a filled-in declaration: the posture that moves
    # responsibility to a person never passes just because there is no file to check.
    copyright_block = (rules or {}).get("copyright") or {}
    if rights["posture"] == "user_declaration" and any(
        not (copyright_block.get(key) or "").strip() for key in ("responsible_person", "declaration")
    ):
        raise ValueError(
            'The brief uses "user_declaration", but RULES.md has no readable name and declaration. '
            'Run `init-rules --mode user_declaration --responsible "NAME" '
            '--declaration "sentence" --force` before you go on.'
        )
    return (
        {"version": found, "video": video, "rights": rights, "defaults": defaults, "beats": beats},
        conflicts,
    )


def beat_sources(project, shot, rules=None):
    """`allowed_sources` of the beat `shot` in a valid BRIEF.md; None when there is nothing to check.

    A missing or invalid brief does not stop the search (`status`/`brief` are what warn about it),
    and a `--shot` that is not a beat of the brief is not restricted by it, as always.
    """
    try:
        data, _ = validate_brief(load_brief(project), rules, project=project)
    except (ValueError, OSError):
        return None
    for beat in data["beats"]:
        if beat["id"] == shot:
            return list(beat["resolved"]["allowed_sources"])
    return None


# Example texts of the template (`docs/BRIEF.md`): whoever left them did not fill in the field.
# Each field: the text of the template now, then the one that 2.6.x copied into the project.
TEMPLATE_VIDEO_TEXT = {
    "title": ("Replace with the real name of the video", "Troque pelo nome real do vídeo"),
    "objective": (
        "What this video has to prove to whoever watches it",
        "O que este vídeo precisa provar para quem assiste",
    ),
}
TEMPLATE_BEAT_TEXT = {
    "narration": (
        "Paste the exact line for this beat here, or leave null.",
        "Cole aqui a fala exata deste trecho, ou deixe null.",
    ),
    "target": ("What must appear on screen in this beat", "O que precisa aparecer na tela neste trecho"),
}


def template_leftovers(data):
    """Fields that still have the example text of the template, one warning per field.

    The template is valid on purpose (it is a starting point), but searching for its
    "What must appear on screen" is searching for the example, not for the video.
    """
    found = [
        f"video.{key} still has the example text of the template: replace it with the real one."
        for key, texts in TEMPLATE_VIDEO_TEXT.items()
        if data["video"].get(key) in texts
    ]
    for beat in data["beats"]:
        for key, texts in TEMPLATE_BEAT_TEXT.items():
            if beat["resolved"].get(key) in texts:
                found.append(
                    f'The beat "{beat["id"]}" still has the example {key} of the template: '
                    "replace it with the real one."
                )
    return found


def beat_query(beat):
    """What `inspect` looks for in a candidate of the beat: the narration, or the target; None for the example text."""
    text = beat.get("narration") or beat["target"]
    return None if any(text in texts for texts in TEMPLATE_BEAT_TEXT.values()) else text


def search_query(beat, limit=QUERY_MAX_TOKENS):
    """Terms that go to the source: entity + action, never the whole sentence of the `target`.

    `target` describes what must appear on screen ("screen grab of the competitor's pricing
    page with the value highlighted"); sending that to the API returns zero items,
    because a video search matches by word. The first of the beat's `queries[]`, when
    there is one, is the person's choice and passes whole. A photo that the `target` refuses
    (`rocket, no photos`) does not go either: the source would look for it.
    """
    if beat.get("queries"):
        return beat["queries"][0]
    target = unicodedata.normalize("NFC", beat["target"])
    word = re.compile(r"[^\W_]+(?:[-'][^\W_]+)*")
    words = word.findall(_REFUSED.sub(" ", target)) or word.findall(target)
    kept = [w for w in words if w.lower() not in QUERY_STOPWORDS] or words
    return " ".join(kept[:limit]) or beat["target"]


def wants_a_still(beat):
    """Does the beat ask for a still frame? `target`/`notes` say so, and the asset_type confirms it."""
    if str(beat.get("asset_type") or "").startswith("image"):
        return True
    haystack = "\n".join(str(beat.get(key) or "") for key in ("target", "notes"))
    haystack = re.sub(r"[^\S\n]+", " ", unicodedata.normalize("NFC", haystack)).lower()
    # A moving picture is a video: `sem imagem em movimento, só foto` has to read as "no video, only a photo".
    haystack = re.sub(r"\bimage(?:m|ns) em movimento\b", "vídeo", haystack)
    if _VIDEO_ONLY.search(haystack):
        return False
    haystack = _PHOTO_BEING_MADE.sub(" ", _REFUSED.sub(" ", haystack))
    return any(word in haystack for word in STILL_WORDS) or any(
        pattern.search(haystack) for pattern in (_PRINT_OR_STILL, _STILL_NOUN)
    )


def missing_provider_keys(beat):
    """Sources of this beat that this machine has no key to query.

    A stock library only answers with an API key. Without it, the problem is not that the
    beat is badly described: it is the environment, and the right question is about the key,
    not about the company or the date.
    """
    reg = _registry()
    result = []
    for name in beat["allowed_sources"]:
        source = reg.provider(name)
        key = source.capabilities.env_key if source else None
        if key and not env_is_set(key, reg.owner("provider", name)):
            result.append({"provider": name, "env_key": key})
    return result


def stock_only(beat):
    """A beat that only a stock library (pexels/pixabay) can serve, and nothing else."""
    return bool(beat["allowed_sources"]) and set(beat["allowed_sources"]) <= set(stock_sources())


def provider_unavailable(beat):
    """Every allowed source of this beat is missing its key: it is the environment, not the content."""
    blocked = {entry["provider"] for entry in missing_provider_keys(beat)}
    return bool(beat["allowed_sources"]) and set(beat["allowed_sources"]) <= blocked


def unavailable_phrase(entries):
    """A single sentence: which provider is missing, which variable and where it lives."""
    names = " and ".join(dict.fromkeys(entry["provider"] for entry in entries))
    keys = " and ".join(dict.fromkeys(entry["env_key"] for entry in entries))
    return (
        f"For this shot, BRIEF.md only allows {names}, and that is not available in this "
        f"environment: the API key is missing. Put {keys} in the "
        "`.env` file (`$GB_HOME/.env`, default `~/.getbrolls/.env`) or in the environment, and I will search "
        "right away. Until the key exists, no search is possible here. No information from you is missing."
    )


def provider_warnings(beats):
    """Environment warnings of the brief: a provider key that is missing here, beat by beat.

    They do not invalidate the brief: the file is right; what is not ready is the machine.
    """
    return [
        f'The source {entry["provider"]} required by the beat "{beat["id"]}" is not '
        f"configured in this environment: put {entry['env_key']} in `.env` "
        "(`$GB_HOME/.env`, default `~/.getbrolls/.env`)."
        for beat in beats
        for entry in missing_provider_keys(beat["resolved"])
    ]


def _cli_prefix():
    return _paths.cli_prefix_text()


WAY_OUT = "If you do not have this footage, remove the beat from BRIEF.md or go on without it."


def resolve_routes(beat_id, allowed_sources):
    """Sentence with the right `resolve` for each source of the beat that has no search by API.

    A public link (Instagram, TikTok) comes in with `resolve --url`; the person's own
    file, with `resolve --file`. Without a source like that in the beat, the sentence is empty.
    """
    manual = [source for source in allowed_sources if source not in searchable()]
    links = [source for source in manual if source != "local"]
    parts = []
    if links:
        parts.append(
            f"I can record the public link of the post or video ({', '.join(links)}) with "
            f"`resolve --url PUBLIC_URL --shot {beat_id}`"
        )
    if "local" in manual:
        parts.append(f"I can record your own file with `resolve --file FILE --shot {beat_id}`")
    if not parts:
        return ""
    return "If you have this footage, " + "; ".join(parts) + "."


def exhausted_phrase(beat, allowed_sources, queries):
    """Every source of the beat that can be searched already came back empty for every search.

    With a source in the beat that only comes in by link or file, the sentence says "every source that
    I can search", not "every source that BRIEF.md allows", and offers the `resolve` for it.
    """
    asked = " / ".join(f'"{query}"' for query in queries)
    routes = resolve_routes(beat["id"], beat["allowed_sources"])
    where = "in every source that I can search for it" if routes else "in every source that BRIEF.md allows for it"
    return (
        f'I searched for the beat "{beat["id"]}" {where} ({", ".join(allowed_sources)}) with {asked}, and nothing '
        "new came back. Repeating the same search will not change that."
        + (f" {routes}" if routes else "")
        + " Tell me how to go on: another way to say what must appear "
        '(add it to the "queries" of the beat; I try each new search that has not come back empty '
        "yet), more sources in allowed_sources, or your own footage for this shot. "
        "You can also remove the beat from BRIEF.md (or go on without it)."
    )


def remaining_keys_phrase(beat, entries, searched):
    """The sources not tried yet only answer with an API key: say which one to configure."""
    names = " and ".join(dict.fromkeys(entry["provider"] for entry in entries))
    keys = " and ".join(dict.fromkeys(entry["env_key"] for entry in entries))
    head = (
        f"The other sources for this shot already came back empty. What is left to try is {names}, and that only works "
        "with an API key."
        if searched
        else f"The search for this shot can only be done in {names}, and that only works with an API key."
    )
    routes = resolve_routes(beat["id"], beat["allowed_sources"])
    route = f" {routes}" if routes else " Or tell me another way to search for this shot."
    return (
        f"{head} Put {keys} in the `.env` file (`$GB_HOME/.env`, default `~/.getbrolls/.env`) "
        f"or in the environment, and I will search right away.{route}"
    )


def search_queries(beat):
    """Searches of the beat, in order: the person's `queries`, or the one derived from the `target`."""
    return list(beat.get("queries") or []) or [search_query(beat)]


def search_plan(beat, tried=()):
    """Which search comes now for this beat, or why none does.

    `tried` holds the (source, query) pairs where the search of this beat already came back empty:
    the next search moves on to the next source (skipping one that is missing its API key) and
    then to the next query of `queries`. With no pair left, `state` says the reason:
    `unavailable`/`needs_keys` (only sources without a key are left), `exhausted` (everything
    empty) or `resolve_only` (no source has search by API). Repeating a command that already
    came back empty, or that would only give an error, would be going in circles.
    """
    still = wants_a_still(beat)
    # A photo beat on YouTube returns video, always: the image source comes first,
    # and the search goes out with `--media image` so that the archive does not answer only with video.
    ordered = list(
        dict.fromkeys(
            [s for s in beat["allowed_sources"] if still and s in still_sources()]
            + [s for s in beat["allowed_sources"] if s in searchable()]
        )
    )
    queries = search_queries(beat)
    absent = missing_provider_keys(beat)
    keyless = {entry["provider"] for entry in absent}
    pending = [(source, query) for query in queries for source in ordered if (source, query) not in tried]
    provider, query = next(((s, q) for s, q in pending if s not in keyless), (None, queries[0]))
    plan = {
        "provider": provider,
        "query": query,
        "media_image": bool(provider) and still and provider in still_sources(),
        "state": "search",
        "sources": ordered,
        "queries": queries,
        "needs_keys": [],
        "note": None,
    }
    waiting_keys = [entry for entry in absent if any(source == entry["provider"] for source, _q in pending)]
    if absent and provider_unavailable(beat):
        # A problem of the environment, not of the brief: no source answers without a key, and
        # the note says what really unblocks the shot.
        plan.update(state="unavailable", needs_keys=absent, note=unavailable_phrase(absent))
    elif not provider and waiting_keys:
        # Only what was searched with the current sources and searches counts: the record of a
        # source that left the brief is not "the other sources already came back empty".
        searched = any((source, query) in tried for source in ordered for query in queries)
        note = remaining_keys_phrase(beat, waiting_keys, searched=searched)
        plan.update(state="needs_keys", needs_keys=waiting_keys, note=note)
    elif not provider and ordered:
        plan.update(state="exhausted", note=exhausted_phrase(beat, ordered, queries))
    elif not provider:
        # Instagram, TikTok and the person's own footage have no search by API: they come in by URL/file.
        plan.update(
            state="resolve_only",
            note=(
                "No source of this beat can be searched by API ("
                + ", ".join(beat["allowed_sources"])
                + "): find the URL in the browser and record it with the resolve above."
            ),
        )
    return plan


def beat_commands(project, beat, tried=()):
    """search/resolve/inspect/preview ready for this beat, with --shot, --intent and --narration.

    A beat without a source that can be searched by API (only instagram/tiktok/local) gets no `search`:
    a `note` goes in its place, explaining that the way in is `resolve --url/--file`. The
    choice of the search (and the reason when there is none) comes from `search_plan`.
    """
    project = _paths.quote_arg(str(Path(project).expanduser().resolve()))
    prefix = f"{_cli_prefix()} "
    plan = search_plan(beat, tried)
    origin = "--file FILE" if beat["allowed_sources"] == ["local"] else "--url PUBLIC_URL"
    narration = ""
    if beat.get("narration"):
        # It is recorded as the exact line of the script: when the terminal cannot take it as it is, the person does it.
        kept = _paths.quotes_keep(beat["narration"])
        narration = " " + (_paths.option_arg("--narration", beat["narration"]) if kept else "--narration NARRATION")
    commands = {}
    if plan["provider"]:
        media = " --media image" if plan["media_image"] else ""
        commands["search"] = (
            prefix
            + f"search --project {project} --provider {plan['provider']} "
            + _paths.option_arg("--query", plan["query"], words=True)
            + f"{media} --intent {beat['intent']} --shot {beat['id']}"
        )
    # A stock library has no page to paste: suggesting `resolve --url` in a beat that
    # only accepts pexels/pixabay sends the person after a link that does not exist.
    if not stock_only(beat):
        commands["resolve"] = prefix + f"resolve --project {project} {origin} --shot {beat['id']}"
    # Without --start/--end: the real range comes from what the person saw at the source, not from a
    # guess of the brief; `duration_hint_s` stays in `resolved` as a suggestion.
    # Inspect comes before preview: the source says the duration and where the subject is.
    commands["inspect"] = (
        prefix
        + f"inspect --project {project} --candidate ID "
        + _paths.option_arg("--query", beat.get("narration") or beat["target"], words=True)
    )
    commands["preview"] = prefix + f"preview --project {project} --candidate ID" + narration
    if plan["note"]:
        commands["note"] = plan["note"]
    return commands


def beat_progress(beats, items):
    """Live candidates per beat: the link is `c["shot"] == beat.id`.

    A rejected one does not count as footage for the beat. Counting it gave "5 beats covered, 0 without
    footage" in a project where every candidate for that shot had been discarded, and the beat
    still had nothing to show to the person who decides.
    """
    return {
        beat["id"]: [
            c["id"]
            for c in items
            if c.get("shot") == beat["id"] and (c.get("approval") or {}).get("status") != "rejected"
        ]
        for beat in beats
        # A beat retired by the script is not an open search, as in `deliver`.
        # `validate_brief` already takes it off the list; this covers whoever passes the raw beat.
        if beat.get("retired") is not True
    }
