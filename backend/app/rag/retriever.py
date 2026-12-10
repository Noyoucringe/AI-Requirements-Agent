"""Hybrid retrieval over one analysis: exact cosine similarity in Python fused with BM25.

This is not MongoDB Vector Search. A local MongoDB server has none, and one analysis holds few
enough chunks that comparing every vector is exact and fast. Every read is filtered by
organization, project and analysis session; there is no cross-project search.
"""

import asyncio
from datetime import UTC, datetime
from hashlib import sha256
from time import perf_counter

from bson import Binary
from pymongo import UpdateOne

from .chunking import spans
from .embedder import DIMENSIONS, Embedder
from .lexical import BM25

#: Reciprocal rank fusion constant: score = sum of 1 / (RRF + rank) over both rankings.
RRF = 60
SCOPE = ("organization_id", "project_id", "feature_id", "release_id", "session_id")


def digest(text):
    return sha256(" ".join(text.split()).encode("utf8")).hexdigest()


class Corpus:
    """The chunks of one analysis, ready to search repeatedly without reading them again."""

    def __init__(self, chunks, matrix, embedder, minimum, metrics):
        self.chunks, self.matrix, self.embedder = chunks, matrix, embedder
        self.minimum, self.metrics = minimum, metrics
        self.keywords = BM25([c["text"] for c in chunks])

    def _similarities(self, query):
        if self.matrix is None:
            return None
        vector = self.embedder.encode([query])
        return None if vector is None else self.matrix @ vector[0]

    def search(self, query, exclude=(), top_k=4, max_characters=3000, anchors=()):
        """Supplemental passages for a requirement.

        `exclude` holds segments the request already carries, so they are not repeated. The
        segments beside each anchor (a cited segment) are offered after the ranked results.
        """
        started = perf_counter()
        similarity = self._similarities(query)
        keyword = self.keywords.scores(query)
        fused = {}
        if similarity is not None:
            ranked = sorted(range(len(self.chunks)), key=lambda i: -float(similarity[i]))
            for rank, i in enumerate(ranked):
                if similarity[i] >= self.minimum:
                    fused[i] = fused.get(i, 0.0) + 1 / (RRF + rank + 1)
        ranked = sorted(range(len(self.chunks)), key=lambda i: -keyword[i])
        for rank, i in enumerate(ranked):
            if keyword[i] > 0:
                fused[i] = fused.get(i, 0.0) + 1 / (RRF + rank + 1)
        order = sorted(fused, key=lambda i: (-fused[i], i))
        beside = [
            i for i, c in enumerate(self.chunks)
            if any(c["source_id"] == a["source_id"] and abs(c["order"] - a["order"]) == 1
                   for a in self.chunks if a["segment_id"] in anchors)
        ]
        skip = set(exclude)
        seen = {c["content_hash"] for c in self.chunks if c["segment_id"] in skip}
        chosen, used = [], 0
        for i in [*order, *beside]:
            chunk = self.chunks[i]
            if len(chosen) >= top_k:
                break
            if chunk["segment_id"] in skip or chunk["content_hash"] in seen:
                continue
            if used + len(chunk["text"]) > max_characters:
                continue
            seen.add(chunk["content_hash"])
            used += len(chunk["text"])
            chosen.append(
                {"segment_id": chunk["segment_id"], "source_id": chunk["source_id"],
                 "segment_text": chunk["text"], "reference": chunk["reference"]}
            )
        self.metrics["queries"] += 1
        self.metrics["passages"] += len(chosen)
        self.metrics["context_characters"] += used
        self.metrics["latency_ms"] += round((perf_counter() - started) * 1000, 1)
        return chosen


class Retriever:
    def __init__(self, db, cfg, embedder=None):
        self.db, self.cfg = db, cfg
        self.embedder = embedder or Embedder(cfg.embedding_model, cfg.embedding_revision, cfg.embedding_threads)

    async def encode(self, texts):
        return await asyncio.to_thread(self.embedder.encode, texts)

    async def similarity(self, texts):
        """Pairwise cosine similarity, or None without the embedding model."""
        vectors = await self.encode(texts)
        return None if vectors is None else (vectors @ vectors.T).tolist()

    async def _chunks(self, session):
        scope = {key: session[key] for key in SCOPE}
        found = []
        order = {}
        cursor = self.db.source_segments.find({"session_id": session["session_id"]}).sort("_id", 1)
        async for row in cursor:
            for start, end in spans(row["text"]):
                position = order.get(row["source_id"], 0)
                order[row["source_id"]] = position + 1
                text = row["text"][start:end]
                found.append(
                    dict(scope, source_id=row["source_id"], segment_id=row["segment_id"], start=start,
                         end=end, text=text, content_hash=digest(text), reference=row["reference"],
                         order=position)
                )
        return found

    async def corpus(self, session):
        """Index whatever is missing for this analysis, then load it for searching.

        `session` is a stored analysis the caller has already authorized.
        """
        started = perf_counter()
        chunks = await self._chunks(session)
        metrics = {"mode": "keyword_only", "chunks": len(chunks), "embeddings": 0, "new_embeddings": 0,
                   "queries": 0, "passages": 0, "context_characters": 0, "latency_ms": 0.0,
                   "indexing_ms": 0.0}
        matrix = None
        if chunks and await asyncio.to_thread(self.embedder.available):
            matrix = await self._vectors(session, chunks, metrics)
            metrics["mode"] = "hybrid"
        metrics["indexing_ms"] = round((perf_counter() - started) * 1000, 1)
        return Corpus(chunks, matrix, self.embedder, self.cfg.rag_min_similarity, metrics)

    async def _vectors(self, session, chunks, metrics):
        import numpy as np

        model, version = self.embedder.model, self.embedder.version
        scope = {key: session[key] for key in ("organization_id", "project_id", "session_id")}
        stored = {}
        async for row in self.db.source_embeddings.find(dict(scope, model=model, model_version=version)):
            stored[row["content_hash"]] = np.frombuffer(row["vector"], dtype=np.float32)
        missing = {c["content_hash"]: c["text"] for c in chunks if c["content_hash"] not in stored}
        if missing:
            vectors = await self.encode(list(missing.values()))
            stored.update(zip(missing, vectors, strict=True))
            metrics["new_embeddings"] = len(missing)
        now = datetime.now(UTC)
        writes = []
        for chunk in chunks:
            identity = "|".join(
                [chunk["session_id"], chunk["segment_id"], str(chunk["start"]), str(chunk["end"]),
                 chunk["content_hash"], model, version]
            )
            # The text itself stays in source_segments; only offsets and the vector are stored.
            row = {key: chunk[key] for key in (*SCOPE, "source_id", "segment_id", "start", "end", "content_hash")}
            row.update(model=model, model_version=version, dimensions=DIMENSIONS,
                       vector=Binary(stored[chunk["content_hash"]].tobytes()), created_at=now)
            writes.append(
                UpdateOne({"embedding_id": sha256(identity.encode()).hexdigest()}, {"$setOnInsert": row}, upsert=True)
            )
        for start in range(0, len(writes), 500):
            await self.db.source_embeddings.bulk_write(writes[start : start + 500], ordered=False)
        metrics["embeddings"] = len(chunks)
        return np.vstack([stored[c["content_hash"]] for c in chunks])
