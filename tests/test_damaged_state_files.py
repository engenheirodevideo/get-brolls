"""A damaged file of the project is named, with the next step, and never comes out as raw text of Python."""

import json
import math
import tempfile
import unittest
from pathlib import Path

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _media import skip_unless_ffmpeg, synth_image

from getbrolls import memory
from getbrolls.ledger import Ledger
from getbrolls.models import candidate

# What Python and its `json` say; none of it helps the person who edited the file.
RAW = ("codec", "Expecting value", "line 1 column 1", "cannot convert", "isoformat", "must be in 1..", "KeyError")
DAMAGED = {
    "empty": b"",
    "not UTF-8": b"\x80\x81",
    "UTF-16": '{"items": []}'.encode("utf-16"),
    "cut in the middle": b'{"items": [',
    "too deep": b"[" * 100_000,
    "an empty object": b"{}",
    "a list": b"[1]",
    "items that is not a list": b'{"items": 3}',
}


class DamagedStateFiles(unittest.TestCase):
    def setUp(self):
        # pylint: disable-next=consider-using-with
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory())).resolve()
        run_cli("init", project=self.root)
        ledger = Ledger(self.root)
        self.item = ledger.add(candidate("local", "clip", "Clip"))
        ledger.save("fixture", self.item)
        self.manifest = self.root / "brolls" / "manifest.json"
        self.references = self.root / "brolls" / "references.json"

    def assert_clear(self, text, name):
        self.assertIn(name, text)
        self.assertIn("Keep the file", text)
        for raw in RAW:
            self.assertNotIn(raw, text)

    def refused(self, *args, name="manifest.json"):
        error = run_cli(*args, project=self.root, expect=1)
        self.assertEqual("INVALID_DATA", error["error_code"], error)
        self.assert_clear(error["error"], name)
        return error

    def test_a_damaged_manifest_is_named_in_every_command(self):
        for label, raw in DAMAGED.items():
            self.manifest.write_bytes(raw)
            with self.subTest(damage=label):
                with self.assertRaises(ValueError) as caught:
                    Ledger(self.root)
                self.assert_clear(str(caught.exception), "manifest.json")
            self.assertEqual(raw, self.manifest.read_bytes())
        self.manifest.write_bytes(DAMAGED["not UTF-8"])
        for args in (("status",), ("review",), ("references",)):
            with self.subTest(command=args[0]):
                self.refused(*args)

    def test_a_number_that_is_not_finite_is_refused_when_the_manifest_is_read(self):
        text = self.manifest.read_text(encoding="utf-8")
        for value in ("NaN", "Infinity", "1e999"):
            changed = text.replace('"start_s": null', f'"start_s": {value}')
            self.assertNotEqual(text, changed)
            self.manifest.write_text(changed, encoding="utf-8")
            with self.subTest(value=value):
                self.assertIn("NaN or Infinity", self.refused("review")["error"])

    def test_nothing_is_written_that_the_next_command_could_not_read(self):
        before = self.manifest.read_bytes()
        ledger = Ledger(self.root)
        ledger.get(self.item["id"])["media"]["duration_s"] = math.nan
        with self.assertRaisesRegex(ValueError, "Nothing was written"):
            ledger.save("fixture", ledger.get(self.item["id"]))
        self.assertEqual(before, self.manifest.read_bytes())
        self.assertFalse(ledger.pending.exists())
        run_cli("status", project=self.root)

    def test_damaged_references_stop_only_the_commands_that_use_them(self):
        remember = ("remember", "--candidate", self.item["id"], "--decision", "rejected", "--reason", "x", "--by", "me")
        for label, raw in DAMAGED.items():
            self.references.write_bytes(raw)
            with self.subTest(damage=label), self.assertRaises(ValueError) as caught:
                memory.load_references(self.references.parent)
            self.assert_clear(str(caught.exception), "references.json")
        for label in ("empty", "not UTF-8", "an empty object"):
            raw = DAMAGED[label]
            self.references.write_bytes(raw)
            with self.subTest(damage=label):
                report = run_cli("status", project=self.root)
                self.assertEqual(0, report["references"])
                self.assert_clear(report["references_error"], "references.json")
                for args in (("references",), remember):
                    error = self.refused(*args, name="references.json")
                    self.assertEqual(report["references_error"], error["error"])
            self.assertEqual(raw, self.references.read_bytes())

    def test_a_damaged_history_does_not_stop_status(self):
        events = self.root / "brolls" / "events.jsonl"
        good = events.read_bytes()
        for label, raw in (("last line", good + b"\x80\n"), ("only line", b"\xff\xfe")):
            events.write_bytes(raw)
            with self.subTest(damage=label):
                journal = run_cli("status", project=self.root)["journal"]
                self.assertIn("Keep the history", journal["error"])
        # The write that needs the history says so, and the history stays.
        error = run_cli("resolve", "--url", "https://youtu.be/abcdefghijk", project=self.root, expect=1)
        self.assertIn("events.jsonl is not valid", error["error"])
        self.assertEqual(b"\xff\xfe", events.read_bytes())

    def test_a_damaged_journal_is_named(self):
        pending = self.root / "brolls" / ".pending-transaction.json"
        for label, raw in DAMAGED.items():
            pending.write_bytes(raw)
            with self.subTest(damage=label), self.assertRaisesRegex(ValueError, "Keep .pending-transaction.json"):
                Ledger(self.root)
            self.assertEqual(raw, pending.read_bytes())


@skip_unless_ffmpeg
class CapturedAt(unittest.TestCase):
    def test_a_wrong_date_says_what_is_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            source = Path(tmp) / "screen.png"
            synth_image(source)
            for value in ("yesterday", "2026-13-45", "14/09/2026", " "):
                with self.subTest(value=value):
                    error = run_cli("resolve", "--file", source, "--captured-at", value, project=tmp, expect=1)
                    self.assertIn("--captured-at needs a date such as 2026-09-14", error["error"])
                    for raw in RAW:
                        self.assertNotIn(raw, json.dumps(error))
            made = run_cli("resolve", "--file", source, "--captured-at", "2026-09-14T10:30", project=tmp)
            self.assertEqual("2026-09-14T10:30", made["captured_at"])


if __name__ == "__main__":
    unittest.main()
