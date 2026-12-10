"""Known NTB bundle versions; a version never substitutes for layout checks.

The installed official desktop reader declares current=24 and rejects newer
schemas. Versions 22/23 share the selected modern page operations; every
writer must still validate populated fields, references and asset ownership.
"""

NATIVE_WRITE_VERSIONS = frozenset(range(18, 25))
MODERN_PAGE_VERSIONS = frozenset((20, 22, 23, 24))
NATIVE_PAPER_VERSIONS = frozenset((18, *MODERN_PAGE_VERSIONS))
