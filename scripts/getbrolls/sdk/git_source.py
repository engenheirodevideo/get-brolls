"""Git origin of a plugin: `GitSource`, validation and the hardened git that `install` uses.

An origin is a regular folder (`FolderSource`) or a git repository (`GitSource`): an `https://…` URL without
credentials, `git@host:path`, or a local folder that is a repository (a real `.git`, or a *bare* repository).
`commit`, `ref` and `subdir` are validated here, before any git process runs: a value that starts with `-` would
become a git option, and `..`/`//` are not valid in a ref name.

Every git process goes out through `run_git`, with the clean environment (`git_env`) and the `GIT_HARDENING`
configuration on the command line.
"""

import contextlib
import errno
import logging
import os
import re
import shutil
import subprocess
import time
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

from .. import effects, labels, logs
from .._paths import strict_is_dir, strict_is_file
from ..runtime import force_rmtree, stderr_tail
from .files import is_link
from .loader import VCS_DIRNAMES

_log = logs.get("sdk")

GIT_URL_RE = re.compile(r"(https://\S+|git@[A-Za-z0-9.-]+:\S+)")
GIT_TIMEOUT_S = 120
# Only the full sha (SHA-1, 40 lowercase hex): an abbreviated one is ambiguous, an uppercase one is another spelling
# of the same object, and SHA-256 repositories are left for a future version.
COMMIT_RE = re.compile(r"[0-9a-f]{40}")
REF_MAX_CHARS = 200
# Accepted ref name: it starts with a letter or digit (never `-`, which would become a git option, nor `/` or `.`) and
# only uses safe ASCII; `_ref_problem` refuses the rest of what `git check-ref-format` refuses (`..`, `//`, `@{`,
# `.lock`, a component that starts with a dot).
REF_RE = re.compile(r"[A-Za-z0-9][A-Za-z0-9._/+-]*")
# Path inside the repository (`--subdir`, the file of `fetch_file`): safe ASCII components separated by `/`, without
# `\\`, `:`, spaces, an absolute path or accents (which would change form between systems); `.`, `..` and a VCS folder
# are refused separately, in `validate_repo_path`.
SUBDIR_RE = re.compile(r"[A-Za-z0-9._-]+(?:/[A-Za-z0-9._-]+)*")
SUBDIR_MAX_CHARS = 255


class GitSource(NamedTuple):
    """Git repository pinned by commit.

    `repo` is the URL (`https://…`, `git@host:path`) or the absolute path of a local folder that is a repository. A
    missing `commit` is resolved from `ref` (missing means `HEAD`); `subdir` is the plugin folder inside the
    repository."""

    repo: str
    commit: str | None = None
    ref: str | None = None
    subdir: str | None = None


class FolderSource(NamedTuple):
    """Regular local folder (no git repository), copied as it is."""

    path: str


Source = GitSource | FolderSource


def is_remote(repo):
    """Is `repo` a URL (`https://`, `git@`)? Otherwise it is a local folder."""
    return repo.startswith(("https://", "git@"))


def is_ssh(repo):
    """Does `repo` use SSH (`git@host:path`)?"""
    return repo.startswith("git@")


def repo_host(repo):
    """The host of `repo` for the log: the one of `https://host/…` or `git@host:…`, `local` for a folder.

    Never the path or the whole URL: it can carry the name of a client or of a project.
    """
    if repo.startswith("https://"):
        return urlsplit(repo).hostname or "-"
    if is_ssh(repo):
        return repo[len("git@") :].split(":", 1)[0] or "-"
    return "local"


def _refused(reason, exc):
    """Record the refusal (`git_source_refused`, with `reason` and the `error_code` of the error) and return `exc`."""
    return logs.refusal(_log, "git_source_refused", exc, reason=reason)


def validate_commit(commit):
    """`commit` as it came, if it is the full sha of 40 lowercase hex characters."""
    if not isinstance(commit, str) or not COMMIT_RE.fullmatch(commit):
        raise _refused(
            "commit_format",
            ValueError(
                "--commit must be the full sha of the commit: 40 lowercase hexadecimal characters "
                "(git rev-parse <ref>)."
            ),
        )
    return commit


def _ref_problem(ref):
    if len(ref) > REF_MAX_CHARS:
        return f"it has more than {REF_MAX_CHARS} characters"
    if not REF_RE.fullmatch(ref):
        return "use only letters, digits and . _ / + -, starting with a letter or digit"
    if ".." in ref or "//" in ref or "@{" in ref:
        return "it cannot have '..', '//' or '@{'"
    if ref.endswith(("/", ".")):
        return "it cannot end in '/' or '.'"
    for part in ref.split("/"):
        if part.startswith(".") or part.endswith(".lock"):
            return "no part can start with '.' or end in '.lock'"
    return None


def validate_ref(ref):
    """`ref` as it came (branch, tag, `HEAD` or `refs/…`), if it is a safe ref name."""
    problem = "it is empty" if not isinstance(ref, str) or not ref else _ref_problem(ref)
    if problem:
        raise _refused("ref_format", ValueError(f"--ref is not valid ({problem}): {str(ref)[:80]!r}."))
    return ref


def validate_repo_path(path, flag="--subdir"):
    """`path` as it came, if it is a safe relative path inside the repository.

    Each component is compared in casefold (and without trailing dots/spaces, which Windows removes) with `.git`,
    `.hg` and `.svn`: `.GIT` is also refused."""
    if not isinstance(path, str) or not path or len(path) > SUBDIR_MAX_CHARS or not SUBDIR_RE.fullmatch(path):
        raise _refused(
            "repo_path_format",
            ValueError(
                f"{flag} must be a relative path with letters, digits and . _ -, separated by / "
                f"(up to {SUBDIR_MAX_CHARS} characters): {str(path)[:80]!r}."
            ),
        )
    for part in path.split("/"):
        if part in (".", ".."):
            raise _refused("repo_path_dots", ValueError(f"{flag} cannot have '.' or '..' as a component: {path!r}."))
        if part.casefold().rstrip(". ") in VCS_DIRNAMES:
            raise _refused(
                "repo_path_vcs",
                ValueError(f"{flag} cannot go through a version control folder (.git, .hg, .svn): {path!r}."),
            )
    return path


def _refuse_query_or_fragment(raw):
    # Check by substring, not by `urlsplit`: it covers both `https://…` and the `git@host:path` syntax (which is not a
    # real URL and has no "query" or "fragment" for `urlsplit` to recognize).
    if "?" in raw or "#" in raw:
        raise _refused(
            "query_or_fragment",
            ValueError("A git URL cannot have a query (?) or a fragment (#). Use a URL without these characters."),
        )


def validate_url(raw):
    """`raw` as it came, if it is an accepted git URL: `https://host/…` without credentials or `git@host:path` with a
    host that does not start with `-`. The same rule applies to the `source.repo` of a marketplace index
    (`marketplace_index.validate_repo`)."""
    if not isinstance(raw, str) or not GIT_URL_RE.fullmatch(raw):
        raise _refused(
            "protocol",
            ValueError("--source must be a local folder or a git URL (https://… or git@host:path)."),
        )
    _refuse_query_or_fragment(raw)
    if raw.startswith("https://"):
        parts = urlsplit(raw)
        if parts.username or parts.password or "@" in parts.netloc:
            raise _refused(
                "credentials",
                ValueError("A git URL with a username/password is not accepted. Use a URL without credentials."),
            )
        if not parts.hostname:
            raise _refused("no_host", ValueError("The git URL has no host. Use https://<host>/<path>."))
    elif raw[len("git@") :].startswith("-"):
        # `git@-oProxyCommand=…:x` would become an ssh option.
        raise _refused("ssh_option", ValueError("The host of a git@host:path URL cannot start with '-'."))
    return raw


def _rev_parse_worktree(folder):
    """`(root, gitdir)` that git sees in `folder`, or `None` (broken gitfile, git missing)."""
    try:
        top, _, git_dir = git_text(
            ["-c", "core.fsmonitor=false", "rev-parse", "--show-toplevel", "--absolute-git-dir"], cwd=folder
        ).partition("\n")
    except (ValueError, OSError):
        return None
    if not top or not git_dir or "\n" in git_dir:
        return None
    return Path(top), Path(git_dir)


def _is_submodule_dir(git_dir, folder):
    """Is the gitdir the one of a submodule (`<super>/.git/modules/…`), with `folder` inside `<super>`?"""
    resolved = git_dir.resolve()
    for ancestor in resolved.parents:
        if ancestor.name == "modules" and ancestor.parent.name == ".git":
            superproject = ancestor.parent.parent
            target = folder.resolve()
            return target != superproject and target.is_relative_to(superproject)
    return False


def _points_back(git_dir, folder):
    """In a worktree, the gitdir holds the path of its `.git` (`<gitdir>/gitdir`, absolute or relative to the gitdir
    itself): it must be the `.git` of `folder`. Without that file, only a submodule counts (gitdir in
    `<super>/.git/modules/`, `folder` inside `<super>`)."""
    back = git_dir / "gitdir"
    if is_link(back):
        return False
    # lenient: repository sniffing; copying a folder it cannot see raises later
    if not os.path.lexists(back):
        return _is_submodule_dir(git_dir, folder)
    # lenient: repository sniffing; copying a folder it cannot see raises later
    if not back.is_file():
        return False
    target = Path(back.read_text(encoding="utf-8").strip())
    if not target.is_absolute():
        target = git_dir / target
    return target.resolve() == (folder / ".git").resolve()


def _is_worktree_root(folder):
    """Is `folder` the root of a worktree (or submodule) whose `.git` is a `gitdir: …` file?

    Git itself decides (`rev-parse`, with the same hardening and without `core.fsmonitor`): the gitfile must point to
    a valid gitdir, which is a real folder, the root of the worktree must be `folder` itself and, in a worktree, the
    gitdir must point back to its `.git`: a gitfile copied to another folder does not count. With a broken gitfile or
    no git, it is not a repository."""
    found = _rev_parse_worktree(folder)
    if found is None:
        return False
    top, git_dir = found
    try:
        return (
            # lenient: repository sniffing inside try/except OSError
            git_dir.is_dir()
            and not is_link(git_dir)
            and top.resolve() == folder.resolve()
            and _points_back(git_dir, folder)
        )
    except (OSError, UnicodeDecodeError):
        return False


def is_repository(folder):
    """Is the folder a git repository? A real `.git` FOLDER, a `.git` file (gitfile of a worktree or submodule) that
    git confirms as the root of this folder (`_is_worktree_root`), or a *bare* repository (`HEAD`, `objects/` and
    `refs/` at the top). A link in place of the `.git` would point to another repository, not to the folder that the
    person is looking at: it does not count."""
    git_dir = folder / ".git"
    if is_link(git_dir):
        return False
    if _readable_dir(git_dir):
        return True
    if strict_is_file(git_dir):
        return _is_worktree_root(folder)
    return (
        strict_is_file(folder / "HEAD")
        and _readable_dir(folder / "objects")
        and _readable_dir(folder / "refs")
        and not any(is_link(folder / name) for name in ("HEAD", "objects", "refs"))
    )


def _readable_dir(path):
    """Is `path` a folder that git can read? One that exists but does not open (no read or no search permission)
    raises EACCES, which the CLI reports as IO_ERROR: taken for a repository, it would make `git clone` fail with "not
    a repository"; taken for a regular folder, the copy would bring junk."""
    if not strict_is_dir(path):
        return False
    # Limits of `os.access`: it checks the REAL uid/gid of the process (not the effective one, which is what git uses;
    # it only differs under setuid/sudo), and the effect is POSIX only: on Windows it only looks at the read-only
    # attribute, so a folder always passes and an ACL that denies reading shows up later, in `git clone`. As root,
    # everything passes.
    if not os.access(path, os.R_OK | os.X_OK):
        raise PermissionError(errno.EACCES, os.strerror(errno.EACCES), str(path))
    return True


def _refuse_unconfirmed_gitfile(folder):
    """A `.git` that is not a folder (gitfile, link) and that git does not confirm as belonging to this folder is
    refused: copying the folder as a regular one would install the working tree of another repository (or of none) as
    if it were the plugin."""
    # lenient: repository sniffing; copying a folder it cannot see raises later
    if os.path.lexists(folder / ".git") and not is_repository(folder):
        raise _refused(
            "invalid_worktree",
            ValueError(
                "The folder has a .git that is neither the folder of a repository nor the gitfile of a worktree "
                "or submodule of this folder (a link, or a copied or broken gitfile), so it was refused. Point "
                "--source to the root of the repository, or remove the .git to install the folder as a regular "
                "folder."
            ),
        )


def parse_source(raw, *, commit=None, ref=None, subdir=None):
    """`--source` (and `--commit`/`--ref`/`--subdir`) as `GitSource` or `FolderSource`.

    Nothing runs here: it only checks the form. A URL (`https://`, `git@`) is decided before the disk is looked at: a
    folder with the same text never takes its place. A regular folder does not accept `--commit`/`--ref`/`--subdir`:
    they only make sense in a repository."""
    raw = str(raw).strip()
    if commit is not None:
        validate_commit(commit)
    if ref is not None:
        validate_ref(ref)
    if subdir is not None:
        validate_repo_path(subdir)
    if is_remote(raw):
        return GitSource(validate_url(raw), commit, ref, subdir)
    folder = Path(raw).expanduser()
    if raw and not raw.startswith("-") and strict_is_dir(folder):
        folder = folder.resolve()
        if is_repository(folder):
            return GitSource(str(folder), commit, ref, subdir)
        _refuse_unconfirmed_gitfile(folder)
        if commit is not None or ref is not None or subdir is not None:
            raise _refused(
                "pin_flags_on_folder",
                ValueError(
                    "--commit, --ref and --subdir only apply to a git repository. For a regular folder, point "
                    "--source straight to the plugin folder (--source FOLDER/SUBFOLDER)."
                ),
            )
        return FolderSource(str(folder))
    return GitSource(validate_url(raw), commit, ref, subdir)


# Configuration that goes in every git process, on the command line (it wins over any repository or global config):
# - `protocol.allow=never` with an exception only for `https` and `ssh`: no other transport (`ext::` would run an
#   arbitrary command as a "URL", `http://` without TLS, `git://` without authentication, `file://` outside a folder
#   that the person named) is accepted, not even through a redirect or `url.<x>.insteadOf`.
#   `protocol.file.allow=always` only goes in for an origin that is a local folder (`LOCAL_PROTOCOL`);
#   `protocol.ext.allow=never` is explicit.
# - `transfer.fsckObjects=true`: a malformed object from the origin is refused in the fetch.
# - empty `init.templateDir=`: the `git init` of the clone does not copy hooks or config from a template.
# - `core.hooksPath` to a folder without hooks turns off any hook of the clone; the three `filter.lfs.*` disarm the
#   smudge of Git LFS specifically. None of them is what really protects us from an arbitrary malicious filter named
#   in `.gitattributes`: that is the manual materialization of `install`, which never triggers any filter; these are
#   defense in depth.
GIT_HARDENING = [
    "-c",
    "protocol.allow=never",
    "-c",
    "protocol.https.allow=always",
    "-c",
    "protocol.ssh.allow=always",
    "-c",
    "protocol.ext.allow=never",
    "-c",
    "transfer.fsckObjects=true",
    "-c",
    "init.templateDir=",
    "-c",
    f"core.hooksPath={os.devnull}",
    "-c",
    "filter.lfs.process=",
    "-c",
    "filter.lfs.smudge=",
    "-c",
    "filter.lfs.required=false",
]
LOCAL_PROTOCOL = ["-c", "protocol.file.allow=always"]


def has_core_ssh_command(env):
    """Is `core.sshCommand` already set by the person (`git config --global --includes --get core.sshCommand`)? In
    that case git itself already knows how to connect, and we do not need to (and must not) push our own
    `GIT_SSH_COMMAND` over it. `--global` on purpose: this runs before a repository exists, so without `--global` the
    search would fall on the cwd of this process, which may happen to be inside some other repository. `--includes`
    resolves `[include]`/`[includeIf]` of the global config; without it, a `core.sshCommand` kept in an included file
    would go unnoticed. It runs in the neutral folder of `_neutral_cwd`, like `run_git` without `cwd`: an
    `includeIf "gitdir:..."` does not see the repository in which the person is."""
    git = shutil.which("git")
    if not git:
        return False
    started = time.monotonic()
    with _neutral_cwd(env) as (neutral, neutral_env):
        done = effects.run(
            [git, "config", "--global", "--includes", "--get", "core.sshCommand"],
            cwd=neutral,
            env=neutral_env,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=10,
            check=False,
        )
    # `--get` exits 1 when the key does not exist: that is an answer, not a failure.
    _log_git(["config"], started, "ok" if done.returncode in (0, 1) else "error", done.returncode)
    return bool(done.stdout.strip())


# GIT_* that do not redirect git to a repository/config other than the clone that we just created, and that the person
# may legitimately need: without them, a custom CA (corporate proxy, internal registry) would break every HTTPS clone
# that depends on it. They only come back if they were already in the caller's environment; we never make up a value
# for them.
SAFE_GIT_ENV = ("GIT_SSL_CAINFO", "GIT_SSL_CAPATH")


def git_env(ssh=False):
    """Environment of the git subprocess: every inherited `GIT_*` variable is removed first. None of them (`GIT_DIR`,
    `GIT_CONFIG_GLOBAL`, `GIT_COMMON_DIR`, `GIT_CONFIG_COUNT`, etc.) has a legitimate use here, and keeping any of
    them by mistake would reopen the door that we are closing (redirecting git to a `.git`/index/config that is not
    the one of the clone that we just created). Only after that does the code add back, on purpose, the few that it
    decides to use: the fixed ones, the ones in `SAFE_GIT_ENV` when the person already had them, and (only for an SSH
    source) the connection one."""
    original = os.environ
    env = {k: v for k, v in original.items() if not k.startswith("GIT_")}
    for key in SAFE_GIT_ENV:
        if key in original:
            env[key] = original[key]
    env["GIT_TERMINAL_PROMPT"] = "0"
    env["GIT_CONFIG_NOSYSTEM"] = "1"
    env["GIT_LFS_SKIP_SMUDGE"] = "1"
    if not ssh:
        return env
    # SSH without a terminal to answer a new host/password prompt hangs the process; we only use `BatchMode=yes` as a
    # fallback when the person does not already have their own way to connect (environment variable or
    # `core.sshCommand`).
    user_ssh_command = original.get("GIT_SSH_COMMAND")
    user_ssh = original.get("GIT_SSH")
    if user_ssh_command:
        env["GIT_SSH_COMMAND"] = user_ssh_command
    elif user_ssh:
        env["GIT_SSH"] = user_ssh
        # GIT_SSH_VARIANT (example: "ssh" or "putty"/"plink") only makes sense together with GIT_SSH: it tells git how
        # to build the arguments for the legacy client that this variable points to; without GIT_SSH there is nothing
        # to describe.
        if "GIT_SSH_VARIANT" in original:
            env["GIT_SSH_VARIANT"] = original["GIT_SSH_VARIANT"]
    elif not has_core_ssh_command(env):
        env["GIT_SSH_COMMAND"] = "ssh -o BatchMode=yes"
    return env


# Subcommands that talk to the origin (network or another repository): the others only read the local clone.
_REMOTE_OPS = ("fetch", "ls-remote", "clone")


def _git_op(args):
    """The git subcommand in `args` (`fetch`, `ls-remote`, `cat-file`…), without the leading `-c name=value` pairs."""
    rest = list(args)
    while rest[:1] == ["-c"]:
        del rest[:2]
    return rest[0] if rest else "-"


def _log_git(args, started, status, exit_code):
    """One `subprocess` line per git process: the network at INFO, reading the clone at DEBUG, a failure at WARNING.

    Only the subcommand, the duration and the exit code: never the command line, which carries the URL or a path.
    """
    op = _git_op(args)
    level = logging.WARNING if status != "ok" else logging.INFO if op in _REMOTE_OPS else logging.DEBUG
    logs.event(
        _log,
        level,
        "subprocess",
        tool="git",
        op=op,
        ms=round((time.monotonic() - started) * 1000),
        status=status,
        exit=exit_code,
    )


def run_git(args, cwd=None, ssh=False, binary=False, local=False):
    """Run `git <GIT_HARDENING> <args>` with `git_env`; a non-zero exit becomes `ValueError`.

    `local=True` (an origin that is a local folder) allows the `file://` transport. Without `cwd` (`ls-remote`, `init`
    and `clone --bare`, which run before a clone exists), git runs in an empty temporary folder, with
    `GIT_CEILING_DIRECTORIES` set to the folder above: it never finds or reads the repository in which the person is
    (a `url.<x>.insteadOf` or `core.sshCommand` from there would change the fetch). Whoever passes a path in `args`
    passes it absolute."""
    git = shutil.which("git")
    if not git:
        raise _refused(
            "git_missing", ValueError("git was not found in PATH. Install git, or use --source with a local folder.")
        )
    command = [git, *GIT_HARDENING, *(LOCAL_PROTOCOL if local else []), *args]
    env = git_env(ssh=ssh)
    if cwd is None:
        with _neutral_cwd(env) as (neutral, neutral_env):
            return _spawn_git(command, args, neutral, neutral_env, binary)
    return _spawn_git(command, args, cwd, env, binary)


@contextlib.contextmanager
def _neutral_cwd(env):
    """An empty temporary folder (`gb-git-*`) and a copy of `env` with `GIT_CEILING_DIRECTORIES` set to the folder
    above: git running there does not find the repository in which the person is. `env` does not change."""
    with effects.temp_dir(prefix="gb-git-") as neutral:
        yield neutral, {**env, "GIT_CEILING_DIRECTORIES": str(Path(neutral).parent)}


def _spawn_git(command, args, cwd, env, binary):
    """The process of `run_git` (`command` is the whole line; `args`, only what goes to the log)."""
    text_kwargs = {} if binary else {"text": True, "encoding": "utf-8", "errors": "replace"}
    started = time.monotonic()
    try:
        done = effects.run(
            command,
            cwd=cwd,
            env=env,
            capture_output=True,
            timeout=GIT_TIMEOUT_S,
            check=False,
            **text_kwargs,
        )
    except subprocess.TimeoutExpired as exc:
        _log_git(args, started, "timeout", None)
        raise ValueError(
            f"git passed its time limit ({GIT_TIMEOUT_S} s). Check the network and the repository URL."
        ) from exc
    if done.returncode != 0:
        _log_git(args, started, "error", done.returncode)
        stderr = done.stderr if binary is False else (done.stderr or b"").decode("utf-8", errors="replace")
        detail = stderr_tail(stderr)
        raise ValueError(f"git failed (exit {done.returncode})" + (f": {detail}" if detail else "."))
    _log_git(args, started, "ok", done.returncode)
    return done.stdout


def git_text(args, cwd=None, ssh=False, local=False):
    """`run_git` in text mode, without leading or trailing spaces."""
    return run_git(args, cwd=cwd, ssh=ssh, local=local).strip()


def _transport(spec):
    """`(uri, ssh, local)` to talk to the origin of `spec`."""
    if is_remote(spec.repo):
        return spec.repo, is_ssh(spec.repo), False
    return Path(spec.repo).as_uri(), False, True


def _ref_names(ref):
    """Full names that `ref` can have at the origin: `HEAD`, `refs/…` as it came, or branch and tag."""
    if ref in (None, "HEAD"):
        return ["HEAD"]
    if ref.startswith("refs/"):
        return [ref]
    return [f"refs/heads/{ref}", f"refs/tags/{ref}"]


def resolve_ref(spec):
    """`(full name, commit)` of `spec.ref` (missing means `HEAD`) at the origin, through `git ls-remote`.

    An annotated tag counts as the commit it points to (`^{}`). A name that is a branch and a tag at the same time is
    ambiguous and refused: write `refs/heads/<name>` or `refs/tags/<name>`."""
    ref = spec.ref or "HEAD"
    names = _ref_names(ref)
    uri, ssh, local = _transport(spec)
    patterns = [pattern for name in names for pattern in (name, f"{name}^{{}}")]
    listed = {}
    for line in git_text(["ls-remote", "--", uri, *patterns], ssh=ssh, local=local).splitlines():
        sha, _, name = line.partition("\t")
        listed[name.strip()] = sha.strip()
    found = {name: listed.get(f"{name}^{{}}") or listed[name] for name in names if name in listed}
    if not found:
        raise _refused(
            "ref_not_found",
            ValueError(f"The ref {ref!r} does not exist at the origin. Check the name of the branch or tag."),
        )
    if len(found) > 1:
        raise _refused(
            "ref_ambiguous",
            ValueError(
                f"The ref {ref!r} is ambiguous at the origin (a branch and a tag with the same name). "
                f"Use --ref refs/heads/{ref} or --ref refs/tags/{ref}."
            ),
        )
    ((name, sha),) = found.items()
    if not COMMIT_RE.fullmatch(sha):
        raise _refused(
            "ref_not_commit",
            ValueError(f"The ref {ref!r} does not point to a SHA-1 commit of 40 characters, so it was refused."),
        )
    return name, sha


def tree_entry(clone, commit, path):
    """`(mode, type, sha, size)` of `path` in the `commit` of the clone, or `None` if it does not exist.

    `git ls-tree -l <commit> -- <path>` shows the entry itself (a folder appears as `040000 tree`, without going into
    it); size is `None` for a folder and a submodule."""
    raw = git_text(["ls-tree", "-l", "-z", commit, "--", path], cwd=clone)
    for record in raw.split("\0"):
        meta, _, name = record.partition("\t")
        if name == path:
            mode, kind, sha, size = meta.split()
            return mode, kind, sha, int(size) if size.isdigit() else None
    return None


def _peeled_commit(clone, rev):
    """The commit of `rev` in the clone (`rev-parse --verify <rev>^{commit}`), or `None`."""
    try:
        return git_text(["rev-parse", "--verify", "--quiet", f"{rev}^{{commit}}"], cwd=clone)
    except ValueError:
        return None


def _fetch_one(spec, clone, rev):
    """`git fetch --depth 1 <origin> <rev>` in the clone: only that commit, without tags."""
    uri, ssh, local = _transport(spec)
    git_text(["fetch", "--quiet", "--no-tags", "--depth", "1", "--", uri, rev], cwd=clone, ssh=ssh, local=local)


def _fetch_ref_tip(spec, clone, sha, ref_name):
    """Fallback of the fetch by sha: `fetch --depth 1 <ref>`, and the tip must be `sha`."""
    try:
        _fetch_one(spec, clone, ref_name)
    except ValueError as exc:
        raise ValueError(f"Could not fetch the commit {sha[:12]} from the origin: {labels.reason(exc)}") from exc
    if _peeled_commit(clone, "FETCH_HEAD") != sha:
        raise _refused(
            "ref_tip_mismatch",
            ValueError(
                f"Commit {sha[:12]} not found at the origin: the server does not deliver a commit by sha, and this "
                f"commit is not the tip of {ref_name}. Check --commit (or use --ref with the branch or tag that points "
                "to it)."
            ),
        )


def _fetch_commit(spec, clone):
    """The `fetch` itself (see `fetch`): return the sha, already checked in the clone."""
    if spec.commit is not None:
        sha, ref_name = validate_commit(spec.commit), validate_ref(spec.ref or "HEAD")
    else:
        ref_name, sha = resolve_ref(spec)
    git_text(["init", "--quiet", str(Path(clone).absolute())])
    via = "sha"
    try:
        _fetch_one(spec, clone, sha)
    except ValueError:
        via = "ref_tip"
        _fetch_ref_tip(spec, clone, sha, ref_name)
    if _peeled_commit(clone, sha) != sha:
        raise _refused("commit_not_found", ValueError(f"Commit {sha[:12]} not found at the origin. Check --commit."))
    logs.event(_log, logging.INFO, "git_pin_verified", commit=sha[:12], pinned=spec.commit is not None, via=via)
    return sha


def fetch(spec, clone):
    """Bring only the commit of `spec` to `clone` (created here, empty) and return its sha.

    Without `spec.commit`, it resolves `spec.ref` first (`resolve_ref`). It fetches the commit by sha
    (`fetch --depth 1 <sha>`); a server that does not deliver a commit by sha gets `fetch --depth 1 <ref>`, and the
    tip of that ref must be the sha itself; otherwise, it refuses. Then `<sha>^{commit}` in the clone must be the
    requested sha."""
    host, pinned = repo_host(spec.repo), spec.commit is not None
    logs.event(_log, logging.INFO, "git_fetch_start", host=host, pinned=pinned, ref_given=spec.ref is not None)
    started = time.monotonic()
    try:
        sha = _fetch_commit(spec, clone)
    except Exception as exc:
        logs.event(
            _log,
            logging.WARNING,
            "git_fetch_end",
            host=host,
            pinned=pinned,
            status="error",
            error=type(exc).__name__,
            ms=round((time.monotonic() - started) * 1000),
        )
        raise
    logs.event(
        _log,
        logging.INFO,
        "git_fetch_end",
        host=host,
        pinned=pinned,
        status="ok",
        commit=sha[:12],
        ms=round((time.monotonic() - started) * 1000),
    )
    return sha


def _fetch_history(spec, clone, rev):
    """`git fetch --filter=tree:0 origin <rev>` in the history clone: the commit and the missing ancestors, without
    trees or blobs. Never `--depth`: a shallow fetch would cut the commit off from its parent, and `merge-base` would
    say that it descends from nothing. Through the `origin` remote of the partial clone, not through the URI: with the
    URI, git records a second promisor remote, and git 2.20 to 2.23 refuses `--filter` outside the remote of
    `extensions.partialclone`."""
    _uri, ssh, local = _transport(spec)
    git_text(["fetch", "--quiet", "--no-tags", "--filter=tree:0", "--", "origin", rev], cwd=clone, ssh=ssh, local=local)


def descends_from(spec, old, new):
    """Does `new` descend from `old` (or is it the same) in the history of the origin of `spec`?

    It clones only the commit graph (`--bare --filter=tree:0`, without checkout or blobs) into a temporary folder and
    asks `merge-base --is-ancestor`. A `new` that the branches do not reach (only a tag, for example) is fetched with
    its history (`_fetch_history`). An `old` that the origin no longer has (rewritten history) counts as "does not
    descend"."""
    if old == new:
        return True
    uri, ssh, local = _transport(spec)
    tmp = Path(effects.mkdtemp(prefix="gb-history-"))
    try:
        clone = tmp / "history.git"
        git_text(
            ["clone", "--quiet", "--bare", "--no-tags", "--filter=tree:0", "--", uri, str(clone.absolute())],
            ssh=ssh,
            local=local,
        )
        if _peeled_commit(clone, new) is None:
            _fetch_history(spec, clone, new)
        try:
            git_text(["merge-base", "--is-ancestor", old, new], cwd=clone)
        except ValueError:
            return False
        return True
    finally:
        force_rmtree(tmp)


def tip_warning(spec, commit):
    """Warning in the preview when `spec.ref` was given and `commit` is not its tip at the origin (or the ref no
    longer exists): a commit from a fork, served by GitHub's fork network, also arrives by sha. `None` without a ref
    or with the commit at the tip."""
    if not spec.ref:
        return None
    try:
        _name, tip = resolve_ref(spec)
    except ValueError as exc:
        logs.event(_log, logging.WARNING, "git_tip_warning", reason="unresolvable", commit=commit[:12])
        return (
            f"Could not check the tip of {spec.ref} at the origin ({labels.reason(exc)}). Check that the commit comes "
            "from the right repository."
        )
    if tip == commit:
        return None
    logs.event(_log, logging.WARNING, "git_tip_warning", reason="not_tip", commit=commit[:12])
    return (
        f"The commit {commit[:12]} is not the tip of {spec.ref} (the tip is {tip[:12]}). Check that it comes from "
        "the right repository."
    )
