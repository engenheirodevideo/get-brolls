"""Open web route: what still went around the egress proxy that checks each connection.

A protocol outside the HTTP family (`rtmp`, `rtmps`, `ftp`), which FFmpeg opens directly, without the proxy.
A host that `idna` refuses and an unclosed bracket become a clean refusal, with no traceback. The
head of the proxy request has a total deadline. A backslash inside quotes and the declared charset of
the playlist, which FFmpeg reads in another way. IPv6 multicast and `5f00::/16` are not public.
All offline: only sockets on 127.0.0.1, synthetic DNS and real tools against the loopback.
"""

import contextlib
import io
import json
import shutil
import socket
import subprocess
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
from test_egress_proxy import PUBLIC_IP, Listener, answer_for, dial, exchange
from test_open_web_video import (
    MEDIA_PLAYLIST,
    STREAM,
    GetTextTransportTests,
    fake_get_text,
    fake_media_run,
    response,
)

from getbrolls import effects, egress_proxy, providers, social, stream_check, web_text
from getbrolls import http as gb_http
from getbrolls.http import ProviderError

YT_DLP = shutil.which("yt-dlp")
FFMPEG = shutil.which("ffmpeg")


class OpenWebArgvTests(unittest.TestCase):
    """For an open web link, the selector takes only HTTP/HLS formats (rest of argv: `test_open_web_local_ffmpeg`)."""

    def capture(self, url, pages):
        seen = []

        def fake_run(argv, **_kwargs):
            seen.append(argv)
            if "-o" in argv:
                Path(argv[argv.index("-o") + 1]).write_bytes(b"x")
            return subprocess.CompletedProcess(argv, 0, "{}", "")

        get_text, _ = fake_get_text(pages)
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(socket, "getaddrinfo", return_value=answer_for(PUBLIC_IP)),
            patch.object(web_text, "get_text", side_effect=get_text),
            patch.object(social, "command", return_value=["yt-dlp"]),
            patch.object(effects, "run", side_effect=fake_run),
            patch("getbrolls.media.run", side_effect=fake_media_run),
        ):
            social.download_segment(url, Path(tmp) / "clip.mp4", 0, 2)
        self.assertEqual(1, len(seen))
        return seen[0]

    def test_every_format_alternative_of_an_open_web_link_requires_an_http_or_hls_protocol(self):
        argv = self.capture(STREAM, {STREAM: MEDIA_PLAYLIST})
        selector = argv[argv.index("-f") + 1]
        for alternative in selector.split("/"):
            for part in alternative.split("+"):
                with self.subTest(part=part):
                    self.assertIn(social.HTTP_PROTOCOL_FILTER, part)

    def test_a_youtube_link_keeps_its_selector_as_before(self):
        argv = self.capture("https://www.youtube.com/watch?v=aaaaaaaaaaa", {})
        self.assertNotIn("protocol", argv[argv.index("-f") + 1])


@unittest.skipUnless(YT_DLP and FFMPEG, "yt-dlp and FFmpeg required")
class NonHttpFormatsNeverConnectTests(unittest.TestCase):
    """With the real tools: an `rtmp`/`rtmps`/`ftp` format aimed at the loopback gets no connection at all."""

    def download(self, fmt):
        listener = Listener(self)
        fmt["url"] = fmt["url"].format(port=listener.port)
        info = {
            "id": "x",
            "title": "x",
            "extractor": "generic",
            "extractor_key": "Generic",
            "webpage_url": "https://cdn.videos.example/v/x.mp4",
            "formats": [{"format_id": "0", "ext": "mp4", "vcodec": "h264", "acodec": "aac", **fmt}],
        }
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "x.info.json"
            path.write_text(json.dumps(info), encoding="utf-8")
            arguments = social.segment_arguments(0, 2, Path(tmp) / "out.mp4", open_web=True)
            base = [str(YT_DLP), "--ignore-config", "--socket-timeout", "5", "--retries", "0"]
            with (
                patch.object(social, "command", return_value=base),
                social._egress(True),
                self.assertRaises(ProviderError),
            ):
                social.run([*arguments, "--load-info-json", str(path)], timeout=60, op="segment")
        time.sleep(0.3)
        return listener.accepted

    def test_rtmp_rtmps_and_ftp_formats_are_never_selected(self):
        for scheme in ("rtmp", "rtmps", "ftp"):
            with self.subTest(scheme=scheme):
                self.assertEqual(0, self.download({"url": scheme + "://127.0.0.1:{port}/live/x.mp4"}))

    def test_a_non_http_url_disguised_as_hls_never_connects(self):
        # Even if the format passes the selector, the native downloader opens neither `rtmp` nor `ftp`: the second lock.
        for scheme in ("rtmp", "ftp"):
            with self.subTest(scheme=scheme):
                fmt = {"url": scheme + "://127.0.0.1:{port}/live/x.m3u8", "protocol": "m3u8"}
                self.assertEqual(0, self.download(fmt))


class BadHostTests(unittest.TestCase):
    """A host with an empty or long label and an unclosed bracket: `ProviderError`, with no DNS and no traceback."""

    BAD_URLS = (
        "https://a..b.example/x.m3u8",
        "https://" + "a" * 64 + ".example/x.m3u8",
        "https://[::1/x.m3u8",
        "https://[1:2:3]/x.m3u8",
    )

    def test_the_transport_refuses_them_before_dns(self):
        with patch.object(socket, "getaddrinfo", side_effect=AssertionError("no DNS")):
            for url in self.BAD_URLS:
                with self.subTest(url=url), self.assertRaises(ProviderError) as caught:
                    gb_http.public_destination(url)
                self.assertNotIn("idna", str(caught.exception))

    def test_an_idna_failure_inside_getaddrinfo_is_a_refusal_too(self):
        with (
            patch.object(socket, "getaddrinfo", side_effect=UnicodeError("encoding with 'idna' codec failed")),
            self.assertRaises(ProviderError) as caught,
        ):
            gb_http.public_destination("https://videos.example/x.m3u8")
        self.assertNotIn("idna", str(caught.exception))

    def test_resolve_answers_a_provider_refusal(self):
        with patch.object(socket, "getaddrinfo", side_effect=AssertionError("no DNS")):
            for url in self.BAD_URLS[:2]:
                with self.subTest(url=url), self.assertRaises(ProviderError):
                    providers.resolve(url)

    def test_public_url_rejects_a_broken_bracket_instead_of_raising(self):
        for url in ("https://[::1/x.mp4", "https://[zz]/x.mp4"):
            with self.subTest(url=url):
                self.assertIsNone(gb_http.public_url(url))

    def test_the_proxy_refuses_them_with_a_reply_and_no_traceback(self):
        stderr = io.StringIO()
        with (
            egress_proxy.GuardedProxy() as proxy,
            patch.object(socket, "getaddrinfo", side_effect=UnicodeError("encoding with 'idna' codec failed")),
            contextlib.redirect_stderr(stderr),
            self.assertLogs("getbrolls.egress_proxy", level="WARNING") as cm,
        ):
            for host in ("a..b.example", "a" * 64 + ".example", "idna.example"):
                with self.subTest(host=host):
                    self.assertRegex(exchange(proxy.url, f"CONNECT {host}:443 HTTP/1.1\r\n\r\n".encode()), r" 40[03] ")
        self.assertNotIn("Traceback", stderr.getvalue())
        self.assertEqual(3, "\n".join(cm.output).count("reason=bad_target"))

    def test_a_playlist_entry_with_a_broken_bracket_is_not_public(self):
        playlist = MEDIA_PLAYLIST.replace("seg0.ts", "https://[::1/s.ts")
        get_text, _ = fake_get_text({STREAM: playlist})
        with (
            patch.object(socket, "getaddrinfo", return_value=answer_for(PUBLIC_IP)),
            patch.object(web_text, "get_text", side_effect=get_text),
            self.assertLogs("getbrolls.stream_check", level="WARNING") as cm,
            self.assertRaises(ProviderError),
        ):
            stream_check.vet(STREAM)
        self.assertIn("reason=uri_not_public", "\n".join(cm.output))


class HeadDeadlineTests(unittest.TestCase):
    """A client that sends one byte at a time, always within the timeout of each `recv`, does not hold the slot."""

    def test_a_trickled_head_is_cut_at_the_total_deadline(self):
        head = b"CONNECT cdn.videos.example:443 HTTP/1.1\r\nX-Pad: " + b"a" * 40
        with (
            patch.object(egress_proxy, "HEAD_TIMEOUT_S", 0.6),
            egress_proxy.GuardedProxy() as proxy,
            self.assertLogs("getbrolls.egress_proxy", level="WARNING") as cm,
            dial(proxy.url) as client,
        ):
            elapsed = _trickle_until_answered(client, head)
        self.assertIsNotNone(elapsed, "the proxy held the head past the total deadline")
        self.assertLess(elapsed or 0.0, 2.0)
        self.assertIn("reason=head_timeout", "\n".join(cm.output))


def _trickle_until_answered(client, data, gap=0.1):
    """Sends `data` one byte every `gap` s; the seconds until the proxy answers or closes, `None` if it never does."""
    started = time.monotonic()
    client.settimeout(gap)
    for byte in data:
        try:
            client.sendall(bytes([byte]))
            client.recv(1024)  # a response (the 400) or end of file: the proxy cut it
        except TimeoutError:
            continue
        except OSError:
            pass
        return time.monotonic() - started
    return None


class PlaylistParserDifferentialTests(unittest.TestCase):
    """What FFmpeg would read differently (a backslash inside quotes, a declared charset) does not pass."""

    def test_a_backslash_inside_a_quoted_value_is_refused(self):
        for tag in (
            '#EXT-X-MAP:URI="https:\\/\\/127.0.0.1/i.mp4"',
            '#EXT-X-MAP:URI="init.mp4\\",URI=x"',
            '#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a\\b",URI="audio/index.m3u8"',
        ):
            playlist = MEDIA_PLAYLIST.replace('#EXT-X-MAP:URI="init.mp4"', tag)
            get_text, _ = fake_get_text({STREAM: playlist})
            with (
                self.subTest(tag=tag),
                patch.object(socket, "getaddrinfo", return_value=answer_for(PUBLIC_IP)),
                patch.object(web_text, "get_text", side_effect=get_text),
                self.assertLogs("getbrolls.stream_check", level="WARNING") as cm,
                self.assertRaises(ProviderError),
            ):
                stream_check.vet(STREAM)
            self.assertIn("reason=malformed_playlist", "\n".join(cm.output))


class NativeDownloaderAttributeReaderTests(unittest.TestCase):
    """S01: what really reads the playlist is yt-dlp's native downloader, which finds `URI=` with `[A-Z0-9-]+=`."""

    HIDDEN = "https://127.0.0.1/secret"
    MAP = '#EXT-X-MAP:URI="init.mp4"'
    KEY = next(line for line in MEDIA_PLAYLIST.splitlines() if line.startswith("#EXT-X-KEY"))
    TAGS = (
        f'#EXT-X-KEY:METHOD=AES-128,X_URI="{HIDDEN}"',
        f'#EXT-X-KEY:METHOD=AES-128,_URI="{HIDDEN}"',
        f'#EXT-X-MAP:X_URI="{HIDDEN}"',
        f'#EXT-X-MAP:_URI="{HIDDEN}"',
        '#EXT-X-KEY:METHOD=AES-128,X_URI="https://keys.example/k"',
        '#EXT-X-MAP:_URI="https://keys.example/init.mp4"',
        f"#EXT-X-MAP:X_URI={HIDDEN}",
    )

    def vet_with(self, tag, marker):
        playlist = MEDIA_PLAYLIST.replace(marker, tag)
        get_text, _ = fake_get_text({STREAM: playlist})
        with (
            patch.object(socket, "getaddrinfo", return_value=answer_for(PUBLIC_IP)),
            patch.object(web_text, "get_text", side_effect=get_text),
            self.assertLogs("getbrolls.stream_check", level="WARNING") as cm,
            self.assertRaises(ProviderError),
        ):
            stream_check.vet(STREAM)
        return "\n".join(cm.output)

    def test_an_attribute_name_outside_the_native_reader_alphabet_is_refused(self):
        for tag in self.TAGS:
            marker = self.MAP if tag.startswith("#EXT-X-MAP") else self.KEY
            with self.subTest(tag=tag):
                self.assertIn("reason=malformed_playlist", self.vet_with(tag, marker))

    def test_what_the_native_reader_finds_must_be_what_was_vetted(self):
        for tag in (
            '#EXT-X-MAP:URI="init.mp4",FOO=bar"URI=https://127.0.0.1/i.mp4',
            '#EXT-X-MAP:URI="init.mp4",A_URI=x',
        ):
            with self.subTest(tag=tag):
                self.assertIn("reason=malformed_playlist", self.vet_with(tag, self.MAP))

    def test_an_ordinary_playlist_still_passes(self):
        get_text, _ = fake_get_text({STREAM: MEDIA_PLAYLIST})
        with (
            patch.object(socket, "getaddrinfo", return_value=answer_for(PUBLIC_IP)),
            patch.object(web_text, "get_text", side_effect=get_text),
        ):
            self.assertEqual(STREAM, stream_check.vet(STREAM))


class PlaylistBytesTests(GetTextTransportTests):
    """The playlist is read from its bytes, as yt-dlp does; a charset declared in the response changes nothing."""

    def test_a_declared_charset_does_not_change_how_the_playlist_reads(self):
        for charset in ("utf-16", "utf-7", "cp037"):
            with self.subTest(charset=charset):
                headers = [f"Content-Type: application/vnd.apple.mpegurl; charset={charset}"]
                self.exercise([response(MEDIA_PLAYLIST.encode("ascii"), headers=headers)])
                self.assertEqual(STREAM, stream_check.vet(STREAM))

    def test_a_private_segment_is_refused_whatever_the_declared_charset(self):
        body = MEDIA_PLAYLIST.replace("seg0.ts", "https://127.0.0.1/s.ts").encode("ascii")
        for charset in ("utf-16", "cp037"):
            with self.subTest(charset=charset), self.assertRaises(ProviderError):
                headers = [f"Content-Type: application/vnd.apple.mpegurl; charset={charset}"]
                self.exercise([response(body, headers=headers)])
                stream_check.vet(STREAM)

    def test_get_text_with_an_encoding_ignores_the_declared_charset(self):
        self.exercise([response("ação".encode(), headers=["Content-Type: text/plain; charset=utf-16"])])
        self.assertEqual("ação", web_text.get_text("https://page.example/a", 1024, encoding="utf-8")[1])


class MulticastTests(unittest.TestCase):
    """Multicast (IPv4 and IPv6) and the SRv6 block `5f00::/16` do not count as a public destination."""

    def test_multicast_and_srv6_are_not_global(self):
        for ip in ("ff02::1", "ff0e::1", "224.0.0.1", "239.255.255.250", "5f00::1"):
            with self.subTest(ip=ip):
                self.assertFalse(gb_http.public_address(ip))

    def test_ordinary_public_addresses_still_are(self):
        for ip in (PUBLIC_IP, "2606:4700:4700::1111"):
            with self.subTest(ip=ip):
                self.assertTrue(gb_http.public_address(ip))


if __name__ == "__main__":
    unittest.main()
