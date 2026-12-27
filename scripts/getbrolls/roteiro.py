"""`ROTEIRO.md`: the content of the video in script form, with scenes, directives and lines.

The file belongs to the person. This module only reads and validates; `roteiro_sync` writes
ids and status. In the frontmatter, the getbrolls keys accept a closed subset of YAML (one
`key: value` line, optional quotes): the rest of YAML in them is refused with the line, never
"interpreted". A key of another tool (the Obsidian properties, such as `tags`, `aliases` and
`created`) is ignored, together with the list or block lines that come below it. Hidden text
(an HTML comment, an HTML element, Obsidian's `%%`, an invisible or text direction character,
a stray CR) is an error: the human review has to see everything that becomes a beat.
"""

import difflib
import re
import unicodedata
from dataclasses import dataclass, replace

from . import labels, logs, roteiro_frontmatter
from ._paths import strict_exists, strict_is_file
from .limits import MAX_HINT_S
from .roteiro_frontmatter import _unquote, fold, parse_frontmatter, roteiro_path
from .sdk.names import NAME_RE

_log = logs.get("roteiro")

LAYOUTS = ("A-ROLL", "BROLL", "SPLIT", "FULL", "UGC")
# Re-export: code that already imported from here (`from .roteiro import GENRES`, `roteiro.is_roteiro`
# etc.) stays the same; the body of this module does not use them (they live in `roteiro_frontmatter`,
# the leaf that `brief_source.retired_beat_ids` reads without pulling in `enabled_plugins`/`sdk.loader`).
ASPECT_TO_FORMAT = roteiro_frontmatter.ASPECT_TO_FORMAT
GENRES = roteiro_frontmatter.GENRES
STATUSES = roteiro_frontmatter.STATUSES
frontmatter_key = roteiro_frontmatter.frontmatter_key
is_roteiro = roteiro_frontmatter.is_roteiro
# Reserved direction directives: recognized and refused until the version that implements them.
RESERVED_DIRECTIVES = ("DIRECAO", "TRANSICAO", "RITMO", "VELOCIDADE")
LAYERS = ("LETTERING", "SFX", "MUSICA", "COMP")
WORDS_PER_S = 2.5
MIN_SPOKEN_S = 1.5
SILENT_SCENE_S = 2.0
END_ANCHOR = "fim"
# c01…c999; never c00/c000, and only ASCII digits (`\d` would accept "c٠١").
SCENE_ID_RE = re.compile(r"c(?!0+$)[0-9]{2,3}")
SCENE_BEAT_RE = re.compile(r"c(?!0+(?:-|$))[0-9]{2,3}(?:-[ab])?")
_WHOLE = re.compile(r"^\[([^\[\]]+)\]$")
# A scene note in the middle of a line: `[laughs]`. It is not a link (`[x](url)`), a wikilink
# (`[[x]]`) or a checkbox; without a nested quantifier (linear on a long line).
_NOTE = re.compile(r"(?<!\[)\[([^\[\]\n]+)\](?![\](])")
_CHECKBOX = re.compile(r"^\s*[-*+]\s+\[[ xX]\]\s*")
_PLACEHOLDER = re.compile(r"\{[^{}\n]{1,200}\}")
# `<` followed by a letter (with `/`, `!` or `?` in between) opens an HTML element, which Obsidian
# renders and can hide; `<3` and `a < b` are still text.
_HTML_TAG = re.compile(r"<[/!?]?[^\W\d_]")
# Invisible characters and direction controls that hide or reorder text on screen. ZWJ (U+200D)
# and ZWNJ (U+200C) are allowed: they are part of emoji and of writing systems such as Devanagari.
_INVISIBLE = frozenset(
    "\u200b\u2060\ufeff" + "".join(map(chr, range(0x202A, 0x202F))) + "".join(map(chr, range(0x2066, 0x206A)))
)
_WORD = re.compile(r"\w+")
# A single quote only closes the argument when it comes before `|` or the end: `don't` is still text.
_SINGLE_CLOSE = re.compile(r"\s*(?:\||$)")
_TAKE = re.compile(r"[a-z0-9][a-z0-9_-]{0,19}")
# "a" and "b" are the suffixes of the sides of SPLIT (`c03-a`): a take with that name, or one that
# starts with "a-"/"b-" (`c03-a-t2` is the take t2 of side a), would collide.
RESERVED_TAKES = ("a", "b")
SIDE_PREFIXES = ("a-", "b-")
_EXT = re.compile(r"^([a-z][a-z0-9_]{1,31}):([a-z0-9][a-z0-9-]*)(?::(.*))?$")
# Key = uppercase without accents and without anything that is not a letter or a number.
_SYNONYMS = {
    "AROLL": "A-ROLL", "APRESENTADOR": "A-ROLL", "TALKINGHEAD": "A-ROLL",
    "BROLL": "BROLL",
    "SPLIT": "SPLIT", "FRAMESPLIT": "SPLIT", "SPLITSCREEN": "SPLIT",
    "FULL": "FULL", "FULLSCREEN": "FULL",
    "UGC": "UGC",
    "LETTERING": "LETTERING", "HEADLINE": "LETTERING", "TEXTO": "LETTERING",
    "SFX": "SFX",
    "MUSICA": "MUSICA", "TRILHA": "MUSICA", "MUSIC": "MUSICA",
    "COMP": "COMP", "COMPOSICAO": "COMP",
}  # fmt: skip
# How many arguments each directive accepts: (minimum, maximum).
_ARITY = {
    "A-ROLL": (0, 1), "BROLL": (1, 1), "SPLIT": (2, 2), "FULL": (1, 1), "UGC": (1, 1),
    "LETTERING": (1, 2), "SFX": (1, 1), "MUSICA": (1, 1), "COMP": (1, 1),
}  # fmt: skip


@dataclass(frozen=True)
# A contract tested field by field (`.plugin`/`.name`/`.anchor`/`.word_offset`
# in tests/test_roteiro_hardening.py and tests/test_roteiro_parser.py): grouping the fields
# would break those assertions; the fields must not change without updating the tests.
class Directive:  # pylint: disable=too-many-instance-attributes
    """A `[KIND: args]` directive (or note) of one line of the script, already with its time anchor."""

    kind: str
    args: tuple[str, ...]
    line: int
    plugin: str | None = None
    name: str | None = None
    # One per argument: the value came in quotes (a title card, not a search target).
    quoted: tuple[bool, ...] = ()
    # Index (0-based) of the spoken line that comes right after, or "fim"; and how many
    # spoken words the scene already had before it. The exporter anchors the time on this.
    anchor: int | str | None = None
    word_offset: int | None = None


@dataclass(frozen=True)
# A contract that several modules read (and that the tests check field by field): grouping
# the fields would break `roteiro_plan`/`export_plan` and the test assertions by name.
class Scene:  # pylint: disable=too-many-instance-attributes
    """A scene read from the script: its title, layout, layers, extensions, lines and time metrics."""

    title: str
    scene_id: str | None
    line: int
    layout: Directive
    layers: tuple[Directive, ...]
    extensions: tuple[Directive, ...]
    speech: str
    duration_s: float
    over_cap: bool
    speech_clean: str
    notes: tuple[str, ...]
    # `(line, text)` of each starter text of `roteiro --action new` found in the scene, for the messages.
    starter: tuple[tuple[int, str], ...] = ()


@dataclass(frozen=True)
class Roteiro:
    """A whole script already read and validated: the frontmatter metadata, the scenes and the warnings."""

    meta: dict
    scenes: tuple[Scene, ...]
    warnings: tuple[str, ...]


class RoteiroError(ValueError):
    """The errors from reading the script, all at once, each one with its line (1-based)."""

    def __init__(self, errors):
        self.errors = list(errors)
        lines = [f"line {n}: {msg}" if n else msg for n, msg in self.errors]
        super().__init__("ROTEIRO.md needs fixing:\n" + "\n".join(lines))


def _refused(action, reason, exc, **fields):
    """Record the refusal (`roteiro_refused`: action, reason and `error_code`) and return `exc` to raise.

    Never the path, the topic or a line of the script: only the reason and counts.
    """
    return logs.refusal(_log, "roteiro_refused", exc, action=action, reason=reason, **fields)


def path_problem(path):
    """The error when ROTEIRO.md exists but is not an actual file (broken or looping link, folder); None otherwise.

    Never "create it with new": that would push someone to run `new --force` over the link.
    """
    if strict_is_file(path):
        return None
    # lenient: strict_is_file above already raised for a folder it cannot see
    if path.is_symlink():
        try:
            target = path.readlink()
        except OSError:
            target = "?"
        return (
            f"{labels.shown(path)} is a broken link: it points to {labels.shown(target)}, which does not exist or is "
            "not a file. "
            "Fix the link (or replace it with the real file) and try again."
        )
    if strict_exists(path):
        return f"{labels.shown(path)} is a folder, not a file: rename the folder and try again."
    return None


def load_text(project):
    """The text of ROTEIRO.md without BOM and with `\\n` line endings; the error is clear when the file is missing."""
    path = roteiro_path(project)
    problem = path_problem(path)
    if problem:
        raise _refused("load", "path_problem", ValueError(problem))
    if not strict_is_file(path):
        raise _refused(
            "load",
            "missing",
            ValueError(
                "This project has no ROTEIRO.md. Create it with `roteiro --action new --genero reels --tema TOPIC`."
            ),
        )
    try:
        return path.read_text(encoding="utf-8-sig").replace("\r\n", "\n")
    except UnicodeDecodeError:
        raise _refused(
            "load", "not_utf8", ValueError("ROTEIRO.md is not in UTF-8. Save the file as UTF-8 and try again.")
        ) from None


def enabled_plugins():
    """Ids of the enabled plugins, from the pre-load inventory (manifest and pin): no plugin code runs."""
    from .sdk import loader

    try:
        return frozenset(row["id"] for row in loader.inventory() if row["status"] == "enabled")
    except (ValueError, OSError):
        return frozenset()


def canonical(keyword):
    """Canonical name of the directive (`A-ROLL`, `BROLL`…) for an accepted synonym; None when it is not a directive."""
    key = re.sub(r"[^A-Z0-9]", "", fold(keyword).upper())
    return _SYNONYMS.get(key)


def strip_notes(line):
    """The line without the `[...]` scene notes, with the spaces collapsed; a checkbox and a link stay."""
    box = _CHECKBOX.match(line)
    head = box.group(0) if box else ""
    rest = _NOTE.sub(lambda m: " " if m.group(1).strip() else m.group(0), line[len(head) :])
    return (head + " ".join(rest.split())).strip()


def inline_notes(line):
    """Scene notes in the middle of a line, in order, without the brackets."""
    box = _CHECKBOX.match(line)
    rest = line[box.end() :] if box else line
    return [m.strip() for m in _NOTE.findall(rest) if m.strip()]


def spoken_words(text):
    """Spoken words of a text (`[...]` notes left out): the same counter as `word_offset`."""
    return len(_WORD.findall("\n".join(strip_notes(line) for line in text.split("\n"))))


def estimate(speech):
    """Spoken seconds (~150 words/min in pt-BR); `[...]` notes do not count."""
    words = spoken_words(speech)
    if not words:
        return SILENT_SCENE_S, False
    seconds = round(max(MIN_SPOKEN_S, words / WORDS_PER_S), 1)
    if seconds > MAX_HINT_S:
        return float(MAX_HINT_S), True
    return seconds, False


def _split_args(raw):
    """Split on `|` outside quotes; `\\"` is a literal quote inside the text.

    A double quote opens and closes anywhere. A single quote only opens at the start of the
    argument and only closes before `|` or the end, so that the apostrophe (`don't`) is text.
    """
    parts, current, double, single, started, index = [], [], False, False, False, 0
    while index < len(raw):
        ch = raw[index]
        if ch == "\\" and raw[index + 1 : index + 2] == '"':
            current.append('\\"')
            started = True
            index += 2
            continue
        if ch == '"' and not single:
            double = not double
        elif ch == "'" and not double:
            if single:
                single = _SINGLE_CLOSE.match(raw, index + 1) is None
            elif not started:
                single = True
        if ch == "|" and not double and not single:
            parts.append("".join(current).strip())
            current, started = [], False
        else:
            current.append(ch)
            started = started or not ch.isspace()
        index += 1
    parts.append("".join(current).strip())
    return [p for p in parts if p] if any(parts) else []


def take_problem(take):
    """The error of an A-ROLL take (already folded with `fold`), or None; for the layout and for a side of SPLIT."""
    if not _TAKE.fullmatch(take):
        return "A-ROLL take: use letters, numbers, - or _ (example: [A-ROLL: t2])"
    if take in RESERVED_TAKES:
        return f'the take "{take}" is reserved for a side of SPLIT: use another name'
    if take.startswith(SIDE_PREFIXES):
        return f'the take "{take}" starts with "a-" or "b-", the names of the sides of SPLIT: use another name'
    return None


def _arity_problem(kind, count):
    low, high = _ARITY[kind]
    if low <= count <= high:
        return None
    if kind == "SPLIT":
        return "SPLIT needs two sides: [SPLIT: left | right]"
    if kind == "A-ROLL":
        return "A-ROLL accepts at most one take: [A-ROLL] or [A-ROLL: t2]"
    if count < low:
        return f"{kind} needs a target: [{kind}: ...]"
    return f"{kind} accepts at most {high} argument(s); if the | is part of the text, put the text in quotes"


def _extension(match, inner, number, plugins):
    prefix, name = match.group(1), match.group(2)
    if prefix not in plugins:
        guess = difflib.get_close_matches(prefix, sorted(plugins), n=1, cutoff=0.6)
        hint = (
            f"; did you mean {guess[0]}:{name}?"
            if guess
            else "; enable the plugin (plugins --action list) or remove the directive"
        )
        return None, f'"[{inner}]": the plugin "{prefix}" is not enabled{hint}', None
    pairs = [_unquote(a) for a in _split_args(match.group(3) or "")]
    args, flags = tuple(text for text, _ in pairs), tuple(quoted for _, quoted in pairs)
    return Directive("EXT", args, number, plugin=prefix, name=name, quoted=flags), None, None


def _guess(head):
    """The directive that `head` looks like (a typing mistake), or None: then it is a scene note."""
    key = re.sub(r"[^A-Z0-9]", "", fold(head).upper())
    match = difflib.get_close_matches(key, list(_SYNONYMS), n=1, cutoff=0.75)
    return _SYNONYMS[match[0]] if match else None


def _reserved_directive(head):
    """Name of the reserved direction directive in `head` (with or without the colon), or None (a scene note)."""
    head_key = re.sub(r"[^A-Z0-9]", "", fold(head).upper())
    if head_key in RESERVED_DIRECTIVES:
        return head_key
    # A reserved name without the colon (`[RITMO — fast]`): the name plus a one-word value.
    # A longer phrase (`[ritmo picks up here]`) is still a scene note.
    words = [word.upper() for word in re.findall(r"\w+", fold(head))]
    if words and words[0] in RESERVED_DIRECTIVES and len(words) <= 2:  # noqa: PLR2004 - name + value
        return words[0]
    return None


def _directive(inner, number, plugins):  # noqa: PLR0911 - one return per validation rule
    # pylint: disable=too-many-return-statements  # one return per validation rule
    """(Directive, error, note) for the inside of a `[...]` that takes a whole line; only one of the three is filled."""
    head = inner.partition(":")[0]
    reserved = _reserved_directive(head)
    if reserved:
        message = f'"[{inner}]": {reserved} is reserved for the next version of getbrolls; remove the directive'
        return None, message, None
    ext = _EXT.match(inner.strip())
    if ext and NAME_RE.fullmatch(ext.group(1)) and canonical(ext.group(1)) is None:
        return _extension(ext, inner, number, plugins)
    head, _, rest = inner.partition(":")
    kind = canonical(head)
    if kind is None:
        guess = _guess(head)
        if guess:
            return None, f'"[{inner}]" is not a directive; did you mean {guess}?', None
        return None, None, inner.strip()
    raw_args = _split_args(rest)
    problem = _arity_problem(kind, len(raw_args))
    if problem:
        return None, problem, None
    pairs = [_unquote(value) for value in raw_args]
    texts, flags = [text for text, _ in pairs], tuple(quoted for _, quoted in pairs)
    if kind == "LETTERING" and not flags[0]:
        return None, 'the LETTERING text goes in quotes: [LETTERING: "text" | style]', None
    if kind == "A-ROLL" and texts:
        texts = [fold(texts[0])]
        problem = take_problem(texts[0])
        if problem:
            return None, problem, None
    return Directive(kind, tuple(texts), number, quoted=flags), None, None


def _arg_text(text, quoted):
    """One argument as the parser reads it: a literal `"` becomes `\\"`; in quotes when it came in quotes."""
    escaped = text.replace('"', '\\"')
    return f'"{escaped}"' if quoted else escaped


def skeleton_scenes(doc):
    """Scenes whose target (layout) or line still has the starter text of `roteiro --action new`:
    `[(label, [(line, text), …])]`, with the same line numbers as the warnings of the check."""
    found = []
    for scene in doc.scenes:
        texts = (*scene.layout.args, scene.speech_clean)
        left = [(line, fragment) for line, fragment in scene.starter if any(fragment in text for text in texts)]
        if left:
            found.append((scene.scene_id or f"line {left[0][0]}", left))
    return found


def skeleton_refusal(doc):
    """The message with which `review`/`sync` refuse starter text; None when the script is clean."""
    found = skeleton_scenes(doc)
    if not found:
        return None
    listed = "; ".join(
        ("" if label.startswith("line ") else f"{label}, ") + ", ".join(f"line {line} ({text})" for line, text in left)
        for label, left in found
    )
    return (
        f"The script still has the starter text of `roteiro --action new`: {listed}. The review and the sync only "
        "go on after you replace the text in braces with the real content (the B-roll target and the line of each "
        "scene) in ROTEIRO.md. Check it with `roteiro --action check`."
    )


def directive_text(directive):
    """The layout, layer or plugin directive as the text `[KIND: a | b]`, in the canonical spelling.

    The parser reads the returned text and reaches the same directive (kind, arguments and quotes);
    it is what a recipe writes in place of the original line, which the parser does not keep.
    """
    quoted = directive.quoted or (False,) * len(directive.args)
    args = " | ".join(_arg_text(text, flag) for text, flag in zip(directive.args, quoted, strict=True))
    if directive.kind == "EXT":
        head = f"{directive.plugin}:{directive.name}"
        return f"[{head}: {args}]" if args else f"[{head}]"
    if directive.kind not in (*LAYOUTS, *LAYERS):
        raise ValueError(f"{directive.kind} is not a layout, layer or plugin directive.")
    return f"[{directive.kind}: {args}]" if args else f"[{directive.kind}]"


def _heading(line):
    """(title, id, error) of a `##` line; None when it is not a scene title.

    Without a regex: `strip`/`rfind` are linear even on a line of 5000 spaces.
    """
    text = line.rstrip()
    if not text.startswith("##") or text.startswith("###"):
        return None
    rest = text[2:]
    if rest and not rest[0].isspace():
        return None, None, "a scene title needs a space after ##: `## Title`"
    rest = rest.strip()
    scene_id = None
    if rest.endswith("-->"):
        start = rest.rfind("<!--")
        if start >= 0:
            scene_id = rest[start + 4 : -3].strip()
            rest = rest[:start].rstrip()
    if "<!--" in rest or "-->" in rest:
        return (
            None,
            None,
            "a comment in the title is only valid at the end, and only with the id: `## Title <!-- c01 -->`",
        )
    if not rest:
        return None, None, "the scene title is empty: write `## Title`"
    return rest, scene_id, None


def _open_scene(heading, number, errors, ids):
    title, scene_id, problem = heading
    scene = {
        "title": title or "", "id": None, "line": number, "directives": [], "speech": [], "notes": [], "starter": [],
        "broken": problem is not None, "layout_error": False,
    }  # fmt: skip
    if problem:
        errors.append((number, problem))
        return scene
    if scene_id is not None and not SCENE_ID_RE.fullmatch(scene_id):
        errors.append((number, f'the scene id "{scene_id}" is not valid: use c01, c02… (up to c999)'))
        scene_id = None
    if scene_id is not None:
        if scene_id in ids:
            message = (
                f"the id {scene_id} is repeated on lines {ids[scene_id]} and {number}: "
                "delete the comment in the copy and run sync to get a new id"
            )
            errors.append((number, message))
        ids.setdefault(scene_id, number)
    scene["id"] = scene_id
    return scene


def _spoken_count(scene):
    return sum(1 for line in scene["speech"] if strip_notes(line))


_HTML = "HTML in the script can hide text from the review; write in plain text"
_LONE_CR = "a stray carriage return (CR) hides text from the review: save the file with LF or CRLF line endings"
_HIDDEN = (
    "an HTML comment hides text from the review: delete the <!-- ... --> (only the id at the end of the title is valid)"
)
# `%%text%%` disappears in Obsidian's reading mode: the reviewer would not see what becomes a script line.
_OBSIDIAN = "an Obsidian comment (%%) hides text from the review: delete the %% (or the whole comment)"


def _body_line(scene, line, number, plugins, found):
    """One line inside a scene: a directive, a scene note, a subheading or a script line."""
    errors, warnings = found
    placeholder = _PLACEHOLDER.search(line)
    if placeholder:
        warnings.append(
            f"line {number}: {placeholder.group(0)} looks like starter text; replace it with the real content"
        )
    starter = [text for text in _PLACEHOLDER.findall(line) if text in roteiro_frontmatter.SKELETON_FRAGMENTS]
    scene["starter"].extend((number, text) for text in starter)
    stripped = line.strip()
    whole = _WHOLE.match(stripped)
    if whole and whole.group(1).strip():
        directive, problem, note = _directive(whole.group(1), number, plugins)
        if problem:
            errors.append((number, problem))
            head = whole.group(1).partition(":")[0]
            if (canonical(head) or _guess(head)) in LAYOUTS:
                scene["layout_error"] = True
        elif note is not None:
            scene["notes"].append(note)
            warnings.append(
                f'line {number}: "[{note}]" is not a directive: it was read as a scene note '
                "(it is left out of the script line)"
            )
        else:
            scene["directives"].append((directive, _spoken_count(scene)))
        return
    if stripped.startswith("###"):
        return  # a subheading is the person's own note: neither a script line nor a directive
    scene["notes"].extend(inline_notes(line))
    scene["speech"].append(line.rstrip())


def _line(scene, line, number, plugins, found):
    """Any line after the frontmatter that is not a scene title."""
    errors = found[0]
    if "<!--" in line or "-->" in line:
        errors.append((number, _HIDDEN))  # also applies outside a scene: an H1 cannot open a comment
        return
    if scene is None:
        stripped = line.strip()
        if stripped and not (stripped.startswith("# ") and not stripped.startswith("##")):
            errors.append((number, "text outside a scene: every script line goes after a `## Scene` title"))
        return
    _body_line(scene, line, number, plugins, found)


def _close(scene, errors):
    if scene is None or scene["broken"]:
        return None
    layouts = [d for d, _ in scene["directives"] if d.kind in LAYOUTS]
    if not layouts:
        if not scene["layout_error"]:
            errors.append((scene["line"], f'the scene "{scene["title"]}" needs a layout: {", ".join(LAYOUTS)}'))
        return None
    if len(layouts) > 1:
        errors.append((layouts[1].line, "more than one layout in the same scene; split it into two scenes"))
        return None
    # Same rule as `_spoken_count`: the anchor indexes the lines of `speech_clean`.
    clean = [text for text in (strip_notes(line) for line in scene["speech"]) if text]
    offsets = [0]
    for line in clean:
        offsets.append(offsets[-1] + len(_WORD.findall(line)))
    anchored = [
        replace(d, anchor=position if position < len(clean) else END_ANCHOR, word_offset=offsets[position])
        for d, position in scene["directives"]
    ]
    speech = "\n".join(scene["speech"]).strip()
    duration, over = estimate(speech)
    return Scene(
        title=scene["title"],
        scene_id=scene["id"],
        line=scene["line"],
        layout=next(d for d in anchored if d.kind in LAYOUTS),
        layers=tuple(d for d in anchored if d.kind in LAYERS),
        extensions=tuple(d for d in anchored if d.kind == "EXT"),
        speech=speech,
        duration_s=duration,
        over_cap=over,
        speech_clean="\n".join(clean),
        notes=tuple(scene["notes"]),
        starter=tuple(scene["starter"]),
    )


def _parse_body(lines, start, plugins, errors):
    """Scenes and warnings of the script body (after the frontmatter); layout errors go into `errors`."""
    scenes, warnings, current, ids = [], [], None, {}
    for index in range(start, len(lines)):
        number = index + 1
        line = lines[index]
        if "%%" in line:
            errors.append((number, _OBSIDIAN))  # title, H1, directive or script line: any line of the body
        if _HTML_TAG.search(line):
            errors.append((number, _HTML))
        heading = _heading(line)
        if heading is not None:
            scene = _close(current, errors)
            if scene:
                scenes.append(scene)
            current = _open_scene(heading, number, errors, ids)
            continue
        _line(current, line, number, plugins, (errors, warnings))
    scene = _close(current, errors)
    if scene:
        scenes.append(scene)
    return scenes, warnings


def _invisible_problems(lines):
    """Errors for an invisible character, a direction control and a stray CR, on any line (the frontmatter too)."""
    errors = []
    for index, line in enumerate(lines):
        for ch in dict.fromkeys(ch for ch in line if ch in _INVISIBLE):
            name = f"{unicodedata.name(ch)} (U+{ord(ch):04X})"
            errors.append((index + 1, f"the invisible character {name} hides text from the review: delete it"))
        if "\r" in line:
            errors.append((index + 1, _LONE_CR))
    return errors


def parse(text, plugins=None):
    """Read the whole script; all the errors at once (`RoteiroError`), warnings in `warnings`.

    `plugins`: plugin ids accepted in `[plugin:name]`; None = the ones enabled now.
    """
    if plugins is None:
        plugins = enabled_plugins()
    lines = text.removeprefix("\N{ZERO WIDTH NO-BREAK SPACE}").replace("\r\n", "\n").split("\n")
    meta, start, errors = parse_frontmatter(lines)
    errors += _invisible_problems(lines)
    scenes, warnings = _parse_body(lines, start, plugins, errors)
    if errors:
        raise _refused("parse", "invalid", RoteiroError(sorted(errors)), problems=len(errors))
    warnings += [
        f'line {s.line}: the scene "{s.title}" is over {int(MAX_HINT_S)} s; split the scene'
        for s in scenes
        if s.over_cap
    ]
    total = round(sum(s.duration_s for s in scenes), 1)
    target = meta.get("duracao_alvo_s")
    if target and total > target:
        warnings.append(f"the estimated duration of {total} s is over duracao_alvo_s ({target} s)")
    return Roteiro(meta=meta, scenes=tuple(scenes), warnings=tuple(warnings))
