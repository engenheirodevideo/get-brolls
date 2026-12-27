"""Network proof, opt-in: `inspect` comes back with real lines from a real source.

The ordinary suite uses a stand-in for yt-dlp, and a stand-in that was too generous is exactly what
hid the bug of `--dump-single-json` implying `--simulate`: no `.vtt` reached the disk
and `inspect` returned zero cues in every blind round. This file only runs
with `GB_EVAL_NETWORK=1`, because it asks YouTube for the real video.
"""

import os
import tempfile
import unittest
from pathlib import Path

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import inspecting, providers, social
from getbrolls.commands import scan_candidate
from getbrolls.config import settings
from getbrolls.ledger import Ledger

# 95 s, automatic captions in Portuguese, about the electricity bill (the query below).
URL = "https://www.youtube.com/watch?v=AV8Rv74TPGE"
QUERY = "conta de luz"


@unittest.skipUnless(os.environ.get("GB_EVAL_NETWORK") == "1", "network: set GB_EVAL_NETWORK=1")
class InspectOverTheNetworkTests(unittest.TestCase):
    def test_a_real_youtube_source_comes_back_with_cues_and_a_window_with_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            probe = social.probe_remote(URL, cache=Path(tmp) / ".getbrolls-sources")
        cues = (probe["subtitles"].get("pt") or {}).get("cues") or []
        self.assertGreaterEqual(len(cues), 1, f"no line was read; languages: {probe['subtitle_langs']}")
        self.assertTrue(probe["duration_s"])
        windows = inspecting.candidate_windows(probe, QUERY, 3)
        with_text = [w for w in windows if (w.get("text") or "").strip()]
        self.assertGreaterEqual(len(with_text), 1, f"windows without text: {windows}")


@unittest.skipUnless(os.environ.get("GB_EVAL_NETWORK") == "1", "network: set GB_EVAL_NETWORK=1")
class ScanOverTheNetworkTests(unittest.TestCase):
    """`preview --scan` on a real source: the grid covers the whole video, from 0 to the end.

    The stand-in for yt-dlp does not download media, so the scan is only proven here: what
    can go wrong is precisely that the working media does not start at zero or comes out
    shorter than the source announced, and then the labels point to times that do not
    exist in the video.
    """

    DURATION_S = 95

    def test_the_grid_covers_the_whole_source_with_labels_inside_the_span(self):

        with tempfile.TemporaryDirectory() as tmp:
            ledger = Ledger(tmp)
            # Through the real `resolve`: it is what writes the acquisition route of the source.
            c = ledger.add(providers.resolve(URL))
            ledger.save("fixture", c)
            scan_candidate(ledger, c, settings())
            scan = Ledger(tmp).get(c["id"])["scan"]
            self.assertTrue((Path(tmp) / "brolls" / scan["scan_path"]).is_file())

        self.assertEqual(0, scan["start_s"])
        self.assertAlmostEqual(self.DURATION_S, scan["end_s"], delta=2)
        self.assertAlmostEqual(self.DURATION_S, scan["duration_s"], delta=2)
        # Short video: nothing was cut by the scan limit.
        self.assertFalse(scan["capped"])
        # The grid has one cell per label, and no label falls outside the range.
        self.assertEqual(scan["frames"], len(scan["frame_times_s"]))
        self.assertEqual(12, scan["frames"])
        for time_s in scan["frame_times_s"]:
            self.assertGreaterEqual(time_s, scan["start_s"])
            self.assertLess(time_s, scan["end_s"])
        self.assertEqual(sorted(scan["frame_times_s"]), scan["frame_times_s"])


if __name__ == "__main__":
    unittest.main()
