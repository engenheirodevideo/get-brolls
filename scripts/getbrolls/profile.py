"""`getbrolls.toml`: workspace profile that sets folders, executables and plugins.

The profile is a small TOML file (stdlib `tomllib`) that the CLI finds from
`--project` and then from the current folder. It can point to executables and folders, so it
only applies when it is trusted:

- `env`: it came from `GB_PROFILE` in the process environment (the same trust boundary
  as `GB_VENV_PATH`); with `GB_PROFILE_SHA256` next to it, the sha has to match;
- `inside_home`: it is exactly `<GB_HOME>/getbrolls.toml`, with the `GB_HOME` from before the
  profile;
- `trusted`: `profile --action trust` wrote the sha of these bytes to `trusted-profiles.json`, which
  lives in the `GB_HOME` from before the profile, never in the `home` that the profile itself chooses:
  otherwise it would trust itself.

The file itself is never a symbolic link and, on POSIX, belongs to the current user and is not
writable by the group or by others. When `GB_HOME` comes from the profile, the `.env`, the
`plugins.json` and the record of the marketplaces go through the same refusals (`check_home_files`): they are not
part of the sha of the profile, and a relative `home` can land inside a shared
repository. The preview of `profile --action trust` warns about that case (`trust_warnings`).

Precedence: the environment (including `.env`) wins over the profile, which wins over the default. `home` is
applied before the `.env` is chosen (`apply_home`), the rest after (`apply_rest`).
`plugins` is the exception: it is a ceiling, and the profile only narrows the `GB_PLUGINS` of the environment.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import TYPE_CHECKING

from . import __version__, _paths, install_report
from .profile_apply import (  # noqa: F401 -- reexported: callers and tests keep reading these here; pylint: disable=unused-import
    activate,
    apply_home,
    apply_rest,
    current,
    finish,
    from_profile,
    marketplace_ceiling,
    plugin_ceiling,
    reset_state,
    tolerant,
)
from .profile_load import (  # noqa: F401 -- reexported: callers and tests keep reading these here; pylint: disable=unused-import
    APPLIED_TRUST,
    FIELDS,
    MAX_BYTES,
    PROFILE_NAME,
    TRUST_FILE,
    Active,
    Located,
    ProfileRefusedError,
    check_home_files,
    check_requires,
    load,
    locate,
    requires_problem,
    trust_message,
)
from .profile_trust import (  # noqa: F401 -- reexported: callers and tests keep reading these here; pylint: disable=unused-import
    _key,
    _update_store,
    _write_store,
    read_store,
    trust,
    trust_home,
    trust_state,
    trust_warnings,
    untrust,
)

if TYPE_CHECKING:
    from argparse import Namespace
    from collections.abc import Mapping


def value_sources(active: Active | None, environ: Mapping[str, str] | None = None) -> dict[str, dict]:
    """Where each field of the profile comes from: `profile`, `env_file`, `env` or `default`."""
    from . import config  # late import: config imports the runtime

    environ = os.environ if environ is None else environ
    applied = active.applied if active is not None else {}
    env_applied = config._ENV_APPLIED  # pylint: disable=protected-access
    sources: dict[str, dict] = {}
    for field, key in FIELDS.items():
        value = environ.get(key) or None
        if value is None:
            source = "default"
        elif applied.get(key) == value:
            source = "profile"
        elif env_applied.get(key) == value:
            source = "env_file"
        else:
            source = "env"
        sources[field] = {"env": key, "value": value, "source": source}
    return sources


def report(active: Active | None = None) -> dict:
    """Snapshot of the profile for `doctor` and `profile --action show`; never raises."""
    active = current() if active is None else active
    if active is None:
        return {"path": None, "source": None, "trust": "none", "applied": [], "values": value_sources(None)}
    loaded = active.profile
    path = loaded.path if loaded is not None else active.located.path
    requires = None
    if loaded is not None and loaded.requires is not None:
        requires = {"spec": loaded.requires, "ok": active.requires_problem is None, "version": __version__}
    return {
        "path": str(path) if path is not None else None,
        "source": active.located.source,
        "trust": active.trust,
        "sha256": loaded.sha256 if loaded is not None else None,
        "searched": [str(item) for item in active.located.searched],
        "requires": requires,
        "error": active.error,
        "message": trust_message(active.trust, path) or active.requires_problem,
        "applied": sorted(active.applied),
        "values": value_sources(active),
        "trust_file": str(active.pre_home / TRUST_FILE),
    }


def _command(*args: str) -> str:
    return " ".join((_paths.cli_prefix_text(), *(_paths.quote_arg(arg) for arg in args)))


def doctor_problems(active: Active | None) -> list[dict]:
    """`summary.missing` rows of `doctor`: a profile that is not valid or not trusted, or `requires`."""
    if active is None:
        return []
    item = "getbrolls.toml profile"
    path = active.profile.path if active.profile is not None else active.located.path
    if active.trust == "invalid":
        show = (
            _command("profile", "--action", "show", "--path", str(path))
            if path is not None
            else _command("profile", "--action", "show")
        )
        note = f"{active.error} Fix the file or ignore the profile with `--profile off`."
        return [{"item": item, "fix": show, "note": note}]
    if (untrusted := trust_message(active.trust, path)) is not None and path is not None:
        return [
            {
                "item": item,
                "fix": _command("profile", "--action", "trust", "--path", str(path)),
                "note": untrusted,
            }
        ]
    if active.requires_problem and active.trust in APPLIED_TRUST and path is not None:
        return [
            {
                "item": item,
                "fix": _command("profile", "--action", "show", "--path", str(path)),
                "note": active.requires_problem,
            }
        ]
    return []


def run(args: Namespace) -> dict:
    """`profile --action show|trust|untrust`: the `profile` command of the CLI."""
    if getattr(args, "legacy", None):
        from . import renamed  # late import: the profile is read before the rest of the CLI

        raise renamed.usage(
            f"profile --action {args.action} <file>",
            f"profile --action {args.action} --path FILE",
            reason="profile_positional",
        )
    active = current() or activate(args)
    action = args.action
    target = Path(args.path) if getattr(args, "path", None) else None
    if action == "trust":
        return trust(target, located=active.located, yes=bool(args.yes), expect=getattr(args, "expect", None))
    if action == "untrust":
        return untrust(target, located=active.located)
    return {"profile": report(active), "env_file": install_report.env_report(getattr(args, "env_file", None))}
