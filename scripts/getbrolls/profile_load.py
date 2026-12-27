"""Profile `getbrolls.toml`, the base: types, reading with the security refusals, `load`, discovery and `requires`.

Trusting it (`profile_trust`) and applying it (`profile_apply`) are in the modules above; the `profile` module joins
the three and holds the documentation of the profile.
"""

from __future__ import annotations

import difflib
import hashlib
import os
import re
import stat
import tomllib
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING

from . import __version__, _paths, labels, logs
from .errors import DataRootError, PrerequisiteError, UsageError

if TYPE_CHECKING:
    from collections.abc import Mapping

_log = logs.get("profile")

TRUST_FILE = "trusted-profiles.json"
PROFILE_NAME = "getbrolls.toml"
MAX_BYTES = 64 * 1024
MAX_DEPTH = 64
FIELDS: dict[str, str] = {
    "home": "GB_HOME",
    "cache_dir": "GB_CACHE_DIR",
    "runtime_dir": "GB_RUNTIME_DIR",
    "plugins": "GB_PLUGINS",
    "tools.ffmpeg": "GB_FFMPEG_PATH",
    "tools.ffprobe": "GB_FFPROBE_PATH",
    "tools.ytdlp": "GB_YTDLP_PATH",
    "tools.venv": "GB_VENV_PATH",
}
TOP_LEVEL = ("schema_version", "requires", "home", "cache_dir", "runtime_dir", "plugins", "marketplaces", "tools")
TOOLS = ("ffmpeg", "ffprobe", "ytdlp", "venv")
DIR_FIELDS = ("home", "cache_dir", "runtime_dir")
# Commands that report the profile's problem instead of failing (a trusted profile applies in them just the same).
# `setup` is only tolerant when it only checks (`--check`) or only answers where the runtime is (`--where`):
# installing requires a profile without problems.
TOLERANT_COMMANDS = ("doctor", "profile", "capabilities")
TOLERANT_SETUP_FLAGS = ("check", "where")
# Trust values with which the profile applies (it is applied and passed to the children).
APPLIED_TRUST = ("env", "inside_home", "trusted")
# Same format as the marketplace names of the core (`sdk/marketplace`).
MARKETPLACE_RE = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,62}[a-z0-9])?")

_UNTRUSTED = (
    "The getbrolls.toml of this workspace is not trusted yet: it can pin executables and folders. "
    "Review it with `{show}` and trust it with `{trust}` (or ignore it with `--profile off`)."
)
_CHANGED = "getbrolls.toml changed after `profile --action trust`. Review it with `{show}` and trust it again."
_REQUIRES = (
    "This workspace asks for getbrolls {spec} (getbrolls.toml); this installation is {version}. "
    "Use a compatible installation or adjust `requires`."
)
_NOT_TRUSTED = {"untrusted": _UNTRUSTED, "changed": _CHANGED}
# Files and folders of `GB_HOME` that, with the profile's `home`, go through the same refusals as the toml itself.
# `plugins.json` says which plugins run and `marketplaces.json` says where they come from. `marketplaces/` is the cache
# of the indexes: a link there would take the reading and the `remove` outside.
HOME_FILES = (".env", "plugins.json", "marketplaces.json")
HOME_FOLDERS = ("marketplaces",)
_JUNCTION_TAG = 0xA0000003  # `stat.IO_REPARSE_TAG_MOUNT_POINT`, which `stat` only has on Windows


def trust_message(state: str, path: Path | None) -> str | None:
    """What to do with the profile `path`, whose trust is `state`, with the commands that run; `None` when it applies.

    The commands name the file: the search starts in another folder when they run in another one."""
    text = _NOT_TRUSTED.get(state)
    if text is None:
        return None
    where = () if path is None else ("--path", str(path))
    if path is not None:
        labels.note_command_file(path)
    show, trust = (_paths.cli_hint("profile", "--action", action, *where) for action in ("show", "trust"))
    return text.format(show=show, trust=trust)


class ProfileRefusedError(UsageError):
    """The profile does not apply to this command; `reason` says why (`untrusted`, `changed` or `invalid`)."""

    def __init__(self, message: str, reason: str):
        super().__init__(message, reason=reason)


def _refused(action: str, reason: str, exc: Exception) -> Exception:
    """Record the refusal (`profile_refused`: action, reason and `error_code`) and return `exc` to be raised.

    Never the profile's path or its text: only the reason and the code. The `UsageError` carries the reason with it:
    refused before the log (a file in the profile's `GB_HOME`), it is the `reason` of `command_refused`.
    """
    if isinstance(exc, UsageError) and exc.reason is None:
        exc.reason = reason
    return logs.refusal(_log, "profile_refused", exc, action=action, reason=reason)


@dataclass(frozen=True)
class Profile:
    """A valid getbrolls.toml, already translated to `GB_*` keys."""

    path: Path  # resolved absolute path of the file
    sha256: str  # of the exact bytes that were read
    values: dict[str, str]  # GB key → final value (absolute folders; plugins "a,b" or "off")
    requires: str | None
    plugins: tuple[str, ...] | None = None  # None: the profile says nothing about plugins
    marketplaces: tuple[str, ...] | None = None  # None: the profile does not restrict marketplaces


@dataclass(frozen=True)
class Located:
    """Where the profile was (or was not) found."""

    path: Path | None
    source: str | None  # "flag" | "GB_PROFILE" | "project" | "cwd" | None
    disabled: bool  # --profile off / GB_PROFILE=off
    searched: tuple[Path, ...]


@dataclass
class Active:  # pylint: disable=too-many-instance-attributes
    """State of the profile in this run, for `doctor` and `profile --action show`."""

    located: Located
    profile: Profile | None
    trust: str  # "env" | "inside_home" | "trusted" | "untrusted" | "changed" | "disabled" | "none" | "invalid"
    error: str | None  # message of the invalid profile
    requires_problem: str | None
    pre_home: Path  # GB_HOME from before the profile (where trusted-profiles.json lives)
    applied: dict[str, str]  # GB key → value that this profile put in the environment


# GB_HOME from before the profile changed it (`profile_trust` finds the store through it).
_PRE_HOME: list[Path] = []


# --- reading -------------------------------------------------------------------------


def _absolute(value: str | Path) -> Path:
    """Absolute, normalized path, without following links (the `abspath` of pathlib)."""
    return Path(os.path.normpath(Path(value).absolute()))


def _check_owner(opened: os.stat_result, label: str, *, folder: bool = False) -> None:
    """On POSIX: the file (or the folder) belongs to the current user and nobody else can write to it."""
    if folder and not stat.S_ISDIR(opened.st_mode):
        raise _refused("read", "not_folder", UsageError(f"{label} is not a folder."))
    if not folder and not stat.S_ISREG(opened.st_mode):
        raise _refused("read", "not_regular", UsageError(f"{label} is not a regular file."))
    if os.name == "nt":
        return
    if opened.st_uid != os.getuid():
        raise _refused(
            "read",
            "other_owner",
            UsageError(f"{label} belongs to another user; only what your own user owns is accepted."),
        )
    if opened.st_mode & (stat.S_IWGRP | stat.S_IWOTH):
        raise _refused(
            "read", "group_writable", UsageError(f"{label} can be written by other users; run `chmod go-w` on it.")
        )


def _read_guarded(path: Path, label: str, *, missing_ok: bool = False) -> bytes | None:
    """Bytes of a sensitive configuration file, with the security refusals.

    It refuses a symbolic link (lstat + `O_NOFOLLOW` where it exists), anything that is not a regular file and, on
    POSIX, a file with another owner or writable by group/others.
    """
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        if missing_ok:
            return None
        raise _refused("read", "missing", UsageError(f"{label} does not exist. Check the path.")) from None
    except OSError as exc:
        raise _refused("read", "unreadable", UsageError(f"Could not read {label}: {exc.strerror}.")) from None
    if stat.S_ISLNK(info.st_mode):
        raise _refused(
            "read",
            "link",
            UsageError(f"{label} is a symbolic link; use the real file in place of the link."),
        )
    if stat.S_ISDIR(info.st_mode):  # before the open: there is no file to read from a folder, and Windows denies it
        raise _refused("read", "not_regular", UsageError(f"{label} is not a regular file."))
    flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0)
    try:
        fd = os.open(path, flags)
    except OSError as exc:
        raise _refused("read", "unreadable", UsageError(f"Could not read {label}: {exc.strerror}.")) from None
    with os.fdopen(fd, "rb") as stream:
        _check_owner(os.fstat(stream.fileno()), label)
        data = stream.read(MAX_BYTES + 1)
    if len(data) > MAX_BYTES:
        raise _refused(
            "read",
            "too_big",
            UsageError(f"{label} is over the limit of {MAX_BYTES // 1024} KiB; a profile is a small file."),
        )
    return data


def _guard_file(path: Path, label: str, *, folder: bool = False) -> None:
    """The refusals of `_read_guarded` (link, not regular, owner, writable) without reading the file or folder."""
    try:
        info = os.lstat(path)
    except FileNotFoundError:
        return
    except OSError as exc:
        raise _refused("read", "unreadable", UsageError(f"Could not read {label}: {exc.strerror}.")) from None
    # On Windows, `lstat` shows a junction as a folder, but it leads to another path, like a link.
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_reparse_tag", 0) == _JUNCTION_TAG:
        what = "link (or a junction); use the real folder" if folder else "symbolic link; use the real file"
        raise _refused("read", "link", UsageError(f"{label} is a {what} in place of the link."))
    _check_owner(info, label, folder=folder)


def check_home_files(home: Path | None = None) -> None:
    """With the profile's `GB_HOME`, `HOME_FILES` and `HOME_FOLDERS` go through the toml's refusals.

    Without the profile's `home` it does nothing: the `GB_HOME` of the environment or the default belongs to the
    person.
    """
    if not _paths.from_profile("GB_HOME"):
        return
    home = _paths.gb_home() if home is None else home
    for name in (*HOME_FILES, *HOME_FOLDERS):
        _guard_file(home / name, f"{name} in the GB_HOME of the profile", folder=name in HOME_FOLDERS)


def _suggest(key: str, options: tuple[str, ...]) -> str:
    close = difflib.get_close_matches(key, options, n=1)
    return f" Did you mean `{close[0]}`?" if close else " Accepted: " + ", ".join(options) + "."


def _dir_value(field: str, value: object, folder: Path) -> str:
    if not isinstance(value, str) or not value.strip() or "\0" in value:
        raise UsageError(f"{field} must be a path (non-empty text) in getbrolls.toml.")
    if value.startswith("~"):
        raise UsageError(f"{field} does not expand `~`; use an absolute path or a path relative to getbrolls.toml.")
    return os.path.normpath(folder / value)


def _tool_value(name: str, value: object) -> str:
    if not isinstance(value, str) or not value or "\0" in value or not Path(value).is_absolute():
        raise UsageError(f"tools.{name} must be an absolute path.")
    return value


def _id_list(field: str, value: object, pattern: re.Pattern[str], hint: str) -> tuple[str, ...]:
    if not isinstance(value, list) or not all(isinstance(item, str) and pattern.fullmatch(item) for item in value):
        raise UsageError(hint)
    if len(set(value)) != len(value):
        raise UsageError(f"{field} has repeated ids in getbrolls.toml.")
    return tuple(value)


def _requires_value(value: object) -> str:
    from .sdk.manifest import ManifestError, satisfies  # late import: the sdk loads the whole contract

    message = (
        f"requires is not valid in getbrolls.toml: {value!r}; use clauses such as "
        '">=2.6,<3" or "==2.6.0" (`==2.6` only matches 2.6.0).'
    )
    if not isinstance(value, str):
        raise UsageError(message)
    try:
        satisfies("0", value)
    except ManifestError:
        raise UsageError(message) from None
    return value


def _check_keys(data: dict, tools: object) -> None:
    for key in data:
        if key not in TOP_LEVEL:
            raise UsageError(f"getbrolls.toml: unknown field `{key}`." + _suggest(key, TOP_LEVEL))
    if not isinstance(tools, dict):
        raise UsageError("tools in getbrolls.toml must be a table (`[tools]`).")
    for key in tools:
        if key not in TOOLS:
            raise UsageError(f"getbrolls.toml: unknown tool `tools.{key}`." + _suggest(key, TOOLS))
    if "schema_version" not in data:
        return  # missing means 1: the getbrolls.toml from before the field
    supported = _toml_version()
    version = data["schema_version"]
    if type(version) is not int or version != supported:
        raise UsageError(f"schema_version in getbrolls.toml must be {supported}.")


def _schema_version(name: str) -> int:
    from .sdk import schemas  # late import: the sdk loads the whole contract

    return schemas.version(name)


def _toml_version() -> int:
    """The version of getbrolls.toml, read from the schema; without the data folder, the check cannot be done.

    A profile that declares `schema_version` without the data folder becomes an invalid profile (refused in a strict
    command, reported in a tolerant one): `doctor` still reaches the report and points to the reinstall.
    """
    try:
        return _schema_version("profile_toml")
    except DataRootError as exc:
        raise UsageError(f"Could not check the schema_version of getbrolls.toml: {exc}") from None


def _check_schema(data: dict) -> None:
    """Check getbrolls.toml against the published schema, after the checks in the code."""
    from .sdk import jsonschema, schemas  # late import: the sdk loads the whole contract

    try:
        schema = schemas.load("profile_toml")
    except DataRootError:
        return  # without the data folder, the checks in the code above are the authority
    problems = jsonschema.errors(data, schema)
    if problems:
        raise UsageError("getbrolls.toml does not match the format: " + "; ".join(problems[:3]) + ".")


def load(path: Path) -> Profile:
    """Read and validate getbrolls.toml; a content error is `UsageError`, without an absolute path.

    Relative folders resolve against the folder of the located path (not the folder of the target of a directory
    link), with `normpath`, without `expanduser` and without `resolve`.
    """
    located = _absolute(path)
    raw = _read_guarded(located, PROFILE_NAME) or b""  # without missing_ok, a missing file has already raised
    try:
        data = tomllib.loads(raw.decode("utf-8-sig"))  # with or without the BOM of old Windows editors
    except UnicodeDecodeError:
        raise UsageError("getbrolls.toml is not in UTF-8.") from None
    except tomllib.TOMLDecodeError as exc:
        raise UsageError(f"getbrolls.toml is not valid: {exc}.") from None
    tools = data.get("tools", {})
    _check_keys(data, tools)
    folder = located.parent
    values: dict[str, str] = {}
    for field in DIR_FIELDS:
        if field in data:
            values[FIELDS[field]] = _dir_value(field, data[field], folder)
    for name in TOOLS:
        if name in tools:
            values[FIELDS[f"tools.{name}"]] = _tool_value(name, tools[name])
    plugins = None
    if "plugins" in data:
        from .sdk.contracts import NAME_RE  # late import: the sdk loads the whole contract

        plugins = _id_list("plugins", data["plugins"], NAME_RE, "plugins must be a list of ids (use [] for none).")
        values["GB_PLUGINS"] = ",".join(plugins) or "off"
    marketplaces = None
    if "marketplaces" in data:
        hint = "marketplaces must be a list of marketplace names (use [] for none)."
        marketplaces = _id_list("marketplaces", data["marketplaces"], MARKETPLACE_RE, hint)
    requires = _requires_value(data["requires"]) if "requires" in data else None
    _check_schema(data)
    return Profile(
        path=located.resolve(),
        sha256=hashlib.sha256(raw).hexdigest(),
        values=values,
        requires=requires,
        plugins=plugins,
        marketplaces=marketplaces,
    )


# --- discovery -----------------------------------------------------------------------


def _is_candidate(path: Path) -> bool:
    """Regular file or link with the profile's name; a folder with that name does not count.

    The link is included so that `load` refuses it with the right message, instead of the search going on and silently
    finding another profile.
    """
    try:
        mode = os.lstat(path).st_mode
    # lenient: every folder above a reachable start is searchable, so lstat cannot hit EACCES
    except OSError:
        return False
    return stat.S_ISREG(mode) or stat.S_ISLNK(mode)


def _explicit(value: str, source: str) -> Located:
    if value.strip().lower() == "off":
        return Located(None, source, True, ())
    path = _absolute(value)
    if not _is_candidate(path):
        if source == "flag":
            missing = "The file given in --profile does not exist. Check the path."
        else:
            missing = "GB_PROFILE points to a file that does not exist. Check the path or remove the variable."
        raise UsageError(_paths.not_a_file(path, "--profile" if source == "flag" else "GB_PROFILE") or missing)
    return Located(path, source, False, (path,))


def _start(folder: Path) -> Path:
    folder = _absolute(folder)
    for candidate in (folder, *folder.parents):
        # lenient: search start: walks up to the nearest folder it can see
        if candidate.is_dir():
            return candidate.resolve()
    return folder


def locate(
    project: str | None,
    flag: str | None,
    *,
    cwd: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Located:
    """Flag, then `GB_PROFILE`, then upward from the project and, last, from the current folder.

    `off` (in the flag or in the variable) turns the profile off. An explicit path that does not exist is
    `UsageError`. The search starts from the existing folder closest to the project, resolved.
    """
    environ = os.environ if environ is None else environ
    if flag:
        return _explicit(flag, "flag")
    variable = environ.get("GB_PROFILE")
    if variable:
        return _explicit(variable, "GB_PROFILE")
    searched: list[Path] = []
    seen: set[Path] = set()
    starts = [(Path(project), "project")] if project else []
    starts.append((cwd if cwd is not None else Path.cwd(), "cwd"))
    for start, source in starts:
        folder = _start(start)
        for depth, here in enumerate((folder, *folder.parents)):
            if depth >= MAX_DEPTH or here in seen:
                break
            seen.add(here)
            candidate = here / PROFILE_NAME
            searched.append(candidate)
            if _is_candidate(candidate):
                return Located(candidate, source, False, tuple(searched))
    return Located(None, None, False, tuple(searched))


# --- requires ------------------------------------------------------------------------


def requires_problem(profile: Profile, version: str = __version__) -> str | None:
    """Why this installation does not meet the profile's `requires`, or `None`.

    It uses the grammar of the plugins' `requires_getbrolls`; the installed version goes in with only its numeric
    prefix (`2.6.0rc1` counts as 2.6.0). A short version is completed with zeros: `==2.6` only matches 2.6.0.
    """
    if profile.requires is None:
        return None
    from .sdk.manifest import satisfies  # late import: the sdk loads the whole contract
    from .sdk.requirements import leading_version

    if satisfies(leading_version(version.strip()), profile.requires):
        return None
    return _REQUIRES.format(spec=profile.requires, version=version)


def check_requires(profile: Profile, version: str = __version__) -> None:
    """`PrerequisiteError` (exit 4) when the profile's `requires` is not met."""
    problem = requires_problem(profile, version)
    if problem:
        raise PrerequisiteError(problem)
