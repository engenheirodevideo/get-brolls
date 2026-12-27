"""Scene plan: the script read against the folders of the project.

For each scene, it gives the components that the scene asks for (and whether they exist), the beats
that the scene creates, where each layer enters the line (anchor) and a stable fingerprint of the content.
It is the only reading that `sync` and the exporters use: no plugin
scans a folder on its own. Nothing here raises because of a component name: the
row becomes `invalid` and the problem goes to `problems`.
"""

import hashlib
import json

from . import assets
from .roteiro import ASPECT_TO_FORMAT, canonical, fold, spoken_words, take_problem
from .sdk import schemas

BRAND_WORDS = ("logo", "marca", "cta")
# The left side of SPLIT is always `-a`, the right one always `-b`: the id does not change when
# a side becomes the presenter or goes back to B-roll.
SIDES = ("a", "b")
_LAYER_KIND = {"SFX": "sfx", "MUSICA": "musica", "COMP": "composicao"}
# Version of the plan's shape (exporters) and of the input of the hashes: changing the shape raises the number.
# Shape 2 adds `words`, `layout.full_role` and `layout.slots`; shape 3 replaces `meta.direcao` with
# `meta.estilo`. The hash does not change.
HASH_VERSION = 1


def plan_version():
    """The current version of the plan's shape, read from the schema of the export plan.

    It comes from `plan_version.default`; without it, the minimum."""
    return schemas.version("export_plan", "plan_version")


META_KEYS = ("aspecto", "legenda", "duracao_alvo_s", "genero", "tema", "cliente", "estilo")
# Role of the single slot of `[FULL: x]` by `full_role`.
_FULL_SLOT = {"beat": "broll", "marca": "brand", "cartela": "card"}


def digest(value):
    """sha256 of a canonical JSON (sorted keys, no spaces): the same on any machine."""
    raw = json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def scene_fingerprint(scene, project):
    """What the person reviewed in a scene, without the id or the formatting: title, directives, line and notes.

    The role of `[FULL: x]` (`full_role`) goes in too: it depends on `assets/marca`,
    outside the text, and replacing a beat with a brand retires a beat, so the review has to lapse.
    """
    return {
        "v": HASH_VERSION,
        "title": " ".join(scene.title.split()),
        "layout": {"kind": scene.layout.kind, "args": list(scene.layout.args), "quoted": list(scene.layout.quoted)},
        "layers": [
            {"kind": d.kind, "args": list(d.args), "quoted": list(d.quoted), "at": d.word_offset} for d in scene.layers
        ],
        "extensions": [
            {"plugin": d.plugin, "name": d.name, "args": list(d.args), "quoted": list(d.quoted), "at": d.word_offset}
            for d in scene.extensions
        ],
        "speech": " ".join(scene.speech.split()),
        "notes": list(scene.notes),
        "full": full_role(project, scene.layout),
    }


def _presenter(side):
    """(is presenter, take, description, take error) of one side of SPLIT: `A-ROLL[: take]` or `UGC: description`.

    The take of the side goes through the same grammar as the take of the layout (`roteiro.take_problem`).
    """
    head, _, rest = side.partition(":")
    kind = canonical(head)
    if kind == "A-ROLL":
        take = fold(rest) or None
        return True, take, None, take_problem(take) if take else None
    if kind == "UGC":
        return True, None, rest.strip() or None, None
    return False, None, None, None


def _is_brand(project, target):
    """FULL is a brand component (no beat) when it is a brand word or a file in `assets/marca`."""
    if fold(target) in BRAND_WORDS:
        return True
    if not assets.valid_name(target):
        return False  # "city at night, 1998" is not a file name: it is a B-roll target
    try:
        return assets.resolve(project, "marca", target)["status"] == "found"
    except ValueError:
        return True  # a brand file with this name exists, ambiguous or outside the folder: the component row explains


def full_role(project, layout):
    """Role of `[FULL: x]`: "cartela" (text in quotes), "marca" (component, no beat) or "beat";
    None outside FULL."""
    if layout.kind != "FULL":
        return None
    if layout.quoted[0]:
        return "cartela"
    return "marca" if _is_brand(project, layout.args[0]) else "beat"


def _aroll_name(scene_id, take, side=None):
    """`aroll/cNN[-side][-take].<ext>`; without an id yet, no name (sync gives the id).

    The side goes in only when both sides of the SPLIT are presenters: without it, both
    would land on the same file.
    """
    if not scene_id:
        return None
    return "-".join(part for part in (scene_id, side, take) if part)


def _component(  # noqa: PLR0913 - one keyword per row field the caller knows
    project, directive, kind, name, *, prompt=None, side=None, take=None, error=None
):  # pylint: disable=too-many-arguments,too-many-positional-arguments  # one keyword per row field the caller knows
    """Component row; `side` ("a"/"b") only for a SPLIT presenter and `take` only for A-ROLL; None otherwise."""
    row = {
        "directive": directive.kind, "kind": kind, "name": name, "line": directive.line, "prompt": prompt,
        "side": side, "take": take, "status": "pending", "path": None, "origin": None, "license": None,
        "warnings": [], "error": None,
    }  # fmt: skip
    if error is not None:
        return {**row, "status": "invalid", "error": error}
    if name is None:
        return row
    try:
        found = assets.resolve(project, kind, name)
    except ValueError as exc:
        return {**row, "status": "invalid", "error": str(exc)}
    return {
        **row,
        "status": found["status"],
        "path": found["path"],
        "origin": found["origin"],
        "license": found["license"],
        "warnings": found["warnings"],
    }


def _layout_components(project, scene):
    layout, scene_id = scene.layout, scene.scene_id
    if layout.kind == "A-ROLL":
        take = layout.args[0] if layout.args else None
        return [_component(project, layout, "aroll", _aroll_name(scene_id, take), take=take)]
    if layout.kind == "UGC":
        return [_component(project, layout, "aroll", _aroll_name(scene_id, None), prompt=layout.args[0])]
    if layout.kind == "SPLIT":
        presenters = []
        for slot, side, quoted in zip(SIDES, layout.args, layout.quoted, strict=True):
            presenter, take, prompt, problem = _presenter(side)
            if presenter and not quoted:
                presenters.append((slot, take, prompt, problem))
        both = len(presenters) == len(SIDES)
        return [
            _component(
                project, layout, "aroll", _aroll_name(scene_id, take, slot if both else None),
                prompt=prompt, side=slot, take=take, error=problem,
            )
            for slot, take, prompt, problem in presenters
        ]  # fmt: skip
    if full_role(project, layout) == "marca":
        return [_component(project, layout, "marca", layout.args[0])]
    return []


def _components(project, scene):
    rows = _layout_components(project, scene)
    for layer in scene.layers:
        if layer.kind == "LETTERING":
            if len(layer.args) > 1:
                rows.append(_component(project, layer, "lettering", layer.args[1]))
            continue
        rows.append(_component(project, layer, _LAYER_KIND[layer.kind], layer.args[0]))
    return rows


def _beat_targets(project, scene):
    """[(beat id, target)] of the scene; the id is None while the scene has no id."""
    layout, scene_id = scene.layout, scene.scene_id
    if layout.kind == "BROLL":
        return [(scene_id, layout.args[0])]
    if layout.kind == "FULL":
        if full_role(project, layout) != "beat":
            return []  # a text title card or a brand: a component, not a search
        return [(scene_id, layout.args[0])]
    if layout.kind == "SPLIT":
        return [
            (f"{scene_id}-{slot}" if scene_id else None, side)
            for slot, side, quoted in zip(SIDES, layout.args, layout.quoted, strict=True)
            if not quoted and not _presenter(side)[0]
        ]
    return []


def _slot(slot, role, text, **extra):
    """One slot of the layout: where the media goes in, and what fills it (beat, presenter or component)."""
    row = {"slot": slot, "role": role, "text": text, "beat_id": None, "take": None, "prompt": None, "component": None}
    return {**row, **extra}


def _presenter_slot(slot, text, rows):
    """Presenter slot; `component` = index of the `aroll` row of the same side in `components`."""
    _, take, prompt, _ = _presenter(text)
    side = slot if slot in SIDES else None
    index = next((i for i, r in enumerate(rows) if r["kind"] == "aroll" and r["side"] == side), None)
    return _slot(slot, "presenter", text, take=take, prompt=prompt, component=index)


def slots(project, scene, components):
    """Media slots of the layout: `a`/`b` in SPLIT (left/top, right/bottom), `main` otherwise.

    Same rule as `_beat_targets`: a side in quotes is a title card, a presenter is
    `presenter`, the rest is B-roll with the beat `cNN-a|b`. `component` points to the row of
    `components` that fills the slot (presenter or brand); None otherwise.
    """
    layout, scene_id = scene.layout, scene.scene_id
    kind = layout.kind
    if kind == "SPLIT":
        rows = []
        for slot, side, quoted in zip(SIDES, layout.args, layout.quoted, strict=True):
            if quoted:
                rows.append(_slot(slot, "card", side))
            elif _presenter(side)[0]:
                rows.append(_presenter_slot(slot, side, components))
            else:
                rows.append(_slot(slot, "broll", side, beat_id=f"{scene_id}-{slot}" if scene_id else None))
        return rows
    if kind == "A-ROLL":
        text = f"A-ROLL: {layout.args[0]}" if layout.args else "A-ROLL"
        return [_presenter_slot("main", text, components)]
    if kind == "UGC":
        return [_slot("main", "presenter", f"UGC: {layout.args[0]}", prompt=layout.args[0], component=0)]
    if kind == "BROLL":
        return [_slot("main", "broll", layout.args[0], beat_id=scene_id)]
    role = _FULL_SLOT[full_role(project, layout) or "beat"]  # only FULL gets here: the role is never None
    extra = {"beat_id": scene_id} if role == "broll" else {"component": 0} if role == "brand" else {}
    return [_slot("main", role, layout.args[0], **extra)]


def _placed(directive):
    label = f"{directive.plugin}:{directive.name}" if directive.kind == "EXT" else directive.kind
    return {
        "directive": label,
        "line": directive.line,
        "anchor": directive.anchor,
        "word_offset": directive.word_offset,
    }


def _scene_row(project, scene, components, beat_ids):
    layout = scene.layout
    return {
        "id": scene.scene_id,
        "title": scene.title,
        "line": scene.line,
        "layout": {
            "kind": layout.kind,
            "args": list(layout.args),
            "quoted": list(layout.quoted),
            "full_role": full_role(project, layout),
            "slots": slots(project, scene, components),
        },
        "layers": [
            {"kind": d.kind, "args": list(d.args), "quoted": list(d.quoted), **_placed(d)} for d in scene.layers
        ],
        "extensions": [
            {"plugin": d.plugin, "name": d.name, "args": list(d.args), "quoted": list(d.quoted), **_placed(d)}
            for d in scene.extensions
        ],
        "anchors": sorted((_placed(d) for d in (*scene.layers, *scene.extensions)), key=lambda row: row["line"]),
        "speech": scene.speech,
        "speech_clean": scene.speech_clean,
        "notes": list(scene.notes),
        "duration_s": scene.duration_s,
        "words": spoken_words(scene.speech),
        "content_hash": digest(scene_fingerprint(scene, project)),
        "components": components,
        "beats": beat_ids,
    }


def scene_plan(project, doc):
    """Complete plan: version, meta, scenes, beats (in scene order), total duration, warnings and problems."""
    scenes, beats, problems, warnings = [], [], [], list(doc.warnings)
    for scene in doc.scenes:
        label = scene.scene_id or f"line {scene.line}"
        beat_ids = []
        for beat_id, target in _beat_targets(project, scene):
            beat_ids.append(beat_id)
            beats.append({
                "id": beat_id, "target": target, "narration": scene.speech_clean or None,
                "duration_hint_s": scene.duration_s, "scene": label,
            })  # fmt: skip
        components = _components(project, scene)
        for row in components:
            if row["status"] == "invalid":
                subject = f'{row["directive"]} "{row["name"]}"' if row["name"] else row["directive"]
                problems.append(f"line {row['line']}: {subject}: {row['error']}")
            elif row["status"] == "pending" and row["kind"] != "aroll":
                warnings.append(f'{label}: {row["directive"]} "{row["name"]}" is pending (not found in {row["kind"]})')
            warnings.extend(f"{label}: {w}" for w in row["warnings"])
        scenes.append(_scene_row(project, scene, components, beat_ids))
    total = round(sum(s.duration_s for s in doc.scenes), 1)
    return {
        "plan_version": plan_version(), "meta": {key: doc.meta.get(key) for key in META_KEYS},
        "scenes": scenes, "beats": beats, "total_s": total, "warnings": warnings, "problems": problems,
    }  # fmt: skip


def _format_label(value):
    """`"reels"` in quotes; without a value, `not set` (never "None" in the message)."""
    return f'"{value}"' if value else "not set"


def brief_delivery_format(brief_data):
    """`video.delivery.format` of BRIEF.md; `ValueError` (INVALID_DATA) when a level of the path is not an object."""
    node = brief_data
    for label, key in (("the json block", "video"), ('"video"', "delivery"), ('"video.delivery"', "format")):
        if not isinstance(node, dict):
            raise ValueError(  # noqa: TRY004 - invalid data is a ValueError (INVALID_DATA)
                f"BRIEF.md could not be read to check the aspect ratio: {label} is not an object."
            )
        node = node.get(key)
        if node is None:
            return None
    return node


def format_problems(project, doc, rules, brief_data=None):
    """Format problems of the script, the same in `check`, `sync` and `export`.

    Without RULES.md in the project and with the `video_format` of the skill's template, nobody chose
    a format: the `aspecto` of the script counts, and only BRIEF.md can still differ from it.
    """
    from .rules import video_format_unchosen

    if video_format_unchosen(project, rules):
        rules = {**rules, "video_format": ASPECT_TO_FORMAT[doc.meta["aspecto"]]}
    return aspect_problems(doc.meta, rules, brief_data)


def aspect_problems(meta, rules, brief_data=None):
    """Differences between `aspecto` and the `video_format` in effect (all the layers) and BRIEF.md."""
    expected = ASPECT_TO_FORMAT[meta["aspecto"]]
    problems = []
    video_format = (rules or {}).get("video_format")
    if video_format != expected:
        problems.append(
            f"The script is in {meta['aspecto']} ({expected}), but the format of the RULES.md in effect "
            f"is {_format_label(video_format)}. Run `init-rules --format {expected} "
            "--force --project PROJECT` or adjust the aspect ratio of the script."
        )
    if brief_data is not None:
        delivered = brief_delivery_format(brief_data)
        if delivered != expected:
            problems.append(
                f"The script is in {meta['aspecto']} ({expected}), but the delivery format of BRIEF.md is "
                f"{_format_label(delivered)}. "
                f'Change "video.delivery.format" to "{expected}" or adjust the aspect ratio of the script.'
            )
    return problems
