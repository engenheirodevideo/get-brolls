"""Scan of the existence checks of `scripts/getbrolls` (`test_py314_strict_paths`).

Every check goes through `_paths.strict_*` (a folder without permission becomes IO_ERROR on any
Python) or carries the marker `# lenient: <reason>`: at the end of the line itself, or in a comment
alone on the line just above it. A marker holds only for the line it refers to and for ONE
check; a line with more than one uses `# lenient(N): <reason>`, with the exact number. The
marker travels with the code (an allowlist by file:line breaks at every change) and keeps the
reason in plain sight of the reviewer. Only real comments count (`tokenize` tells apart a `#`
inside a string), and the reason must say something: no placeholder and no padding.

What counts as a check:

- a `Path` method (`exists`, `is_dir`, `is_file`, `is_symlink`, `is_mount`, `is_junction`,
  `is_fifo`, `is_socket`, `is_block_device`, `is_char_device`), called or passed as a value;
- an `os.path` function by any name (`os.path`, `import os.path as x`, `from os import
  path`, `from os.path import isdir`, `posixpath`/`ntpath`/`genericpath`) and the private ones of
  `nt`/`posix` (`_path_isdir`, `_path_exists`…);
- `getattr(x, "exists")` and any `getattr` with a name that is not fixed text (it may be a
  check; it passes only with a marker), and `operator.methodcaller("exists")`;
- `__import__(...)` and `importlib.import_module` of `os`/`os.path` (they get around the names above);
- a `try` that calls `stat`/`lstat` and whose `except` of `OSError` (or wider) only returns
  a quiet answer (`return False`, `x = None`, `continue`): the hand-written check. The
  line that counts is the `except` line.
"""

import ast
import io
import re
import tokenize

PATH_PROBES = frozenset(
    {
        "exists",
        "is_dir",
        "is_file",
        "is_symlink",
        "is_mount",
        "is_junction",
        "is_fifo",
        "is_socket",
        "is_block_device",
        "is_char_device",
    }
)
OS_PATH_PROBES = frozenset({"exists", "isdir", "isfile", "islink", "lexists", "ismount", "isjunction"})
OS_PATH_MODULES = frozenset({"os.path", "posixpath", "ntpath", "genericpath"})
OS_MODULES = OS_PATH_MODULES | {"os", "nt", "posix"}
PRIVATE_PROBE = re.compile(r"^_path_(is\w+|exists|lexists)$")
STAT_CALLS = frozenset({"stat", "lstat"})
BROAD_ERRORS = frozenset(
    {
        "OSError",
        "IOError",
        "EnvironmentError",
        "PermissionError",
        "Exception",
        "BaseException",
    }
)
MARKER = re.compile(r"#\s*lenient(?:\((?P<count>\d+)\))?:(?P<reason>.*)$")
MIN_REASON = 20
LONG_REASON = 40
MIN_WORDS = 4
VOCABULARY = re.compile(
    r"\b(cache|cleanup|sweep|probe|raise|fallback|optional|diagnostic|absent|leftover|discovery)",
    re.IGNORECASE,
)
PLACEHOLDER = re.compile(
    r"(todo|tbd|fixme|xxx+|n/?a|ok|okay|ignore|reason|motivo|because|lenient|probe|best effort|fine|safe)\W*",
    re.IGNORECASE,
)


def _os_path_names(tree):
    """Names that stand for `os` (`os_names`), `os.path` (`modules`) and a function of `os.path`."""
    os_names, modules, functions = set(), set(), set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                if alias.name == "os" or (alias.name == "os.path" and not alias.asname):
                    os_names.add(alias.asname or "os")
                elif alias.name in OS_PATH_MODULES:
                    modules.add(alias.asname or alias.name)
        elif isinstance(node, ast.ImportFrom) and not node.level:
            for alias in node.names:
                if node.module == "os" and alias.name == "path":
                    modules.add(alias.asname or "path")
                elif node.module in OS_PATH_MODULES and alias.name in OS_PATH_PROBES:
                    functions.add(alias.asname or alias.name)
    return os_names, modules, functions


def _is_os_path(node, os_names, modules):
    if isinstance(node, ast.Name):
        return node.id in modules
    return (
        isinstance(node, ast.Attribute)
        and node.attr == "path"
        and isinstance(node.value, ast.Name)
        and node.value.id in os_names
    )


def _call_name(node):
    """Name of the called function (`x.y(...)` → `y`, `y(...)` → `y`), or `None`."""
    if not isinstance(node, ast.Call):
        return None
    if isinstance(node.func, ast.Attribute):
        return node.func.attr
    return node.func.id if isinstance(node.func, ast.Name) else None


def _text_arg(node, index):
    """The argument `index` as fixed text; `None` if it is something else; `False` if it does not exist."""
    if len(node.args) <= index:
        return False
    arg = node.args[index]
    return arg.value if isinstance(arg, ast.Constant) and isinstance(arg.value, str) else None


def _call_probe(node):
    """A check made through an indirect call: `getattr`, `methodcaller`, `__import__`."""
    name = _call_name(node)
    if name == "getattr":
        attr = _text_arg(node, 1)
        return attr is None or (attr is not False and attr in PATH_PROBES | OS_PATH_PROBES)
    if name == "methodcaller":
        method = _text_arg(node, 0)
        return method is None or (method is not False and method in PATH_PROBES | OS_PATH_PROBES)
    if name == "__import__":
        return True
    if name == "import_module":
        module = _text_arg(node, 0)
        return module is None or module in OS_MODULES
    return False


def _probe_line(node, os_names, modules, functions):
    """Line of the check that `node` is, or `None`."""
    if isinstance(node, ast.Attribute) and isinstance(node.ctx, ast.Load):
        os_path = node.attr in OS_PATH_PROBES and _is_os_path(node.value, os_names, modules)
        hit = node.attr in PATH_PROBES or os_path or PRIVATE_PROBE.match(node.attr)
        return node.end_lineno or node.lineno if hit else None
    if isinstance(node, ast.Name) and isinstance(node.ctx, ast.Load):
        return node.lineno if node.id in functions or PRIVATE_PROBE.match(node.id) else None
    return node.lineno if _call_probe(node) else None


def _catches_broadly(handler):
    if handler.type is None:
        return True
    names = handler.type.elts if isinstance(handler.type, ast.Tuple) else [handler.type]
    return any(isinstance(name, ast.Name) and name.id in BROAD_ERRORS for name in names)


def _quiet(statement):
    """`return False`/`None`/`True`, `x = <constant>`, `pass` or `continue`: the failure becomes an answer."""
    if isinstance(statement, (ast.Pass, ast.Continue)):
        return True
    if isinstance(statement, ast.Return):
        return statement.value is None or isinstance(statement.value, ast.Constant)
    return isinstance(statement, ast.Assign) and isinstance(statement.value, ast.Constant)


def _manual_check_lines(node):
    """`except` lines of a `try` that runs `stat`/`lstat` and swaps the `OSError` for a quiet
    answer (`return False`, `x = None`, `continue`…). One that only catches `FileNotFoundError`/
    `NotADirectoryError` (a real absence), or that raises again or reports the error, does not count."""
    if not isinstance(node, ast.Try):
        return []
    if not any(_call_name(inner) in STAT_CALLS for stmt in node.body for inner in ast.walk(stmt)):
        return []
    return [handler.lineno for handler in node.handlers if _catches_broadly(handler) and all(map(_quiet, handler.body))]


def probe_counts(tree):
    """{line: how many checks} of the module."""
    os_names, modules, functions = _os_path_names(tree)
    counts = {}
    for node in ast.walk(tree):
        lines = _manual_check_lines(node)
        line = _probe_line(node, os_names, modules, functions)
        for row in [*lines, *([line] if line is not None else [])]:
            counts[row] = counts.get(row, 0) + 1
    return counts


def markers(source):
    """{covered line: (how many, reason)} of each `# lenient:`: the line of the comment itself
    when it closes a line of code, or the line just below a comment alone."""
    covered = {}
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type != tokenize.COMMENT:
            continue
        found = MARKER.match(token.string)
        if not found:
            continue
        row = token.start[0]
        alone = not token.line[: token.start[1]].strip()
        covered[row + 1 if alone else row] = (int(found.group("count") or 1), found.group("reason").strip())
    return covered


def weak(reason):
    """The reason says nothing: short, a placeholder, padding or without a word of the domain."""
    words = {word.lower() for word in re.findall(r"[^\W\d_]{3,}", reason)}
    if len(reason) < MIN_REASON or PLACEHOLDER.fullmatch(reason) or len(words) < MIN_WORDS:
        return True
    return not VOCABULARY.search(reason) and len(reason) < LONG_REASON


def bare_probes(source):
    """(line, code, problem) of each check without a valid marker, and of each marker
    that covers no check."""
    lines = source.splitlines()
    counts = probe_counts(ast.parse(source))
    covered = markers(source)
    found = []
    for row in sorted(counts):
        code = lines[row - 1].strip()
        if row not in covered:
            found.append((row, code, "without marker"))
            continue
        count, reason = covered[row]
        if count != counts[row]:
            found.append((row, code, f"marker covers {count} of {counts[row]}"))
        elif weak(reason):
            found.append((row, code, "vague reason"))
    found.extend(
        (row, lines[row - 1].strip() if row <= len(lines) else "", "marker without a check")
        for row in sorted(set(covered) - set(counts))
    )
    return found
