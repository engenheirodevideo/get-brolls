"""The `getbrolls.toml` profile, trust: the `trusted-profiles.json` store, `trust` and `untrust`."""

from __future__ import annotations

import json
import logging
import os
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import TYPE_CHECKING

from . import _paths, effects, json_read, labels, logs
from .errors import DataRootError, LockedError, UsageError
from .profile_load import (
    _PRE_HOME,
    DIR_FIELDS,
    FIELDS,
    MAX_BYTES,
    PROFILE_NAME,
    TRUST_FILE,
    Located,
    Profile,
    _read_guarded,
    _refused,
    _schema_version,
    load,
)

if TYPE_CHECKING:
    from collections.abc import Mapping

_log = logs.get("profile")

LOCK_TIMEOUT_S = 10.0
_INSIDE_FOLDER = (
    "`{field}` is inside the folder of getbrolls.toml ({value}): anyone who can write to that folder (a "
    "shared repository, for example) can leave a `.env`, a `plugins.json` or a runtime there, and the sha of the "
    "profile does not cover them. Prefer a folder outside the repository; with `home` from the profile, the `.env`, "
    "the `plugins.json` and the `marketplaces.json` in there only count if they are yours and other users cannot write "
    "to them."
)
_UNKNOWN_PLUGINS = (
    "`plugins` names ids that are not installed in {folder}: {ids}. They have no effect until they are "
    "installed and enabled."
)


def _inside(value: str, folder: Path) -> bool:
    target = os.path.normcase(os.path.realpath(value))
    base = os.path.normcase(os.path.realpath(folder))
    try:
        return os.path.commonpath([target, base]) == base
    except ValueError:  # different drives on Windows
        return False


def _installed_plugins(home: Path) -> set[str]:
    try:
        # lenient: inside try/except OSError, which 3.11 also reaches: no installed plugins
        return {child.name for child in (home / "plugins").iterdir() if child.is_dir()}
    except OSError:
        return set()


def trust_warnings(loaded: Profile) -> list[str]:
    """Warnings of the trust preview: folders inside the toml's own folder and unknown plugins."""
    warnings = []
    folder = loaded.path.parent
    here = ((folder, "<folder of getbrolls.toml>"),)
    for field in DIR_FIELDS:
        value = loaded.values.get(FIELDS[field])
        if value is not None and _inside(value, folder):
            warnings.append(_INSIDE_FOLDER.format(field=field, value=labels.shown(value, extra=here)))
    if loaded.plugins:
        home = Path(loaded.values["GB_HOME"]) if "GB_HOME" in loaded.values else trust_home()
        unknown = [item for item in loaded.plugins if item not in _installed_plugins(home)]
        if unknown:
            warnings.append(
                _UNKNOWN_PLUGINS.format(folder=labels.shown(home / "plugins", extra=here), ids=", ".join(unknown))
            )
    return warnings


# --- trust ---------------------------------------------------------------------------


def _key(path: Path) -> str:
    return os.path.normcase(str(Path(path).resolve()))


def _home_from(environ: Mapping[str, str]) -> Path:
    """`GB_HOME` from `environ`, as `_paths.gb_home()` reads the one of the process: a raw `~` is the home folder."""
    if environ is os.environ:
        return _paths.gb_home()
    return Path(environ.get("GB_HOME") or Path.home() / ".getbrolls").expanduser()


def trust_home(environ: Mapping[str, str] | None = None) -> Path:
    """`GB_HOME` from before the profile: where `trusted-profiles.json` lives.

    If the active profile changed `GB_HOME`, the one from before it counts: the `home` chosen by the
    profile itself never decides whether the profile is trusted.
    """
    environ = os.environ if environ is None else environ
    applied_home = _paths.profile_env().get("GB_HOME")
    if _PRE_HOME and applied_home is not None and environ.get("GB_HOME") == applied_home:
        return _PRE_HOME[0]
    return _home_from(environ)


def _store_schema() -> tuple[int, dict] | None:
    """(version, schema) of trusted-profiles.json; `None` without the getbrolls data folder."""
    from .sdk import schemas  # late import: the sdk loads the whole contract

    try:
        return schemas.version("trusted_profiles"), schemas.load("trusted_profiles")
    except DataRootError:
        return None


def read_store(home: Path) -> dict:
    """`{"schema_version": N, "profiles": {key: {"sha256", "trusted_at"}}}`; missing = empty.

    Strict: a missing version, a version other than the schema's or a document that does not match the schema is
    `store_corrupt`. Without the data folder (`DataRootError`) there is no version to compare: the read checks only
    the shape and returns the store without any profile (`schema_version` `None`), the safe side. No profile is
    trusted through it, and `doctor` gets to its report. Writing requires the version (`_update_store`).
    """
    contract = _store_schema()
    supported = contract[0] if contract is not None else None
    raw = _read_guarded(Path(home) / TRUST_FILE, TRUST_FILE, missing_ok=True)
    if raw is None:
        return {"schema_version": supported, "profiles": {}}
    invalid = UsageError(f"{TRUST_FILE} is corrupted; delete the file and trust the profiles again.")
    try:
        data = json_read.loads(raw, max_bytes=MAX_BYTES)
    except json_read.JsonReadError:
        raise _refused("store", "store_corrupt", invalid) from None
    if not isinstance(data, dict) or (contract is not None and not _store_matches(data, *contract)):
        raise _refused("store", "store_corrupt", invalid)
    profiles = data.get("profiles")
    if not isinstance(profiles, dict):
        raise _refused("store", "store_corrupt", invalid)
    for entry in profiles.values():
        if not isinstance(entry, dict) or not isinstance(entry.get("sha256"), str):
            raise _refused("store", "store_corrupt", invalid)
    return {"schema_version": supported, "profiles": profiles if contract is not None else {}}


def _store_matches(data: dict, supported: int, schema: dict) -> bool:
    """The recorded version is the schema's (an integer, not `True`) and the document matches the schema."""
    from .sdk import jsonschema  # late import: the sdk loads the whole contract

    version = data.get("schema_version")
    return type(version) is int and version == supported and not jsonschema.errors(data, schema)


def trust_state(
    profile: Profile,
    located: Located,
    home: Path,
    *,
    environ: Mapping[str, str] | None = None,
) -> str:
    """`env`, `inside_home`, `trusted`, `changed` or `untrusted` (see the top of `profile`)."""
    environ = os.environ if environ is None else environ
    if located.source == "GB_PROFILE":
        expected = environ.get("GB_PROFILE_SHA256")
        return "changed" if expected and expected != profile.sha256 else "env"
    if _key(profile.path) == _key(Path(home) / PROFILE_NAME):
        return "inside_home"
    entry = read_store(home)["profiles"].get(_key(profile.path))
    if entry is None:
        return "untrusted"
    return "trusted" if entry["sha256"] == profile.sha256 else "changed"


def _target(path: Path | None, located: Located, action: str) -> Path:
    """The getbrolls.toml of `action` (`trust` or `untrust`): the one given, or the one that the search found."""
    target = path if path is not None else located.path
    if target is None:
        raise _refused(action, "no_profile", UsageError("No getbrolls.toml was found; give the file with `--profile`."))
    return Path(target)


def _write_store(home: Path, data: dict) -> None:
    """Write atomically (temporary file + `os.replace`), 0600; the folders it creates are 0700.

    The version written is always the schema's, never the one that came in `data`."""
    data = {"schema_version": _schema_version("trusted_profiles"), "profiles": data["profiles"]}
    effects.mkdir(home, parents=True, exist_ok=True, mode=0o700)
    with effects.op("fs.write", home / TRUST_FILE):
        fd, tmp = tempfile.mkstemp(prefix=f".{TRUST_FILE}.", dir=home)
        try:
            with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as stream:
                effects.make_private(tmp)  # inside: Ctrl-C during the wait closes the file and removes it
                json.dump(data, stream, ensure_ascii=False, indent=2, sort_keys=True)
                stream.write("\n")
            Path(tmp).chmod(0o600)
            Path(tmp).replace(home / TRUST_FILE)
        except BaseException:
            Path(tmp).unlink(missing_ok=True)
            raise


def _update_store(home: Path, change) -> bool:
    """Read, change and write the store under the OS lock (flock/msvcrt); return what `change` says.

    The kernel releases the lock if the process dies. A process that waits gives up after
    `LOCK_TIMEOUT_S`, with an error that says to try again.
    """
    from . import runtime  # late import: the runtime brings in logs/http, which the profile does not need

    # Writing requires the schema version: without the data folder it stops here (`DataRootError`), before it reads
    # a store that the read without data would return empty and before it writes that over the existing one.
    _schema_version("trusted_profiles")
    effects.mkdir(home, parents=True, exist_ok=True, mode=0o700)
    lock_path = home / f"{TRUST_FILE}.lock"
    # effect-exempt: lock file of trusted-profiles.json; a lock that stays busy already logs lock_busy
    with lock_path.open("a+", encoding="utf-8", newline="\n") as lock:
        started = time.monotonic()
        deadline = started + LOCK_TIMEOUT_S
        while True:
            try:
                runtime._acquire_lock(lock)  # pylint: disable=protected-access
                break
            except BlockingIOError:
                if time.monotonic() >= deadline:
                    busy = LockedError(f"Another process is writing {TRUST_FILE}. Try again.")
                    raise runtime.lock_busy(lock_path.name, started, busy) from None
                time.sleep(0.05)
        try:
            data = read_store(home)
            changed = change(data["profiles"])
            if changed:
                _write_store(home, data)
            return changed
        finally:
            runtime._release_lock(lock)  # pylint: disable=protected-access


def trust(path: Path | None, *, located: Located, yes: bool, expect: str | None) -> dict:
    """Trust the profile in two steps: a preview with the sha, then `--yes --expect <sha>`."""
    loaded = load(_target(path, located, "trust"))
    result = {
        "path": str(loaded.path),
        "sha256": loaded.sha256,
        "requires": loaded.requires,
        "would_set": dict(loaded.values),
        "warnings": trust_warnings(loaded),
    }
    if not yes:
        logs.event(
            _log,
            logging.INFO,
            "profile_trust_preview",
            sha256=loaded.sha256[:12],
            requires=loaded.requires is not None,
            would_set=len(loaded.values),
            warnings=len(result["warnings"]),
        )
        command = " ".join(
            (
                _paths.cli_prefix_text(),
                "profile",
                "--action",
                "trust",
                "--path",
                _paths.quote_arg(str(loaded.path)),
                "--yes",
                "--expect",
                loaded.sha256,
            )
        )
        return {**result, "trusted": False, "confirm": {"command": command}}
    if not expect:
        raise _refused(
            "trust",
            "expect_missing",
            UsageError("`profile --action trust --yes` needs `--expect SHA256` from the preview."),
        )
    if expect != loaded.sha256:
        raise _refused(
            "trust",
            "expect_mismatch",
            UsageError("getbrolls.toml changed after the preview. Run `profile --action trust` again and check it."),
        )
    home = trust_home()
    entry = {"sha256": loaded.sha256, "trusted_at": datetime.now(UTC).isoformat()}

    def add(profiles: dict) -> bool:
        profiles[_key(loaded.path)] = entry
        return True

    _update_store(home, add)
    logs.event(_log, logging.INFO, "profile_trusted", sha256=loaded.sha256[:12], requires=loaded.requires is not None)
    return {**result, "trusted": True}


def untrust(path: Path | None, *, located: Located) -> dict:
    """Take the profile out of the store; the file no longer has to be valid."""
    target = _target(path, located, "untrust")
    key = _key(target)
    removed = _update_store(trust_home(), lambda profiles: profiles.pop(key, None) is not None)
    logs.event(_log, logging.INFO, "profile_untrusted", removed=removed)
    return {"path": str(Path(target).resolve()), "trusted": False, "removed": removed}
