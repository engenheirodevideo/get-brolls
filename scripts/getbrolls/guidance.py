"""Próximo passo humano: um degrau da escada vira comando pronto, sem adivinhação.

`status`, `brief` e `deliver` leem a mesma escada, então a pessoa ouve a
mesma frase em qualquer comando. Nada aqui grava: a função recebe o estado já lido e
devolve texto e comando. Quando só o humano tem o valor (nome de quem aprova, frase
dita, evidência real), o comando traz o lugar em MAIÚSCULAS para ele preencher.
"""

# pylint: disable=too-many-arguments,too-many-positional-arguments
# Legado: ocorrências pré-existentes em `_action` (corpo idêntico ao código anterior à 2.6.0).

from . import _paths, labels

# Degraus com comando próprio, do topo da escada para a base.
STEPS = (
    "init-brief",
    "brief-invalid",
    "format",
    "search",
    "inspect",
    "preview",
    "approve",
    "serve-board",
    "import-review",
    "permit",
    "fetch",
    "verify",
    "deliver",
)

# Um comando por degrau; `{project}` e `{candidate}` entram já citados.
TEMPLATES = {
    "init-brief": "init-brief --project {project}",
    "brief-invalid": "brief --validate --project {project}",
    "format": "review --project {project}",
    "search": "search --project {project} --query SEARCH_TERMS --intent literal",
    "inspect": ("inspect --project {project} --candidate {candidate} --query NARRATION_OR_TARGET"),
    "preview": ("preview --project {project} --candidate {candidate} --start 0 --end 5"),
    # Fonte de plugin que só entrega o arquivo no `fetch` (rota `stage="fetch"`):
    # a prévia é só referência; o arquivo vem depois de approve e permit.
    "preview-reference": ("preview --project {project} --candidate {candidate} --start 0 --end 5 --reference-only"),
    # A mesma prévia de referência para foto: imagem não tem trecho.
    "preview-image-reference": "preview --project {project} --candidate {candidate} --reference-only",
    # Foto não tem trecho: a prévia estática sai sem intervalo nenhum.
    "preview-image": "preview --project {project} --candidate {candidate}",
    # IDs explícitos, nunca `--all`: "aprovei todos" quer dizer "os que você me
    # mostrou", e só quem mostrou sabe quais foram. Repita `--candidate` por item.
    "approve": (
        'approve --project {project} --candidate {candidate} --by NAME --channel chat --statement "THEIR EXACT WORDS"'
    ),
    # Rota do board: sobe o servidor sozinho e devolve a URL; a importação depois
    # não precisa de caminho de arquivo, porque a página grava dentro do projeto.
    "serve-board": "serve --project {project} --background",
    "import-review": "import-review --project {project} --by NAME",
    "permit": "permit --project {project} --candidate {candidate} --evidence REAL_EVIDENCE",
    "fetch": "fetch --project {project} --candidate {candidate}",
    "verify": "verify --project {project}",
    "deliver": "deliver --project {project}",
    # Fora de STEPS: só aparece com ROTEIRO.md do getbrolls fora de sincronia com o BRIEF.md.
    "roteiro-sync": "roteiro --action sync --project {project}",
    # Roteiro sem revisão válida: o check mostra o review.sha256 que o `review` pede.
    "roteiro-check": "roteiro --action check --project {project}",
}


def command_for(step, project, candidate=None):
    """Comando absoluto deste degrau: CLI da skill e o mesmo `--project` que o chamador usa.

    O caminho vai como veio (já absoluto em `status`), sem `resolve()`: assim
    `do.command` e `payload["project"]` combinam mesmo com link simbólico no meio.
    """
    template = TEMPLATES.get(step)
    if template is None:
        return None
    return (
        _paths.cli_prefix_text()
        + " "
        + template.format(
            project=_paths.quote_arg(str(project)),
            candidate=_paths.quote_arg(candidate) if candidate else "ID",
        )
    )


def roteiro_check_step(project):
    """`summary.do` de quem acabou de criar o roteiro (`roteiro --action new`, `init --recipe`): o `check`."""
    return {
        "step": "roteiro-check",
        "why": "The script was just created: the check goes through the scenes and shows the review hash.",
        "command": command_for("roteiro-check", project),
        "url": None,
        "for_human": "Write the line of each scene in ROTEIRO.md. Then I will check the script and show it to you.",
        "blocking_human": False,
    }


def _counts(state):
    keys = (
        "candidates",
        "previews",
        "pending",
        "rejected",
        "approved",
        "permitted",
        "delivered",
        "verified",
    )
    return {key: (state.get("counts") or {}).get(key, 0) for key in keys}


def flow_complete(state, counts):
    """Todo item aprovado virou arquivo conferido e já está em `entrega/`?

    É o estado que a pessoa chama de "acabou". Candidato sem prévia que ninguém
    decidiu não conta: ele é rascunho do agente, não pendência do humano. Já item
    **com prévia** e sem decisão conta, e trava: a pessoa viu aquele quadro e ainda
    não disse nada sobre ele. Chamar isso de "fluxo completo" apagaria a parada
    obrigatória da revisão humana, que é a guarda central desta skill.
    """
    approved = counts["approved"]
    if not approved or counts["pending"]:
        return False
    return (
        counts["permitted"] >= approved
        and counts["delivered"] >= approved
        and counts["verified"] >= counts["delivered"]
        and not state.get("undelivered")
    )


def leftovers(state, counts):
    """Candidatos sem prévia e sem decisão: viram aparte, nunca próximo passo.

    Quem tem prévia e ainda não foi decidido fica **fora** desta conta: aquilo é
    decisão humana pendente, e vira degrau próprio — nunca um "ignore se quiser".
    """
    val = state.get("undecided")
    if val is None:
        val = counts["candidates"] - counts["approved"] - counts["rejected"] - counts["pending"]
    return max(0, int(val))


def leftover_aside(count):
    """Frase do aparte: quem sobrou não vira tarefa, só nota de rodapé."""
    if not count:
        return ""
    noun = "candidate" if count == 1 else "candidates"
    verb = "was" if count == 1 else "were"
    return (
        f" {count} {noun} {verb} left without a decision. Use `reject` on what you will not use, "
        "or ignore it: it does not block anything."
    )


def _pending_preview(state, counts):
    """Quantos itens ainda em jogo estão sem quadro; o rejeitado não conta."""
    val = state.get("pending_preview")
    if val is None:
        return counts["candidates"] - counts["previews"]
    return int(val)


def step_candidate(state, step):
    """Item que este degrau pode nomear — nunca um de outra etapa, nunca um rejeitado.

    Quem lê o estado entrega `candidates` com um id por degrau. Sem esse mapa (estado
    antigo), cai no `candidate` único de antes.
    """
    chosen = (state.get("candidates") or {}).get(step)
    return chosen or state.get("candidate")


def _action(  # noqa: PLR0913, PLR0917 - existing size; one field per key of the returned guidance-step dict
    step,
    why,
    for_human,
    state,
    url=None,
    blocking_human=False,
    command=None,
):
    return {
        "step": step,
        "why": why,
        "command": command if command is not None else command_for(step, state["project"], step_candidate(state, step)),
        "url": url,
        "for_human": for_human,
        "blocking_human": blocking_human,
    }


def _inspect_command(state):
    """`inspect` do degrau; com o beat conhecido, a `--query` já sai com a fala dele."""
    command = command_for(
        "inspect",
        state["project"],
        state.get("inspect_candidate") or step_candidate(state, "inspect"),
    )
    query = state.get("inspect_query")
    if command and query:
        command = command.replace("--query NARRATION_OR_TARGET", "--query " + _paths.quote_arg(query))
    return command


def _library_hint():
    """Lembrete da biblioteca só quando ela existe de fato; nunca altera o comando."""
    from . import library

    try:
        # lenient: hint text only, inside try/except OSError
        if library.enabled() and library.index_path().exists():
            return " I will check the library (`library --search`) for what already worked in other videos."
    except OSError:
        pass
    return ""


def _missing_beat_phrase(beat):
    """O que dizer sobre um beat sem candidato — sem prometer o que a guarda proíbe.

    Beat literal tem alvo nomeado: buscar é o passo certo. Beat ilustrativo não tem
    fonte literal nenhuma, e oferecer "vou buscar material" ali empurra para o
    preenchimento — a skill inteira existe para não fazer isso. Nesse caso o passo
    real é humano: falta o fato (entidade, data, link) ou o material da própria pessoa.
    """
    name = beat["id"]
    unavailable = list(beat.get("unavailable") or [])
    if unavailable and beat.get("unavailable_note"):
        # As fontes sem chave são as únicas que sobraram depois das buscas vazias.
        return f'The beat "{name}" is on hold because of the configuration. ' + beat["unavailable_note"]
    if unavailable:
        # Nada aqui é dúvida sobre o trecho: falta chave de API nesta máquina. Pedir
        # "a empresa, a data" mandaria a pessoa responder uma pergunta que não é a dela.
        from .brief import unavailable_phrase

        return (
            f'The beat "{name}" is on hold because of the configuration, not because information is missing. '
            + unavailable_phrase(unavailable)
        )
    if (beat.get("intent") or "literal") == "literal":
        return f'The beat "{name}" has no footage yet. I will search for it now and show you the options.'
    return (
        f'The beat "{name}" does not name anything that I can look for in a real source, and I '
        "will not use an approximate image to fill the gap. Tell me what is missing (the "
        "company, the date, the link, the person), or send me your own footage for this "
        "shot. If none of that exists, this beat stays on record as having no source."
    )


# Quantos beats travados entram na lista antes de virar "(+N)". O resto do texto
# ocupa três linhas, então este teto mantém a mensagem inteira em oito linhas.
MAX_BLOCKED_LISTED = 5


def _blocked_closing(many):
    fact = "those facts" if many else "that fact"
    files = "your own files for those shots" if many else "your own file for that shot"
    them = "those shots" if many else "that shot"
    return (
        f"Tell me {fact} (the name, the date, the company, the link to the page), or send me "
        f"{files}. Until then I will not search for footage for {them}, because any image that I "
        "chose would be my own approximation, not what you meant."
    )


def blocked_beats_question(beats):
    """Todos os beats travados numa pergunta só, nunca promessa de busca.

    `blocked_reason` existe justamente porque falta um fato que a skill não pode
    inventar. Responder "vou buscar" ali é o preenchimento que esta skill não faz.
    E citar só o primeiro travado faz a pessoa responder uma pergunta, voltar, e
    descobrir a próxima: a lista inteira vem de uma vez, para ela resolver de uma vez.
    """
    listed = list(beats)[:MAX_BLOCKED_LISTED]
    rest = len(beats) - len(listed)
    lines = [f'- "{beat["id"]}": {beat["reason"]}'.rstrip() for beat in listed]
    if rest:
        lines.append(f"- (+{rest} more blocked beat(s) in BRIEF.md)")
    head = (
        f'The beat "{listed[0]["id"]}" is blocked, waiting for you:'
        if len(beats) == 1
        else f"{len(beats)} beats of the brief are blocked, waiting for you:"
    )
    if len(beats) == 1:
        # Um só não vira lista: a frase corrida lê melhor e diz a mesma coisa.
        return f"{head} {listed[0]['reason']} {_blocked_closing(False)}"
    return "\n".join([head, *lines, _blocked_closing(True)])


def blocked_beats_reason(beats):
    """`why` do degrau: quantos travaram e quais são, sem repetir os motivos."""
    names = ", ".join(f'"{beat["id"]}"' for beat in list(beats)[:MAX_BLOCKED_LISTED])
    rest = len(beats) - min(len(beats), MAX_BLOCKED_LISTED)
    if len(beats) == 1:
        return f"The beat {names} is blocked, waiting for a fact that only you have: {beats[0]['reason']}"
    return (
        f"{len(beats)} beats of the brief are blocked, waiting for facts that only you have: "
        + names
        + (f" and {rest} more." if rest else ".")
    )


def board_url(state):
    """Endereço real do Storyboard, e só quando o servidor desta sessão está no ar.

    `serve --background` cai numa porta livre quando a padrão está ocupada, então
    endereço fixo mentiria. Sem servidor no ar não há porta para prometer: quem
    imprime o endereço certo é o próprio `serve`. Quem lê o estado é quem preenche
    `board_url`; aqui nada é consultado nem gravado.
    """
    url = state.get("board_url")
    return url if isinstance(url, str) and url else None


def _board_phrase(url):
    """Como falar do board: com o endereço vivo, ou prometendo o que `serve` imprimir."""
    if url:
        return f"the Storyboard is already up at {url}"
    return (
        "I will start the Storyboard with `serve --background` and send you the address that "
        "this command prints (the port changes when the default one is busy)"
    )


def _approve_action(state, pending=0):
    """Degrau da decisão humana: board quando a página existe, chat sempre."""
    board = bool(state.get("review_page"))
    url = board_url(state) if board else None
    return _action(
        "approve",
        (
            f"{pending} shot(s) with a preview are waiting for a person's decision."
            if pending
            else "No shot is approved: a person's explicit decision is missing."
        ),
        (
            f"Now it is your turn: {_board_phrase(url)}. Decide there and click “Save "
            "decisions”. Your decisions stay inside the project: come back here, say “saved”, "
            "and I will run `import-review --by YOUR NAME`. If you prefer the chat, tell me who "
            "approves and the exact words. Without that I will not collect anything."
            if board
            else "Now it is your turn: open the Storyboard and save the decisions, or tell "
            "me here in the chat who approves and the exact words of the approval. Without "
            "that I will not collect anything."
        ),
        state,
        url=url,
        blocking_human=True,
        # O comando tem que fazer o que o degrau diz. Entregar `serve` sob o degrau
        # `approve` fazia o agente subir servidor achando que estava aprovando; a rota
        # do board continua na frase e na `url`, que é onde ela de fato acontece.
        command=None,
    )


def _approved_work(state, counts):
    """Há item aprovado ainda a caminho de `entrega/` (permit, fetch, verify, deliver)?"""
    approved = counts["approved"]
    return bool(approved) and (
        counts["permitted"] < approved
        or counts["delivered"] < counts["permitted"]
        or counts["verified"] < counts["delivered"]
        or bool(state.get("undelivered"))
    )


def _exhausted_action(state, beat):
    """Beat com todas as fontes pesquisáveis e buscas vazias: pergunta para a pessoa, sem comando."""
    from .brief import exhausted_phrase

    sources = list(beat["exhausted"])
    phrase = beat.get("note") or exhausted_phrase(
        {"id": beat["id"], "allowed_sources": beat.get("allowed_sources") or sources},
        sources,
        beat.get("queries") or [],
    )
    return _action(
        "brief-exhausted",
        f'The beat "{beat["id"]}" was already searched for in every source that can be searched '
        f"({', '.join(sources)}), with no result.",
        phrase,
        state,
        blocking_human=True,
        command=None,
    )


def _resolve_action(state, beat):
    """Beat sem fonte com busca por API: a pessoa traz o link ou o arquivo, e eu registro."""
    from .brief import WAY_OUT, resolve_routes

    sources = ", ".join(beat.get("allowed_sources") or [])
    routes = resolve_routes(beat["id"], beat.get("allowed_sources") or [])
    ask = f'The beat "{beat["id"]}" only accepts footage that I cannot search for ({sources}). {routes}'
    return _action(
        "brief-resolve",
        f'The beat "{beat["id"]}" has no source with an API search; the footage comes in by link or file.',
        f"{ask} {WAY_OUT}",
        state,
        blocking_human=True,
        command=beat["resolve"],
    )


def _unavailable_action(state, beat):
    """Beat que só sobra em fonte sem chave de API: diz qual chave, sem comando que falharia."""
    from .brief import WAY_OUT

    keys = ", ".join(dict.fromkeys(entry["env_key"] for entry in beat["unavailable"]))
    return _action(
        "brief-unavailable",
        f'The beat "{beat["id"]}" can only be searched for now in a source whose API key is missing: {keys}.',
        f"{_missing_beat_phrase(beat)} {WAY_OUT}",
        state,
        blocking_human=True,
        command=None,
    )


def _done_action(state, counts):
    """Fim de fluxo: o que sobrou sem decisão entra como aparte, nunca como tarefa."""
    aside = leftover_aside(leftovers(state, counts))
    return _action(
        "done",
        "Every approved shot is collected, permitted and checked." + aside,
        "All done: every approved shot is collected, permitted, checked and organized in `entrega/`." + aside,
        state,
        command=None,
    )


def _brief_still_helps(counts):
    """Sem BRIEF.md, o plano só é o próximo passo antes da primeira prévia.

    Até ali o brief muda o que buscar. Com prévia na mesa, vale a regra do resto da
    escada: a decisão humana pendente ganha, e depois dela o fluxo real (aprovar,
    permitir, coletar) segue sem exigir um plano que não muda mais a escolha.
    """
    return not counts["previews"] and not counts["approved"]


def _init_brief_action(state, counts):
    """Degrau do brief ausente, com a frase certa para projeto vazio ou já em curso."""
    if not counts["candidates"]:
        for_human = (
            "Before I search for anything, we need the plan of the video. Run "
            "`/get-brolls:get-brolls-brief` and I will ask you the questions, or run `init-brief` to "
            "create the template and fill it in by hand."
        )
    else:
        for_human = (
            "The project already has candidates, but it does not have the plan of the video "
            "(BRIEF.md) yet, which says what each shot must show. Run `/get-brolls:get-brolls-brief` and "
            "I will ask you the questions, or run `init-brief` to create the template and fill it in by hand."
        )
    return _action(
        "init-brief",
        "The project does not have a BRIEF.md yet, so nothing defines what to search for.",
        for_human,
        state,
    )


def _brief_status(state, counts):
    """Resolve o brief do estado: devolve (brief, conflicts, ação antecipada ou None)."""
    brief = state.get("brief")
    conflicts = list((brief or {}).get("conflicts") or [])
    if brief is None:
        if _brief_still_helps(counts):
            return {}, conflicts, _init_brief_action(state, counts)
        # Sem brief e com a escolha já feita: o plano não muda mais nada, e repetir
        # "antes de buscar" depois da entrega diria à pessoa que nada aconteceu.
        # A escada segue pelo estado real, sem beats a cobrir.
        return {}, conflicts, None
    if brief.get("error"):
        # Arquivo existe e está errado: corrigir é diferente de começar do zero.
        action = _action(
            "brief-invalid",
            f"BRIEF.md exists but did not pass validation: {labels.text(brief['error'])}",
            "The project's BRIEF.md has a problem that I need you to solve before I search. "
            "I will run the validation and tell you exactly which line to fix.",
            state,
        )
        return brief, conflicts, action
    return brief, conflicts, None


def _format_pending_action(state, counts, conflicts):
    """Degrau `format`: regras/brief mudaram o formato-alvo de itens já decididos."""
    # `review` só faz sentido quando existe algo decidido para revisar de novo; num
    # projeto vazio o conflito de formato vira um aviso colado no degrau de busca.
    if not (state.get("format_pending") or (conflicts and counts["approved"])):
        return None
    detail = f" Also: {conflicts[0]}" if conflicts else ""
    return _action(
        "format",
        "The editorial rules (or the brief) changed the target format of shots that were already decided.",
        "The target format changed, so the old approvals are no longer valid for the new "
        "cut. Generate the preview and the Storyboard again, and tell me your decision before "
        "I collect anything." + detail,
        state,
        blocking_human=True,
    )


def _missing_beat_action(state, missing, busy):
    """Primeiro beat do brief ainda sem candidato (pulando esgotado/dependente-de-pessoa ocupado)."""
    for entry in missing:
        # Na ordem do brief: o beat esgotado espera a cadeia dos aprovados, e o beat que
        # depende da pessoa (chave de API, link ou arquivo) só passa na frente enquanto
        # nenhum aprovado estiver a caminho da entrega.
        waits_for_person = entry.get("unavailable") or entry.get("resolve")
        if entry.get("exhausted") or (waits_for_person and busy):
            continue
        if entry.get("unavailable"):
            return _unavailable_action(state, entry)
        if entry.get("resolve"):
            return _resolve_action(state, entry)
        return _action(
            "brief-search",
            f'The beat "{entry["id"]}" of the brief has no recorded candidate yet.',
            _missing_beat_phrase(entry),
            state,
            command=entry.get("search") or command_for("search", state["project"]),
        )
    return None


def _pending_or_blocked_action(state, counts, brief):
    """Degraus `approve`/`roteiro-sync`/`brief-blocked`, na ordem em que ganham dos demais."""
    # Decisão humana pendente ganha de todo degrau de trabalho do agente — inclusive
    # de "beat sem candidato". Com prévia na mesa esperando alguém decidir, mandar
    # buscar mais material empurra a pessoa para uma pilha maior em vez da parada
    # obrigatória da revisão, que é a guarda central desta skill. Só o conflito de
    # formato passa na frente, porque ele invalida a própria decisão que seria tomada.
    if counts["pending"] > 0:
        return _approve_action(state, counts["pending"])
    if brief.get("roteiro_sync") and brief.get("roteiro_skeleton"):
        # O roteiro ainda tem o texto do `roteiro new`: review e sync recusam, e buscar com ele não tem alvo.
        scenes = ", ".join(brief["roteiro_skeleton"])
        return _action(
            "roteiro-check",
            f"ROTEIRO.md still has the starter text of `roteiro --action new` (scenes: {scenes}): "
            "review and sync refuse it until it is replaced.",
            "Edit ROTEIRO.md: replace the text in braces with the real B-roll target and the real line of each "
            "scene, then run `roteiro --action check`.",
            state,
        )
    if brief.get("roteiro_sync") and brief.get("roteiro_unreviewed"):
        # O sync recusa roteiro sem revisão: primeiro o check (que mostra o hash) e o review.
        return _action(
            "roteiro-check",
            "BRIEF.md does not reflect ROTEIRO.md yet, and the person has not reviewed the current script: "
            "sync would refuse it.",
            "Before I search, I will check ROTEIRO.md and show you the text. With your approval, I will "
            "record the review and run the sync that creates the beats.",
            state,
            blocking_human=True,
        )
    if brief.get("roteiro_sync"):
        # Com ROTEIRO.md, quem cria os beats é o sync: buscar beat velho (ou nenhum) não tem alvo.
        return _action(
            "roteiro-sync",
            "BRIEF.md does not reflect ROTEIRO.md yet (it was never synced, or the script changed after the sync): "
            "the beats come from the sync of the script.",
            "The beats of the brief do not follow the current script yet. Review ROTEIRO.md with me and, with "
            "your approval, I will run the sync that updates the beats before I search for anything.",
            state,
            blocking_human=True,
        )
    blocked = list(brief.get("blocked") or [])
    if blocked:
        return _action(
            "brief-blocked",
            blocked_beats_reason(blocked),
            blocked_beats_question(blocked),
            state,
            blocking_human=True,
            command=None,
        )
    return None


def _ladder_before_candidates(state, counts, brief, conflicts):
    """Degraus que antecedem qualquer prévia: brief, aprovação pendente, busca de beats."""
    action = _format_pending_action(state, counts, conflicts)
    if action is not None:
        return action
    missing = list(brief.get("missing") or [])
    action = _pending_or_blocked_action(state, counts, brief)
    if action is not None:
        return action
    # Beat com todas as fontes já vazias sai da fila de busca: sugerir de novo o mesmo
    # comando é o laço que prendia o `status` num beat sem resultado. A pergunta que
    # ele vira só entra depois da cadeia dos aprovados (ver `_exhausted_action`).
    # O mesmo vale para o beat cujas fontes restantes só respondem com chave de API:
    # o `search` genérico que sobraria ali volta com erro e prende a escada do mesmo jeito.
    busy = _approved_work(state, counts)
    action = _missing_beat_action(state, missing, busy)
    if action is not None:
        return action
    exhausted = [entry for entry in missing if entry.get("exhausted")]
    if exhausted and not busy:
        return _exhausted_action(state, exhausted[0])
    if not counts["candidates"]:
        warning = f" Before that, solve this: {conflicts[0]}" if conflicts else ""
        return _action(
            "search",
            "No candidate is recorded in the project yet."
            + (f" Pending conflict: {conflicts[0]}" if conflicts else ""),
            "There is no candidate in the project yet. I will search the sources and "
            "show you what comes up." + _library_hint() + warning,
            state,
        )
    return None


def _approved_chain_action(state, counts):
    """Degraus permit/fetch/verify/deliver para quem já tem itens aprovados."""
    if not counts["approved"]:
        return None
    if counts["permitted"] < counts["approved"]:
        per_item = state.get("rights_mode", "per_item_evidence") == "per_item_evidence"
        return _action(
            "permit",
            "Some approved shots do not have their real conditions of use on record yet.",
            (
                "The right to use each approved shot is not on record yet. Tell me the real "
                "condition of the source (license, authorization, contact) and I will record it."
                if per_item
                else "I will record the conditions of use of the approved shots with the declaration that "
                "is already in RULES.md."
            ),
            state,
            blocking_human=per_item,
        )
    if counts["delivered"] < counts["permitted"]:
        return _action(
            "fetch",
            "Some approved and permitted shots do not have their final cut collected yet.",
            "Everything is decided and permitted. I will collect the final cuts now.",
            state,
        )
    if counts["verified"] < counts["delivered"]:
        return _action(
            "verify",
            "Some collected files have not been checked for integrity yet.",
            "I collected the cuts. Now I will check that every file opens and is intact.",
            state,
        )
    if state.get("undelivered"):
        # `brolls/` guarda por hash; quem abre a pasta precisa de nome de gente.
        return _action(
            "deliver",
            "A checked file is not yet in entrega/, the folder that the person opens.",
            "I will organize the checked clips in `entrega/`, one folder per beat, with the "
            "contact sheet and the origin of each clip next to it. That is the folder that you "
            "drag into the editor.",
            state,
        )
    return None


def _pending_preview_action(state):
    """Degrau `preview` (ou `inspect` antes dele) para quem ainda tem candidato sem prévia."""
    if state.get("duration_unknown"):
        # Sem saber a duração, qualquer intervalo é chute — e baixar trecho errado
        # custa pedido à fonte. `inspect` responde isso de graça, antes da prévia.
        return _action(
            "inspect",
            "A candidate has no known duration: analyzing the source (chapters, captions, "
            "times in the description) shows where to look before asking for media.",
            "Before I generate a preview, I will analyze the source to find the duration and "
            "the minute that shows what you asked for, so that the shot does not come from a guess.",
            state,
            command=_inspect_command(state),
        )
    preview_candidate = step_candidate(state, "preview")
    if preview_candidate and preview_candidate in (state.get("reference_only") or ()):
        return _action(
            "preview",
            "A candidate without a preview comes from a source that delivers the file only in "
            "`fetch` (downloading uses a license or quota): its preview is for reference only, "
            "and `inspect` and a preview with media are refused.",
            "This source delivers the file only after your approval and the conditions of use. "
            "I will record the reference preview (thumbnail and range) so that you can decide; "
            "then approve, permit and fetch.",
            state,
            command=command_for(
                "preview-image-reference" if state.get("preview_image") else "preview-reference",
                state["project"],
                preview_candidate,
            ),
        )
    if state.get("preview_image"):
        # Foto não tem duração nem trecho: nem `inspect` nem `--start/--end`
        # valem aqui, e mandar para eles deixava o fluxo andando em círculo.
        return _action(
            "preview",
            "A photo has no preview yet, and without a preview nobody can decide. A still image "
            "has no range: the preview takes no --start/--end and is the poster of the photo itself.",
            "I will generate the preview of the photo that has no frame yet (it is the image "
            "itself, still), so that you can see it before you decide.",
            state,
            command=command_for("preview-image", state["project"], step_candidate(state, "preview")),
        )
    return _action(
        "preview",
        "Some candidates have no preview yet, and without a preview nobody can decide. The range "
        "in the command is valid only after `inspect`: the real one comes from what the source says "
        "(chapters/captions) and from what the contact sheet shows, never from a guess.",
        "I will generate the preview of the candidates that have no frame yet, so that you can see "
        "them before you decide. Run `inspect` first if you do not know yet where the shot is: the "
        "`--start`/`--end` here is only a starting point, confirmed in the contact sheet of the "
        "source before you approve.",
        state,
    )


def _ladder_after_candidates(state, counts):
    """Degraus que seguem à existência de candidatos: entrega completa, cadeia do aprovado, prévia."""
    if flow_complete(state, counts):
        # O estado humano vem antes do rascunho do agente: com a entrega pronta e
        # conferida, mandar inspecionar um candidato descartado diria à pessoa que o
        # vídeo dela não acabou quando acabou.
        return _done_action(state, counts)
    # Item aprovado segue para permit/fetch/verify/deliver antes de qualquer prévia
    # nova: quem sobrou sem quadro é rascunho do agente (ver `flow_complete`), e
    # pedir prévia dele deixava o aprovado parado no meio do caminho.
    action = _approved_chain_action(state, counts)
    if action is not None:
        return action
    if _pending_preview(state, counts) > 0:
        return _pending_preview_action(state)
    if not counts["approved"]:
        return _approve_action(state)
    return _done_action(state, counts)


def next_action(state):
    """Único passo que faz sentido agora, com a frase para repassar sem parafrasear.

    `state` = {project, counts, format_pending, brief, review_page, board_url,
    rights_mode, candidate, duration_unknown, inspect_candidate}. `board_url` só
    vem preenchido quando o servidor do Storyboard está no ar. `brief` é None
    quando o arquivo nem existe, `{"error": "..."}` quando existe mas não passa
    na validação, e {beats, covered, missing[{id, search}], conflicts[]} quando
    está válido.
    """
    counts = _counts(state)
    brief, conflicts, early = _brief_status(state, counts)
    if early is not None:
        return early
    action = _ladder_before_candidates(state, counts, brief, conflicts)
    if action is not None:
        return action
    return _ladder_after_candidates(state, counts)
