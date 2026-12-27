"""Version literals and unmapped writers of the collection family (ledger, queue, library) still to leave the code."""

OWNER = "collection"
# literal key -> target schema ("schema" or "schema.field"; a tuple when it applies to more than one)
LITERALS: dict[str, str | tuple[str, ...]] = {}
# JSON writers not mapped yet in WRITERS/EXCLUDED: key -> why
UNMAPPED_WRITERS: dict[str, str] = {}
