"""Which approved requirements apply to the control in front of the tester.

Retrieval is scoped to the approved requirements of one project and ranked with the method the rest of
the application uses: BM25 on terms, and cosine similarity of local embeddings where the model is
installed, combined by reciprocal rank fusion. Ranking alone attaches nothing. A criterion applies to a
control only when the control's own subject, not the chrome of the page, shares enough substance with
it, so one requirement is never attached to every test because a word such as "new" happens to occur in
both. Every attachment keeps the signals that justified it, so a reader can see why it was made.

Nothing here names a screen, a field, an endpoint or a requirement of any application.
"""

import re
from hashlib import sha256

from ..app.rag.lexical import BM25, terms
from ..app.requirement_template import AcceptanceCriterion

# Reciprocal rank fusion constant, as in the retriever for requirement generation.
RRF = 60
# A criterion applies when this many distinct subject words of the control occur in it...
MIN_SHARED = 2
# ...or when the embeddings agree this closely and at least one such word is shared...
SEMANTIC_WITH_WORD = 0.50
# ...or when they agree this closely on their own.
SEMANTIC_ALONE = 0.68
# Nothing below this is ranked by meaning at all.
SEMANTIC_FLOOR = 0.25

# Words about the mechanics of an interface. They name no business capability, so sharing one with a
# criterion says nothing about whether the criterion concerns the control.
INTERFACE = frozenset(
    "new add save submit create edit update delete remove cancel close open back next previous continue done ok "
    "yes no button link tab menu form dialog page field input select choose click view show hide list search "
    "filter sort refresh reload start stop run go home help item row column table text value option options "
    "dismiss apply reset clear enter".split()
)
# Words every criterion is written with.
BOILERPLATE = frozenset(
    "system application app user users shows shown displays display displayed should must may can able allows "
    "allowed given when then ensure ensures correct correctly successfully message messages error errors "
    "following each every any all also only".split()
)
SUFFIXES = ("ations", "ation", "ings", "ing", "ies", "ied", "ers", "ed", "es", "al", "ly", "s")
CONTEXT = re.compile(r"\s*\(([^)]*)\)\s*")
IDENTIFIER = re.compile(r"\b[A-Za-z]{2,}-[A-Za-z0-9-]*\d[A-Za-z0-9-]*\b|\bqa-[a-z0-9]+-\d+\b|\b\d+\b")
ARROW = " → "
# Text a criterion puts in quotation marks is an exact thing the screen is to show (or a control to use).
QUOTE = re.compile(r'"([^"]{5,120})"|\u201c([^\u201c\u201d]{5,120})\u201d')
THEN = re.compile(r"\bthen\b", re.I)


def stem(word):
    """A crude stem, enough to meet "renews", "renewed" and "renewal" at "renew"."""
    for suffix in SUFFIXES:
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            return word[: -len(suffix)] + ("y" if suffix in ("ies", "ied") else "")
    return word


def same(a, b):
    """The same root: equal, or one begins the other and is long enough to mean something."""
    return a == b or (min(len(a), len(b)) >= 5 and (a.startswith(b) or b.startswith(a)))


DROPPED = tuple(sorted({stem(w) for w in INTERFACE | BOILERPLATE}))


def subject_words(text):
    """The words of a text that can name a business subject: stems, without interface vocabulary."""
    found = {stem(t) for t in terms(IDENTIFIER.sub(" ", text))}
    return {w for w in found if not any(same(w, d) for d in DROPPED)}


def overlap(wanted, found):
    """The words of ``wanted`` that occur in ``found``, by root."""
    return {w for w in wanted if any(same(w, f) for f in found)}


def split_feature(feature):
    """(name, context) of a described control such as ``button Edit (row text) → /destination``."""
    text = feature.split(ARROW)[0]
    _, _, rest = text.partition(" ")
    rest = rest or text
    return CONTEXT.sub(" ", rest).strip(), " ".join(CONTEXT.findall(rest))


def content_hash(text):
    return sha256(" ".join(text.split()).casefold().encode()).hexdigest()[:16]


def outcome_texts(text):
    """The exact texts a criterion says the screen will show: the quoted phrases of its "then" clause, or of
    the whole text when it has none. Quoted names of controls sit in the "when" clause and are left out."""
    parts = THEN.split(text)
    clause = parts[-1] if len(parts) > 1 else text
    return list(dict.fromkeys(" ".join((straight or curly).split()) for straight, curly in QUOTE.findall(clause)))


def outcomes(references):
    """What the approved criteria that apply to a control say the screen shows, fixed before the control is
    used: each exact text with the requirement, revision and criterion that states it."""
    return [{"requirement_id": row["requirement_id"], "version": row["version"], "ref": row["ref"], "text": text}
            for row in references for text in row.get("outcomes", outcome_texts(row.get("text", "")))]


def criteria_rows(requirement):
    """One row for each acceptance criterion of an approved requirement, with the revision it belongs to."""
    template = requirement.get("template") or {}
    criteria = template.get("criteria") or []
    if criteria:
        found = [(c.get("ref", ""), AcceptanceCriterion.model_construct(**c).sentence()) for c in criteria]
    else:
        found = [(str(n), c.get("description", "")) for n, c in enumerate(requirement.get("acceptance_criteria") or [], 1)]
    return [
        {"requirement_id": requirement["requirement_id"], "version": requirement.get("version", 1),
         "title": requirement.get("title", ""), "ref": ref, "text": text, "hash": content_hash(text)}
        for ref, text in found if text.strip()
    ]


class Grounder:
    """The criteria of a project's approved requirements, searched for one control at a time.

    ``requirements`` are the approved documents of one project: the caller applies the project and status
    filters and the reader's permission, so nothing unapproved or foreign can reach this class.
    ``embedder`` is optional. Without the model, only shared words attach a criterion.
    """

    def __init__(self, requirements, embedder=None):
        self.rows = [row for requirement in requirements for row in criteria_rows(requirement)]
        self._texts = [f"{row['title']} {row['text']}" for row in self.rows]
        self.keywords = BM25(self._texts)
        self.words = [subject_words(text) for text in self._texts]
        self.embedder, self._vectors, self._tried = embedder, None, False

    def vectors(self):
        """Embeddings of every criterion, or None when the local model is not installed."""
        if not self._tried:
            self._tried = True
            if self.embedder and self.rows:
                self._vectors = self.embedder.encode(self._texts)
        return self._vectors

    def similarities(self, query):
        matrix = self.vectors()
        if matrix is None:
            return None
        vector = self.embedder.encode([query])
        return None if vector is None else matrix @ vector[0]

    def ground(self, name, context="", scene="", limit=3):
        """The criteria that apply to a control, most relevant first.

        ``name`` is the control's own label, ``context`` the row or group it sits in and ``scene`` what
        surrounds it: the dialog or page heading and the labels of the fields of its form. A criterion
        applies only through subject words, which exclude interface vocabulary on both sides.
        """
        own = subject_words(name)
        around = subject_words(f"{context} {scene}") - own
        if not self.rows or not (own or around):
            return []
        query = " ".join(filter(None, [name, context, scene]))
        similar = self.similarities(query)
        keyword = self.keywords.scores(query)
        fused = {}
        for rank, i in enumerate(sorted(range(len(self.rows)), key=lambda i: (-keyword[i], i))):
            if keyword[i] > 0:
                fused[i] = 1 / (RRF + rank + 1)
        if similar is not None:
            for rank, i in enumerate(sorted(range(len(self.rows)), key=lambda i: (-float(similar[i]), i))):
                if similar[i] >= SEMANTIC_FLOOR:
                    fused[i] = fused.get(i, 0.0) + 1 / (RRF + rank + 1)
        chosen = []
        for i, row in enumerate(self.rows):
            found, near = overlap(own, self.words[i]), overlap(around, self.words[i])
            shared = found | near
            sim = None if similar is None else round(float(similar[i]), 3)
            applies = len(shared) >= MIN_SHARED or (
                sim is not None and ((sim >= SEMANTIC_WITH_WORD and shared) or sim >= SEMANTIC_ALONE))
            if applies:
                chosen.append((len(found) * 2 + len(near), sim or 0.0, fused.get(i, 0.0), -i, {
                    **row, "score": round(fused.get(i, 0.0), 5), "shared": sorted(shared),
                    "similarity": sim, "basis": "requirement"}))
        chosen.sort(key=lambda item: item[:4], reverse=True)
        return [item[4] for item in chosen[:limit]]
