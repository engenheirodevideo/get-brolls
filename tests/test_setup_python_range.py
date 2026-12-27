"""`setup` refuses a Python outside 3.11–3.14 before it touches the runtime."""

import unittest
from unittest.mock import patch

# The skill's personal folder goes to a temp dir: no test touches ~/.getbrolls.
import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from test_setup_install import _Setup

from getbrolls import _paths, bootstrap, doctor, readiness
from getbrolls.errors import UsageError

COMMAND = "uv tool install --reinstall --python 3.13 getbrolls"


def _version(major, minor):
    return (major, minor, 0, "final", 0)


class PythonRangeTests(_Setup):
    def refused(self, major, minor):
        with patch.object(bootstrap.sys, "version_info", _version(major, minor)), self.assertRaises(UsageError) as cm:
            self.install()
        return str(cm.exception)

    def test_an_interpreter_above_the_supported_range_is_refused_before_anything_runs(self):
        for minor in (15, 16):
            with self.subTest(minor=minor):
                message = self.refused(3, minor)
                self.assertIn(f"3.{minor}", message)
                self.assertIn("3.11", message)
                self.assertIn("3.14", message)
                self.assertIn(COMMAND, message)
                self.assertEqual([], self.runner.labels())
                self.assertFalse(self.home.exists())

    def test_an_interpreter_below_the_supported_range_is_refused_too(self):
        self.assertIn(COMMAND, self.refused(3, 10))
        self.assertEqual([], self.runner.labels())

    def test_in_a_clone_or_a_plugin_the_advice_is_the_python_of_the_path(self):
        """A reinstall makes another copy of the command; the plugin goes on with the same `python3`."""
        with patch.object(_paths, "origin", return_value="checkout"):
            message = self.refused(3, 15)
        self.assertNotIn(COMMAND, message)
        self.assertIn("first on the PATH", message)
        self.assertIn("uv python install 3.13 --default", message)

    def test_the_command_in_the_message_is_the_reinstall_command_of_the_package(self):
        self.assertEqual(COMMAND, _paths.REINSTALL_COMMAND)

    def test_check_and_doctor_do_not_call_that_python_ready(self):
        """Nothing else can be built before this item, so it comes first in both."""
        for origin, command in (("package", COMMAND), ("checkout", "uv python install 3.13 --default")):
            with (
                self.subTest(origin=origin),
                patch.object(_paths, "origin", return_value=origin),
                patch.object(readiness.sys, "version_info", _version(3, 15)),
            ):
                checked = bootstrap.check()
                found = readiness.python_problem()
            step = checked["steps"][0]
            self.assertEqual(("python", False, [command]), (step["id"], step["ok"], step["commands"]))
            self.assertIn("3.15", step["note"])
            self.assertEqual("python", checked["summary"]["missing"][0])
            self.assertFalse(checked["ready"])
            self.assertEqual({"item": "python", "fix": command, "note": step["note"]}, found)

    def test_a_python_in_the_range_is_not_an_item(self):
        for minor in (11, 12, 13, 14):
            with self.subTest(minor=minor), patch.object(readiness.sys, "version_info", _version(3, minor)):
                self.assertIsNone(readiness.python_problem())
        self.assertNotIn("python", [step["id"] for step in bootstrap.check()["steps"]])

    def test_doctor_puts_it_first(self):
        row = {"item": "python", "fix": COMMAND, "note": "out of range"}
        with patch.object(doctor, "python_problem", return_value=row):
            result = doctor._doctor_report({}, {}, False)
        self.assertEqual(row, result["summary"]["missing"][0])
        self.assertEqual(COMMAND, result["summary"]["do"])
        self.assertFalse(result["ready"])


if __name__ == "__main__":
    unittest.main()
