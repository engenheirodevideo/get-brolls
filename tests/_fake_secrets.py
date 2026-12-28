"""Fake secrets built on the spot, so that no scanner finds one of them sitting in the repository.

The redaction tests need texts with the real shape of each provider (`xoxb-…`, `sk_live_…`, a PEM private
key). Written whole in a literal, GitHub Push Protection and gitleaks cannot tell them from a leak. Here each
one is written in pieces (the cut falls inside what the regex of the scanner recognizes) and `joined` glues
them back together: the redactor receives exactly the same text as before.
"""


def joined(*parts: str) -> str:
    return "".join(parts)
