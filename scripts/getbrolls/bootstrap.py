"""`setup`: install and check the shared runtime of getbrolls.

`check()` only reads: it probes the same required executables as `doctor`, by the same rule
(`readiness.readiness_probe`), plus the data files, and for what is missing it returns the
commands that fix it. `ready` of `setup --check` and of `doctor` match. It never creates a
folder or a file.

`install()` builds the two parts in their final place (`_paths.runtime_target`): the `.venv`
of yt-dlp (the console script of pip writes the absolute path of Python, so the folder cannot
be built somewhere else and renamed) and the `.tools` of the Playwright CLI (`npm ci`).
Readers only accept a part with the `ready` marker, which is written last; a system lock
(`runtime._acquire_lock`) serializes the builders, and the kernel releases it if the
process dies. `run_step` is the only point that starts a process. FFmpeg, ffprobe, curl and Node
belong to the system: only checked, with the installation hint for the operating system.

`where()` only reads: it says where each part is and which one is in use, without creating anything.

The `.venv` only counts when its Python works: besides the files (`_paths.part_ready`),
`venv_health` runs `<venv python> -I -c "import yt_dlp"` with a short timeout. `setup`
rebuilds a venv that does not pass; `setup --check` and `doctor` report it as missing, even with a
global yt-dlp in PATH (what counts is the executable in use, `social.ytdlp_in_use`).
"""

import contextlib
import logging
import os
import shutil
import sys
import time
from pathlib import Path

from . import _paths, effects, logs, profile, readiness, runtime_parts, venv_check
from .bootstrap_messages import (  # noqa: F401 -- reexported: importers and tests keep reading these here; pylint: disable=unused-import
    _HASHED_FLAGS,
    _NPM_ARGS,
    _NPM_SECRETS,
    _PIN_TOOLS,
    _PIP_FLAGS,
    _UPGRADE_SPECS,
    _VENV_PINS,
    ENSUREPIP_MISSING,
    FOREIGN_BROKEN,
    HEALTH_LABEL,
    KEPT_ERROR_LINES,
    LOCK_NAME,
    LOW_DISK,
    LOW_DISK_BYTES,
    MIN_NODE_MAJOR,
    NODE_MISSING,
    NODE_TOO_OLD,
    NOT_A_FOLDER,
    NPM_CACHE,
    NPM_FAILED,
    NPM_MISSING,
    PART_STEP,
    PINNED,
    PIP_CONFLICT_FAILED,
    PIP_FAILED,
    PIP_HASH_FAILED,
    PIP_NETWORK_FAILED,
    PIP_VERSION_FAILED,
    PROBE_FAILED,
    PYTHON_NO_RUNTIME,
    RUNTIME_STEPS,
    STEP_IDS,
    STEP_TIMEOUT_S,
    SYSTEM_HINTS,
    TAIL_LINES,
    TIMED_OUT,
    TOOLS_PROBE_FAILED,
    UPGRADE_FAILED,
    UPGRADE_FOREIGN,
    UPGRADE_PINNED,
    UPGRADE_REBUILD_FAILED,
    UPGRADE_UNCHANGED,
    VENV_BROKEN,
    VENV_EXPECTED,
    VENV_FAILED,
    VENV_PIN_BROKEN,
    YTDLP_FROM_PATH,
)
from .bootstrap_steps import (  # noqa: F401 -- reexported: importers and tests keep reading these here; pylint: disable=unused-import
    StepResult,
    _assert_batch_safe,
    _classify_pip,
    _classify_pip_code,
    _install_env,
    _is_link,
    _kill_tree,
    _log_step_end,
    _progress,
    _python_version,
    _refused,
    _RootLock,
    _step,
    _StepFailedError,
    _Tail,
    run_step,
)
from .config import venv_override
from .errors import UsageError
from .models import now
from .venv_state import (  # noqa: F401 -- reexported: importers and tests keep reading these here; pylint: disable=unused-import
    _PROBES,
    _part_state,
    _pinned_key,
    _tools_cli,
    _venv_ytdlp,
    venv_health,
    ytdlp_problem,
)

_log = logs.get("bootstrap")


def system_hint(name: str, platform: str | None = None) -> str | None:
    """How to install a system tool here (`darwin`, `linux` or `nt`); `None` if it is not a system tool."""
    if platform is None:
        platform = "nt" if sys.platform.startswith(("win", "cygwin")) else sys.platform
    hints = SYSTEM_HINTS.get(name)
    if hints is None:
        return None
    return hints.get(platform, hints["linux"])


def _remove_part(folder: Path) -> None:
    """Delete the part only when it is a regular folder; a link (or a file) is never followed nor deleted."""
    # lenient: part absent: nothing to remove, and installing it there raises on a locked folder
    if not os.path.lexists(folder):
        return
    # lenient: lexists above saw the name, so its folder is searchable; a link or file is refused
    if _is_link(folder) or not folder.is_dir():
        raise _refused("not_a_folder", UsageError(NOT_A_FOLDER.format(folder=folder.name)))
    effects.rmtree(folder)


def _clear_marker(part: str, root: Path) -> None:
    with contextlib.suppress(FileNotFoundError):
        effects.unlink(_paths.marker_path(part, root))


def _free_space_warning(root: Path) -> str | None:
    try:
        free = shutil.disk_usage(root).free
    except OSError:
        return None
    return LOW_DISK.format(free=free // (1 << 20)) if free < LOW_DISK_BYTES else None


def _ytdlp_version(folder: Path, root: Path) -> str:
    ytdlp = _venv_ytdlp(folder)
    if ytdlp is None:
        raise _StepFailedError(PROBE_FAILED, StepResult(1, ()), code="probe_failed")
    result = _step([str(ytdlp), "--version"], cwd=root, label="version", kind="probe")
    lines = [line.strip() for line in result.output if line.strip()]
    if result.returncode != 0 or not lines:
        raise _StepFailedError(PROBE_FAILED, result, code="probe_failed")
    return lines[-1]


def _pip_hashed(python: str, root: Path, name: str, label: str) -> None:
    """Install the requirements file `name` of the data from its copy in `root`; a failure → `_StepFailedError`.

    `--require-hashes`: pip only installs a file whose sha256 is in the requirements file; a hash that does not
    match (or is missing) is the failure `pip_hash`. `--only-binary :all:`: only wheels, never an sdist: pip does
    not check the hash of what it installs to build an sdist, and the command line option beats
    `PIP_NO_BINARY`/pip.conf. A platform with no wheel fails fast, as a pip failure. `--upgrade ytdlp` uses neither.
    """
    recorded = root / name
    effects.copy_file(_paths.data_path(name), recorded)
    result = _step(
        [python, "-m", "pip", "install", *_PIP_FLAGS, *_HASHED_FLAGS, "-r", str(recorded)],
        cwd=root,
        label=label,
        kind="pip",
    )
    if result.returncode != 0:
        code, message = _classify_pip_code(result, name)
        raise _StepFailedError(message, result, code=code)


def _build_venv(root: Path) -> str:
    """Build the `.venv` in `root` (marker `building` before, `ready` last); return the version of yt-dlp."""
    folder = root / _paths.RUNTIME_PARTS["venv"]
    runtime_parts.write_marker("venv", root, "building")
    _remove_part(folder)
    result = _step([sys.executable, "-m", "venv", str(folder)], cwd=root, label="venv", kind="venv")
    if result.returncode != 0:
        text = "\n".join(result.output).lower()
        message = ENSUREPIP_MISSING if "ensurepip" in text else VENV_FAILED.format(code=result.returncode)
        raise _StepFailedError(message, result, code="ensurepip_missing" if "ensurepip" in text else "venv_failed")
    python = str(_paths.venv_python(folder))
    # The pip that `venv` brings carries an old certifi: the first download is the pip pinned in
    # `requirements-bootstrap.txt`, with a hash, before the runtime set.
    _pip_hashed(python, root, "requirements-bootstrap.txt", "pip-bootstrap")
    _pip_hashed(python, root, "requirements.txt", "pip")
    result = _step([python, "-c", "import yt_dlp, yt_dlp_ejs"], cwd=root, label="probe", kind="probe")
    if result.returncode != 0:
        raise _StepFailedError(PROBE_FAILED, result, code="probe_failed")
    version = _ytdlp_version(folder, root)
    runtime_parts.write_marker("venv", root, "ready")
    return version


def _last_line(result: StepResult) -> str | None:
    lines = [line.strip() for line in result.output if line.strip()]
    return lines[-1] if lines else None


def _build_tools(root: Path, npm: str) -> str:
    """Build the `.tools` in `root` with `npm ci` (marker `building` before, `ready` last).

    Returns the version of the Playwright CLI. The two npm files are copied to the folder:
    `npm ci` installs exactly what the lock pins, without running package scripts.
    """
    folder = root / _paths.RUNTIME_PARTS["tools"]
    runtime_parts.write_marker("tools", root, "building")
    _remove_part(folder)
    effects.mkdir(folder)
    for name in _paths.PART_FILES["tools"]:
        source = _paths.data_path(name)
        effects.copy_file(source, folder / source.name)
    env = _install_env(keep=_NPM_SECRETS, npm_config_cache=str(root / NPM_CACHE), npm_config_update_notifier="false")
    result = _step([npm, *_NPM_ARGS], cwd=folder, env=env, label="npm", kind="npm")
    if result.returncode != 0:
        raise _StepFailedError(NPM_FAILED.format(code=result.returncode), result, code="npm_failed")
    cli = _tools_cli(folder)
    if cli is None:
        raise _StepFailedError(TOOLS_PROBE_FAILED, result, code="tools_probe_failed")
    result = _step([str(cli), "--version"], cwd=root, label="playwright", kind="probe")
    version = _last_line(result)
    if result.returncode != 0 or version is None:
        raise _StepFailedError(TOOLS_PROBE_FAILED, result, code="tools_probe_failed")
    runtime_parts.write_marker("tools", root, "ready")
    return version


def _fail(entry: dict, root: Path, exc: _StepFailedError) -> dict:
    """Clean failure: nothing half built is left behind and the marker goes away."""
    part = entry["part"]
    try:
        _remove_part(root / _paths.RUNTIME_PARTS[part])
    finally:
        _clear_marker(part, root)
    entry.update(status="failed", error=exc.message, output_tail=list(exc.result.output))
    logs.event(_log, logging.WARNING, "setup_part_failed", part=part, reason=exc.code, exit=exc.result.returncode)
    _progress(f"failed: {exc.message}")
    return entry


def _log_part(entry: dict, started: float) -> None:
    """`setup_part`: how the part (`venv` or `tools`) ended and how long it took; a failure is logged as WARNING."""
    logs.event(
        _log,
        logging.WARNING if entry["status"] == "failed" else logging.INFO,
        "setup_part",
        part=entry["part"],
        status=entry["status"],
        version=entry.get("version"),
        ms=round((time.monotonic() - started) * 1000),
    )


def _entry(part: str) -> dict:
    target = _paths.runtime_target(part)
    return {
        "part": part,
        "step": PART_STEP[part],
        "status": None,
        "path": str(target.path),
        "source": target.source,
        "sha": _paths.part_sha(part),
        "seconds": 0.0,
        "error": None,
        "output_tail": [],
        "warnings": [],
    }


def _ensure(entry: dict, build) -> dict:
    """Get the part ready (or say why not); called with the lock of the root already taken.

    `build(root)` builds the part and returns the version; it may raise `_SkipError` before
    writing anything (a system prerequisite is missing).
    """
    part = entry["part"]
    root = Path(entry["path"]).parent
    state = _part_state(part, root)
    if state == "ready":
        entry["status"] = "already"
        return entry
    if state == "foreign_ok":
        entry["status"] = "adopted"
        return entry
    if state == "foreign_broken":
        raise _refused("foreign_broken", UsageError(FOREIGN_BROKEN.format(folder=_paths.RUNTIME_PARTS[part])))
    folder = root / _paths.RUNTIME_PARTS[part]
    # lenient(2): a name seen by lexists sits in a searchable folder; a link or file is refused
    if os.path.lexists(folder) and (_is_link(folder) or not folder.is_dir()):
        # Before any step runs: a part built on top of a link is never deleted.
        raise _refused("not_a_folder", UsageError(NOT_A_FOLDER.format(folder=folder.name)))
    warning = _free_space_warning(root)
    if warning:
        entry["warnings"].append(warning)
        _progress(warning)
    try:
        entry["version"] = build(root)
    except _SkipError as exc:
        entry.update(status="skipped", error=exc.message, hint=exc.hint)
        logs.event(_log, logging.INFO, "setup_part_skipped", part=part, reason=exc.code)
        _progress(exc.message)
        return entry
    except _StepFailedError as exc:
        return _fail(entry, root, exc)
    entry["status"] = "installed"
    return entry


class _SkipError(Exception):
    """The part cannot be built here because something from the system is missing; nothing was written.

    `code` is the stable reason for the log (`node_too_old`).
    """

    def __init__(self, message: str, hint: str | None, code: str = "system_missing"):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.code = code


def _ejs_version(folder: Path, root: Path) -> str:
    """Read the version of the EJS distribution in the same Python that pip uses."""
    probe = "from importlib.metadata import version; print(version('yt-dlp-ejs'))"
    argv = [str(_paths.venv_python(folder)), "-I", "-c", probe]
    result = _step(argv, cwd=root, label="ejs-version", kind="probe")
    version = _last_line(result)
    if result.returncode or not version:
        raise _StepFailedError("Could not check the version of yt-dlp-ejs.", result, code="probe_failed")
    return version


def _upgrade(entry: dict) -> dict:
    """`--upgrade ytdlp` under the lock: marker `upgrading`; if it fails, rebuild the pinned venv.

    `status`: `upgraded` (the version changed), `unchanged` (pip finished and the version is the
    same: it was already the newest one or the index did not respond; it comes with a warning) or
    `failed` (with the venv rebuilt at the pinned version, or removed when not even that worked:
    `error` says which).
    """
    root = Path(entry["path"]).parent
    folder = root / _paths.RUNTIME_PARTS["venv"]
    upgrade: dict = {"status": None, "version": None, "previous": None, "error": None, "warnings": []}
    upgrade["output_tail"] = []
    try:
        upgrade["previous"] = entry.get("version") or _ytdlp_version(folder, root)
    except _StepFailedError:
        upgrade["previous"] = None
    try:
        previous_ejs = _ejs_version(folder, root)
    except _StepFailedError:
        previous_ejs = None
    earlier = (_paths.read_marker("venv", root) or {}).get("upgraded")
    runtime_parts.write_marker("venv", root, "upgrading")
    argv = [str(_paths.venv_python(folder)), "-m", "pip", "install", *_PIP_FLAGS, "--upgrade", *_UPGRADE_SPECS]
    try:
        result = _step(argv, cwd=root, label="upgrade", kind="pip")
        if result.returncode != 0:
            code, message = _classify_pip_code(result)
            raise _StepFailedError(message, result, code=code)
        version = _ytdlp_version(folder, root)
        ejs = _ejs_version(folder, root)
    except _StepFailedError as exc:
        upgrade["status"] = "failed"
        upgrade["output_tail"] = list(exc.result.output)
        _progress("the update failed; rebuilding the venv at the pinned version")
        try:
            entry["version"] = _build_venv(root)
            entry["status"] = "installed"
            upgrade["error"] = UPGRADE_FAILED.format(reason=exc.message)
        except _StepFailedError as rebuild:
            _fail(entry, root, rebuild)
            fix = _paths.cli_prefix_text() + " setup"
            upgrade["error"] = UPGRADE_REBUILD_FAILED.format(fix=fix, reason=exc.message, rebuild=rebuild.message)
        _progress(upgrade["error"])
        return upgrade
    entry["version"] = version
    upgrade["version"] = version
    if version == upgrade["previous"] and ejs == previous_ejs:
        runtime_parts.write_marker("venv", root, "ready", {"upgraded": earlier} if earlier else None)
        upgrade["status"] = "unchanged"
        upgrade["warnings"].append(UPGRADE_UNCHANGED.format(version=version))
        _progress(upgrade["warnings"][-1])
        return upgrade
    runtime_parts.write_marker("venv", root, "ready", {"upgraded": {"yt-dlp": version, "yt-dlp-ejs": ejs, "at": now()}})
    upgrade["status"] = "upgraded"
    return upgrade


def ensure_venv(upgrade: bool = False) -> tuple[dict, dict | None]:
    """Entry of the `.venv` for the result of `setup` (and the `upgrade` block, if asked for)."""
    entry = _entry("venv")
    started = time.monotonic()
    pinned = _pinned_key()
    if pinned:
        if upgrade:
            raise _refused("upgrade_pinned", UsageError(UPGRADE_PINNED.format(key=pinned)))
        entry.update(status="pinned", note=PINNED.format(key=pinned))
        _log_part(entry, started)
        return entry, None
    if entry["sha"] is None:
        entry.update(status="skipped", error=readiness.data_fix())
        logs.event(_log, logging.INFO, "setup_part_skipped", part="venv", reason="data_missing")
        _log_part(entry, started)
        return entry, None
    conflict = _paths.runtime_conflict("venv")
    if conflict:
        raise _refused("runtime_conflict", UsageError(conflict))
    upgraded = None
    with _RootLock(Path(entry["path"]).parent):
        _ensure(entry, _build_venv)
        if upgrade:
            if entry["status"] == "adopted":
                raise _refused("upgrade_foreign", UsageError(UPGRADE_FOREIGN))
            if entry["status"] != "failed":
                upgraded = _upgrade(entry)
                logs.event(
                    _log,
                    logging.WARNING if upgraded["status"] == "failed" else logging.INFO,
                    "setup_upgrade",
                    status=upgraded["status"],
                    previous=upgraded["previous"],
                    version=upgraded["version"],
                )
    entry["seconds"] = round(time.monotonic() - started, 1)
    _log_part(entry, started)
    return entry, upgraded


def _node_gate(node: str, npm: str):
    """A `build` that first checks the Node in PATH: below the minimum, it skips the part without writing anything."""

    def build(root: Path) -> str:
        result = _step([node, "--version"], cwd=root, label="node", kind="probe")
        problem = readiness.node_problem(_last_line(result), ran=result.returncode == 0)
        if problem:
            raise _SkipError(problem, system_hint("node"), code="node_too_old")
        return _build_tools(root, npm)

    return build


def ensure_tools() -> dict:
    """Entry of the `.tools` (Playwright CLI) for the result of `setup`."""
    entry = _entry("tools")
    started = time.monotonic()
    if entry["sha"] is None:
        entry.update(status="skipped", error=readiness.data_fix())
        logs.event(_log, logging.INFO, "setup_part_skipped", part="tools", reason="data_missing")
        _log_part(entry, started)
        return entry
    # `which` finds `npm.cmd` on Windows (PATHEXT); its argv is constant (`_NPM_ARGS`).
    npm, node = _paths.which("npm"), _paths.which("node")
    if not npm or not node:
        message = (NPM_MISSING if node else NODE_MISSING).format(major=MIN_NODE_MAJOR)
        entry.update(status="skipped", error=message, hint=system_hint("node"))
        logs.event(
            _log, logging.INFO, "setup_part_skipped", part="tools", reason="npm_missing" if node else "node_missing"
        )
        _log_part(entry, started)
        _progress(message)
        return entry
    conflict = _paths.runtime_conflict("tools")
    if conflict:
        raise _refused("runtime_conflict", UsageError(conflict))
    with _RootLock(Path(entry["path"]).parent):
        _ensure(entry, _node_gate(node, npm))
    entry["seconds"] = round(time.monotonic() - started, 1)
    _log_part(entry, started)
    return entry


def _summary(steps: list[dict], notes: list[str] | tuple[str, ...] = ()) -> dict:
    """Line of the verdict: never "Runtime ready" with a missing step or with an incomplete setup."""
    missing = [entry["id"] for entry in steps if not entry["ok"]]
    total = len(steps)
    if missing:
        line = (
            f"Missing {len(missing)} of {total} runtime items: {', '.join(missing)}. "
            "In `steps`, each one says how to fix it (`commands`, `note` or `hint`)."
        )
    elif notes:
        line = f"Found the runtime items ({total} of {total}), but setup did not finish everything."
    else:
        line = f"Runtime ready: found {total} of {total} items."
    if notes:
        line += " Setup: " + "; ".join(notes) + "."
    return {"line": line, "missing": missing}


def _hold_failed(steps: list[dict], entries: list[dict]) -> None:
    """A part that `setup` tried to build and that failed makes its step fail, even with the executable in PATH."""
    fix = _paths.cli_prefix_text() + " setup"
    for entry in entries:
        if entry["status"] != "failed":
            continue
        step = next(item for item in steps if item["id"] == entry["step"])
        step.update(ok=False, note=entry["error"], commands=[fix])


def _require_supported_python() -> None:
    """Refuse a Python outside 3.11–3.14 before touching the runtime."""
    row = readiness.python_problem()
    if row:
        what, _, advice = row["note"].partition(").")
        raise _refused("python_unsupported", UsageError(f"{what}).{PYTHON_NO_RUNTIME}{advice}"))


def install(upgrade: str | None = None) -> dict:
    """Install the two parts of the runtime and return the `check()` with what was done."""
    _require_supported_python()
    started = time.monotonic()
    _progress("checking the yt-dlp venv")
    venv, upgraded = ensure_venv(upgrade == "ytdlp")
    _progress("checking the Playwright CLI")
    entries = [venv, ensure_tools()]
    result = check()
    _hold_failed(result["steps"], entries)
    notes = [f"{entry['step']}: {entry['status']}" for entry in entries if entry["status"] in ("failed", "skipped")]
    if upgraded is not None and upgraded["status"] == "failed":
        notes.append("yt-dlp upgrade: failed")
    result["summary"] = _summary(result["steps"], notes)
    result["ready"] = not result["summary"]["missing"]
    logs.event(
        _log,
        logging.INFO if result["ready"] else logging.WARNING,
        "setup_done",
        ready=result["ready"],
        venv=venv["status"],
        tools=entries[1]["status"],
        upgrade=upgraded["status"] if upgraded is not None else None,
        missing=len(result["summary"]["missing"]),
        ms=round((time.monotonic() - started) * 1000),
    )
    _progress(result["summary"]["line"])
    ordered = {"ready": result["ready"], "summary": result["summary"], "installed": entries}
    if upgraded is not None:
        ordered["upgrade"] = upgraded
    return {**ordered, "runtime": result["runtime"], "steps": result["steps"]}


def _step_names():
    """(id, executable) in order: the runtime first, then the system in the order of `doctor`."""
    names = [(STEP_IDS.get(name, name), name) for name in readiness.REQUIRED_EXECUTABLES]
    first = sorted((pair for pair in names if pair[0] in RUNTIME_STEPS), key=lambda p: RUNTIME_STEPS.index(p[0]))
    return first + [pair for pair in names if pair[0] not in RUNTIME_STEPS]


def _resolved():
    """By step id: `(absolute executable or None, note of the broken pin or None)`.

    The one of yt-dlp carries a third item: `{"source", "found", "problem"}` of the executable in
    use (`social.ytdlp_in_use`), even when that executable does not count.
    """
    overrides, pin_problems, social, present, problems = readiness.readiness_probe()
    resolved = readiness.doctor_resolved(overrides)
    broken = {_PIN_TOOLS.get(problem["item"]): problem["note"] for problem in pin_problems}
    found: dict[str, tuple] = {
        step: (resolved.get(name) if present.get(name) and name not in broken else None, broken.get(name))
        for step, name in _step_names()
    }
    for step, name in _step_names():
        if name in problems:  # in PATH, but it does not qualify (Node below the minimum)
            found[step] = (*found[step], {"found": resolved.get(name), "problem": problems[name]})
    detail = {"source": social.get("source"), "found": resolved.get("yt-dlp"), "problem": social.get("problem")}
    # The rule of `doctor`: a venv of the runtime with other versions counts even when yt-dlp comes from the PATH.
    if detail["source"] in ("venv", "path") and not detail["problem"]:
        report = venv_check.venv_report()
        if report["status"] == "stale":
            found["ytdlp"] = (None, None)
            detail["problem"] = venv_check.missing_entries(report, readiness.INSTALLER)[0]["note"]
    found["ytdlp"] = (*found["ytdlp"], detail)
    return found


def _data_step():
    missing, unreadable = readiness.data_problems()
    if not missing and not unreadable:
        return {"id": "data", "ok": True, "found": str(_paths.data_root()), "commands": []}
    notes = readiness.data_problem_notes(missing, unreadable)
    if missing:
        notes = [*notes, readiness.data_fix().removesuffix(".")]
    return {
        "id": "data",
        "ok": False,
        "found": None,
        "commands": readiness.data_commands() if missing else [],
        "note": ". ".join(notes) + ("." if missing else ""),
    }


def _system_fix(name, problem):
    """How to install a system tool that is missing, or that is there and does not qualify."""
    return {"note": problem or readiness.SYSTEM_TOOLS, "hint": system_hint(name)}


def _blocked_steps(steps: list[dict]) -> list[dict]:
    """`steps` with the rows that `doctor` also puts in `summary.missing`, for what stops every other command.

    A Python that `setup` refuses comes first: nothing else can be built with it. A profile that cannot be used is last.
    """

    def step(name: str, found: str | None, row: dict) -> dict:
        return {"id": name, "ok": False, "found": found, "commands": [row["fix"]], "note": row["note"]}

    python = readiness.python_problem()
    first = [step("python", sys.executable, python)] if python else []
    return [*first, *steps, *(step("profile", None, row) for row in profile.doctor_problems(profile.current()))]


def check() -> dict:
    """What is missing in the runtime of this installation and how to fix it; it installs nothing."""
    found = _resolved()
    if _paths.origin() != "checkout" and (_paths.part_sha("venv") is None or _paths.part_sha("tools") is None):
        # Without requirements.txt/package-lock.json there is nothing to install: only a reinstall puts them back.
        fix, fix_note = _paths.REINSTALL_COMMAND, _paths.REINSTALL_HINT + "."
    else:
        fix, fix_note = _paths.cli_prefix_text() + " setup", None
    steps = []
    for step, name in _step_names():
        path, pin_note, *extra = found.get(step, (None, None))
        detail = extra[0] if extra else {}
        shown = path or detail.get("found")
        entry: dict = {"id": step, "ok": path is not None, "found": str(Path(shown)) if shown else None}
        if "source" in detail:
            entry["source"] = detail["source"]
        if pin_note:
            entry["commands"] = []
            entry["note"] = pin_note
        elif step in RUNTIME_STEPS:
            entry["commands"] = [] if path else [fix]
            if not path and fix_note:
                entry["note"] = fix_note
            if detail.get("problem"):
                entry["note"] = detail["problem"]
                if os.environ.get("GB_VENV_PATH"):
                    entry["commands"] = []
            elif path and detail.get("source") == "path":
                entry["note"] = YTDLP_FROM_PATH
        else:
            entry["commands"] = []
            entry.update({} if path else _system_fix(name, detail.get("problem")))
        steps.append(entry)
    steps.append(_data_step())
    steps = _blocked_steps(steps)
    summary = _summary(steps)
    return {
        "ready": not summary["missing"],
        "summary": summary,
        "runtime": _paths.runtime_info(),
        "steps": steps,
    }


def _io_problem(exc: OSError) -> str:
    return "sem_permissao" if isinstance(exc, PermissionError) else "ilegivel"


def _folder_state(path: Path) -> tuple[bool | None, str | None]:
    """(`exists`, `problem`) of a folder for the diagnosis: `None` and the reason when it cannot
    be seen (`sem_permissao`, or `ilegivel` for another I/O error), never "it does not exist".

    A folder that exists but does not open (no read or no search permission) also has a `problem`:
    what is inside it (the Python of the `.venv`, the `playwright-cli`) cannot be checked."""
    try:
        exists = _paths.strict_is_dir(path)
    except OSError as exc:
        return None, _io_problem(exc)
    # `os.access` uses the real uid and, on Windows, only the read-only attribute: there it always passes.
    if exists and not os.access(path, os.R_OK | os.X_OK):
        return True, "sem_permissao"
    return exists, None


_IN_USE_UNKNOWN = {"path": None, "source": None, "executable": None}


def _in_use(part: str) -> dict:
    """The executable that getbrolls uses now for the part, by the same rule as every command and `doctor`.

    `path` is the folder of the runtime it came from: `None` with a pin (`env`) or with the one of the `PATH` (`path`).
    A broken pin raises `ValueError`, which `_where_safe` turns into `error`."""
    if part == "venv":
        from .social import ytdlp_in_use

        found, (executable, source) = _paths.venv_dir(), ytdlp_in_use()
        if source == "venv":
            pinned = venv_override()
            found, source = (
                (found, found.source) if pinned is None else (_paths.RuntimePart(pinned, ""), "GB_VENV_PATH")
            )
    else:
        found, (executable, source) = _paths.tools_dir(), readiness.playwright_in_use()
    if executable is None:
        return {"path": str(found.path), "source": found.source, "executable": None}
    return {
        "path": None if source in ("env", "path") else str(found.path),
        "source": source,
        "executable": str(executable),
    }


def _where_part(part: str) -> dict:
    target = _paths.runtime_target(part)
    root = target.path.parent
    marker = _paths.read_marker(part, root)
    exists, problem = _folder_state(target.path)
    # With a `problem`, `managed` and `in_use` cannot be known: 3.11–3.13 would raise the EACCES
    # in there, and 3.14 would say "not ready". Both answer the same: `None`, and the reason.
    managed, in_use = None, _IN_USE_UNKNOWN
    if problem is None:
        try:
            managed, in_use = _paths.part_ready(part, root), _in_use(part)
        except OSError as exc:
            managed, in_use, problem = None, _IN_USE_UNKNOWN, _io_problem(exc)
    return {
        "path": str(target.path),
        "root": str(root),
        "source": target.source,
        "sha": _paths.part_sha(part),
        "exists": exists,
        "problem": problem,
        "marker": marker.get("status") if marker is not None else None,
        "managed": managed,
        "conflict": _paths.runtime_conflict(part),
        "in_use": dict(in_use),
    }


def _where_safe(part: str) -> dict:
    try:
        return _where_part(part)
    except (OSError, ValueError) as exc:  # `DataRootError`/`UsageError` inherit from ValueError
        return {"error": str(exc)}


def where(part: str = "all") -> dict:
    """Where each part of the runtime is (and which one is in use), as JSON; only reads, never raises.

    `path` is where `setup` installs; `in_use` is what getbrolls uses now (it can be a pin, the `PATH` or
    the folder of the checkout while the shared one is not ready). `app_log` is where the app log of the
    installation is written (the file only exists after the first command that changes the installation).
    There is no `ready` key: it exits 0, except for a usage error of the `.env` (`--env-file`/`GB_ENV_FILE` that
    does not exist, a refused line), which the CLI reads before any command and which exits 2.
    """
    if part != "all":
        return {"part": part, **_where_safe(part)}
    return {
        "gb_home": str(_paths.gb_home()),
        "app_log": str(logs.home_log_path()),
        "explicit": bool(os.environ.get("GB_RUNTIME_DIR")),
        **{name: _where_safe(name) for name in _paths.RUNTIME_PARTS},
    }


def run(args) -> dict:
    """`setup --check` only checks; `--where` only shows folders; `setup` installs; `--upgrade ytdlp` updates too."""
    if getattr(args, "check", False):
        return check()
    if getattr(args, "where", None):
        return where(args.where)
    return install(upgrade=getattr(args, "upgrade", None))
