"""The 2.5 golden: the 2.5 command matrix in machine mode, recorded and compared byte for byte.

Each case runs the CLI in a subprocess (stdout and stderr on pipes, never on a terminal) with a
closed environment: `GB_HOME`, cache, runtime, `HOME` and `TMPDIR` inside a temporary folder,
`PATH` without tools, ffmpeg and ffprobe only through the pins `GB_FFMPEG_PATH`/`GB_FFPROBE_PATH`,
Python itself in place of yt-dlp (it refuses the flags: nothing leaves the machine) and none of the
variables of whoever runs it. The record of a case keeps argv, exit code, stdout, stderr, the files
it created, changed or deleted, and the lines it added to the logs and to the `.jsonl` diaries.

The normalization replaces only what changes between runs or machines: folders, timestamps, the date
of the run, uuids, the review epoch, milliseconds, the sha of the media that ffmpeg writes (and the
mark of the `ORIGEM.md` that names it), the versions of Python and getbrolls, what the ffmpeg build
can do and the stderr tail of a tool.
Everything else counts byte for byte.
Nothing here imports `getbrolls`: the same module records the checkout under test and the v2.5.0 tree.

    python tests/_golden.py record --cli <checkout>/scripts/gb.py --out <folder>
    python tests/_golden.py freeze-layout0 --cli <v2.5.0 tree>/scripts/gb.py
"""

import argparse
import contextlib
import dataclasses
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures" / "golden_v25"
EXPECTED = FIXTURES / "expected"
V250 = FIXTURES / "v250"
LAYOUT0 = FIXTURES / "layout0"
MEDIA = FIXTURES / "media" / "original.mp4"
ACCEPTED = FIXTURES / "accepted.json"

TEXT_SUFFIXES = {".json", ".md", ".html", ".txt", ".csv", ".lock"}
APPEND_ONLY = {"diagnostics.jsonl", "events.jsonl", "getbrolls.log"}
# The diary `events.jsonl` is project state and goes along; the log, the diagnostics and the Storyboard
# page (`review` builds it again, and it carries the logo in base64) do not.
NOT_FROZEN = {"getbrolls.log", "diagnostics.jsonl", ".command.lock", "review.html"}
# The empty rotation lock of a project's log (`work/**/brolls/.getbrolls.log.lock`) only appears where
# there is no `flock` (Windows): there is one golden for the three systems, so it stays out of the snapshot. Any
# other file with that name (the one in `$GB_HOME/logs/`, for example) goes in as always.
PLATFORM_ONLY_NAME = ".getbrolls.log.lock"
_PROJECT_LOCK_DEPTH = 4  # work/<project>/brolls/.getbrolls.log.lock


def platform_only(rel):
    """Whether `rel` (relative to the folder of the run) is the rotation lock of a project's log."""
    parts = Path(rel).parts
    return len(parts) >= _PROJECT_LOCK_DEPTH and parts[0] == "work" and parts[-2:] == ("brolls", PLATFORM_ONLY_NAME)


INLINE_TEXT_MAX = 64 * 1024
# HTML goes in only as a sha: the Storyboard page carries the logo in base64, which is not text that anyone wrote.
NEVER_INLINE = {".html"}
SNAPSHOT_ROOTS = ("work", "gbhome", "userhome")
CASE_TIMEOUT_S = 60
# Time zone of the closed environment: the date the CLI writes in the frontmatter (`date.today()`) is in this zone.
HERMETIC_TZ = "UTC"
# What the person types in the matrix (these two, the narration, the evidence, the reasons, the searches) stays as it
# was when v2.5.0 was recorded: the two recordings are compared, and another text would show up as a difference.
APPROVER = "Fixture humano"
STATEMENT = "Aprovo este trecho para o vídeo."

_TS = re.compile(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d(?:\.\d+)?(?:\+00:00|Z)?")
_STAMP = re.compile(r"\d{8}T\d{12}Z")
_UUID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}")
_SESSION = re.compile(r"gb-([0-9a-f]{8})\b")
_LOG_STAMP = re.compile(r"^\S+ (?=level=)", re.MULTILINE)
_MS = re.compile(r"\b((?:waited_|duration_)?ms=)\d+")
_DURATION_MS = re.compile(r'("duration_ms":\s*)\d+')
# The interpreter that stands in for yt-dlp in `event=op` (`python3.11`, `python3.14`, `python`) and the
# cache key that comes from the path and the date of each machine's ffmpeg.
_TARGET_PYTHON = re.compile(r"(\btarget=)python(?:3(?:\.\d+)?)?(?=\s|$)")
# On Windows the ffmpeg pin is `ffmpeg.cmd` (`ffmpeg_pin`); the log keeps the file name and drops only `.exe` from it.
_TARGET_PIN_CMD = re.compile(r"(\btarget=)ffmpeg\.cmd(?=\s|$)")
_CACHE_KEY = re.compile(r"(\btarget=\$GB_CACHE_DIR/)#[0-9a-f]{8}")
# `browser-plan` pins the npx package to the version in `package.json` (`@playwright/cli@0.1.21`); v2.5.0 gave the
# name without a version. The version changes with every bump of the package and is not behavior of the plan: the
# golden keeps the name.
_PLAYWRIGHT_PIN = re.compile(r'("@playwright/cli)@\d+\.\d+\.\d+(?=")')
_PY_VERSION = re.compile(r"(Python |\"python\":\s*\")\d+\.\d+\.\d+")
_STDERR_TAIL = re.compile(r"(; stderr: )(?:[^\"\\]|\\.)*")
# The review epoch is the sha of who approved and when: it changes in every run, like the timestamp.
_EPOCH = re.compile(r'(reviewEpoch\\?"\s*:\s*\\?")([0-9a-f]{64})')
# The mark of the texts of `entrega/`: the sha256 of a text that names the sha of a clip.
_TEXT_MARK = re.compile(r"^(fingerprint: )[0-9a-f]{64}$", re.MULTILINE)
_TRACEBACK = re.compile(r'("traceback":\s*)"(?:[^"\\]|\\.)*"')
# Separator (`/`, `\` or `\\` escaped in JSON) + a part without a slash: the `\"` that closes the string stays.
_TAIL = re.compile(r"(<(?:T|CODE)>)((?:(?:\\\\|\\|/)[^\"\s'\\/]+)+)")
# What the ffmpeg build can do and the size of what it writes change between machines.
_MACHINE_KEYS = re.compile(r'("(?:gif_bytes|sheet_labels|drawtext|labels|font)":\s*)(?:"(?:[^"\\]|\\.)*"|[^,\s}\]]+)')
# The size and the sha of the clip that ffmpeg cut depend on the ffmpeg build (container metadata), not on the
# system: only in the `event=fetch` line, and only in the comparison (the golden files stay as they were recorded).
# The shape requires a real clip: `bytes=0` and the sha of the empty file (`e3b0c44298fc`) do not count as a field.
_FETCH_LINE = re.compile(r'event=fetch [^"\n]*')
_CLIP_FIELDS = re.compile(r"\bbytes=[1-9]\d* sha256_prefix=(?!e3b0c44298fc\b)[0-9a-f]{12}\b")
# The name of Python in the suggested command: `python3` on POSIX, `python` on Windows (`_paths._interpreter`).
_INTERPRETER = re.compile(r'\bpython3?(?=(?: |",\s*")\\?"?<CODE>/scripts/gb\.py)')
# The suggested command quotes the value of an option: Windows always with double quotes (`_paths._quote_nt`, a path
# has `\\` and `:`); POSIX leaves the path without quotes and quotes text with single ones (`shlex.quote`). The golden
# keeps the POSIX spelling. It applies only after the paths have become markers and only right after an option
# `--name `: the path loses the quotes; the text of the two options that the golden shows quoted
# (`QUOTED_TEXT_OPTIONS`) gets single ones. Other double quotes stay as they are: `--statement "words"` is fixed
# message text, the same on both systems.
_NT_QUOTED_VALUE = re.compile(r'(--[\w-]+ )(\\?)"([^"\\\n]*)\2"')
# The command of the installer: each system has its own (`_paths.installer_hint`), and the golden keeps the POSIX one,
# where a plain path has no quotes.
_NT_INSTALLER = re.compile(r'powershell -ExecutionPolicy RemoteSigned -File (\\?")(<CODE>/scripts/install)\.ps1\1')
_ROOT_TAG = re.compile(r"<(?:T|CODE|PY|FFMPEG|FFPROBE)>")
QUOTED_TEXT_OPTIONS = ("--query ", "--narration ")
_VERSION_LINE = re.compile(r'^__version__ = "([^"]+)"$', re.MULTILINE)
# Today's date in the frontmatter that the CLI writes (`created:`/`updated:` of credits, README and ORIGEM).
TODAY = "<TODAY>"
# The date of the frozen layout 0 project: a fixed day in the past, like that of a 2.5 project
# created before the run. `<TODAY>` masks only what the run writes.
FROZEN_DAY = "2000-01-01"
_FRONTMATTER_DATE = re.compile(r"^((?:created|updated): )(\d{4}-\d\d-\d\d)$", re.MULTILINE)


def version_of(code_root):
    """`__version__` of the `code_root` tree, read from the text (without importing the tree)."""
    text = (Path(code_root) / "scripts" / "getbrolls" / "__init__.py").read_text(encoding="utf-8")
    found = _VERSION_LINE.search(text)
    if found is None:
        raise ValueError(f"no __version__ in {code_root}")
    return found.group(1)


def run_days(today):
    """The date of the run and the next day's: a run takes less than a minute and can cross midnight."""
    if not today:
        return ()
    first = dt.date.fromisoformat(today)
    return (first.isoformat(), (first + dt.timedelta(days=1)).isoformat())


def _posix_quoting(match):
    flag, value = match.group(1), match.group(3)
    if _ROOT_TAG.match(value):
        return flag + value
    if flag in QUOTED_TEXT_OPTIONS and "'" not in value:
        return f"{flag}'{value}'"
    return match.group(0)


def _posix_tail(match):
    return match.group(1) + re.sub(r"\\\\|\\", "/", match.group(2))


class Roots:
    """Folders and executables of the run, from the longest text to the shortest, each with its marker."""

    def __init__(self, tmp, code, executables):
        pairs = [(tmp, "<T>"), (code, "<CODE>")]
        pairs += [(path, tag) for tag, path in executables.items() if path]
        self.pairs = []
        for path, tag in pairs:
            for form in dict.fromkeys((str(path), os.path.realpath(path))):
                # Raw, escaped in JSON with raw accents, and escaped with `\uXXXX` (Windows, a user name with accents).
                for variant in dict.fromkeys(
                    (form, json.dumps(form, ensure_ascii=False)[1:-1], json.dumps(form)[1:-1])
                ):
                    self.pairs.append((variant, tag))
        self.pairs.sort(key=lambda pair: len(pair[0]), reverse=True)

    def apply(self, text):
        for raw, tag in self.pairs:
            text = text.replace(raw, tag)
        return _TAIL.sub(_posix_tail, text)


class Normalizer:
    """Replaces what varies per run or machine; uuid, epoch and sha of generated media become numbered markers."""

    def __init__(self, roots, version, today=None, windows=None):
        self.roots = roots
        # The normalizations that only Windows needs (quotes of the suggested command, name of the `.cmd` pin) apply
        # only there: on POSIX the comparison stays exact.
        self.windows = _windows() if windows is None else windows
        self.today = re.compile("|".join(rf"(?<![\d-]){re.escape(day)}(?![\d-])" for day in run_days(today)) or r"(?!)")
        self.version = re.compile(
            r'(get-brolls |getbrolls |"get_brolls":\s*"|"version":\s*")' + re.escape(version) + r'(?=[\s"(]|$)',
            re.MULTILINE,
        )
        self.uuids = {}
        self.epochs = {}
        self.binary_shas = {}

    def uuid_tag(self, match):
        return self.uuids.setdefault(match.group(0), f"<UUID:{len(self.uuids) + 1}>")

    def epoch_tag(self, match):
        return match.group(1) + self.epochs.setdefault(match.group(2), f"<EPOCH:{len(self.epochs) + 1}>")

    def session_tag(self, match):
        for value, tag in self.uuids.items():
            if value.startswith(match.group(1)):
                return f"gb-{tag}"
        return match.group(0)

    def text(self, value):
        value = _TRACEBACK.sub(r'\1"<TRACEBACK>"', value)
        value = self.roots.apply(value)
        if self.windows:
            value = _NT_QUOTED_VALUE.sub(_posix_quoting, value)
            value = _NT_INSTALLER.sub(r"bash \2.sh", value)
        value = _INTERPRETER.sub("<PYNAME>", value)
        for sha, tag in self.binary_shas.items():
            value = value.replace(sha, tag)
        value = _UUID.sub(self.uuid_tag, value)
        value = _SESSION.sub(self.session_tag, value)
        value = _EPOCH.sub(self.epoch_tag, value)
        value = _TEXT_MARK.sub(r"\1<MARK>", value)
        value = _TS.sub("<TS>", value)
        value = _STAMP.sub("<STAMP>", value)
        value = self.today.sub(TODAY, value)
        value = _LOG_STAMP.sub("", value)
        value = _MS.sub(r"\1<MS>", value)
        value = _DURATION_MS.sub(r'\1"<MS>"', value)
        value = _TARGET_PYTHON.sub(r"\1<PYNAME>", value)
        if self.windows:
            value = _TARGET_PIN_CMD.sub(r"\1ffmpeg", value)
        value = _CACHE_KEY.sub(r"\1#<CACHE>", value)
        value = _PY_VERSION.sub(r"\1<PYV>", value)
        value = _PLAYWRIGHT_PIN.sub(r"\1", value)
        value = self.version.sub(r"\1<VERSION>", value)
        value = _STDERR_TAIL.sub(r"\1<STDERR_TAIL>", value)
        return _MACHINE_KEYS.sub(r'\1"<MACHINE>"', value)

    def stream(self, raw):
        """stdout/stderr: JSON when it is JSON (one document or one line per object), otherwise lines of text."""
        if not raw.strip():
            return None
        text = self.text(raw)
        with contextlib.suppress(ValueError):
            return {"json": json.loads(text)}
        lines = text.splitlines()
        with contextlib.suppress(ValueError):
            return {"jsonl": [json.loads(line) for line in lines if line.strip()]}
        return {"text": lines}


# The key of the runtime venv is a derived digest (the sha of the requirements files, `_paths.part_sha`): it changes
# with every dependency bump and every time the hashes are generated again, while the command does not change. Only
# this field, at this path of `doctor`; the tools key (`tools`) and any other field count byte for byte. The golden
# file keeps the key of the day it was recorded (any 16 hex become the marker); the record of the run becomes the
# marker only when it has the key that the checkout computes (`venv_key`), so a wrong or old key in `doctor` still
# fails.
_VENV_KEY_PATH = ("stdout", "json", "install", "runtime", "shas")
_VENV_KEY = re.compile(r"[0-9a-f]{16}")
VENV_KEY_MARK = "<VENV_KEY>"


def _mask_venv_key(text, venv_key=None):
    """`text` with the venv key of `doctor` replaced by `<VENV_KEY>`; without that field, `text` itself.

    `venv_key=None`: any key of 16 hex (the golden file); with a value: only that key (the record of the run)."""
    try:
        record = json.loads(text)
    except ValueError:
        return text
    node = record
    for key in _VENV_KEY_PATH:
        node = node.get(key) if isinstance(node, dict) else None
    if not isinstance(node, dict) or not isinstance(node.get("venv"), str) or not _VENV_KEY.fullmatch(node["venv"]):
        return text
    if venv_key is not None and node["venv"] != venv_key:
        return text
    node["venv"] = VENV_KEY_MARK
    return json.dumps(record, ensure_ascii=False, indent=1) + "\n"


# On Windows, `private_files.make_private` records each private ACL as a `proc.run` line of `icacls` (it stays in the
# log for traceability); the golden was recorded on POSIX, where that line does not exist. Only this shape, whole and
# successful, leaves the comparison, and only from the lines added to a `getbrolls.log`: any other `proc.run` line
# (another tool, another outcome, one field more) still counts.
ICACLS_OP_LINE = re.compile(
    r"level=INFO logger=getbrolls\.effects event=op operation=proc\.run target=icacls outcome=ok "
    r"duration_ms=<MS> error_code=- error=- command=[a-z_]+ exit=0"
)


def _drop_icacls_lines(text):
    """`text` without the `ICACLS_OP_LINE` lines in `appends` of a `getbrolls.log`; with none, `text` itself."""
    try:
        record = json.loads(text)
    except ValueError:
        return text
    appends = record.get("appends") if isinstance(record, dict) else None
    if not isinstance(appends, dict):
        return text
    changed = False
    for rel, lines in appends.items():
        if not rel.endswith("getbrolls.log") or not isinstance(lines, list):
            continue
        kept = [line for line in lines if not (isinstance(line, str) and ICACLS_OP_LINE.fullmatch(line))]
        if len(kept) != len(lines):
            appends[rel] = kept
            changed = True
    return json.dumps(record, ensure_ascii=False, indent=1, sort_keys=True) + "\n" if changed else text


def comparable(text, venv_key=None):
    """The golden text as the comparison sees it: `bytes=` and `sha256_prefix=` of `event=fetch` become markers, the
    venv key of `doctor` becomes `<VENV_KEY>` (see `_mask_venv_key`) and the Windows `icacls` line goes away (see
    `ICACLS_OP_LINE`). It applies to both sides (the golden file and the serialized record); nothing else is masked."""
    text = _FETCH_LINE.sub(lambda line: _CLIP_FIELDS.sub("bytes=<N> sha256_prefix=<SHA>", line.group(0)), text)
    return _mask_venv_key(_drop_icacls_lines(text), venv_key)


def fetch_lines_without_clip_fields(text):
    """The `event=fetch` lines of `text` without `bytes=<number>` and `sha256_prefix=<12 hex>`: the mask of
    `comparable` must not hide a field that is gone."""
    return [line.group(0) for line in _FETCH_LINE.finditer(text) if not _CLIP_FIELDS.search(line.group(0))]


# The golden was recorded with an ffmpeg without the `drawtext` filter (the brew one); the apt and chocolatey ones have
# it. The run pins an ffmpeg without `drawtext`: this script passes everything on to the real ffmpeg, and it drops only
# the `drawtext` line of `-filters`, in bytes (the listing does not go through the system encoding) and with the exit
# code of the real ffmpeg.
# On POSIX the script is `ffmpeg` itself (shebang) and passes on with `execv`. On Windows `execv` returns control before
# the child ends and loses the exit code: the script `ffmpeg.py` waits for the child (`subprocess.run`) and exits with
# its code, and the `ffmpeg.cmd` beside it is what `GB_FFMPEG_PATH` points to (`.cmd` runs through CreateProcess, which
# opens it with cmd.exe).
_SHIM_BODY = """import os, subprocess, sys
real, args = {real!r}, sys.argv[1:]
if "-filters" in args:
    done = subprocess.run([real, *args], capture_output=True, check=False)
    rows = done.stdout.split(b"\\n")
    sys.stdout.buffer.write(b"\\n".join(row for row in rows if b" drawtext " not in row))
    sys.stdout.buffer.flush()
    sys.stderr.buffer.write(done.stderr)
    sys.stderr.buffer.flush()
    sys.exit(done.returncode)
{passthrough}
"""
_EXEC_PASSTHROUGH = "os.execv(real, [real, *args])"
_SPAWN_PASSTHROUGH = "sys.exit(subprocess.run([real, *args], check=False).returncode)"


def shim_source(python, real, spawn=False):
    """The text of the shim that hides the `drawtext` of `real`; `spawn` waits for the child instead of replacing the
    process (Windows). Without `spawn` the text starts with the shebang of `python`."""
    body = _SHIM_BODY.format(real=real, passthrough=_SPAWN_PASSTHROUGH if spawn else _EXEC_PASSTHROUGH)
    return body if spawn else f"#!{python}\n{body}"


def _windows():
    return os.name == "nt"


def pin_skipped_reason(tmp=None):
    """The reason why the run cannot pin ffmpeg, or `None`.

    POSIX: the shim uses Python as its shebang and does not run with a space in the path of Python. Windows: the
    `.cmd` quotes the paths, but cmd.exe would still expand a `%` inside them."""
    if _windows():
        if "%" in sys.executable or (tmp is not None and "%" in str(tmp)):
            return "% in the path of Python or of the run folder (cmd.exe would expand it)"
        return None
    if any(char.isspace() for char in sys.executable):
        return "space in the path of Python"
    return None


def _write_if_changed(path, text, newline):
    # Written once per run: the cache of the `drawtext` probe has the mtime of ffmpeg in its key.
    data = text.replace("\n", newline).encode("utf-8")
    if not path.is_file() or path.read_bytes() != data:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(data)


def ffmpeg_pin(tmp):
    """The ffmpeg of the run: the one on PATH with `drawtext` out of `-filters`, or the one on PATH as it is when
    there is no way to pin it (`pin_skipped_reason`)."""
    real = shutil.which("ffmpeg") or ""
    if not real or pin_skipped_reason(tmp):
        return real
    folder = tmp / "pin"  # outside `tmp/bin`, the PATH of the run: the `doctor` case (bare) stays without ffmpeg
    if _windows():
        script = folder / "ffmpeg.py"
        _write_if_changed(script, shim_source(sys.executable, real, spawn=True), "\n")
        launcher = folder / "ffmpeg.cmd"
        _write_if_changed(launcher, f'@"{sys.executable}" "{script}" %*\n', "\r\n")
        return str(launcher)
    shim = folder / "ffmpeg"
    _write_if_changed(shim, shim_source(sys.executable, real), "\n")
    shim.chmod(0o755)
    return str(shim)


LOCAL_APP_DATA = "userhome/AppData/Local"


def hermetic_env(tmp, bare=False):
    """Closed environment of the run; `bare` drops the ffmpeg pins (doctor and providers without tools)."""
    for name in ("bin", "userhome", "gbhome", "cache", "runtime", "tmp", LOCAL_APP_DATA):
        (tmp / name).mkdir(parents=True, exist_ok=True)
    (tmp / LOCAL_APP_DATA / "Temp").mkdir(exist_ok=True)
    # An empty `.env` through GB_ENV_FILE: the `.env` of the checkout (with API keys) never goes into the golden.
    (tmp / "empty.env").touch()
    env = {
        "PATH": str(tmp / "bin"),
        "HOME": str(tmp / "userhome"),
        "USERPROFILE": str(tmp / "userhome"),
        # The closed profile on Windows too: the `/restore` of `make_private` writes its text in
        # `%LOCALAPPDATA%\\Temp` (never in `TEMP`); without it, the ACL of the run is left half done and the line
        # comes out as `error`.
        "LOCALAPPDATA": str(tmp / LOCAL_APP_DATA),
        "GB_HOME": str(tmp / "gbhome"),
        "GB_CACHE_DIR": str(tmp / "cache"),
        "GB_RUNTIME_DIR": str(tmp / "runtime"),
        "GB_PROFILE": "off",
        "GB_ENV_FILE": str(tmp / "empty.env"),
        "GB_YTDLP_PATH": sys.executable,
        "GB_YTDLP_SLEEP": "0,0,0",
        "GB_PACE_MIN_S": "0",
        "GB_PACE_MAX_S": "0",
        "TMPDIR": str(tmp / "tmp"),
        "TEMP": str(tmp / "tmp"),
        "TMP": str(tmp / "tmp"),
        "TZ": HERMETIC_TZ,
        "LANG": "C.UTF-8",
        "LC_ALL": "C.UTF-8",
        "COLUMNS": "100",
        "NO_COLOR": "1",
        "PYTHONDONTWRITEBYTECODE": "1",
        "PYTHONHASHSEED": "0",
        "PYTHONUTF8": "1",
    }
    if not bare:
        env["GB_FFMPEG_PATH"] = ffmpeg_pin(tmp)
        env["GB_FFPROBE_PATH"] = shutil.which("ffprobe") or ""
    for key in ("SYSTEMROOT", "WINDIR", "COMSPEC", "PATHEXT"):
        if key in os.environ:
            env[key] = os.environ[key]
    # Coverage (scripts/check_coverage.py): the child is still measured. Only coverage reads this
    # variable, and its rcfile writes outside `tmp` with nothing on stdout/stderr: the golden does not change.
    if "COVERAGE_PROCESS_START" in os.environ:
        env["COVERAGE_PROCESS_START"] = os.environ["COVERAGE_PROCESS_START"]
    return env


def run_date(tmp):
    """Today's date as the CLI sees it in the closed environment (the same Python, the same time zone), in ISO."""
    done = subprocess.run(
        [sys.executable, "-I", "-c", "import datetime; print(datetime.date.today().isoformat())"],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=hermetic_env(tmp),
        check=True,
        timeout=CASE_TIMEOUT_S,
    )
    return done.stdout.strip()


COMMAND_LOCK = ".command.lock"


def file_bytes(path, windows=None):
    """The bytes of `path` as the golden keeps them. The project lock on Windows (`msvcrt`) has 1 byte `\\0`
    (`file_locks._acquire_lock`); the POSIX one (`flock`) stays empty. Only on Windows do the two count as the same:
    on POSIX a byte in the lock is a difference."""
    data = path.read_bytes()
    if (_windows() if windows is None else windows) and path.name == COMMAND_LOCK and data == b"\0":
        return b""
    return data


def snapshot(tmp):
    """{path relative to `tmp`: bytes} of the folders that the CLI may touch."""
    files = {}
    for root in SNAPSHOT_ROOTS:
        base = tmp / root
        if base.is_dir():
            for path in sorted(base.rglob("*")):
                rel = path.relative_to(tmp).as_posix()
                if path.is_file() and not path.is_symlink() and not platform_only(rel):
                    files[rel] = file_bytes(path)
    return files


def _is_text(rel, data):
    if Path(rel).suffix not in TEXT_SUFFIXES:
        return False
    try:
        data.decode("utf-8")
    except UnicodeDecodeError:
        return False
    return True


def _appended(old, new):
    return (new or b"").removeprefix(old or b"")


def file_delta(before, after, norm):
    """Files created, changed or deleted by a case; logs and diaries go in as added lines."""
    for rel, data in after.items():
        if not _is_text(rel, data) and Path(rel).name not in APPEND_ONLY:
            norm.binary_shas.setdefault(hashlib.sha256(data).hexdigest(), f"<SHA:{rel}>")
    delta, appends = {}, {}
    for rel in sorted(set(before) | set(after)):
        old, new = before.get(rel), after.get(rel)
        if old == new:
            continue
        key = norm.text(rel)
        if Path(rel).name in APPEND_ONLY:
            appends[key] = [norm.text(line) for line in _appended(old, new).decode("utf-8").splitlines()]
        elif new is None:
            delta[key] = {"removed": True}
        elif _is_text(rel, new):
            text = norm.text(new.decode("utf-8"))
            entry = {"sha256": hashlib.sha256(text.encode("utf-8")).hexdigest(), "bytes": len(text.encode("utf-8"))}
            if len(text) <= INLINE_TEXT_MAX and Path(rel).suffix not in NEVER_INLINE:
                entry["lines"] = text.splitlines()
            delta[key] = entry
        else:
            delta[key] = {"binary": True}
    return delta, appends


@contextlib.contextmanager
def project_lock_held(project):
    """Holds `brolls/.command.lock` as another getbrolls would (flock; on Windows, msvcrt)."""
    lock = project / "brolls" / ".command.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    with lock.open("a+", encoding="utf-8") as stream:
        if os.name == "nt":
            import msvcrt  # pylint: disable=import-outside-toplevel,import-error

            stream.seek(0, os.SEEK_END)
            if stream.tell() == 0:
                stream.write("\0")
                stream.flush()
            stream.seek(0)
            msvcrt.locking(stream.fileno(), msvcrt.LK_NBLCK, 1)  # pyright: ignore[reportAttributeAccessIssue]
        else:
            import fcntl  # pylint: disable=import-outside-toplevel

            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield


@contextlib.contextmanager
def library_lock_held(gbhome):
    """A `library/index.lock` just created: `learn` waits for the limit of the lock (10 s) and gives up."""
    lock = gbhome / "library" / "index.lock"
    lock.parent.mkdir(parents=True, exist_ok=True)
    lock.write_bytes(b"")
    try:
        yield
    finally:
        lock.unlink(missing_ok=True)


def review_decision(project):
    """The JSON that the Storyboard would export after approving every shot of the current page."""
    page = (project / "brolls" / "review.html").read_text(encoding="utf-8")
    found = re.search(r"window.GETBROLLS_REVIEW=(.*?);</script>", page)
    if found is None:
        raise ValueError("review.html without the embedded payload")
    payload = json.loads(found.group(1))
    payload["items"] = [{**item, "state": "approved"} for item in payload["items"]]
    target = project.parent / "decisao.json"
    target.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
    return str(target)


def materialize_layout0(tmp):
    """Copies the layout 0 project that v2.5.0 wrote to `tmp/work/layout0`, replacing `<T>` with the folder.

    The frontmatter keeps the fixed date `FROZEN_DAY`: the project is from a day before the run,
    like that of someone who comes from 2.5. `review` writes `credits.md` again with the date of the
    run, and `verify` keeps the old `created:` of `ORIGEM.md` and `README.md`.
    """
    target = tmp / "work" / "layout0"
    shutil.copytree(LAYOUT0, target)
    for path in target.rglob("*"):
        if path.is_file() and path.suffix in {".json", ".jsonl", ".md", ".html"}:
            text = path.read_text(encoding="utf-8")
            folder = json.dumps(str(tmp))[1:-1] if path.suffix != ".md" else str(tmp)
            path.write_text(text.replace("<T>", folder), encoding="utf-8", newline="\n")
    return target


def fluxo_cases(tmp, state):
    """From the empty project to the delivery: each 2.5 command, with the errors that 2.5 already gave."""
    yield from _collection_cases(tmp, state)
    yield from _side_cases(tmp, state)
    yield from _error_cases(tmp, state)


def _collection_cases(tmp, state):
    """Installation, brief and rules, and the local shot from its record to the delivery."""
    p = str(tmp / "work" / "proj")
    media = str(tmp / "work" / "media" / "original.mp4")
    # The shot names the sample beat of the `BRIEF.md` that `init-brief` writes, so that the delivery finds its beat:
    # `opening` now, `abertura` in v2.5.0 (the beat of `v250/` and of the frozen `layout0/`). To run the v2.5.0 tree
    # again (`record` or `freeze-layout0`), put `abertura` back here first.
    yield "version", ["--version"], {}
    yield "providers", ["providers"], {"bare": True}
    yield "doctor", ["doctor"], {"bare": True}
    yield "status_missing", ["status", "--project", p], {}
    yield "resolve_file", ["resolve", "--file", media, "--shot", "opening", "--project", p], {"id": "candidate"}
    cand = ["--candidate", state.get("candidate", "local:no-id"), "--project", p]
    yield "status_no_brief", ["status", "--project", p], {}
    yield "init_rules", ["init-rules", "--project", p], {}
    yield "rules", ["rules", "--project", p], {}
    yield "init_brief", ["init-brief", "--project", p], {}
    yield "brief_validate", ["brief", "--validate", "--project", p], {}
    yield "brief", ["brief", "--project", p], {}
    yield "inspect_local", ["inspect", *cand], {}
    yield "fetch_unapproved", ["fetch", *cand], {}
    yield "preview", ["preview", *cand, "--start", "0.5", "--end", "1.5", "--narration", "Linha um"], {}
    approval = ["--start", "0.5", "--end", "1.5", "--by", APPROVER, "--channel", "chat", "--statement", STATEMENT]
    yield "status_previewed", ["status", "--project", p], {}
    yield "approve", ["approve", *cand, *approval], {}
    yield "status_approved", ["status", "--project", p], {}
    yield "fetch_no_permit", ["fetch", *cand], {}
    yield "permit", ["permit", *cand, "--evidence", "Vídeo sintético de teste gerado localmente"], {}
    yield "fetch", ["fetch", *cand], {}
    yield "verify", ["verify", "--project", p], {}
    yield "review", ["review", "--project", p], {}
    yield "import_review", ["import-review", "--file", "{decision}", "--by", APPROVER, "--project", p], {}
    yield "deliver_dry", ["deliver", "--dry-run", "--project", p], {}
    yield "deliver", ["deliver", "--project", p], {}
    yield "status_done", ["status", "--project", p], {}


def _side_cases(tmp, state):
    """Memory, library, browser, queue, public URL and search, without network."""
    p = str(tmp / "work" / "proj")
    cand = ["--candidate", state.get("candidate", "local:no-id"), "--project", p]
    memory = ["--decision", "approved", "--reason", "Serve na abertura", "--by", APPROVER]
    yield "remember", ["remember", *cand, *memory], {}
    yield "references", ["references", "--project", p], {}
    search = ["--query", "foguete decolando", "--provider", "youtube", "--outcome", "hit"]
    yield "learn", ["learn", *search, "--project", p], {}
    yield "library", ["library", "--search", "foguete", "--project", p], {}
    yield "browser_plan", ["browser-plan", "--url", "https://example.org/noticia", "--project", p], {}
    reel = ["--provider", "instagram", "--url", "https://www.instagram.com/reel/ABC123/"]
    yield "queue_add", ["queue", "--action", "add", *reel, "--project", p], {}
    yield "queue_next", ["queue", "--action", "next", "--project", p], {"id": "queue_item"}
    item = state.get("queue_item", "no-id")
    yield "queue_mark", ["queue", "--action", "mark", "--id", item, "--done", "--project", p], {}
    yield "queue_status", ["queue", "--action", "status", "--project", p], {}
    yield "resolve_url", ["resolve", "--url", "https://www.youtube.com/watch?v=aaaaaaaaaaa", "--project", p], {}
    yield "status_url", ["status", "--project", p], {}
    yield "search_dry", ["search", "--provider", "youtube", "--query", "foguete", "--dry-run", "--project", p], {}
    yield "reject", ["reject", *cand, "--reason", "Troca de plano"], {}
    yield "serve_stop", ["serve", "--stop", "--project", p], {}


def _error_cases(tmp, state):
    """Usage, data and lock errors that 2.5 already returned."""
    p = str(tmp / "work" / "proj")
    cand = ["--candidate", state.get("candidate", "local:no-id"), "--project", p]
    yield "err_unknown_flag", ["status", "--projct", p], {}
    yield "err_missing_project", ["status"], {}
    # An invalid int value: the argparse message does not depend on how the Python version quotes the options.
    yield "err_bad_int", ["library", "--search", "x", "--limit", "abc", "--project", p], {}
    yield "err_missing_candidate", ["fetch", "--candidate", "local:nao-existe", "--project", p], {}
    yield "err_project_locked", ["reject", *cand], {"hold": "project"}
    miss = ["--query", "trava", "--provider", "youtube", "--outcome", "miss"]
    yield "err_library_locked", ["learn", *miss, "--project", p], {"hold": "library"}


def layout0_cases(tmp, state):
    """The layout 0 project that v2.5.0 left on disk, read and continued by the CLI under test."""
    p = str(tmp / "work" / "layout0" / "proj")
    yield "l0_status", ["status", "--project", p], {}
    yield "l0_brief", ["brief", "--project", p], {}
    yield "l0_verify", ["verify", "--project", p], {}
    yield "l0_review", ["review", "--project", p], {}
    yield "l0_deliver_dry", ["deliver", "--dry-run", "--project", p], {}
    yield "l0_deliver", ["deliver", "--project", p], {}
    yield "l0_status_done", ["status", "--project", p], {}


SCENARIOS = {"fluxo": fluxo_cases, "layout0": layout0_cases}


def _remember(record, options, state):
    payload = (record["stdout"] or {}).get("json") or {}
    if options.get("id") == "candidate":
        state["candidate"] = payload.get("id", "local:no-id")
    if options.get("id") == "queue_item":
        state["queue_item"] = (payload.get("item") or {}).get("id", "no-id")


def _run_one(cli_argv, tmp, argv, options):
    env = {**hermetic_env(tmp, bare=options.get("bare", False)), **options.get("env", {})}
    with contextlib.ExitStack() as holds:
        if options.get("hold") == "project":
            holds.enter_context(project_lock_held(tmp / "work" / "proj"))
        if options.get("hold") == "library":
            holds.enter_context(library_lock_held(tmp / "gbhome"))
        return subprocess.run(
            [*cli_argv, *argv],
            capture_output=True,
            text=True,
            encoding="utf-8",
            env=env,
            cwd=tmp / "work",
            check=False,
            timeout=CASE_TIMEOUT_S,
        )


@dataclasses.dataclass(frozen=True)
class Run:
    """One run: the CLI that runs, the temporary folder and the normalizer that collects the markers."""

    cli_argv: list
    tmp: Path
    norm: Normalizer


def _record_case(run, case, argv, options):
    """Runs one case and returns the normalized record (with the file delta it caused)."""
    norm = run.norm
    before = snapshot(run.tmp)
    done = _run_one(run.cli_argv, run.tmp, argv, options)
    files, appends = file_delta(before, snapshot(run.tmp), norm)
    return {
        "case": case,
        "argv": [norm.text(arg) for arg in argv],
        "exit": done.returncode,
        "stdout": norm.stream(done.stdout),
        "stderr": norm.stream(done.stderr),
        "files": files,
        "appends": appends,
    }


# The fixed salt of the run's `$GB_HOME`: the names that `event=op` shows as `#<hash>` come out the same in
# every run and on every machine. Only the golden run plants it; a real installation draws its own.
LOG_SALT_FILE = ".log-salt"
LOG_SALT = "0" * 64


def plant_log_salt(gbhome):
    """Writes the fixed salt in `gbhome` (0600) before the first case, so that it does not count as a new file."""
    gbhome.mkdir(parents=True, exist_ok=True)
    salt = gbhome / LOG_SALT_FILE
    salt.write_text(LOG_SALT + "\n", encoding="utf-8")
    salt.chmod(0o600)


def record_scenario(cli_argv, code_root, scenario, tmp, stop_after=None):
    """Runs the cases of `scenario` with the CLI `cli_argv` in `tmp`; returns the normalized records.

    The cases come from a generator: the argv of a case is only built after the previous one ran,
    so the candidate id and the queue item id arrive through `state`.
    """
    (tmp / "work" / "proj").mkdir(parents=True, exist_ok=True)
    (tmp / "work" / "media").mkdir(parents=True, exist_ok=True)
    shutil.copy2(MEDIA, tmp / "work" / "media" / "original.mp4")
    plant_log_salt(tmp / "gbhome")
    today = run_date(tmp)
    if scenario == "layout0":
        materialize_layout0(tmp)
    executables = {"<PY>": sys.executable, "<FFMPEG>": ffmpeg_pin(tmp), "<FFPROBE>": shutil.which("ffprobe")}
    run = Run(cli_argv, tmp, Normalizer(Roots(tmp, code_root, executables), version_of(code_root), today=today))
    state, records = {}, []
    for case, planned, options in SCENARIOS[scenario](tmp, state):
        argv = [review_decision(tmp / "work" / "proj") if arg == "{decision}" else arg for arg in planned]
        record = _record_case(run, case, argv, options)
        _remember(record, options, state)
        records.append(record)
        if case == stop_after:
            break
    return records


def serialize(record):
    """The exact text of a record on disk: what the test compares byte for byte."""
    return json.dumps(record, ensure_ascii=False, indent=1, sort_keys=True) + "\n"


def dump(records, folder):
    """Writes one file per case in `folder` and deletes a case that left the matrix."""
    folder.mkdir(parents=True, exist_ok=True)
    names = {f"{record['case']}.json" for record in records}
    for stale in folder.glob("*.json"):
        if stale.name not in names:
            stale.unlink()
    for record in records:
        (folder / f"{record['case']}.json").write_text(serialize(record), encoding="utf-8", newline="\n")


def freeze_text(text, roots, today):
    """The text of a frozen project file: folders become `<T>`; today's date in the frontmatter, `FROZEN_DAY`."""
    text = roots.apply(text)
    if "<CODE>" in text:
        raise ValueError("the file names the installation; the frozen project must not")
    days = run_days(today)
    return _FRONTMATTER_DATE.sub(
        lambda found: found.group(1) + (FROZEN_DAY if found.group(2) in days else found.group(2)), text
    )


def freeze_layout0(cli_argv, code_root, target=LAYOUT0):
    """Writes to `target` the project that the CLI `cli_argv` (v2.5.0) leaves after the `verify` of the flow."""
    with tempfile.TemporaryDirectory(prefix="gb-golden-") as raw:
        tmp = Path(raw)
        today = run_date(tmp)
        record_scenario(cli_argv, code_root, "fluxo", tmp, stop_after="verify")
        roots = Roots(tmp, code_root, {})
        if target.exists():
            shutil.rmtree(target)
        source = tmp / "work" / "proj"
        for path in sorted(source.rglob("*")):
            if not path.is_file() or path.name in NOT_FROZEN:
                continue
            frozen = target / "proj" / path.relative_to(source)
            frozen.parent.mkdir(parents=True, exist_ok=True)
            data = path.read_bytes()
            if _is_text(path.name, data):
                try:
                    text = freeze_text(data.decode("utf-8"), roots, today)
                except ValueError as exc:
                    raise ValueError(f"{path.name}: {exc}") from exc
                frozen.write_text(text, encoding="utf-8", newline="\n")
            else:
                frozen.write_bytes(data)


def main(argv=None):
    parser = argparse.ArgumentParser(description="Records the 2.5 golden with the given CLI.")
    sub = parser.add_subparsers(dest="command", required=True)
    record = sub.add_parser("record", help="Records the two runs (fluxo and layout0) in --out")
    record.add_argument("--cli", required=True, help="scripts/gb.py of the tree that runs")
    record.add_argument("--out", required=True, help="Folder that receives <run>/<case>.json")
    freeze = sub.add_parser("freeze-layout0", help="Freezes in fixtures the layout 0 project of the given CLI")
    freeze.add_argument("--cli", required=True, help="scripts/gb.py of the v2.5.0 tree")
    args = parser.parse_args(argv)
    # The `gb.py` of any tree (v2.5.0, for example), not the CLI under test: for that reason it does
    # not go through `_paths.CLI_ARGV`, which in wheel mode would replace the tree with the installed package.
    script = Path(args.cli).resolve()
    tree_argv = [sys.executable, str(script)]
    if args.command == "freeze-layout0":
        freeze_layout0(tree_argv, script.parents[1])
        sys.stdout.write(json.dumps({"layout0": str(LAYOUT0.relative_to(ROOT))}) + "\n")
        return 0
    out = Path(args.out).resolve()
    for scenario in SCENARIOS:
        with tempfile.TemporaryDirectory(prefix="gb-golden-") as raw:
            records = record_scenario(tree_argv, script.parents[1], scenario, Path(raw))
        dump(records, out / scenario)
        sys.stdout.write(json.dumps({"scenario": scenario, "cases": len(records)}) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
