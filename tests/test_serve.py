"""`gb.py serve` starts a local read-only server for brolls/review.html."""

import json

# Reimport with an alias only to isolate the setup of the test that needs it
# (same reason as redefined-outer-name in tests/pylintrc).
import json as _json  # pylint: disable=reimported
import os
import shutil
import signal
import socket
import subprocess

# Reimport with an alias only to isolate the setup of the test that needs it
# (same reason as redefined-outer-name in tests/pylintrc).
import subprocess as _subprocess  # pylint: disable=reimported
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from pathlib import Path
from unittest.mock import patch

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _paths import (  # noqa: F401  (import side effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
    CLI_ARGV,
    ROOT,
)
from _timing import best_of

from getbrolls import saved_decisions, serve, serve_port


class ServeStartTests(unittest.TestCase):
    def _project_with_review(self, root):
        brolls = root / "brolls"
        brolls.mkdir(parents=True)
        (brolls / "review.html").write_text("<html>storyboard</html>", encoding="utf-8")
        return root

    @contextmanager
    def _running(self, server):
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    def test_missing_review_html_raises_value_error(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "brolls").mkdir()
            with self.assertRaises(ValueError):
                serve.start(root)

    def test_start_binds_ephemeral_port_and_serves_review_html_with_no_store(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project_with_review(Path(tmp))
            server, port = serve.start(root, port=0)
            self.assertGreater(port, 0)
            self.assertEqual("127.0.0.1", server.server_address[0])
            with (
                self._running(server),
                urllib.request.urlopen(f"http://127.0.0.1:{port}/review.html", timeout=5) as response,
            ):
                self.assertEqual(200, response.status)
                self.assertIn(b"storyboard", response.read())
                self.assertEqual("no-store", response.headers.get("Cache-Control"))

    def test_get_outside_served_directory_is_404(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project_with_review(Path(tmp))
            # A file outside brolls/ must never be reachable through the server.
            (root / "secret.txt").write_text("nope", encoding="utf-8")
            server, port = serve.start(root, port=0)
            with self._running(server):
                with (
                    self.assertRaises(urllib.error.HTTPError) as ctx,
                    urllib.request.urlopen(f"http://127.0.0.1:{port}/../secret.txt", timeout=5),
                ):
                    pass
                self.assertEqual(404, ctx.exception.code)

    def test_second_start_on_busy_port_picks_another(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project_with_review(Path(tmp))
            first, first_port = serve.start(root, port=0)
            try:
                second, second_port = serve.start(root, port=first_port)
                try:
                    self.assertNotEqual(first_port, second_port)
                finally:
                    second.server_close()
            finally:
                first.server_close()


def _project_with_page(root, page="<html><head></head><body>storyboard</body></html>"):
    (root / "brolls").mkdir(parents=True)
    (root / "brolls" / "review.html").write_text(page, encoding="utf-8")
    return root


@contextmanager
def _served(root, port: int | None = 0):
    """The server of this project, in a thread."""
    server, bound = serve.start(root, port=port)
    # It looks for the end of the test often: each of these tests raises several servers.
    thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
    thread.start()
    try:
        yield server, bound
    finally:
        server.shutdown()
        thread.join(timeout=5)
        server.server_close()


def _free_port():
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        return probe.getsockname()[1]


class SameAddressTests(unittest.TestCase):
    """The browser keeps the choices that were not saved by address, so a restart goes back to the same port."""

    def _open(self, port):
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/review.html", timeout=5) as response:
            response.read()

    @unittest.skipIf(sys.platform == "win32", "Windows gives the port back without the option that this test is about")
    def test_a_restart_takes_back_the_port_that_it_has_just_left(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _project_with_page(Path(tmp) / "p")
            with _served(root) as (_, port):
                # The side that closes a connection first keeps the port held for up to a minute.
                self._open(port)
            for _ in range(2):
                with _served(root, port) as (_, again):
                    self._open(again)
                self.assertEqual(port, again)

    def test_when_the_port_is_taken_the_last_port_of_the_project_comes_before_a_free_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            other = _project_with_page(Path(tmp) / "other")
            root = _project_with_page(Path(tmp) / "p")
            taken, last = _free_port(), _free_port()
            serve_port.remember_port(root, last)
            with _served(other, taken), _served(root, taken) as (_, port):
                self.assertEqual(last, port)

    def test_without_a_port_in_the_command_the_last_port_of_the_project_comes_first(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _project_with_page(Path(tmp) / "p")
            default, last = _free_port(), _free_port()
            with patch.object(serve, "DEFAULT_PORT", default):
                with _served(root, None) as (_, port):
                    self.assertEqual(default, port)
                # Whoever asks for a port gets that one, and the next start goes back to it.
                for wanted in (last, None):
                    with _served(root, wanted) as (_, port):
                        self.assertEqual(last, port)
                with _served(root, default) as (_, port):
                    self.assertEqual(default, port)

    def test_the_files_of_a_project_never_choose_its_port(self):
        """The browser keeps data by address: a folder from somebody else would read what another page left there."""
        with tempfile.TemporaryDirectory() as tmp:
            root = _project_with_page(Path(tmp) / "p")
            default, planted = _free_port(), _free_port()
            line = _json.dumps({"port": planted, "session": "s", "urls": []})
            for name in (serve.LOG_FILE, serve.LOG_ROTATE_FILE, serve.PID_FILE):
                (root / "brolls" / name).write_text(line + "\n", encoding="utf-8")
            with patch.object(serve, "DEFAULT_PORT", default):
                with _served(root, None) as (_, port):
                    self.assertEqual(default, port)
                with _served(root, default) as (_, port):
                    self.assertEqual(default, port)

    def test_each_project_has_its_own_port_and_a_copy_does_not_take_it(self):
        with tempfile.TemporaryDirectory() as tmp:
            roots = [_project_with_page(Path(tmp) / name) for name in ("one", "two")]
            ports = [40001, 40002]
            for root, port in zip(roots, ports, strict=True):
                serve_port.remember_port(root, port)
            self.assertEqual(ports, [serve_port.last_port(root) for root in roots])
            copy = Path(tmp) / "copy"
            shutil.copytree(roots[0], copy)
            self.assertIsNone(serve_port.last_port(copy))
            # The same folder, written in another way.
            self.assertEqual(40001, serve_port.last_port(copy / ".." / "one"))

    def test_a_kept_port_that_cannot_be_used_gives_a_free_one(self):
        with tempfile.TemporaryDirectory() as tmp:
            other = _project_with_page(Path(tmp) / "other")
            root = _project_with_page(Path(tmp) / "p")
            serve_port.remember_port(root, 40001)
            kept = serve_port._port_file(root)
            with _served(other) as (_, taken):
                wrongs = (b"", b"0", b"-1", b"80", b"1023", b"65536", b"8767.5", b"\xff\xfe", b"\xc2\xb2", b"9" * 5000)
                for wrong in (*wrongs, str(taken).encode()):
                    with self.subTest(wrong[:20]):
                        kept.write_bytes(wrong)
                        with _served(root, taken) as (_, port):
                            self.assertNotIn(port, (taken, 0, 80, 1023))
                        # The next start has a good one again.
                        self.assertEqual(port, serve_port.last_port(root))

    def test_a_personal_folder_that_takes_no_writes_never_stops_the_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = _project_with_page(Path(tmp) / "p")
            blocked = Path(tmp) / "file"
            blocked.write_text("not a folder", encoding="utf-8")
            with patch.dict(os.environ, {"GB_HOME": str(blocked)}), _served(root) as (_, port):
                self._open(port)
                self.assertIsNone(serve_port.last_port(root))

    @unittest.skipIf(sys.platform == "win32", "there the bind alone tells: it has no shared port")
    def test_a_port_with_another_program_on_every_address_is_never_shared(self):
        with tempfile.TemporaryDirectory() as tmp, socket.socket() as other:
            root = _project_with_page(Path(tmp) / "p")
            other.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            other.bind(("0.0.0.0", 0))  # noqa: S104 - the program that this server must not share a port with
            other.listen()
            taken = other.getsockname()[1]
            with _served(root, taken) as (_, port):
                self.assertNotEqual(taken, port)


class LastSaveTests(unittest.TestCase):
    """Two browsers, or two addresses: the page gets the last save, and never covers one that it did not see."""

    CARDS = tuple({"id": f"local:{name}", "signature": f"s-{name}", "reviewEpoch": f"e-{name}"} for name in "abc")

    def _page(self, cards=CARDS, project="p"):
        data = _json.dumps({"project": project, "items": list(cards)}).replace("<", "\\u003c")
        return f"<html><head></head><body><script>window.GETBROLLS_REVIEW={data};</script></body></html>"

    def _body(self, *rows, project="p"):
        kept = {row["id"]: row for row in rows}
        items = [{**card, "state": "pending", "comment": "", **kept.get(card["id"], {})} for card in self.CARDS]
        when = "2026-01-02T00:00:00.000Z"
        kind = {"type": "getbrolls-review", "templateVersion": 2}
        return {**kind, "project": project, "exportedAt": when, "items": items}

    def _row(self, name, state="approved", **extra):
        return {"id": f"local:{name}", "state": state, "updatedAt": "2026-01-01T00:00:00.000Z", **extra}

    def _post(self, server, port, body, seen=None):
        """The status and the answer of a save."""
        query = "" if seen is None else "?seen=" + urllib.parse.quote(seen)
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}{serve.SAVE_PATH}{query}",
            data=_json.dumps(body).encode(),
            headers={"Content-Type": "application/json", serve.TOKEN_HEADER: server.save_token},
            method="POST",
        )
        try:
            with urllib.request.urlopen(request, timeout=5) as response:
                return response.status, _json.loads(response.read())
        except urllib.error.HTTPError as error:
            with error:
                return error.code, _json.loads(error.read())

    def _last(self, port):
        """What the page receives as the last save."""
        with urllib.request.urlopen(f"http://127.0.0.1:{port}/review.html", timeout=5) as response:
            page = response.read().decode("utf-8")
        return _json.loads(page.partition("window.GETBROLLS_SAVE=")[2].partition(";</script>")[0])["last"]

    @contextmanager
    def _serving(self, page=None):
        with tempfile.TemporaryDirectory() as tmp:
            root = _project_with_page(Path(tmp) / "p", page or self._page())
            with _served(root) as (server, port):
                yield root / "brolls", server, port

    def test_a_save_that_does_not_know_the_last_one_gets_it_back_and_writes_nothing(self):
        with self._serving() as (brolls, server, port):
            first = self._post(server, port, self._body(self._row("a")), seen="")[1]["name"]
            for body in (self._body(self._row("b")), self._body(self._row("a", "rejected")), {"items": "none"}):
                code, answer = self._post(server, port, body, seen="")
                self.assertEqual((409, first), (code, answer["newer"]["name"]))
                self.assertEqual("approved", answer["newer"]["items"]["local:a"]["state"])
            self.assertEqual(1, len(list((brolls / "reviews").iterdir())))
            # The person saw the other decision and kept this one.
            self.assertEqual(200, self._post(server, port, self._body(self._row("a", "rejected")), seen=first)[0])

    def test_a_save_with_the_same_decisions_and_more_goes_in(self):
        with self._serving() as (_, server, port):
            self._post(server, port, self._body(self._row("a")), seen="")
            both = self._body(self._row("a", updatedAt="2026-01-05T00:00:00.000Z"), self._row("b"))
            self.assertEqual(200, self._post(server, port, both, seen="")[0])

    def test_a_page_of_2_6_5_saves_as_before(self):
        with self._serving() as (_, server, port):
            self._post(server, port, self._body(self._row("a")))
            self.assertEqual(200, self._post(server, port, self._body(self._row("b")))[0])

    def test_the_page_receives_only_what_somebody_decided_about_its_own_shots(self):
        gone = {**self._row("a"), "signature": "of another range"}
        with self._serving() as (brolls, server, port):
            self.assertEqual({"name": "", "items": {}}, self._last(port))
            untouched = {"id": "local:c", "comment": ""}
            body = self._body(gone, self._row("b", "alternative", suggestion="https://example.com/"), untouched)
            body["items"].append({**self._row("z"), "signature": "s", "reviewEpoch": "e"})
            name = self._post(server, port, body)[1]["name"]
            last = self._last(port)
            self.assertEqual((name, ["local:b"]), (last["name"], list(last["items"])))
            self.assertEqual("https://example.com/", last["items"]["local:b"]["suggestion"])
            # A save of 2.6.5 may have a decision without its time.
            self._post(server, port, self._body(self._row("a", updatedAt=None)))
            self.assertEqual("2026-01-02T00:00:00.000Z", self._last(port)["items"]["local:a"]["updatedAt"])
            (brolls / "review.html").write_text(self._page(project="another"), encoding="utf-8")
            self.assertEqual({}, self._last(port)["items"])

    def test_a_comment_never_ends_the_script_that_carries_it(self):
        text = "</script><script>alert(1)</script><!-- & \u2028"
        with self._serving() as (_, server, port):
            self._post(server, port, self._body(self._row("a", comment=text)))
            self.assertEqual(text, self._last(port)["items"]["local:a"]["comment"])
            with urllib.request.urlopen(f"http://127.0.0.1:{port}/review.html", timeout=5) as response:
                self.assertNotIn(b"alert(1)</script>", response.read())

    def test_a_file_that_cannot_be_read_never_stops_the_page_or_the_save(self):
        broken = (b"", b"{", b"\xff\xfe", b"[]", b"null", b'{"project": "p", "items": {"a": 1}}')
        broken += (b'{"project": "p", "items": [1, null, {"id": 3}, {"id": "local:a"}]}', b"[" * 100000)
        for content in broken:
            with self.subTest(content[:40]), self._serving() as (brolls, server, port):
                (brolls / "reviews").mkdir()
                (brolls / "reviews" / "20260101-000000.json").write_bytes(content)
                self.assertEqual({}, self._last(port)["items"])
                self.assertEqual(200, self._post(server, port, self._body(self._row("a")), seen="")[0])

    def test_two_saves_at_the_same_moment_never_drop_one_of_them(self):
        with self._serving() as (brolls, server, port):
            answers = []
            threads = [
                threading.Thread(
                    target=lambda name: answers.append(self._post(server, port, self._body(self._row(name)), seen="")),
                    args=(name,),
                )
                for name in "abc"
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(timeout=10)
            self.assertEqual([200, 409, 409], sorted(code for code, _ in answers))
            self.assertEqual(1, len(list((brolls / "reviews").iterdir())))


class ServeMissingStoryboardEnvelopeTests(unittest.TestCase):
    def test_missing_review_html_is_a_normal_error_without_creating_brolls(self):

        with tempfile.TemporaryDirectory() as tmp:
            proc = subprocess.run(
                [
                    *CLI_ARGV,
                    "serve",
                    "--project",
                    tmp,
                ],
                capture_output=True,
                text=True,
                encoding="utf-8",
                check=False,
            )
            self.assertEqual(proc.returncode, 1, proc.stdout + proc.stderr)
            payload = json.loads(proc.stdout.strip().splitlines()[-1])
            self.assertEqual(payload["error_code"], "INVALID_DATA")
            self.assertNotIn("traceback", payload)
            self.assertFalse((Path(tmp) / "brolls").exists())


class SaveEndpointTests(unittest.TestCase):
    """The page saves the decisions straight into the project, without going through the Downloads folder."""

    def _project(self, root):
        brolls = root / "brolls"
        brolls.mkdir(parents=True)
        (brolls / "review.html").write_text("<html><body>storyboard</body></html>", encoding="utf-8")
        return root

    @contextmanager
    def _serving(self, root):
        server, port = serve.start(root, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server, port
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    def _post(self, port, body, token, path="/__save"):

        request = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}",
            data=body if isinstance(body, bytes) else _json.dumps(body).encode(),
            headers={"Content-Type": "application/json", serve.TOKEN_HEADER: token},
            method="POST",
        )
        return urllib.request.urlopen(request, timeout=5)

    def test_review_html_carries_the_session_token(self):

        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))
            with self._serving(root) as (server, port):
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/review.html", timeout=5) as response:
                    page = response.read().decode("utf-8")
                self.assertIn("GETBROLLS_SAVE", page)
                self.assertIn(server.save_token, page)
                self.assertIn("storyboard", page)

    def test_post_with_the_token_writes_under_reviews(self):

        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))
            with self._serving(root) as (server, port):
                payload = {"type": "getbrolls-review", "templateVersion": 2, "project": "p"}
                payload["items"] = [{"id": "local:a", "signature": "s", "reviewEpoch": "e", "state": "approved"}]
                with self._post(port, payload, server.save_token) as response:
                    self.assertEqual(200, response.status)
                    answer = _json.loads(response.read().decode("utf-8"))
            saved = Path(answer["path"])
            self.assertTrue(saved.is_file())
            self.assertEqual((root / "brolls" / "reviews").resolve(), saved.parent)
            self.assertRegex(saved.name, r"^\d{8}-\d{6}(-\d+)?\.json$")
            self.assertEqual(payload, _json.loads(saved.read_text(encoding="utf-8")))

    def test_post_without_the_token_is_refused_and_writes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))
            with self._serving(root) as (server, port):
                assert server.save_token is not None
                for token in ("", "another-token", server.save_token + "x"):
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        self._post(port, {"items": []}, token)
                    self.assertEqual(403, ctx.exception.code)
            self.assertFalse((root / "brolls" / "reviews").exists())

    def _raw_post(self, port, token, body, path=serve.SAVE_PATH):
        """Raw POST: return `(whole response, socket error or None)`, reading until the server closes."""
        head = (
            f"POST {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nContent-Type: application/json\r\n"
            f"{serve.TOKEN_HEADER}: {token}\r\nContent-Length: {len(body)}\r\n\r\n"
        ).encode("ascii")
        received, failure = b"", None
        with socket.create_connection(("127.0.0.1", port), timeout=5) as conn:
            conn.sendall(head + body)
            # The client waits for the answer before closing: a server that closed with the body unread has sent RST.
            time.sleep(0.2)
            try:
                while chunk := conn.recv(65536):
                    received += chunk
            except OSError as exc:
                failure = exc
        return received, failure

    def test_a_refused_post_reads_the_body_so_the_client_gets_the_status_not_a_reset(self):
        """Closing with the body unread makes the system send RST: on Windows the client gets `ConnectionAbortedError`
        (WinError 10053) instead of the 403/404 that explains the refusal. Every POST refusal reads the body first."""
        body = b'{"items": [' + b'{"id": "local:a"}, ' * 4000 + b'{"id": "local:b"}]}'
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))
            with self._serving(root) as (server, port):
                for token, path, status in (
                    ("another-token", serve.SAVE_PATH, b" 403 "),
                    (server.save_token, "/other", b" 404 "),
                ):
                    with self.subTest(path=path, token=token):
                        received, failure = self._raw_post(port, token, body, path)
                        self.assertIsNone(failure, received[:200])
                        self.assertIn(status, received.split(b"\r\n", 1)[0])
            self.assertFalse((root / "brolls" / "reviews").exists())

    def test_an_uninitialised_token_refuses_instead_of_matching_the_empty_string(self):
        """`save_token=""` made `compare_digest("", "")` true: fail-open, not fail-closed."""
        self.assertIsNone(serve._ExclusiveServer.save_token)
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))
            with self._serving(root) as (server, port):
                server.save_token = None
                for token in ("", "anything"):
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        self._post(port, {"items": []}, token)
                    self.assertEqual(403, ctx.exception.code)
            self.assertFalse((root / "brolls" / "reviews").exists())

    def test_post_to_another_path_is_404(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))
            with self._serving(root) as (server, port):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    self._post(port, {"items": []}, server.save_token, path="/../x.json")
                self.assertEqual(404, ctx.exception.code)

    def test_oversized_body_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))
            with self._serving(root) as (server, port):
                body = b"x" * (serve.MAX_SAVE_BYTES + 1)
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    self._post(port, body, server.save_token)
                self.assertEqual(413, ctx.exception.code)
            self.assertFalse((root / "brolls" / "reviews").exists())

    def test_invalid_json_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))
            with self._serving(root) as (server, port):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    self._post(port, b"{nope", server.save_token)
                self.assertEqual(400, ctx.exception.code)
            self.assertFalse((root / "brolls" / "reviews").exists())


def _serve_log(root):
    """The log of the background server, so that the failure says what the child complained about."""
    log = Path(root) / "brolls" / serve.LOG_FILE
    if not log.is_file():
        return f"(no {log})"
    return f"{log}:\n{log.read_text(encoding='utf-8', errors='replace')}"


def _start_background(test, root):
    """`start_background` with the log of the child attached when it does not start."""
    try:
        return serve.start_background(root, port=0)
    except ValueError as exc:  # pragma: no cover - only when the CI fails
        raise test.failureException(f"{exc}\n\n{_serve_log(root)}") from exc


class BackgroundServeTests(unittest.TestCase):
    """`serve --background` runs the same on Windows: a detached subprocess + the PID in a file."""

    def _project(self, root):
        brolls = root / "brolls"
        brolls.mkdir(parents=True)
        (brolls / "review.html").write_text("<html>storyboard</html>", encoding="utf-8")
        return root

    def test_background_writes_pid_file_and_stop_terminates(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))
            started = _start_background(self, root)
            try:
                self.assertTrue(started["background"])
                pid_file = root / "brolls" / ".serve.pid"
                self.assertTrue(pid_file.is_file())
                self.assertTrue(serve.state(root)["running"])
                with urllib.request.urlopen(started["urls"][1], timeout=10) as response:
                    self.assertIn(b"storyboard", response.read())
            finally:
                stopped = serve.stop(root)
            self.assertTrue(stopped["stopped"])
            self.assertFalse((root / "brolls" / ".serve.pid").exists())
            self.assertFalse(serve.state(root)["running"])

    def test_a_start_that_cannot_write_the_pid_file_leaves_no_server_running(self):
        for error in (PermissionError(13, "Permission denied"), KeyboardInterrupt()):
            with self.subTest(type(error).__name__), tempfile.TemporaryDirectory() as tmp:
                root = self._project(Path(tmp))

                def refuse(path, text, write=serve._write_private_text, error=error):
                    if path.name == serve.PID_FILE:
                        raise error
                    write(path, text)

                with (
                    patch.object(serve, "_write_private_text", refuse),
                    patch.object(serve, "_wait_for_urls", wraps=serve._wait_for_urls) as waited,
                    self.assertRaises(type(error)),
                ):
                    serve.start_background(root, port=0)
                child = waited.call_args.args[0]
                left = child.poll() is None
                if left:
                    child.kill()
                # Already gone: whoever reads the error has nothing left to stop.
                self.assertFalse(left)

    def test_two_starts_at_the_same_time_share_one_server(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))
            command = [*CLI_ARGV, "serve", "--background", "--port", str(_free_port()), "--project", str(root)]
            with ThreadPoolExecutor(3) as pool:
                starts = pool.map(lambda _: subprocess.run(command, capture_output=True, timeout=90, check=True), "abc")
                answers = [_json.loads(start.stdout) for start in starts]
            stopped = serve.stop(root)["pid"]
            extra = {answer["pid"] for answer in answers} - {stopped}
            for pid in extra:
                os.kill(pid, signal.SIGTERM)
            self.assertEqual(set(), extra)
            self.assertEqual([False, True, True], sorted(answer["already_running"] for answer in answers))

    def test_stop_without_a_server_cleans_a_stale_pid_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))

            pid_file = root / "brolls" / ".serve.pid"
            pid_file.write_text(_json.dumps({"pid": 999999999, "port": 8767, "urls": []}), encoding="utf-8")
            self.assertFalse(serve.state(root)["running"])
            result = serve.stop(root)
            self.assertFalse(result["stopped"])
            self.assertFalse(pid_file.exists())

    def test_state_is_read_only_on_a_project_without_a_pid_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))
            self.assertEqual(False, serve.state(root)["running"])
            self.assertEqual({"review.html"}, {p.name for p in (root / "brolls").iterdir()})


class ServerIdentityTests(unittest.TestCase):
    """A PID alone proves nothing: the server must identify itself."""

    def _project(self, root):
        brolls = root / "brolls"
        brolls.mkdir(parents=True)
        (brolls / "review.html").write_text("<html>storyboard</html>", encoding="utf-8")
        return root

    def test_a_recycled_pid_is_never_killed_and_the_file_is_cleaned(self):

        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))
            # Some live process that is not our server: the PID exists,
            # but nobody answers the ping with our session.
            with _subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"]) as innocent:
                try:
                    (root / "brolls" / ".serve.pid").write_text(
                        _json.dumps(
                            {
                                "pid": innocent.pid,
                                "port": 1,
                                "session": "session-that-never-existed",
                                "urls": [],
                            }
                        ),
                        encoding="utf-8",
                    )
                    self.assertFalse(serve.state(root)["running"])
                    result = serve.stop(root)
                    self.assertFalse(result["stopped"])
                    self.assertEqual("stale_pid", result["reason"])
                    self.assertFalse((root / "brolls" / ".serve.pid").exists())
                    self.assertIsNone(innocent.poll(), "the innocent process was killed")
                finally:
                    innocent.kill()
                    innocent.wait(timeout=5)

    def test_a_wrong_session_in_the_pid_file_is_not_running(self):

        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))
            _start_background(self, root)
            try:
                self.assertTrue(serve.state(root)["running"])
                pid_file = root / "brolls" / ".serve.pid"
                record = _json.loads(pid_file.read_text(encoding="utf-8"))
                self.assertTrue(record["session"])
                pid_file.write_text(_json.dumps({**record, "session": "another"}), encoding="utf-8")
                self.assertFalse(serve.state(root)["running"])
                pid_file.write_text(_json.dumps(record), encoding="utf-8")
            finally:
                serve.stop(root)

    def test_ping_answers_the_session_of_this_server(self):

        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))
            server, port = serve.start(root, port=0)
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{port}/__ping", timeout=5) as response:
                    self.assertEqual(
                        server.session_id,
                        _json.loads(response.read().decode("utf-8"))["session"],
                    )
            finally:
                server.shutdown()
                thread.join(timeout=5)
                server.server_close()


class RebindingTests(unittest.TestCase):
    """A name that resolves to 127.0.0.1 is still another origin."""

    def _project(self, root):
        brolls = root / "brolls"
        brolls.mkdir(parents=True)
        (brolls / "review.html").write_text("<html>storyboard</html>", encoding="utf-8")
        return root

    @contextmanager
    def _serving(self, root):
        server, port = serve.start(root, port=0)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            yield server, port
        finally:
            server.shutdown()
            thread.join(timeout=5)
            server.server_close()

    def _request(self, port, headers, method="GET", body=None):
        request = urllib.request.Request(
            f"http://127.0.0.1:{port}" + (serve.SAVE_PATH if method == "POST" else "/review.html"),
            data=body,
            headers=headers,
            method=method,
        )
        return urllib.request.urlopen(request, timeout=5)

    def test_get_with_a_foreign_host_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))
            with self._serving(root) as (_server, port):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    self._request(port, {"Host": "storyboard.evil.test"})
                self.assertEqual(403, ctx.exception.code)

    def test_post_with_a_foreign_host_or_origin_is_refused(self):

        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))
            with self._serving(root) as (server, port):
                body = _json.dumps({"items": []}).encode()
                for headers in (
                    {"Host": f"evil.test:{port}"},
                    {"Host": f"127.0.0.1:{port}", "Origin": "https://evil.test"},
                ):
                    with self.assertRaises(urllib.error.HTTPError) as ctx:
                        self._request(
                            port,
                            {
                                **headers,
                                "Content-Type": "application/json",
                                serve.TOKEN_HEADER: server.save_token,
                            },
                            method="POST",
                            body=body,
                        )
                    self.assertEqual(403, ctx.exception.code)
            self.assertFalse((root / "brolls" / "reviews").exists())

    def test_a_non_ascii_token_is_a_refusal_not_a_crash(self):

        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))
            with self._serving(root) as (_server, port):
                with self.assertRaises(urllib.error.HTTPError) as ctx:
                    self._request(
                        port,
                        {
                            "Host": f"127.0.0.1:{port}",
                            "Content-Type": "application/json",
                            serve.TOKEN_HEADER: "tökén-not-ascii",
                        },
                        method="POST",
                        body=_json.dumps({"items": []}).encode(),
                    )
                self.assertEqual(403, ctx.exception.code)


class SaveWriteHardeningTests(unittest.TestCase):
    def test_a_symlink_planted_at_the_target_name_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brolls = root / "brolls"
            (brolls / saved_decisions.REVIEWS_DIR).mkdir(parents=True)
            target = root / "outside-the-project.json"
            name = time.strftime("%Y%m%d-%H%M%S") + ".json"
            (brolls / saved_decisions.REVIEWS_DIR / name).symlink_to(target)
            with self.assertRaises(ValueError):
                serve.save_review(brolls, {"items": []})
            self.assertFalse(target.exists())

    def test_a_symlinked_reviews_folder_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brolls = root / "brolls"
            brolls.mkdir(parents=True)
            elsewhere = root / "elsewhere"
            elsewhere.mkdir()
            (brolls / saved_decisions.REVIEWS_DIR).symlink_to(elsewhere)
            with self.assertRaises(ValueError):
                serve.save_review(brolls, {"items": []})
            self.assertEqual([], list(elsewhere.iterdir()))


class LogRotationTests(unittest.TestCase):
    """The log of the previous run cannot disappear or grow without a limit."""

    def test_the_previous_log_is_kept_in_serve_log_1_on_start(self):
        with tempfile.TemporaryDirectory() as tmp:
            brolls = Path(tmp) / "brolls"
            brolls.mkdir(parents=True)
            log = brolls / serve.LOG_FILE
            log.write_text("why the server went down yesterday\n", encoding="utf-8")
            serve._rotate_log(log)
            rotated = brolls / serve.LOG_ROTATE_FILE
            self.assertEqual("why the server went down yesterday\n", rotated.read_text(encoding="utf-8"))

    def test_only_the_last_megabyte_survives_the_rotation(self):
        with tempfile.TemporaryDirectory() as tmp:
            brolls = Path(tmp) / "brolls"
            brolls.mkdir(parents=True)
            log = brolls / serve.LOG_FILE
            log.write_bytes(b"a" * (serve.LOG_KEEP_BYTES + 5000) + b"END")
            serve._rotate_log(log)
            kept = (brolls / serve.LOG_ROTATE_FILE).read_bytes()
            self.assertEqual(serve.LOG_KEEP_BYTES, len(kept))
            # The end of the log is what matters: that is where the error is.
            self.assertTrue(kept.endswith(b"END"))

    def test_a_missing_or_empty_log_rotates_to_nothing(self):
        with tempfile.TemporaryDirectory() as tmp:
            brolls = Path(tmp) / "brolls"
            brolls.mkdir(parents=True)
            log = brolls / serve.LOG_FILE
            serve._rotate_log(log)
            self.assertFalse((brolls / serve.LOG_ROTATE_FILE).exists())
            log.write_text("", encoding="utf-8")
            serve._rotate_log(log)
            self.assertFalse((brolls / serve.LOG_ROTATE_FILE).exists())


class SlowButAliveServerTests(unittest.TestCase):
    """A server that is alive but slow cannot be treated as a stale PID and be left orphaned.

    The limit of 0.25 s exists for `status`, which only reads. Whoever will act on the
    process, `stop()` and `start_background()`, pays 1.0 s: classifying as dead a server
    that was only busy would delete the PID file without ever sending the SIGTERM.
    """

    def _project(self, root):
        brolls = root / "brolls"
        brolls.mkdir(parents=True)
        (brolls / "review.html").write_text("<html>storyboard</html>", encoding="utf-8")
        return root

    def slow_ping(self, answers_after=0.5):
        """Ping of a server that only answers after `answers_after` seconds."""
        real = serve._ping

        def ping(port, session, timeout=1.0):
            time.sleep(min(timeout, answers_after))
            # With the limit below the response time, the socket times out first: False.
            return real(port, session, timeout=timeout) if timeout > answers_after else False

        return ping

    def test_stop_still_terminates_a_server_that_answers_after_half_a_second(self):

        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))
            started = _start_background(self, root)
            pid = json.loads((root / "brolls" / ".serve.pid").read_text(encoding="utf-8"))["pid"]
            try:
                with patch.object(serve, "_ping", self.slow_ping()):
                    # `status` gives up at 0.25 s, and it changes nothing because of that.
                    self.assertFalse(serve.state(root)["running"])
                    self.assertTrue((root / "brolls" / ".serve.pid").is_file())
                    stopped = serve.stop(root)
            finally:
                if serve._alive(pid):  # pragma: no cover - only when the test fails
                    serve.stop(root)
            self.assertTrue(stopped["stopped"], stopped)
            self.assertIsNone(stopped["reason"])
            self.assertEqual(pid, stopped["pid"])
            self.assertFalse(serve._alive(pid), "the slow server was left orphaned")
            self.assertFalse((root / "brolls" / ".serve.pid").exists())
            self.assertTrue(started["background"])

    def test_start_background_sees_the_slow_server_instead_of_raising_a_second_one(self):

        with tempfile.TemporaryDirectory() as tmp:
            root = self._project(Path(tmp))
            first = _start_background(self, root)
            try:
                with patch.object(serve, "_ping", self.slow_ping()):
                    again = serve.start_background(root, port=0)
                self.assertTrue(again["already_running"])
                self.assertEqual(first["port"], again["port"])
            finally:
                serve.stop(root)

    def test_the_two_budgets_are_the_documented_ones(self):
        self.assertEqual(0.25, serve.PING_TIMEOUT_S)
        self.assertEqual(1.0, serve.PING_TIMEOUT_ACT_S)


class DeadPidCostsNothingTests(unittest.TestCase):
    """`status` is a cheap read: with a dead PID no socket is opened."""

    def dead_pid(self):

        with _subprocess.Popen([sys.executable, "-c", "pass"]) as done:
            done.wait(timeout=10)
            return done.pid

    def test_state_with_a_dead_pid_answers_under_a_quarter_second(self):

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brolls = root / "brolls"
            brolls.mkdir(parents=True)
            (brolls / ".serve.pid").write_text(
                _json.dumps(
                    {
                        # A port that nobody listens on and that, behind a silent firewall, would hold
                        # the ping until the timeout.
                        "pid": self.dead_pid(),
                        "port": 9,
                        "session": "session-of-a-dead-process",
                        "urls": [],
                    }
                ),
                encoding="utf-8",
            )
            elapsed, answer = best_of(lambda: serve.state(root), 0.25)
            self.assertFalse(answer["running"])
            self.assertIsNone(answer["pid"])
            self.assertLessEqual(elapsed, 0.25, f"`state()` took {elapsed:.3f} s with a dead PID")

    def test_the_ping_never_waits_longer_than_a_quarter_second_per_try(self):
        self.assertEqual(0.25, serve.PING_TIMEOUT_S)
        self.assertEqual(1, serve.PING_RETRIES)

    def test_a_dead_pid_does_not_open_a_socket_at_all(self):

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            brolls = root / "brolls"
            brolls.mkdir(parents=True)
            (brolls / ".serve.pid").write_text(
                _json.dumps({"pid": self.dead_pid(), "port": 9, "session": "x", "urls": []}),
                encoding="utf-8",
            )
            with patch.object(serve, "_ping", side_effect=AssertionError("the ping should not happen")):
                self.assertFalse(serve.state(root)["running"])


if __name__ == "__main__":
    unittest.main()
