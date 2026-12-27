"""Which port the Storyboard server can use: who already answers on one, and which one the project had last."""

import contextlib
import json
import os
import socket

from . import effects

ANSWER_TIMEOUT_S = 2.0
LOG_READ_BYTES = 1000000
# Largest TCP port: the ping refuses anything else before it builds the URL.
MAX_PORT = 65535


def payload_in(output: str) -> dict | None:
    """The JSON line with the port, if it has already appeared in the log of the background server."""
    for line in output.splitlines():
        try:
            candidate = json.loads(line)
        except ValueError:
            continue
        if isinstance(candidate, dict) and candidate.get("port"):
            return candidate
    return None


def answers(port):
    """Does some program take connections on this port of 127.0.0.1?

    On macOS, SO_REUSEADDR would let this server share the port with a program that listens on every address. Windows
    does not use that option, so there the `bind` alone tells."""
    if os.name == "nt":
        return False
    try:
        with (
            effects.op("net.get", f"127.0.0.1:{port}", fallback=(OSError,)),
            socket.create_connection(("127.0.0.1", port), timeout=ANSWER_TIMEOUT_S),
        ):
            return True
    except TimeoutError:  # somebody is there, too busy to answer
        return True
    except OSError:
        return False


def last_port(*logs):
    """The port of the last background server of a project, from its logs (the newest first), or `None`."""
    for log in logs:
        with contextlib.suppress(OSError):  # without the log, any free port will do
            # lenient: only a hint for the choice of the port: a log it cannot read gives none
            if not log.is_file():
                continue
            with log.open("rb") as stream:
                payload = payload_in(stream.read(LOG_READ_BYTES).decode("utf-8", "replace"))
            port = payload["port"] if payload else None
            if type(port) is int and 0 < port <= MAX_PORT:
                return port
    return None
