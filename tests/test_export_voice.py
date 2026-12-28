"""Voice in the export: ffprobe (duration, audio track) and the transcript sidecar, validated and shifted."""

import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _media import skip_unless_ffmpeg, synth_video
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
from _posix import POSIX_OS

from getbrolls import analysis, export_voice


def synth_voice(path, duration=2):
    """Video with an audio track (sine wave), so that ffprobe sees `has_audio`."""
    subprocess.run(
        [
            "ffmpeg", "-v", "error",
            "-f", "lavfi", "-i", f"testsrc=size=160x90:duration={duration}:rate=10",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
            "-shortest", "-c:v", "libx264", "-pix_fmt", "yuv420p", "-c:a", "aac", str(path),
        ],
        check=True,
    )  # fmt: skip


def words(*triples):
    return [{"text": t, "start": s, "end": e} for t, s, e in triples]


class ProbeVoiceTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="gb-voice-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)

    @skip_unless_ffmpeg
    def test_video_with_and_without_audio(self):
        synth_voice(self.root / "c01.mov", duration=2)
        synth_video(self.root / "c02.mp4", duration=3)
        with_audio = export_voice.probe_voice(self.root / "c01.mov")
        self.assertTrue(with_audio["has_audio"])
        self.assertAlmostEqual(2.0, with_audio["duration_s"], delta=0.15)
        self.assertEqual((160, 90), (with_audio["width"], with_audio["height"]))
        silent = export_voice.probe_voice(self.root / "c02.mp4")
        self.assertFalse(silent["has_audio"])
        self.assertAlmostEqual(3.0, silent["duration_s"], delta=0.15)

    @skip_unless_ffmpeg
    def test_unreadable_file_raises_value_error(self):
        broken = self.root / "c03.mov"
        broken.write_bytes(b"this is not a video")
        with self.assertRaises(ValueError):
            export_voice.probe_voice(broken)

    def test_missing_ffprobe_is_its_own_error(self):
        video = self.root / "c01.mov"
        video.write_bytes(b"voice")
        with (
            mock.patch.object(export_voice.media.subprocess, "run", side_effect=FileNotFoundError("ffprobe")),
            self.assertRaises(export_voice.ProbeMissingError) as caught,
        ):
            export_voice.probe_voice(video)
        self.assertIsInstance(caught.exception, ValueError)
        with (
            mock.patch.object(export_voice.media, "run", side_effect=FileNotFoundError("ffprobe")),
            self.assertRaises(export_voice.ProbeMissingError),
        ):
            export_voice.probe_voice(video)


class TimedWordsTests(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp(prefix="gb-sidecar-"))
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.voice = self.root / "c03.mov"
        self.voice.write_bytes(b"video")
        os.utime(self.voice, ns=(1_000_000_000_000, 1_000_000_000_000))

    def sidecar(self, data, raw=None):
        path = self.root / "c03.transcript.json"
        path.write_bytes(raw if raw is not None else json.dumps(data).encode("utf-8"))
        os.utime(path, ns=(2_000_000_000_000, 2_000_000_000_000))
        return path

    def run_words(self, duration=5.0, window=(9.6, 5.2)):
        return export_voice.timed_words(self.voice, duration, window, "c03")

    def test_sidecar_name_follows_the_voice_stem(self):
        self.assertEqual("c01-t2.transcript.json", export_voice.sidecar_path(Path("aroll/c01-t2.mov")).name)
        self.assertEqual("c03-a.transcript.json", export_voice.sidecar_path(Path("aroll/c03-a.MOV")).name)

    def test_missing_sidecar_is_a_silent_estimate(self):
        self.assertEqual((None, []), self.run_words())

    def test_valid_sidecar_is_shifted_to_global_time_and_ids_dropped(self):
        data = words(("I", 0.02, 0.2), ("say,", 0.2, 0.451))
        data[0]["id"] = "w0"
        self.sidecar(data)
        found, warnings = self.run_words()
        self.assertEqual(words(("I", 9.62, 9.8), ("say,", 9.8, 10.051)), found)
        self.assertEqual([], warnings)

    def test_words_are_clipped_to_the_scene_window(self):
        self.sidecar(words(("a", 0.0, 1.0), ("b", 4.9, 5.04), ("c", 5.0, 5.04)))
        found, warnings = self.run_words(duration=5.0, window=(10.0, 5.0))
        self.assertEqual(words(("a", 10.0, 11.0), ("b", 14.9, 15.0)), found)
        self.assertEqual(["c03: 1 word(s) of aroll/c03.transcript.json go past the end of the scene"], warnings)

    def test_older_sidecar_is_ignored_with_a_warning(self):
        path = self.sidecar(words(("a", 0.0, 1.0)))
        os.utime(path, ns=(500_000_000_000, 500_000_000_000))
        found, warnings = self.run_words()
        self.assertIsNone(found)
        self.assertIn("older than the A-ROLL", warnings[0])

    def test_bad_shapes_fall_back_to_the_estimate(self):
        cases = [
            ("is not JSON in UTF-8", None, b"\xff\xfe nothing"),
            ("is not JSON in UTF-8", None, b'[{"text": "a", "start": 0, "end": ' + b"1" * 5000 + b"}]"),
            ("is not JSON in UTF-8", None, b"[" * 200_000 + b"]" * 200_000),
            ("is not a list of words", {"words": []}, None),
            ("item 0 is not an object", ["hi"], None),
            ("item 0 has no text", words(("  ", 0.0, 1.0)), None),
            (
                "item 1 has text that is too long or on more than one line",
                words(("a", 0.0, 1.0), ("b\nc", 1.0, 2.0)),
                None,
            ),
            ("item 0 has a time that is not valid", words(("a", 1.0, 1.0)), None),
            ("item 0 has a time that is not valid", None, b'[{"text": "a", "start": 0, "end": 1' + b"0" * 400 + b"}]"),
            ("item 1 starts before the previous one", words(("a", 1.0, 2.0), ("b", 0.5, 2.5)), None),
            ("goes past the end of the video", words(("a", 0.0, 5.2)), None),
            ("goes past the end of the video", words(("a", 0.0, 100.0), ("b", 1.0, 2.0)), None),
        ]
        for index, (reason, data, raw) in enumerate(cases):
            with self.subTest(index=index, reason=reason):
                self.sidecar(data, raw)
                found, warnings = self.run_words(duration=5.0)
                self.assertIsNone(found)
                self.assertEqual(
                    [f"c03: aroll/c03.transcript.json is not valid ({reason}): the captions are estimated"], warnings
                )

    def test_bool_and_nan_times_are_refused(self):
        for bad in (True, float("nan"), float("inf"), "1"):
            with self.subTest(bad=bad):
                raw = json.dumps([{"text": "a", "start": 0, "end": bad}]).encode("utf-8")
                self.sidecar(None, raw)
                found, warnings = self.run_words()
                self.assertIsNone(found)
                reason = "item 0 has a time that is not valid"
                self.assertEqual(
                    [f"c03: aroll/c03.transcript.json is not valid ({reason}): the captions are estimated"], warnings
                )

    def test_empty_sidecar_is_an_estimate_with_a_warning(self):
        self.sidecar([])
        self.assertEqual(
            (None, ["c03: the transcript is empty: the captions are estimated (aroll/c03.transcript.json)"]),
            self.run_words(),
        )

    def test_same_mtime_sidecar_is_accepted(self):
        path = self.sidecar(words(("a", 0.0, 1.0)))
        os.utime(path, ns=(1_000_000_000_000, 1_000_000_000_000))
        self.assertEqual((words(("a", 9.6, 10.6)), []), self.run_words())

    def test_sidecar_with_a_utf8_bom_is_read_like_one_without(self):
        raw = b"\xef\xbb\xbf" + json.dumps(words(("a", 0.0, 1.0))).encode("utf-8")
        self.sidecar(None, raw=raw)
        self.assertEqual((words(("a", 9.6, 10.6)), []), self.run_words())

    def test_too_many_words_and_too_big_file(self):
        self.sidecar(words(*((f"w{i}", i * 0.001, i * 0.001 + 0.0005) for i in range(5001))))
        self.assertIn("more than 5000 words", self.run_words(duration=10.0)[1][0])
        self.sidecar(None, b"[" + b" " * (1024 * 1024) + b"]")
        self.assertIn("is over 1 MiB", self.run_words()[1][0])

    def test_link_sidecar_is_refused(self):
        real = self.root / "other.json"
        real.write_text(json.dumps(words(("a", 0.0, 1.0))), encoding="utf-8")
        link = self.root / "c03.transcript.json"
        try:
            link.symlink_to(real)
        except OSError:
            self.skipTest("this system does not create symlinks")
        found, warnings = self.run_words()
        self.assertIsNone(found)
        self.assertIn("(is a link)", warnings[0])

    def refused_reason(self):
        found, warnings = self.run_words()
        self.assertIsNone(found)
        self.assertEqual(1, len(warnings))
        return warnings[0]

    def test_dangling_link_sidecar_is_refused(self):
        try:
            (self.root / "c03.transcript.json").symlink_to(self.root / "gone.json")
        except OSError:
            self.skipTest("this system does not create symlinks")
        self.assertIn("(is a link)", self.refused_reason())

    def test_hardlink_sidecar_is_refused(self):
        real = self.root / "other.json"
        real.write_text(json.dumps(words(("a", 0.0, 1.0))), encoding="utf-8")
        os.utime(real, ns=(2_000_000_000_000, 2_000_000_000_000))
        try:
            os.link(real, self.root / "c03.transcript.json")
        except OSError:
            self.skipTest("this system does not create hardlinks")
        self.assertIn("(is a link)", self.refused_reason())

    def test_directory_sidecar_is_refused(self):
        (self.root / "c03.transcript.json").mkdir()
        self.assertIn("(is not a file)", self.refused_reason())

    @unittest.skipIf(os.name == "nt", "FIFO does not exist on Windows")
    def test_fifo_sidecar_is_refused_without_blocking(self):
        POSIX_OS.mkfifo(self.root / "c03.transcript.json")
        self.assertIn("(is not a file)", self.refused_reason())


PRODUCER = {"tool": "whisper_local", "model": "large-v3", "version": "0.3.0"}


def analysis_words(*triples):
    return [{"text": t, "start": s, "end": e, "probability": None, "speaker": None} for t, s, e in triples]


class AnalysisTranscriptTests(unittest.TestCase):
    """Without a valid sidecar, the captions come from the `analysis/` transcript of the same media."""

    def setUp(self):
        self.project = Path(tempfile.mkdtemp(prefix="gb-voice-analysis-")).resolve()
        self.addCleanup(shutil.rmtree, self.project, ignore_errors=True)
        (self.project / "aroll").mkdir()
        self.voice = self.project / "aroll" / "c03.mov"
        self.voice.write_bytes(b"voice of scene three")
        os.utime(self.voice, ns=(1_000_000_000_000, 1_000_000_000_000))
        self.media_id = analysis.ensure_media(self.project, "aroll/c03.mov", probe=False)["media_id"]

    def transcript(self, words, status="done", reason=None):
        doc = {"status": status, "reason": reason, "language": "en", "text": "x", "word_count": len(words)}
        analysis.write_component(self.project, self.media_id, "transcript", {**doc, "words": words}, producer=PRODUCER)

    def run_words(self, duration=5.0, window=(9.6, 5.2)):
        with mock.patch.object(analysis.ledger, "digest", side_effect=AssertionError("the export does not hash")):
            return export_voice.timed_words(self.voice, duration, window, "c03", project=self.project)

    def sidecar(self, data, mtime_ns=2_000_000_000_000):
        path = self.project / "aroll" / "c03.transcript.json"
        path.write_text(json.dumps(data), encoding="utf-8")
        os.utime(path, ns=(mtime_ns, mtime_ns))

    def test_analysis_is_used_without_a_sidecar(self):
        self.transcript(analysis_words(("I", 0.02, 0.2), ("say", 0.2, 0.451)))
        self.assertEqual((words(("I", 9.62, 9.8), ("say", 9.8, 10.051)), []), self.run_words())

    def test_the_sidecar_wins_over_analysis(self):
        self.transcript(analysis_words(("analysis", 0.0, 1.0)))
        self.sidecar(words(("person", 0.0, 1.0)))
        self.assertEqual((words(("person", 9.6, 10.6)), []), self.run_words())

    def test_invalid_sidecar_falls_back_to_analysis_with_its_warning(self):
        self.transcript(analysis_words(("analysis", 0.0, 1.0)))
        self.sidecar({"words": []})
        found, warnings = self.run_words()
        self.assertEqual(words(("analysis", 9.6, 10.6)), found)
        self.assertEqual(
            ["c03: aroll/c03.transcript.json is not valid (is not a list of words): the captions are estimated"],
            warnings,
        )

    def test_stale_analysis_warns_and_estimates(self):
        self.transcript(analysis_words(("analysis", 0.0, 1.0)))
        self.voice.write_bytes(b"another take, another line")
        found, warnings = self.run_words()
        self.assertIsNone(found)
        self.assertEqual(
            ["c03: analysis/ is from another version of the A-ROLL: run analysis --action register"], warnings
        )

    def test_partial_transcript_is_used_with_a_warning(self):
        self.transcript(analysis_words(("middle", 0.0, 1.0)), status="done_partial")
        found, warnings = self.run_words()
        self.assertEqual(words(("middle", 9.6, 10.6)), found)
        self.assertEqual(["c03: the transcript in analysis/ is partial"], warnings)

    def test_failed_states_estimate_silently(self):
        for status, reason in (("no_speech", None), ("failed", "no audio"), ("unavailable", "no model")):
            with self.subTest(status=status):
                self.transcript([], status=status, reason=reason)
                self.assertEqual((None, []), self.run_words())

    def test_unregistered_media_and_no_project_estimate_silently(self):
        other = self.project / "aroll" / "c04.mov"
        other.write_bytes(b"not registered")
        with mock.patch.object(analysis.ledger, "digest", side_effect=AssertionError("the export does not hash")):
            self.assertEqual((None, []), export_voice.timed_words(other, 5.0, (0.0, 5.0), "c04", project=self.project))
        self.transcript(analysis_words(("analysis", 0.0, 1.0)))
        self.assertEqual((None, []), export_voice.timed_words(self.voice, 5.0, (0.0, 5.0), "c03"))

    def test_analysis_words_past_the_voice_are_refused(self):
        self.transcript(analysis_words(("far", 0.0, 9.0)))
        found, warnings = self.run_words(duration=5.0)
        self.assertIsNone(found)
        reason = "goes past the end of the video"
        self.assertEqual(
            [f"c03: the transcript in analysis/ is not valid ({reason}): the captions are estimated"], warnings
        )


if __name__ == "__main__":
    unittest.main()
