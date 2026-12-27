"""Subcomandos `roteiro` e `assets`: organização do conteúdo, fora do portão de formato.

`roteiro --action check|plan` e `assets` só leem (entram em `READ_ONLY_ACTIONS`);
`new`, `review` e `sync` gravam com a trava exclusiva de sempre. ROTEIRO.md pode ser
link (nota do Obsidian): quem grava escreve no arquivo de verdade e o link continua link.
"""

import logging
import time
from pathlib import Path

from . import assets, effects, labels, layout, logs, roteiro, roteiro_plan, roteiro_review, roteiro_sync
from ._paths import strict_exists, strict_is_file, strict_lexists
from .brief import brief_path, load_brief
from .guidance import roteiro_check_step
from .ledger import atomic_write
from .rules import load_rules, seed_project_rules

log = logs.get("roteiro_commands")

NEW_FOLDERS = ("aroll", *(f"assets/{name}" for name in layout.ASSET_FOLDERS))
BACKUP_SUFFIX = ".bak"


def _refused(action, reason, exc, **fields):
    """Registra a recusa (`roteiro_refused`: ação, motivo e `error_code`) e devolve `exc` para levantar.

    Nunca o tema, o caminho nem o texto do roteiro: só o motivo e contagens.
    """
    return logs.refusal(log, "roteiro_refused", exc, action=action, reason=reason, **fields)


def skeleton(genero, tema):
    """Esqueleto do gênero: frontmatter + uma cena por etapa, com `{placeholders}` que o `check` aponta."""
    if genero not in roteiro.GENRES:
        raise _refused(
            "new",
            "genre_unknown",
            ValueError(f'Unknown genre "{genero}"; use one of: {", ".join(roteiro.GENRES)}.'),
        )
    if not (tema or "").strip() or any(ch in tema for ch in "\r\n"):
        raise _refused("new", "tema_invalid", ValueError("Give --tema on a single line."))
    spec = roteiro.GENRES[genero]
    safe = tema.strip().replace('"', '\\"')
    head = [
        "---", "type: roteiro", f"genero: {genero}", f'aspecto: "{spec["aspecto"]}"',
        f'tema: "{safe}"', "legenda: true", "status: draft", "---", "",
    ]  # fmt: skip
    body = []
    for title, directive, speech in spec["cenas"]:
        body += [f"## {title}", directive, speech, ""]
    return "\n".join(head + body)


def _backup_path(path):
    """`ROTEIRO.md.bak`; se ele já existe, `ROTEIRO.md.<AAAAmmdd-HHMMSS>.bak` — nunca sobrescreve cópia."""
    first = path.with_name(path.name + BACKUP_SUFFIX)
    if not strict_lexists(first):
        return first
    stamp = time.strftime("%Y%m%d-%H%M%S")
    candidate, n = path.with_name(f"{path.name}.{stamp}{BACKUP_SUFFIX}"), 2
    while strict_lexists(candidate):
        candidate, n = path.with_name(f"{path.name}.{stamp}-{n}{BACKUP_SUFFIX}"), n + 1
    return candidate


def _new(args):
    if not args.genero or not (args.tema or "").strip():
        raise _refused("new", "missing_args", ValueError("roteiro --action new needs --genero and --tema."))
    path = roteiro.roteiro_path(args.project)
    problem = roteiro.path_problem(path)
    if problem:
        # Link quebrado ou pasta: nem com --force (não há o que copiar para o .bak).
        raise _refused("new", "path_problem", ValueError(problem))
    if strict_exists(path) and not args.force:
        raise _refused(
            "new",
            "exists",
            ValueError(
                "ROTEIRO.md already exists. Edit what is there, or use --force to start over from the starter text."
            ),
        )
    text = skeleton(args.genero, args.tema)
    effects.mkdir(path.parent, parents=True, exist_ok=True)
    backup = None
    if strict_exists(path):
        backup = _backup_path(path)
        effects.copy_file(path, backup)
    atomic_write(path.resolve(), text)
    root = Path(args.project).expanduser().resolve()
    for folder in NEW_FOLDERS:
        effects.mkdir(root / folder, parents=True, exist_ok=True)
    video_format = roteiro.ASPECT_TO_FORMAT[roteiro.GENRES[args.genero]["aspecto"]]
    rules = seed_project_rules(root, video_format)
    line = "Created ROTEIRO.md: write the line of each scene and run roteiro --action check."
    if rules:
        line += f' Created RULES.md in "{video_format}", the format of the script.'
    if backup:
        line += f" The previous script is in {backup.name}."
    logs.event(
        log,
        logging.INFO,
        "roteiro_new",
        genero=args.genero,
        scenes=len(roteiro.GENRES[args.genero]["cenas"]),
        backup=backup is not None,
        rules_seeded=rules is not None,
    )
    return {
        "roteiro": str(path),
        "backup": str(backup) if backup else None,
        "rules": str(rules) if rules else None,
        "folders": list(NEW_FOLDERS),
        "summary": {"line": line, "do": roteiro_check_step(args.project)},
    }


def _brief_for_check(project):
    """(dados do BRIEF.md, aviso) só para conferir o aspecto; o check nunca cai por causa do brief."""
    if not strict_is_file(brief_path(project)):
        return None, None
    try:
        data = load_brief(project)
    except ValueError as exc:
        return None, f"BRIEF.md could not be read to check the aspect ratio: {labels.reason(exc)}"
    if not isinstance(data, dict):
        return None, "BRIEF.md could not be read to check the aspect ratio: the json block is not an object."
    try:
        roteiro_plan.brief_delivery_format(data)
    except ValueError as exc:
        return None, str(exc)
    return data, None


def _check(args):
    roteiro_sync.ensure_no_pending(args.project)
    doc = roteiro.parse(roteiro.load_text(args.project))
    plan = roteiro_plan.scene_plan(args.project, doc)
    brief_data, brief_warning = _brief_for_check(args.project)
    # Ninguém escolheu formato (sem RULES.md no projeto): vale o aspecto do roteiro —
    # a mesma regra do `sync` e do `export`.
    problems = plan["problems"] + roteiro_plan.format_problems(args.project, doc, load_rules(args.project), brief_data)
    if problems:
        raise _refused(
            "check",
            "problems",
            ValueError("ROTEIRO.md needs fixing:\n" + "\n".join(problems)),
            problems=len(problems),
        )
    warnings = plan["warnings"] + ([brief_warning] if brief_warning else [])
    left = roteiro.skeleton_scenes(doc)
    if left:
        # Aviso, não erro: a pessoa pode salvar rascunho; review e sync é que recusam.
        warnings.append(f"{SKELETON_CODE}: {roteiro.skeleton_refusal(doc)}")
    review = roteiro_review.review_state(args.project, doc)
    logs.event(
        log,
        logging.INFO,
        "roteiro_check",
        scenes=len(plan["scenes"]),
        total_s=plan["total_s"],
        warnings=len(warnings),
        skeleton_scenes=len(left),
        reviewed=review["reviewed"],
    )
    line = f"{len(plan['scenes'])} scene(s), ~{plan['total_s']} s, {len(warnings)} warning(s); " + (
        "the review is valid." if review["reviewed"] else "the person's review is missing."
    )
    return {
        "meta": doc.meta, **plan, "warnings": warnings, "skeleton_scenes": [label for label, _ in left],
        "review": review, "summary": {"line": line},
    }  # fmt: skip


SKELETON_CODE = "ROTEIRO_ESQUELETO"
REVIEW_CHANGED = "The script changed after the version that was reviewed. Show it again and review it."
EXPECT_MISSING = (
    "roteiro --action review needs --expect REVIEW_SHA256: the review.sha256 that check and plan show, "
    "together with the script that the person reviewed."
)


def _review(args):
    expect = (getattr(args, "expect", None) or "").strip().lower()
    if not expect:
        raise _refused("review", "expect_missing", ValueError(EXPECT_MISSING))
    path = roteiro.roteiro_path(args.project)
    # `load_text` tira BOM e CRLF: `set_status` e o hash da revisão usam o mesmo texto; a gravação os devolve.
    text = roteiro.load_text(args.project)
    doc = roteiro.parse(text)
    refusal = roteiro.skeleton_refusal(doc)
    if refusal:
        raise _refused("review", "skeleton", ValueError(refusal), scenes=len(roteiro.skeleton_scenes(doc)))
    roteiro_review.check_review_args(args.by, args.channel, args.statement)
    if roteiro_review.review_hash(doc, args.project) != expect:
        raise _refused("review", "review_changed", ValueError(REVIEW_CHANGED))
    marked = roteiro_review.set_status(text, "revisado")
    # Compare-and-swap sob a trava do projeto: o Obsidian ou um sync de nuvem podem gravar no meio.
    if roteiro.load_text(args.project) != text:
        raise _refused("review", "changed_during_review", ValueError(REVIEW_CHANGED))
    if marked != text:
        # Link (nota do Obsidian) continua link: grava no arquivo de verdade, como o sync.
        # Quem edita em CRLF (ou com BOM) continua com o arquivo do jeito que o editor o deixou.
        atomic_write(path.resolve(), roteiro_review.in_form(marked, roteiro_review.file_form(path)))
    entry = roteiro_review.record_review(args.project, doc, args.by, args.channel, args.statement)
    return {
        "review": entry,
        "summary": {"line": f"Recorded the review by {entry['by']}; you can now run roteiro --action plan."},
    }


# O plano roda sem revisão; o sync não: o resumo avisa antes de alguém tentar.
UNREVIEWED = (
    " Without a valid review, sync will refuse: the person's review is missing (or the script changed after it)."
)


def _sync(args, write):
    result = roteiro_sync.run(args.project, write=write, confirm=getattr(args, "confirm_target_change", False))
    unreviewed = "" if result["reviewed"] else UNREVIEWED
    if result["refusal"]:
        # Só o plano chega aqui (o sync levanta): recusado não comparou beats, nunca "0 beats".
        return {**result, "summary": {"line": f"Plan refused: {result['refusal']}{unreviewed}"}}
    counts = (
        f"{len(result['new'])} new beat(s), {len(result['target_changed'])} with a new target, "
        f"{len(result['speech_changed'])} with a new script line, {len(result['retired'])} retired"
    )
    if not write:
        logs.event(
            log,
            logging.INFO,
            "roteiro_plan",
            new=len(result["new"]),
            target_changed=len(result["target_changed"]),
            speech_changed=len(result["speech_changed"]),
            retired=len(result["retired"]),
            problems=len(result["problems"]),
            affected_approvals=len(result["affected_approvals"]),
            reviewed=result["reviewed"],
        )
    if write:
        line = f"Synced: {counts}."
        if result["invalidated"]:
            # O --confirm-target-change é um sim só; a lista mostra exatamente o que ele derrubou.
            invalidated = ", ".join(result["invalidated"])
            line += f" Approvals that went back to pending (--confirm-target-change): {invalidated}."
        return {**result, "summary": {"line": line}}
    extra = ""
    if result["affected_approvals"]:
        listed = ", ".join(f"{a['candidate']} ({a['beat']})" for a in result["affected_approvals"])
        extra = f" With --confirm-target-change, these would go back to pending: {listed}."
    if result["problems"]:
        extra += f" {len(result['problems'])} problem(s) to solve before sync."
    return {**result, "summary": {"line": f"Plan: {counts}.{extra}{unreviewed}"}}


def _assets(args):
    if args.action == "list":
        rows = assets.listing(args.project, args.kind)
        return {"assets": rows, "summary": {"line": f"{len(rows)} component(s)."}}
    if not args.kind or not args.name:
        raise ValueError("assets --action where needs --kind and --name.")
    found = assets.resolve(args.project, args.kind, args.name)
    return {**found, "summary": {"line": f'{args.kind} "{args.name}": {found["status"]}.'}}


def _os_error(exc, project):
    """Erro do sistema de arquivos em pt-BR: o que falhou, onde e o motivo, sem `[Errno N]`."""
    reason = labels.OS_REASONS.get(exc.errno) or (f"system error: {exc.strerror}" if exc.strerror else str(exc))
    where = "a project file"
    if exc.filename:
        name = Path(exc.filename)
        root = Path(project).expanduser().resolve()
        where = str(name.relative_to(root)) if name.is_relative_to(root) else str(name)
    return OSError(
        f"Could not read or write {where} ({reason}). Check the permissions and the disk space and try again."
    )


def run(args):
    """Despacha `roteiro`/`assets` para a ação certa, conforme `args.action`."""
    actions = {
        "new": _new,
        "check": _check,
        "review": _review,
        "plan": lambda parsed: _sync(parsed, write=False),
        "sync": lambda parsed: _sync(parsed, write=True),
    }
    handler = _assets if args.command == "assets" else actions[args.action]
    try:
        return handler(args)
    except OSError as exc:
        raise _os_error(exc, args.project) from exc
