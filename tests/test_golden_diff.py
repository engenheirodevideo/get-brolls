"""The difference between two golden recordings and its classification by the closed list, with synthetic records."""

import unittest

import _golden_diff


def _record(exit_code=0, stdout=None, stderr=None, files=None, appends=None):
    return {
        "case": "x",
        "argv": [],
        "exit": exit_code,
        "stdout": stdout,
        "stderr": stderr,
        "files": files or {},
        "appends": appends or {},
    }


OLD = {
    "fluxo/a": _record(2, stderr={"json": {"error": "e", "hint": "h", "traceback": "<TRACEBACK>"}}),
    "fluxo/b": _record(0, stdout={"json": {"summary": {"line": "x"}}}, files={"work/p/R.md": {"lines": ["one"]}}),
}
NEW = {
    "fluxo/a": _record(1, stderr={"json": {"error": "e", "error_code": "INVALID_DATA"}}),
    "fluxo/b": _record(0, stdout={"json": {"summary": {"line": "y"}}}, files={"work/p/R.md": {"lines": ["two"]}}),
}
ACCEPTED = {
    "items": [
        {
            "id": "exits",
            "list": "exits",
            "accepted_at": "2026-10-05",
            "match": [{"case": "*", "where": "exit", "old": 2, "new": 1}],
        },
        {
            "id": "hint",
            "list": "hint",
            "accepted_at": "2026-10-05",
            "match": [{"case": "*", "where": "stderr/json/hint", "kind": "removed"}],
        },
        {
            "id": "unused",
            "list": "addition",
            "accepted_at": "yesterday",
            "match": [{"case": "fluxo/z", "where": "exit"}],
        },
    ]
}


class DiffTests(unittest.TestCase):
    def test_finds_added_removed_and_changed_leaves(self):
        found = {(item["case"], item["where"], item["kind"]) for item in _golden_diff.diff(OLD, NEW)}
        self.assertEqual(
            {
                ("fluxo/a", "exit", "changed"),
                ("fluxo/a", "stderr/json/hint", "removed"),
                ("fluxo/a", "stderr/json/traceback", "removed"),
                ("fluxo/a", "stderr/json/error_code", "added"),
                ("fluxo/b", "stdout/json/summary/line", "changed"),
                ("fluxo/b", "files/work/p/R.md", "changed"),
            },
            found,
        )

    def test_a_case_present_on_one_side_only_is_a_difference(self):
        found = _golden_diff.diff({"fluxo/a": OLD["fluxo/a"]}, {})
        self.assertEqual([{"case": "fluxo/a", "where": "case", "kind": "removed"}], found)

    def test_identical_recordings_have_no_difference(self):
        self.assertEqual([], _golden_diff.diff(OLD, OLD))

    def test_a_jsonl_diary_line_is_compared_key_by_key(self):
        before = '{"status": "success", "warnings": []}'
        after = '{"status": "error", "recovered": false, "warnings": []}'
        old = {"fluxo/a": _record(appends={"p/diagnostics.jsonl": [before]})}
        new = {"fluxo/a": _record(appends={"p/diagnostics.jsonl": [after]})}
        found = {(item["where"], item["kind"], item.get("new")) for item in _golden_diff.diff(old, new)}
        self.assertEqual(
            {
                ("appends/p/diagnostics.jsonl/0/status", "changed", "error"),
                ("appends/p/diagnostics.jsonl/0/recovered", "added", False),
            },
            found,
        )

    def test_a_log_and_a_line_that_is_not_json_stay_whole(self):
        old = {"fluxo/a": _record(appends={"p/getbrolls.log": ["a"], "p/x.jsonl": ["{broken"]})}
        new = {"fluxo/a": _record(appends={"p/getbrolls.log": ["b"], "p/x.jsonl": ["{broken!"]})}
        found = {(item["where"], item["kind"]) for item in _golden_diff.diff(old, new)}
        self.assertEqual({("appends/p/getbrolls.log", "changed"), ("appends/p/x.jsonl/0", "changed")}, found)


class ClassifyTests(unittest.TestCase):
    def test_first_rule_takes_the_difference_and_the_rest_is_loose(self):
        taken, loose, stale = _golden_diff.classify(_golden_diff.diff(OLD, NEW), ACCEPTED)
        self.assertEqual([("fluxo/a", "exit")], [(item["case"], item["where"]) for item in taken["exits"]])
        self.assertEqual(["stderr/json/hint"], [item["where"] for item in taken["hint"]])
        self.assertEqual(["unused"], stale)
        self.assertEqual(
            {"stderr/json/traceback", "stderr/json/error_code", "stdout/json/summary/line", "files/work/p/R.md"},
            {item["where"] for item in loose},
        )

    def test_a_rule_may_name_a_list_of_cases(self):
        rule = {"case": ["fluxo/b", "fluxo/c"], "where": "exit"}
        self.assertTrue(_golden_diff._matches(rule, {"case": "fluxo/b", "where": "exit", "kind": "changed"}))
        self.assertFalse(_golden_diff._matches(rule, {"case": "fluxo/a", "where": "exit", "kind": "changed"}))

    def test_old_and_new_values_must_match_when_the_rule_names_them(self):
        other = {"items": [{**ACCEPTED["items"][0], "match": [{"case": "*", "where": "exit", "old": 2, "new": 4}]}]}
        _, loose, stale = _golden_diff.classify(_golden_diff.diff(OLD, NEW), other)
        self.assertIn("exit", {item["where"] for item in loose})
        self.assertEqual(["exits"], stale)


class DriftTests(unittest.TestCase):
    def test_an_item_pins_the_differences_it_takes(self):
        taken, _, _ = _golden_diff.classify(_golden_diff.diff(OLD, NEW), ACCEPTED)
        pinned = {
            "items": [
                {**entry, "differences_sha256": _golden_diff.digest(taken[entry["id"]])} for entry in ACCEPTED["items"]
            ]
        }
        self.assertEqual([], _golden_diff.drifted(taken, pinned))
        self.assertEqual(["exits", "hint", "unused"], _golden_diff.drifted(taken, ACCEPTED))

    def test_another_value_in_the_same_place_moves_the_digest(self):
        found = _golden_diff.diff(OLD, NEW)
        other = _golden_diff.diff(OLD, {**NEW, "fluxo/a": {**NEW["fluxo/a"], "exit": 1, "stderr": {"json": {}}}})
        self.assertEqual(_golden_diff.digest(found), _golden_diff.digest(list(reversed(found))))
        self.assertNotEqual(_golden_diff.digest(found), _golden_diff.digest(other))


class ProblemsTests(unittest.TestCase):
    def test_needs_closed_list_and_date(self):
        found = _golden_diff.problems(ACCEPTED)
        self.assertEqual(["unused: `accepted_at` is not a YYYY-MM-DD date: 'yesterday'"], found)

    def test_an_undated_item_is_listed_apart_and_a_missing_field_is_refused(self):
        undated = {"items": [{**ACCEPTED["items"][0], "accepted_at": None}]}
        self.assertEqual([], _golden_diff.problems(undated))
        self.assertEqual(["exits"], _golden_diff.undated(undated))
        self.assertEqual([], _golden_diff.undated({"items": [ACCEPTED["items"][0]]}))
        missing = {"items": [{key: value for key, value in ACCEPTED["items"][0].items() if key != "accepted_at"}]}
        self.assertEqual(["exits: the field `accepted_at` is missing"], _golden_diff.problems(missing))
        self.assertEqual(["exits"], _golden_diff.undated(missing))

    def test_a_list_name_outside_the_closed_list_is_refused(self):
        bad = {"items": [{**ACCEPTED["items"][0], "list": "made-up"}]}
        self.assertEqual(["exits: list 'made-up' does not exist"], _golden_diff.problems(bad))


class ReportTests(unittest.TestCase):
    def test_report_lists_the_closed_list_then_the_loose_groups(self):
        text = _golden_diff.report(_golden_diff.diff(OLD, NEW), ACCEPTED, {"base": "test tree"})
        self.assertIn("- base: test tree", text)
        self.assertIn("### exits: Exit codes and error_code", text)
        self.assertIn("## Outside the list", text)
        self.assertIn("`stderr/json/traceback` (removed, 1 case(s))", text)
        self.assertIn("```diff", text)
        self.assertIn("## Rules without a difference", text)
        self.assertIn("## Items whose sha changed", text)


if __name__ == "__main__":
    unittest.main()
