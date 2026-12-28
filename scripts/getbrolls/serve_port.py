"""Which port the Storyboard server can use: who already answers on one, and which one the project had last."""

import contextlib
import hashlib
import json
import os
import socket
from pathlib import Path

from . import _paths, effects

ANSWER_TIMEOUT_S = 2.0
PORTS_DIR = "ports"
PORT_READ_BYTES = 16
# The system keeps the ports below this one for its own services.
MIN_PORT = 1024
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


def _port_file(project):
    """Where the last port of a project is kept: `$GB_HOME/ports/<sha256 of its path>`.

    Never in the project. The port is part of the address of the page, and the browser gives everything that it keeps
    for an address to whoever is on it: a folder that came from somebody else would choose whose data it reads."""
    path = os.path.normcase(Path(project).expanduser().resolve())
    return _paths.gb_home() / PORTS_DIR / hashlib.sha256(os.fsencode(path)).hexdigest()


def last_port(project):
    """The port of the last server of a project on this computer, or `None`."""
    try:
        with _port_file(project).open("rb") as stream:
            text = stream.read(PORT_READ_BYTES).strip()
    except OSError:  # without it, any free port will do
        return None
    port = int(text) if text.isdigit() else 0
    return port if MIN_PORT <= port <= MAX_PORT else None


def remember_port(project, port):
    """Keep the port for `last_port`. It is a convenience: a personal folder that takes no writes stops nothing."""
    if port < MIN_PORT or port == last_port(project):
        return
    path = _port_file(project)
    with contextlib.suppress(OSError):
        effects.mkdir(path.parent, parents=True, exist_ok=True)
        effects.write_atomic(path, f"{port}\n", unique=True)
