"""The difference between two golden recordings and its classification by the closed list (`accepted.json`).

A difference is `(case, where, kind, old, new)`: `where` is `exit`, a pointer inside
`stdout`/`stderr` (`stderr/json/error_code`), `files/<path>`, `appends/<path>` (a log) or
`appends/<path>/<line>/<field>` (a `.jsonl` diary, field by field). Each
item of `accepted.json` says which entry of the closed list it belongs to, when it was accepted
(`accepted_at`) and the (glob) patterns of the differences it covers; `case` is a pattern or the list of
the measured cases, and the first rule that matches takes the difference. The `differences_sha256` of
the item pins the values that it takes (`digest`). What no rule takes is a defect until it enters
the closed list or matches v2.5.0 byte for byte again.

    python tests/_golden_diff.py --old <v250> --new <expected> --accepted <json> --report <md> [--header <json>]
"""

import argparse
import difflib
import fnmatch
import hashlib
import json
import re
import sys
from pathlib import Path

# The closed list of 2.6: only these entries, plus the dated additions (`addition`).
CLOSED_LIST = {
    "exits": "Exit codes and error_code: 1 for a data error, 4 in doctor with an open item, LOCKED and USAGE_ERROR",
    "brief-command": "/get-brolls:get-brolls-brief in the brief step",
    "version": "--version",
    "doctor-ready-install": "ready and install of doctor",
    "library-lock": "Lock of the personal library",
    "brief-md": "docs/BRIEF.md copied by init-brief",
    "status-layout": "The layout key of status, also in layout 0",
    "hint": "hint of the error only when there is something to do",
}
ADDED = "addition"
_DATE = re.compile(r"^\d{4}-\d\d-\d\d$")
CELL_MAX = 160


def load(folder):
    """{run/case: record} of a folder written by `_golden.py record`."""
    records = {}
    for path in sorted(Path(folder).glob("*/*.json")):
        records[f"{path.parent.name}/{path.stem}"] = json.loads(path.read_text(encoding="utf-8"))
    return records


def _leaves(value, prefix):
    if isinstance(value, dict) and value:
        for key in sorted(value):
            yield from _leaves(value[key], f"{prefix}/{key}")
    elif isinstance(value, list) and value and prefix.split("/")[-1] not in {"text", "lines"}:
        for index, item in enumerate(value):
            yield from _leaves(item, f"{prefix}/{index}")
    else:
        yield prefix, value


def flatten(record):
    """{where: value} of a record: the leaves of stdout/stderr and of each line of a `.jsonl` diary.

    A file and a log go in as a single value.
    """
    flat = {"exit": record["exit"]}
    for stream in ("stdout", "stderr"):
        if record[stream] is not None:
            flat.update(_leaves(record[stream], stream))
    for rel, entry in record["files"].items():
        flat[f"files/{rel}"] = entry.get("lines", entry)
    for rel, lines in record["appends"].items():
        if rel.endswith(".jsonl"):
            for index, line in enumerate(lines):
                flat.update(_leaves(_json_line(line), f"appends/{rel}/{index}"))
        else:
            flat[f"appends/{rel}"] = lines
    return flat


def _json_line(line):
    """The line of a `.jsonl` diary as an object, to compare field by field; one that is not JSON stays as text."""
    try:
        return json.loads(line)
    except ValueError:
        return line


def diff(old, new):
    """List of differences between two recordings (dictionaries from `load`)."""
    found = []
    for case in sorted(set(old) | set(new)):
        if case not in old or case not in new:
            found.append({"case": case, "where": "case", "kind": "added" if case in new else "removed"})
            continue
        before, after = flatten(old[case]), flatten(new[case])
        for where in sorted(set(before) | set(after)):
            if where not in after:
                found.append({"case": case, "where": where, "kind": "removed", "old": before[where]})
            elif where not in before:
                found.append({"case": case, "where": where, "kind": "added", "new": after[where]})
            elif before[where] != after[where]:
                found.append(
                    {"case": case, "where": where, "kind": "changed", "old": before[where], "new": after[where]}
                )
    return found


def _matches(rule, item):
    cases = rule.get("case", "*")
    cases = [cases] if isinstance(cases, str) else cases
    if not any(fnmatch.fnmatchcase(item["case"], case) for case in cases):
        return False
    if not fnmatch.fnmatchcase(item["where"], rule["where"]):
        return False
    if "kind" in rule and rule["kind"] != item["kind"]:
        return False
    return all(key not in rule or rule[key] == item.get(key) for key in ("old", "new"))


def classify(found, accepted):
    """({item id: [differences]}, [without a rule], [items that took nothing])."""
    taken = {entry["id"]: [] for entry in accepted["items"]}
    loose = []
    for item in found:
        owner = next(
            (entry["id"] for entry in accepted["items"] if any(_matches(rule, item) for rule in entry["match"])),
            None,
        )
        if owner is None:
            loose.append(item)
        else:
            taken[owner].append(item)
    stale = [entry_id for entry_id, items in taken.items() if not items]
    return taken, loose, stale


def digest(items):
    """sha256 of the differences that an item takes, in any order: the value of each one is included."""
    ordered = sorted(items, key=lambda item: (item["case"], item["where"], item["kind"]))
    text = json.dumps(ordered, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def drifted(taken, accepted):
    """Items whose differences are no longer the ones recorded in `differences_sha256`.

    The rule says where the item applies; the sha pins what it takes there. Another value in the same place,
    one more field or one more case changes the sha, and the item counts again only with a new sha and date.
    """
    return [entry["id"] for entry in accepted["items"] if entry.get("differences_sha256") != digest(taken[entry["id"]])]


def undated(accepted):
    """Ids of the items without a date in `accepted_at` (the field missing or `null`)."""
    return [entry["id"] for entry in accepted["items"] if entry.get("accepted_at") is None]


def problems(accepted):
    """What keeps `accepted.json` from being valid: an entry outside the closed list or a malformed date.

    An item with `"accepted_at": null` is not a problem here: `undated` lists it separately."""
    found = []
    for entry in accepted["items"]:
        if entry["list"] not in CLOSED_LIST and entry["list"] != ADDED:
            found.append(f"{entry['id']}: list {entry['list']!r} does not exist")
        if "accepted_at" not in entry:
            found.append(f"{entry['id']}: the field `accepted_at` is missing")
        elif entry["accepted_at"] is not None and not _DATE.match(str(entry["accepted_at"])):
            found.append(f"{entry['id']}: `accepted_at` is not a YYYY-MM-DD date: {entry['accepted_at']!r}")
    return found


def _cell(value):
    text = json.dumps(value, ensure_ascii=False) if not isinstance(value, str) else value
    text = text.replace("|", "\\|").replace("\n", " ⏎ ")
    return text if len(text) <= CELL_MAX else text[: CELL_MAX - 1] + "…"


def _rows(items):
    lines = ["| case | where | kind | v2.5.0 | now |", "|---|---|---|---|---|"]
    for item in items:
        if isinstance(item.get("old"), list) or isinstance(item.get("new"), list):
            old, new = "(see the diff below)", "(see the diff below)"
        else:
            old, new = _cell(item.get("old", "—")), _cell(item.get("new", "—"))
        lines.append(f"| {item['case']} | `{item['where']}` | {item['kind']} | {old} | {new} |")
    return lines


def _group_key(item):
    """The same place and the same kind of change, with the list index replaced by N."""
    return (re.sub(r"/\d+(?=/|$)", "/N", item["where"]), item["kind"])


def _text_diffs(items):
    lines = []
    for item in items:
        old, new = item.get("old"), item.get("new")
        if not isinstance(old, list) and not isinstance(new, list):
            continue
        old = old if isinstance(old, list) else [] if old is None else [json.dumps(old, ensure_ascii=False)]
        new = new if isinstance(new, list) else [] if new is None else [json.dumps(new, ensure_ascii=False)]
        body = difflib.unified_diff(old, new, "v2.5.0", "now", lineterm="", n=1)
        lines += [f"#### {item['case']} · `{item['where']}`", "", "```diff", *body, "```", ""]
    return lines


def _drift_section(taken, accepted):
    moved = drifted(taken, accepted)
    if not moved:
        return []
    return [
        "## Items whose sha changed",
        "",
        "The item takes other differences besides the recorded ones: check the tables and update `differences_sha256`.",
        "",
        *(f"- {entry_id}: `{digest(taken[entry_id])}`" for entry_id in moved),
        "",
    ]


def report(found, accepted, header):
    """The report of the difference between the golden and the 2.5 baseline."""
    taken, loose, stale = classify(found, accepted)
    groups = {}
    for item in loose:
        groups.setdefault(_group_key(item), []).append(item)
    out = [
        "# Difference between the golden and v2.5.0",
        "",
        *(f"- {key}: {value}" for key, value in header.items()),
        f"- differences: {len(found)} · in the closed list: {len(found) - len(loose)} · outside it: {len(loose)}",
        "",
        "## In the closed list",
        "",
    ]
    for entry in accepted["items"]:
        label = CLOSED_LIST.get(entry["list"], "dated addition")
        out += [f"### {entry['id']}: {label}", ""]
        out += [*_rows(taken[entry["id"]]), ""]
    out += [
        "## Outside the list",
        "",
        "Each group is a defect (back to the v2.5.0 byte) or joins the closed list as a dated item of `accepted.json`.",
        "",
    ]
    for number, (key, items) in enumerate(sorted(groups.items()), 1):
        cases = sorted({item["case"] for item in items})
        out += [f"### F{number}. `{key[0]}` ({key[1]}, {len(cases)} case(s))", "", *_rows(items), ""]
    if stale:
        out += ["## Rules without a difference", "", *(f"- {entry_id}" for entry_id in stale), ""]
    out += _drift_section(taken, accepted)
    out += ["## Files and diaries that changed", "", *_text_diffs(found)]
    return "\n".join(out) + "\n"


def main(argv=None):
    parser = argparse.ArgumentParser(description="Compares two golden recordings and writes the report.")
    parser.add_argument("--old", required=True, help="Recording of v2.5.0")
    parser.add_argument("--new", required=True, help="Recording of the base")
    parser.add_argument("--accepted", required=True, help="accepted.json with the rules of the closed list")
    parser.add_argument("--report", required=True, help="The .md file of the report")
    parser.add_argument("--header", help="JSON with the header lines (base, tag, ffmpeg, Python, OS)")
    args = parser.parse_args(argv)
    found = diff(load(args.old), load(args.new))
    accepted = json.loads(Path(args.accepted).read_text(encoding="utf-8"))
    header = json.loads(Path(args.header).read_text(encoding="utf-8")) if args.header else {}
    Path(args.report).write_text(report(found, accepted, header), encoding="utf-8", newline="\n")
    taken, loose, stale = classify(found, accepted)
    moved = drifted(taken, accepted)
    sys.stdout.write(json.dumps({"diffs": len(found), "loose": len(loose), "stale": stale, "drifted": moved}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
