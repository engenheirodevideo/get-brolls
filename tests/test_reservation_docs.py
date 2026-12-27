"""The docs say what this version only names: reserved ids, fields, directives and contributions."""

import unittest

import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT

from getbrolls.roteiro import RESERVED_DIRECTIVES
from getbrolls.sdk.contracts import RESERVED_IDS

GUIDE = (ROOT / "docs" / "GUIDE.md").read_text(encoding="utf-8")
SDK = (ROOT / "docs" / "SDK.md").read_text(encoding="utf-8")
ROTEIRO = (ROOT / "references" / "roteiro.md").read_text(encoding="utf-8")


class ReservationDocsTests(unittest.TestCase):
    def test_guide_names_brolls_as_the_state_folder(self):
        self.assertIn("`brolls/` is the state folder of getbrolls in the project", GUIDE)

    def test_roteiro_reference_covers_frontmatter_and_reserved_directives(self):
        for fragment in ("`cliente`", "`estilo`", "slug", "`tags`", "ignored", "reserved"):
            self.assertIn(fragment, ROTEIRO)
        for name in RESERVED_DIRECTIVES:
            self.assertIn(f"[{name}:", ROTEIRO)
        self.assertIn("getbrolls-plan.json", ROTEIRO)

    def test_sdk_lists_reserved_contributions_ids_and_plan_fields(self):
        from getbrolls.sdk import manifest  # pylint: disable=import-outside-toplevel  # only this test

        for kind in (*manifest.CONTRIBUTION_KINDS, *manifest.RETIRED_KINDS):
            self.assertIn(f"`{kind}`", SDK)
        for ident in RESERVED_IDS:
            self.assertIn(f"`{ident}`", SDK)
        for field in ("projeto_id", "cliente", "estilo", "fps", "canvas", '"client"'):
            self.assertIn(field, SDK)
        # `ref` and "direction" are common in English prose: the sentence about the plan has to name both fields.
        self.assertRegex(SDK, r"Each layer has `ref` [^.]*`null`[^.]*each scene has `direction` [^.]*`\[\]`")
        self.assertIn("getbrolls-plan.json", SDK)


if __name__ == "__main__":
    unittest.main()
