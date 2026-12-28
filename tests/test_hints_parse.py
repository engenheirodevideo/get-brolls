"""Every getbrolls hint names a subcommand, flag and choice that exist (docs/CODE_STYLE.md, "New command").

Sources, read from the code and the documents without running any command (each one with a label):
- `template`: the steps of `guidance.TEMPLATES` (the `do.command` of `status`, `brief` and `deliver`);
- `cli_hint`: each call to `cli_hint(...)`;
- `rename`: the new name in each `Rename(...)`, `renamed.usage(...)` and `renamed.unavailable(...)` (not the old
  one: that is what went away);
- `span`: every span in backticks of a text of the product (a docstring does not count) that starts with a
  subcommand, with a command that does not exist (`draft --action new`: a word followed by `--flag`, outside
  `NOT_GETBROLLS`) or with a flag (it belongs to the command of the previous span of the same text);
- `concat`: the same, in a text built with `+` (the literal pieces are joined; the rest becomes `VALUE`);
- `prefix`: the text that starts with the CLI prefix (`cli_prefix_text()`, `_cli_prefix()`, `_command(...)`);
- `bare`: a command in prose, without backticks (`run plugins --action new`): only the subcommand, the flag and the
  choice are checked;
- `doc`: the same spans in `SKILL.md`, `commands/` and `references/` (the skill and what the agent reads).

A place for the person to fill in is a word in UPPERCASE (`NAME`, `PROJECT`, `RECIPE`) or `"…"` between quotes;
`<name>` and loose ellipses (`...`, `…`) are forbidden, also outside the backticks when they come after a flag. An
f-string field or an argument that is not literal text stands for any value (`VALUE`); in a flag with `choices`,
`VALUE` alone stands for any choice and `showVALUE` for any choice that starts with `show`, but `NAME` does not (the
flag has a list), and `__KIND__` is a mark that the generator replaces. A `*scope` passed to `cli_hint` stands for
any flags and is left out. The hint may abbreviate (leave out a required option); it may not name a subcommand, flag
or choice that does not exist, nor leave a positional that the subcommand would refuse (`roteiro new`,
`--by YOUR NAME`). A docstring is not read: it is not help text.
"""

import argparse
import ast
import glob
import re
import shlex
import unittest
from fnmatch import fnmatchcase
from functools import cache

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT

from getbrolls import _paths, brief, cli, cli_parser, guidance

SOURCES = ROOT / "scripts" / "getbrolls"
DOCS = ("SKILL.md", "skills/get-brolls/SKILL.md", "commands/*.md", "references/**/*.md")
PREFIXES = (("getbrolls",), ("python3", "scripts/gb.py"))
PREFIX_CALLS = ("cli_prefix_text", "_cli_prefix", "_command")
PREFIX_TEXT = "getbrolls"
HOLE = "VALUE"
ANGLE_RE = re.compile(r"<[^<>]*>")
QUOTED_RE = re.compile(r'"[^"]*"')
SPAN_RE = re.compile(r"(?<!`)`([^`\n]+)`(?!`)")  # a single backtick: ``` opens a code block, not a span
WORD_RE = re.compile(r"[a-z][a-z-]*")
MARKER_RE = re.compile(r"__[A-Z0-9_]+__")  # a mark that the generator (`scaffold`) replaces, not text for the person
EXTERNAL = "<external>"  # the previous span was from another program: its flags are not from getbrolls
PLACEHOLDER_RE = re.compile(r"--[a-z][a-z0-9-]*\s+(?:<[^<>\s]+>|\.\.\.|…)")
# Commands that are not from getbrolls and may appear in backticks followed by `--flag`.
NOT_GETBROLLS = frozenset(
    {
        "git",
        "cp",
        "ffmpeg",
        "ffprobe",
        "npx",
        "npm",
        "node",
        "pip",
        "pip3",
        "uv",
        "x",
        "yt-dlp",
        "python",
        "python3",
        "hyperframes",
    }
)
# Spans that the 2.5 golden files pin byte by byte: they only change when the golden files are recorded again
# (`GB_UPDATE_GOLDEN=1`).
# (file, hint, piece of the text around it) → golden case; the piece tells two equal hints in the same file apart.
GOLDEN_PINNED: dict[tuple[str, str, str], str] = {
    (
        "scripts/getbrolls/guidance.py",
        "inspect --start",
        "here is only a starting point",
    ): "fluxo/brief",
    (
        "scripts/getbrolls/guidance.py",
        "inspect --end",
        "here is only a starting point",
    ): "fluxo/brief",
    (
        "scripts/getbrolls/guidance.py",
        "import-review --by YOUR NAME",
        "and I will run",
    ): "fluxo/status_previewed",
}


@cache
def subparsers():
    cli.build_parser()
    return dict(cli_parser._SUBPARSERS)  # pylint: disable=protected-access


@cache
def global_flags():
    """The flags that are valid before any subcommand (`--env-file`, `--profile`, `--json`…)."""
    return frozenset(cli.build_parser()._option_string_actions)  # pylint: disable=protected-access


def _call_name(call):
    func = call.func
    return func.id if isinstance(func, ast.Name) else func.attr if isinstance(func, ast.Attribute) else None


def _is_prefix_call(node):
    return isinstance(node, ast.Call) and _call_name(node) in PREFIX_CALLS


def _is_join(call):
    func = call.func
    return (
        isinstance(func, ast.Attribute)
        and func.attr == "join"
        and isinstance(func.value, ast.Constant)
        and isinstance(func.value.value, str)
        and len(call.args) == 1
        and isinstance(call.args[0], (ast.Tuple, ast.List))
    )


def _fstring_text(node):
    return "".join(
        part.value
        if isinstance(part, ast.Constant) and isinstance(part.value, str)
        else PREFIX_TEXT
        if isinstance(part, ast.FormattedValue) and _is_prefix_call(part.value)
        else HOLE
        for part in node.values
    )


def _call_text(node):
    name = _call_name(node)
    if name in PREFIX_CALLS[:2]:
        return PREFIX_TEXT
    if name == "_command":
        return " ".join([PREFIX_TEXT, *(text_of(arg) or HOLE for arg in node.args)])
    if _is_join(node):
        parts = [text_of(item) or HOLE for item in node.args[0].elts if not isinstance(item, ast.Starred)]
        return node.func.value.value.join(parts) if any(text_of(i) for i in node.args[0].elts) else None
    return None


def text_of(node):
    """Text of a constant, f-string, sum of texts or built command; `None` when it is not literal text.

    An f-string field and a part that is not literal become `VALUE`; the CLI prefix becomes `getbrolls`.
    """
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return _fstring_text(node)
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        left, right = text_of(node.left), text_of(node.right)
        return None if left is None and right is None else (left or HOLE) + (right or HOLE)
    return _call_text(node) if isinstance(node, ast.Call) else None


def _docstring_ids(tree):
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                found.add(id(first.value))
    return found


def _is_renamed_call(call):
    func = call.func
    if isinstance(func, ast.Name):
        return func.id == "Rename"
    if isinstance(func, ast.Attribute):
        on_renamed = isinstance(func.value, ast.Name) and func.value.id == "renamed"
        return func.attr == "Rename" or (on_renamed and func.attr in ("usage", "unavailable"))
    return False


def _is_cli_hint(call):
    return _call_name(call) == "cli_hint"


def _holds_hint_call(node):
    """The sum that carries a hint call (`"…" + cli_hint(…)`) is not read as a whole: the call stands on its own."""
    return any(isinstance(item, ast.Call) and (_is_cli_hint(item) or _is_renamed_call(item)) for item in ast.walk(node))


def _words(text):
    try:
        return shlex.split(text)
    except ValueError:
        return text.split()


def _strip_prefix(tokens):
    for prefix in PREFIXES:
        if tuple(tokens[: len(prefix)]) == prefix:
            return tokens[len(prefix) :]
    if len(tokens) > 1 and tokens[0] == "python3" and tokens[1].endswith("scripts/gb.py"):
        return tokens[2:]  # `python3 "${CLAUDE_PLUGIN_ROOT}/scripts/gb.py"` in the skill documents
    return tokens


def _span_command(span, previous):
    """The command that the span in backticks says, or `None` when it is not about getbrolls."""
    tokens = _strip_prefix(_words(span))
    if not tokens:
        return None
    first = tokens[0]
    if first in subparsers():
        return span
    if first.startswith("--"):
        if previous == EXTERNAL:  # a flag of a command that is not from getbrolls
            return None
        return span if first.partition("=")[0] in global_flags() or not previous else f"{previous} {span}"
    if WORD_RE.fullmatch(first) and first not in NOT_GETBROLLS and len(tokens) > 1 and tokens[1].startswith("--"):
        return span
    return None


def span_commands(text):
    """The commands in backticks of `text`: with a subcommand, with a command that does not exist or only with flags."""
    found = []
    previous = None
    for span in SPAN_RE.findall(text):
        tokens = _strip_prefix(_words(span))
        if tokens and tokens[0] in NOT_GETBROLLS:
            previous = EXTERNAL
        command = _span_command(span, previous)
        if command is None:
            continue
        found.append(command)
        tokens = _strip_prefix(_words(command))
        # The name alone (`status`, `preview`) does not replace the command that already had flags: it is a mention,
        # not a command.
        if tokens and tokens[0] in subparsers() and (len(tokens) > 1 or previous in (None, EXTERNAL)):
            previous = tokens[0]
    return found


def _bare_flag(parser, tokens):
    """Flags (and the value of each one) in sequence from the start of `tokens`; stops at the first loose word."""
    options = parser._option_string_actions  # pylint: disable=protected-access
    taken = []
    index = 0
    while index < len(tokens):
        token = re.sub(rf"(?<=[.,;:)]){HOLE}$", "", tokens[index]).rstrip(".,;:)")
        if not token.startswith("--"):
            break
        taken.append(token)
        index += 1
        action = options.get(token.partition("=")[0])
        if action is None:
            break
        if action.nargs != 0 and "=" not in token and index < len(tokens) and not tokens[index].startswith("--"):
            taken.append(re.sub(rf"(?<=[.,;:)]){HOLE}$", "", tokens[index]).strip(".,;:)\"'"))
            index += 1
    return taken


def bare_commands(text):
    """Commands in prose (`run plugins --action new`): a known subcommand followed by flags, without backticks."""
    text = SPAN_RE.sub(" ", text)
    names = "|".join(sorted(map(re.escape, subparsers()), key=len, reverse=True))
    found = []
    for match in re.finditer(rf"(?<![\w./`-])({names})(?=\s+--[a-z])", text):
        taken = _bare_flag(subparsers()[match.group(1)], text[match.end() :].split())
        found.append(" ".join([match.group(1), *taken]))
    # A word that is not a subcommand but asks for `--action`: `clients --action remove` (the right name is `client`).
    unknown = (m for m in re.finditer(r"(?<![\w./`-])([a-z][a-z-]*)\s+--action\s+[a-z]", text))
    found.extend(m.group(0) for m in unknown if m.group(1) not in subparsers() and m.group(1) not in NOT_GETBROLLS)
    return found


def placeholders(text):
    """A `<…>` placeholder or an ellipsis right after a flag, inside or outside backticks."""
    return [match.group(0) for match in PLACEHOLDER_RE.finditer(text)]


def _is_text_node(node):
    """A node that is one whole literal text and does not carry a hint call."""
    return isinstance(node, (ast.Constant, ast.JoinedStr, ast.BinOp, ast.Call)) and (
        text_of(node) is not None and not _holds_hint_call(node)
    )


def _renamed_text(call):
    """The new name in a `Rename(...)`/`renamed.usage(...)`; `None` when it is not literal text."""
    new = call.args[1] if len(call.args) > 1 else next((kw.value for kw in call.keywords if kw.arg == "new"), None)
    return new, (text_of(new) if new is not None else None)


def hints_in_source(source, where):
    """(file, hint, text around it, label) of each hint in the code `source`; a docstring does not count."""
    tree = ast.parse(source)
    docstrings = _docstring_ids(tree)
    skip = set()
    found = []

    def text_hints(node, text):
        if any(_is_prefix_call(item) for item in ast.walk(node)):
            if _strip_prefix(text.split())[:1] not in ([], [HOLE]):
                found.append((where, text, text, "prefix"))
            return
        label = "concat" if isinstance(node, ast.BinOp) else "span"
        found.extend((where, command, text, label) for command in span_commands(text))
        found.extend((where, command, text, "bare") for command in bare_commands(text))

    def visit(node):
        if id(node) in skip or id(node) in docstrings:
            return
        if isinstance(node, ast.Call) and node.args and _is_cli_hint(node):
            # `*scope` stands for any flags (zero or more): it stays out of the hint and does not become a positional.
            text = " ".join(text_of(arg) or HOLE for arg in node.args if not isinstance(arg, ast.Starred))
            found.append((where, text, text, "cli_hint"))
            return
        if isinstance(node, ast.Call) and node.args and _is_renamed_call(node):
            new, text = _renamed_text(node)
            found.extend([(where, text, text, "rename")] if text else [])
            skip.update({id(node.args[0]), id(new)})
        elif _is_text_node(node):
            text_hints(node, text_of(node))
            return
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(tree)
    return found


def literals_in_source(source):
    """Each literal text of the code (without docstrings), with the pieces of a sum already joined."""
    tree = ast.parse(source)
    docstrings = _docstring_ids(tree)
    found = []

    def visit(node):
        if id(node) in docstrings:
            return
        if isinstance(node, (ast.Constant, ast.JoinedStr, ast.BinOp)):
            text = text_of(node)
            if text is not None:
                found.append(text)
                return
        for child in ast.iter_child_nodes(node):
            visit(child)

    visit(tree)
    return found


def _doc_files():
    return sorted({path for pattern in DOCS for path in ROOT.glob(pattern)})


def doc_hints(text, where):
    """Commands of a document: spans in backticks and code block lines that start with a subcommand."""
    found = []
    fenced = False
    pending = ""
    for line in text.splitlines():
        if line.lstrip().startswith("```"):
            fenced = not fenced
            continue
        if fenced:
            joined = pending + line.strip().removeprefix("$ ")
            pending = joined.removesuffix("\\").rstrip() + " " if joined.endswith("\\") else ""
            if pending:
                continue
            command = joined
            if _strip_prefix(_words(command))[:1] and _strip_prefix(_words(command))[0] in subparsers():
                found.append((where, command, command, "doc"))
        else:
            found.extend((where, command, line, "doc") for command in span_commands(line))
    return found


def labeled_hints():
    """(file, hint, text around it, label) of each hint of the product."""
    found = []
    for template in guidance.TEMPLATES.values():
        text = template.format(project="PROJECT", candidate="ID", **guidance.PLACES)
        found.append(("scripts/getbrolls/guidance.py", text, text, "template"))
    for path in sorted(SOURCES.rglob("*.py")):
        found.extend(hints_in_source(path.read_text(encoding="utf-8"), path.relative_to(ROOT).as_posix()))
    for path in _doc_files():
        found.extend(doc_hints(path.read_text(encoding="utf-8"), path.relative_to(ROOT).as_posix()))
    return found


def hints():
    """(file, hint, text around it) of each hint of the product."""
    return [found[:3] for found in labeled_hints()]


def _pinned(where, text, context):
    return any(where == pin[0] and text == pin[1] and pin[2] in context for pin in GOLDEN_PINNED)


def _text_problems(command):
    problems = []
    if ANGLE_RE.search(command):
        problems.append("placeholder with <…>: use UPPERCASE")
    bare = QUOTED_RE.sub("", command)
    if "..." in bare or "…" in bare:
        problems.append('loose ellipsis: use UPPERCASE or "…" between quotes')
    return problems


def _bad_choice(action, value):
    """A choice that the flag does not have; `VALUE` alone stands for any of them, `xVALUE` for any that matches."""
    if action.choices is None or value == HOLE or MARKER_RE.fullmatch(value):
        return False
    pattern = "*".join(glob.escape(part) for part in value.split(HOLE))
    return not any(fnmatchcase(str(choice), pattern) for choice in action.choices)


def _positional_limit(parser):
    """How many positionals the subcommand accepts; `None` = any number.

    A hidden positional (`help=SUPPRESS`: the old form that only exists to be refused with the new path) does not count.
    """
    limit = 0
    for action in parser._actions:  # pylint: disable=protected-access
        if action.option_strings or action.help == argparse.SUPPRESS:
            continue
        if action.nargs in ("*", "+"):
            return None
        limit += 1
    return limit


def _flag_problems(name, parser, tokens):
    """Flags that the subcommand `name` does not have, choices they do not accept and a positional it would refuse."""
    options = parser._option_string_actions  # pylint: disable=protected-access
    problems = []
    loose = []
    index = 0
    while index < len(tokens):
        token = tokens[index]
        index += 1
        if not token.startswith("--"):
            loose.append(token)
            continue
        flag, equals, value = token.partition("=")
        action = options.get(flag)
        takes_next = not equals and index < len(tokens) and not tokens[index].startswith("--")
        if action is None:
            problems.append(f"{name}: the flag {flag} does not exist")
            index += takes_next  # the value of the unknown flag is not a positional
            continue
        if action.nargs == 0 or not (equals or takes_next):
            continue
        if not equals:
            value = tokens[index]
            index += 1
        if _bad_choice(action, value):
            problems.append(f"{name} {flag}: {value!r} is not a choice")
    limit = _positional_limit(parser)
    if limit is not None and len(loose) > limit:
        problems.append(f"{name}: extra positional ({' '.join(loose[limit:])}): the subcommand does not accept it")
    return problems


def problems_of(command):
    """What is wrong in the hint `command`; an empty list when it names only what exists."""
    problems = _text_problems(command)
    try:
        tokens = _strip_prefix(shlex.split(command))
    except ValueError:
        return [*problems, "unmatched quote"]
    if not tokens:
        return problems
    if tokens[0].startswith("--"):  # a span that is only a flag, with no command before it: some parser must have it
        known = global_flags().union(*(parser._option_string_actions for parser in subparsers().values()))  # pylint: disable=protected-access
        return problems + [
            f"the flag {flag} does not exist"
            for flag in tokens
            if flag.startswith("--") and flag.partition("=")[0] not in known
        ]
    parser = subparsers().get(tokens[0])
    if parser is None:
        return [*problems, f"the subcommand {tokens[0]} does not exist"]
    return problems + _flag_problems(tokens[0], parser, tokens[1:])


class HintsParseTests(unittest.TestCase):
    project = "project"

    def test_every_hint_names_real_commands_flags_and_choices(self):
        bad = [
            f"{where}: {text!r}: {problem}"
            for where, text, context in hints()
            if not _pinned(where, text, context)
            for problem in problems_of(text)
        ]
        self.assertEqual([], bad)

    def test_the_sources_are_found(self):
        texts = [text for _, text, _ in hints()]
        self.assertTrue(any(text.startswith("approve --project PROJECT --candidate ID") for text in texts))
        self.assertIn("init --recipe RECIPE", texts)  # the new name in a Rename
        self.assertTrue(any(text.startswith("migrate --action plan") for text in texts))  # a cli_hint
        self.assertTrue(any(text.startswith("roteiro --action sync --project PROJECT") for text in texts))  # backticks

    def test_the_checker_catches_what_it_must(self):
        cases = {
            "status --project PROJECT": (),
            'approve --project P --candidate ID --by NAME --channel chat --statement "…"': (),
            "profile --action VALUE": (),
            "plugins --action new --kind __KIND__": (),
            "getbrolls doctor": (),
            "python3 scripts/gb.py status --project PROJECT": (),
            "nothing --x": ("subcommand",),
            "status --folder X": ("does not exist",),
            "init --recipe <recipe>": ("<…>",),
            "roteiro --action sync --project ...": ("ellipsis",),
            "roteiro --action sync --project …": ("ellipsis",),
            "profile --action display": ("choice",),
            'approve --statement "no end': ("quote",),
            "roteiro new --project P": ("positional",),
            "import-review --by YOUR NAME": ("positional",),
            "profile show": ("positional",),  # the hidden positional only exists to be refused
            "queue --action add URL1 URL2": (),  # `urls` accepts as many as there are
            "status --folder X --project P": ("does not exist",),  # the value of the wrong flag is no positional
        }
        for command, expected in cases.items():
            with self.subTest(command=command):
                found = problems_of(command)
                self.assertEqual(len(expected), len(found), found)
                for piece, problem in zip(expected, found, strict=True):
                    self.assertIn(piece, problem)

    def test_a_span_with_an_unknown_command_is_a_hint(self):
        self.assertEqual(["draft --action new"], span_commands("run `draft --action new` now"))
        self.assertEqual(["getbrolls draft --action new"], span_commands("run `getbrolls draft --action new`"))
        self.assertEqual([], span_commands("run `git commit --amend`, `cp --help` and `uv pip --version`"))
        self.assertNotEqual([], problems_of("draft --action new"))
        self.assertEqual([], span_commands("the `foo` and `Draft --x`"))

    def test_a_span_that_starts_with_a_flag_belongs_to_the_previous_command(self):
        self.assertEqual(["preview --start", "preview --end"], span_commands("`preview --start` and `--end`"))
        self.assertEqual(["preview --start", "preview --finish"], span_commands("`preview --start` and `--finish`"))
        self.assertNotEqual([], problems_of("preview --finish"))
        self.assertEqual(["--start/--end"], span_commands("without `--start/--end`"))
        self.assertNotEqual([], problems_of("--start/--end"))
        self.assertEqual([], problems_of("--force"))

    def test_a_span_split_across_a_concatenation_is_joined(self):
        source = 'x = "Run `remember --candidate " + ident + " --decision approved|rejected --project PROJECT` first."'
        found = hints_in_source(source, "x.py")
        self.assertEqual(
            [("concat", "remember --candidate VALUE --decision approved|rejected --project PROJECT")],
            [(label, text) for _, text, _, label in found],
        )
        self.assertNotEqual([], problems_of(found[0][1]))

    def test_the_cli_prefix_producers_are_hints(self):
        cases = {
            'fix = _paths.cli_prefix_text() + " setup"': "getbrolls setup",
            'fix = _command("profile", "--action", "show", "--path", str(path))': (
                "getbrolls profile --action show --path VALUE"
            ),
            'fix = " ".join((_paths.cli_prefix_text(), "profile", "--action", "trust", *rest))': (
                "getbrolls profile --action trust"
            ),
        }
        for source, expected in cases.items():
            with self.subTest(source=source):
                found = hints_in_source(source, "x.py")
                self.assertEqual([("prefix", expected)], [(label, text) for _, text, _, label in found])
        found = hints_in_source('fix = _paths.cli_prefix_text() + " setap"', "x.py")
        self.assertNotEqual([], problems_of(found[0][1]))
        self.assertEqual([], hints_in_source("x = _paths.cli_prefix_text() + ' ' + template.format(a=1)", "x.py"))

    def test_a_command_in_prose_without_backticks_is_checked_for_names_only(self):
        self.assertEqual(
            ["plugins --action nope", "status --project X"],
            bare_commands("run plugins --action nope and then status --project X now"),
        )
        self.assertEqual([], bare_commands("the status shows everything, see `review --x` here"))
        self.assertEqual(["roteiro --action review"], bare_commands("roteiro --action review needs --expect"))
        source = 'x = "First, run plugins --action nope."'
        self.assertEqual(
            [("bare", "plugins --action nope")],
            [(label, text) for _, text, _, label in hints_in_source(source, "x.py")],
        )

    def test_a_choices_flag_takes_a_hole_only_as_a_pattern(self):
        self.assertEqual([], problems_of("profile --action VALUE"))
        self.assertEqual([], problems_of("profile --action showVALUE"))
        self.assertEqual([], problems_of("plugins --action new --kind __KIND__"))
        for command in ("profile --action xyzVALUE", "profile --action NAME", "profile --action PROJECT"):
            with self.subTest(command=command):
                self.assertEqual(1, len(problems_of(command)), problems_of(command))

    def test_an_angle_placeholder_next_to_a_flag_is_found_anywhere(self):
        self.assertEqual(["--expect <sha256>"], placeholders("roteiro needs --expect <sha256>: the review"))
        self.assertEqual(["--project ..."], placeholders("run status --project ... now"))
        self.assertEqual([], placeholders("run `status --project PROJECT` and --expect REVIEW_SHA256"))

    def test_every_source_kind_is_exercised(self):
        kinds = {label for _, _, _, label in labeled_hints()}
        self.assertEqual({"template", "cli_hint", "rename", "span", "concat", "prefix", "bare", "doc"}, kinds)

    def test_a_golden_pin_still_has_its_problem(self):
        for pin in GOLDEN_PINNED:
            with self.subTest(pin=pin):
                self.assertNotEqual([], problems_of(pin[1]), "the golden files were recorded again: remove the pin")

    def test_the_agent_docs_are_scanned(self):
        docs = {where for where, _, _, label in labeled_hints() if label == "doc"}
        self.assertIn("SKILL.md", docs)
        self.assertIn("commands/get-brolls-review.md", docs)
        self.assertTrue(any(where.startswith("references/") for where in docs))
        self.assertIn("skills/get-brolls/SKILL.md", docs)

    def test_the_beat_commands_parse(self):
        for source, extra in (("youtube", {}), ("local", {}), ("instagram", {})):
            beat = {
                "id": "opening",
                "intent": "literal",
                "target": "bridge at dawn",
                "narration": "the city wakes up",
                "allowed_sources": [source],
                "resolved": {},
                **extra,
            }
            with self.subTest(source=source):
                commands = brief.beat_commands(self.project, beat)
                real = {name: text for name, text in commands.items() if name != "note"}
                self.assertIn("inspect", real)
                prefix = _paths.cli_prefix_text() + " "
                for name, text in real.items():
                    self.assertTrue(text.startswith(prefix), text)
                    self.assertEqual([], problems_of(text[len(prefix) :]), name)

    def test_no_placeholder_hangs_off_a_flag_in_any_text(self):
        texts = [
            (path.relative_to(ROOT).as_posix(), text)
            for path in sorted(SOURCES.rglob("*.py"))
            for text in literals_in_source(path.read_text(encoding="utf-8"))
        ]
        texts += [
            (path.relative_to(ROOT).as_posix(), line)
            for path in _doc_files()
            for line in path.read_text(encoding="utf-8").splitlines()
        ]
        bad = [
            f"{where}: {found!r}"
            for where, text in texts
            if not any(pin[2] in text for pin in GOLDEN_PINNED)
            for found in placeholders(text)
        ]
        self.assertEqual([], bad)

    def test_every_golden_pinned_hint_still_exists(self):
        found = hints()
        for pin in GOLDEN_PINNED:
            with self.subTest(pin=pin):
                self.assertTrue(any(where == pin[0] and text == pin[1] and pin[2] in ctx for where, text, ctx in found))


if __name__ == "__main__":
    unittest.main()
