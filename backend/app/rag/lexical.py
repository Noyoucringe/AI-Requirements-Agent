"""BM25 keyword ranking over a small, scoped set of chunks."""

import math
import re
from collections import Counter

STOP = frozenset(
    "a an and are as at be been by can do for from has have i if in into is it its must my of on or "
    "shall should so that the their then there they this to was when where which will with would".split()
)


def terms(text):
    return [t for t in re.findall(r"[a-z0-9]+", text.casefold()) if len(t) > 1 and t not in STOP]


class BM25:
    def __init__(self, documents, k1=1.2, b=0.75):
        self.counts = [Counter(terms(d)) for d in documents]
        self.lengths = [sum(c.values()) for c in self.counts]
        self.average = (sum(self.lengths) / len(self.lengths)) if documents else 0.0
        self.frequency = Counter(t for c in self.counts for t in c)
        self.k1, self.b = k1, b

    def scores(self, query):
        wanted = set(terms(query))
        size = len(self.counts)
        found = []
        for counts, length in zip(self.counts, self.lengths, strict=True):
            score = 0.0
            for term in wanted & counts.keys():
                rarity = math.log(1 + (size - self.frequency[term] + 0.5) / (self.frequency[term] + 0.5))
                norm = self.k1 * (1 - self.b + self.b * length / (self.average or 1))
                score += rarity * counts[term] * (self.k1 + 1) / (counts[term] + norm)
            found.append(score)
        return found
