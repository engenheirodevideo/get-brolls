"""No test reads or writes the real personal folder.

`GB_HOME` points to one temporary folder per run, created on the first import and
deleted on exit; the local cache (`GB_CACHE_DIR`) lives inside it. An exported
`GB_HOME` still wins, but then the folder belongs to whoever exported it, not
the real `~/.getbrolls`.

`discover -s tests` does not import `tests/__init__.py`, so each module that
touches the library (directly, or indirectly through `next_action`/`search`)
imports this one before it imports `getbrolls`.
"""

import atexit
import os
import shutil
import tempfile
from pathlib import Path

if not os.environ.get("GB_HOME"):
    _home = tempfile.mkdtemp(prefix="gb-home-")
    os.environ["GB_HOME"] = _home
    atexit.register(shutil.rmtree, _home, ignore_errors=True)

# A GB_PLUGINS that leaks from the environment of whoever runs the tests (or left by an earlier
# test that forgot to clean up) would select plugins outside the plugins.json of the fake GB_HOME
# above, and change which plugins a test sees without the test asking for it.
os.environ.pop("GB_PLUGINS", None)

# An `.env` inherited from the shell of whoever runs the tests would change how the configuration is
# resolved, outside the fake GB_HOME. `GETBROLLS_*` is no longer valid (only `GETBROLLS_CACHE_DIR`, from
# 2.5, handled below); removing the others only avoids confusing whoever reads a test that failed.
os.environ.pop("GB_ENV_FILE", None)
for _key in [k for k in os.environ if k.startswith("GETBROLLS_") and k != "GETBROLLS_CACHE_DIR"]:
    del os.environ[_key]

# A getbrolls.toml in the workspace of whoever runs the tests would be found from the current folder
# and would change folders, executables and plugins outside the fake GB_HOME.
# The profile tests turn the discovery back on by removing the variable.
os.environ["GB_PROFILE"] = "off"
os.environ.pop("GB_PROFILE_SHA256", None)

# In wheel mode the installed package is the only getbrolls: an inherited PYTHONPATH could
# give the checkout back to the subprocesses.
if os.environ.get("GB_TEST_CLI") == "wheel":
    os.environ.pop("PYTHONPATH", None)

GB_HOME = Path(os.environ["GB_HOME"])

# The HTTP/drawtext cache would land in the real `~/.cache/getbrolls`. Without a `GB_CACHE_DIR`
# set by whoever runs the tests, it stays inside the fake GB_HOME; the old name
# (`GETBROLLS_CACHE_DIR`) is removed from the environment so that the two do not compete.
if not os.environ.get("GB_CACHE_DIR"):
    os.environ["GB_CACHE_DIR"] = str(GB_HOME / "cache")
    os.environ.pop("GETBROLLS_CACHE_DIR", None)

# No test reaches the internet by accident: the yt-dlp of the suite is the fake one from `_offline` (a machine
# with yt-dlp on the PATH or in a runtime would ask the real YouTube, and a test without a network would fail for
# no reason). A test that needs the real binary already sets its own `GB_YTDLP_PATH`. Only the network run
# (`GB_EVAL_NETWORK=1`) is left out.
if os.environ.get("GB_EVAL_NETWORK") != "1":
    from _offline import OFFLINE_YTDLP

    os.environ.update(OFFLINE_YTDLP)

# `GB_TEST_OFFLINE=1` simulates a machine without a network: every name asked of the DNS is refused (and, with
# `GB_TEST_OFFLINE_LOG`, logged). Loopback and literal addresses still work.
if os.environ.get("GB_TEST_OFFLINE") == "1":
    from _offline import install_dns_guard

    install_dns_guard(os.environ.get("GB_TEST_OFFLINE_LOG"))
