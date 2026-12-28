# AGPL-3.0-only. See PLUGIN_EXCEPTION.md to reuse this example in your plugin.
"""Example for the getbrolls SDK: the exporter `exporter_example`, a list of the scenes of the reviewed script.

The export plan from the core (a dict, `export_version` 2) becomes two text files: `cortes.csv`, one row
per scene (start, duration, layout, title and script line; UTF-8 with BOM and `;` as the separator, which
Excel set to Portuguese opens correctly), and `EXPORT.md`, with the topic, the scenes and the open items
of the plan. It is a pure function: it opens no file, uses no network, reads no clock and asks for no
media; the core is the one that writes the folder in exports/<exporter>/<NNN>/.

All text in the plan is untrusted data. In the CSV, each cell stays on a single line and, if it starts with
`=`, `+`, `-` or `@`, gets an apostrophe in front, so that the spreadsheet does not read it as a formula. In
the Markdown, the markup characters come out escaped. Runs of spaces, tabs and line breaks become one space.
"""

import csv
import io

from getbrolls.sdk import ExportResult, PluginError

EXPORT_VERSION = 2
COLUMNS = ("cena", "inicio_s", "duracao_s", "layout", "titulo", "fala")
FORMULA_START = ("=", "+", "-", "@")
BOM = "\ufeff"
MARKDOWN_SPECIAL = frozenset("\\`*_{}[]()#+-.!|<>")
DELIMITER = ";"


def _one_line(value):
    """The text on a single line: line breaks and tabs become one space."""
    return " ".join(str("" if value is None else value).split())


def _cell(value):
    """A CSV cell that is never a formula and never breaks the row."""
    text = _one_line(value)
    return "'" + text if text.startswith(FORMULA_START) else text


def _md(value):
    """Text from the plan inside the Markdown, with the markup escaped."""
    return "".join("\\" + char if char in MARKDOWN_SPECIAL else char for char in _one_line(value))


def _seconds(value):
    return f"{float(value or 0):.2f}"


def _csv(scenes):
    buffer = io.StringIO()
    writer = csv.writer(buffer, delimiter=DELIMITER, lineterminator="\n")
    writer.writerow(COLUMNS)
    for scene in scenes:
        writer.writerow(
            (
                _cell(scene["id"]),
                _seconds(scene["start_s"]),
                _seconds(scene["duration_s"]),
                _cell(scene["layout"]["kind"]),
                _cell(scene["title"]),
                _cell(scene["speech_clean"]),
            )
        )
    return BOM + buffer.getvalue()


def _export_md(plan):
    scenes = plan["scenes"]
    lines = [
        f"# Cuts: {_md(plan['meta']['tema'])}",
        "",
        f"{len(scenes)} scene(s), {_seconds(plan['total_s'])} s in total. The list is in `cortes.csv`.",
        "",
        "## Scenes",
        "",
        *(f"- {_md(scene['id'])} · {_md(scene['title'])} · {_seconds(scene['duration_s'])} s" for scene in scenes),
    ]
    if plan["warnings"]:
        lines += ["", "## Open items", "", *(f"- {_md(warning)}" for warning in plan["warnings"])]
    return "\n".join(lines) + "\n"


def cortes(plan, options):
    """`cortes.csv` and `EXPORT.md` from the plan; `PluginError` for an unknown `export_version`."""
    del options  # reserved for the contract ({"args": {}}); this example has no option
    if plan.get("export_version") != EXPORT_VERSION:
        raise PluginError(f"export_version {plan.get('export_version')} is not supported by the cortes example.")
    return ExportResult(files={"cortes.csv": _csv(plan["scenes"]), "EXPORT.md": _export_md(plan)})


def register(api):
    """Register the exporter `exporter_example`."""
    api.exporter("exporter_example", cortes, "Cut list in CSV and an EXPORT.md with the scenes and the open items")
