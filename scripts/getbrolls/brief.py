"""Brief editorial do usuário: Markdown com um único bloco JSON, validado à mão.

Mesmo contrato de `rules.py`: nada de YAML, nada de execução de código, erros em
português dizendo o que fazer. O brief descreve o vídeo e os beats; cada beat vira
comando pronto (`search`/`resolve`/`preview`) e se liga ao candidato pelo `--shot`.
"""

import re
from pathlib import Path

from . import _paths, brief_source, vocab
from .brief_source import BEAT_ID_RE, load_brief
from .config import env_is_set
from .limits import MAX_HINT_S, MIN_HINT_S
from .sdk import schemas

# Reexport: quem já importava daqui (`from .brief import brief_path`, `brief.load_brief`
# etc.) continua igual; o corpo deste módulo não os usa (mora em `brief_source`, o leaf
# que `sdk.contracts` lê sem reabrir o ciclo `brief <-> sdk.contracts`).
brief_path = brief_source.brief_path
json_block_spans = brief_source.json_block_spans
read_json_block = brief_source.read_json_block
read_utf8 = brief_source.read_utf8
retired_beat_ids = brief_source.retired_beat_ids

FORMATS = vocab.FORMATS
INTENTS = vocab.MATCH_KINDS
POSTURES = ("per_item_evidence", "user_declaration")

# Teto de palavras da query sugerida, igual ao de `search`: fonte de vídeo casa por
# palavra, e o `target` é escrito para gente ler, não para a API procurar.
QUERY_MAX_TOKENS = 6


def _registry():
    from .sdk.registry import get_registry

    return get_registry()


def sources():
    """Fontes aceitas em allowed_sources: built-ins e plugins habilitados, na ordem do registro."""
    return _registry().provider_names()


def searchable():
    """Fontes com busca habilitada, entre as carregadas no registro do SDK."""
    reg = _registry()
    return tuple(
        n
        for n in reg.provider_names()
        if reg.provider(n).capabilities.search  # type: ignore[union-attr] - name veio de provider_names()
    )


def stock_sources():
    """Fontes de busca ilustrativa (banco de imagens/vídeos genéricos), entre as carregáveis."""
    reg = _registry()
    return tuple(
        n
        for n in searchable()
        if reg.provider(n).capabilities.match_kind == "illustrative"  # type: ignore[union-attr]
    )


def still_sources():
    """Fontes de busca que entregam imagem parada, entre as carregáveis."""
    reg = _registry()
    return tuple(
        n
        for n in searchable()
        if "image" in reg.provider(n).capabilities.media_kinds  # type: ignore[union-attr] - name de searchable()
    )


# O `target` fala de um quadro parado, não de um vídeo: a busca tem que pedir imagem.
STILL_WORDS = ("foto", "fotografia", "imagem", "print", "still", "captura de tela", "screenshot", "retrato")
# The English nouns count only as whole words (`imagens` and `photoshop` hold one of them), and not when the phrase
# is about footage: a motion picture, picture in picture, a photo shoot, a portrait video.
STILL_NOUNS = ("photo", "photograph", "image", "picture", "portrait", "screen shot", "screen grab", "screen capture")
_STILL_NOUN = re.compile(
    r"(?<!motion )(?<!moving )(?<!picture in )(?<!picture-in-)\b(?:" + "|".join(STILL_NOUNS) + r")s?\b"
    r"(?!-)(?! in picture\b)(?! (?:shoot|session|video|clip|footage|format|mode|orientation)s?\b)"
)
# Palavras que não estreitam busca nenhuma; sair com elas só gasta espaço do teto.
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
        raise ValueError(  # noqa: TRY004 - contrato da CLI: dado inválido é ValueError (INVALID_DATA)
            f'In BRIEF.md, "{field}" must be true or false.'
        )
    return value


def _choice(value, field, options):
    if value not in options:
        raise ValueError(f'In BRIEF.md, "{field}" must be ' + " or ".join(f'"{o}"' for o in options) + ".")
    return value


def _plugin_source_hint(name):
    """Quando `name` é de um plugin instalado mas não carregado agora (falhou, está
    suspenso etc.), uma frase extra que nomeia o plugin, o status e o que fazer;
    senão, string vazia — a fonte é mesmo desconhecida, mensagem de hoje sem troco."""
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
        raise ValueError(  # noqa: TRY004 - contrato da CLI: dado inválido é ValueError (INVALID_DATA)
            f'In BRIEF.md, "{field}" must be a block in braces with the keys described in docs/BRIEF.md.'
        )
    return value


def resolve_beat(defaults, beat, position):
    """Beat com os buracos preenchidos pelos defaults do brief; nada de campo extra."""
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
        # Beat travado: falta um fato que só a pessoa tem (a empresa, a data, o link,
        # o material dela). Não é "sem candidato ainda" — é pergunta em aberto, e por
        # isso ele sai da conta de cobertura em vez de virar mais uma busca.
        "blocked_reason": _text(beat.get("blocked_reason"), f"{where}.blocked_reason", required=False),
    }


def _active_beats(defaults, raw_beats, roteiro_owned):
    """Beats validados, na ordem, sem os aposentados (`"retired": true`, gravado pelo sync do roteiro).

    Todo beat é validado (o id aposentado continua reservado); só os ativos voltam.
    Lista vazia e `retired` só valem quando o projeto tem ROTEIRO.md do getbrolls
    (`type: roteiro`): aí quem gera os beats é o roteiro.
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
        # `retired` só existe com ROTEIRO.md do getbrolls: sem ele, o beat é o de sempre.
        if roteiro_owned and _flag(raw.get("retired", False), f"beats[{position}].retired"):
            continue
        beats.append({"id": resolved["id"], "resolved": resolved})
    if not beats and not roteiro_owned:
        raise ValueError(empty)
    return beats


def validate_brief(data, rules=None, project=None):
    """Devolve (brief normalizado, conflitos). Erro = brief inutilizável; conflito = aviso.

    `project`: com ROTEIRO.md do getbrolls nessa pasta, `"beats": []` é válido (o roteiro
    gera os beats) e beat `"retired": true` sai da lista.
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
            # A mensagem tem que caber numa ação: sem o comando literal, agentes leram
            # isto como "o brief está inválido" e pararam o fluxo inteiro num aviso.
            conflicts.append(
                f'The brief delivers in "{video["delivery"]["format"]}" and RULES.md is set to '
                f'"{target}". It is not an error in the brief. It is a default in RULES.md that nobody '
                "has aligned yet. Fix it with one of these two, and go on: "
                f"`init-rules --format {video['delivery']['format']} --force --project PROJECT` "
                "aligns the rule with the brief (this is the case when the person named the platform), "
                f'or change "video.delivery.format" to "{target}" in BRIEF.md.'
            )
    # RULES.md ilegível ou ausente não é declaração preenchida: a postura que transfere
    # responsabilidade para uma pessoa nunca passa por falta de arquivo para conferir.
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
    """`allowed_sources` do beat `shot` num BRIEF.md válido; None quando não há o que conferir.

    Brief ausente ou inválido não trava a busca (quem avisa disso é `status`/`brief`),
    e `--shot` que não é beat do brief segue livre, como sempre foi.
    """
    try:
        data, _ = validate_brief(load_brief(project), rules, project=project)
    except (ValueError, OSError):
        return None
    for beat in data["beats"]:
        if beat["id"] == shot:
            return list(beat["resolved"]["allowed_sources"])
    return None


# Textos de exemplo do modelo (`docs/BRIEF.md`): quem os deixou não preencheu o campo.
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
    """Campos que ainda trazem o texto de exemplo do modelo, um aviso por campo.

    O modelo é válido de propósito (serve de ponto de partida), mas buscar pelo
    "O que precisa aparecer na tela" dele é buscar pelo exemplo, não pelo vídeo.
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


def search_query(beat, limit=QUERY_MAX_TOKENS):
    """Termos que vão para a fonte: entidade + ação, nunca a frase inteira do `target`.

    `target` descreve o que precisa aparecer na tela ("print da página de preços do
    concorrente com o valor destacado"); mandar isso para a API devolve zero item,
    porque busca de vídeo casa por palavra. A primeira `queries[]` do beat, quando
    existe, é escolha da pessoa e passa inteira.
    """
    if beat.get("queries"):
        return beat["queries"][0]
    words = re.findall(r"[^\W_]+(?:[-'][^\W_]+)*", beat["target"], re.UNICODE)
    kept = [w for w in words if w.lower() not in QUERY_STOPWORDS] or words
    return " ".join(kept[:limit]) or beat["target"]


def wants_a_still(beat):
    """O beat pede um quadro parado? `target`/`notes` dizem, e o asset_type confirma."""
    if str(beat.get("asset_type") or "").startswith("image"):
        return True
    haystack = " ".join(str(beat.get(key) or "") for key in ("target", "notes")).lower()
    return any(word in haystack for word in STILL_WORDS) or _STILL_NOUN.search(haystack) is not None


def missing_provider_keys(beat):
    """Fontes deste beat que esta máquina não tem chave para consultar.

    Banco de imagem só responde com chave de API. Sem ela o problema não é o beat
    estar mal descrito — é o ambiente, e a pergunta certa é pela chave, não pela
    empresa ou pela data.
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
    """Beat que só pode ser atendido por banco (pexels/pixabay), e por mais nada."""
    return bool(beat["allowed_sources"]) and set(beat["allowed_sources"]) <= set(stock_sources())


def provider_unavailable(beat):
    """Falta chave para toda fonte permitida deste beat: é ambiente, não conteúdo."""
    blocked = {entry["provider"] for entry in missing_provider_keys(beat)}
    return bool(beat["allowed_sources"]) and set(beat["allowed_sources"]) <= blocked


def unavailable_phrase(entries):
    """Uma frase só: qual provedor falta, qual variável e onde ela mora."""
    names = " and ".join(dict.fromkeys(entry["provider"] for entry in entries))
    keys = " and ".join(dict.fromkeys(entry["env_key"] for entry in entries))
    return (
        f"For this shot, BRIEF.md only allows {names}, and that is not available in this "
        f"environment: the API key is missing. Put {keys} in the "
        "`.env` file (`$GB_HOME/.env`, default `~/.getbrolls/.env`) or in the environment, and I will search "
        "right away. Until the key exists, no search is possible here. No information from you is missing."
    )


def provider_warnings(beats):
    """Avisos de ambiente do brief: chave de provedor que falta aqui, beat por beat.

    Não invalida o brief — o arquivo está certo; quem não está pronto é a máquina.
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
    """Frase com o `resolve` certo para cada fonte sem busca por API do beat.

    Link público (Instagram, TikTok) entra com `resolve --url`; o arquivo da própria
    pessoa, com `resolve --file`. Sem fonte assim no beat, a frase é vazia.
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
    """Todas as fontes pesquisáveis do beat já voltaram vazias para todas as buscas.

    Com fonte que só entra por link ou arquivo no beat, a frase diz "as fontes que
    consigo pesquisar", não "todas as permitidas", e oferece o `resolve` dela.
    """
    asked = " / ".join(f'"{query}"' for query in queries)
    routes = resolve_routes(beat["id"], beat["allowed_sources"])
    where = "in every source that I can search for it" if routes else "in every source that BRIEF.md allows for it"
    return (
        f'I searched for the beat "{beat["id"]}" {where} ({", ".join(allowed_sources)}) with {asked}, and nothing '
        "came back. Repeating the same search will not change that."
        + (f" {routes}" if routes else "")
        + " Tell me how to go on: another way to say what must appear "
        '(add it to the "queries" of the beat; I try each new search that has not come back empty '
        "yet), more sources in allowed_sources, or your own footage for this shot. "
        "You can also remove the beat from BRIEF.md (or go on without it)."
    )


def remaining_keys_phrase(beat, entries, searched):
    """As fontes que ainda não tentei só respondem com chave de API: diga qual configurar."""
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
    """Buscas do beat, na ordem: as `queries` da pessoa, ou a derivada do `target`."""
    return list(beat.get("queries") or []) or [search_query(beat)]


def search_plan(beat, tried=()):
    """Qual busca vem agora para este beat, ou por que nenhuma vem.

    `tried` são os pares (fonte, query) em que a busca deste beat já voltou vazia: a
    próxima busca passa para a fonte seguinte (pulando a que falta chave de API) e
    depois para a próxima query de `queries`. Sem nenhum par sobrando, o `state` diz o
    motivo: `unavailable`/`needs_keys` (só sobra fonte sem chave), `exhausted` (tudo
    vazio) ou `resolve_only` (nenhuma fonte tem busca por API) — repetir um comando que
    já voltou vazio, ou que só daria erro, seria andar em círculo.
    """
    still = wants_a_still(beat)
    # Um beat de foto no YouTube devolve vídeo, sempre: a fonte de imagem vem antes,
    # e a busca sai com `--media image` para o acervo não responder só com vídeo.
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
        # Problema de ambiente, não de brief: nenhuma fonte responde sem chave, e a
        # nota diz o que de fato destrava o trecho.
        plan.update(state="unavailable", needs_keys=absent, note=unavailable_phrase(absent))
    elif not provider and waiting_keys:
        # Só conta o que foi buscado com as fontes e buscas de agora: registro de uma
        # fonte que saiu do brief não é "as outras já voltaram vazias".
        searched = any((source, query) in tried for source in ordered for query in queries)
        note = remaining_keys_phrase(beat, waiting_keys, searched=searched)
        plan.update(state="needs_keys", needs_keys=waiting_keys, note=note)
    elif not provider and ordered:
        plan.update(state="exhausted", note=exhausted_phrase(beat, ordered, queries))
    elif not provider:
        # Instagram, TikTok e material próprio não têm busca por API: entram por URL/arquivo.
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
    """search/resolve/inspect/preview prontos para este beat, com --shot, --intent e --narração.

    Beat sem fonte pesquisável por API (só instagram/tiktok/local) não ganha `search`:
    no lugar dele vai um `note` explicando que o caminho é `resolve --url/--file`. A
    escolha da busca (e o motivo de não haver uma) sai de `search_plan`.
    """
    project = _paths.quote_arg(str(Path(project).expanduser().resolve()))
    prefix = f"{_cli_prefix()} "
    plan = search_plan(beat, tried)
    origin = "--file FILE" if beat["allowed_sources"] == ["local"] else "--url PUBLIC_URL"
    narration = f" --narration {_paths.quote_arg(beat['narration'])}" if beat.get("narration") else ""
    commands = {}
    if plan["provider"]:
        media = " --media image" if plan["media_image"] else ""
        commands["search"] = (
            prefix
            + f"search --project {project} --provider {plan['provider']} "
            + f"--query {_paths.quote_arg(plan['query'])}{media} --intent {beat['intent']} --shot {beat['id']}"
        )
    # Banco de imagem não tem página para colar: sugerir `resolve --url` num beat que
    # só aceita pexels/pixabay manda a pessoa procurar um link que não existe.
    if not stock_only(beat):
        commands["resolve"] = prefix + f"resolve --project {project} {origin} --shot {beat['id']}"
    # Sem --start/--end: o intervalo real sai do que a pessoa viu na fonte, não de um
    # palpite do brief; `duration_hint_s` fica em `resolved` como sugestão.
    # Analisar vem antes de pré-visualizar: a fonte diz a duração e onde está o assunto.
    commands["inspect"] = (
        prefix
        + f"inspect --project {project} --candidate ID --query "
        + _paths.quote_arg(beat.get("narration") or beat["target"])
    )
    commands["preview"] = prefix + f"preview --project {project} --candidate ID" + narration
    if plan["note"]:
        commands["note"] = plan["note"]
    return commands


def beat_progress(beats, items):
    """Candidatos vivos por beat: o vínculo é `c["shot"] == beat.id`.

    Rejeitado não conta como material do beat. Contar dava "5 beats cobertos, 0 sem
    material" num projeto em que todos os candidatos daquele trecho tinham sido
    descartados — e o beat seguia sem nada para mostrar a quem decide.
    """
    return {
        beat["id"]: [
            c["id"]
            for c in items
            if c.get("shot") == beat["id"] and (c.get("approval") or {}).get("status") != "rejected"
        ]
        for beat in beats
        # Beat aposentado pelo roteiro não é pendência de busca, como em `deliver`.
        # `validate_brief` já o tira da lista; isto cobre quem passar o beat cru.
        if beat.get("retired") is not True
    }
