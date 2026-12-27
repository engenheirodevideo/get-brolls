"""Inspect before you collect: what the source has, before any media is requested."""

# too-many-lines: it was already over 1000 lines before this release; it covers a single
# command (`inspect`) with many scenarios, and splitting the file would break up
# fixtures that several test classes share (SCAN_COLORS, cell_rgb...).
# pylint: disable=too-many-lines

import hashlib
import json
import os
import shlex
import shutil
import stat
import subprocess
import sys
import tempfile
import types
import unittest
from pathlib import Path
from unittest.mock import patch

# The skill's personal folder goes to a temporary one: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _media import synth_video
from _paths import CLI_ARGV, ROOT, SKILLS

from getbrolls import commands, inspecting, social
from getbrolls.cli import SUMMARIES, build_parser
from getbrolls.commands import clamp_windows, execute, inspect_summary, inspect_warnings, preview_files
from getbrolls.config import KEYS, settings
from getbrolls.ledger import Ledger
from getbrolls.media import review_preview
from getbrolls.models import candidate
from getbrolls.runtime import OperationError, audited

URL = "https://www.youtube.com/watch?v=abcdefghijk"

# Captions of a Brazilian video, in Portuguese on purpose: the `pt` track is the one `--query "céu laranja"` has to
# match, with its accents, and `WITH_EVERYTHING` below is the metadata of the same video.
VTT = """WEBVTT

00:00:00.000 --> 00:00:04.000
A tempestade de areia cobriu a cidade

00:00:04.000 --> 00:00:08.500
<c>e o céu ficou laranja no meio da tarde</c>

00:00:20.000 --> 00:00:24.000
Depois disso, os moradores voltaram às ruas
"""

# Automatic YouTube captions, copied from a real file downloaded with yt-dlp
# (`https://www.youtube.com/watch?v=AV8Rv74TPGE`, track `pt`). Three things that a studio
# VTT does not have and that break a naive reader: `<00:00:00.560><c>…</c>` tags with
# the time of each word, lines with only one space inside the block, and the pair of rolling
# cues: a 10 ms cue that repeats the previous line and the next one that reopens with it.
# `<SP>` marks the line with a single space, which any editor would drop.
# The long line rule does not apply to the VTT below: breaking a caption line
# would change the exact content that the parser under test sees.
# pylint: disable=line-too-long
YOUTUBE_AUTO_VTT = """\
WEBVTT
Kind: captions
Language: pt

00:00:00.320 --> 00:00:02.389 align:start position:0%
<SP>
Me<00:00:00.560><c> permita</c><00:00:01.040><c> te</c><00:00:01.199><c> fazer</c><00:00:01.439><c> uma</c><00:00:01.680><c> pergunta.</c><00:00:02.200><c> Quanto</c>

00:00:02.389 --> 00:00:02.399 align:start position:0%
Me permita te fazer uma pergunta. Quanto
<SP>

00:00:02.399 --> 00:00:04.190 align:start position:0%
Me permita te fazer uma pergunta. Quanto
é<00:00:02.520><c> que</c><00:00:02.679><c> você</c><00:00:03.040><c> está</c><00:00:03.280><c> pagando</c><00:00:03.639><c> de</c><00:00:03.840><c> energia</c>

00:00:04.190 --> 00:00:04.200 align:start position:0%
é que você está pagando de energia
<SP>

00:00:04.200 --> 00:00:06.869 align:start position:0%
é que você está pagando de energia
elétrica<00:00:04.680><c> aí</c><00:00:04.880><c> na</c><00:00:05.000><c> sua</c><00:00:05.279><c> casa?</c><00:00:05.879><c> Eh,</c><00:00:06.359><c> essas</c>

00:00:06.869 --> 00:00:06.879 align:start position:0%
elétrica aí na sua casa? Eh, essas
<SP>

00:00:06.879 --> 00:00:09.030 align:start position:0%
elétrica aí na sua casa? Eh, essas
contas<00:00:07.359><c> todas</c><00:00:08.000><c> estão</c><00:00:08.320><c> pesando</c><00:00:08.679><c> no</c><00:00:08.880><c> seu</c>

00:00:09.030 --> 00:00:09.040 align:start position:0%
contas todas estão pesando no seu
""".replace("<SP>", " ")
# pylint: enable=line-too-long

WITH_EVERYTHING = {
    "id": "abcdefghijk",
    "title": "Tempestade de areia",
    "duration": 120,
    "description": "Trechos:\n00:10 chegada da poeira\n01:05 céu laranja",
    "chapters": [
        {"start_time": 0, "end_time": 30, "title": "Abertura"},
        {"start_time": 30, "end_time": 120, "title": "Céu laranja sobre a cidade"},
    ],
    "automatic_captions": {"pt": [{"ext": "vtt"}], "en": [{"ext": "vtt"}]},
    "subtitles": {},
}

BARE = {
    "id": "abcdefghijk",
    "title": "No chapters",
    "duration": 90,
    "description": "Moments of the video\n00:12 dust arriving\n1:05 orange sky",
    "chapters": None,
    "automatic_captions": {},
    "subtitles": {},
}

# The real contract of yt-dlp, and the reason for the bug that this file now covers:
# `--dump-single-json` implies `--simulate`, and in simulated mode nothing reaches the disk:
# no `.vtt` and no `.info.json`. With `--no-simulate` it is the opposite: the files appear
# and stdout no longer carries the JSON. The stub must obey both sides, or else
# the suite stays green while the real `inspect` comes back without a single caption.
STUB = """#!{python}
import json, os, sys
data = json.loads(os.environ["GB_TEST_YTDLP_JSON"])
subtitle = os.environ.get("GB_TEST_YTDLP_VTT")
argv = sys.argv[1:]
writing = "--no-simulate" in argv
template = argv[argv.index("-o") + 1] if "-o" in argv else None
if writing and template:
    if "--write-info-json" in argv and not os.environ.get("GB_TEST_YTDLP_NO_INFO"):
        with open(template.replace("%(ext)s", "info.json"), "w", encoding="utf-8") as handle:
            handle.write(json.dumps(data))
    if subtitle and "--write-auto-subs" in argv:
        for lang in ("pt",):
            path = template.replace("%(ext)s", lang + ".vtt")
            with open(path, "w", encoding="utf-8") as handle:
                handle.write(subtitle)
if not writing:
    print(json.dumps(data))
"""


def stub_ytdlp(directory, payload, vtt=None, no_info=False):
    """Fake yt-dlp on disk: no test touches the network."""
    path = Path(directory) / "yt-dlp-stub.py"
    path.write_text(STUB.format(python=sys.executable), encoding="utf-8")
    path.chmod(0o755)
    executable = path
    if os.name == "nt":
        # CreateProcess ignores the shebang: on Windows the pinned executable is a .cmd
        # that calls Python, like the playwright-cli.cmd of the installer.
        executable = Path(directory) / "yt-dlp-stub.cmd"
        executable.write_text(f'@echo off\r\n"{sys.executable}" "{path}" %*\r\n', encoding="utf-8")
    env = {"GB_YTDLP_PATH": str(executable), "GB_TEST_YTDLP_JSON": json.dumps(payload)}
    if no_info:
        # A source that failed halfway: the captions are on disk, but there is no `.info.json`.
        env["GB_TEST_YTDLP_NO_INFO"] = "1"
    if vtt is not None:
        env["GB_TEST_YTDLP_VTT"] = vtt
    return env


class VttTests(unittest.TestCase):
    def test_minimal_vtt_becomes_cues_with_seconds_and_clean_text(self):
        cues = inspecting.parse_vtt(VTT)
        self.assertEqual(3, len(cues))
        self.assertEqual((0.0, 4.0), (cues[0]["start_s"], cues[0]["end_s"]))
        self.assertEqual("A tempestade de areia cobriu a cidade", cues[0]["text"])
        # The style tags of the VTT do not enter the scored text.
        self.assertNotIn("<", cues[1]["text"])
        self.assertEqual(24.0, cues[2]["end_s"])

    def test_youtube_auto_captions_survive_word_tags_blank_lines_and_rolling(self):
        """The format that `inspect` really finds, not the clean studio VTT."""
        cues = inspecting.parse_vtt(YOUTUBE_AUTO_VTT)
        spoken = [cue["text"] for cue in cues]
        # No time/style tag left over in the scored text.
        self.assertFalse([t for t in spoken if "<" in t or ">" in t])
        # No empty cue: the line with a single space does not become spoken text or cut the block.
        self.assertFalse([t for t in spoken if not t.strip()])
        # The first line is not lost behind the blank line that opens the block.
        self.assertEqual("Me permita te fazer uma pergunta. Quanto", spoken[0])
        self.assertAlmostEqual(0.32, cues[0]["start_s"])
        # Rolling does not count twice: each sentence appears only once.
        self.assertEqual(len(spoken), len(set(spoken)))
        joined = " ".join(spoken)
        self.assertEqual(1, joined.count("Me permita te fazer uma pergunta."))
        self.assertIn("é que você está pagando de energia", joined)
        self.assertIn("elétrica aí na sua casa?", joined)

    def test_rolling_captions_do_not_inflate_the_score(self):
        """Without the deduplication, the window would repeat the same words and the score would go up on its own."""
        cues = inspecting.parse_vtt(YOUTUBE_AUTO_VTT)
        text = " ".join(cue["text"] for cue in cues)
        self.assertEqual(1, inspecting.tokens(text).count("permita"))
        self.assertEqual(1, inspecting.tokens(text).count("energia"))

    def test_short_timestamps_without_hours_are_accepted(self):
        cues = inspecting.parse_vtt("WEBVTT\n\n01:02.500 --> 01:06.000\nhi\n")
        self.assertEqual([62.5, 66.0], [cues[0]["start_s"], cues[0]["end_s"]])

    def test_garbage_is_ignored_instead_of_raising(self):
        self.assertEqual([], inspecting.parse_vtt("this is not a vtt"))


class ScoreTests(unittest.TestCase):
    def test_score_is_token_overlap_and_ignores_accents_and_case(self):
        self.assertEqual(1.0, inspecting.score("Céu laranja", "o ceu LARANJA da tarde"))
        self.assertEqual(0.0, inspecting.score("céu laranja", "praia deserta"))
        self.assertAlmostEqual(0.5, inspecting.score("céu laranja", "o ceu azul"))

    def test_words_that_every_sentence_has_do_not_count(self):
        noise, topic = "of the many things that the crew does in a day", "we have liftoff"
        for query in ("liftoff of the rocket", "the liftoff", "a rocket's liftoff"):
            with self.subTest(query):
                self.assertEqual(0.0, inspecting.score(query, noise))
                self.assertGreater(inspecting.score(query, topic), 0)
        self.assertEqual(0.0, inspecting.score("decolagem do foguete", "o dia do astronauta e a rotina"))
        self.assertEqual(1.0, inspecting.score("decolagem do foguete", "foguete, decolagem"))
        # Only such words: they are all that there is to look for.
        self.assertEqual(1.0, inspecting.score("to be or not to be", "to be or not to be"))
        self.assertEqual(1.0, inspecting.score("The Who", "The Who live"))

    def test_the_window_with_the_topic_comes_first(self):
        cues = [
            {"start_s": 2.0, "end_s": 4.0, "text": "one of the people of the team"},
            {"start_s": 40.0, "end_s": 42.0, "text": "We have liftoff"},
        ]
        probe = {"duration_s": 60.0, "subtitles": {"en": {"cues": cues}}}
        found = inspecting.candidate_windows(probe, "liftoff of the rocket")
        self.assertEqual(40.0, found[0]["start_s"], found)

    def test_without_a_query_every_window_scores_zero(self):
        self.assertEqual(0.0, inspecting.score("", "any text"))


class WindowTests(unittest.TestCase):
    def probe(self, **extra):
        data = {
            "duration_s": 120.0,
            "chapters": [{"start_s": 30.0, "end_s": 120.0, "title": "Céu laranja sobre a cidade"}],
            "subtitle_langs": ["pt"],
            "description": "00:10 dust arriving",
            "subtitles": {"pt": {"path": None, "cues": inspecting.parse_vtt(VTT)}},
        }
        data.update(extra)
        return data

    def test_the_query_ranks_the_window_that_actually_says_it(self):
        windows = inspecting.candidate_windows(self.probe(), "céu laranja", 3)
        self.assertTrue(windows)
        self.assertGreater(windows[0]["score"], 0)
        self.assertIn(windows[0]["source"], ("subtitle", "chapter"))
        self.assertIn("laranja", windows[0]["text"].lower())
        self.assertGreaterEqual(len(windows), 2)

    def test_max_windows_is_respected_and_windows_stay_inside_the_duration(self):
        windows = inspecting.candidate_windows(self.probe(), "céu laranja", 2)
        self.assertEqual(2, len(windows))
        for window in windows:
            self.assertLessEqual(window["end_s"], 120.0)
            self.assertLess(window["start_s"], window["end_s"])
            self.assertIn(window["source"], ("subtitle", "chapter", "description_timestamp"))

    def test_without_subtitles_or_chapters_the_description_timestamps_answer(self):
        probe = self.probe(chapters=[], subtitles={}, subtitle_langs=[])
        windows = inspecting.candidate_windows(probe, "dust", 3)
        self.assertEqual("description_timestamp", windows[0]["source"])
        self.assertEqual(10.0, windows[0]["start_s"])

    def test_two_languages_with_the_same_timings_do_not_take_two_slots(self):
        cues = inspecting.parse_vtt(VTT)
        english = [dict(cue, text="orange sky over the city") for cue in cues]
        probe = self.probe(
            subtitle_langs=["en", "pt"],
            subtitles={
                "pt": {"path": None, "cues": cues},
                "en": {"path": None, "cues": english},
            },
        )
        windows = inspecting.candidate_windows(probe, "céu laranja", 5)
        subtitles = [w for w in windows if w["source"] == "subtitle"]
        starts = [w["start_s"] for w in subtitles]
        self.assertEqual(len(starts), len(set(starts)))
        self.assertEqual(2, len(starts))
        # The first language of the dictionary wins: the text is its own, not the one of the second.
        self.assertTrue(all("orange sky" not in w["text"] for w in subtitles), subtitles)
        self.assertIn("laranja", subtitles[0]["text"])

    def test_probe_remote_orders_the_subtitles_by_the_requested_languages(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = stub_ytdlp(tmp, WITH_EVERYTHING, VTT)
            with patch.dict(os.environ, env):
                probe = social.probe_remote(URL, langs=("pt", "en"), cache=Path(tmp) / ".getbrolls-sources")
        self.assertEqual(["pt"], list(probe["subtitles"]))

    def test_with_nothing_named_the_clock_still_gives_somewhere_to_look(self):
        """Returning `[]` pushed the agent into guessing; the coarse map is better."""
        probe = self.probe(chapters=[], subtitles={}, subtitle_langs=[], description="")
        windows = inspecting.candidate_windows(probe, "dust", 3)
        self.assertEqual(3, len(windows))
        for window in windows:
            self.assertEqual("even_spacing", window["source"])
            self.assertEqual(0.0, window["score"])
            self.assertLess(window["start_s"], window["end_s"])
            self.assertLessEqual(window["end_s"], 120.0)

    def test_an_untitled_chapter_is_still_a_window_when_nothing_else_matched(self):
        probe = self.probe(
            chapters=[{"start_s": 10.0, "end_s": 40.0, "title": ""}],
            subtitles={},
            subtitle_langs=[],
            description="",
        )
        windows = inspecting.candidate_windows(probe, "dust", 3)
        self.assertEqual(["chapter"], [w["source"] for w in windows])
        self.assertEqual("Untitled chapter", windows[0]["text"])

    def test_cues_answer_before_the_clock_when_no_token_overlaps(self):
        probe = self.probe(chapters=[], subtitle_langs=[], description="")
        windows = inspecting.fallback_windows(probe, 3)
        self.assertTrue(windows)
        self.assertEqual({"subtitle"}, {w["source"] for w in windows})
        self.assertTrue(all(w["text"] for w in windows))

    def test_nothing_at_all_and_no_duration_is_still_an_empty_list(self):
        probe = self.probe(chapters=[], subtitles={}, subtitle_langs=[], description="", duration_s=None)
        self.assertEqual([], inspecting.candidate_windows(probe, "dust", 3))


class ProbeRemoteTests(unittest.TestCase):
    def test_probe_reads_duration_chapters_and_subtitle_languages(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / ".getbrolls-sources"
            env = stub_ytdlp(tmp, WITH_EVERYTHING, VTT)
            with patch.dict(os.environ, env):
                probe = social.probe_remote(URL, cache=cache)
        self.assertEqual(120.0, probe["duration_s"])
        self.assertEqual(["Abertura", "Céu laranja sobre a cidade"], [ch["title"] for ch in probe["chapters"]])
        # Only the languages requested (in the order requested); not the hundreds of translated ones.
        self.assertEqual(["pt", "en"], probe["subtitle_langs"])
        self.assertEqual(2, probe["subtitle_langs_total"])
        self.assertIn("poeira", probe["description"])

    def test_the_vtt_lands_in_the_private_sources_folder_with_0600(self):
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / ".getbrolls-sources"
            env = stub_ytdlp(tmp, WITH_EVERYTHING, VTT)
            with patch.dict(os.environ, env):
                probe = social.probe_remote(URL, cache=cache)
            saved = Path(probe["subtitles"]["pt"]["path"])
            self.assertEqual(cache, saved.parent)
            if os.name != "nt":  # Windows has no POSIX permission bits
                self.assertEqual(0o600, stat.S_IMODE(saved.stat().st_mode))
            self.assertIn("tempestade", saved.read_text(encoding="utf-8").lower())
            self.assertTrue(probe["subtitles"]["pt"]["cues"])

    def test_the_vtt_refuses_to_write_through_a_planted_file(self):
        """`O_CREAT|O_EXCL` with 0600: never write through something planted under that name."""
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp) / ".getbrolls-sources"
            cache.mkdir()
            victim = Path(tmp) / "target.txt"
            victim.write_text("do not overwrite me", encoding="utf-8")
            stem = hashlib.sha256(URL.encode()).hexdigest()[:16]
            planted = cache / f"{stem}-pt.vtt"
            planted.symlink_to(victim)
            env = stub_ytdlp(tmp, WITH_EVERYTHING, VTT)
            with patch.dict(os.environ, env):
                probe = social.probe_remote(URL, cache=cache)
            saved = Path(probe["subtitles"]["pt"]["path"])
            self.assertFalse(saved.is_symlink())
            if os.name != "nt":  # Windows has no POSIX permission bits
                self.assertEqual(0o600, stat.S_IMODE(saved.lstat().st_mode))
            self.assertEqual("do not overwrite me", victim.read_text(encoding="utf-8"))

    def test_hundreds_of_auto_translations_do_not_flood_the_answer(self):
        many = {f"x{n}": [{"ext": "vtt"}] for n in range(300)}
        many["pt-orig"] = [{"ext": "vtt", "name": "Portuguese (Original)"}]
        many["pt"] = [{"ext": "vtt"}]
        listed, total = social.relevant_langs(
            {"automatic_captions": many, "subtitles": {}},
            ("pt", "en"),
        )
        self.assertEqual(302, total)
        self.assertLessEqual(len(listed), social.MAX_SUBTITLE_LANGS)
        self.assertEqual(["pt", "pt-orig"], listed)

    def test_the_original_track_is_listed_even_when_nobody_asked_for_it(self):
        data = {
            "automatic_captions": {"ja": [{"ext": "vtt", "name": "Japanese (Original)"}]},
            "subtitles": {},
        }
        listed, total = social.relevant_langs(data, ("pt", "en"))
        self.assertEqual((["ja"], 1), (listed, total))

    def test_a_source_without_chapters_or_subtitles_still_answers(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = stub_ytdlp(tmp, BARE)
            with patch.dict(os.environ, env):
                probe = social.probe_remote(URL, cache=Path(tmp) / ".getbrolls-sources")
        self.assertEqual(90.0, probe["duration_s"])
        self.assertEqual([], probe["chapters"])
        self.assertEqual([], probe["subtitle_langs"])
        self.assertEqual({}, probe["subtitles"])

    def test_without_an_info_json_the_metadata_comes_from_a_second_simulated_call(self):
        """Without `.info.json`, the probe still answers, and the real error does not disappear."""
        with tempfile.TemporaryDirectory() as tmp:
            env = stub_ytdlp(tmp, WITH_EVERYTHING, VTT, no_info=True)
            with patch.dict(os.environ, env):
                probe = social.probe_remote(URL, cache=Path(tmp) / ".getbrolls-sources")
        self.assertEqual(120.0, probe["duration_s"])
        self.assertEqual("Tempestade de areia", probe["title"])
        # The captions that arrived before the failure are still valid.
        self.assertTrue(probe["subtitles"]["pt"]["cues"])

    def test_the_probe_keeps_the_ytdlp_pacing_flags(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = stub_ytdlp(tmp, BARE)
            with patch.dict(os.environ, {**env, "GB_YTDLP_SLEEP": "2,4,9"}):
                captured = {}
                original = social.run

                def spy(arguments, timeout=180):
                    captured["args"] = arguments
                    captured["command"] = social.command()
                    return original(arguments, timeout=timeout)

                with patch.object(social, "run", spy):
                    social.probe_remote(URL, cache=Path(tmp) / ".getbrolls-sources")
        self.assertIn("--skip-download", captured["args"])
        # `--no-simulate` is what makes yt-dlp really write; `--dump-single-json`
        # would imply `--simulate` and no captions would be left on disk.
        self.assertIn("--no-simulate", captured["args"])
        self.assertIn("--ignore-errors", captured["args"])
        self.assertNotIn("--dump-single-json", captured["args"])
        self.assertIn("--write-info-json", captured["args"])
        self.assertIn("--write-auto-subs", captured["args"])
        self.assertIn("pt,en", captured["args"])
        self.assertIn("--sleep-requests", captured["command"])
        self.assertEqual("2", captured["command"][captured["command"].index("--sleep-requests") + 1])


class SummaryTests(unittest.TestCase):
    """The verdict must not sound the same when there were captions and when there were none."""

    def setUp(self):

        self.summary = commands.inspect_summary

    def test_without_any_cue_the_summary_says_no_subtitles_were_obtained(self):
        probe = {"duration_s": 90.0, "subtitles": {}}
        windows = [{"start_s": 22.5, "end_s": 34.5, "text": "", "source": "even_spacing", "score": 0.0}]
        line = self.summary(windows, probe)["line"]
        self.assertIn("No captions were obtained", line)
        self.assertNotIn("starting point", line)

    def test_with_cues_but_no_match_the_summary_says_nothing_matched(self):
        probe = {
            "duration_s": 90.0,
            "subtitles": {"en": {"cues": [{"start_s": 0.0, "end_s": 4.0, "text": "rain in the hills"}]}},
        }
        windows = [{"start_s": 0.0, "end_s": 4.0, "text": "rain in the hills", "source": "subtitle", "score": 0.0}]
        line = self.summary(windows, probe)["line"]
        self.assertIn("None matched the phrase", line)
        self.assertNotIn("No captions were obtained", line)

    def test_a_match_is_announced_as_a_match(self):
        probe = {
            "duration_s": 90.0,
            "subtitles": {"en": {"cues": [{"start_s": 0.0, "end_s": 4.0, "text": "power bill"}]}},
        }
        windows = [{"start_s": 0.0, "end_s": 4.0, "text": "power bill", "source": "subtitle", "score": 1.0}]
        line = self.summary(windows, probe)["line"]
        self.assertIn("The closest one", line)


def run_cli(args, env=None):
    environment = {**os.environ, **(env or {})}
    return subprocess.run(
        [*CLI_ARGV, *args],
        capture_output=True,
        text=True,
        encoding="utf-8",
        env=environment,
        check=False,
    )


def project_with_candidate(tmp):
    run_cli(["init-rules", "--project", tmp])
    done = run_cli(["resolve", "--url", URL, "--project", tmp])
    assert done.returncode == 0, done.stdout + done.stderr
    return json.loads(done.stdout)["id"]


class InspectCommandTests(unittest.TestCase):
    def test_inspect_is_registered_with_help_and_parses(self):

        self.assertIn("inspect", SUMMARIES)
        parsed = build_parser().parse_args(
            shlex.split("inspect --project /tmp/p --url " + URL + ' --query "céu laranja"')
        )
        self.assertEqual("inspect", parsed.command)
        self.assertEqual(3, parsed.max_windows)

    def test_inspect_by_url_returns_the_contract_without_touching_the_project(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = stub_ytdlp(tmp, WITH_EVERYTHING, VTT)
            run_cli(["init-rules", "--project", tmp])
            done = run_cli(
                ["inspect", "--project", tmp, "--url", URL, "--query", "céu laranja"],
                env=env,
            )
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
            payload = json.loads(done.stdout)
            self.assertEqual(120.0, payload["duration_s"])
            self.assertEqual(["pt", "en"], payload["subtitle_langs"])
            self.assertEqual(2, payload["subtitle_langs_total"])
            self.assertIn("window", payload["summary"]["line"])
            self.assertTrue(payload["summary"]["next"])
            self.assertTrue(payload["candidate_windows"])
            for window in payload["candidate_windows"]:
                self.assertEqual({"start_s", "end_s", "text", "source", "score"}, set(window))
            self.assertFalse((Path(tmp) / "brolls/manifest.json").exists())

    def test_inspect_on_a_candidate_only_writes_the_duration(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = stub_ytdlp(tmp, WITH_EVERYTHING, VTT)
            candidate = project_with_candidate(tmp)
            manifest = Path(tmp) / "brolls/manifest.json"
            before = json.loads(manifest.read_text(encoding="utf-8"))
            item_before = next(c for c in before["items"] if c["id"] == candidate)
            done = run_cli(
                ["inspect", "--project", tmp, "--candidate", candidate, "--query", "céu laranja"],
                env=env,
            )
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
            after = json.loads(manifest.read_text(encoding="utf-8"))
            item = next(c for c in after["items"] if c["id"] == candidate)
            self.assertEqual(120.0, item["media"]["duration_s"])
            # No decision and no range: inspecting does not approve or select.
            self.assertEqual(item_before["approval"], item["approval"])
            self.assertEqual(item_before["segment"], item["segment"])
            self.assertEqual(item_before["rights"], item["rights"])
            self.assertEqual(item_before["state"], item["state"])
            for key, val in item_before["media"].items():
                if key != "duration_s":
                    self.assertEqual(val, item["media"][key], key)
            self.assertFalse(list((Path(tmp) / "brolls/clips").glob("*")))
            self.assertFalse(list((Path(tmp) / "brolls/previews").glob("*")))

    def test_after_inspect_an_interval_longer_than_the_video_is_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = stub_ytdlp(tmp, WITH_EVERYTHING, VTT)
            candidate = project_with_candidate(tmp)
            run_cli(["inspect", "--project", tmp, "--candidate", candidate], env=env)
            done = run_cli(
                ["preview", "--project", tmp, "--candidate", candidate, "--start", "100", "--end", "300"],
                env=env,
            )
            self.assertNotEqual(0, done.returncode)
            self.assertIn("goes past the end of the video", done.stdout + done.stderr)

    def test_url_and_candidate_are_mutually_exclusive(self):
        with self.assertRaises(SystemExit):
            build_parser().parse_args(["inspect", "--project", "/tmp/p", "--url", URL, "--candidate", "x"])
        with self.assertRaises(SystemExit):
            build_parser().parse_args(["inspect", "--project", "/tmp/p"])


class SuggestedWindowFitsThePreviewTests(unittest.TestCase):
    """Regression: `inspect` suggested 11 s and `preview` refused above 10 s."""

    def test_a_long_window_is_clamped_to_the_preview_ceiling(self):

        windows = [{"start_s": 122.0, "end_s": 133.0, "text": "x", "source": "chapter", "score": 0.0}]
        clamped = clamp_windows(windows, 10.0)
        self.assertEqual(132.0, clamped[0]["end_s"])
        self.assertEqual(122.0, clamped[0]["start_s"])
        # The contract of the window keys does not change with the clamp.
        self.assertEqual({"start_s", "end_s", "text", "source", "score"}, set(clamped[0]))

    def test_a_window_exactly_at_the_ceiling_is_left_alone(self):
        """`16.1 - 6.1` gives 10.000000000000002: the clamp must not bite into what already fits."""

        windows = [{"start_s": 6.1, "end_s": 16.1, "text": "x", "source": "chapter", "score": 0.0}]
        self.assertEqual(16.1, clamp_windows(windows, 10.0)[0]["end_s"])

    def test_preview_accepts_an_interval_equal_to_the_ceiling(self):
        """The limit is inclusive: the range that `inspect` suggests must pass."""

        config = settings()
        cap = float(config["max_seconds"])
        with tempfile.TemporaryDirectory() as tmp:
            over = self.assertRaises(ValueError)
            with over:
                review_preview("/does/not/exist.mp4", tmp, "x", 6.1, 6.1 + cap + 1, config)
            self.assertIn("GB_PREVIEW_MAX_SECONDS", str(over.exception))
            for start in (0.0, 6.1, 8.6):
                # It gets past the limit guard and only fails later, because the media is missing.
                with self.assertRaises(Exception) as caught:
                    review_preview("/does/not/exist.mp4", tmp, "x", start, start + cap, config)
                self.assertNotIn("GB_PREVIEW_MAX_SECONDS", str(caught.exception))

    def test_the_command_suggests_an_interval_the_preview_accepts(self):
        with tempfile.TemporaryDirectory() as tmp:
            env = stub_ytdlp(tmp, WITH_EVERYTHING, VTT)
            run_cli(["init-rules", "--project", tmp])
            done = run_cli(
                ["inspect", "--project", tmp, "--url", URL, "--query", "céu laranja"],
                env={**env, "GB_PREVIEW_MAX_SECONDS": "10"},
            )
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
            payload = json.loads(done.stdout)
            for window in payload["candidate_windows"]:
                self.assertLessEqual(window["end_s"] - window["start_s"], 10.0 + 1e-6)
            self.assertIn("GB_PREVIEW_MAX_SECONDS", payload["summary"]["line"])
            self.assertIn("10 s", payload["summary"]["line"])


class UnusualSourceWarningsTests(unittest.TestCase):
    """Regression: neither a risky duration nor 360° showed up before the preview."""

    def test_a_long_source_and_a_360_video_are_announced(self):

        self.assertEqual([], inspect_warnings({"duration_s": 120.0, "title": "Short"}))
        live = {"code": "LONG_SOURCE", "message": "long source: 207 min"}
        self.assertEqual([live], inspect_warnings({"duration_s": 12420.0, "title": "Live broadcast"}))
        round_video = {"code": "VIDEO_360", "message": "360° video"}
        self.assertEqual([round_video], inspect_warnings({"duration_s": 60.0, "title": "NASA KSC 360 tour"}))
        tagged = {"duration_s": 60.0, "title": "Tour", "tags": ["vr", "360"]}
        self.assertEqual([round_video], inspect_warnings(tagged))
        # `360p` and `1360` are a resolution and a number, not a spherical format.
        self.assertEqual([], inspect_warnings({"duration_s": 60.0, "title": "File in 360p", "tags": ["1360"]}))

    def test_the_command_reports_the_warnings_in_the_payload_and_in_the_line(self):
        with tempfile.TemporaryDirectory() as tmp:
            payload = {
                **WITH_EVERYTHING,
                "title": "360 coverage of the launch",
                "duration": 12600,
                "tags": ["360"],
            }
            env = stub_ytdlp(tmp, payload, VTT)
            run_cli(["init-rules", "--project", tmp])
            done = run_cli(["inspect", "--project", tmp, "--url", URL], env=env)
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
            body = json.loads(done.stdout)
            self.assertEqual(
                [("LONG_SOURCE", "long source: 210 min"), ("VIDEO_360", "360° video")],
                [(w["code"], w["message"]) for w in body["warnings"]],
            )
            self.assertIn("long source", body["summary"]["line"])
            self.assertIn("360", body["summary"]["line"])


class DoctorAcceptsProjectTests(unittest.TestCase):
    """Regression: SKILL.md tells you to pass `--project` in every command and doctor refused it."""

    def test_doctor_takes_and_ignores_project(self):
        parsed = build_parser().parse_args(["doctor", "--project", "/tmp/p"])
        self.assertEqual("doctor", parsed.command)
        self.assertEqual("/tmp/p", parsed.project)
        with tempfile.TemporaryDirectory() as tmp:
            done = run_cli(["doctor", "--project", tmp])
            payload = json.loads(done.stdout)
            self.assertEqual(0 if payload["ready"] else 4, done.returncode, done.stdout + done.stderr)
            self.assertIn("summary", payload)
            # A diagnostic command does not create any project.
            self.assertFalse((Path(tmp) / "brolls").exists())


class ScanTests(unittest.TestCase):
    def test_preview_scan_is_a_flag_and_the_cap_is_a_known_env_var(self):

        parsed = build_parser().parse_args(["preview", "--project", "/tmp/p", "--candidate", "x", "--scan"])
        self.assertTrue(parsed.scan)
        self.assertIn("GB_SCAN_MAX_SECONDS", KEYS)
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("GB_SCAN_MAX_SECONDS", None)
            self.assertEqual(900, settings()["scan_max_seconds"])

    def test_scan_and_an_interval_together_are_refused(self):
        with tempfile.TemporaryDirectory() as tmp:
            done = run_cli(["preview", "--project", tmp, "--candidate", "x", "--scan", "--start", "0", "--end", "5"])
            self.assertNotEqual(0, done.returncode)
            self.assertIn("--scan", done.stdout + done.stderr)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_scan_maps_the_whole_local_video_without_choosing_an_interval(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "original.mp4"
            synth_video(src, size="160x90", duration=20, rate=10)
            run_cli(["init-rules", "--project", tmp])
            resolved = run_cli(["resolve", "--file", str(src), "--project", tmp])
            candidate = json.loads(resolved.stdout)["id"]
            done = run_cli(["preview", "--project", tmp, "--candidate", candidate, "--scan"])
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
            payload = json.loads(done.stdout)
            self.assertTrue(Path(payload["files"]["scan"]).is_file())
            # `--scan` is not a smaller answer than the others: `files` carries the same
            # contract, plus the scan.
            self.assertLessEqual({"contact_sheet", "poster", "gif", "review", "scan"}, set(payload["files"]))
            self.assertEqual(12, payload["scan"]["frames"])
            self.assertAlmostEqual(20 / 12, payload["scan"]["every_s"], places=2)
            # Labels in source time, like `preview.frame_times_s`: the person uses them to
            # write the --start/--end of the preview.
            times = payload["scan"]["frame_times_s"]
            self.assertEqual(12, len(times))
            self.assertAlmostEqual(0.0, times[0], places=2)
            self.assertLess(times[-1], 20.0)
            # A scan decides nothing: no range, no approval, no preview of the shot.
            self.assertIsNone(payload["segment"]["start_s"])
            self.assertEqual(0, payload["segment"]["revision"])
            self.assertEqual("pending", payload["approval"]["status"])
            self.assertIsNone(payload["preview"].get("contact_sheet_path"))

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_the_cap_limits_how_much_of_a_long_video_is_scanned(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "original.mp4"
            synth_video(src, size="160x90", duration=60, rate=10)
            run_cli(["init-rules", "--project", tmp])
            resolved = run_cli(["resolve", "--file", str(src), "--project", tmp])
            candidate = json.loads(resolved.stdout)["id"]
            done = run_cli(
                ["preview", "--project", tmp, "--candidate", candidate, "--scan"],
                env={"GB_SCAN_MAX_SECONDS": "30"},
            )
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
            scan = json.loads(done.stdout)["scan"]
            self.assertEqual(30.0, scan["span_s"])
            self.assertTrue(scan["capped"])
            self.assertEqual(30.0, scan["downloaded_seconds"])
            self.assertIn("GB_SCAN_MAX_SECONDS", scan["note"])
            self.assertIn("30", scan["note"])

    def test_the_preview_ceiling_error_names_the_limit_and_the_value_asked(self):

        with tempfile.TemporaryDirectory() as tmp:
            run_cli(["init-rules", "--project", tmp])
            candidate = project_with_candidate(tmp)
            args = types.SimpleNamespace(
                command="preview",
                project=tmp,
                env_file=None,
                confirm_format_change=False,
                candidate=candidate,
                start=0.0,
                end=40.0,
                scan=False,
                reference_only=False,
                narration=None,
                reason=None,
            )

            with (
                patch.dict(os.environ, {"GB_PREVIEW_MAX_SECONDS": "10"}),
                self.assertRaises(OperationError) as caught,
            ):
                audited(args, execute)
            message = str(caught.exception)
            self.assertIn("GB_PREVIEW_MAX_SECONDS", message)
            self.assertIn("10", message)
            self.assertIn("40", message)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_the_grid_follows_the_media_that_exists_not_the_span_requested(self):
        """The announced duration can be longer than the real file; the grid follows the file."""
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "original.mp4"
            synth_video(src, size="160x90", duration=8, rate=10)
            run_cli(["init-rules", "--project", tmp])
            resolved = run_cli(["resolve", "--file", str(src), "--project", tmp])
            candidate = json.loads(resolved.stdout)["id"]
            manifest = Path(tmp) / "brolls/manifest.json"
            data = json.loads(manifest.read_text(encoding="utf-8"))
            # The source is wrong: it says 126 s where the file has 8 s.
            for item in data["items"]:
                item["media"]["duration_s"] = 126.0
            manifest.write_text(json.dumps(data), encoding="utf-8")
            done = run_cli(["preview", "--project", tmp, "--candidate", candidate, "--scan"])
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
            scan = json.loads(done.stdout)["scan"]
            self.assertLessEqual(scan["span_s"], 8.5)
            self.assertLessEqual(scan["downloaded_seconds"], 8.5)
            # Labels inside what exists: no frame announced after the end.
            self.assertLess(scan["frame_times_s"][-1], 8.5)
            self.assertTrue(Path(tmp, "brolls", scan["scan_path"]).is_file())

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_a_whole_short_video_says_so_in_the_note(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "original.mp4"
            synth_video(src, size="160x90", duration=6, rate=10)
            run_cli(["init-rules", "--project", tmp])
            resolved = run_cli(["resolve", "--file", str(src), "--project", tmp])
            candidate = json.loads(resolved.stdout)["id"]
            done = run_cli(["preview", "--project", tmp, "--candidate", candidate, "--scan"])
            scan = json.loads(done.stdout)["scan"]
            self.assertFalse(scan["capped"])
            self.assertIn("whole video", scan["note"])


class DirectMediaSourceTests(unittest.TestCase):
    """Regression: a NASA candidate went to yt-dlp and came back with "Unsupported URL"."""

    MEDIA_URL = "https://images-assets.nasa.gov/video/KSC-2022/KSC-2022~medium.mp4"

    def _fixture(self, tmp, seconds=8):
        """Local file in place of the `media_url`: nothing goes out to the network in the test."""
        src = Path(tmp) / "nasa.mp4"
        synth_video(src, size="160x90", duration=seconds, rate=10)
        return src

    def _candidate(self, tmp):

        ledger = Ledger(tmp)
        item = candidate("nasa", "KSC-2022", "Rollout for launch")
        item["source_url"] = "https://images.nasa.gov/details/KSC-2022"
        item["media_url"] = self.MEDIA_URL
        item["acquisition"].update({"status": "available", "method": "https", "evidence": []})
        stored = ledger.add(item)
        ledger.save("fixture", stored)
        return stored["id"]

    def _args(self, **extra):
        base = {"env_file": None, "confirm_format_change": False, "project": None}
        base.update(extra)
        return types.SimpleNamespace(**base)

    def _patches(self, fixture):
        def fake_download(url, target, **kwargs):
            self.assertEqual(self.MEDIA_URL, url)
            shutil.copyfile(fixture, target)
            return target

        def explode(*args, **kwargs):
            raise AssertionError("a direct file source must not go to yt-dlp")

        return (
            patch("getbrolls.http.download", side_effect=fake_download),
            patch("getbrolls.providers.refresh", side_effect=dict),
            patch("getbrolls.social.probe_remote", side_effect=explode),
            patch("getbrolls.social.download_segment", side_effect=explode),
        )

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_inspect_reads_the_duration_from_the_direct_file_and_reports_no_subtitles(self):

        with tempfile.TemporaryDirectory() as tmp:
            fixture = self._fixture(tmp)
            candidate_id = self._candidate(tmp)
            run_cli(["init-rules", "--project", tmp])
            args = self._args(
                command="inspect",
                project=tmp,
                candidate=candidate_id,
                url=None,
                query="rollout",
                max_windows=3,
            )
            download, refresh, probe_remote, segment = self._patches(fixture)
            with download, refresh, probe_remote, segment:
                payload = audited(args, execute)
            self.assertAlmostEqual(8.0, payload["duration_s"], places=1)
            self.assertEqual([], payload["subtitle_langs"])
            self.assertEqual([], payload["chapters"])
            self.assertTrue(payload["candidate_windows"])
            for window in payload["candidate_windows"]:
                self.assertLessEqual(window["end_s"], 8.05)
            # Only effect on the project: the duration, as in any `inspect`.

            stored = Ledger(tmp).get(candidate_id)
            self.assertAlmostEqual(8.0, stored["media"]["duration_s"], places=1)
            self.assertIsNone(stored["segment"]["start_s"])
            self.assertEqual("pending", stored["approval"]["status"])

    def test_the_download_this_route_costs_is_announced_with_its_size(self):

        found = inspect_warnings({"duration_s": 8.0, "title": "Rollout", "downloaded_bytes": 3 * 1024 * 1024})
        self.assertEqual(1, len(found))
        self.assertEqual("WHOLE_FILE_DOWNLOADED", found[0]["code"])
        self.assertIn("download the whole file", found[0]["message"])
        self.assertIn("3.0 MB", found[0]["message"])
        # The normal route (a page with metadata) downloads nothing and warns about nothing.
        self.assertEqual([], inspect_warnings({"duration_s": 8.0, "title": "Rollout"}))

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_inspect_on_a_direct_source_says_it_had_to_download_the_file(self):

        with tempfile.TemporaryDirectory() as tmp:
            fixture = self._fixture(tmp)
            candidate_id = self._candidate(tmp)
            run_cli(["init-rules", "--project", tmp])
            args = self._args(
                command="inspect",
                project=tmp,
                candidate=candidate_id,
                url=None,
                query=None,
                max_windows=3,
            )
            download, refresh, probe_remote, segment = self._patches(fixture)
            with download, refresh, probe_remote, segment:
                payload = audited(args, execute)
            [warning] = payload["warnings"]
            self.assertEqual("WHOLE_FILE_DOWNLOADED", warning["code"])
            self.assertIn("MB", warning["message"])
            self.assertIn("whole file", payload["summary"]["line"])
            self.assertNotIn("downloaded_bytes", payload)

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_preview_uses_the_direct_download_instead_of_ytdlp(self):

        with tempfile.TemporaryDirectory() as tmp:
            fixture = self._fixture(tmp)
            candidate_id = self._candidate(tmp)
            run_cli(["init-rules", "--project", tmp])
            args = self._args(
                command="preview",
                project=tmp,
                candidate=candidate_id,
                start=1.0,
                end=4.0,
                scan=False,
                reference_only=False,
                narration=None,
                reason=None,
            )
            download, refresh, probe_remote, segment = self._patches(fixture)
            with download, refresh, probe_remote, segment:
                payload = audited(args, execute)
            self.assertTrue(Path(payload["files"]["contact_sheet"]).is_file())
            self.assertEqual((1.0, 4.0), (payload["segment"]["start_s"], payload["segment"]["end_s"]))

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_scan_works_on_a_direct_source_without_a_known_duration(self):

        with tempfile.TemporaryDirectory() as tmp:
            fixture = self._fixture(tmp)
            candidate_id = self._candidate(tmp)
            run_cli(["init-rules", "--project", tmp])
            args = self._args(
                command="preview",
                project=tmp,
                candidate=candidate_id,
                start=None,
                end=None,
                scan=True,
                reference_only=False,
                narration=None,
                reason=None,
            )
            download, refresh, probe_remote, segment = self._patches(fixture)
            with download, refresh, probe_remote, segment:
                payload = audited(args, execute)
            self.assertTrue(Path(payload["files"]["scan"]).is_file())
            # `--scan` is not a smaller answer than the others: `files` carries the same
            # contract, plus the scan.
            self.assertLessEqual({"contact_sheet", "poster", "gif", "review", "scan"}, set(payload["files"]))
            self.assertEqual(12, payload["scan"]["frames"])
            self.assertLessEqual(payload["scan"]["frame_times_s"][-1], 8.0)


class LocalFileTests(unittest.TestCase):
    """A file on disk is analyzed from what `resolve` read of it; the page of its origin is a credit, not the source."""

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_inspect_of_a_local_file_does_not_read_the_page_of_its_origin(self):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "clip.mp4"
            synth_video(src, size="160x90", duration=8, rate=10)
            run_cli(["init-rules", "--project", tmp])
            page = "https://example.com/story"
            resolved = run_cli(["resolve", "--file", str(src), "--source-url", page, "--project", tmp])
            candidate_id = json.loads(resolved.stdout)["id"]
            args = types.SimpleNamespace(
                command="inspect",
                project=tmp,
                env_file=None,
                confirm_format_change=False,
                candidate=candidate_id,
                url=None,
                query=None,
                max_windows=3,
            )
            asked = AssertionError("the page of a local file must not be read")
            with patch("getbrolls.social.probe_remote", side_effect=asked):
                payload = audited(args, execute)
            self.assertEqual(page, payload["url"])
            self.assertAlmostEqual(8.0, payload["duration_s"], places=1)
            self.assertAlmostEqual(8.0, Ledger(tmp).get(candidate_id)["media"]["duration_s"], places=1)
            self.assertTrue(payload["candidate_windows"])
            for window in payload["candidate_windows"]:
                self.assertLessEqual(window["end_s"], 8.05)
            self.assertEqual([], payload["warnings"])


# One color per 15 s band: the frame alone tells which second of the source it came from.
SCAN_COLORS = {"red": (255, 0, 0), "green": (0, 128, 0), "blue": (0, 0, 255), "yellow": (255, 255, 0)}
SCAN_BAND_S = 15


def color_at(source_second):
    """Color that the source shows at that second, by the order of the bands."""
    return list(SCAN_COLORS)[min(int(source_second // SCAN_BAND_S), len(SCAN_COLORS) - 1)]


# Size it already had: one field per geometry parameter of the contact sheet cell.
def cell_rgb(  # noqa: PLR0913, PLR0917  # pylint: disable=too-many-arguments,too-many-positional-arguments
    sheet, index, cols=4, width=240, height=136, padding=6, margin=6
):
    """RGB of the center of cell `index` of the contact sheet, with no image dependency."""
    col, row = index % cols, index // cols
    x = margin + col * (width + padding) + width // 2
    y = margin + row * (height + padding) + height // 2
    with tempfile.TemporaryDirectory() as work:
        raw = Path(work) / "pixel.raw"
        subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-i",
                str(sheet),
                "-vf",
                # 2x2: a 1 px crop is refused because of the JPEG chroma.
                f"crop=2:2:{x}:{y}",
                "-f",
                "rawvideo",
                "-pix_fmt",
                "rgb24",
                str(raw),
            ],
            check=True,
        )
        return tuple(raw.read_bytes()[:3])


# pylint: enable=too-many-arguments,too-many-positional-arguments


def nearest_color(rgb):
    return min(SCAN_COLORS, key=lambda name: sum((a - b) ** 2 for a, b in zip(SCAN_COLORS[name], rgb, strict=False)))


def _scan_source_video(tmp):
    """Concatenate the scan colors into one source and return the cut that starts at 20 s of it."""
    whole = Path(tmp) / "source.mp4"
    inputs = []
    for name in SCAN_COLORS:
        inputs += ["-f", "lavfi", "-i", f"color=c={name}:s=160x90:d={SCAN_BAND_S}:r=10"]
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            *inputs,
            "-filter_complex",
            "".join(f"[{i}:v]" for i in range(len(SCAN_COLORS))) + f"concat=n={len(SCAN_COLORS)}:v=1[v]",
            "-map",
            "[v]",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(whole),
        ],
        check=True,
    )
    # The working media is a cut that starts at 20 s of the source: it is what
    # is left from an earlier preview, and it is what the scan has to work with.
    trimmed = Path(tmp) / "working.mp4"
    subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            "20",
            "-i",
            str(whole),
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            str(trimmed),
        ],
        check=True,
    )
    return trimmed


class ScanLabelsMatchTheSourceTests(unittest.TestCase):
    """Regression: the grid cell did not show what the label promised."""

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_a_working_copy_that_starts_at_20s_still_labels_source_time(self):
        with tempfile.TemporaryDirectory() as tmp:
            trimmed = _scan_source_video(tmp)
            run_cli(["init-rules", "--project", tmp])
            resolved = run_cli(["resolve", "--file", str(trimmed), "--project", tmp])
            candidate_id = json.loads(resolved.stdout)["id"]
            manifest = Path(tmp) / "brolls/manifest.json"
            data = json.loads(manifest.read_text(encoding="utf-8"))
            for item in data["items"]:
                item["local_start_s"] = 20.0
                item["media"]["duration_s"] = float(SCAN_BAND_S * len(SCAN_COLORS))
            manifest.write_text(json.dumps(data), encoding="utf-8")

            done = run_cli(["preview", "--project", tmp, "--candidate", candidate_id, "--scan"])
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
            scan = json.loads(done.stdout)["scan"]
            times = scan["frame_times_s"]
            self.assertAlmostEqual(20.0, times[0], places=1)
            self.assertAlmostEqual(20.0, scan["start_s"], places=1)
            self.assertAlmostEqual(60.0, scan["end_s"], delta=0.6)
            sheet = Path(tmp) / "brolls" / scan["scan_path"]
            self.assertTrue(sheet.is_file())
            for index in (0, 4, 8, 11):
                label = times[index]
                with self.subTest(cell=index, label=label):
                    self.assertEqual(color_at(label), nearest_color(cell_rgb(sheet, index)))
            # The note gives the real range of the source, not "the first N s".
            self.assertIn("0:20", scan["note"])
            self.assertNotIn("first", scan["note"])

    @unittest.skipUnless(shutil.which("ffmpeg"), "FFmpeg required")
    def test_the_scan_says_it_ignores_the_stored_segment(self):
        """Regression: `--scan` seemed to do nothing for a candidate that already had a range."""
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "original.mp4"
            synth_video(src, size="160x90", duration=12, rate=10)
            run_cli(["init-rules", "--project", tmp])
            resolved = run_cli(["resolve", "--file", str(src), "--project", tmp])
            candidate_id = json.loads(resolved.stdout)["id"]
            run_cli(["preview", "--project", tmp, "--candidate", candidate_id, "--start", "4", "--end", "6"])
            done = run_cli(["preview", "--project", tmp, "--candidate", candidate_id, "--scan"])
            self.assertEqual(0, done.returncode, done.stdout + done.stderr)
            payload = json.loads(done.stdout)
            scan = payload["scan"]
            self.assertIn("ignores the range already chosen", scan["note"])
            # The grid is of the whole video, not of the stored range.
            self.assertAlmostEqual(0.0, scan["frame_times_s"][0], places=1)
            self.assertGreater(scan["frame_times_s"][-1], 6.0)
            # And a scan does not change what was already decided.
            self.assertEqual((4.0, 6.0), (payload["segment"]["start_s"], payload["segment"]["end_s"]))


class LanguageMismatchTests(unittest.TestCase):
    """Captions in EN and a `--query` in PT score zero: that is the language, not the content."""

    def test_the_vtt_language_header_is_read(self):
        self.assertEqual("en", inspecting.parse_vtt_language("WEBVTT\nKind: captions\nLanguage: en\n\n"))
        self.assertEqual("pt-BR", inspecting.parse_vtt_language("WEBVTT\nLanguage: pt_BR\n\n"))
        self.assertIsNone(inspecting.parse_vtt_language("WEBVTT\n\n00:00:00.000 --> 00:00:01.000\nhi\n"))

    def test_a_language_code_reduces_to_its_base(self):
        self.assertEqual("pt", inspecting.base_language("pt-BR"))
        for empty in ("und", "", None, "zxx", "123"):
            self.assertIsNone(inspecting.base_language(empty))

    def test_the_query_language_comes_from_function_words(self):
        self.assertEqual("pt", inspecting.guess_language("o momento em que ele diz que não funciona"))
        self.assertEqual("en", inspecting.guess_language("the moment when he says that it does not work"))
        # No function word of either language: better not to risk a guess.
        self.assertIsNone(inspecting.guess_language("Jensen Huang GTC 2024"))

    def test_only_a_real_difference_is_reported(self):
        probe = {"subtitle_langs": ["pt", "en-orig"], "original_lang": "en-orig"}
        self.assertEqual(("en", "pt"), inspecting.language_mismatch(probe, "o trecho em que ele fala do preço"))
        self.assertIsNone(inspecting.language_mismatch(probe, "the part where he talks about the price"))
        self.assertIsNone(inspecting.language_mismatch({"subtitle_langs": ["pt-BR"]}, "o trecho em que ele fala"))
        # With no declared captions there is nothing to compare with.
        self.assertIsNone(inspecting.language_mismatch({"subtitle_langs": []}, "o trecho em que ele fala"))

    def test_the_warning_names_both_sides_and_says_what_to_do(self):

        warnings = inspect_warnings({"subtitle_langs": ["en"]}, "o trecho em que ele fala do preço")
        self.assertIn(
            "captions in EN, your --query is in PT: translate the line into the language of the source",
            [w["message"] for w in warnings if w["code"] == "CAPTIONS_LANGUAGE"],
        )

    def test_the_summary_line_says_it_too(self):

        probe = {"duration_s": 90.0, "subtitle_langs": ["en"], "subtitles": {}}
        windows = [{"start_s": 0.0, "end_s": 12.0, "text": "", "source": "even_spacing", "score": 0.0}]
        line = inspect_summary(windows, probe, 0.0, "o trecho em que ele fala do preço")["line"]
        self.assertIn("captions in EN", line)
        self.assertIn("translate the line into the language of the source", line)
        # With no window at all the warning still shows up: it is what explains the zero.
        empty = inspect_summary([], probe, 0.0, "o trecho em que ele fala do preço")["line"]
        self.assertIn("captions in EN", empty)

    def test_the_skill_and_its_mirror_ask_for_the_query_in_the_source_language(self):
        for path in SKILLS:
            self.assertIn("in the source's language", path.read_text(encoding="utf-8"))

    def test_the_skill_states_the_per_preview_cap_and_one_call_each(self):
        for path in SKILLS:
            text = path.read_text(encoding="utf-8")
            self.assertIn("GB_PREVIEW_MAX_SECONDS", text)
            self.assertIn("10 s per preview", text)
            self.assertIn("one `preview` per call", text)

    def test_the_skill_locates_the_contact_sheet_in_the_manifest_too(self):
        for path in SKILLS:
            text = path.read_text(encoding="utf-8")
            self.assertIn("files.contact_sheet", text)
            self.assertIn("preview.contact_sheet_path", text)
            self.assertIn("relative to `brolls/`", text)


class PreviewFilesOnEveryBranchTests(unittest.TestCase):
    """Every route of `preview` returns `files` with an absolute path; none stays silent."""

    def test_the_scan_branch_carries_the_other_artifacts_too(self):

        class FakeLedger:
            root = Path("/tmp/project/brolls")

        item = {"preview": {"contact_sheet_path": "previews/a.jpg", "poster_path": None, "gif_path": None}}
        files = preview_files(FakeLedger(), item)
        self.assertEqual({"contact_sheet", "poster", "gif", "review"}, set(files))
        sheet = Path(files["contact_sheet"])
        # Compare by parts: on Windows the resolved path uses `\`.
        self.assertEqual(sheet.parts[-3:], ("brolls", "previews", "a.jpg"))
        self.assertTrue(sheet.is_absolute())
        self.assertIsNone(files["poster"])

    def test_providers_reference_locates_the_contact_sheet_in_both_shapes(self):
        body = (ROOT / "references/providers.md").read_text(encoding="utf-8")
        self.assertIn("`contact_sheet`", body)
        self.assertIn("preview.contact_sheet_path", body)
        self.assertIn("relative to `brolls/`", body)
        self.assertIn("`--reference-only`, `--scan`", body)

    def test_providers_reference_says_one_preview_per_call(self):
        body = (ROOT / "references/providers.md").read_text(encoding="utf-8")
        self.assertIn("One `preview` per call", body)
        self.assertIn("the tool's time limit", body)

    def test_providers_reference_covers_consent_banners_before_capture(self):
        body = (ROOT / "references/providers.md").read_text(encoding="utf-8")
        self.assertIn("Cookie notice before you capture", body)
        self.assertIn("most privacy-preserving", body)
        self.assertIn("Reject all", body)
        self.assertIn("there is no code in the skill that dismisses a banner on its own", body)

    def test_providers_reference_covers_the_desktop_app_screen(self):
        body = (ROOT / "references/providers.md").read_text(encoding="utf-8")
        self.assertIn("Screen of a desktop app", body)
        self.assertIn("screenshot of their computer", body)
        self.assertIn("tutorial or demo on YouTube", body)
        self.assertIn("recreate the interface from memory", body)


if __name__ == "__main__":
    unittest.main()
