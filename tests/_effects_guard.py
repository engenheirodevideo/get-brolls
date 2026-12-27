"""Scan of the side effects of `scripts/getbrolls` (`test_effects_guard`).

Every side effect (subprocess, network, HTTP server, loaded code, a file written, replaced or
deleted, or a folder created) goes through `getbrolls.effects`: a helper (`effects.run`,
`effects.replace`, `effects.unlink`…) or, when the operation needs more than one call
(temporary file + fsync + replace), a `with effects.op(...)` block around it. Each one writes ONE
`event=op` line to getbrolls.log. Outside `effects.py`, the direct call to the primitive only passes
inside a `with effects.op(...)` block or with the marker `# effect-exempt: <reason>`, at the
end of the line itself or in a comment on its own just above it; `# effect-exempt(N): <reason>` covers
N primitives on the same line. Only `effects.op`, `effects.batch` and `effects.load_plugin`
open such a block, and the block covers files and the area of its own operation: an `fs.write` does
not cover a `subprocess.run` that is inside it (process only in a `proc.*`, network in a `net.*` or
`server.*`, code in a `plugin.*`, `code.*` or `load_plugin`). A function or a `lambda`
defined inside the block runs later, outside it: it inherits nothing. The operation name of an
`effects.op`/`batch` must be fixed text (`effects.op(name)` with a variable is refused): it tells the
area of the block and keeps the names in the log few and known. The rules for the reason are those
of `# lenient:` (`_existence_guard`): 20 characters, distinct words, no placeholder.

What counts as a primitive:

- `subprocess.*` (`run`, `Popen`, `call`, `check_call`, `check_output`…), `os.system`,
  `os.popen`, `os.exec*`, `os.spawn*`, `os.posix_spawn*`, `os.startfile`;
- `os.replace`/`rename`/`renames`/`unlink`/`remove`/`rmdir`/`removedirs`/`mkdir`/`makedirs`/
  `link`/`symlink`, and `os.open` with a write flag (or flags that cannot be read);
- `shutil.rmtree`/`move`/`copy`/`copy2`/`copyfile`/`copytree`;
- `tempfile.mkstemp`/`mkdtemp`/`TemporaryDirectory`/`NamedTemporaryFile`/`TemporaryFile`,
  `webbrowser.open*`;
- a `Path` method: `unlink`, `mkdir`, `write_text`, `write_bytes`, `rmdir`, `touch`,
  `symlink_to`, `hardlink_to`, and `rename`/`replace` with a single argument or with `target=`
  (`str.replace` takes two); `open(...)`/`io.open(...)`/`os.fdopen(...)`/`.open(...)` with a write
  mode (`w`, `a`, `x`, `+`) or a mode that is not fixed text; the flags of `os.open` are also read
  from a constant of the module or of the function, including one widened with `|=`;
- network: `urllib.request.urlopen`, `http.client.HTTPSConnection`/`HTTPConnection`,
  `socket.socket`/`create_connection` and the `.open(...)` of a `urllib` opener;
- `.serve_forever()`, `importlib.import_module`, `__import__`, `exec`, `eval` and `.exec_module(...)`;
- a signal to a process: `os.kill` (except `os.kill(pid, 0)`, which only asks whether it is alive),
  `Popen.terminate()`/`.kill()` without an argument and `.send_signal(...)`.

It catches the name through any alias (`import shutil as sh`, `from os import replace`,
`sp = subprocess`, an opener stored in a name), the primitive passed as a value
(`callback=os.unlink`) and `getattr(os, "replace")` (or a `getattr` on one of these modules with a
name that is not fixed text).
"""

# pylint: disable=invalid-name
# `invalid-name`: the `visit_<Node>` methods (`visit_Call`, `visit_With`…) are the API of `ast.NodeVisitor`.

import ast
import io
import re
import tokenize

MODULE_PRIMITIVES = {
    "subprocess": frozenset({"run", "Popen", "call", "check_call", "check_output", "getoutput", "getstatusoutput"}),
    "os": frozenset(
        {
            "replace",
            "rename",
            "renames",
            "unlink",
            "remove",
            "rmdir",
            "removedirs",
            "mkdir",
            "makedirs",
            "link",
            "symlink",
            "kill",
            "killpg",
            "system",
            "popen",
            "startfile",
            "posix_spawn",
            "posix_spawnp",
            *(f"exec{suffix}" for suffix in ("l", "le", "lp", "lpe", "v", "ve", "vp", "vpe")),
            *(f"spawn{suffix}" for suffix in ("l", "le", "lp", "lpe", "v", "ve", "vp", "vpe")),
        }
    ),
    "shutil": frozenset({"rmtree", "move", "copy", "copy2", "copyfile", "copytree"}),
    "tempfile": frozenset(
        {"mkstemp", "mkdtemp", "TemporaryDirectory", "NamedTemporaryFile", "TemporaryFile", "SpooledTemporaryFile"}
    ),
    "webbrowser": frozenset({"open", "open_new", "open_new_tab"}),
    "urllib.request": frozenset({"urlopen"}),
    "http.client": frozenset({"HTTPSConnection", "HTTPConnection"}),
    "socket": frozenset({"socket", "create_connection"}),
    "importlib": frozenset({"import_module"}),
}
# `os.open` only counts with a write flag; these flags, alone, only read.
READ_FLAGS = frozenset(
    {"O_RDONLY", "O_DIRECTORY", "O_NOFOLLOW", "O_CLOEXEC", "O_BINARY", "O_NONBLOCK", "O_NOATIME", "O_NOCTTY"}
)
# `Path` methods with no common namesake: they count when called or passed as a value.
PATH_METHODS = frozenset(
    {"unlink", "mkdir", "write_text", "write_bytes", "rmdir", "touch", "symlink_to", "hardlink_to"}
)
# `str.replace(a, b)` and `dict`/`Enum` do not take a single argument: `x.replace(y)` is the `Path` one.
PATH_ONE_ARG = frozenset({"rename", "replace"})
BUILTINS = frozenset({"__import__", "exec", "eval"})
# Only these open a block that counts as a recorded effect: `with effects.op(...)`, `batch`, `load_plugin`.
GRANTING = frozenset({"op", "batch", "load_plugin"})
# A signal to a child process (`Popen.terminate()`, `.kill()`, `.send_signal(sig)`).
PROCESS_METHODS = frozenset({"terminate", "kill", "send_signal"})
WRITE_MODE = re.compile(r"[wax+]")
MARKER = re.compile(r"#\s*effect-exempt(?:\((?P<count>\d+)\))?:(?P<reason>.*)$")
MIN_REASON = 20
LONG_REASON = 40
MIN_WORDS = 4
VOCABULARY = re.compile(
    r"\b(recurs|log|lock|rotat|diagnostic|audit|emitter|child|wrapper|test|fixture|stdlib|read)",
    re.IGNORECASE,
)
PLACEHOLDER = re.compile(
    r"(todo|tbd|fixme|xxx+|n/?a|ok|okay|ignore|reason|motivo|because|exempt|effect|best effort|fine|safe)\W*",
    re.IGNORECASE,
)


def _bind_import(node, modules):
    """`import x`, `import x.y` (binds `x`; the full attribute is read in `_dotted`) and `import x as y`."""
    for alias in node.names:
        head = alias.name.split(".")[0]
        modules[alias.asname or head] = alias.name if alias.asname else head


def _bind_from(node, modules, names, effects, granting):
    """`from x import y [as z]`: a module of primitives, a loose primitive, `effects` or one of its functions."""
    module = node.module or ""
    for alias in node.names:
        bound = alias.asname or alias.name
        if alias.name == "effects" and node.level:
            effects.add(bound)
        elif module.endswith("effects"):
            granting[bound] = alias.name
        elif module in MODULE_PRIMITIVES and alias.name in MODULE_PRIMITIVES[module]:
            names[bound] = (module, alias.name)
        elif f"{module}.{alias.name}" in MODULE_PRIMITIVES:
            modules[bound] = f"{module}.{alias.name}"


def _aliases(tree):
    """({alias: module}, {imported name: (module, primitive)}, aliases of `effects`, {name: function
    of `effects`}); `sp = subprocess` also binds an alias."""
    modules, names, effects, granting = {}, {}, set(), {}
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            _bind_import(node, modules)
        elif isinstance(node, ast.ImportFrom):
            _bind_from(node, modules, names, effects, granting)
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            module = _dotted(node.value, modules)
            if module is not None:
                modules[node.targets[0].id] = module
    return modules, names, effects, granting


def _dotted(node, modules):
    """The module (`os`, `urllib.request`…) that `node` names, or `None`."""
    if isinstance(node, ast.Name):
        return modules.get(node.id)
    if isinstance(node, ast.Attribute):
        base = _dotted(node.value, modules)
        return f"{base}.{node.attr}" if base else None
    return None


def _text(node):
    return node.value if isinstance(node, ast.Constant) and isinstance(node.value, str) else None


def _flag_names(node, constants, seen=frozenset()):
    """Names of the flags of `os.open` (`os.O_WRONLY | getattr(os, "O_NOFOLLOW", 0)`, or a constant of
    the module with that value), or `None` if they cannot be read."""
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.BitOr):
        left, right = _flag_names(node.left, constants, seen), _flag_names(node.right, constants, seen)
        return None if left is None or right is None else left | right
    if isinstance(node, ast.Attribute) and node.attr.startswith("O_"):
        return {node.attr}
    if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "getattr" and node.args[1:]:
        name = _text(node.args[1])
        return {name} if name else None
    if isinstance(node, ast.Name) and node.id in constants and node.id not in seen:
        return _constant_flags(node.id, constants, seen)
    if isinstance(node, ast.Constant) and node.value == 0:
        return set()
    return None


# Area of each block besides `fs`: `proc.run` covers process, `net.get`/`server.*` network, `plugin.*` code.
AREAS = {"proc": ("proc",), "net": ("net",), "server": ("net",), "plugin": ("code",), "code": ("code",)}
PROC_NAMES = frozenset({"terminate", "kill", "send_signal", "killpg", "system", "popen", "startfile"})
NET_NAMES = frozenset({"urlopen", "HTTPSConnection", "HTTPConnection", "socket", "create_connection", "serve_forever"})
CODE_NAMES = frozenset({"import_module", "exec_module", "exec", "eval", "__import__"})


def _category(node, modules):
    """`proc`, `net`, `code` or `fs`: the area of the primitive in `node` (a call or a value)."""
    func = node.func if isinstance(node, ast.Call) else node
    name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
    module = _dotted(func.value, modules) if isinstance(func, ast.Attribute) else None
    if module == "subprocess" or name in PROC_NAMES or name.startswith(("exec", "spawn", "posix_spawn")):
        return "code" if name in CODE_NAMES else "proc"
    if name in CODE_NAMES:
        return "code"
    if module in {"urllib.request", "http.client", "socket", "webbrowser"} or name in NET_NAMES:
        return "net"
    if name == "open" and isinstance(func, ast.Attribute) and module is None and _mode_arg(node, 0) is None:
        return "net"  # the `.open(request)` of a `urllib` opener
    return "fs"


def _operation_of(call):
    """The operation name of `effects.op(...)`/`batch(...)` as fixed text (`load_plugin` has no name:
    it counts as `plugin.load`), or None when it is not fixed text and the guard does not know the area."""
    func = call.func
    if getattr(func, "attr", None) == "load_plugin" or getattr(func, "id", None) == "load_plugin":
        return "plugin.load"
    if call.args:
        return _text(call.args[0])
    keyword = next((kw for kw in call.keywords if kw.arg == "operation"), None)
    return _text(keyword.value) if keyword is not None else None


def _openers(tree):
    """Names that receive a `urllib` opener (`o = urllib.request.build_opener()`, `o = _opener()`)."""
    found = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Assign) and isinstance(node.value, ast.Call):
            func = node.value.func
            name = func.attr if isinstance(func, ast.Attribute) else getattr(func, "id", "")
            if "opener" in name:
                found.update(target.id for target in node.targets if isinstance(target, ast.Name))
    return found


def _constant_flags(name, constants, seen):
    """The flags of a constant: its assignment and every `|=` on it; `None` if any of them cannot be read."""
    found = set()
    for value in constants[name]:
        names = _flag_names(value, constants, seen | {name})
        if names is None:
            return None
        found |= names
    return found


def _scope_nodes(scope):
    """The nodes of a scope (the module or a function), without entering the functions inside it."""
    pending = list(scope.body)
    while pending:
        node = pending.pop()
        yield node
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
            pending.extend(ast.iter_child_nodes(node))


def _constants(scope):
    """{name: [expressions]} of `NAME = expression` (single target) and of `NAME |= expression` in the
    scope; a name assigned more than once with different values does not count (no way to know which holds)."""
    found, ambiguous, widened = {}, set(), {}
    for node in _scope_nodes(scope):
        if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
            name = node.targets[0].id
            if name in found and ast.dump(found[name]) != ast.dump(node.value):
                ambiguous.add(name)
            found.setdefault(name, node.value)
        elif isinstance(node, ast.AugAssign) and isinstance(node.target, ast.Name):
            # `flags |= os.O_WRONLY` widens the constant; another operator makes it unreadable.
            widened.setdefault(node.target.id, []).append(node.value if isinstance(node.op, ast.BitOr) else None)
    constants = {name: [value] for name, value in found.items() if name not in ambiguous}
    for name, values in widened.items():
        if name in constants:
            constants[name] += values
    return {name: values for name, values in constants.items() if None not in values}


def _mode_arg(call, index):
    for keyword in call.keywords:
        if keyword.arg == "mode":
            return keyword.value
    return call.args[index] if len(call.args) > index else None


def _writes(mode):
    """Does the mode of `open` write? Absent means read; what is not fixed text counts as a write."""
    if mode is None:
        return False
    text = _text(mode)
    return text is None or WRITE_MODE.search(text) is not None


# One attribute per table that the scan looks up (aliases, `effects`, constants, openers, blocks).
class _Scanner(ast.NodeVisitor):  # pylint: disable=too-many-instance-attributes
    def __init__(self, tree):
        self.modules, self.names, self.effects, self.granting = _aliases(tree)
        self.scopes = [_constants(tree)] if isinstance(tree, ast.Module) else [{}]
        self.openers = _openers(tree)
        self.depth = 0
        # Lines of `effects.op(...)`/`batch(...)` whose operation name is not fixed text.
        self.dynamic = []
        # Areas that the surrounding `effects` blocks record (`fs`, `proc`, `net`, `code`).
        self.granted = []
        self.hits = []

    @property
    def constants(self):
        """The constants that hold here: those of the surrounding function on top of those of the module."""
        merged = {}
        for scope in self.scopes:
            merged.update(scope)
        return merged

    def _hit(self, node):
        if not self.depth or _category(node, self.modules) not in set().union(*self.granted):
            self.hits.append((node.lineno, node.end_lineno or node.lineno))

    # A type annotation (`proc: subprocess.Popen`, `-> Path`) calls nothing.
    def visit_arg(self, node):
        return None

    def visit_FunctionDef(self, node):
        self._visit_function(node)

    def visit_AsyncFunctionDef(self, node):
        self._visit_function(node)

    def _visit_function(self, node):
        for decorator in node.decorator_list:
            self.visit(decorator)
        for default in [*node.args.defaults, *[d for d in node.args.kw_defaults if d is not None]]:
            self.visit(default)
        # A function defined inside an `effects` block runs later, outside it: it does not inherit the block.
        depth, granted, self.depth, self.granted = self.depth, self.granted, 0, []
        self.scopes.append(_constants(node))
        for statement in node.body:
            self.visit(statement)
        self.scopes.pop()
        self.depth, self.granted = depth, granted

    def visit_Lambda(self, node):
        for default in [*node.args.defaults, *[d for d in node.args.kw_defaults if d is not None]]:
            self.visit(default)
        depth, granted, self.depth, self.granted = self.depth, self.granted, 0, []
        self.visit(node.body)
        self.depth, self.granted = depth, granted

    def visit_AnnAssign(self, node):
        if node.value is not None:
            self.visit(node.value)

    def visit_With(self, node):
        self._visit_with(node)

    def visit_AsyncWith(self, node):
        self._visit_with(node)

    def _visit_with(self, node):
        # `with effects.op(...) as o, path.open("w") as f:` — what comes after the op is inside it.
        inside = 0
        for item in node.items:
            self.visit(item)
            if self._effects_call(item.context_expr) and _operation_of(item.context_expr) is None:
                self.dynamic.append(item.context_expr.lineno)
            if not inside and self._effects_call(item.context_expr) and _operation_of(item.context_expr):
                inside = 1
                self.depth += 1
                self.granted.append(self._areas(item.context_expr))
        for statement in node.body:
            self.visit(statement)
        self.depth -= inside
        if inside:
            self.granted.pop()

    def _areas(self, call):
        """What the block records: files always; process, network or code only in a block of that area
        (`proc.*`, `net.*`/`server.*`, `plugin.*`/`code.*`, `load_plugin`). An `fs.write` does not cover
        a `subprocess.run` that happens to be inside it. A name that is not fixed text covers nothing."""
        func = call.func
        name = func.attr if isinstance(func, ast.Attribute) else self.granting.get(getattr(func, "id", ""), "")
        if name == "load_plugin":
            return {"fs", "code"}
        return {"fs", *AREAS.get(str(_operation_of(call)).split(".", 1)[0], ())}

    def _effects_call(self, node):
        """`effects.op(...)`, `effects.batch(...)`, `effects.load_plugin(...)` (or the same imported with
        `from .effects import op`): only these record the whole block."""
        if not isinstance(node, ast.Call):
            return False
        func = node.func
        if isinstance(func, ast.Attribute) and isinstance(func.value, ast.Name):
            return func.value.id in self.effects and func.attr in GRANTING
        return isinstance(func, ast.Name) and self.granting.get(func.id) in GRANTING

    def visit_Call(self, node):
        if self._primitive_call(node):
            self._hit(node)
            # The function of a call that already counted does not count again as a passed value.
            for child in [*node.args, *node.keywords]:
                self.visit(child)
            if isinstance(node.func, ast.Attribute):
                self.visit(node.func.value)
            return
        # Not a primitive (`os.kill(pid, 0)`, `effects.unlink(...)`): the called function does not count
        # as a primitive passed as a value; the rest of the call is visited as usual.
        self.visit(node.func.value if isinstance(node.func, ast.Attribute) else node.func)
        for child in [*node.args, *node.keywords]:
            self.visit(child)

    def _primitive_call(self, node):
        func = node.func
        module = _dotted(func.value, self.modules) if isinstance(func, ast.Attribute) else None
        if module is not None:
            return self._module_call(node, module, func.attr)
        if isinstance(func, ast.Name):
            return self._name_call(node, func.id)
        if isinstance(func, ast.Attribute) and not self._is_effects(func.value):
            return self._method_call(node, func, self.openers)
        return False

    def _module_call(self, node, module, attr):
        """`<module>.<function>(...)`: `os.kill(pid, 0)` only asks; `os.open`, `io.open` and `os.fdopen`
        count only when they write."""
        if (module, attr) == ("os", "kill"):
            args = node.args
            return not (len(args) > 1 and isinstance(args[1], ast.Constant) and args[1].value == 0)
        if (module, attr) == ("os", "open"):
            flags = _flag_names(node.args[1], self.constants) if len(node.args) > 1 else set()
            return flags is None or not flags <= READ_FLAGS
        if (module, attr) in {("io", "open"), ("os", "fdopen")}:
            return _writes(_mode_arg(node, 1))
        if module in MODULE_PRIMITIVES:
            return attr in MODULE_PRIMITIVES[module]
        # Any other module (`pathlib`, `json`…): its attribute can still be a `Path`.
        return self._method_call(node, node.func, self.openers)

    def _is_effects(self, node):
        return isinstance(node, ast.Name) and (node.id in self.effects or node.id in self.granting)

    def _name_call(self, node, name):
        if name in self.names or name in BUILTINS:
            return True
        if name == "open":
            return _writes(_mode_arg(node, 1))
        if name == "getattr" and len(node.args) > 1:
            module = _dotted(node.args[0], self.modules)
            attr = _text(node.args[1])
            if module in MODULE_PRIMITIVES:
                return attr is None or attr in MODULE_PRIMITIVES[module] or (module == "os" and attr == "open")
            return attr in PATH_METHODS or attr in PATH_ONE_ARG or attr == "serve_forever"
        return False

    @staticmethod
    def _method_call(node, func, openers):
        attr = func.attr
        if attr in PATH_METHODS or attr in {"serve_forever", "exec_module"}:
            return True
        if attr in PROCESS_METHODS:
            return attr == "send_signal" or not (node.args or node.keywords)
        if attr in PATH_ONE_ARG:
            keywords = [keyword.arg for keyword in node.keywords]
            return (len(node.args) == 1 and not keywords) or (not node.args and keywords == ["target"])
        if attr == "open":
            receiver = func.value
            name = receiver.id if isinstance(receiver, ast.Name) else ""
            called = receiver.func if isinstance(receiver, ast.Call) else None
            opener = (
                "opener" in name
                or name in openers
                or (called is not None and "opener" in (getattr(called, "id", "") or getattr(called, "attr", "")))
            )
            return opener or _writes(_mode_arg(node, 0))
        return False

    def visit_Attribute(self, node):
        # A primitive passed as a value (`callback=os.unlink`, `(os.unlink, os.rmdir)`).
        if isinstance(node.ctx, ast.Load):
            module = _dotted(node.value, self.modules)
            if module in MODULE_PRIMITIVES and node.attr in MODULE_PRIMITIVES[module]:
                self._hit(node)
                return
            if module is None and node.attr in PATH_METHODS and not self._is_effects(node.value):
                self._hit(node)
                return
        self.generic_visit(node)

    def visit_Name(self, node):
        if isinstance(node.ctx, ast.Load) and node.id in self.names:
            self._hit(node)


def primitive_spans(tree):
    """[(first line, last line)] of each primitive outside an `effects` block."""
    return _scan(tree)[0]


def _scan(tree):
    scanner = _Scanner(tree)
    scanner.visit(tree)
    return sorted(scanner.hits), sorted(scanner.dynamic)


def markers(source):
    """{covered line: (how many, reason)} of each `# effect-exempt:` (like `_existence_guard.markers`)."""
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


def bare_effects(source):
    """(line, code, problem) of each primitive without `effects` or a valid marker, and of each
    marker that covers no primitive.

    A marker covers the primitive whose call passes through the line of the marker (at the end of a
    line of code) or starts just below it (a comment on its own): a call that the formatter broke into
    several lines takes the marker on any of them.
    """
    lines = source.splitlines()
    covered = markers(source)
    counts = {}
    spans, dynamic = _scan(ast.parse(source))
    for first, last in spans:
        row = next((row for row in range(first, last + 1) if row in covered), first)
        counts[row] = counts.get(row, 0) + 1
    found = []
    for row in sorted(counts):
        code = lines[row - 1].strip()
        if row not in covered:
            found.append((row, code, "without effects"))
            continue
        count, reason = covered[row]
        if count != counts[row]:
            found.append((row, code, f"marker covers {count} of {counts[row]}"))
        elif weak(reason):
            found.append((row, code, "vague reason"))
    found.extend(
        (row, lines[row - 1].strip() if row <= len(lines) else "", "marker without a primitive")
        for row in sorted(set(covered) - set(counts))
    )
    # An operation name that is not fixed text: the guard does not know the area and the log loses its fixed names.
    found.extend((row, lines[row - 1].strip(), "operation is not a literal") for row in dynamic)
    return sorted(found, key=lambda item: item[0])
