"""Name pattern of the extensions, in a leaf module.

The id of a plugin and the name of a source, preset, route, command, exporter and resolver follow
this pattern. It lives here, importing nothing from getbrolls, so that the core (`roteiro`, which
`brief` imports) can use it without going back to `sdk.contracts`, which reads `brief`.
`sdk.contracts.NAME_RE` is the same object.
"""

import re

NAME_RE = re.compile(r"[a-z][a-z0-9_]{1,31}")
