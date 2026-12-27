"""Check the `requires` of the manifest against this installation, without installing or running anything.

Python packages are read from the distribution metadata (`importlib.metadata`), the
executables are only looked up in the `PATH` (`shutil.which`, never run) and the runtime
`python` is compared with the current interpreter. Other runtimes and the services stay
as declared. Something missing never stops the plugin from loading: `doctor` and
`plugins --action check` show what is missing, with the command to install it.
"""

import platform
import re
import shutil
import sys
from importlib import metadata

from .. import _paths
from .manifest import requirement_parts, satisfies

_LEADING_VERSION_RE = re.compile(r"\d+(?:\.\d+){0,2}")


def leading_version(text: str) -> str:
    """Leading numeric part of a version (`"3.2.0rc1"` → `"3.2.0"`), for `satisfies`.

    A pre-release and local suffixes are ignored: `3.2.0rc1` meets `>=3.1`. Without a digit
    at the start, it is `"0"`."""
    match = _LEADING_VERSION_RE.match(text)
    return match[0] if match else "0"


def installed_version(dist: str) -> str | None:
    """Installed version of the distribution `dist` in this Python, or `None`."""
    try:
        return metadata.version(dist)
    except (metadata.PackageNotFoundError, OSError, ValueError):
        return None


def _in_range(version: str, spec: str | None) -> bool:
    return spec is None or satisfies(leading_version(version), spec)


def install_hint(reqs: list[str]) -> str:
    """Command to install `reqs` in the Python of this installation.

    Package (`uv tool`/`pipx`): it adds to the environment of the tool. Checkout: the
    `pip` of the same interpreter that runs getbrolls."""
    quoted = " ".join(f'"{req}"' for req in reqs)
    if _paths.origin() == "wheel":
        with_flags = " ".join(f'--with "{req}"' for req in reqs)
        return f"uv tool install {_paths.INSTALL_SOURCE} {with_flags} (or: pipx inject getbrolls {quoted})"
    return f'"{sys.executable}" -m pip install {quoted}'


def report(manifest: dict) -> dict:
    """What the `requires` of `manifest` asks for and what this installation has.

    `ok` is false when a Python package is missing (or its version does not match), an executable
    is missing or the runtime `python` does not match; runtimes not checked (`ok: None`) and
    services do not count. `hint` has the command for the missing Python packages."""
    requires = manifest.get("requires") or {}
    python_rows = []
    for req in requires.get("python", []):
        name, spec = requirement_parts(req)
        version = installed_version(name)
        python_rows.append(
            {
                "requirement": req,
                "name": name,
                "installed": version,
                "ok": version is not None and _in_range(version, spec),
            }
        )
    binaries = [{"name": name, "found": shutil.which(name) is not None} for name in requires.get("binaries", [])]
    runtimes = []
    for name, spec in requires.get("runtimes", {}).items():
        if name == "python":
            version = platform.python_version()
            runtimes.append({"name": name, "spec": spec, "version": version, "ok": _in_range(version, spec)})
        else:
            runtimes.append({"name": name, "spec": spec, "version": None, "ok": None})
    missing = [row["requirement"] for row in python_rows if not row["ok"]]
    ok = not missing and all(row["found"] for row in binaries) and all(row["ok"] is not False for row in runtimes)
    return {
        "ok": ok,
        "python": python_rows,
        "binaries": binaries,
        "runtimes": runtimes,
        "services": list(requires.get("services", [])),
        "hint": install_hint(missing) if missing else None,
    }


def missing_summary(rows: list[dict]) -> str | None:
    """One sentence for the `summary` of `doctor` when some plugin has a missing requirement, or `None`."""
    lacking = [row for row in rows if isinstance(row.get("requires"), dict) and row["requires"].get("ok") is False]
    if not lacking:
        return None
    parts = []
    for row in lacking:
        info = row["requires"]
        names = [item["requirement"] for item in info["python"] if not item["ok"]]
        names += [item["name"] for item in info["binaries"] if not item["found"]]
        names += [f"{item['name']} {item['spec']}" for item in info["runtimes"] if item["ok"] is False]
        detail = f"{row['id']} ({', '.join(names)})"
        if info.get("hint"):
            detail += f": install with {info['hint']}"
        parts.append(detail)
    return (
        "What these plugins ask for in requires is missing (the plugin loads anyway, but it may fail when used): "
        + "; ".join(parts)
        + "."
    )
