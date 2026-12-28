"""Duration limits shared by `brief` and `roteiro`.

Leaf module: it imports nothing from the package. It exists so that `roteiro` does not
import `brief` (which would close the cycle `brief <-> roteiro`, because `brief`
imports `roteiro` late, for `is_roteiro`). `brief.py` re-exports the
two constants to keep the usual import path.
"""

MIN_HINT_S = 0.5
MAX_HINT_S = 120
