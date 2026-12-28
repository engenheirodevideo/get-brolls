"""Declaration of responsibility given in the chat, without editing RULES.md by hand."""

import shlex
import tempfile
import unittest

# The skill's personal folder goes to a temporary one: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _cli import run_cli
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import guidance
from getbrolls.cli_parser import TO_FILL_IN, build_parser
from getbrolls.ledger import Ledger
from getbrolls.models import candidate, set_segment

TEXT = "I recorded this material and I take responsibility for its use."


def fixture(root):
    ledger = Ledger(root)
    c = candidate("local", "a", "Shot")
    set_segment(c, 0, 1)
    ledger.add(c)
    ledger.save("fixture")
    return c["id"]


class PermitDeclarationTests(unittest.TestCase):
    def test_declaration_from_chat_records_person_channel_and_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            ident = fixture(tmp)
            result = run_cli(
                "permit",
                "--candidate",
                ident,
                "--declared-by",
                "reviewer team",
                "--declaration-text",
                TEXT,
                "--project",
                tmp,
            )
            rights = result["rights"]
            self.assertEqual("permitted", rights["status"])
            self.assertEqual("user_declaration", rights["basis"])
            self.assertEqual("reviewer team", rights["responsible_person"])
            self.assertEqual("chat", rights["declaration_channel"])
            self.assertEqual(1, len(rights["evidence"]))
            self.assertIn("reviewer team", rights["evidence"][0])
            self.assertIn(TEXT, rights["evidence"][0])

    def test_declaration_requires_real_name_and_real_text(self):
        with tempfile.TemporaryDirectory() as tmp:
            ident = fixture(tmp)
            base = ["permit", "--candidate", ident, "--project", tmp]
            error = run_cli(
                *base,
                "--declared-by",
                "usuário",
                "--declaration-text",
                TEXT,
                expect=1,
            )
            self.assertIn("name", error["error"].lower())
            short = run_cli(
                *base,
                "--declared-by",
                "reviewer team",
                "--declaration-text",
                "too short",
                expect=1,
            )
            self.assertIn("20", short["error"])
            alone = run_cli(*base, "--declared-by", "reviewer team", expect=1)
            self.assertIn("--declaration-text", alone["error"])

    def test_generic_single_word_names_are_refused_by_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            ident = fixture(tmp)
            base = ["permit", "--candidate", ident, "--project", tmp, "--declaration-text", TEXT]
            for generic in ("eu", "user", "cliente", "usuário", "usuario", "me", "admin", "Admin"):
                refused = run_cli(*base, "--declared-by", generic, expect=1)
                self.assertIn("--declared-by", refused["error"])
                self.assertIn("does not identify anyone", refused["error"])

    def test_one_word_is_refused_even_when_it_is_a_real_name(self):
        with tempfile.TemporaryDirectory() as tmp:
            ident = fixture(tmp)
            refused = run_cli(
                "permit",
                "--candidate",
                ident,
                "--project",
                tmp,
                "--declaration-text",
                TEXT,
                "--declared-by",
                "reviewer",
                expect=1,
            )
            self.assertIn("two words", refused["error"])

    def test_name_plus_surname_or_initial_is_accepted_and_teste_still_passes(self):
        for name in ("reviewer team", "Reviewer R.", "reviewer teste"):
            with tempfile.TemporaryDirectory() as tmp:
                ident = fixture(tmp)
                result = run_cli(
                    "permit",
                    "--candidate",
                    ident,
                    "--project",
                    tmp,
                    "--declaration-text",
                    TEXT,
                    "--declared-by",
                    name,
                )
                self.assertEqual("user_declaration", result["rights"]["basis"])
                self.assertEqual(name, result["rights"]["responsible_person"])

    def test_two_routes_in_one_permit_are_refused_and_nothing_is_recorded(self):
        """The declaration won in silence, and the conditions given together with it were lost."""
        chat = ("--declared-by", "reviewer team", "--declaration-text", TEXT)
        conditions = "Attribution required for publication"
        with tempfile.TemporaryDirectory() as tmp:
            ident = fixture(tmp)
            base = ["permit", "--candidate", ident, "--project", tmp]
            for mixed, named in (
                ((*chat, "--evidence", conditions), "--evidence"),
                ((*chat, "--evidence", ""), "--evidence"),
                (("--declared-by", "", "--evidence", conditions), "--evidence"),
                ((*chat, "--declaration"), "--declaration"),
            ):
                with self.subTest(mixed=mixed):
                    refused = run_cli(*base, *mixed, expect=1)
                    self.assertIn(named, refused["error"])
                    self.assertIn("nothing was recorded", refused["error"])
                    rights = Ledger(tmp).get(ident)["rights"]
                    self.assertEqual(("unknown", []), (rights["status"], rights["evidence"]))
            # One after the other, both stay, which is what the message says to do.
            run_cli(*base, "--evidence", conditions)
            evidence = run_cli(*base, *chat)["rights"]["evidence"]
            self.assertEqual(2, len(evidence))
            self.assertIn(conditions, evidence[0])
            self.assertIn(TEXT, evidence[1])

    def test_a_place_to_fill_in_is_not_recorded_as_what_the_person_said(self):
        with tempfile.TemporaryDirectory() as tmp:
            ident = fixture(tmp)
            shot = ("--candidate", ident, "--project", tmp)
            for flag, args in (
                ("--evidence", ("permit", *shot, "--evidence", "REAL_EVIDENCE")),
                ("--by", ("approve", *shot, "--by", "NAME", "--statement", "Approved, thanks")),
                ("--statement", ("approve", *shot, "--by", "reviewer", "--statement", "THEIR EXACT WORDS")),
                ("--by", ("import-review", "--project", tmp, "--by", "YOUR NAME")),
                ("--query", ("search", "--project", tmp, "--query", "SEARCH_TERMS")),
            ):
                with self.subTest(args=args):
                    self.assertIn(f"argument {flag}: ", run_cli(*args, expect=2)["error"])
            c = Ledger(tmp).get(ident)
            self.assertEqual(("unknown", "pending"), (c["rights"]["status"], c["approval"]["status"]))

    def test_every_place_to_fill_in_of_the_next_steps_is_known(self):
        # `resolve` refuses `PUBLIC_URL` as it refuses any other address that is not one.
        runs_as_it_is = ("PUBLIC_URL", "NARRATION_OR_TARGET")
        for step, template in guidance.TEMPLATES.items():
            argv = shlex.split(template.format(project="folder", candidate="id", **guidance.PLACES))
            args = vars(build_parser().parse_args(argv))
            for dest, value in args.items():
                if isinstance(value, str) and value.isupper() and value not in runs_as_it_is:
                    with self.subTest(step=step, dest=dest):
                        self.assertIn(value, TO_FILL_IN[dest])

    def test_without_new_flags_permit_keeps_current_behaviour(self):
        with tempfile.TemporaryDirectory() as tmp:
            ident = fixture(tmp)
            base = ["permit", "--candidate", ident, "--project", tmp]
            result = run_cli(*base, "--evidence", "Material made for this test")
            self.assertEqual("per_item_evidence", result["rights"]["basis"])
            self.assertIsNone(result["rights"].get("declaration_channel"))
            nothing = run_cli(*base, expect=1)
            self.assertIn("--evidence", nothing["error"])
            declaration = run_cli(*base, "--declaration", expect=1)
            self.assertIn("RULES.md", declaration["error"])


if __name__ == "__main__":
    unittest.main()
