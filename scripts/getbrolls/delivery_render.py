"""`entrega/`: the text that `deliver` writes (the `ORIGEM.md` of each clip and `README.md`).

It only builds text from the candidate and the delivery rows, without touching the disk (a file already
generated is only read, for its `created` and for its mark). The `fingerprint:` in the frontmatter is the mark: the
sha256 of the text as it was written. While it matches, nobody changed the file, and `deliver` may write it again or
delete it (`untouched`). `inert` and `evidence_line` neutralize the
Markdown of a plugin: nothing from outside becomes an image, a link or emphasis. It is also where
`rendering`, `sdk.exporters` and `sdk.resolvers` get these helpers, without depending on `delivery`.
"""

import hashlib
import re
import stat
from datetime import date

from . import labels
from .models import shown_title
from .runtime import one_line

# Note in ORIGEM.md when the file is an independent copy.
COPY_NOTE = (
    "**This is an independent copy** (`GB_DELIVERY_COPY`, or because the system did not "
    "allow a link). Edit it freely: the collected original does not change. Running "
    "`deliver` again does not touch a copy that you edited: it stops and tells you its name."
)

# Warning that goes into README.md and into each ORIGEM.md: a hardlink is the same file.
EDIT_WARNING = (
    "**Editing here is editing the original.** These files are the collected "
    "originals under another name (hardlinks), and that is why they are read-only: "
    "copy a file before you change it. If you want to edit inside `entrega/`, run "
    "`deliver` with `GB_DELIVERY_COPY=1` to get independent copies."
)


# `type:` in the frontmatter of each text.
ORIGIN_TYPE = "delivery-origin"
INDEX_TYPE = "delivery-index"
# What the text of 2.4 to 2.6.5, which has no mark, looks like: only these lines, in this order. A line that somebody
# added, removed or moved shows; a word changed inside a value does not.
_OLD_HEAD = r"---\ntype: {}\nstatus: current\ncreated: .*\nupdated: .*\ntags: \[get-brolls, entrega\]\n---\n\n"
_OLD_LABELS = (
    "Arquivo", "Candidato", "Título na fonte", "Fonte", "Autor", "Trecho usado", "Direitos", "Licença",
    "Licença URL", "Evidência", "Aprovado por", "sha256 do arquivo coletado", "Original canônico",
)  # fmt: skip
_OLD_TEXTS = {
    ORIGIN_TYPE: re.compile(
        _OLD_HEAD.format(ORIGIN_TYPE)
        + r"# Origem de .*\n\n"
        + "".join(rf"- {label}: .*\n" for label in _OLD_LABELS)
        + r"\n\*\*.*\n\nEste arquivo é gerado por `deliver`\..*\n"
    ),
    INDEX_TYPE: re.compile(
        _OLD_HEAD.format(INDEX_TYPE)
        + r"# Seus trechos\n\n.*\n\n\*\*.*\n\n(?:\|.*\n)+"
        + r"(?:\n## Conflitos\n(?:\n|Estes trechos .*\n|- `.*\n)+)?"
        + r"\n## Próximo passo\n\n(?:.+\n)+"
    ),
}
_MARK = "fingerprint: "
# Far more than any of these texts has: a longer file is another thing, and it is not read.
_LONGEST_TEXT = 16 * 1024 * 1024


def _fingerprint(text):
    """sha256 of the text without the lines of the frontmatter that change on their own: the dates and the mark."""
    head, sep, body = text.partition("\n---\n")
    lines = [line for line in head.split("\n") if not line.startswith(("created: ", "updated: ", _MARK))]
    return hashlib.sha256(("\n".join(lines) + sep + body).encode("utf-8")).hexdigest()


def _marked(lines):
    """The whole text, with its mark as the last line of the frontmatter."""
    text = "\n".join(lines)
    return text.replace("\n---\n", f"\n{_MARK}{_fingerprint(text)}\n---\n", 1)


def _text_of(path):
    """The text of the file `path`; None for a link, a folder, a pipe, a file that is no text or that nobody can read.

    Such a file is not proved to be ours, and it is kept. So is one that is too long to be a text of `deliver`.
    """
    try:
        info = path.lstat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > _LONGEST_TEXT:
            return None
        return path.read_text(encoding="utf-8-sig")
    # lenient: a file that cannot be read, or that is no text, is not proved to be ours, and it is kept
    except (OSError, UnicodeDecodeError):
        return None


def untouched(path, kind):
    """Is `path` still the text that `deliver` wrote there?"""
    text = _text_of(path)
    if text is None:
        return False
    head = text.partition("\n---\n")[0].split("\n")
    mark = next((line.removeprefix(_MARK) for line in head if line.startswith(_MARK)), None)
    if mark is None:
        return bool(_OLD_TEXTS[kind].fullmatch(text))
    return f"type: {kind}" in head and mark.strip() == _fingerprint(text)


def aside_text(target, name, planned=False):
    """The warning about a text that the person changed: it gets this other `name`, and is never overwritten."""
    what = (
        f"`deliver` will keep it as `{name}`, in the same folder, and write a new `{target.name}`."
        if planned
        else f"it was not overwritten: it is now `{name}`, in the same folder, and a new `{target.name}` was written."
    )
    return f"{labels.shown(target)} is not as `deliver` wrote it (it may have your notes), so {what}"


_MEDIA = re.compile(r"^- (?:File|Arquivo): `(.*)`$", re.MULTILINE)


def media_named(path):
    """The file that an `ORIGEM.md` describes, also when the person changed the text; None when it says none."""
    found = _MEDIA.search(_text_of(path) or "")
    return found and found[1]


# What `Left` reads back from an `ORIGEM.md`, under the labels of today and the ones of 2.4 to 2.6.5.
_FACTS = {
    "candidate": re.compile(r"^- (?:Candidate|Candidato): `(.*)`$", re.MULTILINE),
    "sha256": re.compile(r"^- sha256 (?:of the collected file|do arquivo coletado): `([0-9a-f]{64})`$", re.MULTILINE),
    "original": re.compile(r"^- (?:Canonical original|Original canônico): `(.*)`$", re.MULTILINE),
}


def origin_facts(path):
    """What an `ORIGEM.md` says of its clip, also when somebody wrote in it or when an earlier version made it."""
    text = _text_of(path) or ""
    found = {name: label.search(text) for name, label in _FACTS.items()}
    return {name: match[1] for name, match in found.items() if match}


def _frontmatter(kind, created, tags):
    today = date.today().isoformat()  # noqa: DTZ011 - local date; tz-aware would shift day near midnight
    return [
        "---",
        f"type: {kind}",
        "status: current",
        f"created: {created or today}",
        f"updated: {today}",
        f"tags: [{', '.join(tags)}]",
        "---",
        "",
    ]


def created_in(path):
    """Keep the `created` of a file already generated: running again does not change the history."""
    for line in (_text_of(path) or "").splitlines()[:8]:
        if line.startswith("created:"):
            return line.split(":", 1)[1].strip()
    return None


def _segment_label(c):
    start = (c.get("segment") or {}).get("start_s")
    end = (c.get("segment") or {}).get("end_s")
    if start is None or end is None:
        return "not set"
    return f"{start:g} s → {end:g} s"


def _author(c):
    """Who is credited for the source: `creator.name` when it exists, otherwise the raw channel/uploader.

    Video providers often return only `channel`/`uploader`; saying "not
    provided" with the channel name at hand hides a credit that exists.
    """
    for value in (
        (c.get("creator") or {}).get("name"),
        c.get("channel"),
        c.get("uploader"),
        (c.get("media") or {}).get("channel"),
        (c.get("media") or {}).get("uploader"),
    ):
        if isinstance(value, str) and value.strip():
            return value.strip()
    return "not provided"


def plugin_label(c):
    """Id of the plugin that owns the source of the candidate, or `None` for the built-in sources.

    It only reads the manifest/pin (`loader.declared_by`, never runs plugin code); a plugin
    that left the folder since the search falls back to the source name stored in the candidate."""
    from .providers import BUILTIN_CAPABILITIES

    provider = c.get("provider")
    if not isinstance(provider, str) or provider in BUILTIN_CAPABILITIES:
        return None
    from .sdk import loader

    row = loader.declared_by(provider)
    return row["id"] if row else provider


# Only the characters that open markup inside a line: `<img>`, `[link](url)`,
# `**emphasis**`, `` `code` ``, the `|` of a table, `%%comment%%` and `==highlight==` from
# Obsidian, `~~struck~~`, `#tag`, `$math$`, `{attribute}`. Period, comma, hyphen and
# colon stay as they are: the text is still readable when pasted into a description.
_MARKDOWN_SIGNIFICANT = re.compile(r"([\\`*_\[\]()<>!|%~=#${}])")
# In the text of a built-in source, only what opens an image, a link or a tag (and the backslash that would undo the
# escape): an ordinary title comes out as it is. A bare address, from its `://` or `www.` to the next blank, takes a
# backslash as part of itself: there the same characters go percent-encoded.
_MARKDOWN_ACTIVE = re.compile(r"(?i)(?P<address>(?:://|www\.)[^ ]*)|[\\\[\]<]")
_ADDRESS_ACTIVE = str.maketrans({char: f"%{ord(char):02X}" for char in "\\[]<"})
# Autolink without `<>`: only the trigger is broken (`https\://`, `www\.`).
_AUTOLINK_SCHEME = re.compile(r"://")
_AUTOLINK_WWW = re.compile(r"(?i)\b(www)\.")
# Prefixes that the core writes in front of a plugin text stored as evidence (the labels of `sdk.guard`), then the ones
# that 2.6.x wrote, read forever. What follows any of them is escaped.
_PLUGIN_EVIDENCE_PREFIXES = (
    "License recorded by the plugin ",
    "Conditions reported by the plugin ",
    "Licença registrada pelo plugin ",
    "Condições informadas pelo plugin ",
)


def _escape_active(match):
    """What `_MARKDOWN_ACTIVE` found, without effect in Markdown/HTML."""
    return match[0].translate(_ADDRESS_ACTIVE) if match["address"] else "\\" + match[0]


def inert(value, plugin):
    """`value` on one line with its Markdown/HTML escaped by a backslash: a title with `<img>` or
    `[link](url)` comes out as text in ORIGEM.md/credits.md, never as a remote image or a link.

    From a plugin (`plugin` is not `None`), every character that Markdown/HTML interprets is escaped,
    `**bold**` included; from a built-in source, only what opens an image, a link or a tag, and
    its address stays a working link."""
    text = one_line(value)
    if plugin is None:
        return _MARKDOWN_ACTIVE.sub(_escape_active, text)
    text = _MARKDOWN_SIGNIFICANT.sub(r"\\\1", text)
    text = _AUTOLINK_SCHEME.sub(r"\\://", text)
    return _AUTOLINK_WWW.sub(r"\1\\.", text)


def code(value):
    """`value`, such as the name of a file, as code in Markdown: on one line, and with no markup that works."""
    text = one_line(value)
    longest = max(map(len, re.findall("`+", text)), default=0)
    fence = "`" * (longest + 1)
    return f"{fence} {text} {fence}" if longest else f"`{text}`"


def evidence_line(evidence, plugin):
    """Evidence items joined by `"; "`. In a plugin candidate, the text after the
    prefix that the core put on a plugin record (license, preset conditions) comes out
    inert, and so does the license address that a source gave; what the person said
    comes out as they said it. A record from before a repeated `permit` added nothing
    may hold the same sentence twice: it comes out once."""
    items = []
    for item in evidence or []:
        text = one_line(item)
        if plugin is not None and text.startswith(_PLUGIN_EVIDENCE_PREFIXES):
            head, sep, tail = text.partition(": ")
            text = head + sep + inert(tail, plugin) if sep else inert(text, plugin)
        elif text.lower().startswith("https://"):
            text = inert(text, None)
        items.append(text)
    return "; ".join(dict.fromkeys(items))


def source_label(c, plugin):
    """The "Source:" line of ORIGEM.md/credits.md. Built-in source: the URL or "local
    original", as always; plugin source: the plugin and the URL (or "local file").
    Before, it said "local original" without saying where the file came from.
    `plugin` is the `plugin_label(c)` that the caller already calculated."""
    url = c.get("source_url")
    if plugin is None:
        return inert(url, plugin) if url else "local original"
    return f"plugin {plugin} ({inert(url, plugin) if url else 'local file'})"


def render_origin(c, media_name, created=None, method="hardlink", canonical=None):
    """`ORIGEM.md` of the clip: source, creator, range, rights and sha256 of the file.

    `canonical` is where the original is, relative to the project root (`broll/…` in
    layout 1); without it, `brolls/` + the logical path of the manifest, as always.
    """
    rights = c.get("rights") or {}
    approval = c.get("approval") or {}
    plugin = plugin_label(c)
    lines = _frontmatter(ORIGIN_TYPE, created, ["get-brolls", "entrega"])
    # Every value that comes from the candidate goes through `one_line`: a title/license/evidence
    # with a line break (a plugin, or a ledger edited by hand) never forges another
    # "- Rights:"/"- Approved by:" line in this record. Normal text comes out identical.
    lines += [
        f"# Origin of {one_line(media_name)}",
        "",
        f"- File: `{one_line(media_name)}`",
        f"- Candidate: `{one_line(c['id'])}`",
        f"- Title at the source: {inert(shown_title(c) or 'not provided', plugin)}",
        f"- Source: {one_line(source_label(c, plugin))}",
        f"- Creator: {inert(_author(c), plugin)}",
        f"- Range used: {_segment_label(c)}",
        f"- Rights: {one_line(rights.get('status') or 'unknown')}",
        f"- License: {inert(rights.get('license_name') or 'see the evidence', plugin)}",
        f"- License URL: {inert(rights.get('license_url') or 'not provided', plugin)}",
        "- Evidence: " + (evidence_line(rights.get("evidence"), plugin) or "not recorded"),
        f"- Approved by: {one_line(approval.get('by') or 'not recorded')}"
        + (f" ({one_line(approval.get('channel'))})" if approval.get("channel") else ""),
        f"- sha256 of the collected file: `{one_line((c.get('output') or {}).get('sha256') or 'not calculated')}`",
        "- Canonical original: `"
        + (one_line(canonical) if canonical else f"brolls/{one_line((c.get('output') or {}).get('path'))}")
        + "`",
        "",
        EDIT_WARNING if method in ("hardlink", "symlink") else COPY_NOTE,
        "",
        (
            "This file is written by `deliver`. The whole `entrega/` folder can be deleted "
            "and rebuilt: what counts is the collected original."
        ),
        "",
    ]
    return _marked(lines)


# In a mixed delivery (some links, some copies), neither global note is true: one
# says "editing here is editing the original" about files that are independent copies, the
# other says the opposite about hardlinks. The answer becomes a column, row by row.
MIXED_NOTE = (
    "**This delivery has both cases.** Some files are the collected "
    "originals under another name (hardlinks), and some are independent copies, because the "
    "system did not allow a link for all of them. The **Editing** column says which is which: "
    "`shared original` is read-only, and editing it edits the original "
    "(copy it before you change it); `editable` is yours to change freely. To get everything "
    "as copies, run `deliver` with `GB_DELIVERY_COPY=1`."
)
# Label of each row when the delivery is mixed.
EDIT_LABELS = {"copy": "editable", "hardlink": "shared original", "symlink": "shared original"}


def _mixed(rows):
    """Does the delivery have a copy and a link at the same time? Then neither global note works."""
    kinds = {"copy" if row.get("method") == "copy" else "link" for row in rows if row.get("method")}
    return len(kinds) > 1


def render_index(rows, for_human=None, created=None, conflicts=(), copies=False):
    """`entrega/README.md`: the table that answers “where are my files”."""
    mixed = _mixed(rows)
    columns = ["beat", "narration", "target", "file", "state", "rights"]
    headers = ["Beat", "Narration", "Target", "File", "State", "Rights"]
    if mixed:
        columns.append("edit")
        headers.append("Editing")
    lines = _frontmatter(INDEX_TYPE, created, ["get-brolls", "entrega"])
    lines += [
        "# Your clips",
        "",
        (
            "Each folder is one part of the video, in the order of BRIEF.md: use it to check and to "
            "send. In the editor, import the collected clips themselves (`broll/` in a project made "
            "with `init`), because these folders are renumbered when the order changes. The "
            "`ORIGEM.md` next to each clip says where it came from and what you said about being "
            "allowed to use it."
        ),
        "",
        MIXED_NOTE if mixed else (COPY_NOTE if copies else EDIT_WARNING),
        "",
        "| " + " | ".join(headers) + " |",
        "|" + "---|" * len(headers),
    ]
    for row in rows:
        cells = {**row, "target": row.get("target") or "—"}
        if mixed:
            cells["edit"] = EDIT_LABELS.get(row.get("method") or "", "—")
        # `target` comes inert from the plan, which knows whether a plugin wrote it.
        texts = [one_line(cells[key]) if key == "target" else inert(cells.get(key) or "—", None) for key in columns]
        lines.append("| " + " | ".join(text.replace("|", "/") for text in texts) + " |")
    if not rows:
        # The empty row comes from the same columns as the header: counting cells by hand
        # left the table crooked (5 cells for 6 columns) in every project without a clip.
        empty = dict.fromkeys(columns, "—")
        # "Delivered", not "collected": the clips may be there, in conflict or waiting for `verify`.
        empty["file"] = "no clip delivered yet"
        lines.append("| " + " | ".join(empty[key] for key in columns) + " |")
    if conflicts:
        # Plain text is a file edited by the person; `(file, reason)` is another reason.
        edited = [item for item in conflicts if isinstance(item, str)]
        other = [item for item in conflicts if not isinstance(item, str)]
        lines += ["", "## Conflicts", ""]
        if edited:
            lines += [
                (
                    "These clips were not rebuilt because the file in `entrega/` differs from the "
                    "collected original: it looks like your edit, so it was not overwritten. "
                    "Rename the file, or move it out of `entrega/`, and run `deliver` again:"
                ),
                "",
            ]
            lines += [f"- {code(item)}" for item in edited]
        if other:
            lines += [*([""] if edited else []), "These clips were left out for the reason given on each line:", ""]
            lines += [f"- {code(path)}: {note}" for path, note in other]
    lines += ["", "## Next step", "", for_human or "Nothing pending here.", ""]
    return _marked(lines)
