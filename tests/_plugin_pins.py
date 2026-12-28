"""Enable test plugins with the real pin of the content on disk.

`GB_PLUGINS` only filters plugins already enabled with a valid pin: a test that
writes a plugin and wants to see it loaded goes through here first, exactly as the
person would with `plugins --action enable --yes` (the same `loader.pin`).
"""

import os
from unittest.mock import patch

import _isolation  # noqa: F401  (import side effect: defines GB_HOME)  # pylint: disable=unused-import
import _paths  # noqa: F401  (import side effect: puts scripts/ on sys.path)  # pylint: disable=unused-import

from getbrolls.sdk import loader
from getbrolls.sdk.manifest import read_manifest


def pin_plugins(*plugin_ids, home=None):
    """Pin (and enable) each id with the current content of `<GB_HOME>/plugins/<id>`."""
    env = {"GB_HOME": str(home)} if home is not None else {}
    with patch.dict(os.environ, env):
        for plugin_id in plugin_ids:
            folder = loader.plugins_root() / plugin_id
            loader.pin(read_manifest(folder), folder)
