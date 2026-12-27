"""Environment that lets `resolve --url` of a YouTube link run without network in the tests.

`resolve` asks yt-dlp for metadata; here the "yt-dlp" is Python itself (it exists and is
executable on any OS), which refuses the flags and exits with an error at once: the
metadata becomes `{}`, the same path as a page without metadata, and nothing leaves
the machine. `GB_YTDLP_SLEEP=0,0,0` removes the pause between requests.

`_isolation` applies this yt-dlp to the whole suite (only `GB_EVAL_NETWORK=1` leaves it out) and, with
`GB_TEST_OFFLINE=1`, also refuses DNS name lookups: the machine that runs the suite may
have no network, and the whole suite still passes.
"""

import ipaddress
import socket
import sys
from pathlib import Path

OFFLINE_YTDLP = {"GB_YTDLP_PATH": sys.executable, "GB_YTDLP_SLEEP": "0,0,0"}


def _needs_no_dns(host):
    """`localhost` and a literal address (IPv4 or IPv6) resolve without asking anyone."""
    if host in (None, "", "localhost"):
        return True
    text = host.decode("ascii", "replace") if isinstance(host, bytes) else str(host)
    try:
        ipaddress.ip_address(text.split("%", 1)[0])
    except ValueError:
        return False
    return True


def install_dns_guard(log=None):
    """Replace `socket.getaddrinfo` with one that refuses every name (`socket.gaierror`), as if there were no network.

    A literal address and `localhost` go to the original: the local servers of the tests keep working.
    With `log` (a path), each refused name is written to it, one per line. Returns the original `getaddrinfo`."""
    real = socket.getaddrinfo

    def refuse(host, *args, **kwargs):
        if _needs_no_dns(host):
            return real(host, *args, **kwargs)
        if log is not None:
            with Path(log).open("a", encoding="utf-8") as stream:
                stream.write(f"{host}\n")
        raise socket.gaierror(socket.EAI_NONAME, "no network (GB_TEST_OFFLINE)")

    socket.getaddrinfo = refuse
    return real
