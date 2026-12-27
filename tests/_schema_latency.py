"""Cost of validating on read: the helper that the tests of each family reuse.

A read validates the document against the schema with the stdlib validator (pure Python). A large manifest
or queue must not become slow because of that: `assert_validates_within` measures the best of a few samples
(a real regression is slow in all of them) and `large_document` builds the large document from a sample item.
"""

import copy
import unittest

import _paths  # noqa: F401  (import side effect: puts scripts/ on sys.path)  # pylint: disable=unused-import
import _timing

# isort: split
from getbrolls.sdk import jsonschema

# Wide margin: the test asks "can this validate fast", not "was it fast once".
DEFAULT_LIMIT_S = 3.0
DEFAULT_ITEMS = 5000


def large_document(template: dict, items_key: str, item: dict, count: int = DEFAULT_ITEMS) -> dict:
    """Copy of `template` with `count` copies of `item` in `items_key` (a list)."""
    doc = copy.deepcopy(template)
    doc[items_key] = [copy.deepcopy(item) for _ in range(count)]
    return doc


def assert_validates_within(
    case: unittest.TestCase, doc: object, schema: dict, limit_s: float = DEFAULT_LIMIT_S
) -> float:
    """Fail when validating `doc` against `schema` goes over `limit_s` in every sample or finds a problem.

    Returns the best time, for the caller's test to record or compare."""
    best, problems = _timing.best_of(lambda: jsonschema.errors(doc, schema), limit_s)
    case.assertEqual([], problems)
    case.assertLess(best, limit_s, f"validating {len(str(doc))} characters took {best:.2f}s (limit {limit_s}s)")
    return best
