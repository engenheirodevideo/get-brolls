"""`getbrolls.toml` profile, applied: what the trusted profile puts in the environment, the ceilings and `activate`."""

from __future__ import annotations

import enum
import os
from typing import TYPE_CHECKING

from . import _paths
from .errors import PrerequisiteError, UsageError
from .profile_load import (
    _PRE_HOME,
    APPLIED_TRUST,
    TOLERANT_COMMANDS,
    TOLERANT_SETUP_FLAGS,
    Active,
    Located,
    Profile,
    ProfileRefusedError,
    load,
    locate,
    requires_problem,
    trust_message,
)
from .profile_trust import _home_from, trust_state

if TYPE_CHECKING:
    from argparse import Namespace
    from collections.abc import Callable, Collection, Mapping, MutableMapping
    from pathlib import Path

# What the `apply_*` functions put in the environment lives in a single registry, in `_paths`
# (`note_profile_env`/`profile_env`), which `runtime_info` also reads. Here are the
# GB_HOME from before the profile changed it, what this activation wrote to the environment
# (to undo it in the next one) and the activation itself.
_WRITTEN: dict[str, str | None] = {}  # key → value that we wrote (None = we removed it)
_ORIGINAL: dict[str, str | None] = {}  # key → value from before the first write (None = absent)
# The activation in effect and the `args` that asked for it (compared by identity); empty before `activate`.
_ACTIVATION: list[tuple[Active, object]] = []


def reset_state() -> None:
    """Forget what an earlier profile applied (a new activation, or tests); it does not touch the environment."""
    _paths.forget_profile_env()
    _PRE_HOME.clear()
    _WRITTEN.clear()
    _ORIGINAL.clear()
    _ACTIVATION.clear()


def from_profile() -> dict[str, str]:
    """`GB_*` keys that the profile put in the environment, with the value that it put."""
    return _paths.profile_env()


# --- application ---------------------------------------------------------------------


def _write(environ: MutableMapping[str, str], key: str, value: str | None) -> None:
    """Write (or remove, with `None`), keeping the earlier value for `_undo`."""
    if key not in _ORIGINAL:
        _ORIGINAL[key] = environ.get(key)
    _WRITTEN[key] = value
    if value is None:
        environ.pop(key, None)
    elif environ.get(key) != value:
        environ[key] = value


def _set(environ: MutableMapping[str, str], key: str, value: str, applied: dict[str, str]) -> None:
    _write(environ, key, value)
    applied[key] = value
    _paths.note_profile_env({key: value})


def apply_home(profile: Profile, environ: MutableMapping[str, str] | None = None) -> dict[str, str]:
    """Only `GB_HOME`, and only when the environment does not have one (empty counts as not set).

    It keeps the earlier `GB_HOME`, which `trust_home` uses to find the store.
    """
    environ = os.environ if environ is None else environ
    applied: dict[str, str] = {}
    value = profile.values.get("GB_HOME")
    if value is None or (environ.get("GB_HOME") and environ.get("GB_HOME") != _paths.profile_env().get("GB_HOME")):
        return applied
    if not _PRE_HOME:
        _PRE_HOME.append(_home_from(environ))
    if environ.get("GB_HOME") != value:
        _set(environ, "GB_HOME", value, applied)
    return applied


def _plugins_ceiling(profile: Profile, selected: str | None) -> str | None:
    """New `GB_PLUGINS` with the ceiling of the profile, or `None` if nothing changes."""
    ceiling = profile.values["GB_PLUGINS"]
    if not selected or not selected.strip():
        return ceiling
    if selected.strip().lower() == "off":
        return None
    allowed = set(profile.plugins or ())
    chosen = [part.strip() for part in selected.split(",") if part.strip()]
    narrowed = ",".join(item for item in dict.fromkeys(chosen) if item in allowed) or "off"
    return None if narrowed == selected else narrowed


def apply_rest(profile: Profile, environ: MutableMapping[str, str] | None = None) -> dict[str, str]:
    """Every field except `home`, when the environment does not set it; `GB_PLUGINS` becomes a ceiling.

    With `GB_PLUGINS` in the environment, what stays is the intersection with the list of the profile (in
    the order of the environment); an empty intersection becomes `off`, and `off` stays `off`.
    """
    environ = os.environ if environ is None else environ
    applied: dict[str, str] = {}
    for key, value in profile.values.items():
        if key == "GB_HOME":
            continue
        if key == "GB_PLUGINS":
            narrowed = _plugins_ceiling(profile, environ.get(key))
            if narrowed is not None:
                _set(environ, key, narrowed, applied)
            continue
        if not environ.get(key):
            _set(environ, key, value, applied)
    return applied


class _Current(enum.Enum):
    """Marks "the profile in effect in this run" in the ceilings."""

    ACTIVE = "active"


CURRENT = _Current.ACTIVE


def applied_profile() -> Profile | None:
    """The profile that counts in this run (trusted and applied), or `None`."""
    active = current()
    if active is None or active.trust not in APPLIED_TRUST:
        return None
    return active.profile


def _ceiling(
    profile: Profile | _Current | None, pick: Callable[[Profile], Collection[str] | None]
) -> frozenset[str] | None:
    """The set `pick` takes from the profile (the one in effect with `CURRENT`); `None` when it does not restrict."""
    if profile is CURRENT:
        profile = applied_profile()
    if not isinstance(profile, Profile):
        return None
    names = pick(profile)
    return None if names is None else frozenset(names)


def plugin_ceiling(profile: Profile | _Current | None = CURRENT) -> frozenset[str] | None:
    """Plugin ids that the profile allows; `None` when it does not restrict plugins.

    Without an argument, the profile in effect counts (`applied_profile`).
    """
    return _ceiling(profile, lambda found: found.plugins)


def marketplace_ceiling(profile: Profile | _Current | None = CURRENT) -> frozenset[str] | None:
    """Marketplaces that the profile allows; `None` when it does not restrict marketplaces.

    Contract with `getbrolls.sdk.marketplace`: by default, it calls
    `marketplace_ceiling()` without an argument at each check, that is, with the profile already
    activated by `env_loader.load_environment`, and treats the result as a ceiling: `None` does not
    restrict; a set (even an empty one) limits the accepted marketplaces to it. The profile
    only narrows, it never adds a marketplace that the person did not configure.
    """
    return _ceiling(profile, lambda found: found.marketplaces)


# --- activation (CLI) ----------------------------------------------------------------


def tolerant(args: Namespace) -> bool:
    """Does the command report the problem of the profile instead of stopping?"""
    command = getattr(args, "command", None)
    if command == "setup":
        # lenient: dynamic getattr over argparse flag names, not an existence check on a path
        return any(getattr(args, flag, None) for flag in TOLERANT_SETUP_FLAGS)
    return command in TOLERANT_COMMANDS


def _flag(args: Namespace) -> str | None:
    """`--profile`, or the `--path` of `profile --action show|trust|untrust`."""
    flag = getattr(args, "profile", None)
    if flag:
        return flag
    if getattr(args, "command", None) == "profile":
        return getattr(args, "path", None)
    return None


def _exports_intact(environ: Mapping[str, str]) -> bool:
    return all(environ.get(key) == _WRITTEN.get(key) for key in ("GB_PROFILE", "GB_PROFILE_SHA256"))


def _undo(environ: MutableMapping[str, str]) -> None:
    """Undo what an earlier activation of this process wrote and nobody changed afterwards.

    This way the `GB_PROFILE` that the process itself exported never comes back as "it came from the
    environment" (and therefore trusted) in a new activation.
    """
    for key, written in _WRITTEN.items():
        if environ.get(key) != written:
            continue
        original = _ORIGINAL.get(key)
        if original is None:
            environ.pop(key, None)
        else:
            environ[key] = original
    reset_state()


def _evaluate(located: Located, pre_home: Path, environ: Mapping[str, str]) -> Active:
    """Load and classify the located profile, without applying anything."""
    if located.disabled:
        return Active(located, None, "disabled", None, None, pre_home, {})
    if located.path is None:
        return Active(located, None, "none", None, None, pre_home, {})
    loaded = load(located.path)
    state = trust_state(loaded, located, pre_home, environ=environ)
    return Active(located, loaded, state, None, requires_problem(loaded), pre_home, {})


def _export(active: Active, environ: MutableMapping[str, str]) -> None:
    """Pass to the children the profile already checked (with its sha) or `off`, never the search again."""
    if active.profile is not None and active.trust in APPLIED_TRUST:
        _write(environ, "GB_PROFILE", str(active.profile.path))
        _write(environ, "GB_PROFILE_SHA256", active.profile.sha256)
    else:
        _write(environ, "GB_PROFILE", "off")
        _write(environ, "GB_PROFILE_SHA256", None)


def activate(args: Namespace, environ: MutableMapping[str, str] | None = None) -> Active:
    """Find, check and apply the `home` of the profile; the rest comes in `finish`, after the `.env`.

    The second call with the same `args` (the one of `execute()`, after the one of `main()`)
    reuses the activation while the exported `GB_PROFILE` is intact. Any
    other call starts from zero and undoes the earlier one.

    Strict command: an invalid, untrusted or changed profile is a `UsageError`; a `requires`
    that does not match is a `PrerequisiteError`. Tolerant command (`tolerant`): the problem is
    recorded in the activation and only the trusted profile is applied.
    """
    environ = os.environ if environ is None else environ
    if _ACTIVATION and _ACTIVATION[0][1] is args and _exports_intact(environ):
        return _ACTIVATION[0][0]
    _undo(environ)
    pre_home = _home_from(environ)
    strict = not tolerant(args)
    located = Located(None, None, False, ())
    try:
        located = locate(getattr(args, "project", None), _flag(args), environ=environ)
        active = _evaluate(located, pre_home, environ)
    except UsageError as exc:
        if strict:
            raise ProfileRefusedError(str(exc), "invalid") from exc
        active = Active(located, None, "invalid", str(exc), None, pre_home, {})
    if (refusal := trust_message(active.trust, active.located.path)) is not None:
        if strict:
            raise ProfileRefusedError(refusal, active.trust)
    elif active.profile is not None and active.trust in APPLIED_TRUST:
        if strict and active.requires_problem:
            raise PrerequisiteError(active.requires_problem)
        active.applied.update(apply_home(active.profile, environ))
    _export(active, environ)
    _ACTIVATION[:] = [(active, args)]
    return active


def finish(active: Active, environ: MutableMapping[str, str] | None = None) -> None:
    """Apply the rest of the trusted profile, after the `.env` (which wins over the profile)."""
    if active.profile is None or active.trust not in APPLIED_TRUST:
        return
    active.applied.update(apply_rest(active.profile, environ))


def current() -> Active | None:
    """The activation of this run, or `None` before `activate`."""
    return _ACTIVATION[0][0] if _ACTIVATION else None
