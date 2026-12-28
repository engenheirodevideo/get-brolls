"""Explicit .env loading: no interpolation, evaluation or secret output."""

# pylint: disable=missing-function-docstring,cyclic-import
# Legacy: an occurrence in `settings` that was already there (same body as the code before 2.6.0).
# `cyclic-import` comes from the cycle getbrolls.config <-> getbrolls.env_loader: `env_loader` imports this module,
# and a bridge function (`installed_env`) looks it up from here with a late import, inside a function, on purpose;
# pylint only allows R0401 to be suppressed in the module (the message is reported once for the whole project, not per
# line).

import os
from pathlib import Path

from . import labels
from ._paths import strict_exists, strict_is_dir, strict_is_file
from .errors import EnvReadError, UsageError

# Floating point slack for comparing a range with the preview limit. `16.1 - 6.1` gives 10.000000000000002 in binary:
# without the slack, the `--end` that `inspect` itself suggests would be refused by `preview` right after. A range
# equal to the limit is valid.
CAP_EPSILON = 1e-6

KEYS = {
    "GB_GIF_SCOPE",
    "GB_RULES_FILE",
    # Alternative path of the project's BRIEF.md; default `<project>/BRIEF.md`.
    "GB_BRIEF_FILE",
    # Personal folder of the skill (global RULES.md and library); default ~/.getbrolls.
    "GB_HOME",
    # `off` turns off reading and writing the global library.
    "GB_LIBRARY",
    # List of plugin ids separated by commas: it only filters the enabled ones with a valid pin in plugins.json (it
    # never loads one without a pin). `off` turns all of them off.
    "GB_PLUGINS",
    "PEXELS_API_KEY",
    "PIXABAY_API_KEY",
    "YOUTUBE_API_KEY",
    "GB_PREVIEW_MODE",
    "GB_GIF_WIDTH",
    "GB_GIF_FPS",
    "GB_GIF_COLORS",
    "GB_GIF_MAX_MB",
    "GB_PREVIEW_MAX_SECONDS",
    # Limit of the scan of the whole video in `preview --scan`, in seconds.
    "GB_SCAN_MAX_SECONDS",
    "GB_STATIC_FRAMES",
    "GB_YTDLP_PATH",
    "GB_VENV_PATH",
    # Folder with `.venv/` (yt-dlp) and `.tools/` (Playwright); default
    # `$GB_HOME/runtime/<version of the dependencies>/`, and the checkout uses the ones in its own folder.
    "GB_RUNTIME_DIR",
    "GB_FFMPEG_PATH",
    "GB_FFPROBE_PATH",
    # TrueType font that labels the contact sheet (CLI and Bash helpers for YouTube).
    "GB_FONT_FILE",
    # Pacing of the social queue (`queue`): the pause between items and the limits per provider.
    "GB_PACE_MIN_S",
    "GB_PACE_MAX_S",
    "GB_MAX_PER_HOUR",
    "GB_MAX_PER_DAY",
    # Pauses of yt-dlp between requests: "requests,min,max" in seconds.
    "GB_YTDLP_SLEEP",
    # Seconds that a command waits for a project held by another one before `LOCKED`; default 0 (refuses at once).
    "GB_LOCK_WAIT_S",
    # `1` makes `deliver` copy instead of hardlinking: independent copies, safe to edit.
    "GB_DELIVERY_COPY",
    # Folder of the local cache (drawtext, HTTP responses); default ~/.cache/getbrolls. GETBROLLS_CACHE_DIR (old name)
    # still works from the real environment, but only the new name is accepted in `.env`.
    "GB_CACHE_DIR",
    # Level of getbrolls.log: DEBUG, INFO, WARNING, ERROR or off. Default INFO.
    "GB_LOG_LEVEL",
    # `1` mirrors the lines of getbrolls.log to stderr, before the JSON envelope.
    "GB_LOG_STDERR",
    # `json` forces the machine output; today every output is already JSON, and any other value changes nothing.
    "GB_OUTPUT",
}

# Only from the process environment; never in a .env. `GB_PROFILE` (path of the getbrolls.toml or `off`) and
# `GB_PROFILE_SHA256` (the sha that the parent process checked) pass the profile already activated to the children:
# from a .env, they would forge the trust in the profile.
PROCESS_ONLY_KEYS = frozenset({"GB_ENV_FILE", "GB_PROFILE", "GB_PROFILE_SHA256"})

# Suffixes that mark a variable as a secret: none of them has a reason to reach a child process that never talks to a
# provider.
SECRET_ENV_SUFFIXES = ("_API_KEY", "_TOKEN", "_SECRET")

# Whoever starts the background server (`serve.start_background`) puts this in the child's environment, already
# without the secrets (`SECRET_ENV_SUFFIXES`). The child also reads the `.env` when it starts; with the marker, the
# `serve` command does not bring back the secret keys that the parent removed (`load_environment`). The other settings
# of the `.env` apply as in any process. The value is a token for internal use, checked for equality: the variable
# exported by hand (`=0`, `=1`) does not make any other command lose its keys.
SERVE_CHILD_ENV = "GETBROLLS_SERVE_LOG_FILTER"
SERVE_CHILD_TOKEN = "serve-child"  # noqa: S105 - internal marker, not a password

LOG_LEVELS = ("DEBUG", "INFO", "WARNING", "ERROR")

# Optional pins: an explicit path always wins over the usual discovery.
TOOL_PATH_KEYS = {
    "ffmpeg": "GB_FFMPEG_PATH",
    "ffprobe": "GB_FFPROBE_PATH",
    "yt-dlp": "GB_YTDLP_PATH",
}
PATH_KEYS = (*TOOL_PATH_KEYS.values(), "GB_VENV_PATH")


# A plugin can only receive from the `.env` variables of its own namespace, `<ID_IN_UPPERCASE>_...` (example:
# `BANCO_HTTP_TOKEN` of the plugin `banco_http`), never one of the core (`KEYS`, `GB_*`). And these variables NEVER go
# to `os.environ`: they stay in a map of the core (`_PLUGIN_ENV`) that only the `api.env` of the plugin that owns them
# reads, through `plugin_env_value`. Subprocesses (ffmpeg, yt-dlp, git, playwright), OpenSSL and Python's `ssl` do not
# see a value from a plugin's `.env`, which removes the whole class of
# `GIT_SSH_COMMAND`/`XDG_CONFIG_HOME`/`OPENSSL_CONF`, not just a list of names.
_PLUGIN_ENV: dict[str, tuple[str, str]] = {}

# Variables that system tools read. They are no longer refused (the value never reaches the environment); they only
# give a warning in the preview of enable/install/check and when the `.env` is read.
TOOLCHAIN_ENV_PREFIXES = (
    "LD_",
    "DYLD_",
    "GIT_",
    "PYTHON",
    "NODE_",
    "NPM_",
    "PIP_",
    "HTTP_",
    "HTTPS_",
    "SSL_",
    "SSH_",
    "GPG_",
    "JAVA_",
    "CURL_",
    "REQUESTS_",
    "PERL",
    "RUBY",
    "BASH_",
    "ZSH",
    "LUA_",
    "GEM_",
    "BUNDLE_",
    "CARGO_",
    "RUSTUP_",
    "DOCKER_",
    "FFMPEG_",
    "YTDLP_",
    "YT_DLP_",
    "OPENSSL_",
    "XDG_",
    "PLAYWRIGHT_",
    "DENO_",
    "FONTCONFIG_",
)
TOOLCHAIN_ENV_KEYS = frozenset(
    {
        "ENV",
        "BASH_ENV",
        "SSLKEYLOGFILE",
        "ALL_PROXY",
        "NO_PROXY",
        "FTP_PROXY",
        "FFREPORT",
        "PATH",
        "HOME",
        "SHELL",
        "TMPDIR",
        "TEMP",
        "TMP",
        "IFS",
        "PS4",
        "EDITOR",
        "VISUAL",
        "PAGER",
        "BROWSER",
    }
)


def core_env_key(key):
    """Variable recognized by the core (`GB_*` or listed in `KEYS`)."""
    return key in KEYS or key.startswith("GB_")


def toolchain_env_key(key):
    """Variable that a system tool reads (`GIT_SSH_COMMAND`, `XDG_CONFIG_HOME`, `OPENSSL_CONF`, `HTTPS_PROXY`...). It
    only gives a warning: from a plugin's `.env` it never reaches the environment, so it does not change the behavior
    of any tool."""
    return key in TOOLCHAIN_ENV_KEYS or key.startswith(TOOLCHAIN_ENV_PREFIXES)


def plugin_env_value(plugin_id, key):
    """Value that the `.env` kept for `key`, only if `plugin_id` is its owner; otherwise `None`."""
    owner, value = _PLUGIN_ENV.get(key, (None, None))
    return value if owner == plugin_id else None


def env_is_set(key, owner=None):
    """Does the variable of the source have a value? For `doctor`/`providers`/BRIEF to say whether a source is
    configured. The process environment counts; a plugin's `.env` only counts when `owner` (the owner of the source
    that declares `key`) is the same plugin that owns the value: a plugin that declares as its `env_key` a variable
    from the namespace of another one does not appear as "configured" with someone else's secret."""
    return bool(os.environ.get(key)) or (owner is not None and bool(plugin_env_value(owner, key)))


def env_namespace_owner(key, plugin_ids):
    """Id of the plugin whose prefix `<ID>_` contains `key` (the longest one wins), or `None`."""
    owner = None
    for plugin_id in plugin_ids:
        if key.startswith(plugin_id.upper() + "_") and (owner is None or len(plugin_id) > len(owner)):
            owner = plugin_id
    return owner


def _typed_env(source, path):
    """The `.env` path as the person typed it (`--env-file`, `GB_ENV_FILE`), or `None` when getbrolls found it."""
    if source == "GB_ENV_FILE":
        return os.environ.get("GB_ENV_FILE") or str(path)
    return str(path) if source == "flag" else None


def _env_shown(path, typed):
    return typed if typed is not None else labels.shown(path)


def _read_env_text(path, typed=None):
    """Text of the `.env` in UTF-8, with or without a BOM (the "UTF-8 with BOM" of Notepad).

    Another encoding (UTF-16, cp1252 with accents) is a usage error with a readable message and the reason
    `env_encoding`, instead of Python's codec error. A file that exists but does not open is `EnvReadError`, with its
    path."""
    try:
        return path.read_text(encoding="utf-8-sig")
    except OSError as exc:
        error = EnvReadError(exc.errno, exc.strerror, str(path))
        error.shown = _env_shown(path, typed)  # the IO_ERROR message names the file this way
        raise error from None
    except UnicodeDecodeError:
        raise UsageError(
            f".env: {_env_shown(path, typed)} is not in UTF-8. Save the file as UTF-8 and try again.",
            reason="env_encoding",
        ) from None


def _parse_env(path, typed=None):
    for number, raw_line in enumerate(_read_env_text(path, typed).splitlines(), 1):
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        if "=" not in line:
            raise ValueError(f".env: line {number} is not valid.")
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if value[:1] in ('"', "'"):
            if len(value) < 2 or value[-1] != value[0]:  # noqa: PLR2004 - a pair of quotes: opening + closing
                raise ValueError(f".env: the quotes on line {number} are not valid.")
            value = value[1:-1]
        yield number, key, value


def cache_dir_alias_in_use():
    """`GETBROLLS_CACHE_DIR` is what decides the cache folder (`GB_CACHE_DIR` missing or empty)."""
    return not os.environ.get("GB_CACHE_DIR") and bool(os.environ.get("GETBROLLS_CACHE_DIR"))


# Core key → value that a `.env` put in the environment of this process (never what was already there).
_ENV_APPLIED: dict[str, str] = {}


def _is_home_env(path, gb_home_value):
    """The file is the `.env` of the personal folder: the current one, or the one its `GB_HOME` line would set.

    It compares resolved paths, not the route that brought the file: `$GB_HOME/.env` read through `GB_ENV_FILE` or
    `--env-file` is still the `.env` of `$GB_HOME`.
    """
    from . import _paths  # late import: `_paths` imports this module inside functions

    target = Path(path).resolve()
    homes = (_paths.gb_home(), Path(gb_home_value).expanduser()) if gb_home_value else (_paths.gb_home(),)
    return any(target == (home / ".env").resolve() for home in homes)


def _refuse_env_entries(entries, source, path=None):
    """Refuse, before anything is exported, the keys that a `.env` cannot set."""
    for number, key, value in entries:
        if key in PROCESS_ONLY_KEYS:
            raise UsageError(
                f".env: {key} (line {number}) only works in the process environment; remove the line from .env.",
                reason="env_process_only_key",
            )
        if key == "GB_HOME" and (source == "gb_home" or (path is not None and _is_home_env(path, value))):
            raise UsageError(
                f".env in $GB_HOME: GB_HOME (line {number}) cannot be set here; the personal folder comes "
                "from the process environment or from the default ~/.getbrolls. Remove the line.",
                reason="env_gb_home",
            )


def is_serve_child(args):
    """This is the background server: command `serve`, with the marker token put in the environment by the parent."""
    return getattr(args, "command", None) == "serve" and os.environ.get(SERVE_CHILD_ENV) == SERVE_CHILD_TOKEN


# What loading the `.env` needs from the profile, the plugin loader and the runtime lives in `env_loader` (a layer
# above). `installed_env` still answers here for the plugin loader (`sdk.loader`, below `env_loader`), which reads it
# from `config`; it only passes the call on: `env_loader` imports this module, so the way back is a late lookup,
# inside a function.
def installed_env():
    """Pass the call on to `env_loader.installed_env`."""
    from . import env_loader  # late import: `env_loader` imports this module

    return env_loader.installed_env()


def _pinned(key):
    """Trimmed value of the pin, or None when the variable is unset or empty."""
    return (os.environ.get(key) or "").strip() or None


class PinError(ValueError):
    """A `GB_*_PATH` variable that points to the wrong place.

    The message hides the path here, and not later: in a whole sentence nothing says where a path with spaces ends, and
    the rest of the sentence went away with it. `note` has the path in full, for `doctor`, which shows the real ones."""

    def __init__(self, key, value, reason):
        super().__init__(f"{key}: {labels.for_log(value)} {reason}")
        self.key = key
        self.note = f"{key}: {value} {reason}"


def executable_override(key):
    """Executable pinned by key, resolved to an absolute path; None when unset."""
    value = _pinned(key)
    if value is None:
        return None
    # Absolute before it is validated: the pin cannot depend on the current folder.
    path = Path(value).expanduser().resolve()
    if not strict_is_file(path):
        detail = "is not an executable file" if strict_exists(path) else "does not exist"
        raise PinError(key, value, f"{detail}. Point it to the right executable or remove the variable.")
    # On Windows, whether a file is executable comes from the extension; os.access(X_OK) accepts any readable one.
    if os.name != "nt" and not os.access(path, os.X_OK):
        raise PinError(key, value, "is not executable. Fix the permissions or remove the variable.")
    return str(path)


def venv_override():
    """Directory pinned by GB_VENV_PATH, resolved to an absolute path; None when unset."""
    value = _pinned("GB_VENV_PATH")
    if value is None:
        return None
    path = Path(value).expanduser().resolve()
    if not strict_is_dir(path):
        reason = "is not an existing folder. Point it to the .venv folder or remove the variable."
        raise PinError("GB_VENV_PATH", value, reason)
    return path


def tool_path(name):
    """Executable name honouring its GB_*_PATH pin; unchanged when unset."""
    key = TOOL_PATH_KEYS.get(name)
    if not key:
        return name
    return executable_override(key) or name


def pin_override(key):
    """Resolved value of one GB_*_PATH pin, whatever kind of path it holds."""
    return venv_override() if key == "GB_VENV_PATH" else executable_override(key)


def active_overrides():
    """Validated GB_*_PATH pins currently in effect, for doctor reporting."""
    resolved = {key: pin_override(key) for key in PATH_KEYS}
    return {key: str(value) for key, value in resolved.items() if value}


def cache_root():
    """Folder of the local cache: GB_CACHE_DIR wins; GETBROLLS_CACHE_DIR is the old fallback.

    An empty string counts as "not set" (the `or` falls to the old name, and then to the default). This is on purpose:
    a variable exported empty must not force the cache to the root.
    """
    value = os.environ.get("GB_CACHE_DIR") or os.environ.get("GETBROLLS_CACHE_DIR")
    return Path(value) if value else Path.home() / ".cache" / "getbrolls"


def log_level():
    """Validated GB_LOG_LEVEL: DEBUG/INFO/WARNING/ERROR, or `OFF` to disable getbrolls.log.

    Same validation style as the rest of this module: an unrecognised value is a
    clear ValueError, not a silent fallback.
    """
    value = (os.getenv("GB_LOG_LEVEL") or "INFO").strip().upper()
    if value == "OFF":
        return "OFF"
    if value not in LOG_LEVELS:
        raise ValueError("GB_LOG_LEVEL: use DEBUG, INFO, WARNING, ERROR or off.")
    return value


def _setting(key, default):
    """Value of a preview setting; empty (or only spaces) means the default.

    `GB_GIF_WIDTH=` in a `.env` is "not set", as it already was for `GB_LOG_LEVEL` and `GB_CACHE_DIR`: never an error
    that brings down every command."""
    return (os.getenv(key) or "").strip() or default


LOCK_WAIT_MAX_S = 3600.0


def lock_wait_s():
    """Validated GB_LOCK_WAIT_S: seconds to wait for a project another command holds; empty or unset is 0.

    Same style as the other numeric settings: a clear ValueError naming the key, never a silent fallback."""
    text = _setting("GB_LOCK_WAIT_S", "0")
    try:
        value = float(text)
    except ValueError:
        raise ValueError("GB_LOCK_WAIT_S: use a number of seconds.") from None
    if not 0 <= value <= LOCK_WAIT_MAX_S:
        raise ValueError(f"GB_LOCK_WAIT_S: allowed range 0–{int(LOCK_WAIT_MAX_S)} seconds.")
    return value


def settings():
    def integer(key, default, lo, hi):
        try:
            value = int(_setting(key, str(default)))
        except ValueError:
            raise ValueError(key + ": use a whole number.") from None
        if not lo <= value <= hi:
            raise ValueError(f"{key}: allowed range {lo}–{hi}.")
        return value

    # Validated here too, like every other setting, so a bad GB_LOG_LEVEL fails
    # the command fast with the same shape as any other invalid .env value. The
    # logging setup itself (logs.configure()) re-reads it independently and
    # never raises — see logs.py for why.
    log_level()
    mode = _setting("GB_PREVIEW_MODE", "gif")
    if mode not in ("gif", "static"):
        raise ValueError("GB_PREVIEW_MODE: use gif or static.")
    scope = _setting("GB_GIF_SCOPE", "broll")
    if scope not in ("broll", "full"):
        raise ValueError("GB_GIF_SCOPE: use broll or full.")
    return {
        "scope": scope,
        "mode": mode,
        "width": integer("GB_GIF_WIDTH", 360, 160, 720),
        "fps": integer("GB_GIF_FPS", 8, 2, 18),
        "colors": integer("GB_GIF_COLORS", 128, 32, 256),
        "max_mb": integer("GB_GIF_MAX_MB", 5, 1, 30),
        "max_seconds": integer("GB_PREVIEW_MAX_SECONDS", 10, 1, 30),
        "frames": integer("GB_STATIC_FRAMES", 12, 1, 30),
        "scan_max_seconds": integer("GB_SCAN_MAX_SECONDS", 900, 30, 7200),
    }
