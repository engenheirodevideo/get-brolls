import json
import os
import re
import shlex
import shutil
import subprocess
import tempfile
import unittest
from html.parser import HTMLParser
from pathlib import Path

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _media import synth_image, synth_video
from _paths import CLI_ARGV


def _review_payload(page):
    match = re.search(r"window.GETBROLLS_REVIEW=(.*?);</script>", page)
    assert match, "review.html without the embedded payload"
    return match.group(1)


class CliTest(unittest.TestCase):
    def call(self, *args, ok=True):
        p = subprocess.run(
            [*CLI_ARGV, *map(str, args)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            check=False,
        )
        self.assertEqual(p.returncode, 0 if ok else 1, p.stderr)
        return json.loads(p.stdout if ok else p.stderr)

    def test_cli_forces_utf8_when_parent_requests_cp1252(self):
        environment = {**os.environ, "PYTHONIOENCODING": "cp1252"}
        result = subprocess.run(
            [*CLI_ARGV, "doctor"],
            capture_output=True,
            env=environment,
            check=False,
        )
        output = result.stdout.decode("utf-8")
        # 0 is ready, 4 comes with `summary.missing`: in both cases the JSON goes to stdout.
        self.assertEqual(0 if json.loads(output)["ready"] else 4, result.returncode, result.stderr)
        self.assertIn("→", output)
        self.assertNotIn("�", output)
        self.assertEqual("broll", json.loads(output)["preview"]["scope"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_complete_local_lifecycle(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "original.mp4"
            synth_video(src, size="640x360", duration=3, rate=10)
            c = self.call("resolve", "--file", src, "--project", root)
            candidate_id = c["id"]
            base = ["--candidate", candidate_id, "--project", root]
            # Each command of the flow also says, in one line, what it has just done.
            self.assertIn("Recorded the candidate", c["summary"]["line"])
            self.call("fetch", *base, ok=False)
            self.assertIn(
                "Generated the preview", self.call("preview", *base, "--start", 0.5, "--end", 1.5)["summary"]["line"]
            )
            self.assertIn(
                "Recorded the human approval",
                self.call(
                    "approve",
                    *base,
                    "--start",
                    0.5,
                    "--end",
                    1.5,
                    "--by",
                    "reviewer",
                    "--statement",
                    "I approve this shot for the video.",
                )["summary"]["line"],
            )
            self.call("fetch", *base, ok=False)
            self.assertIn(
                "conditions of use",
                self.call("permit", *base, "--evidence", "Vídeo sintético de teste gerado localmente")["summary"][
                    "line"
                ],
            )
            out = self.call("fetch", *base)
            self.assertTrue(out["output"]["verified"])
            self.assertIn("Collected the final cut", out["summary"]["line"])
            verified = self.call("verify", "--project", root)
            self.assertEqual(verified["count"], 1)
            self.assertIn("1 collected file: intact and playable", verified["summary"]["line"])
            self.assertIn("Generated the Storyboard", self.call("review", "--project", root)["summary"]["line"])
            state = self.call("status", "--project", root)
            self.assertEqual(1, state["counts"]["verified"])
            self.assertIn("All done", state["summary"]["next"])
            # Collecting the same revision again must not blow up inside ffmpeg because
            # of the file frozen by `deliver`: the refusal is explicit and says what to do.
            again = self.call("fetch", *base, ok=False)
            self.assertIn("The final file already exists", json.dumps(again, ensure_ascii=False))
            self.assertIn("verify", json.dumps(again, ensure_ascii=False))
            self.assertTrue((root / "brolls/review.html").exists())
            self.assertIn(
                "Vídeo sintético",
                (root / "brolls/credits.md").read_text(encoding="utf-8"),
            )
            self.call("reject", *base)
            rejected = self.call("preview", *base, "--start", 0.5, "--end", 1.5)
            self.assertEqual(rejected["approval"]["status"], "rejected")
            self.assertEqual(rejected["state"], "rejected")
            self.call("fetch", *base, ok=False)
            self.call("preview", *base, "--start", 0, "--end", 1)
            self.call("fetch", *base, ok=False)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_shots_context_and_import_cli_sync(self):

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "original.mp4"
            synth_video(src, size="160x90", duration=2, rate=10, pattern="testsrc2")
            c = self.call(
                "resolve",
                "--file",
                src,
                "--shot",
                "one",
                "--source-url",
                "https://example.org/original",
                "--creator",
                "Test",
                "--project",
                root,
            )
            other = self.call("resolve", "--file", src, "--shot", "two", "--project", root)
            self.assertNotEqual(c["id"], other["id"])
            base = ["--candidate", c["id"], "--project", root]
            self.call("preview", *base, "--start", 0, "--end", 1, "--narration", "Line one")
            self.call(
                "approve",
                *base,
                "--start",
                0,
                "--end",
                1,
                "--by",
                "reviewer",
                "--statement",
                "I approve this shot for the video.",
            )

            def payload():
                page = (root / "brolls/review.html").read_text(encoding="utf-8")
                return json.loads(_review_payload(page))

            data = payload()
            self.assertEqual(data["items"][0]["review"]["state"], "approved")
            data["items"] = [{**data["items"][0], "state": "approved"}]
            review = root / "decision.json"
            review.write_text(json.dumps(data), encoding="utf-8")
            self.call("import-review", "--file", review, "--by", "reviewer", "--project", root)
            self.call("reject", *base)
            # The page shows a rejection made in the chat: as pending, it asked again for a decision already made.
            self.assertEqual(payload()["items"][0]["review"]["state"], "rejected")
            self.call(
                "approve",
                *base,
                "--start",
                0,
                "--end",
                1,
                "--by",
                "reviewer",
                "--statement",
                "I approve this shot for the video.",
            )
            self.call("preview", *base, "--start", 0, "--end", 1, "--narration", "Line two")
            again = ["import-review", "--file", review, "--by", "reviewer", "--project", root]
            # In that file, the approval is only what the page was given: nobody decided it there, so nothing changes.
            result = self.call(*again)
            self.assertEqual((0, 1, []), (result["imported"], result["unchanged"], result["skipped"]))
            self.assertEqual(payload()["items"][0]["review"]["state"], "pending")
            # A decision made on that page is about the range and the line of before: refused.
            data["items"][0]["state"] = "rejected"
            review.write_text(json.dumps(data), encoding="utf-8")
            self.call(*again, ok=False)
            self.assertEqual(payload()["items"][0]["review"]["state"], "pending")

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_reference_only_needs_no_interval_and_still_leaves_something_to_look_at(self):
        """A source that does not release the shot still deserves a poster, and `status` has to count it."""
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "original.mp4"
            synth_video(src, size="160x90", duration=3, rate=10)
            c = self.call("resolve", "--file", src, "--project", root)
            base = ["--candidate", c["id"], "--project", root]
            out = self.call("preview", *base, "--reference-only")
            self.assertEqual("reference_only", out["state"])
            poster = out["preview"]["poster_path"]
            self.assertTrue((root / "brolls" / poster).is_file())
            state = self.call("status", "--project", root)
            self.assertEqual(1, state["counts"]["previews"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_the_commands_that_a_local_file_is_told_to_run_work(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            synth_video(root / "original.mp4", size="160x90", duration=3, rate=10)
            synth_image(root / "photo.png")
            video = self.call("resolve", "--file", root / "original.mp4", "--project", root)["id"]
            photo = self.call("resolve", "--file", root / "photo.png", "--project", root)["id"]

            def run_what_is_between_backticks(text):
                command = shlex.split(text.split("run `")[1].split("`")[0])
                self.assertEqual("preview", command[0], text)
                return self.call(*command, "--project", root)

            refused = self.call("inspect", "--candidate", video, "--project", root, ok=False)
            self.assertIn("--scan", refused["error"])
            self.assertIn("scan_path", run_what_is_between_backticks(refused["error"])["scan"])

            [warning] = self.call("preview", "--candidate", photo, "--reference-only", "--project", root)["warnings"]
            self.assertEqual("awaiting_approval", run_what_is_between_backticks(warning["message"])["state"])

            [warning] = self.call("preview", "--candidate", video, "--reference-only", "--project", root)["warnings"]
            self.assertIn(f"`preview --candidate {video} --start START --end END`", warning["message"])
            self.call("preview", "--candidate", video, "--start", "0.5", "--end", "2", "--project", root)
            [warning] = self.call("preview", "--candidate", video, "--reference-only", "--project", root)["warnings"]
            shown = run_what_is_between_backticks(warning["message"])
            self.assertEqual("awaiting_approval", shown["state"])
            self.assertEqual((0.5, 2), (shown["segment"]["start_s"], shown["segment"]["end_s"]))

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_a_local_file_with_a_public_address_is_still_inspected(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            synth_video(root / "original.mp4", size="160x90", duration=3, rate=10)
            address = ("--source-url", "https://example.com/video")
            item = self.call("resolve", "--file", root / "original.mp4", *address, "--project", root)["id"]
            found = self.call("inspect", "--candidate", item, "--project", root)
            self.assertAlmostEqual(3, found["duration_s"], delta=0.2)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_a_local_image_preview_produces_an_artifact_and_counts_as_a_preview(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "photo.png"
            synth_image(src)
            c = self.call("resolve", "--file", src, "--project", root)
            base = ["--candidate", c["id"], "--project", root]
            out = self.call("preview", *base)
            self.assertTrue((root / "brolls" / out["preview"]["poster_path"]).is_file())
            state = self.call("status", "--project", root)
            self.assertEqual(1, state["counts"]["previews"])
            self.assertEqual([c["id"]], state["stages"]["previews"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_a_video_without_an_interval_is_told_about_reference_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            src = root / "original.mp4"
            # A real video: `resolve` checks the file with ffprobe and refuses bytes that are not media.
            synth_video(src, size="160x90", duration=3, rate=10)
            candidate_id = self.call("resolve", "--file", src, "--project", root)["id"]
            failed = self.call("preview", "--candidate", candidate_id, "--project", root, ok=False)
            self.assertIn("--reference-only", json.dumps(failed, ensure_ascii=False))

    def test_social_resolve_keeps_acquisition_and_url_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            c = self.call(
                "resolve",
                "--url",
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "--project",
                tmp,
            )
            self.assertEqual(c["acquisition"]["method"], "yt-dlp")
            self.call(
                "resolve",
                "--url",
                "https://youtube.com.evil.test/watch?v=dQw4w9WgXcQ",
                "--project",
                tmp,
                ok=False,
            )

    def test_resolve_rejects_an_empty_file_or_url(self):
        with tempfile.TemporaryDirectory() as tmp:
            for flag in ("--file", "--url"):
                failure = self.call("resolve", flag, "", "--project", tmp, ok=False)
                self.assertIn(flag, failure["message"])
                self.assertIn("cannot be empty", failure["message"])

    def test_youtube_review_inline_segment_safe(self):

        class DOM(HTMLParser):
            def __init__(self):
                super().__init__()
                self.nodes = []

            def handle_starttag(self, tag, attrs):
                self.nodes.append((tag, dict(attrs)))

        with tempfile.TemporaryDirectory() as tmp:
            c = self.call(
                "resolve",
                "--url",
                "https://www.youtube.com/watch?v=dQw4w9WgXcQ",
                "--project",
                tmp,
            )
            self.call(
                "preview",
                "--reference-only",
                "--candidate",
                c["id"],
                "--start",
                2.4,
                "--end",
                8.6,
                "--project",
                tmp,
            )
            manifest = Path(tmp) / "brolls/manifest.json"
            data = json.loads(manifest.read_text(encoding="utf-8"))
            data["items"][0]["title"] = "<img src=x onerror=alert(1)>"
            data["items"][0]["preview"]["poster_url"] = "https://example.org/poster.jpg?access_token=SECRET_TEST"
            manifest.write_text(json.dumps(data), encoding="utf-8")
            self.call("review", "--project", tmp)
            page = (Path(tmp) / "brolls/review.html").read_text(encoding="utf-8")
            dom = DOM()
            dom.feed(page)
            self.assertFalse(any(t == "iframe" for t, a in dom.nodes), "Player must be lazy")
            self.assertFalse(any(t in ("iframe", "video") or "data-youtube" in a for t, a in dom.nodes))
            self.assertNotIn("SECRET_TEST", page)
            self.assertFalse(any("onerror" in a for t, a in dom.nodes))
            self.assertIn("&lt;img src=x onerror=alert(1)&gt;", page)
            self.assertIn("Open the original source", page)
            self.assertIn("Save decisions", page)
            self.assertNotIn("Export review", page)


if __name__ == "__main__":
    unittest.main()
