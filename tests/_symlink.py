"""Symbolic link: a real probe, once per run, in place of "Windows does not create one".

On Windows `os.symlink` asks for the privilege to create a link (or for developer mode); the CI runner has it and a
developer's machine may not. A test that needs a link runs where the link can be created and skips, with the right
reason, where it cannot. The probe creates a link to a folder and a link to a file in a temporary folder and checks
that the file link resolves; the result holds for the whole process.
"""

import tempfile
import unittest
from pathlib import Path

SKIP_REASON = (
    "this system did not create a symbolic link in the probe (os.symlink refused: on Windows the privilege to "
    "create a link or developer mode is missing)"
)


def probe_symlinks():
    """Create a link to a folder and one to a file in a temporary folder; `True` only if both exist and resolve."""
    try:
        with tempfile.TemporaryDirectory(prefix="gb-symlink-probe-") as raw:
            base = Path(raw)
            (base / "folder").mkdir()
            (base / "file.txt").write_text("target", encoding="utf-8")
            (base / "folder-link").symlink_to(base / "folder", target_is_directory=True)
            (base / "file-link").symlink_to(base / "file.txt")
            return (base / "file-link").read_text(encoding="utf-8") == "target" and (base / "folder-link").is_dir()
    except (OSError, NotImplementedError):
        return False


CAN_SYMLINK = probe_symlinks()
needs_symlink = unittest.skipUnless(CAN_SYMLINK, SKIP_REASON)
