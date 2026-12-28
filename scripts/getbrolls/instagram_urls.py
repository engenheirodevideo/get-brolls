"""Instagram curl configs: URL validation, DNS pinning, the config files and where each output goes.

Loaded as `getbrolls.instagram_urls`, never as a script: only `instagram_pairs` is the entry point.
"""

# pylint: disable=missing-function-docstring,raise-missing-from

from __future__ import annotations

import functools
import ipaddress
import logging
import re
import socket
import subprocess
from pathlib import Path
from typing import NoReturn
from urllib.parse import urlsplit

from . import effects, logs
from ._paths import strict_exists
from .http import public_address
from .instagram_common import STEM_RE, die

# The same logger as the entry module (`getbrolls.instagram_pairs`): the log lines keep their source name.
_log = logs.get("instagram_pairs")

URL_RE = re.compile(r'^\s*url\s*=\s*"(.*)"\s*$')
OUTPUT_RE = re.compile(r'^\s*output\s*=\s*"(.*)"\s*$')
HOST_RE = re.compile(
    r"^(?=.{1,253}$)(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)*"
    r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?$"
)


def _die_url_refused(reason: str, message: str, code: int = 1) -> NoReturn:
    """Like `die()`, plus a `media_url_refused` log line carrying only a fixed `reason`
    code — never the message/path, which can carry a config filename or address."""
    logs.event(_log, logging.WARNING, "media_url_refused", reason=reason)
    die(message, code)


# curl 7.59 started to accept a list of addresses in a `--resolve` entry. An older one does
# not refuse the list: it only warns in verbose mode, skips the entry and resolves by DNS, without the pin.
CURL_ADDRESS_LIST = (7, 59)


@functools.cache
def _curl_takes_address_list() -> bool:
    """Does the curl in PATH accept `host:443:a,b,[v6]` in `--resolve`? With no readable version, it counts as old."""
    try:
        answer = effects.run(
            ["curl", "--version"],
            check=True,
            timeout=10,
            capture_output=True,
            text=True,
            errors="replace",
            encoding="utf-8",
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return False
    match = re.match(r"curl (\d+)\.(\d+)", answer if isinstance(answer, str) else "")
    return bool(match) and (int(match.group(1)), int(match.group(2))) >= CURL_ADDRESS_LIST


def _curl_resolution(host: str, source: Path) -> str | None:
    try:
        address = ipaddress.ip_address(host)
    except ValueError:
        try:
            rows = socket.getaddrinfo(host, 443, type=socket.SOCK_STREAM)
        except OSError:
            _die_url_refused("dns_resolution_failed", f"could not resolve the hostname of the curl config: {source}")
        addresses = list(dict.fromkeys(row[4][0] for row in rows))
        if not addresses:
            _die_url_refused("dns_no_address", f"the hostname of the curl config has no address: {source}")
        parsed = [ipaddress.ip_address(item) for item in addresses]
        # The single rule for a public destination (`http.public_address`): it also refuses NAT64, IPv4-mapped,
        # IPv4-compatible, SIIT, 6to4, Teredo and SRv6, which `is_global` alone would let through.
        if not all(public_address(item) for item in parsed):
            _die_url_refused(
                "private_address", f"the hostname of the curl config resolved to a private address: {source}"
            )
        # Every checked address goes to `--resolve` (curl >= 7.59 takes a list), IPv4 first and
        # otherwise in resolver order: pinning only one could pick an IPv6 on an IPv4-only network.
        parsed.sort(key=lambda item: item.version)
        if len(parsed) > 1 and not _curl_takes_address_list():
            # An older curl would skip the whole list and resolve by DNS, unpinned: one address only.
            parsed = parsed[:1]
        targets = ",".join(f"[{item}]" if item.version == 6 else str(item) for item in parsed)  # noqa: PLR2004 - IPv6
        return f"{host}:443:{targets}"
    if not public_address(address):
        _die_url_refused("private_address", f"the URL of the curl config cannot point to a private address: {source}")
    return None


def validate_media_url(value: str, source: Path) -> tuple[str, str | None]:
    """Validate the media URL of the curl config and return (url, `--resolve` entry); None for an IP address."""
    # A NUL (or other control) in the text of the URL would reach the config of curl, which reads it as a C
    # string and fetches only the prefix.
    if any(ord(char) < 0x20 or ord(char) == 0x7F for char in value):  # noqa: PLR2004 - C0 and DEL
        _die_url_refused("invalid_url", f"the URL in the curl config is not valid: {source}")
    try:
        parsed = urlsplit(value)
        port = parsed.port
    except ValueError:
        _die_url_refused("invalid_url", f"the URL in the curl config is not valid: {source}")
    if parsed.scheme.lower() != "https" or not parsed.hostname:
        _die_url_refused("scheme_or_host_invalid", f"the URL of the curl config must use public HTTPS: {source}")
    if parsed.username is not None or parsed.password is not None:
        _die_url_refused("credentials_in_url", f"the URL of the curl config cannot contain credentials: {source}")
    if port not in (None, 443):
        _die_url_refused("nonstandard_port", f"the URL of the curl config must use the default HTTPS port: {source}")
    host = parsed.hostname.lower()
    if host.endswith("."):
        _die_url_refused("trailing_dot_host", f"the hostname of the curl config cannot end with a dot: {source}")
    if host == "localhost" or host.endswith((".localhost", ".local")):
        _die_url_refused("local_host", f"the URL of the curl config cannot point to a local host: {source}")
    try:
        ipaddress.ip_address(host)
    except ValueError:
        if not HOST_RE.fullmatch(host):
            _die_url_refused("invalid_hostname", f"the hostname in the curl config is not valid: {source}")
    return value, _curl_resolution(host, source)


def parse_curl_config(path: Path) -> dict[str, str | None]:
    """Read the curl config and return the declared URL and output."""
    text = path.read_text(encoding="utf-8", errors="replace")
    url: str | None = None
    output: str | None = None
    for line in text.splitlines():
        url_match = URL_RE.match(line)
        if url_match:
            url = url_match.group(1)
            continue
        output_match = OUTPUT_RE.match(line)
        if output_match:
            output = output_match.group(1)
    if not url:
        die(f"the url line is missing in the curl config: {path}")
    url, curl_resolve = validate_media_url(url, path)
    return {"url": url, "output": output, "curl_resolve": curl_resolve}


# What a quoted string of a curl config reads as an escape: the backslash and the quote, plus the controls curl names.
_CURL_CONFIG_ESCAPES = str.maketrans({"\\": "\\\\", '"': '\\"', "\t": "\\t", "\n": "\\n", "\r": "\\r", "\v": "\\v"})


def curl_config_input(url: str) -> bytes:
    """The `curl --config -` text that carries `url`: one `url = "..."` line, escaped so curl reads it back as is."""
    return f'url = "{url.translate(_CURL_CONFIG_ESCAPES)}"\n'.encode()


def resolve_config_output(config_output: str | None, root: Path) -> Path | None:
    """Resolve the output of the config inside the allowed root."""
    if not config_output:
        return None
    root = root.resolve()
    output = Path(config_output)
    candidate = output.resolve() if output.is_absolute() else (root / output).resolve()
    try:
        candidate.relative_to(root)
    except ValueError:
        die("config output must stay inside --config-output-root")
    return candidate


def infer_output_for_stem(stem: str, output_dir: Path, layout: str) -> Path:
    """Return the output path of the media for the stem, according to the layout."""
    if not STEM_RE.fullmatch(stem) or ".." in stem:
        die(f"unsafe config stem: {stem}")
    if layout == "flat":
        return output_dir / f"{stem}.mp4"
    student_match = re.match(r"^(.+)_([0-9]{2})_(.+)$", stem)
    is_student_stem = student_match is not None and not re.match(r"^[0-9]{2}$", student_match.group(1))
    if layout == "student" or (layout == "auto" and is_student_stem):
        if not student_match:
            die(f"layout=student needs a stem '<username>_<rank>_<code>', got: {stem}")
        username, rank, code = student_match.groups()
        candidate = output_dir / username / f"{rank}_{code}.mp4"
    else:
        candidate = output_dir / f"{stem}.mp4"
    try:
        candidate.resolve().relative_to(output_dir.resolve())
    except ValueError:
        die(f"the batch output must stay inside --output-dir: {stem}")
    return candidate


def pair_configs(config_dir: Path) -> list[tuple[str, Path, Path]]:
    """Pair the video and audio configs of the folder by stem."""
    video_configs = sorted(config_dir.glob("*_video.conf"))
    pairs: list[tuple[str, Path, Path]] = []
    for video_config in video_configs:
        stem = video_config.name[: -len("_video.conf")]
        audio_config = config_dir / f"{stem}_audio.conf"
        if not strict_exists(audio_config):
            die(f"the audio config is missing for {stem}: {audio_config}")
        pairs.append((stem, video_config, audio_config))
    if not pairs:
        die(f"no *_video.conf found in {config_dir}")
    return pairs
