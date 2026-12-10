"""Split long source segments at sentence boundaries, keeping offsets into the original text."""

import re

#: About the 256 word pieces the embedding model reads.
LIMIT = 900
BOUNDARY = re.compile(r"(?<=[.!?;:])\s+|\n+")


def spans(text, limit=LIMIT):
    """(start, end) offsets covering the whole text, never cutting a sentence that fits."""
    if len(text) <= limit:
        return [(0, len(text))] if text.strip() else []
    cuts = [m.end() for m in BOUNDARY.finditer(text)] + [len(text)]
    found, start, last = [], 0, 0
    for cut in cuts:
        if cut - start > limit and last > start:
            found.append((start, last))
            start = last
        # A single sentence longer than the limit is split between words.
        while cut - start > limit:
            space = text.rfind(" ", start + 1, start + limit)
            end = space + 1 if space > start else start + limit
            found.append((start, end))
            start = end
        last = cut
    if start < len(text):
        found.append((start, len(text)))
    return [(a, b) for a, b in found if text[a:b].strip()]
