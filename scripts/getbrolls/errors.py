"""Core exceptions that the CLI turns into an exit code."""


class UsageError(ValueError):
    """Wrong invocation or configuration (exit 2).

    `reason`: a short, stable reason (`env_missing`, `untrusted`…) for the log, when whoever
    raises the error gives one; the `command_refused` of the `.env` and of the profile records it.
    """

    reason: str | None = None

    def __init__(self, *args: object, reason: str | None = None):
        super().__init__(*args)
        if reason is not None:
            self.reason = reason


class PrerequisiteError(ValueError):
    """Something from the installation is missing: data, ffmpeg, yt-dlp... (exit 4)."""


class DataRootError(PrerequisiteError):
    """The package's data files are missing."""


class LockedError(ValueError):
    """Another process holds the lock (project or runtime); try again when it finishes (exit 1)."""


class EnvReadError(OSError):
    """The chosen `.env` exists but does not open (no read permission): an I/O error for the person to fix (exit 1).

    `shown` is the file as the message names it: the `--env-file`/`GB_ENV_FILE` as typed, or its label.

    It is separate from the plain `OSError` so that the refusal before the command says that the problem is
    the `.env` (`reason=env_unreadable`) only when it is the `.env`, and not a folder on the path.
    """

    shown: str | None = None


def _rebuild_refusal(cls, message, reason_code):
    """Rebuild a `Refusal` (or subclass) for `pickle`, `copy` and `deepcopy`: `reason_code` is keyword-only."""
    return cls(message, reason_code=reason_code)


class Refusal(ValueError):  # noqa: N818 - the name comes from the contract (`Refusal`), not from `Error`
    """Refusal of data with a stable reason for automation (exit 1, `INVALID_DATA`).

    `reason_code` is an UPPERCASE name from the "Refusal reasons" table of docs/CLI_CONTRACT.md, always passed
    as a literal keyword argument. It is an open enum: a reader treats a new reason like any other refusal.
    The JSON of the operation error carries it next to `error_code`; the message is still the sentence.
    """

    reason_code: str

    def __init__(self, message: str, *, reason_code: str):
        super().__init__(message)
        self.reason_code = reason_code

    def __reduce__(self):
        return (_rebuild_refusal, (type(self), self.args[0], self.reason_code))


class ProviderError(ValueError):
    """Failure of a provider, the network or a source (`http`, `providers`, plugins): the command says what happened."""


class UnreachableError(ProviderError):
    """No connection to the address: the name does not resolve, or the site does not answer. `hint` closes the message
    that the person reads."""

    hint = "Check the link and your connection."


def _rebuild_route_refusal(cls, message, suggested_route):
    """Rebuild a `RouteRefusal` for `pickle`, `copy` and `deepcopy`: `suggested_route` is keyword-only."""
    return cls(message, suggested_route=suggested_route)


class RouteRefusal(ProviderError):  # noqa: N818 - counterpart of `Refusal`: refusal with a route, not a provider error
    """`resolve` has no route for the URL and tells the agent what the next step is (`suggested_route`).

    `suggested_route` is `{kind, reason, next_command, alternatives}` (docs/CLI_CONTRACT.md, "Operation
    error"). `next_command` starts as the argv from the subcommand on (`["resolve", "--url", …]`);
    `route_for` completes it with the CLI prefix and the `--project` of the command that failed.
    """

    def __init__(self, message: str, *, suggested_route: dict):
        super().__init__(message)
        self.suggested_route = suggested_route

    def __reduce__(self):
        return (_rebuild_route_refusal, (type(self), self.args[0], self.suggested_route))

    def route_for(self, prefix: list[str], project: str | None) -> dict:
        """`suggested_route` with `next_command` ready to run: `prefix`, the subcommand and `--project`."""
        route = dict(self.suggested_route)
        tail = route.get("next_command")
        if tail:
            project_args = ["--project", str(project)] if project else []
            route["next_command"] = [*prefix, tail[0], *project_args, *tail[1:]]
        return route
