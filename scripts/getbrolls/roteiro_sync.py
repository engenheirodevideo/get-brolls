"""Sync of the script into the beats of BRIEF.md, and the sync plan, which writes nothing.

`run(project, write=False)` is `plan`: it only reads (manifest with `recover=False`; it refuses
if there is an interrupted write) and never raises because of an affected approval, which
comes in `affected_approvals`. `run(project, write=True)` is `sync`: it requires a valid
review, stops at a changed target in an approved beat and, with `confirm`, first invalidates
in the manifest (journal) and only then writes ROTEIRO.md and BRIEF.md atomically, with
`.sync.bak` copies before that (`.bak` belongs to `roteiro new --force`: sync never touches it).
Changing only the script line never invalidates anything: it becomes a warning.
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
# The person's fields about the target: sync leaves them to the person, but they go stale when the target changes.
STALE_FIELDS = (("queries", "the queries"), ("notes", "the notes"))
PENDING = ".pending-transaction.json"
# The copy that sync makes; `ROTEIRO.md.bak`/`BRIEF.md.bak` belong to `roteiro new --force` and never change here.
SYNC_BAK = ".sync.bak"
REVIEW_MISSING = (
    "The current script has no recorded human review (or it changed after the review). Show the person the text and "
    "the review.sha256 from check, and record the review with "
    '`roteiro --action review --by NAME --channel chat --statement "exact words" --expect REVIEW_SHA256`.'
)


def _refused(reason, exc, **fields):
    """Log the refusal (`roteiro_refused`: reason and `error_code`) and return `exc` to raise."""
    return logs.refusal(log, "roteiro_refused", exc, action="sync", reason=reason, **fields)


def _empty_report():
    """Shape of the report when the plan stops before comparing beats (id refusal); new lists on each call."""
    return {
        "new": [], "target_changed": [], "speech_changed": [], "retired": [], "reactivated": [],
        "order_changed": False, "problems": [], "warnings": [], "affected_approvals": [], "invalidated": [],
        "beats": [], "total_s": 0.0,
    }  # fmt: skip


def _project_dir(project):
    """Absolute path of the project."""
    return Path(project).expanduser().resolve()


def ensure_no_pending(project):
    """A read never finishes another command's write: with a pending journal, refuse instead of reading old state."""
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
    """True when `beat_id` is a scene id (`cNN` or `cNN-a`/`cNN-b`), not a manual beat."""
    return isinstance(beat_id, str) and roteiro.SCENE_BEAT_RE.fullmatch(beat_id) is not None


def out_of_sync(project, active_ids):
    """True when BRIEF.md does not reflect the script yet; it only reads, takes no lock and never raises.

    Out of sync: `brolls/roteiro-state.json` is missing (sync never ran), any scene without an id,
    or the beats that the script asks for now are different from the active scene beats of the brief
    (`active_ids`, in order). A script or state that does not open also counts, even in a folder
    without permission: the ladder sends the person to sync, which checks with `strict_*` and shows
    the error (`IO_ERROR`). Whoever only asks (`status`, `brief`, `deliver`) does not fail because of it.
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
    """(new beats, report). Sync owns only `target`, `narration` and `duration_hint_s`.

    Order: scene beats in script order, then the manual ones (relative order
    kept), then the retired ones. `order_changed`: some active beat that remains
    changed position (the next deliver renumbers `entrega/`).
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
    """Ids that are "new" in BRIEF.md but already have candidates in the manifest (an old id back in the script)."""
    shots = {c.get("shot") for c in items}
    return [i for i in report["new"] if i in shots]


def _gated(report, items):
    """Approved candidates that are no longer valid: new target, or a "new" id with footage already in the manifest."""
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
        missing="BRIEF.md has no ```json block, or the block is not closed with ```: put it back before sync.",
        repeated="BRIEF.md must have exactly one ```json block: delete the extra ones before sync.",
        syntax="The json block in BRIEF.md has a typing mistake{where}: fix it and run `brief --validate` before sync.",
        not_object="The json block in BRIEF.md must be an object.",
    )
    validate_brief(data, rules, project=project)
    return path, path.read_text(encoding="utf-8"), data


def _replace_block(raw, data):
    """Replace only the inside of the ```json block; the prose around it stays as it was.

    `raw` is read with `\\n`; `_commit` puts back the BOM and the line ending of the file when it writes.
    """
    spans = json_block_spans(raw)
    if not spans:
        raise ValueError("BRIEF.md does not have the ```json block that sync replaces: fix it and try again.")
    start, end = spans[0]
    return raw[:start] + json.dumps(data, ensure_ascii=False, indent=2) + raw[end:]


def _stale(old_beats, merge):
    """{beat: phrase} of the beats with a new target that still keep the `queries`/`notes` of the old target."""
    by_id = {b.get("id"): b for b in old_beats}
    stale = {}
    for i in merge["target_changed"]:
        labels = [label for key, label in STALE_FIELDS if (by_id.get(i) or {}).get(key)]
        if labels:
            stale[i] = " and ".join(labels)
    return stale


def _brand_flips(project, doc):
    """{scene id: target} of the `[FULL: x]` directives that are a brand component today (and so create no beat)."""
    return {s.scene_id: s.layout.args[0] for s in doc.scenes if s.scene_id and full_role(project, s.layout) == "marca"}


def _warnings(plan, merge, gated_beats, with_material, extra):
    """Everything that changes without a gate stays visible: swapping an id comment keeps the review valid.

    `extra` = {"stale": {beat: stale fields}, "brand": {beat: target of the FULL that became a brand component}}.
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
    """Read-only manifest; sync first finishes an interrupted write (it is a command that writes)."""
    brolls = _project_dir(project) / "brolls"
    if write and strict_exists(brolls / PENDING):
        return Ledger(project)
    return Ledger(project, recover=False) if strict_is_dir(brolls) else None


def _prepare(project, write, plugins):
    """Everything that plan and sync need, writing nothing (except the journal recovery of sync)."""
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
    # Every beat (retired ones too) and every candidate (any status): an id seen once is never given again.
    old_beats = list(brief_data.get("beats") or [])
    ids = roteiro_ids.plan_ids(doc, old_beats, ledger.data["items"] if ledger else [], state)
    return {
        "text": text, "reviewed": reviewed, "review": review, "rules": rules, "brief_file": brief_file,
        "raw_brief": raw_brief,
        "brief_data": brief_data, "ledger": ledger, "state": state, "old_beats": old_beats, "ids": ids,
    }  # fmt: skip


def _commit(project, ctx, hits, new_text, new_data):
    """Write order: manifest (journal) → ROTEIRO.md → BRIEF.md. The id state comes later, in `_finish_write`."""
    written = []
    if hits:
        for c in hits:
            invalidate_approval(c, bump_revision=True)
        ledger = ctx["ledger"]
        # A manifest opened without recovery creates no folders; the journal finishes by writing to candidates/.
        effects.mkdir(ledger.root / "candidates", parents=True, exist_ok=True)
        ledger.save_many("roteiro_target_changed", hits)
        written.append("brolls/manifest.json")
    path = roteiro.roteiro_path(project)
    if new_text != ctx["text"]:
        # ROTEIRO.md may be symlinked (an Obsidian note): write to the real file, so that the link is kept.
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
    """Report fields of `run` that hold both with an id refusal and without one."""
    ids = ctx["ids"]
    return {
        **_empty_report(), "written": [], "reviewed": ctx["reviewed"], "review": ctx["review"],
        "refusal": ids["refusal"],
        "ids_to_assign": {str(line): i for line, i in ids["assign"].items()},
        "readopted": {str(line): i for line, i in ids["readopted"].items()},
    }  # fmt: skip


def _plan_report(project, ctx, plugins):
    """(report, data to write) of the plan; the second is None when there is an id refusal (nothing to compare)."""
    base = _base_report(ctx)
    if ctx["ids"]["refusal"]:
        # When refused, the plan compared no beats: None, never "zero beats" / "0 s".
        return {**base, "beats": None, "total_s": None}, None
    # `apply_ids` takes the text of `load_text` (no BOM, `\n`); the reparsed doc already has the new ids.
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
    """The rest of `sync` after the plan: check the gates and write (manifest, ROTEIRO.md, BRIEF.md, state)."""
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
    # Without the file, `status` would think that sync never ran (a script with no scene at all).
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
    """`plan` (write=False) or `sync` (write=True); return the report of what changes."""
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
