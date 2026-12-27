"""Sync do roteiro para os beats do BRIEF.md, e o plano do sync sem escrita.

`run(project, write=False)` é o `plan`: só lê (manifesto com `recover=False`, recusa
se houver gravação interrompida) e nunca levanta por causa de aprovação atingida —
ela vem em `affected_approvals`. `run(project, write=True)` é o `sync`: exige revisão
válida, para diante de alvo mudado em beat aprovado e, com `confirm`, invalida
primeiro no manifesto (journal) e só depois grava ROTEIRO.md e BRIEF.md atômicos,
com cópia `.sync.bak` antes (`.bak` é do `roteiro new --force`: o sync nunca toca).
Só mudar a fala nunca invalida nada: vira aviso.
"""

import json
import logging
from pathlib import Path

from . import effects, logs, roteiro, roteiro_ids
from ._paths import strict_exists, strict_is_dir, strict_is_file
from .brief import brief_path, json_block_spans, read_json_block, validate_brief
from .ledger import Ledger, atomic_write, existing_project_id
from .models import invalidate_approval
from .roteiro_plan import format_problems, full_role, scene_plan
from .roteiro_review import file_form, in_form, review_state
from .rules import load_rules

log = logs.get("roteiro_sync")

OWNED = ("target", "narration", "duration_hint_s")
# Campos da pessoa que descrevem o alvo: continuam dela depois do sync, mas ficam velhos quando o alvo muda.
STALE_FIELDS = (("queries", "the queries"), ("notes", "the notes"))
PENDING = ".pending-transaction.json"
# Cópia do sync; `ROTEIRO.md.bak`/`BRIEF.md.bak` são de `roteiro new --force` e nunca mudam aqui.
SYNC_BAK = ".sync.bak"
REVIEW_MISSING = (
    "The current script has no recorded human review (or it changed after the review). Show the person the text and "
    "the review.sha256 from check, and record the review with "
    '`roteiro --action review --by NAME --channel chat --statement "exact words" --expect REVIEW_SHA256`.'
)


def _refused(reason, exc, **fields):
    """Registra a recusa (`roteiro_refused`: motivo e `error_code`) e devolve `exc` para levantar."""
    return logs.refusal(log, "roteiro_refused", exc, action="sync", reason=reason, **fields)


def _empty_report():
    """Forma do relatório quando o plano para antes de comparar beats (recusa de id); listas novas a cada chamada."""
    return {
        "new": [], "target_changed": [], "speech_changed": [], "retired": [], "reactivated": [],
        "order_changed": False, "problems": [], "warnings": [], "affected_approvals": [], "invalidated": [],
        "beats": [], "total_s": 0.0,
    }  # fmt: skip


def _project_dir(project):
    """Caminho absoluto do projeto."""
    return Path(project).expanduser().resolve()


def ensure_no_pending(project):
    """Leitura nunca conclui gravação alheia: com journal pendente, recusa em vez de ler estado velho."""
    if strict_exists(_project_dir(project) / "brolls" / PENDING):
        raise _refused(
            "pending_transaction",
            ValueError(
                "There is an interrupted write in this project (brolls/.pending-transaction.json), and this command "
                "only reads. Run a command that writes (example: `review --project PROJECT`, which only generates the "
                "Storyboard again) to finish the recovery, and try again."
            ),
        )


def is_scene_beat(beat_id):
    """True quando `beat_id` é um id de cena (`cNN` ou `cNN-a`/`cNN-b`), não um beat manual."""
    return isinstance(beat_id, str) and roteiro.SCENE_BEAT_RE.fullmatch(beat_id) is not None


def out_of_sync(project, active_ids):
    """True quando o BRIEF.md ainda não reflete o roteiro; só lê, sem trava, e nunca levanta.

    Fora de sincronia: sem `brolls/roteiro-state.json` (nunca houve sync), cena sem id,
    ou os beats que o roteiro pede agora diferentes dos beats de cena ativos do brief
    (`active_ids`, na ordem). Roteiro ou estado que não abre também conta, inclusive numa
    pasta sem permissão: a escada manda para o sync, que confere com `strict_*` e mostra o
    erro (`IO_ERROR`). Quem só pergunta (`status`, `brief`, `deliver`) não cai por isso.
    """
    try:
        if not strict_is_file(roteiro_ids.state_path(project)):
            return True
        doc = roteiro.parse(roteiro.load_text(project))
        if any(not scene.scene_id for scene in doc.scenes):
            return True
        planned = [beat["id"] for beat in scene_plan(project, doc)["beats"]]
    except (ValueError, OSError):
        return True
    return planned != [i for i in active_ids if is_scene_beat(i)]


def _active(beats):
    return [b["id"] for b in beats if not b.get("retired")]


def merge_beats(old_beats, planned):
    """(beats novos, relatório). O sync só possui `target`, `narration` e `duration_hint_s`.

    Ordem: beats de cena na ordem do roteiro, depois os manuais (ordem relativa
    mantida), depois os aposentados. `order_changed`: algum beat ativo que continua
    mudou de posição (o próximo deliver renumera `entrega/`).
    """
    by_id = {b.get("id"): b for b in old_beats}
    wanted = {p["id"] for p in planned}
    report = {"new": [], "target_changed": [], "speech_changed": [], "retired": [], "reactivated": []}
    scene_beats = []
    for plan in planned:
        owned = {key: plan[key] for key in OWNED}
        old = by_id.get(plan["id"])
        if old is None:
            report["new"].append(plan["id"])
            scene_beats.append({"id": plan["id"], **owned})
            continue
        if old.get("target") != plan["target"]:
            report["target_changed"].append(plan["id"])
        if (old.get("narration") or None) != plan["narration"]:
            report["speech_changed"].append(plan["id"])
        if old.get("retired"):
            report["reactivated"].append(plan["id"])
        scene_beats.append({**{k: v for k, v in old.items() if k != "retired"}, **owned})
    manual = [b for b in old_beats if not is_scene_beat(b.get("id"))]
    retiring = [b for b in old_beats if is_scene_beat(b.get("id")) and b["id"] not in wanted]
    report["retired"] = [b["id"] for b in retiring if not b.get("retired")]
    merged = scene_beats + manual + [{**b, "retired": True} for b in retiring]
    before, after = _active(old_beats), _active(merged)
    moved = any(before.index(i) != after.index(i) for i in before if i in after)
    return merged, {**report, "order_changed": moved}


def _with_material(report, items):
    """Ids "novos" no BRIEF.md que já têm candidatos no manifesto (id antigo de volta ao roteiro)."""
    shots = {c.get("shot") for c in items}
    return [i for i in report["new"] if i in shots]


def _gated(report, items):
    """Candidatos aprovados que deixam de valer: alvo mudou, ou id "novo" que já tem material no manifesto."""
    ids = set(report["target_changed"]) | set(_with_material(report, items))
    return [c for c in items if c.get("shot") in ids and (c.get("approval") or {}).get("status") == "approved"]


def _brief(project, rules):
    home = _project_dir(project)
    local = home / "BRIEF.md"
    path = brief_path(project)
    # lenient: link refusal; the strict_is_file below raises for a folder it cannot see
    if local.is_symlink():
        real = local.resolve()
        where = f"to {real.relative_to(home)}" if real.is_relative_to(home) else "to a file outside the project"
        raise _refused(
            "brief_link",
            ValueError(
                f"The BRIEF.md of the project is a link {where}: the script sync writes only to a real file. "
                "Replace the link with the real file (copy the content to BRIEF.md) and try again."
            ),
        )
    if path != local:
        where = f"to {path.relative_to(home)}" if path.is_relative_to(home) else "to a file outside the project"
        raise _refused(
            "brief_elsewhere",
            ValueError(
                f"GB_BRIEF_FILE points {where}: the script sync writes only to the BRIEF.md in the project folder. "
                "To go on, delete the variable GB_BRIEF_FILE or move BRIEF.md into the project, "
                "and try again."
            ),
        )
    if not strict_is_file(path):
        raise _refused(
            "brief_missing",
            ValueError(
                "Sync needs a BRIEF.md: the video, the rights and the sources are the person's decisions. Run "
                '`/get-brolls:get-brolls-brief` first (with ROTEIRO.md, the interview writes "beats": []).'
            ),
        )
    data = read_json_block(
        path,
        missing="BRIEF.md must have exactly one ```json block: fix it before sync.",
        syntax="The json block in BRIEF.md has a typing mistake: fix it and run `brief --validate` before sync.",
        not_object="The json block in BRIEF.md must be an object.",
    )
    validate_brief(data, rules, project=project)
    return path, path.read_text(encoding="utf-8"), data


def _replace_block(raw, data):
    """Troca só o miolo do bloco ```json; a prosa em volta fica como estava.

    `raw` vem lido com `\\n`; `_commit` devolve o BOM e o fim de linha do arquivo ao gravar.
    """
    spans = json_block_spans(raw)
    if not spans:
        raise ValueError("BRIEF.md does not have the ```json block that sync replaces: fix it and try again.")
    start, end = spans[0]
    return raw[:start] + json.dumps(data, ensure_ascii=False, indent=2) + raw[end:]


def _stale(old_beats, merge):
    """{beat: frase} dos beats com alvo novo que ainda guardam `queries`/`notes` do alvo antigo."""
    by_id = {b.get("id"): b for b in old_beats}
    stale = {}
    for i in merge["target_changed"]:
        labels = [label for key, label in STALE_FIELDS if (by_id.get(i) or {}).get(key)]
        if labels:
            stale[i] = " and ".join(labels)
    return stale


def _brand_flips(project, doc):
    """{id da cena: alvo} dos `[FULL: x]` que hoje são componente de marca (e por isso não geram beat)."""
    return {s.scene_id: s.layout.args[0] for s in doc.scenes if s.scene_id and full_role(project, s.layout) == "marca"}


def _warnings(plan, merge, gated_beats, with_material, extra):
    """Tudo o que muda sem portão fica visível: troca de comentário de id mantém a revisão válida.

    `extra` = {"stale": {beat: campos velhos}, "brand": {beat: alvo do FULL que virou marca}}.
    """
    warnings = list(plan["warnings"])
    for i in merge["target_changed"]:
        if i in gated_beats:
            warnings.append(f"the target changed in {i}: the approvals of this beat go back to pending")
        else:
            warnings.append(f"the target changed in {i}: the old candidates of this beat may no longer work")
        if i in extra["stale"]:
            warnings.append(
                f"the target changed in {i}: {extra['stale'][i]} are still about the old target; "
                "review them before you search"
            )
    warnings += [
        f"{i} already has earlier candidates in the manifest: check whether they still work for the new target"
        for i in with_material
        if i not in gated_beats
    ]
    warnings += [f"the script line changed in {i}: check whether the clip still works" for i in merge["speech_changed"]]
    for i in merge["retired"]:
        if i in extra["brand"]:
            target = extra["brand"][i]
            warnings.append(
                f'FULL "{target}" became a brand component because assets/marca/{target} exists: '
                f"the beat {i} was retired; its candidates and clips stay"
            )
        else:
            warnings.append(f"{i} left the script: its beat was retired; its candidates and clips stay")
    if merge["order_changed"]:
        warnings.append("the order of the beats changed: the next deliver renumbers the folders of entrega/")
    return warnings


def _ledger(project, write):
    """Manifesto só para leitura; o sync conclui antes uma gravação interrompida (é comando que grava)."""
    brolls = _project_dir(project) / "brolls"
    if write and strict_exists(brolls / PENDING):
        return Ledger(project)
    return Ledger(project, recover=False) if strict_is_dir(brolls) else None


def _prepare(project, write, plugins):
    """Tudo o que plan e sync precisam, sem gravar nada (fora a recuperação de journal do sync)."""
    if not write:
        ensure_no_pending(project)
    text = roteiro.load_text(project)
    doc = roteiro.parse(text, plugins)
    review = review_state(project, doc)
    reviewed = review["reviewed"]
    if write and roteiro.skeleton_refusal(doc):
        raise _refused("skeleton", ValueError(roteiro.skeleton_refusal(doc)), scenes=len(roteiro.skeleton_scenes(doc)))
    if write and not reviewed:
        raise _refused("review_missing", ValueError(REVIEW_MISSING))
    rules = load_rules(project)
    brief_file, raw_brief, brief_data = _brief(project, rules)
    state = roteiro_ids.read_state(project)
    ledger = _ledger(project, write)
    # Todos os beats (aposentados também) e todos os candidatos (qualquer status): id visto nunca volta.
    old_beats = list(brief_data.get("beats") or [])
    ids = roteiro_ids.plan_ids(doc, old_beats, ledger.data["items"] if ledger else [], state)
    return {
        "text": text, "reviewed": reviewed, "review": review, "rules": rules, "brief_file": brief_file,
        "raw_brief": raw_brief,
        "brief_data": brief_data, "ledger": ledger, "state": state, "old_beats": old_beats, "ids": ids,
    }  # fmt: skip


def _commit(project, ctx, hits, new_text, new_data):
    """Ordem de gravação: manifesto (journal) → ROTEIRO.md → BRIEF.md. O estado dos ids vem depois, em `run`."""
    written = []
    if hits:
        for c in hits:
            invalidate_approval(c, bump_revision=True)
        ledger = ctx["ledger"]
        # Manifesto aberto sem recuperação não cria pastas; o journal conclui gravando em candidates/.
        effects.mkdir(ledger.root / "candidates", parents=True, exist_ok=True)
        ledger.save_many("roteiro_target_changed", hits)
        written.append("brolls/manifest.json")
    path = roteiro.roteiro_path(project)
    if new_text != ctx["text"]:
        # ROTEIRO.md pode ser link (nota do Obsidian): grava no arquivo de verdade e o link continua link.
        effects.copy_file(path, path.with_name(path.name + SYNC_BAK))
        atomic_write(path.resolve(), in_form(new_text, file_form(path)))
        written.append(path.name)
    new_raw = _replace_block(ctx["raw_brief"], new_data)
    if new_raw != ctx["raw_brief"]:
        brief_file = ctx["brief_file"]
        effects.copy_file(brief_file, brief_file.with_name(brief_file.name + SYNC_BAK))
        atomic_write(brief_file, in_form(new_raw, file_form(brief_file)))
        written.append(brief_file.name)
    return written


def _base_report(ctx):
    """Campos do relatório de `run` que valem tanto com recusa de id quanto sem ela."""
    ids = ctx["ids"]
    return {
        **_empty_report(), "written": [], "reviewed": ctx["reviewed"], "review": ctx["review"],
        "refusal": ids["refusal"],
        "ids_to_assign": {str(line): i for line, i in ids["assign"].items()},
        "readopted": {str(line): i for line, i in ids["readopted"].items()},
    }  # fmt: skip


def _plan_report(project, ctx, plugins):
    """(relatório, dados para gravar) do plano; o segundo vem None quando há recusa de id (nada para comparar)."""
    base = _base_report(ctx)
    if ctx["ids"]["refusal"]:
        # Recusado, o plano não comparou beats: None, nunca "zero beats" / "0 s".
        return {**base, "beats": None, "total_s": None}, None
    # `apply_ids` recebe o texto de `load_text` (sem BOM, `\n`); o doc reparseado já tem os ids novos.
    new_text = roteiro_ids.apply_ids(ctx["text"], ctx["ids"]["assign"])
    doc = roteiro.parse(new_text, plugins)
    plan = scene_plan(project, doc)
    problems = plan["problems"] + format_problems(project, doc, ctx["rules"], ctx["brief_data"])
    merged, merge = merge_beats(ctx["old_beats"], plan["beats"])
    new_data = {**ctx["brief_data"], "beats": merged}
    validate_brief(new_data, ctx["rules"], project=project)
    items = ctx["ledger"].data["items"] if ctx["ledger"] else []
    hits = _gated(merge, items)
    warnings = _warnings(
        plan, merge, {c["shot"] for c in hits}, _with_material(merge, items),
        {"stale": _stale(ctx["old_beats"], merge), "brand": _brand_flips(project, doc)},
    )  # fmt: skip
    result = {
        **base, **merge, "problems": problems, "warnings": warnings,
        "affected_approvals": [{"candidate": c["id"], "beat": c["shot"]} for c in hits],
        "invalidated": [], "beats": _active(merged), "total_s": plan["total_s"],
    }  # fmt: skip
    return result, {"new_text": new_text, "doc": doc, "hits": hits, "new_data": new_data}


def _finish_write(project, ctx, result, write_ctx, confirm):
    """Continuação do `sync` depois do plano: confere os portões e grava (manifesto, ROTEIRO.md, BRIEF.md, estado)."""
    problems = result["problems"]
    if problems:
        raise _refused(
            "problems",
            ValueError("The script still needs fixing; sync writes nothing:\n" + "\n".join(problems)),
            problems=len(problems),
        )
    hits = write_ctx["hits"]
    if hits and not confirm:
        listed = ", ".join(f"{c['id']} ({c['shot']})" for c in hits)
        raise _refused(
            "approvals_affected",
            ValueError(
                f"The script changes the target of beats that are already approved: {listed}. Tell the person that "
                "these approvals go back to pending. If they agree, run it again with --confirm-target-change."
            ),
            approvals=len(hits),
        )
    written = _commit(project, ctx, hits, write_ctx["new_text"], write_ctx["new_data"])
    new_state = roteiro_ids.next_state(ctx["state"], write_ctx["doc"], ctx["ids"]["next_id"])
    # Sem o arquivo, o `status` acharia que o sync nunca rodou (roteiro sem cena nenhuma).
    if new_state != ctx["state"] or not strict_is_file(roteiro_ids.state_path(project)):
        roteiro_ids.write_state(project, new_state)
        written.append(f"brolls/{roteiro_ids.STATE_FILE}")
    logs.event(
        log,
        logging.INFO,
        "roteiro_sync",
        projeto_id=existing_project_id(project),
        beats_criados=len(result["new"]),
        beats_alterados=len(set(result["target_changed"]) | set(result["speech_changed"])),
        beats_aposentados=len(result["retired"]),
    )
    return {**result, "written": written, "invalidated": [c["id"] for c in hits]}


def run(project, write=False, confirm=False, plugins=None):
    """`plan` (write=False) ou `sync` (write=True); devolve o relatório do que muda."""
    plugins = roteiro.enabled_plugins() if plugins is None else plugins
    ctx = _prepare(project, write, plugins)
    result, write_ctx = _plan_report(project, ctx, plugins)
    if write_ctx is None:
        if write:
            raise _refused("plan_refused", ValueError(result["refusal"]))
        return result
    if not write:
        return result
    return _finish_write(project, ctx, result, write_ctx, confirm)
