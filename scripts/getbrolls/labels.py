"""Machine paths in text for the person: each known folder becomes its label.

A message, a warning or a log line never has the absolute path of this machine
(`docs/CLI_CONTRACT.md`, "No machine paths"). The folder is named by its label: `<project>/…`
(the project of the command), `<client>/…` (when the caller knows the client's folder),
`$GB_HOME/…`, `$GB_CACHE_DIR/…`, `$GB_RUNTIME_DIR/…`, `$TMPDIR/…` and `~/…`. Outside all of them,
what is left is `<folder outside the project>/#<hash>.<ext>`, never the path or the name. The path that the person
typed and that the command gives back as it came does not go through here.
"""

import contextlib
import errno
import functools
import os
import re
import tempfile
import urllib.parse
from pathlib import Path, PurePath

from . import _paths, _tokens, redaction

OUTSIDE = "<folder outside the project>"
# The `--project` as the person typed it and the folder it stands for (`note_typed_project`): the I/O error of a
# file inside it (or of a folder above it, such as the locked folder) gives it back in their words (`as_typed`).
_TYPED: list[tuple[str, tuple[Path, ...]]] = []
# The same for each other file or folder that the person typed in an option or in a variable (`note_typed_file`).
_TYPED_FILES: list[tuple[str, tuple[Path, ...]]] = []
# Mark of the typed path during redaction: with no slash, no folder pattern touches it.
_TYPED_MARK = "\x00typed\x00"
# The start of the same for the folder or the file of a suggested command, which is whole and quoted (`_commanded`).
_COMMAND_MARK = "\x00command"
# The files that a suggested command names with `--path` (`note_command_file`).
_COMMAND_FILES: list[str] = []
# And for each file of `note_typed_file` (`keeping_typed`).
_FILE_MARK = "\x00file"
# The typed `--project` only as a whole path and with nothing inside it (`at /x/proj;`, `'~/x'`): never
# `/x/proj2` nor `/x/proj/brolls`, which are other paths and go out by their label.
_TYPED_END = r"(?=$|[\s;,'\")\]:]|\.(?:$|\s))"
# Limit of the redaction's input (64 KiB): a longer text goes out whole as `<text omitted: N characters>`. It is
# never cut before it is redacted: a path or a token cut in the middle would not match the pattern and would be
# left raw. The caller's cut by length (the log value, the message) comes AFTER the redaction.
INPUT_MAX = 65_536


def anchors(project=None, extra=()):
    """`(folder, label)` of this machine, for `_paths.label`: `extra` first, then the project
    (`project`, or the one of the running command), `$GB_HOME`, the cache, an explicit `$GB_RUNTIME_DIR`,
    the temporary folder and the home folder. Never raises; a folder that cannot be known is left out."""
    from . import logs  # local: logs imports this module

    found = [(root, tag) for root, tag in extra if root is not None]
    project = project if project is not None else logs.project_root()
    if project is not None:
        found.append((Path(project).expanduser(), "<project>"))
        found.extend((spelling, "<project>") for spelling in _typed_spellings(project))
    with contextlib.suppress(OSError, RuntimeError, ValueError):
        found.append((_paths.gb_home(), "$GB_HOME"))
    with contextlib.suppress(OSError, RuntimeError, ValueError):
        from .config import cache_root  # local: config is heavy and imports runtime

        found.append((cache_root(), "$GB_CACHE_DIR"))
    runtime_dir = os.environ.get("GB_RUNTIME_DIR")
    if runtime_dir:
        found.append((Path(runtime_dir), "$GB_RUNTIME_DIR"))
    with contextlib.suppress(OSError, RuntimeError, ValueError):
        found.append((Path(tempfile.gettempdir()), "$TMPDIR"))
    with contextlib.suppress(OSError, RuntimeError, ValueError):
        found.append((Path.home(), "~"))
    return found


def _typed_spellings(project):
    """How the person wrote the `--project` (`note_typed_project`) when it is the same folder as `project`, compared
    by the real path: a link to the folder or, on Windows, the short name (`RUNNER~1`) of a folder with a long
    name. Only the lexical spelling counts here; the resolved one is what `project` already has. Never raises."""
    typed = _TYPED[:1]  # one read: another thread may forget the typed project between a test and an index
    if not typed:
        return ()
    try:
        held = os.path.normcase(os.path.realpath(Path(project).expanduser()))
        return tuple(
            spelling
            for spelling in typed[0][1]
            if os.path.normcase(os.path.realpath(spelling)) == held and str(spelling) != str(project)
        )
    except (OSError, RuntimeError, ValueError):
        return ()


def shown(path, *, project=None, extra=()) -> str:
    """`path` for a message: the label of the deepest folder that holds it, or
    `<folder outside the project>/#<hash>.<ext>` (`_hidden_name`). Never the absolute path; never raises."""
    if not isinstance(path, (str, os.PathLike)) or not str(path):
        return str(path)  # nothing that names a folder (`None`): as it came
    found = _paths.label(path, anchors(project, extra))
    if found is not None:
        return found
    name = _hidden_name(path)
    return f"{OUTSIDE}/{name}" if name else OUTSIDE


def around_program(value, redacted) -> str:
    """`redacted` applied to `value` around each mention of the program of the suggested commands
    (`_paths.cli_prefix_text`), which stays as it is: with a label in its place, the command would not run."""
    program = _paths.program_in(value)
    return program.join(redacted(part) for part in value.split(program)) if program else redacted(value)


def text(value, *, project=None, extra=(), commands=False) -> str:
    """`value` (free text: the reason of an `OSError`, a log line) with each spelling of the
    folders of `anchors` replaced by its label, only as a whole path; the absolute path that none of them
    held (the sibling `Project 2` of `Project`, a folder on another disk) goes out through `outside`, with the
    hash of the name: nothing that goes through here has the machine path. The path that the person
    typed and that the message gives back as it came does not go through here. `commands=True`, only for a message:
    a suggested command keeps its program, so that it still runs."""
    result = bounded(value)
    if result != str(value):
        return result  # omitted whole: nothing to redact
    if commands:
        return around_program(result, lambda part: text(part, project=project, extra=extra))
    result = _tokens.hide_labelled(_tokens.hide(result))  # credentials first: no folder or path rule ever sees one
    if "/" not in result and "\\" not in result and "%" not in result:
        return result  # no path in it, not even URL-encoded (once or twice): the common case of a log value
    ordered = sorted(anchors(project, extra), key=lambda pair: len(_real_parts(pair[0])), reverse=True)
    for root, tag in ordered:
        result = _paths.replace_folder(result, root, tag)
    return outside(result)


def note_typed_project(typed, project) -> None:
    """Keep the typed `--project` (`~/x`, `proj`) and the folder it stands for, as written and resolved (on macOS
    `/var/…` is `/private/var/…`), for `as_typed`."""
    written = _paths._lexical(Path(project).expanduser())  # pylint: disable=protected-access
    _TYPED[:] = [(str(typed), tuple(dict.fromkeys((written, Path(os.path.realpath(written))))))]


def expanded(typed) -> Path:
    """The path that the person typed, with `~` as the home folder. A `~name` that is nobody here stays as it is, as
    in the shell: nothing is there, and the command says so."""
    try:
        return Path(typed).expanduser()
    except RuntimeError:
        return Path(typed)


def real_path(typed) -> Path:
    """`expanded` with the links followed. A loop of links stays as it is (`resolve` of 3.11 raises on it)."""
    return Path(os.path.realpath(expanded(typed)))


def note_typed_file(typed) -> None:
    """Keep a file or a folder that the person typed (`--file ~/x.json`, `GB_RULES_FILE`), for `as_typed`. Never
    raises: a path that cannot be read as one is refused by the command that opens it."""
    if "\0" in str(typed):
        return  # no system has such a name, but Windows follows its links without an error
    with contextlib.suppress(OSError, ValueError):
        written = _paths._lexical(expanded(typed))  # pylint: disable=protected-access
        known = (str(typed), tuple(dict.fromkeys((written, real_path(typed)))))
        if known not in _TYPED_FILES:
            _TYPED_FILES.append(known)


def note_command_file(path) -> None:
    """Keep the file that a suggested command names with `--path`: without the whole path, it would not run."""
    if str(path) not in _COMMAND_FILES:
        _COMMAND_FILES.append(str(path))


def forget_typed_project() -> None:
    """Forget the typed `--project` and the other typed paths (another command, or tests)."""
    _TYPED.clear()
    _TYPED_FILES.clear()
    _COMMAND_FILES.clear()


def typed_file(path) -> str | None:
    """`path` in the person's words, when it is a file or a folder of `note_typed_file`, or something inside it that
    no label names (what was typed plus the rest): `None` otherwise."""
    if not isinstance(path, (str, os.PathLike)) or not str(path):
        return None
    try:
        target = _paths._lexical(path)  # pylint: disable=protected-access
    except (TypeError, ValueError):
        return None
    for typed, roots in tuple(_TYPED_FILES):
        for root in roots:
            if target == root:
                return typed
            # `--path /` holds the whole disk: `$GB_HOME/…` and the others keep their label.
            if root in target.parents and _paths.label(path, anchors()) is None:
                return str(Path(typed, *target.relative_to(root).parts))
    return None


def as_typed(path) -> str | None:
    """`path` in the person's words, when it is a typed file (`typed_file`), the typed `--project`, a file inside it
    (what was typed plus the rest) or a folder above it (what was typed without its last names): `None` otherwise.
    Only compares the text of the paths (nothing from disk): a locked folder above the project also goes out as the
    person wrote it."""
    file = typed_file(path)
    if file is not None or not _TYPED or not isinstance(path, (str, os.PathLike)) or not str(path):
        return file
    typed, roots = _TYPED[0]
    try:
        target = _paths._lexical(path)  # pylint: disable=protected-access
    except (TypeError, ValueError):
        return None
    for root in roots:
        if target == root or root in target.parents:
            return str(Path(typed, *target.relative_to(root).parts)) if target != root else typed
        if target in root.parents:
            above = PurePath(typed.rstrip("/\\"))
            for _level in range(len(root.parts) - len(target.parts)):
                if above.parent == above or str(above.parent) == ".":
                    return None  # above what the person typed: `proj` has no folder above it
                above = above.parent
            return str(above)
    return None


def _commanded(value, typed) -> tuple[str, dict[str, str]]:
    """`value` with the `--project FOLDER` (or the `--path FILE` of `note_command_file`) of each suggested command as a
    mark, and the text of each mark: it goes whole there, as in `summary.do.command`, or the command would not run.
    A folder called `Basic course` or `key=summer` is only a name; what has the shape of a real key goes hidden."""
    marks = {}
    folders = [("--project", str(root)) for root in (typed[1] if typed else ())]
    for index, (option, path) in enumerate((*folders, *(("--path", file) for file in _COMMAND_FILES))):
        whole, mark = f"{option} {_paths.quote_arg(path)}", f"{_COMMAND_MARK}{index}\x00"
        marks[mark] = _tokens.hide(whole)
        value = re.sub(re.escape(whole) + r"(?![\w/\\-])", lambda _found, mark=mark: mark, value)
    return value, marks


def keeping_typed(value, redacted) -> str:
    """`redacted` applied to `value`, where each file of `note_typed_file`, as a whole path, goes out as the person
    typed it: a refusal and the text of a tool (`ffprobe`) name the file they were given."""
    marks = {}
    for index, (typed, roots) in enumerate(tuple(_TYPED_FILES)):
        mark = f"{_FILE_MARK}{index}\x00"
        marks[mark] = redaction.redact(typed, limit=None)
        for whole in dict.fromkeys((marks[mark], *(redaction.redact(str(root), limit=None) for root in roots))):
            pattern = r"(?<![\w/\\.~-])" + re.escape(whole) + _TYPED_END
            value = re.sub(pattern, lambda _found, mark=mark: mark, value)
    result = redacted(value)
    for mark, typed in marks.items():
        result = result.replace(mark, typed)
    return result


def message_of(exc, limit=None, *, project=None) -> str:
    """The text of an error for the command's message: redacted (`redaction.redact`), with the folders by their label
    and the file of an `OSError` inside the `--project` (or above it) as the person typed it; only then the cut."""
    asked = next(iter(_TYPED), None)  # the typed `--project`, read once (see `anchors`)
    value, commands = _commanded(str(exc), asked)
    if asked is not None and not isinstance(exc, OSError):
        value = _asked_as_typed(value, asked[0])
    # Credentials first, on the whole text (and on the typed path it gives back): then the typed path, the labels
    # and the cut.
    value = redaction.redact(value, limit=None)
    typed = as_typed(exc.filename) if isinstance(exc, OSError) and exc.filename else None
    if isinstance(exc, OSError) and typed is None:
        value = _known_names(exc, value, project)  # before the typed project: that one is given back as typed
    name = redaction.redact(exc.filename, limit=None) if typed is not None else ""
    if typed is not None and name in value:
        value = value.replace(name, _TYPED_MARK)
        echoed = redaction.redact(typed, limit=None)
    else:
        value = _asked_as_typed(value, asked[0]) if asked is not None else value
        echoed = _tokens.hide(asked[0]) if asked is not None else _TYPED_MARK
    result = keeping_typed(value, lambda rest: around_program(rest, lambda part: for_log(part, project=project)))
    result = result.replace(_TYPED_MARK, echoed)
    for mark, whole in commands.items():
        result = result.replace(mark, whole)
    return result if limit is None else result[:limit]


def _asked_as_typed(value, typed):
    """The refusal that repeats the `--project` (`Project not found at /x/proj;`) keeps it as typed: a mark there."""
    return re.sub(r"(?<![\w/\\.~-])" + re.escape(typed) + _TYPED_END, lambda _found: _TYPED_MARK, value)


def _known_names(exc, value, project):
    """`value` (the text of `exc`) with each path that the error itself carries (`filename`, `filename2`) replaced
    by its label, matched by its exact text: a name with a space or quotes does not depend on the free-text
    pattern. The longest first, and only as a whole name: `a.mp4` is not the start of `a.mp42`."""
    marks = {}
    for name in (exc.filename, exc.filename2):
        if not isinstance(name, (str, os.PathLike)):
            continue
        written = redaction.redact(os.fspath(name), limit=None)
        if len(written) < _MIN_NAMES or not ("/" in written or "\\" in written):
            continue
        label = shown(name, project=project)
        for spelling in (written, written.replace("\\", "\\\\")):  # as written and as `repr` shows it
            marks[spelling] = label
    for spelling in sorted(marks, key=len, reverse=True):
        value = re.sub(re.escape(spelling) + r"(?!\w)", lambda _found, label=marks[spelling]: label, value)
    return value


def bounded(value, limit=INPUT_MAX) -> str:
    """`value` as it came up to `limit` characters; past that, nothing of it: `<text omitted: N characters>`."""
    result = str(value)
    return result if len(result) <= limit else f"<text omitted: {len(result)} characters>"


_DRIVE_LETTER = re.compile(r"[A-Za-z]:")


def _hidden_name(path) -> str:
    """The name of a file or folder outside every known folder, without saying it: the name of a client's
    file is already the client's data. What stays is the hash with the installation's key and the known extension,
    as in `event=op` (`#3fa2c1d9.mp4`): enough to recognize the same file again, not to read the name."""
    from . import effects  # local: effects imports logs, which imports this module

    name = re.split(r"[/\\]", str(path).rstrip("/\\"))[-1]
    if _DRIVE_LETTER.fullmatch(name):
        return ""  # `C:\` is the root of a disk, as `/` is: no name
    # The key that already exists; never creates it (a command that only reads writes nothing): `effects.message_key`.
    return effects._hashed(name, key=effects.message_key()) if name else ""  # pylint: disable=protected-access


# An absolute path left over in a log text: POSIX (`/a/b`, never after a name, after `/`, after `>` or after `$`:
# a URL, a relative path and a label stay; after a short option, `-o/a/b`, or after a `:` that does not open `//`
# (`error:/a/b`, `PATH=/bin:/a/b`), yes), with `//server/folder` (two names), Windows (`C:\\a\\b`, `C:/a/b`),
# UNC (`\\\\server\\folder`), with an extended prefix (`\\\\?\\C:\\a`, `\\\\?\\UNC\\s\\p`, `\\\\.\\C:\\a`), from the
# root with a single backslash (`\Users\x\a.mp4`: two names or more, the first one, of up to four words, with two
# letters or more and not an escape `\u00e9`/`\x1b`: `\n`, `\d+` and `\w+\.mp4` are text), escaped in JSON
# (`\/Users\/x`), climbing folders (`..\..\Users\x`), `file://` (uppercase or lowercase) or the climb out
# of a label (`<project>/../Other/a.mp4`, `~/../Other`, `$TMPDIR/../Other`): the label only holds inside its own
# folder, so what comes after the `..` is the name of another folder. A single quantifier over one class: linear,
# with nothing to backtrack; where the path ends is up to `_Ends`.
_LABEL_HEAD = r"(?:<[^<>\s/]{1,40}>|\$[A-Z_]{2,20}|~)"
_START = (
    r"(?:/|[A-Za-z]:[\\/]|\\\\(?=\w|[?.]\\)|\\/(?=[\w$.-])"
    r"|\\(?=(?![ux][0-9A-Fa-f]{2,8}\\)[\w$.-]{2,}(?: [\w$.-]+){0,3}\\[\w$.~-])"
    r"|(?:\.\.[\\/])+(?=[\w$.-]{2,}[\\/][\w$.~-])"
    r"|" + _LABEL_HEAD + r"(?=(?:/[^\s/\\'\"`<>|]{1,255}){0,8}/\.\.(?:[/\\]|$|[\s'\"`<>|,;:)\]}]))"
    ")"
)
_ABSOLUTE = re.compile(
    r"\b(?i:file)://(?:localhost)?(?=/)[^\s'\"`\u201c\u201d\u2018\u2019<>|]+"
    r"|(?:(?<![\w:/.~\->\]$%\\])|(?<=(?<![\w-])-[A-Za-z])|(?<=(?<![\w-])-[A-Za-z]{2})|(?<=:)(?=/[^/]))"
    + _START
    + r"[^\s'\"`\u201c\u201d\u2018\u2019<>|:]+"
)
# A path encoded as a URL (`%2FUsers%2Fx%2Fa.mp4`, once or twice): the run of URL characters
# that has an encoded slash. It only starts at the start of the run: linear.
_ENCODED = re.compile(r"(?<![\w%.~+-])(?=[\w.~%+-]*%(?:25)*(?:2[Ff]|5[Cc]))[\w.~%+-]+")
_TRAILING = ",;:()[]{}."
# Where a free-text path outside every known folder ends (`_Ends`): the name may have a space and the text
# does not say where it ends, so the path runs from its start to the end of the line, or to the closer of what
# opened it (a quote, square bracket, parenthesis or brace right before it). With nothing that opens it, it runs
# only to a `: ` or a `; ` (a colon or a semicolon and a blank): that is where the messages put the reason
# (`/x/a.mp4: Invalid data found`) or the rest of the sentence (`at /x/proj; no file was created`), and what comes
# after stays, as long as there is no slash after it on the same line: with a slash
# (`Client; Part 1; Final/a.mp4`) the folder name goes on and so does the path. A `C:\` is not that, and neither is
# a `:` or `;` stuck to the name. Losing the sentence after the path is accepted; leaving a piece of the name is
# not. Whoever knows the name (the `filename` of an `OSError`) replaces it by its exact text before this.
_LINE_END = re.compile(r"[\r\n\x0b\x0c\x1c-\x1e\x85\u2028\u2029]")
_REASON = re.compile(r"[:;]\s")
_CLOSERS = {
    "'": "'",
    '"': '"',
    "`": "`",
    "\u201c": "\u201d",
    "\u2018": "\u2019",
    "(": ")",
    "[": "]",
    "{": "}",
    "<": ">",
}
_QUOTES = frozenset("'\"`\u201c\u2018")
# A single name from the root (`/4`, `/tmp`) says little and is almost never a path: a path has two or more.
_MIN_NAMES = 2
# How many times a URL run is decoded (`%2525252F` is a slash encoded four times).
_DECODE_ROUNDS = 8
# The first folder of a real POSIX path: what exists at the root of this disk plus the usual roots of
# another system. `/v1/search` (a route) and `/review/save` (a server route) are not disk.
_KNOWN_ROOTS = frozenset(
    {"Applications", "Library", "Network", "System", "Users", "Volumes", "cygdrive", "etc", "home", "media"}
    | {"mnt", "net", "opt", "private", "root", "run", "srv", "tmp", "usr", "var", "workspace", "workspaces"}
)


@functools.lru_cache(maxsize=1)
def _roots() -> frozenset[str]:
    """`_KNOWN_ROOTS` and the names at the root of this disk, always case-insensitive."""
    # The text comes from any system (an encoded URL, Windows, the log of another machine), not only from this disk.
    try:
        here = {child.name for child in Path(os.sep).iterdir()}
    except OSError:
        here = set()  # a root it cannot list: only the usual names
    names = _KNOWN_ROOTS | here
    return frozenset(name.casefold() for name in names)


def _climbs_out(rest) -> bool:
    """`rest` (what comes after `<label>/`) climbs above the label's folder: more `..` than names up to there."""
    depth = 0
    for part in re.split(r"[/\\]", rest):
        if part == "..":
            depth -= 1
            if depth < 0:
                return True
        elif part not in ("", "."):
            depth += 1
    return False


def _a_path(core) -> bool:
    """`core` is a disk path: `file://`, UNC, `//server/folder`, a climb out of a label or two
    names or more from the root (`/Users/x`, `C:\\a\\b`), with the first POSIX folder in `_roots`. `/4`,
    `/tmp` alone and `/v1/search` stay."""
    if core.casefold().startswith(("file:", "\\\\")):
        return True
    head = re.match(_LABEL_HEAD + "/", core)
    if head is not None:
        return _climbs_out(core[head.end() :])
    core = core.replace("\\/", "/") if core.startswith("\\/") else core  # a JSON-escaped slash
    core = re.sub(r"^(?:\.\.[\\/])+", "", core)  # a climb from where the text stands: the root is what counts
    names = [name for name in re.split(r"[/\\]", core[2:] if core[1:2] == ":" else core) if name]
    windows = core[1:2] == ":" or core[0] == "\\"
    # `C:\Program Files\x` has one name in its first word: a drive or a backslash root is a path from the first name.
    if len(names) < (1 if windows else _MIN_NAMES):
        return False
    if windows:
        return True
    if core.startswith("//"):
        return True  # `//server/folder`: a network share, whatever the server is called
    return names[0].casefold() in _roots()


def _decoded_path(run):
    """The URL run `run` (`%2FUsers%2Fx%2Fa.mp4`) as the path that it hides, decoded until it is
    stable (at most `_DECODE_ROUNDS` times); `None` when what comes out is not a disk path."""
    decoded = run
    for _round in range(_DECODE_ROUNDS):
        again = urllib.parse.unquote(decoded)
        if again == decoded:
            break
        decoded = again
    if not (re.match(_START, decoded) or decoded.casefold().startswith("file://")):
        return None
    return decoded if _a_path(decoded.rstrip(_TRAILING)) else None


def _marked(path) -> str | None:
    """The path `path` (without its final punctuation) as `<folder outside the project>/#<hash>.<ext>`, or `None`
    when it is not a disk path: a lone slash, a route or a fraction."""
    name = re.split(r"[/\\]", path.rstrip("/\\"))[-1]
    if not name or not any(char.isalnum() for char in name) or not _a_path(path):
        return None
    return f"{OUTSIDE}/{_hidden_name(path)}"


class _Ends:  # pylint: disable=too-few-public-methods
    """Where each free-text path of the same text ends (`end`). The end of the line and the next `: ` or `; ` are
    kept: the starts come in order, so each one is looked for only once per text (linear, even with
    thousands of paths on the same line)."""

    def __init__(self, text_):
        self.text = text_
        self._line = -1
        self._reason = -1
        self._separators_line = -1
        self._separator = -1

    def _next(self, pattern, start, known):
        if known >= start:
            return known
        found = pattern.search(self.text, start)
        return found.start() if found else len(self.text)

    def _last_separator(self, start):
        """Where the last slash (`/` or `\\`) of the current line is, looked for from `start` on (-1 with no slash).
        Kept per line: the starts come in order, so each line is scanned only once."""
        if self._separators_line != self._line:
            self._separators_line = self._line
            self._separator = max(self.text.rfind("/", start, self._line), self.text.rfind("\\", start, self._line))
        return self._separator

    def _reason_end(self, start):
        """The first `: ` or `; ` after `start` with no slash after it, up to the end of the line: it is the sentence
        with the reason. With a slash anywhere after it, on the same line, the folder name may not be over yet
        (`Client; Part 1; Final/a.mp4`) and the path goes on; with no such terminator, it runs to the end of the line.
        Not covered, because no rule tells them apart: a file name with `; ` and no slash after it
        (`Clip; take 2.mp4: error`) looks the same as a sentence."""
        position = start
        while True:
            self._reason = self._next(_REASON, position, self._reason)
            if self._reason >= self._line:
                return self._line
            after = self._reason + 2
            if self._last_separator(after) < after:
                return self._reason
            position = after

    def end(self, start):
        """Where the path that starts at `start` ends: at the closer of what opened it (the quote, with the backslash
        that escapes; the square bracket, the parenthesis or the brace, counting the ones that open inside) or, with
        no closer, at the end of the line; with nothing that opens it, at the first `: ` or `; ` with no slash after
        it on the line (`_reason_end`) or at the end of the line."""
        self._line = self._next(_LINE_END, start, self._line)
        opener = self.text[start - 1] if start else ""
        closer = _CLOSERS.get(opener)
        if closer is None:
            return self._reason_end(start)
        depth, position = 0, start
        while position < self._line:
            char = self.text[position]
            if char == "\\" and opener in _QUOTES:
                position += 2
                continue
            if char == closer:
                if depth == 0:
                    return position
                depth -= 1
            elif char == opener != closer:
                depth += 1
            position += 1
        return self._line


def outside(value) -> str:
    """`value` (a line of the log or of diagnostics.jsonl, already through `text`) with each absolute path that
    no known folder held replaced by `<folder outside the project>/#<hash>.<ext>`: in the log, neither the
    outside folder nor the name stays (`docs/CLI_CONTRACT.md`). The final punctuation comes back after it. The
    replacement can make the text longer (`/a` becomes `<folder outside the project>/#…`): the result passes the limit
    again."""

    def encoded(found):
        decoded = _decoded_path(found.group(0))
        label = _marked(decoded.rstrip(_TRAILING)) if decoded is not None else None
        return found.group(0) if label is None else label

    result = bounded(value)
    if result != str(value):
        return result
    result = _tokens.hide_labelled(_tokens.hide(result))
    if "/" not in result and "\\" not in result and "%" not in result:
        return bounded(result)  # no path in it, not even URL-encoded: the common case of a log value
    result = _ENCODED.sub(encoded, result)
    ends = _Ends(result)
    pieces, position = [], 0
    for found in _ABSOLUTE.finditer(result):
        start = found.start()
        if start < position:
            continue  # inside a path that already ran to its end
        if _marked(found.group(0).rstrip(_TRAILING)) is None:
            continue  # a route, a fraction, a lone root: nothing that names a disk
        end = ends.end(start)
        path = result[start:end]
        core = path.rstrip(_TRAILING)
        pieces.append(result[position:start] + (_marked(core) or OUTSIDE) + path[len(core) :])
        position = end
    pieces.append(result[position:])
    return bounded("".join(pieces))


def for_log(value, limit=None, *, project=None) -> str:
    """`value` for the log, the diagnostics or the message: the folders by their label (`text`, with `project` or the
    project of the running command), what was left outside by its hash (`outside`) and only then the cut at `limit`:
    a cut before that would leave the start of a path raw."""
    result = outside(text(value, project=project))
    return result if limit is None else result[:limit]


def labelled(value, *, project=None):
    """`value` (a JSON: dict, list, text) with `text` and then `outside` applied to each text inside it."""
    if isinstance(value, dict):
        return {key: labelled(item, project=project) for key, item in value.items()}
    if isinstance(value, list):
        return [labelled(item, project=project) for item in value]
    return outside(text(value, project=project)) if isinstance(value, str) else value


def reason(exc, *, project=None) -> str:
    """The reason of an error for a message: for an `OSError`, only the system's text
    (`strerror`), which does not repeat the file path; for another error, `text(exc)`."""
    if isinstance(exc, OSError):
        return exc.strerror or type(exc).__name__
    return text(exc, project=project, commands=True)


# Reason in plain English for each known `errno`; the others fall back to the system's text.
OS_REASONS = {
    errno.EACCES: "permission denied",
    errno.EPERM: "permission denied",
    errno.EROFS: "the disk is read-only",
    errno.ENOSPC: "the disk is full",
}
_OS_REASONS_MORE = {
    errno.EEXIST: "the file already exists",
    errno.ENAMETOOLONG: "the name is too long",
}
# What to do, by `errno`; for the rest, it only asks to check and try again.
_OS_ADVICE = {
    errno.EACCES: "Check the permissions",
    errno.EPERM: "Check the permissions",
    errno.ENOSPC: "Free some disk space",
    errno.EROFS: "Use a disk that can be written to",
    errno.ENAMETOOLONG: "Use a shorter name",
    errno.EEXIST: "Choose a name that does not exist yet",
}


def os_message(exc, *, project=None) -> str:
    """The message for a system `OSError` (permission, long name, disk): where, and the reason in plain English,
    without the `[Errno N]` or the machine path. The file goes out as the person typed the `--project` or by the label
    of its folder."""
    detail = OS_REASONS.get(exc.errno) or _OS_REASONS_MORE.get(exc.errno) or exc.strerror or type(exc).__name__
    advice = _OS_ADVICE.get(exc.errno, "Check the path and the permissions")
    if exc.filename and isinstance(exc.filename, (str, os.PathLike)):
        where = as_typed(exc.filename) or shown(exc.filename, project=project)
        return f"Could not access {where} ({detail}). {advice} and try again."
    return f"I/O error ({detail}). {advice} and try again."


def _real_parts(path):
    try:
        return Path(path).resolve().parts
    except (OSError, RuntimeError, ValueError):
        return Path(path).parts
