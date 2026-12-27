"""Authenticated download: `http.download(headers, allow_signed)` and `api.download` confined to the workdir."""

import email.message
import hashlib
import io
import json as _json
import os
import tempfile
import unittest
import urllib.error
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import MagicMock, patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from test_sdk_loader import LoaderTestCase

from getbrolls import http
from getbrolls.http import ProviderError
from getbrolls.sdk import api as sdk_api
from getbrolls.sdk.api import PluginApi, route_scope
from getbrolls.sdk.manifest import read_manifest
from getbrolls.sdk.registry import Registry

SIGNED = "https://cdn.demo.example/v.mp4?X-Amz-Signature=abc123&X-Amz-Credential=key"
TOKEN = "Bearer test-secret"


def _assert_secret_absent_everywhere(case, exc, secret):
    """`secret` must not appear in `str`/`repr` of the exception or in the `__cause__`/`__context__` chain."""
    case.assertNotIn(secret, str(exc))
    case.assertNotIn(secret, repr(exc))
    case.assertNotIn(secret, repr(exc.__cause__))
    case.assertNotIn(secret, repr(exc.__context__))


class _Response:
    def __init__(self, body):
        self._body = body
        self._pos = 0
        self.status = 200
        self.headers = {"Content-Length": str(len(body))}

    def read(self, n=-1):
        if n is None or n < 0:
            n = len(self._body) - self._pos
        chunk = self._body[self._pos : self._pos + n]
        self._pos += len(chunk)
        return chunk

    def __enter__(self):
        return self

    def __exit__(self, *exc_info):
        return False


class _RecordingOpener:
    def __init__(self, body=b"0123456789"):
        self.body = body
        self.requests = []

    def open(self, request, timeout=None):
        self.requests.append(request)
        return _Response(self.body)


class HttpDownloadTests(unittest.TestCase):
    def test_headers_reach_the_request_but_never_the_log(self):
        opener = _RecordingOpener()
        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(http, "_opener", return_value=opener),
            self.assertLogs("getbrolls.http", level="DEBUG") as cm,
        ):
            http.download("https://videos.demo.example/v.mp4", Path(tmp) / "v.mp4", headers={"Authorization": TOKEN})
        self.assertEqual(TOKEN, opener.requests[0].get_header("Authorization"))
        self.assertNotIn("test-secret", "\n".join(cm.output))
        self.assertNotIn("Authorization", "\n".join(cm.output))

    def test_signed_url_needs_allow_signed(self):
        opener = _RecordingOpener()
        with tempfile.TemporaryDirectory() as tmp, patch.object(http, "_opener", return_value=opener):
            with self.assertRaises(ProviderError):
                http.download(SIGNED, Path(tmp) / "a.mp4")
            self.assertEqual([], opener.requests)
            http.download(SIGNED, Path(tmp) / "b.mp4", allow_signed=True)
            self.assertEqual(b"0123456789", (Path(tmp) / "b.mp4").read_bytes())

    def test_allow_signed_still_refuses_userinfo_http_and_private_hosts(self):
        for url in (
            "https://user:pass@cdn.demo.example/v.mp4",
            "http://cdn.demo.example/v.mp4",
            "https://127.0.0.1/v.mp4",
            "https://localhost/v.mp4",
        ):
            with self.subTest(url=url), tempfile.TemporaryDirectory() as tmp, self.assertRaises(ProviderError):
                http.download(url, Path(tmp) / "v.mp4", allow_signed=True)

    def test_public_url_default_is_unchanged(self):
        self.assertIsNone(http.public_url(SIGNED))
        self.assertEqual(SIGNED, http.public_url(SIGNED, allow_signed=True))

    def test_header_injection_reaching_http_client_never_leaks_the_value(self):
        """Second layer (defense in depth): even if something calls `http.download`
        directly, skipping the SDK validator, and the transport refuses the header (as
        `http.client.putheader` does for CR/LF), the exception never echoes the value, neither
        in `str`/`repr` nor in `__cause__`/`__context__` (`from None` alone does not remove
        `__context__`; see the comment in `download()`)."""

        class _RejectingOpener:
            def open(self, request, timeout=None):
                for _name, value in request.header_items():
                    if any(ch in value for ch in ("\r", "\n", "\x00")):
                        raise ValueError(f"Invalid header value b{value.encode('utf-8', 'backslashreplace')!r}")
                return _Response(b"0123456789")

        for bad_headers in ({"Authorization": "Token secret\n"}, {"X-Api-Key": "secret\n"}):
            with (
                self.subTest(bad_headers=bad_headers),
                tempfile.TemporaryDirectory() as tmp,
                patch.object(http, "_opener", return_value=_RejectingOpener()),
                self.assertRaises(ProviderError) as caught,
            ):
                http.download("https://videos.demo.example/v.mp4", Path(tmp) / "v.mp4", headers=bad_headers)
            _assert_secret_absent_everywhere(self, caught.exception, "secret")

    def test_http_error_body_is_not_echoed_when_headers_are_present(self):
        body = b'{"Code":"AccessDenied","AWSAccessKeyId":"FAKE-TEST-KEY"}'

        class _ErrorOpener:
            def open(self, request, timeout=None):
                raise urllib.error.HTTPError(
                    request.full_url, 403, "Forbidden", email.message.Message(), io.BytesIO(body)
                )

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(http, "_opener", return_value=_ErrorOpener()),
            self.assertRaises(ProviderError) as caught,
        ):
            http.download("https://videos.demo.example/v.mp4", Path(tmp) / "v.mp4", headers={"Authorization": TOKEN})
        self.assertEqual("The source returned HTTP 403 for the media download", str(caught.exception))
        self.assertNotIn("FAKE-TEST-KEY", str(caught.exception))

    def test_http_error_body_is_not_echoed_when_allow_signed(self):
        body = b'{"Code":"AccessDenied","AWSAccessKeyId":"FAKE-TEST-KEY"}'

        class _ErrorOpener:
            def open(self, request, timeout=None):
                raise urllib.error.HTTPError(
                    request.full_url, 403, "Forbidden", email.message.Message(), io.BytesIO(body)
                )

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(http, "_opener", return_value=_ErrorOpener()),
            self.assertRaises(ProviderError) as caught,
        ):
            http.download(SIGNED, Path(tmp) / "v.mp4", allow_signed=True)
        self.assertEqual("The source returned HTTP 403 for the media download", str(caught.exception))
        self.assertNotIn("FAKE-TEST-KEY", str(caught.exception))

    def test_http_error_body_is_still_echoed_without_headers_or_allow_signed(self):
        """Earlier behavior kept: with no header and no signed URL, the error body
        (cut short by `stderr_tail`) still helps to diagnose; no plugin secret is at
        stake on this path."""
        body = b"quota exceeded for this key"

        class _ErrorOpener:
            def open(self, request, timeout=None):
                raise urllib.error.HTTPError(
                    request.full_url, 403, "Forbidden", email.message.Message(), io.BytesIO(body)
                )

        with (
            tempfile.TemporaryDirectory() as tmp,
            patch.object(http, "_opener", return_value=_ErrorOpener()),
            self.assertRaises(ProviderError) as caught,
        ):
            http.download("https://videos.demo.example/v.mp4", Path(tmp) / "v.mp4")
        self.assertIn("quota exceeded for this key", str(caught.exception))

    def test_get_json_403_body_is_still_echoed_for_a_builtin_style_call_with_headers(self):
        """The gate depends only on `quiet_errors`, an explicit parameter that only the SDK
        sets, never on whether `headers` is present. Without plugins the output does not change:
        a built-in provider that sends a header (such as Pexels with `Authorization`) and does
        not pass `quiet_errors` keeps the usual message, body included."""
        body = b'{"error":"forbidden","fake_key":"FAKE-TEST-KEY"}'

        class _ErrorOpener:
            def open(self, request, timeout=None):
                raise urllib.error.HTTPError(
                    request.full_url, 403, "Forbidden", email.message.Message(), io.BytesIO(body)
                )

        with (
            patch.object(http, "_opener", return_value=_ErrorOpener()),
            patch.object(http, "_network_url"),
            self.assertRaises(ProviderError) as caught,
        ):
            http.get_json("https://api.example.com/v1/videos/1", headers={"Authorization": TOKEN})
        self.assertIn("FAKE-TEST-KEY", str(caught.exception))

    def test_get_json_403_body_is_dropped_with_quiet_errors(self):
        """The same call as the previous one, now with an explicit `quiet_errors=True` (what
        the SDK always does): the body disappears from the message."""
        body = b'{"error":"forbidden","fake_key":"FAKE-TEST-KEY"}'

        class _ErrorOpener:
            def open(self, request, timeout=None):
                raise urllib.error.HTTPError(
                    request.full_url, 403, "Forbidden", email.message.Message(), io.BytesIO(body)
                )

        with (
            patch.object(http, "_opener", return_value=_ErrorOpener()),
            patch.object(http, "_network_url"),
            self.assertRaises(ProviderError) as caught,
        ):
            http.get_json("https://api.example.com/v1/videos/1", headers={"Authorization": TOKEN}, quiet_errors=True)
        self.assertEqual(
            "The source refused the request because of authentication, permission or quota (HTTP 403)",
            str(caught.exception),
        )
        self.assertNotIn("FAKE-TEST-KEY", str(caught.exception))

    def test_get_json_403_body_is_not_echoed_when_keep_signed(self):
        """`keep_signed=True` implies `quiet_errors`, even without passing it explicitly
        (a signed URL kept in the response is exactly the kind of call whose error
        body might reflect it back)."""
        body = b'{"error":"forbidden","fake_key":"FAKE-TEST-KEY"}'

        class _ErrorOpener:
            def open(self, request, timeout=None):
                raise urllib.error.HTTPError(
                    request.full_url, 403, "Forbidden", email.message.Message(), io.BytesIO(body)
                )

        with (
            patch.object(http, "_opener", return_value=_ErrorOpener()),
            patch.object(http, "_network_url"),
            self.assertRaises(ProviderError) as caught,
        ):
            http.get_json("https://api.example.com/v1/videos/1", keep_signed=True)
        self.assertNotIn("FAKE-TEST-KEY", str(caught.exception))

    def test_get_json_403_body_is_still_echoed_by_default(self):
        """Earlier behavior kept (built-in providers without `quiet_errors`, such as
        NASA/Commons/Pixabay through the query string): the error body still helps to
        diagnose when nobody asked for silence."""
        body = b"quota exceeded for this key"

        class _ErrorOpener:
            def open(self, request, timeout=None):
                raise urllib.error.HTTPError(
                    request.full_url, 403, "Forbidden", email.message.Message(), io.BytesIO(body)
                )

        with (
            patch.object(http, "_opener", return_value=_ErrorOpener()),
            patch.object(http, "_network_url"),
            self.assertRaises(ProviderError) as caught,
        ):
            http.get_json("https://api.example.com/v1/videos/1")
        self.assertIn("quota exceeded for this key", str(caught.exception))


class PluginDownloadTests(LoaderTestCase):
    def api(self):
        return PluginApi(read_manifest(self.install()), Registry())

    def test_download_lands_in_the_workdir_with_headers(self):
        api = self.api()
        opener = _RecordingOpener()
        with (
            tempfile.TemporaryDirectory() as work,
            patch.object(http, "_opener", return_value=opener),
            route_scope("demo", Path(work)),
            self.assertLogs("getbrolls", level="DEBUG") as cm,
        ):
            target = api.download(
                "https://demo.example/files/1?signature=abc", "original.mp4", {"Authorization": TOKEN}
            )
            self.assertEqual(Path(work).resolve() / "original.mp4", target)
            self.assertEqual(b"0123456789", target.read_bytes())
        self.assertEqual(TOKEN, opener.requests[0].get_header("Authorization"))
        joined = "\n".join(cm.output)
        self.assertNotIn("test-secret", joined)
        self.assertNotIn("signature=abc", joined)

    def test_download_outside_a_route_is_refused(self):
        with self.assertRaises(ProviderError) as caught:
            self.api().download("https://demo.example/files/1", "a.mp4")
        self.assertIn("Route.prepare", str(caught.exception))

    def test_scope_of_another_plugin_does_not_count(self):
        with tempfile.TemporaryDirectory() as work, route_scope("other", Path(work)), self.assertRaises(ProviderError):
            self.api().download("https://demo.example/files/1", "a.mp4")

    def test_host_outside_permissions_is_refused_and_logged(self):
        api = self.api()
        with (
            tempfile.TemporaryDirectory() as work,
            route_scope("demo", Path(work)),
            self.assertLogs("getbrolls.sdk", level="WARNING") as cm,
            self.assertRaises(ProviderError),
        ):
            api.download("https://other.example/files/1?token=x", "a.mp4")
        self.assertIn("event=plugin_request_refused", "\n".join(cm.output))
        self.assertNotIn("token=x", "\n".join(cm.output))

    def test_file_name_cannot_escape_the_workdir(self):
        api = self.api()
        with tempfile.TemporaryDirectory() as work, route_scope("demo", Path(work)):
            for bad in (
                "../outside.mp4",
                "sub/folder.mp4",
                ".hidden",
                "a..b",
                "",
                "x" * 200,
                # Windows reserved names (case-insensitive, stem = before the first dot)
                # and a name that ends in ".": even outside Windows, the file can end up
                # synced or opened there.
                "CON.mp4",
                "con",
                "NUL",
                "lpt1.txt",
                "COM1.mov",
                "video.",
            ):
                with self.subTest(bad=bad), self.assertRaises(ProviderError):
                    api.download("https://demo.example/files/1", bad)

    def test_headers_must_be_text(self):
        api = self.api()
        not_text: Any = {"Authorization": 123}  # wrong type on purpose: the refusal happens at run time
        with tempfile.TemporaryDirectory() as work, route_scope("demo", Path(work)), self.assertRaises(ProviderError):
            api.download("https://demo.example/files/1", "a.mp4", not_text)

    def test_header_control_characters_are_rejected_and_never_echoed(self):
        """Layer 1 (the SDK validator, `PluginApi._validate_headers`, used by `download`
        and `get_json`): CR/LF/NUL in a header value never gets near the transport, and the
        error message never echoes the value, only the header name."""
        api = self.api()
        for bad_headers in ({"Authorization": "Token secret\n"}, {"X-Api-Key": "secret\n"}):
            with (
                self.subTest(bad_headers=bad_headers),
                tempfile.TemporaryDirectory() as work,
                route_scope("demo", Path(work)),
                self.assertRaises(ProviderError) as caught,
            ):
                api.download("https://demo.example/files/1", "a.mp4", bad_headers)
            _assert_secret_absent_everywhere(self, caught.exception, "secret")

    def test_get_json_header_control_characters_are_rejected_and_never_echoed(self):
        api = self.api()
        with self.assertRaises(ProviderError) as caught:
            api.get_json("https://demo.example/files/1", headers={"Authorization": "Token secret\n"})
        _assert_secret_absent_everywhere(self, caught.exception, "secret")

    def test_forbidden_transport_header_names_are_rejected(self):
        """Without this, a plugin could do domain fronting: the TLS connection goes to the
        host validated in permissions.network, but a `Host` chosen by the plugin would
        route the origin request to another destination."""
        api = self.api()
        for name in ("Host", "host", "Content-Length", "Transfer-Encoding", "Connection"):
            with (
                self.subTest(name=name),
                tempfile.TemporaryDirectory() as work,
                route_scope("demo", Path(work)),
                self.assertRaises(ProviderError),
            ):
                api.download("https://demo.example/files/1", "a.mp4", {name: "evil.example"})

    def test_invalid_header_name_never_echoes_the_name(self):
        """An invalid header name can carry the whole header smuggled inside it
        (`{"Authorization: Bearer <secret>": ""}` has a name with ':' and a space, so
        it fails the token regex): the message must not echo that `name`, not even in
        the cause or context."""
        api = self.api()
        bad_headers = {"Authorization: Bearer leaked-secret": ""}
        with (
            tempfile.TemporaryDirectory() as work,
            route_scope("demo", Path(work)),
            self.assertRaises(ProviderError) as caught,
        ):
            api.download("https://demo.example/files/1", "a.mp4", bad_headers)
        _assert_secret_absent_everywhere(self, caught.exception, "leaked-secret")

    def test_header_value_out_of_latin1_never_leaks_via_context(self):
        """The latin-1 check must not use `try/except UnicodeEncodeError`: the
        stdlib's `UnicodeEncodeError` includes the value in its own `repr`, and that
        survives in `exc.__context__` even with `raise ... from None` (only
        `__cause__`/`__suppress_context__` are cleared)."""
        api = self.api()
        bad_headers = {"X-Api-Key": "secret-éĀ"}  # Ā is outside latin-1
        with (
            tempfile.TemporaryDirectory() as work,
            route_scope("demo", Path(work)),
            self.assertRaises(ProviderError) as caught,
        ):
            api.download("https://demo.example/files/1", "a.mp4", bad_headers)
        _assert_secret_absent_everywhere(self, caught.exception, "secret-")

    def test_other_control_characters_in_header_value_are_rejected(self):
        """Not only `\\r`/`\\n`/NUL: every `0x01`-`0x1f` and `0x7f` (DEL)."""
        api = self.api()
        for bad_char in ("\x01", "\x1f", "\x7f"):
            with (
                self.subTest(bad_char=repr(bad_char)),
                tempfile.TemporaryDirectory() as work,
                route_scope("demo", Path(work)),
                self.assertRaises(ProviderError),
            ):
                api.download("https://demo.example/files/1", "a.mp4", {"X-Api-Key": f"secret{bad_char}end"})

    def test_get_json_through_the_plugin_path_always_drops_the_error_body(self):
        """`PluginApi.get_json` always passes `quiet_errors=True` to the core, unlike
        a built-in provider, which never sets this parameter and keeps the usual
        message (see `HttpDownloadTests` for the built-in side)."""
        api = self.api()
        body = b'{"error":"forbidden","fake_key":"FAKE-TEST-KEY"}'

        class _ErrorOpener:
            def open(self, request, timeout=None):
                raise urllib.error.HTTPError(
                    request.full_url, 403, "Forbidden", email.message.Message(), io.BytesIO(body)
                )

        with patch.object(http, "_opener", return_value=_ErrorOpener()), self.assertRaises(ProviderError) as caught:
            api.get_json("https://demo.example/v1/videos/1")
        self.assertEqual(
            "The source refused the request because of authentication, permission or quota (HTTP 403)",
            str(caught.exception),
        )
        self.assertNotIn("FAKE-TEST-KEY", str(caught.exception))


class SignedJsonTests(unittest.TestCase):
    def fake_response(self, payload):

        class _Resp(io.BytesIO):
            status = 200
            headers: ClassVar[dict] = {}

            def __enter__(self):
                return self

            def __exit__(self, *exc):
                return False

        return _Resp(_json.dumps(payload).encode())

    def test_get_json_keep_signed_returns_signed_url_without_cache(self):

        signed = "https://cdn.example.com/f.mp4?X-Amz-Signature=abc&X-Amz-Expires=60"
        opener = MagicMock()
        opener.open.side_effect = lambda *a, **k: self.fake_response({"download_url": signed, "token": "t"})
        with patch.object(http, "_opener", return_value=opener), patch.object(http, "_network_url"):
            scrubbed = http.get_json("https://api.example.com/dl")
            kept = http.get_json("https://api.example.com/dl", keep_signed=True)
        self.assertIsNone(scrubbed["download_url"])
        self.assertEqual(signed, kept["download_url"])
        self.assertNotIn("token", kept)

    def test_keep_signed_refuses_cache(self):

        with self.assertRaises(http.ProviderError):
            http.get_json("https://api.example.com/dl", cache_ttl=60, keep_signed=True)

    def test_keep_signed_success_leaves_no_cache_file(self):

        url = "https://api.example.com/dl-keep-signed-no-cache"
        signed = "https://cdn.example.com/f.mp4?X-Amz-Signature=abc&X-Amz-Expires=60"
        opener = MagicMock()
        opener.open.side_effect = lambda *a, **k: self.fake_response({"download_url": signed})
        with tempfile.TemporaryDirectory() as tmp, patch.dict(os.environ, {"GB_CACHE_DIR": tmp}):
            with patch.object(http, "_opener", return_value=opener), patch.object(http, "_network_url"):
                data = http.get_json(url, keep_signed=True)
            self.assertEqual(signed, data["download_url"])
            cache_path = Path(tmp) / (hashlib.sha256(url.encode()).hexdigest() + ".json")
            self.assertFalse(cache_path.exists())
            self.assertEqual([], list(Path(tmp).glob("*.json")))

    def test_plugin_api_forwards_keep_signed(self):

        manifest = {
            "id": "demo",
            "contributes": {"providers": [], "presets": [], "routes": [], "commands": []},
            "permissions": {"network": ["api.example.com"], "env": [], "paths": []},
        }
        api = PluginApi(manifest, Registry())
        with patch.object(sdk_api, "get_json", return_value={"ok": True}) as fake:
            api.get_json("https://api.example.com/dl", keep_signed=True)
        self.assertTrue(fake.call_args.kwargs["keep_signed"])
        self.assertEqual(0, fake.call_args.kwargs["cache_ttl"])


if __name__ == "__main__":
    unittest.main()
