"""`setup` recusa um Python fora de 3.11–3.14 antes de tocar no runtime."""

import unittest
from unittest.mock import patch

# A pasta pessoal da skill vai para um temporário: nenhum teste toca ~/.getbrolls.
import _isolation  # noqa: F401  (efeito de import: define GB_HOME)  # pylint: disable=unused-import
from test_setup_install import _Setup

from getbrolls import _paths, bootstrap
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

    def test_the_command_in_the_message_is_the_reinstall_command_of_the_package(self):
        self.assertEqual(COMMAND, _paths.REINSTALL_COMMAND)


if __name__ == "__main__":
    unittest.main()
