"""`getbrolls export --to <exporter>`: a reviewed script becomes an editing project in a numbered folder.

Flow: gates (`export_gates`) → exporter from the registry (only an enabled plugin) →
export plan (`export_plan.build`, with the plugin resolvers injected) →
`run_exporter` of the SDK (validates what the plugin returned) → media requests checked
against the plan → `--dry-run` stops here; otherwise the new numbered folder is written
(`export_folder.write_export`, media by `export_place.place`), with the plan handed
to the exporter in `getbrolls-plan.json` and the project id (only read, never created) in the marker. Nothing goes
through `sync_formats`, `recover` or `entrega/`.
"""

import contextlib
import errno
import functools
import json
import logging
import os
import re
import unicodedata
import urllib.parse
from pathlib import Path, PureWindowsPath

from . import __version__, assets, effects, export_folder, export_gates, export_place, export_plan, logs
from .delivery_files import copies_forced
from .labels import OS_REASONS
from .ledger import existing_project_id
from .rules import home_dir
from .sdk import guard, loader, safe_copy
from .sdk.contracts import CORE, NAME_RE, OFFICIAL_ENVIRONMENTS, RESOLVER_KINDS
from .sdk.exporters import find_local_paths, note_line, run_exporter
from .sdk.files import walk_leaves
from .sdk.registry import get_registry
from .sdk.resolvers import resolve_with_plugins

log = logs.get("export")

OPTIONS = {"args": {}}
# Method that the dry run shows for each source (the real one can fall back to a copy).
_PREDICTED = {"hardlink": "hardlink", "clone": "clone", "plugin": "copy"}
# Clone by `cp`: on a disk that does not clone, it copies everything, so the summary says "up to N MB".
_CLONE_METHODS = ("clone", "reflink-auto")
# The common reasons (permission, disk) come from `labels.OS_REASONS`, the same text as the other I/O errors.
_OS_REASONS = {
    **OS_REASONS,
    errno.EEXIST: "the file already exists",
    errno.ENOENT: "the file or folder does not exist",
    errno.ENOTDIR: "a part of the path is not a folder",
}
_CHANGED = "{name} changed during the export. Try again."
_UNSAFE = {
    safe_copy.CHANGED: _CHANGED,
    safe_copy.TOO_BIG: _CHANGED,
    # Opened without following a link: a hit replaced by a link (or deleted) does not open.
    safe_copy.OPEN_FAILED: _CHANGED,
    safe_copy.NOT_REGULAR: "{name} stopped being a file during the export. Try again.",
    safe_copy.LINKED: (
        "{name} has more than one name on disk (hardlink): the export does not copy this file from the plugin {store}."
    ),
    safe_copy.OUTSIDE: "{name} is outside permissions.paths of the plugin {store}: the export does not copy this file.",
    safe_copy.TARGET_EXISTS: "{name} already exists in the export being assembled. Run the export again.",
    safe_copy.TARGET_FAILED: (
        "Could not create {name} in the export being assembled. Check the permissions and the disk space and try again."
    ),
}
# Resolver media stays readable like the media of a clone or copy (`copy_from_fd` creates 0o600 by default).
_PLUGIN_MEDIA_MODE = 0o644


def _unavailable(registry, name):
    """Why `--to <name>` has no exporter now, with the right way out for each case."""
    row = loader.declared_by(name, "exporters")
    if row is None:
        known = ", ".join(registry.exporter_names()) or "none"
        return (
            f"There is no exporter {name} installed. Enabled exporters: {known}. "
            "See plugins --action list and docs/SDK.md."
        )
    if row.get("status") != "enabled":
        reason = guard.without_prefix(row["id"], (row.get("reason") or "").strip()).rstrip(" .")
        detail = f": {reason}" if reason else ""
        hint = loader.status_hint(row, f"Enable it with plugins --action enable --id {row['id']}.")
        return f"Plugin {row['id']} is {row['status']}{detail}. {hint}"
    return f"Plugin {row['id']} did not register the exporter {name}: run plugins --action check --id {row['id']}."


def _unsafe(exc, name, store):
    template = _UNSAFE.get(exc.reason, "{name} could not be copied. Try again.")
    return ValueError(template.format(name=name, store=store))


def copy_plugin(registry, source, dest):
    """Resolver media: reopens the hit inside the roots of the resolver that found it,
    checks `st_dev`/`st_ino`/size on the descriptor and copies from it (never a hardlink or a chmod)."""
    store = source["store"]
    name = guard.plain_line(Path(source["path"]).name or "file", limit=120)
    roots = [Path(root) for root in registry.resolver_roots(source["resolver"])]
    size = source["st_size"]
    try:
        fd, _ = safe_copy.recheck(source["path"], source["st_dev"], source["st_ino"], size, roots=roots)
    except safe_copy.UnsafeFileError as exc:
        raise _unsafe(exc, name, store) from None
    try:
        copied = safe_copy.copy_from_fd(fd, dest, cap=size, mode=_PLUGIN_MEDIA_MODE)
    except safe_copy.UnsafeFileError as exc:
        raise _unsafe(exc, name, store) from None
    finally:
        os.close(fd)
    if copied != size:
        effects.unlink(Path(dest), missing_ok=True)
        raise ValueError(_CHANGED.format(name=name))


def _windows_name(function, text):
    """What `GetShortPathNameW`/`GetLongPathNameW` returns for `text`; None when the system does not answer."""
    import ctypes  # it only gets here on Windows or in a test with the fake API

    size = function(text, None, 0)
    if not size:
        return None
    buffer = ctypes.create_unicode_buffer(size)
    written = function(text, buffer, size)
    return buffer.value if 0 < written < size else None


def _windows_spellings(path, platform=None, kernel32=None):
    """On Windows, the other spellings of `path` with a short name (8.3, like `RUNNER~1`); elsewhere, none.

    `realpath` returns the long name, but TEMP and what the person types can come with the short name
    in a folder above and the long one in the rest (`C:\\Users\\RUNNER~1\\AppData\\Local\\Temp\\gb-x`): what counts is
    the whole long name and, for each folder above, that folder in the short name followed by the rest as it is."""
    if (platform or os.name) != "nt":
        return []
    if kernel32 is None:
        import ctypes  # only on Windows

        kernel32 = ctypes.windll.kernel32  # pyright: ignore[reportAttributeAccessIssue]  # only exists on Windows
    long_name = _windows_name(kernel32.GetLongPathNameW, str(path)) or str(path)
    pure = PureWindowsPath(long_name)
    found = [long_name]
    for folder in (pure, *pure.parents):
        short = _windows_name(kernel32.GetShortPathNameW, str(folder))
        if short and short != str(folder):
            found.append(str(PureWindowsPath(short) / pure.relative_to(folder)))
    return found


def _machine_paths(project, registry, sources):
    """`{path: (label, tag)}` of the concrete paths of this machine that the core knows:
    project, media sources of the plan, roots of `permissions.paths`, GB_HOME and personal folder."""
    found = {}

    def add(path, label, tag):
        real = os.path.realpath(path)
        # On macOS, /var and /tmp are links to /private/...: both spellings count.
        alias = real[len("/private") :] if real.startswith(("/private/var/", "/private/tmp/")) else ""
        texts = [str(path), real, alias]
        # On Windows, the short name (8.3) of any folder of the path counts too.
        for name in dict.fromkeys((str(path), real)):
            texts.extend(_windows_spellings(name))
        for text in texts:
            trimmed = text.rstrip("/\\")
            if len(trimmed) > 1:
                found.setdefault(trimmed, (label, tag))

    add(project, "the project folder", "<project>")
    for source in sources.values():
        add(source["path"], "the path of a media file", "<media>")
    for kind in RESOLVER_KINDS:
        for _, spec in registry.resolvers_for(kind):
            for root in registry.resolver_roots(spec.name):
                add(root, "a permissions.paths folder", "<permissions.paths>")
    _, client_root = assets.project_client(project)
    if client_root is not None:
        add(client_root, "the client folder", "<client>")
    add(home_dir(), "the getbrolls folder (GB_HOME)", "<GB_HOME>")
    with contextlib.suppress(RuntimeError):
        add(Path.home(), "the personal folder", "<personal folder>")
    # The longest first: the project inside the personal folder is "the project folder".
    return dict(sorted(found.items(), key=lambda pair: len(pair[0]), reverse=True))


def _path_re(path):
    """The whole path, case-insensitive: it does not match inside a longer name (`/root` in `github.com/rootless`,
    `/srv/bo` in `/srv/bob`); the period of a sentence right after it still matches, and a "." right before it
    (a relative path like `../../<folder>/x`) no longer shields the path."""
    return re.compile(r"(?<![\w~-])" + re.escape(path) + r"(?![\w-]|\.\w)", re.IGNORECASE)


# Percent-encoding decoded until it is stable, at most this many times (`%252F` → `%2F` → `/`).
_UNQUOTE_ROUNDS = 3
_REPEATED_SLASHES = re.compile(r"/{2,}")


def _spellings(text):
    """The raw text and its normalized spellings, each step on top of the previous one: `\\/` → `/`; `\\\\` and `\\` →
    `/`; repeated percent-decode; NFC; repeated slashes collapsed. Only to compare: none of this goes to disk."""
    forms = [text]
    current = text.replace("\\/", "/")
    forms.append(current)
    current = current.replace("\\\\", "/").replace("\\", "/")
    forms.append(current)
    for _ in range(_UNQUOTE_ROUNDS):
        decoded = urllib.parse.unquote(current)
        if decoded == current:
            break
        current = decoded.replace("\\", "/")  # a decoded `%5C` becomes a slash too
    forms.append(current)
    current = unicodedata.normalize("NFC", current)
    forms.append(current)
    forms.append(_REPEATED_SLASHES.sub("/", current))
    return list(dict.fromkeys(forms))


# `re.IGNORECASE` makes İ and ı equal to i; the fast filter of `_first_label` has to do the same.
_DOTTED_I = str.maketrans({"\u0130": "i", "\u0131": "i"})


def _fold(text):
    """Key of the fast filter: case-insensitive. Looser than `re.IGNORECASE`, never stricter."""
    return text.translate(_DOTTED_I).casefold()


def _patterns(machine):
    """`[(regex, label, tag, key)]` of each spelling of each known path, in the order of `machine`
    (the longest first)."""
    patterns = []
    for path, (label, tag) in machine.items():
        patterns.extend((_path_re(form), label, tag, _fold(form)) for form in _spellings(path) if len(form) > 1)
    return patterns


def _first_label(text, patterns):
    """Label of the first known path that appears in any spelling of `text`, or None.

    The regex (with the boundary) only runs where the substring search, much cheaper, already found the path."""
    forms = [(form, _fold(form)) for form in _spellings(text)]
    for pattern, label, _, key in patterns:
        if any(key in folded and pattern.search(form) for form, folded in forms):
            return label
    return None


def _machine_hits(value, machine, where):
    """`[(position, label)]` of each text of `value` that contains a path of `machine` (whole, case-insensitive),
    in the raw spelling or in any normalized one (`_spellings`)."""
    patterns = _patterns(machine)
    hits = []
    for position, item in walk_leaves(value, where, keys_of_any_type=True):
        if type(item) is str:
            label = _first_label(item, patterns)
            if label is not None:
                hits.append((position, label))
    return sorted(hits)


def _scrub(text, machine):
    """Replace each concrete path of this machine with its tag (`<project>`, `<personal folder>`…).

    If a path is left in an alternative spelling (URI, percent-encoded, NFD, `\\`), the text comes out in the
    normalized spelling, with the tag in place of the path."""
    for path, (_, tag) in machine.items():
        text = _path_re(path).sub(tag, text)
    patterns = _patterns(machine)
    if _first_label(text, patterns) is None:
        return text
    normalized = _spellings(text)[-1]
    for pattern, _, tag, _ in patterns:
        normalized = pattern.sub(tag, normalized)
    return normalized


def _check_output(owner, name, validated, core_files, machine):
    """What goes to disk: no core name among the plugin's files and no path of
    this machine (refusal); text that only looks like a path becomes a warning (it usually comes from the script).

    `core_files` = `(marker, plan)`: what the core writes next to them goes through the same check."""
    marker_base, plan = core_files
    reserved = sorted(path for path in validated.files if path.casefold() in export_folder.RESERVED_NAMES)
    if reserved:
        raise ValueError(
            f"Plugin {owner}: the exporter {name} returned {', '.join(reserved)}, a name reserved by getbrolls "
            "in the export folder. Nothing was written."
        )
    plan_label = export_folder.PLAN_FILE
    hits = (
        _machine_hits(validated.files, machine, "files")
        + _machine_hits(marker_base, machine, "marker")
        + _machine_hits(plan, machine, plan_label)
    )
    if hits:
        labels = ", ".join(dict.fromkeys(label for _, label in hits))
        positions = ", ".join(dict.fromkeys(position for position, _ in hits[:5]))
        raise ValueError(
            f"The export was about to write a path of this computer ({labels}) in {positions}. An export is meant "
            "to be shared, so it carries no disk path. If the path is in the script, take it out of the text; "
            f"if not, the exporter {name} (plugin {owner}) wrote it. Nothing was written."
        )
    looks = (
        find_local_paths(validated.files, "files")
        + find_local_paths(marker_base, "marker")
        + find_local_paths(plan, plan_label)
    )
    if not looks:
        return []
    warning = (
        f"{', '.join(looks[:5])}: text that looks like a disk path (such as ~/…, C:\\… or /tmp/…); "
        "it stays in the export as it is: check it before you share the export"
    )
    return [warning]


def _os_error(exc, project):
    """File system error in English, without `[Errno N]` or an absolute path."""
    reason = _OS_REASONS.get(exc.errno) or (
        f"system error: {exc.strerror}" if exc.strerror else "system error with no description"
    )
    where = "a file of the export"
    if isinstance(exc.filename, (str, bytes)):
        path = Path(os.path.realpath(os.fsdecode(exc.filename)))
        where = path.relative_to(project).as_posix() if path.is_relative_to(project) else path.name
    return OSError(
        f"Could not read or write {where} ({reason}). Check the permissions and the disk space "
        "and run the export again."
    )


def _predicted(source):
    if source["method"] == "hardlink" and copies_forced():
        return "copy"
    if source["method"] == "clone" and not export_place.can_clone():
        return "copy"  # the same as `place` will do (Windows, Linux without `cp`)
    return _PREDICTED[source["method"]]


def _megabytes(size):
    return f"{size / 1_000_000:.1f}"


def _summary(out, files, written):
    cloned = any(m["method"] in _CLONE_METHODS for m in written["media"])
    amount = _megabytes(written["copied_bytes"])
    copied = f"up to {amount} MB copied" if cloned else f"{amount} MB actually copied"
    line = (
        f"Export {written['number']} in {out}: {len(files)} file(s), {len(written['media'])} media file(s) ({copied})."
    )
    return line + (f" Open {out}/EXPORT.md." if "EXPORT.md" in files else "")


def run(args):
    """Entry point of `getbrolls export --to <exporter>`: validates the name and hands over to `_run`."""
    name = args.to
    if isinstance(name, str) and name.casefold() in OFFICIAL_ENVIRONMENTS:
        from . import renamed

        raise renamed.unavailable(
            f"export --to {name}",
            reason="export_environment",
            tail=(
                " getbrolls does not assemble the timeline: HyperFrames (or your editor) assembles and renders the "
                "video. Use the final cuts in broll/ (brolls/clips/ in layout 0); "
                "`export --to` is only for plugin exporters."
            ),
        )
    if not isinstance(name, str) or not NAME_RE.fullmatch(name):
        raise ValueError(
            "--to needs the name of an exporter (lowercase letters, numbers and _), example: --to my_exporter."
        )
    project = Path(args.project).expanduser().resolve()
    from . import recipe_init, runtime  # local: recipe_init imports all of roteiro

    event = runtime.ACTIVE.get()
    drift = recipe_init.lock_warnings(project)
    for warning in drift:
        # The same code as in `status`: the diagnostics event keeps the warning with it.
        runtime.record_warning("RECIPE_LOCK_DRIFT", warning)
    start = len(event["warnings"]) if event is not None else 0
    try:
        result = _run(args, name, project)
    except OSError as exc:
        raise _os_error(exc, project) from exc
    # The warnings of the command go into the text list of the export itself: before it the ones from before (a setting
    # that is ignored, a recipe that changed), after it the ones recorded in the middle (an unregistered client), each
    # text once. The event still has all the warnings (and the codes) for the diagnostics; `warnings_in_result` only
    # tells `audited` that the output already carries the list.
    before, during = drift, []
    if event is not None:
        said = [row["message"] for row in event["warnings"]]
        before, during = said[:start], said[start:]
        event["warnings_in_result"] = True
    if before or during:
        result = {**result, "warnings": list(dict.fromkeys([*before, *result.get("warnings", []), *during]))}
    return result


def _plan_text(plan):
    """The plan as JSON ready to be written to `getbrolls-plan.json` (with a line break at the end)."""
    return json.dumps(plan, ensure_ascii=False, indent=2) + "\n"


def _phase_target(ctx):
    """1st phase of `_run`: gates, exporter and folder/number of the next export, stored in `ctx`."""
    project, name = ctx["project"], ctx["name"]
    ready = export_gates.check(project)
    registry = get_registry()
    if registry.exporter(name) is None:
        raise ValueError(_unavailable(registry, name))
    root = export_folder.exporter_root(project, name)
    number = export_folder.next_number(root)
    ctx.update(
        ready=ready,
        registry=registry,
        owner=registry.owner("exporter", name) or CORE,
        root=root,
        number=number,
        out_dir=f"{export_folder.EXPORTS_DIR}/{name}/{export_folder.folder_name(number)}",
    )


def _phase_plan(ctx):
    """2nd phase of `_run`: export plan with the resolvers injected, warnings already with the machine tags."""
    project, registry, ready = ctx["project"], ctx["registry"], ctx["ready"]
    resolve_media = functools.partial(resolve_with_plugins, registry)
    plan, sources = export_plan.build(
        project,
        ready["plan"],
        ready["items"],
        ctx["out_dir"],
        resolve_media=resolve_media,
        project_id=ready["project_id"],
    )
    machine = _machine_paths(project, registry, sources)
    # A warning written by a plugin resolver can carry a path of this machine: it comes out tagged, it does not refuse.
    plan["warnings"] = list(dict.fromkeys(_scrub(warning, machine) for warning in plan["warnings"]))
    ctx.update(plan=plan, sources=sources, machine=machine)


def _phase_validate(ctx):
    """3rd phase of `_run`: runs the exporter, checks the media against the plan and builds the base marker."""
    registry, name, plan, sources = ctx["registry"], ctx["name"], ctx["plan"], ctx["sources"]
    warnings = list(plan["warnings"])
    warnings += export_folder.changed_sources(
        export_folder.latest_marker(ctx["root"]), sources, ctx["project"], number=ctx["number"]
    )
    validated = run_exporter(registry, name, plan, OPTIONS)
    checked = export_place.check_requests(validated.media, plan["media"], sources)
    owner = ctx["owner"]
    row = registry.plugins.get(owner) or {}
    marker_base = {
        "export_version": plan["export_version"], "exporter": name, "plugin": owner,
        "plugin_version": row.get("version"), "getbrolls_version": __version__, "created": plan["generated_at"],
        "projeto_id": plan["meta"]["projeto_id"], "cliente": plan["meta"]["cliente"],
        "estilo": plan["meta"]["estilo"],
    }  # fmt: skip
    warnings += _check_output(owner, name, validated, (marker_base, plan), ctx["machine"])
    ctx.update(warnings=warnings, validated=validated, checked=checked, marker_base=marker_base)


def _phase_envelope(ctx):
    """4th phase of `_run`: base response of the export, before knowing whether it is a dry run or a real write."""
    validated = ctx["validated"]
    ctx["envelope"] = {
        "exporter": ctx["name"], "plugin": ctx["owner"], "out": ctx["out_dir"],
        "number": export_folder.folder_name(ctx["number"]), "latest": False,
        "files": sorted(validated.files), "media": [],
        "notes": [note_line(ctx["owner"], _scrub(note, ctx["machine"])) for note in validated.notes],
        "warnings": ctx["warnings"], "dry_run": bool(ctx["args"].dry_run),
    }  # fmt: skip


def _dry_run_result(ctx):
    """Response of `--dry-run`: only what would happen, nothing written."""
    sources, checked, validated = ctx["sources"], ctx["checked"], ctx["validated"]
    media = [{"media_id": m, "dest": d, "method": _predicted(sources[m])} for m, d in checked]
    line = (
        f"Dry run: {len(validated.files)} file(s) and {len(media)} media file(s) "
        f"would go to {ctx['out_dir']}; nothing was written."
    )
    return {**ctx["envelope"], "media": media, "summary": {"line": line}}


def _write_result(ctx):
    """Write the numbered folder of the export and return the response with the real result."""
    project, name = ctx["project"], ctx["name"]
    validated = ctx["validated"]
    # The plugin's code has run since the first check: `exports/` may have become a link.
    root = export_folder.exporter_root(project, name)
    content = {
        "files": validated.files,
        "plan": _plan_text(ctx["plan"]),
        "placements": [(m, d, ctx["sources"][m]) for m, d in ctx["checked"]],
    }
    place = functools.partial(export_place.place, copy_plugin=functools.partial(copy_plugin, ctx["registry"]))
    written = export_folder.write_export(root, ctx["number"], content, ctx["marker_base"], place)
    out = f"{export_folder.EXPORTS_DIR}/{name}/{written['number']}"
    logs.event(
        log,
        logging.INFO,
        "export_done",
        # Reads and validates the manifest again (it does not trust the field of the plan): same rule as
        # `roteiro_review`/`roteiro_sync`, it never logs an id that is not a uuid.
        projeto_id=existing_project_id(project),
        exporter=name,
        plugin=ctx["owner"],
        number=written["number"],
        files=len(validated.files),
        media=len(written["media"]),
        bytes=written["copied_bytes"],
    )
    return {
        **ctx["envelope"], "out": out, "number": written["number"], "latest": written["latest"],
        "media": written["media"], "warnings": ctx["warnings"] + written["warnings"],
        "summary": {"line": _summary(out, validated.files, written)},
    }  # fmt: skip


def _run(args, name, project):
    ctx = {"args": args, "name": name, "project": project}
    _phase_target(ctx)
    _phase_plan(ctx)
    _phase_validate(ctx)
    _phase_envelope(ctx)
    if args.dry_run:
        return _dry_run_result(ctx)
    return _write_result(ctx)
