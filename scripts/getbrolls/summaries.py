"""Frases de resumo e de próximo passo dos comandos, e as regras de estágio que elas leem."""

from . import labels
from .queue import summary_line as queue_summary_line

# Etapas do fluxo, na ordem coleta → revisão → entrega, com singular e plural.
STATUS_STAGES = (
    ("candidates", "candidate found", "candidates found"),
    ("previews", "preview generated", "previews generated"),
    ("pending", "decision pending", "decisions pending"),
    ("approved", "decision approved", "decisions approved"),
    ("rejected", "decision rejected", "decisions rejected"),
    ("permitted", "item with a recorded permit", "items with a recorded permit"),
    ("delivered", "item delivered", "items delivered"),
    ("verified", "item verified", "items verified"),
)


PREVIEW_ARTIFACTS = ("gif_path", "contact_sheet_path", "poster_path")


# Storyboard publicado sem nenhuma prévia: a página sobe, mas não há o que decidir.
EMPTY_STORYBOARD = (
    "Empty Storyboard: there are no previews. The page opens, but there is nothing to decide. "
    "Generate the previews with `preview` before you send the address to anyone."
)


def _count(value, singular, plural):
    return f"{value} {singular if value == 1 else plural}"


def _identifier(result):
    return result.get("id") or "candidate"


def _rejection_note(result):
    """Fecho da linha de `reject`: o motivo dito, e "revisão invalidada" só quando havia uma.

    O item recém-buscado nunca passou por revisão nenhuma. Dizer que a revisão dele
    foi invalidada inventava um passo que não existiu e assustava quem só descartou
    um candidato ruim.
    """
    reason = (result.get("rejection") or {}).get("reason") or result.get("reason")
    tail = f": {reason}" if reason else ""
    # `review` some do candidato ao rejeitar, então quem sabe se havia uma é o próprio
    # resultado: `invalidated` vem dos lotes, `review` da rota de um item só.
    had_review = bool(result.get("invalidated_review") or (result.get("rejection") or {}).get("invalidated_review"))
    return (tail + "; review invalidated." if had_review else tail + ".") if (tail or had_review) else "."


def _note(result):
    """Observação do provedor, quando houver, colada ao fim da linha humana."""
    note = result.get("note")
    return f" {note}" if note else ""


def _status_line(result):
    counts = result.get("counts") or {}
    stages = ", ".join(_count(counts.get(key, 0), singular, plural) for key, singular, plural in STATUS_STAGES)
    return f"Summarized the project: {stages}."


# Uma linha por comando do fluxo: verbo + objeto + resultado, sempre em PT-BR.
FLOW_SUMMARIES = {
    "search": lambda r: (
        f"Searched for candidates: "
        f"{_count(len(r.get('items') or []), 'recorded', 'recorded')}, "
        f"{_count(r.get('excluded_by_rules') or 0, 'left out by the rules', 'left out by the rules')}, "
        f"{_count(len(r.get('errors') or []), 'source with errors', 'sources with errors')}."
        f"{_note(r)}"
        f"{' ' + str(len(r.get('errors') or [])) + ' source(s) failed.' if r.get('errors') else ''}"
    ),
    "resolve": lambda r: f"Recorded the candidate {_identifier(r)}: state {r.get('state')}.",
    "preview": lambda r: (
        f"Generated only the still reference of {_identifier(r)}: "
        f"state {r.get('state')}, approval {(r.get('approval') or {}).get('status')}." + _plugin_reference_note(r)
        if r.get("state") == "reference_only"
        else f"Generated the preview of {_identifier(r)}: "
        f"state {r.get('state')}, approval {(r.get('approval') or {}).get('status')}."
    ),
    "approve": lambda r: (
        f"Recorded the human approval by {r.get('by')} in {r.get('channel')} for "
        f"{_count(len(r['approved']), 'shot', 'shots')}; "
        f"{_count(len(r.get('skipped') or []), 'shot skipped', 'shots skipped')}."
        if isinstance(r.get("approved"), list)
        else f"Recorded the human approval of {_identifier(r)}: "
        f"state {r.get('state')}, by {(r.get('approval') or {}).get('by')}."
    ),
    "reject": lambda r: (
        f"Rejected {_count(len(r['rejected']), 'shot', 'shots')}: " + ", ".join(r["rejected"]) + _rejection_note(r)
        if isinstance(r.get("rejected"), list)
        else f"Rejected {_identifier(r)}: state {r.get('state')}" + _rejection_note(r)
    ),
    "review": lambda r: f"Generated the Storyboard in {labels.shown(r.get('review'))}.",
    "import-review": lambda r: (
        f"Imported {_count(r.get('imported') or 0, 'decision', 'decisions')} signed by {r.get('by')}."
    ),
    "permit": lambda r: (
        f"Recorded the conditions of use of {_identifier(r)}: rights {(r.get('rights') or {}).get('status')}."
    ),
    "fetch": lambda r: f"Collected the final cut of {_identifier(r)} in {(r.get('output') or {}).get('path')}.",
    "verify": lambda r: (
        f"Checked "
        f"{_count(r.get('count') or 0, 'collected file', 'collected files')}: "
        f"{'intact and playable' if (r.get('count') or 0) == 1 else 'all intact and playable'}."
    ),
    "status": _status_line,
    "queue": queue_summary_line,
}


def with_summary(command, result):
    """Acrescenta a linha humana ao JSON do comando sem tocar nas chaves existentes."""
    formatter = FLOW_SUMMARIES.get(command)
    if formatter is None or not isinstance(result, dict) or "summary" in result:
        return result
    line = formatter(result)
    # `summary` é sempre um objeto com `line`. Alguns comandos devolviam a frase solta
    # como string, e quem lê o JSON tinha que saber de cor qual comando fala de que
    # jeito — a mesma leitura (`summary.line`) tem que servir para todos.
    return {**result, "summary": line if isinstance(line, dict) else {"line": line}}


# Escada do fluxo: a primeira condição verdadeira nomeia o próximo passo real.
# Item aprovado segue para permit/fetch/verify/deliver antes de prévia nova: quem
# sobrou sem quadro é rascunho (ver `guidance.flow_complete`), não trava o aprovado.
# Texto para o agente de cada degrau: `summary.next` do `status` sai daqui pelo
# mesmo degrau que `summary.do` (ver `summary_next`).
SEARCH_NEXT = "No candidates yet: record sources with search or resolve."


PERMIT_NEXT = "Record the real conditions of use of the approved shots with permit."


FETCH_NEXT = "Collect the approved and permitted cuts with fetch."


VERIFY_NEXT = "Check the collected files with verify."


DELIVER_NEXT = "Organize the checked clips in entrega/ with deliver."


PREVIEW_NEXT = "Generate previews with preview for the candidates that still have no frame."


INSPECT_NEXT = (
    "Use inspect to analyze the source of the candidate with no known duration before you generate "
    "previews for the candidates that still have no frame."
)


APPROVE_NEXT = (
    "Ask for the human decision: in the Storyboard (review + import-review) or with the person's "
    "words in the chat (approve --candidate ID --by NAME --channel chat --statement "
    '"exact words"), with the IDs that you showed.'
)


PENDING_DECISION_NEXT = (
    "Ask for the human decision: a preview is waiting for someone to decide, in the Storyboard "
    "(review + import-review) or with their words in the chat (approve --candidate ID --by "
    'NAME --channel chat --statement "exact words").'
)


FLOW_COMPLETE_NEXT = "All done: the approved shots are collected, checked and organized in entrega/."


STATUS_LADDER = (
    (lambda c: not c["candidates"], SEARCH_NEXT),
    (lambda c: c["permitted"] < c["approved"], PERMIT_NEXT),
    (lambda c: c["approved"] and c["delivered"] < c["permitted"], FETCH_NEXT),
    (lambda c: c["approved"] and c["verified"] < c["delivered"], VERIFY_NEXT),
    (lambda c: c["approved"] and c["undelivered"] > 0, DELIVER_NEXT),
    (lambda c: c["pending_preview"] > 0, PREVIEW_NEXT),
    (lambda c: not c["approved"], APPROVE_NEXT),
)


def provider_error_text(name, error):
    """`<fonte>: <erro>`, sem repetir o nome quando o erro de plugin já vem como
    "Plugin <fonte>: …" ou "Source <fonte> belongs to the plugin …" (dava "pasta_local:
    Plugin pasta_local: …" e "pasta_local: Source pasta_local …")."""
    text = str(error)
    return text if text.startswith((f"Plugin {name}:", f"Source {name} ")) else f"{name}: {text}"


def status_next(counts, format_pending=0, pending_preview=None, undelivered=0):
    """Próximo passo real do fluxo, derivado das contagens por etapa.

    `pending_preview` e `undelivered` completam a mesma escada que `guidance.STEPS`
    percorre: sem eles, `summary.next` e `summary.do` nomeariam etapas diferentes.
    """
    counts = {
        **counts,
        "pending_preview": (counts["candidates"] - counts["previews"]) if pending_preview is None else pending_preview,
        "undelivered": undelivered,
    }
    if format_pending:
        return _format_next(format_pending)
    from .guidance import flow_complete, leftover_aside, leftovers

    state = {"undelivered": counts["undelivered"]}
    counts = {"pending": 0, "rejected": 0, **counts}
    # Mesma ordem de `guidance.next_action`: decisão humana pendente ganha de tudo,
    # inclusive do veredito de fim de fluxo. Só depois dela é que a entrega pronta vira
    # "Fluxo completo", e aí a sobra sem prévia é aparte, não próximo passo.
    if counts.get("pending"):
        return PENDING_DECISION_NEXT
    if flow_complete(state, counts):
        return FLOW_COMPLETE_NEXT + leftover_aside(leftovers(state, counts))
    for matches, step in STATUS_LADDER:
        if matches(counts):
            return step
    return FLOW_COMPLETE_NEXT


def _format_next(format_pending):
    return (
        "The editorial rules changed: the next command will invalidate "
        + _count(format_pending, "approval", "approvals")
        + ". Generate the preview and the review again before you collect."
    )


def summary_next(do, state):
    """`summary.next` do `status`: o texto para o agente do mesmo degrau de `summary.do`.

    `summary.next` vinha de uma escada própria, só de contagens: com um beat do brief
    sem material, ela dizia "Fluxo completo" enquanto `summary.do` mandava buscar.
    Degrau sem texto próprio aqui usa o `why` dele.
    """
    from .guidance import leftover_aside, leftovers

    step = do.get("step")
    counts = {"pending": 0, "rejected": 0, **(state.get("counts") or {})}
    if _reference_only_step(do):
        return REFERENCE_ONLY_NEXT
    if step == "format" and state.get("format_pending"):
        return _format_next(state["format_pending"])
    if step == "approve":
        return PENDING_DECISION_NEXT if counts["pending"] else APPROVE_NEXT
    if step == "done":
        return FLOW_COMPLETE_NEXT + leftover_aside(leftovers(state, counts))
    by_step = {
        "search": SEARCH_NEXT,
        "inspect": INSPECT_NEXT,
        "preview": PREVIEW_NEXT,
        "permit": PERMIT_NEXT,
        "fetch": FETCH_NEXT,
        "verify": VERIFY_NEXT,
        "deliver": DELIVER_NEXT,
        "roteiro-sync": ROTEIRO_SYNC_NEXT,
        "roteiro-check": ROTEIRO_CHECK_NEXT,
    }
    return by_step.get(step) or do.get("why")


def _has_preview(c):
    return any((c.get("preview") or {}).get(key) for key in PREVIEW_ARTIFACTS)


def _is_plugin_candidate(c):
    from .providers import BUILTIN_CAPABILITIES

    return c.get("provider") not in BUILTIN_CAPABILITIES


def _plugin_reference_note(c):
    """Frase extra do resumo de `preview --reference-only` de um candidato de plugin que
    ficou sem imagem: diz se a fonte não mandou miniatura ou se ela não baixou."""
    preview = c.get("preview") or {}
    if not _is_plugin_candidate(c) or preview.get("poster_path"):
        return ""
    if preview.get("poster_url"):
        return (
            " No reference image: the source's thumbnail (poster_url) could not be downloaded now. "
            "Try the preview again later, before you show it to the person."
        )
    return (
        " No reference image: the plugin's source did not send a thumbnail (poster_url), "
        "so there is nothing to show to the person."
    )


def _plugin_nothing_seen(c):
    """Candidato de plugin sem nada que a pessoa possa ter visto: sem prévia
    local, sem `poster_url` e sem `embed_url`. Fonte embutida nunca cai aqui."""
    preview = c.get("preview") or {}
    return _is_plugin_candidate(c) and not (_has_preview(c) or preview.get("poster_url") or preview.get("embed_url"))


def _refuse_blind_plugin_approval(c):
    if _plugin_nothing_seen(c):
        raise ValueError(
            f"The approval of {c['id']} was not recorded: the plugin's source gave nothing that the person could "
            "have seen (no local preview, no poster_url and no embed_url). With nothing to show, this source "
            "cannot be approved. Ask the author of the plugin for a thumbnail (poster_url) or an embed_url."
        )


def _stage_status(c, field):
    return (c.get(field) or {}).get("status")


# Um predicado por etapa: a mesma leitura serve para contagem, lista e item.
STAGE_TESTS = {
    "candidates": lambda _c: True,
    "previews": _has_preview,
    # Decisão pendente é decisão que *pode* ser tomada: sem prévia ninguém decide, e
    # contar o candidato recém-buscado como pendente inflava o número e mandava a
    # pessoa decidir algo que ela ainda não tem como ver.
    "pending": lambda c: _has_preview(c) and _stage_status(c, "approval") not in ("approved", "rejected"),
    "approved": lambda c: _stage_status(c, "approval") == "approved",
    "rejected": lambda c: _stage_status(c, "approval") == "rejected",
    "permitted": lambda c: _stage_status(c, "rights") == "permitted",
    "delivered": lambda c: bool((c.get("output") or {}).get("path")),
    "verified": lambda c: bool((c.get("output") or {}).get("verified")),
}


# `summary.next` quando `summary.do` manda a prévia de referência (fonte de plugin
# que só entrega o arquivo no `fetch`): o texto genérico "Gere prévias com preview…"
# contradizia o comando pronto ao lado. Fontes embutidas nunca chegam aqui.
REFERENCE_ONLY_NEXT = (
    "Record the reference preview (preview --reference-only) of the candidate whose source delivers "
    "the file only in fetch; then approve, permit and fetch."
)


# `summary.next` quando o BRIEF.md ainda não tem beats porque o projeto tem ROTEIRO.md:
# buscar sem beat não tem alvo, e repetir `brief --validate` não muda nada.
ROTEIRO_SYNC_NEXT = (
    "Review ROTEIRO.md with the person and run `roteiro --action sync --project PROJECT`: the beats "
    "come from it. Then `brief --project PROJECT` shows the command to run for each beat."
)


# Mesmo degrau, antes da revisão: o sync recusaria, então o passo é conferir e mostrar.
ROTEIRO_CHECK_NEXT = (
    "Run `roteiro --action check --project PROJECT`, show the script to the person and record the review "
    'with `roteiro --action review --project PROJECT --by NAME --channel chat --statement "…" --expect REVIEW_SHA256`; '
    "then run `roteiro --action sync`."
)


ROTEIRO_DRIFT_PROBLEM = (
    "ROTEIRO.md changed after the last sync: the beats in BRIEF.md do not match the scenes. Review the "
    "script with the person and run `roteiro --action sync --project PROJECT`."
)


ROTEIRO_NO_BROLL = "the script does not ask for B-roll"


ROTEIRO_NO_BROLL_NEXT = (
    "Nothing to search for: the script does not ask for B-roll. If the person wants it, put a [BROLL: ...] "
    "scene in ROTEIRO.md, review it with them and run `roteiro --action sync --project PROJECT`."
)


ROTEIRO_SYNC_PROBLEM = (
    "BRIEF.md has no beats yet: they come from ROTEIRO.md. Review the script with the person and "
    "run `roteiro --action sync --project PROJECT`."
)


def _reference_only_step(do):
    return do.get("step") == "preview" and "--reference-only" in (do.get("command") or "")
