"""What the Storyboard server accepts to save, `import-review` can always import."""

import json
import tempfile
import unittest
from contextlib import contextmanager
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
from test_serve_edges import DECISIONS, _post_save, _project, _serving

from getbrolls import review, serve
from getbrolls.ledger import Ledger
from getbrolls.models import candidate
from getbrolls.rendering import _render_item_record


class SavedMeansImportableTests(unittest.TestCase):
    """The page says that the decisions are saved, and the person closes it: `import-review` has to take that file."""

    @contextmanager
    def _board(self, count):
        """A project with `count` shots, its server, and the decisions that its page would send."""
        with tempfile.TemporaryDirectory() as tmp:
            root = _project(tmp)
            ledger = Ledger(root)
            ledger.data["items"] = [candidate("local", f"{at:016d}", f"Take {at}") for at in range(count)]
            data = {**DECISIONS, "project": review.project_id(ledger)}
            data["items"] = [{**_render_item_record(c, None, None, None)} for c in ledger.data["items"]]
            for row in data["items"]:
                row.update(state="rejected", comment="Too dark", updatedAt="2026-01-01T00:00:00.000Z")
            with _serving(root) as (server, port):
                yield ledger, data, lambda body: _post_save(port, server.save_token, body)

    @staticmethod
    def _sent(data):
        """The bytes that the browser sends."""
        return json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()

    def _saves(self, ledger):
        return list((ledger.root / "reviews").glob("*"))

    def test_the_largest_save_that_the_server_takes_is_imported_whole(self):
        with self._board(300) as (ledger, data, post):
            # An accent takes two bytes: the limit counts bytes, in the request and in the file.
            left = serve.MAX_SAVE_BYTES - len(self._sent(data))
            for row in data["items"]:
                row["comment"] += "é" * min(9000, left // 2)
                left -= 2 * min(9000, left // 2)
            data["items"][-1]["comment"] += "." * left
            body = self._sent(data)
            self.assertEqual(serve.MAX_SAVE_BYTES, len(body))
            code, answer = post(body)
            self.assertEqual(200, code, answer)
            saved = Path(json.loads(answer)["path"])
            self.assertLessEqual(saved.stat().st_size, serve.MAX_SAVE_BYTES)
            self.assertEqual(300, review.import_review(ledger, None, "reviewer")["imported"])

    def test_an_indented_file_of_the_same_decisions_is_imported_too(self):
        """Versions up to 2.6.5 saved it like that, and so does the download of the page."""
        with self._board(300) as (ledger, data, _post):
            more = (serve.MAX_SAVE_BYTES - len(self._sent(data))) // len(data["items"])
            for row in data["items"]:
                row["comment"] += "x" * more
            path = Path(ledger.root) / "download.json"
            path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            self.assertLessEqual(len(self._sent(data)), serve.MAX_SAVE_BYTES)
            self.assertGreater(path.stat().st_size, serve.MAX_SAVE_BYTES)
            self.assertEqual(300, review.import_review(ledger, path, "reviewer")["imported"])

    def test_a_save_that_grows_past_the_limit_is_refused(self):
        with self._board(1) as (ledger, data, post):
            data["padding"] = [1e15] * 180000  # 4 bytes each in the request, and 18 in the file
            code, answer = post(self._sent(data).replace(b"1000000000000000.0", b"1e15"))
            self.assertEqual(409, code)
            self.assertIn("over the limit of 2 MB", json.loads(answer)["error"])
            self.assertEqual([], self._saves(ledger))

    def test_what_the_import_refuses_whole_is_refused_with_the_person_on_the_page(self):
        cases = (
            (b'"Too dark"', b"NaN", 400, "must be JSON"),
            (b'"Too dark"', b"1e999", 400, "must be JSON"),
            (b'"Too dark"', b"[" * 80 + b"]" * 80, 400, "must be JSON"),
            (b'"Too dark"', b"[" * 100000, 400, "must be JSON"),
            (b"Too dark", b"\\ud83d", 400, "broken character"),
            (b"getbrolls-review", b"another-type", 409, "belongs to another collection"),
            (b'"templateVersion":2', b'"templateVersion":3', 409, "written by a newer version"),
            (b'"templateVersion":2', b'"templateVersion":2.0', 409, "belongs to another collection"),
            (b'"signature"', b'"unsigned"', 409, "has no signature"),
            (b'"items":[', b'"items":[7,', 409, "has no identification"),
            (b'"items":[', b'"items":[],"rows":[', 409, "is empty"),
        )
        for old, new, status, reason in cases:
            with self.subTest(new=new[:40]), self._board(2) as (ledger, data, post):
                body = self._sent(data)
                self.assertIn(old, body)
                code, answer = post(body.replace(old, new))
                self.assertEqual(status, code, answer)
                self.assertIn(reason, json.loads(answer)["error"])
                self.assertEqual([], self._saves(ledger))
                # And the same decisions, as the page sends them, go in.
                self.assertEqual(200, post(body)[0])
                self.assertEqual(2, review.import_review(ledger, None, "reviewer")["imported"])

    def test_the_decisions_of_another_page_are_refused_by_its_project(self):
        with self._board(1) as (ledger, data, post):
            page = review.enhance("<html><body></body></html>", ledger, data["items"])
            (ledger.root / "review.html").write_text(page, encoding="utf-8")
            code, answer = post(self._sent({**data, "project": "another"}))
            self.assertEqual((409, []), (code, self._saves(ledger)))
            self.assertIn("belongs to another collection", json.loads(answer)["error"])
            self.assertEqual(200, post(self._sent(data))[0])


if __name__ == "__main__":
    unittest.main()
