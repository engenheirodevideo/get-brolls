"""Loading the .env and the profile, in the order of the contract.

The part of the configuration that needs the profile, the plugin loader and the runtime."""

# pylint: disable=missing-function-docstring
# Legacy: the body of `load_env_choice` and `load_environment` is the same as in `config` before 2.6.0.
# Only the bridge function `config.installed_env` (late import) is left in `config`, kept because `sdk/loader.py`
# reads it there; the other names (`load_env`, `plugin_env_keys`, `load_environment`) live only here.

import os
from pathlib import Path

from . import _paths, profile, runtime
from ._paths import strict_is_file
from .config import (
    _ENV_APPLIED,
    _PLUGIN_ENV,
    KEYS,
    SECRET_ENV_SUFFIXES,
    _env_shown,
    _parse_env,
    _refuse_env_entries,
    _typed_env,
    cache_dir_alias_in_use,
    core_env_key,
    env_namespace_owner,
    is_serve_child,
    toolchain_env_key,
)
from .sdk import loader
from .sdk.manifest import read_manifest


def installed_env():
    """`{id: [names in permissions.env]}` of the plugins in `plugins/`, from the manifest alone."""
    try:
        # lenient: inside try/except OSError, which 3.11 also reaches: no plugin env keys
        folders = [p for p in loader.plugins_root().iterdir() if p.is_dir() and not p.name.startswith((".", "_"))]
    except OSError:
        return {}
    installed = {}
    for folder in folders:
        try:
            manifest = read_manifest(folder)
        except (ValueError, OSError):
            continue
        installed[manifest["id"]] = list(manifest["permissions"]["env"])
    return installed


def plugin_env_owners():
    """`{variable: plugin id}` that `.env` accepts for installed plugins: only the ones in the
    plugin's own namespace, never a core variable."""
    installed = installed_env()
    return {
        key: plugin_id
        for plugin_id, keys in installed.items()
        for key in keys
        if not core_env_key(key) and env_namespace_owner(key, installed) == plugin_id
    }


def plugin_env_keys():
    """Names in `permissions.env` of the installed plugins that `.env` accepts."""
    return frozenset(plugin_env_owners())


def _refused_plugin_key(number, key, installed):
    """Message for a `.env` key that no plugin can receive, or `None`."""
    declared_by = sorted(plugin_id for plugin_id, keys in installed.items() if key in keys)
    if declared_by:
        prefix = declared_by[0].upper() + "_"
        return (
            f".env: the variable {key} (line {number}) is requested by the plugin {declared_by[0]}, but .env only "
            f"gives a plugin the variables of its own namespace ({prefix}...), never one of the core or of "
            "another plugin. Remove the line from .env; if the plugin needs it, set it in the process environment."
        )
    try:
        state = loader.read_state()
    except (ValueError, OSError):
        return None
    known = set(state.get("enabled", {})) | set(state.get("last_pins", {})) | set(state.get("sources", {}))
    owner = env_namespace_owner(key, known - set(installed))
    if owner is None:
        return None
    return (
        f".env: the variable {key} (line {number}) belongs to the plugin {owner}, which is no longer in plugins/. "
        f"Remove the line from .env, or reinstall the plugin {owner}."
    )


_CACHE_DIR_DEPRECATED = (
    "GETBROLLS_CACHE_DIR still works, but it stops being read in 2.7. Set GB_CACHE_DIR in its place."
)


_ENV_SHADOWED = (
    "There are two .env files: the one in the installation folder was used and the one in $GB_HOME was ignored "
    "(the two are never mixed). Keep only one; see install.env_file in doctor."
)


_GB_HOME_IN_ENV_DEPRECATED = (
    "GB_HOME set in a .env still works, but it stops being read in 2.7. "
    "Set GB_HOME in the process environment and remove the line from .env."
)


# `.env` whose GB_HOME line lost to the profile's `home` (warning `ENV_GB_HOME_IGNORED`).
_HOME_IGNORED: list[str] = []


_GB_HOME_IGNORED = (
    "GB_HOME from the .env ({path}) was ignored: the `home` of the trusted getbrolls.toml profile sets the personal "
    "folder, because that `home` decides which .env is read. Remove the line from .env or the `home` from the profile."
)


def _home_from_profile(value):
    """Does the `GB_HOME` in effect come from the profile's `home` while the `.env` asks for another one?"""
    return _paths.from_profile("GB_HOME") and os.environ.get("GB_HOME") != value


def _note_home_ignored(entries, path, typed=None):
    """Keep the `.env` whose `GB_HOME` line will lose to the profile's `home` (before anything is exported)."""
    _HOME_IGNORED.clear()
    if any(key == "GB_HOME" and _home_from_profile(value) for _number, key, value in entries):
        _HOME_IGNORED.append(_env_shown(path, typed))


def load_env(path, *, source=None, withhold_secrets=False):
    """Read the `.env`: core keys (`KEYS`) go into the process environment, as always;
    the ones in `permissions.env` of installed plugins stay only in `_PLUGIN_ENV`, read
    through `api.env` by the plugin that owns them, never exported. The core ones go in first:
    `GB_HOME` in the `.env` itself decides which `plugins/` is searched for the manifests
    (except in the `.env` of `$GB_HOME`, where it is refused: `source == "gb_home"`).
    A key that nobody declares is an error. Returns the core keys that took effect from this file
    (the ones the process environment already had are left out: the process wins). With `withhold_secrets` (the
    background server), the keys with a secret suffix (`SECRET_ENV_SUFFIXES`) stay out of the environment."""
    _PLUGIN_ENV.clear()
    path = Path(path)
    if not strict_is_file(path):
        return frozenset()
    typed = _typed_env(source, path)
    entries = list(_parse_env(path, typed))
    _refuse_env_entries(entries, source, path)
    applied = set()
    _note_home_ignored(entries, path, typed)
    for _number, key, value in entries:
        if key not in KEYS or (withhold_secrets and key.endswith(SECRET_ENV_SUFFIXES)):
            continue
        if key not in os.environ:
            os.environ[key] = value
            _ENV_APPLIED[key] = value
        # An earlier read of this `.env` (the early one in `main`) may already have set the value.
        if _ENV_APPLIED.get(key) == os.environ.get(key) == value:
            applied.add(key)
    core_keys = frozenset(applied)
    unknown = [entry for entry in entries if entry[1] not in KEYS]
    if not unknown:
        return core_keys
    owners = plugin_env_owners()
    for number, key, value in unknown:
        if key not in owners:
            raise ValueError(
                _refused_plugin_key(number, key, installed_env())
                or f".env: unknown variable on line {number}: {key}. Accepted: "
                + ", ".join(sorted(KEYS))
                + "."
                + _old_name_hint(key)
            )
        _PLUGIN_ENV.setdefault(key, (owners[key], value))
        if toolchain_env_key(key):
            runtime.record_warning(
                "PLUGIN_ENV_TOOLCHAIN",
                f".env: {key} (line {number}) belongs to the plugin {owners[key]} and has the name of a variable that "
                "system tools read; it reaches only the plugin, through api.env, never the subprocess environment.",
            )
    return core_keys


def _old_name_hint(key):
    """ " Use `GB_X`." when the key is the old name `GETBROLLS_X` and `GB_X` exists."""
    prefix = "GETBROLLS_"
    if key.startswith(prefix) and "GB_" + key[len(prefix) :] in KEYS:
        return f" Use `GB_{key[len(prefix) :]}`."
    return ""


_OUTPUT_IGNORED = "GB_OUTPUT only accepts `json`; the given value is ignored and the output stays JSON."


def load_env_choice(choice, *, warn, withhold_secrets=False):
    """Load the `.env` chosen by `_paths.env_file()`; with `warn`, record the warnings.

    The origin of the `.env` is not a warning on every command: it stays in `install.env_file`
    of `doctor`. Only two `.env` files at the same time (one of them ignored) and `GB_HOME` in a
    `.env` outside `$GB_HOME` (compatible until 2.7) give a warning."""
    if choice.path is None:
        _PLUGIN_ENV.clear()
        return
    core_keys = load_env(choice.path, source=choice.source, withhold_secrets=withhold_secrets)
    if not warn:
        return
    if choice.ignored:
        runtime.record_warning("ENV_FILE_SHADOWED", _ENV_SHADOWED)
    if "GB_HOME" in core_keys:
        runtime.record_warning("DEPRECATED", _GB_HOME_IN_ENV_DEPRECATED)
    for ignored in _HOME_IGNORED:
        runtime.record_warning("ENV_GB_HOME_IGNORED", _GB_HOME_IGNORED.format(path=ignored))


def load_environment(args, *, warn):
    """Profile and `.env` in the contract order: profile `home` → choice of `.env` → `.env` → rest of the profile.

    The profile's `home` decides which `$GB_HOME/.env` is read; the `.env` wins over the rest of the
    profile. Returns the choice of `.env` (`_paths.EnvChoice`). A profile that is not trusted or not
    valid in a strict command is a `UsageError`; a `requires` that does not match, a
    `PrerequisiteError` (see `profile.activate`).
    """
    active = profile.activate(args)
    profile.check_home_files()
    choice = _paths.env_file(getattr(args, "env_file", None))
    load_env_choice(choice, warn=warn, withhold_secrets=is_serve_child(args))
    profile.finish(active)
    if warn and cache_dir_alias_in_use():
        runtime.record_warning("DEPRECATED", _CACHE_DIR_DEPRECATED)
    if warn and os.environ.get("GB_OUTPUT", "").strip() not in ("", "json"):
        runtime.record_warning("ENV_VALUE_IGNORED", _OUTPUT_IGNORED)
    return choice
