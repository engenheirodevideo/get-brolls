"""On Windows the log module loads without `fcntl` (the rotation of the project log does not use `flock`).

The test loads a copy of `getbrolls.logs` with `sys.platform` replaced; the module in use stays intact.
"""

import importlib.util
import logging
import sys
import unittest
from unittest.mock import patch

import _isolation  # noqa: F401  (import effect: sets GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import logs


def _load_copy(platform):
    """A new copy of `getbrolls.logs`, executed as if `sys.platform` were `platform`."""
    spec = importlib.util.spec_from_file_location("getbrolls._logs_platform_copy", logs.__file__)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    with patch.object(sys, "platform", platform):
        spec.loader.exec_module(module)
    return module


@unittest.skipIf(sys.platform == "win32", "on Windows the module in use already loads without fcntl")
class WithoutFcntlTests(unittest.TestCase):
    def setUp(self):
        root = logging.getLogger("getbrolls")
        handlers = list(root.handlers)
        self.addCleanup(setattr, root, "handlers", handlers)

    def test_on_windows_the_module_loads_with_no_fcntl(self):
        copy = _load_copy("win32")
        self.assertIsNone(copy.fcntl)
        self.assertIsNotNone(logs.fcntl, "the copy must not touch the module in use")

    def test_elsewhere_the_module_keeps_fcntl(self):
        self.assertIsNotNone(_load_copy("linux").fcntl)


if __name__ == "__main__":
    unittest.main()
