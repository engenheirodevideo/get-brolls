"""The three ways in which `deliver` puts a clip in `entrega/`, for the tests that hold in each of them."""

import contextlib
import errno
import os
from unittest.mock import patch

from _symlink import CAN_SYMLINK

HARDLINK, COPY, SYMLINK = "hardlink", "copy", "symlink"
# Without the privilege to create a symbolic link (Windows), `deliver` has the other two.
MODES = (HARDLINK, COPY, *([SYMLINK] if CAN_SYMLINK else []))


@contextlib.contextmanager
def delivery_mode(name):
    """`deliver` uses `name`: `GB_DELIVERY_COPY` gives copies, and a disk without hardlinks gives symbolic links."""
    if name == COPY:
        with patch.dict(os.environ, {"GB_DELIVERY_COPY": "1"}):
            yield
    elif name == SYMLINK:
        with patch.object(os, "link", side_effect=OSError(errno.ENOTSUP, "Operation not supported")):
            yield
    else:
        yield
