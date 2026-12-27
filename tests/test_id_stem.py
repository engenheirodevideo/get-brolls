"""Characterization of `id_stem`: pins the helper against literal digests
computed from the current inline expression (`hashlib.sha256(candidate_id
.encode()).hexdigest()[:16]`), so that extracting the helper never makes the
stem drift. The stem becomes a file name on the user's disk; any
change here invalidates an existing cache.
"""

import unittest

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls.models import id_stem

KNOWN_DIGESTS = {
    "youtube:abc123": "55d06e3305b71a49",
    "pexels:42": "b77684504182e336",
    "example:zzz-999": "5621926fee9e567f",
}


class TestIdStem(unittest.TestCase):
    def test_pins_known_digests(self):
        for candidate_id, expected in KNOWN_DIGESTS.items():
            self.assertEqual(id_stem(candidate_id), expected)

    def test_length_and_type(self):
        stem = id_stem("provider:source")
        self.assertIsInstance(stem, str)
        self.assertEqual(len(stem), 16)


if __name__ == "__main__":
    unittest.main()
