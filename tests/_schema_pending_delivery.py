"""Version literals and unmapped writers of the delivery family (export, review, Storyboard) still to leave the code."""

OWNER = "delivery"
# key of the literal -> target schema ("schema" or "schema.field"; a tuple when it covers more than one)
LITERALS: dict[str, str | tuple[str, ...]] = {}
# JSON writers not mapped yet in WRITERS/EXCLUDED: key -> why
UNMAPPED_WRITERS: dict[str, str] = {}
