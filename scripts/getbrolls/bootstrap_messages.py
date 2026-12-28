"""Texts, limits and constant tables of `setup` (no logic): messages to the person, markers of a pip failure
and installation hints for the system tools. `bootstrap` reexports everything from here."""

import re

from .config import TOOL_PATH_KEYS

# Executable of `doctor` → step id; the ones that are not here use their own name.
STEP_IDS = {"yt-dlp": "ytdlp", "playwright-cli": "playwright"}
# Steps that the runtime of the installation solves (they come first); the others belong to the system.
RUNTIME_STEPS = ("ytdlp", "playwright")
# Pin → the executable that it pins: a broken pin makes the step fail, as in `doctor`.
_PIN_TOOLS = {**{key: name for name, key in TOOL_PATH_KEYS.items()}, "GB_VENV_PATH": "yt-dlp"}
# Pins that take the `.venv` out of the hands of `setup`.
_VENV_PINS = ("GB_YTDLP_PATH", "GB_VENV_PATH")

PART_STEP = {"venv": "ytdlp", "tools": "playwright"}
# Time limit of each step, in seconds; once it passes, the process tree is stopped (code 124).
STEP_TIMEOUT_S = {"venv": 300, "pip": 1200, "npm": 1200, "probe": 60, "health": 20}
# Cheap probe of the venv in use: does its Python import yt_dlp? (`venv_health`)
HEALTH_LABEL = "health"
MIN_NODE_MAJOR = 22
# argv of npm: constant (with no path), so it passes the rule of the `.cmd` on Windows; the
# folder goes in `cwd` (npm uses the `package.json` there) and the cache, through the environment.
_NPM_ARGS = ("ci", "--ignore-scripts", "--no-audit", "--no-fund")
NPM_CACHE = ".npm-cache"
TAIL_LINES = 40
# `ERROR:` lines of the step (and the next line, which names the package) that survive the cut of the tail: pip lists
# one `Expected sha256` per hash of the package (up to 170), and without this the tail would lose the diagnosis of a
# tampered file.
KEPT_ERROR_LINES = 8
TIMED_OUT = 124
LOCK_NAME = ".getbrolls-setup.lock"
NOT_FOUND = 127
LOW_DISK_BYTES = 1 << 30
_PIP_FLAGS = ("--disable-pip-version-check", "--no-input", "--progress-bar", "off")
_HASHED_FLAGS = ("--require-hashes", "--only-binary", ":all:")
_UPGRADE_SPECS = ("yt-dlp[default]", "yt-dlp-ejs")
_BATCH_SAFE = re.compile(r"[A-Za-z0-9_\-=.]+")
# `PIP_NO_BINARY` would bring the sdist back (and the build tools without a hash) to the pip step.
_ENV_DROPPED = ("PYTHONPATH", "PYTHONHOME", "PIP_NO_BINARY")
# Secrets that the npm step needs: the `.npmrc` of a private registry usually reads
# `${NPM_TOKEN}`. The other `*_TOKEN`/`*_KEY` are still left out of every step.
_NPM_SECRETS = ("NPM_TOKEN",)

PIP_VERSION_FAILED = (
    "Could not install the Python dependencies: your Python is {version}, and the pinned set was validated "
    "on Python 3.11–3.14. Run getbrolls with a Python in that range, or update requirements.txt "
    "and review the whole set."
)
PYTHON_OUT_OF_RANGE = "getbrolls is running on Python {version}, which is outside the supported range (3.11 to 3.14)."
PYTHON_NO_RUNTIME = " `setup` did not build the runtime."
PYTHON_REINSTALL = " Reinstall with a Python in that range: `{command}`."
# A clone or a plugin runs with the `python3` of the PATH: a reinstall would make another copy and change nothing here.
PYTHON_FOR_PATH = "uv python install 3.13 --default"
PYTHON_ON_PATH = (
    " Put a `python3` in that range first on the PATH (for example, `{command}`) and run `setup` again in a new "
    "terminal."
)
PIP_NETWORK_FAILED = (
    "Could not download the Python dependencies: no access to the network or to the package index (PyPI, proxy, "
    "certificate). Check the connection and run `setup` again."
)
PIP_CONFLICT_FAILED = (
    "Could not install the Python dependencies: pip did not find a compatible set (a conflict between "
    "versions, or with the constraints file requirements.txt). This is not about your Python version; "
    "see `output_tail` and review the pinned set."
)
PIP_HASH_FAILED = (
    "Could not install the Python dependencies: a downloaded file does not match the sha256 pinned in {file}. "
    "Do not install it by hand: update getbrolls and run `setup` again. If it happens again, something in the "
    "network may be changing the downloads."
)
PIP_FAILED = "Could not install the Python dependencies (pip exited with {code}); see `output_tail`."
ENSUREPIP_MISSING = (
    "The Python that runs getbrolls cannot create a venv (ensurepip is missing). On Debian/Ubuntu, "
    "install the package `python3-venv` (or `python3.X-venv` for your version) and run `setup` again."
)
VENV_FAILED = "Could not create the venv (python -m venv exited with {code}); see `output_tail`."
PROBE_FAILED = "The venv was created, but yt-dlp did not respond; see `output_tail`."
STEP_TIMED_OUT = "The step `{label}` passed its time limit ({seconds} s) and was stopped."
LOCKED = "Another `setup` is installing in this folder now. Wait for it to finish, then try again."
ROOT_IS_LINK = (
    "The runtime folder ({folder}) is a link (or a junction); `setup` does not install through links. "
    "Remove the link by hand or point GB_RUNTIME_DIR to a real folder."
)
FOREIGN_BROKEN = (
    "The runtime folder ({folder}) already exists, was not created by getbrolls and is incomplete. "
    "Delete that folder or point GB_RUNTIME_DIR to another folder."
)
NOT_A_FOLDER = (
    "The runtime folder ({folder}) is a link or is not a regular folder; `setup` does not delete it. "
    "Remove the link by hand or point GB_RUNTIME_DIR to another folder."
)
PINNED = "yt-dlp is pinned by {key}: `setup` does not touch the venv."
UPGRADE_PINNED = (
    "yt-dlp is pinned by {key} (environment, .env or profile): `setup --upgrade ytdlp` only updates the managed "
    "venv. Update the yt-dlp in that path by hand or remove the variable."
)
UPGRADE_FOREIGN = "The venv in use was not created by getbrolls: `setup --upgrade ytdlp` only updates the managed venv."
UPGRADE_FAILED = "The yt-dlp update failed; the venv was rebuilt at the pinned version. {reason}"
UPGRADE_REBUILD_FAILED = (
    "The yt-dlp update failed and the venv could not be rebuilt at the pinned version: it was removed, and the "
    "yt-dlp of getbrolls is not ready. Run `{fix}` once the cause is fixed. Update: {reason} "
    "Rebuild: {rebuild}"
)
UPGRADE_UNCHANGED = (
    "yt-dlp is still at version {version}: either it is already the newest one, or the package index did not respond "
    "(network, proxy). Nothing changed in the venv."
)
VENV_BROKEN = (
    "The yt-dlp venv in use does not work (its Python cannot import yt_dlp; that Python may have been removed "
    "or updated). Run `{fix}` to rebuild the venv."
)
VENV_PIN_BROKEN = (
    "The venv in GB_VENV_PATH does not work (its Python cannot import yt_dlp). Fix that venv or remove the variable."
)
VENV_EXPECTED = (
    "The managed yt-dlp venv is only half built (marker `{status}`): the yt-dlp in PATH does not replace it. "
    "Run `{fix}`."
)
YTDLP_FROM_PATH = (
    "This yt-dlp comes from PATH, outside the getbrolls runtime. It is accepted, but its version is the one of that "
    "executable; "
    "`setup` installs the pinned version in the managed venv."
)
NPM_MISSING = (
    "npm was not found in PATH, so the Playwright CLI (Instagram) was left out. Install Node {major}+ "
    "(it includes npm) and run `setup` again."
)
NODE_MISSING = (
    "Node was not found in PATH: the Playwright CLI (Instagram) needs Node {major}+. Install it and run `setup` again."
)
NODE_TOO_OLD = (
    "The Playwright CLI (Instagram) needs Node {major}+; the Node version in PATH is {version}. Update it and "
    "run `setup` again."
)
NPM_FAILED = (
    "Could not install the Playwright CLI (npm ci exited with {code}); see `output_tail`. If there is no access to "
    "the npm registry (network, proxy, certificate), check the connection and run `setup` again."
)
TOOLS_PROBE_FAILED = "npm finished, but the Playwright CLI did not respond; see `output_tail`."
LOW_DISK = "Low disk space for the runtime folder ({free} MiB free; 1 GiB or more is recommended)."

_NETWORK_MARKERS = (
    "newconnectionerror",
    "max retries exceeded",
    "temporary failure in name resolution",
    "name or service not known",
    "nodename nor servname",
    "could not fetch url",
    "connecttimeout",
    "readtimeouterror",
    "proxyerror",
    "sslerror",
    "certificate_verify_failed",
    "network is unreachable",
    "connection refused",
)
# pip with `--require-hashes`: a file whose sha256 does not match, or a requirement with no hash at all.
_HASH_MARKERS = ("do not match the hashes", "hashes are required")
_VERSION_MARKERS = ("requires-python", "requires a different python")
# Resolution/constraint conflict: it is not the Python version nor the network.
_CONFLICT_MARKERS = ("resolutionimpossible", "conflicting dependencies", "constraint file", "constraints.txt")
# "No matching distribution" only points to Python when pip quotes its tag/version.
_PYTHON_TAG_HINTS = ("python_tag", "no wheel for tag", "different python", "python version", " cp3")

# System tool → operating system → how to install it. Only a hint: `setup` does not install it.
_NODE_HINTS = {
    "darwin": "brew install node",
    "linux": "install Node 22+ (nodejs.org or the package manager of your distribution)",
    "nt": "winget install --id OpenJS.NodeJS.LTS -e",
}
_FFMPEG_HINTS = {
    "darwin": "brew install ffmpeg",
    "linux": "sudo apt install ffmpeg",
    "nt": "winget install Gyan.FFmpeg",
}
SYSTEM_HINTS: dict[str, dict[str, str]] = {
    "ffmpeg": _FFMPEG_HINTS,
    "ffprobe": _FFMPEG_HINTS,
    "curl": {"darwin": "brew install curl", "linux": "sudo apt install curl", "nt": "winget install --id cURL.cURL -e"},
    "node": _NODE_HINTS,
    "npx": _NODE_HINTS,
    "npm": _NODE_HINTS,
}
