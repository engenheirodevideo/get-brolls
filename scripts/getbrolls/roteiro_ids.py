"""Ids de cena: alocação durável, nunca reaproveitada, e readoção de cena que perdeu o comentário.

O próximo número vem do maior entre `brolls/roteiro-state.json` e todo `cNN(-x)`
já visto no roteiro, nos beats do BRIEF.md e no `shot` dos candidatos do
manifesto — um id que já apontou para material nunca volta para outra cena. O
estado também guarda a assinatura (título, layout, argumentos) de cada cena, para
readotar uma cena cujo comentário `<!-- cNN -->` sumiu; na dúvida, recusa.
"""

import json
from pathlib import Path

from . import effects, logs, versioning
from ._paths import strict_is_file
from .ledger import atomic_write
from .roteiro import SCENE_BEAT_RE
from .sdk import jsonschema, schemas

log = logs.get("roteiro_ids")

STATE_FILE = "roteiro-state.json"
MAX_SCENE = 999
_CEILING = f"The script went past c{MAX_SCENE}: split the video into two projects."
_BAD_STATE = (
    f"brolls/{STATE_FILE} is not readable: restore a copy or delete the file "
    "(the ids in use are calculated again from the script, BRIEF.md and the manifest)."
)


def _refused(reason, exc):
    """Registra a recusa (`roteiro_refused`: motivo e `error_code`) e devolve `exc` para levantar."""
    return logs.refusal(log, "roteiro_refused", exc, action="ids", reason=reason)


def state_path(project):
    """Caminho absoluto de `brolls/roteiro-state.json` do projeto."""
    return Path(project).expanduser().resolve() / "brolls" / STATE_FILE


def read_state(project):
    """`{"next_id": N, "scenes": {id: assinatura}}`; arquivo ausente = estado vazio. Só lê."""
    path = state_path(project)
    if not strict_is_file(path):
        return {"next_id": 1, "scenes": {}}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        raise _refused("state_unreadable", ValueError(_BAD_STATE)) from None
    if isinstance(data, dict):
        versioning.read_version(data, f"brolls/{STATE_FILE}", schemas.version("roteiro_state"), invalid=_BAD_STATE)
    if (
        not isinstance(data, dict)
        or type(data.get("next_id")) is not int
        or data["next_id"] < 1
        or not isinstance(data.get("scenes", {}), dict)
        or jsonschema.errors(data, schemas.load("roteiro_state"))
    ):
        raise _refused("state_unreadable", ValueError(_BAD_STATE))
    return {"next_id": data["next_id"], "scenes": dict(data.get("scenes") or {})}


def write_state(project, state):
    """Grava `brolls/roteiro-state.json` (cria a pasta se faltar), de forma atômica."""
    path = state_path(project)
    effects.mkdir(path.parent, parents=True, exist_ok=True)
    atomic_write(
        path,
        json.dumps(
            versioning.stamp(state, schemas.version("roteiro_state")), ensure_ascii=False, indent=2, sort_keys=True
        )
        + "\n",
    )


def signature(scene):
    """O que identifica uma cena sem o id: título, layout e argumentos do layout, exatos."""
    return {"title": scene.title, "layout": scene.layout.kind, "args": list(scene.layout.args)}


def _base(identifier):
    return identifier.split("-")[0]


def _scene_ids(values):
    return [v for v in values if isinstance(v, str) and SCENE_BEAT_RE.fullmatch(v)]


def highest_seen(doc, beats, items, state):
    """Maior número de cena já usado em qualquer lugar: roteiro, beats, manifesto ou estado."""
    seen = _scene_ids(
        [s.scene_id for s in doc.scenes]
        + [b.get("id") for b in beats]
        + [c.get("shot") for c in items]
        + list(state["scenes"])
    )
    return max((int(_base(i)[1:]) for i in seen), default=0)


def _readopt(missing, idless, state):
    """{linha: id} das cenas sem id que casam, sem ambiguidade, com uma cena que sumiu.

    `missing` são todos os ids do estado ausentes do roteiro, tenham ou não candidatos:
    readota só quando a assinatura é única nos dois sentidos (um id ↔ uma cena).
    """
    readopted = {}
    for identifier in missing:
        wanted = state["scenes"].get(identifier)
        if wanted is None:
            continue
        matches = [s for s in idless if signature(s) == wanted]
        rivals = [other for other in missing if other != identifier and state["scenes"].get(other) == wanted]
        if len(matches) == 1 and not rivals and matches[0].line not in readopted:
            readopted[matches[0].line] = identifier
    return readopted


def _already_retired(beats):
    """Ids de cena cujos beats no BRIEF.md estão todos aposentados: a saída já foi revisada num sync anterior.

    Só o id que some NESTE sync fica em risco; um aposentado antes nunca volta a travar cena nova.
    """
    status = {}
    for beat in beats:
        identifier = beat.get("id")
        if isinstance(identifier, str) and SCENE_BEAT_RE.fullmatch(identifier):
            base = _base(identifier)
            status[base] = status.get(base, True) and beat.get("retired") is True
    return {base for base, retired in status.items() if retired}


def _candidates(doc, beats, items, state):
    """Cenas sem id, ids em risco de ficar órfãos e o próximo número livre: a base da decisão de `plan_ids`."""
    present = {s.scene_id for s in doc.scenes if s.scene_id}
    known = set(state["scenes"]) | {_base(b) for b in _scene_ids(b.get("id") for b in beats)}
    shots = set(_scene_ids(c.get("shot") for c in items))
    settled = _already_retired(beats)
    at_risk = sorted(i for i in known - present - settled if any(_base(s) == i for s in shots))
    idless = [s for s in doc.scenes if not s.scene_id]
    readopted = _readopt(sorted(set(state["scenes"]) - present), idless, state)
    remaining = [s for s in idless if s.line not in readopted]
    orphaned = [i for i in at_risk if i not in readopted.values()]
    next_id = max(state["next_id"], highest_seen(doc, beats, items, state) + 1)
    return remaining, orphaned, readopted, next_id


def _refusal(remaining, orphaned, next_id):
    """Mensagem de recusa quando sobra cena sem id e beat com candidatos ficaria órfão; None sem conflito."""
    if not (remaining and orphaned):
        return None
    lines = ", ".join(str(s.line) for s in remaining)
    fresh = (
        f"give it a new id by hand: `<!-- c{next_id:02d} -->`."
        if next_id <= MAX_SCENE
        else f"there is no free new id (the script went past c{MAX_SCENE}): split the video into two projects."
    )
    return (
        f"Scenes without an id: line {lines}. Beats with candidates that would be left without a scene: "
        f"{', '.join(orphaned)}. "
        "If it is the same scene as before, put the comment back in the title "
        f"(example: `## Title <!-- {orphaned[0]} -->`). "
        f"If the old scene was removed on purpose and this one is new, {fresh}"
    )


def plan_ids(doc, beats, items, state):
    """Decide o id de cada cena sem id: readota, recusa ou dá o próximo número nunca usado.

    Devolve `{"assign": {linha: id}, "readopted": {linha: id}, "refusal": str | None,
    "next_id": int}`. `assign` inclui as readoções; com `refusal`, `assign` vem vazio.
    """
    remaining, orphaned, readopted, next_id = _candidates(doc, beats, items, state)
    refusal = _refusal(remaining, orphaned, next_id)
    if refusal:
        return {"assign": {}, "readopted": readopted, "refusal": refusal, "next_id": next_id}
    assign = dict(readopted)
    for scene in remaining:
        if next_id > MAX_SCENE:
            raise _refused("id_ceiling", ValueError(_CEILING))
        assign[scene.line] = f"c{next_id:02d}"
        next_id += 1
    return {"assign": assign, "readopted": readopted, "refusal": None, "next_id": next_id}


def apply_ids(text, assign):
    """Acrescenta ` <!-- cNN -->` ao fim de cada título da lista; o resto do texto fica byte a byte."""
    lines = text.split("\n")
    for number, identifier in assign.items():
        lines[number - 1] = f"{lines[number - 1].rstrip()} <!-- {identifier} -->"
    return "\n".join(lines)


def next_state(state, doc, next_id):
    """Estado depois do sync: o maior número usado e a assinatura de toda cena que já teve id."""
    scenes = {**state["scenes"], **{s.scene_id: signature(s) for s in doc.scenes if s.scene_id}}
    return {"next_id": next_id, "scenes": scenes}
