"""The refusal of `fetch` without recorded rights names the three routes of `permit`.

L-10: the message said only "permit --evidence", so a person with a preset for the source
(`--preset nasa`) or with a declaration of their own (`--declared-by`) never learned about those routes.
"""

import unittest

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls.models import approve, candidate, require_fetch, set_segment


class FetchNamesEveryPermitRoute(unittest.TestCase):
    def test_the_refusal_lists_evidence_preset_and_declaration(self):
        item = candidate("nasa", "abc", "Approved without rights")
        set_segment(item, 0, 2)
        approve(item, "reviewer")
        with self.assertRaises(ValueError) as caught:
            require_fetch(item)
        message = str(caught.exception)
        for route in ("--evidence", "--preset", "--declared-by"):
            self.assertIn(route, message)


if __name__ == "__main__":
    unittest.main()
