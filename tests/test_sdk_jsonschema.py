"""Stdlib validator of the JSON Schema subset that the SDK uses."""

import json
import unittest

import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT
from _timing import best_of

from getbrolls.sdk.jsonschema import SchemaError, check_schema, ends_of_text, errors, validate

PERSON = {
    "type": "object",
    "required": ["name"],
    "additionalProperties": False,
    "properties": {
        "name": {"type": "string", "minLength": 1, "maxLength": 10, "pattern": "^[a-z]+$"},
        "age": {"type": ["integer", "null"], "minimum": 0, "maximum": 150},
        "tags": {"type": "array", "items": {"enum": ["a", "b"]}, "uniqueItems": True, "maxItems": 2},
        "kind": {"const": 1},
    },
}


class SubsetTests(unittest.TestCase):
    def test_valid_value_has_no_errors(self):
        self.assertEqual([], errors({"name": "reviewer", "age": None, "tags": ["a"], "kind": 1}, PERSON))

    def test_each_keyword_reports_its_path(self):
        found = errors({"name": "Reviewer1", "age": -1, "tags": ["a", "a", "c"], "kind": 2, "x": 1}, PERSON)
        joined = " | ".join(found)
        for fragment in ("$.name", "$.age", "$.tags", "$.kind", "$.x: field not defined"):
            self.assertIn(fragment, joined)

    def test_required_field(self):
        self.assertIn("$.name: required", errors({}, PERSON))

    def test_bool_is_not_integer_and_enum_is_type_strict(self):
        self.assertTrue(errors({"name": "a", "age": True}, PERSON))
        self.assertTrue(errors(True, {"enum": [1]}))
        self.assertTrue(errors(1.0, {"const": 1}))

    def test_additional_properties_schema_validates_extra_keys(self):
        schema = {"type": "object", "additionalProperties": {"type": "string"}}
        self.assertEqual([], errors({"a": "x"}, schema))
        self.assertTrue(errors({"a": 1}, schema))

    def test_validate_raises_value_error_with_label(self):
        with self.assertRaises(ValueError) as caught:
            validate({}, PERSON, label="Person")
        self.assertIn("Person does not match the schema", str(caught.exception))

    def test_check_schema_refuses_keywords_outside_subset(self):
        check_schema(PERSON)
        with self.assertRaises(SchemaError) as caught:
            check_schema({"type": "object", "properties": {"a": {"oneOf": []}}})
        self.assertIn("oneOf", str(caught.exception))
        self.assertIn("#/properties/a", str(caught.exception))

    # At least one text that each `pattern` of the packaged schemas accepts.
    SAMPLES = (
        *("0" * 16, "0" * 40, "0" * 64, "abc", "ab1", "a-b", "a_b", "1.2.3", "001", "s01", "c01", "AB_C", "A1", "MIT"),
        *("2026-01-02T03:04:05Z", "00000000-0000-0000-0000-000000000000", "1/2", ".mp4", "[x]", "a.py", "a/b", "."),
        *("assets/seal.png", "assets/brand/seal.png", "cat:getbrolls/recipe/", "cat:getbrolls/recipe/a.b@1"),
        *("m_" + "0" * 10, "exports/example/001", "https://example.org/a.git"),
    )

    def test_the_end_of_a_pattern_is_the_end_of_the_text(self):
        """In Python, `$` also matches before a final line break; in JSON Schema it does not."""

        def patterns(node):
            if isinstance(node, dict) and isinstance(node.get("pattern"), str):
                yield node["pattern"]
            for child in node.values() if isinstance(node, dict) else node if isinstance(node, list) else ():
                yield from patterns(child)

        found = set()
        for path in (ROOT / "schemas").rglob("*.json"):
            found.update(patterns(json.loads(path.read_text(encoding="utf-8"))))
        self.assertGreater(len(found), 30)
        for pattern in sorted(found):
            with self.subTest(pattern=pattern):
                accepted = [text for text in self.SAMPLES if not errors(text, {"pattern": pattern})]
                self.assertTrue(accepted)
                # Only a pattern with no end, or one that takes any character in a name, accepts the break.
                ends = pattern.endswith(("$", r"(?![\s\S])"))
                takes_a_break = not ends or pattern.endswith(("[^\\\\:]*$", "[^/\\\\:]+$"))
                with_a_break = [text for text in accepted if not errors(text + "\n", {"pattern": pattern})]
                self.assertEqual(takes_a_break, bool(with_a_break), with_a_break)

    def test_a_dollar_is_an_end_only_outside_a_class_and_an_escape(self):
        for pattern, accepted, refused in (
            (r"^[$]\$$", "$$", "$$\n"),
            (r"^[^]$]$", "a", "a\n"),
            (r"^(a$|b)", "a", "a\n"),
        ):
            with self.subTest(pattern=pattern):
                self.assertEqual([], errors(accepted, {"pattern": pattern}))
                self.assertTrue(errors(refused, {"pattern": pattern}))

    def test_the_field_with_the_line_break_is_named(self):
        with self.assertRaises(ValueError) as caught:
            validate({"name": "reviewer\n"}, PERSON, label="Person")
        self.assertIn("$.name: does not match the pattern", str(caught.exception))

    def test_a_long_pattern_is_read_in_linear_time(self):
        """A class that never closes is read once: twice the pattern takes about twice the time."""
        for head, part in (("", "["), ("[", "\\]"), ("", "[^"), ("", "\\["), ("", "[a]$"), ("[", "a")):
            with self.subTest(head=head, part=part):
                elapsed, _ = best_of(lambda text=head + part * 100_000: ends_of_text(text), 1.0)
                self.assertLess(elapsed, 1.0)
        self.assertEqual((r"[$]\Z", "[$"), (ends_of_text("[$]$"), ends_of_text("[$")))

    def test_core_schemas_use_only_the_subset(self):

        for name in ("brief.schema.json", "candidate.schema.json"):
            check_schema(json.loads((ROOT / "schemas" / name).read_text(encoding="utf-8")))


if __name__ == "__main__":
    unittest.main()
