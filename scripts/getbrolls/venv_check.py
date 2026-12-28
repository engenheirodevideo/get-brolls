"""Check the `.venv` that the runtime uses against the pins of `requirements-bootstrap.txt` and `requirements.txt`.

The venv in use is the one of the runtime (`$GB_HOME/runtime/<sha>/.venv` or `GB_RUNTIME_DIR`), the old `.venv`
of the checkout while the shared runtime does not exist, or the one in `GB_VENV_PATH`. Updating the code (git
pull, `/plugin update`) without running `setup`, or a `setup` that failed halfway, can leave a venv with the old
versions in use: `doctor` must say so instead of "all good". It only reads: it runs the Python of the venv to
list the installed packages, and it does not install or fix anything.
"""

import json
import os
import re
import subprocess
from pathlib import Path

from . import _paths, effects
from .config import SECRET_ENV_SUFFIXES, executable_override, venv_override
from .errors import DataRootError

PYTHON_LAYOUTS = ("Scripts/python.exe", "bin/python")
LIST_TIMEOUT_S = 30

# The version that removes the distrusted root from the certificate package (GHSA-6q48-6c7w-9gw2).
CERTIFI_FLOOR = "2026.10.19"
CERTIFI_NOTE = (
    "certifi in this venv still trusts the root emSign ECC Root CA - G3 (GHSA-6q48-6c7w-9gw2); "
    "the fix only takes effect after `setup`"
)

PINNED_VENV_FIX = (
    "The venv in GB_VENV_PATH is yours and `setup` does not touch it: install the pins of requirements.txt in it "
    "(with --require-hashes), or remove GB_VENV_PATH and do this: {fix}"
)

# Pairs [name, version] of everything that `importlib.metadata` sees in the Python of the venv, duplicates included.
_LIST_SNIPPET = (
    "import importlib.metadata as m, json; "
    "print(json.dumps([[d.metadata['Name'], d.version] for d in m.distributions() if d.metadata['Name']]))"
)
_PAIR = 2  # each row of the listing is [name, version]
_PIN = re.compile(r"([A-Za-z0-9_.\-]+)(?:\[[^\]]*\])?==([^\s;\\]+)\s*(;)?")


def normalize_name(name):
    """Canonical name of PEP 503: `Charset_Normalizer` and `charset-normalizer` are the same package."""
    return re.sub(r"[-_.]+", "-", name).lower()


def normalize_version(version):
    """`2026.07.22` and `2026.7.22` are the same version: leading zeros do not count."""
    return ".".join(str(int(part)) if part.isdigit() else part.lower() for part in version.split("."))


def _version_key(version):
    return tuple(int(part) if part.isdigit() else -1 for part in normalize_version(version).split("."))


def pinned_versions(root=None):
    """`{name: version}` of the requirements files of the venv (the data of the installation, or `root`); lines
    with a marker (PyPy only) are left out."""
    root = Path(root) if root is not None else _paths.data_root()
    pins = {}
    for name in _paths.PART_FILES["venv"]:
        path = root / name
        # lenient: a data file that is missing is reported by the doctor's own data check; no pins from it
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8").replace("\r\n", "\n").replace("\\\n", " ")
        for raw in text.splitlines():
            line = raw.strip()
            if not line or line.startswith(("#", "-")):
                continue
            match = _PIN.match(line)
            if match and not match.group(3):
                pins[normalize_name(match.group(1))] = match.group(2)
    return pins


def venv_python(base):
    """Python of the venv (Windows or Unix layout), or None when there is none."""
    for relative in PYTHON_LAYOUTS:
        candidate = Path(base) / relative
        # A broken link (the system Python was updated and is gone) counts: the venv exists and is broken.
        # lenient(2): tool discovery in the venv: no Python there is the `absent` answer
        if candidate.is_file() or candidate.is_symlink():
            return candidate
    return None


def runtime_venv():
    """`(folder, origin)` of the venv that the runtime would use: origin `GB_VENV_PATH`, `gb_home`, `GB_RUNTIME_DIR`,
    `profile` or `checkout`; folder None (origin `pinned` or `skipped`) when yt-dlp does not come from any venv."""
    try:
        if executable_override("GB_YTDLP_PATH"):
            return None, "pinned"
        base = venv_override()
    except ValueError:
        # An invalid pin (GB_YTDLP_PATH or GB_VENV_PATH) already goes into `missing` through the pin itself.
        return None, "skipped"
    if base is not None:
        return base, "GB_VENV_PATH"
    found = _paths.venv_dir()
    return found.path, found.source


def installed_versions(python):
    """`{name: [versions]}` installed in the venv; raises OSError/ValueError when its Python does not run."""
    done = effects.run(
        [str(python), "-I", "-c", _LIST_SNIPPET],
        env={key: value for key, value in os.environ.items() if not key.endswith(SECRET_ENV_SUFFIXES)},
        capture_output=True,
        text=True,
        encoding="utf-8",
        timeout=LIST_TIMEOUT_S,
        check=False,
    )
    if done.returncode != 0:
        tail = done.stderr.strip().splitlines()[-1:] or [""]
        raise ValueError(f"it exited with code {done.returncode}: {tail[0][:200]}".rstrip(": "))
    rows = json.loads(done.stdout)
    if not isinstance(rows, list) or not all(isinstance(row, list) and len(row) == _PAIR for row in rows):
        raise ValueError("the package list did not come in the expected format")
    found = {}
    for name, version in rows:
        found.setdefault(normalize_name(str(name)), []).append(str(version))
    return found


def _differences(installed, pins):
    """The lines of difference between what is installed and the pins, in name order."""
    found = []
    for name, pinned in sorted(pins.items()):
        versions = installed.get(name)
        if not versions:
            found.append(f"{name} missing (pinned {pinned})")
        elif len(versions) > 1:
            # Which one `import` finds depends on the order on disk: two `.dist-info` never pass as "ok".
            found.append(f"{name} duplicated ({', '.join(sorted(versions))})")
        elif normalize_version(versions[0]) != normalize_version(pinned):
            found.append(f"{name} {versions[0]} (pinned {pinned})")
    return found


def _upgraded_pins(base, installed):
    """Recover only the versions recorded by the upgrade of the managed venv itself."""
    folder = Path(base)
    if folder.name != _paths.RUNTIME_PARTS["venv"]:
        return {}
    marker = _paths.read_marker("venv", folder.parent) or {}
    sha = _paths.part_sha("venv")
    if not sha or marker.get("part") != "venv" or not _paths.marker_supported(marker):
        return {}
    if marker.get("status") != "ready" or marker.get("sha") != sha:
        return {}
    upgraded = marker.get("upgraded")
    if not isinstance(upgraded, dict):
        return {}
    accepted = {
        name: value
        for name in ("yt-dlp", "yt-dlp-ejs")
        if isinstance(value := upgraded.get(name), str) and re.fullmatch(r"[0-9][a-zA-Z0-9_.+!-]{0,99}", value)
    }
    # Old markers only recorded yt-dlp. With it installed at the recorded version, the installed EJS counts;
    # without that, the EJS is still subject to the original pin.
    ytdlp, ejs = installed.get("yt-dlp") or [], installed.get("yt-dlp-ejs") or []
    if (
        "yt-dlp-ejs" not in upgraded
        and "yt-dlp" in accepted
        and len(ytdlp) == 1
        and len(ejs) == 1
        and normalize_version(ytdlp[0]) == normalize_version(accepted["yt-dlp"])
    ):
        accepted["yt-dlp-ejs"] = ejs[0]
    return accepted


def venv_report(base=None, root=None):
    """State of the venv: `ok`, `stale` (another version or a missing package; the change made by `setup --upgrade
    ytdlp` does not count), `absent`, `broken`, `pinned`, `skipped` (invalid pin, or `reason` `install_data_missing`
    if the pins are missing); `source` says where the venv came from (see `runtime_venv`), None if `base` was given."""
    source = None
    if base is None:
        base, source = runtime_venv()
    if base is None:
        return {"status": source, "path": None, "source": None, "python": None, "differences": []}
    report = {"status": "ok", "path": str(base), "source": source, "python": None, "differences": []}
    python = venv_python(base)
    if python is None:
        report["status"] = "absent"
        return report
    report["python"] = str(python)
    try:
        installed = installed_versions(python)
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        report["status"] = "broken"
        report["error"] = str(exc)
        return report
    try:
        pins = pinned_versions(root)
    except DataRootError:
        # Without the installation data there are no pins: the "installation data" item of `doctor` gives the warning.
        report["status"] = "skipped"
        report["reason"] = "install_data_missing"
        return report
    report["differences"] = _differences(installed, {**pins, **_upgraded_pins(base, installed)})
    certifi = installed.get("certifi") or []
    report["certifi_distrusted_root"] = not certifi or any(
        _version_key(version) < _version_key(CERTIFI_FLOOR) for version in certifi
    )
    if report["differences"]:
        report["status"] = "stale"
    return report


def missing_entries(report, fix):
    """Items of `summary.missing` for the venv: empty when it matches the pins, does not exist or is not in use.

    The venv of `GB_VENV_PATH` belongs to the person: `setup` does not touch it, so the fix says what to do with it.
    """
    status = report["status"]
    if report.get("source") == "GB_VENV_PATH":
        fix = PINNED_VENV_FIX.format(fix=fix)
    # `absent` does not go in: with no venv, yt-dlp comes from PATH (which counts) or is missing, and
    # then the `yt-dlp` item already gives the fix.
    if status == "broken":
        note = (
            f"The Python of the venv {report['python']} does not run ({report.get('error')}); "
            "the venv must be rebuilt (see `fix`)"
        )
    elif status == "stale":
        note = "The venv does not match the pinned versions: " + ", ".join(report["differences"])
        if report.get("certifi_distrusted_root"):
            note += f"; {CERTIFI_NOTE}"
    else:
        return []
    return [{"item": "venv", "fix": fix, "note": note}]
