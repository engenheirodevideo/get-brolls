"""Folder listings that the tests compare: without the locks that only Windows leaves on disk.

Without `flock`, Windows takes two file locks that stay in the folder after the command, empty on
purpose: the one for log rotation (`brolls/.getbrolls.log.lock`) and the one for the salt repair
(`$GB_HOME/.getbrolls-salt.lock`). The design is right and the code does not change; a test that lists
the folder to prove that "nothing else was created" cannot count these two names. On POSIX they do not
exist and the listing comes out whole, so such a file there is still a finding.
"""

import os
from pathlib import Path

import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
from _paths import ROOT  # noqa: F401  (import side effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls import effects, logs

LOCK_NAMES = frozenset({logs.ROTATION_LOCK, effects.SALT_REPAIR_LOCK})


def is_platform_lock(name):
    """Is `name` one of the two locks that Windows leaves in the folder? Always false outside Windows."""
    return os.name == "nt" and name in LOCK_NAMES


def visible_entries(path):
    """The direct children of `path`, in order, without the Windows locks."""
    return sorted(child for child in Path(path).iterdir() if not is_platform_lock(child.name))


def visible_names(path):
    """The names of `visible_entries(path)`."""
    return [child.name for child in visible_entries(path)]
