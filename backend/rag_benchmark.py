"""Static pipeline benchmark with scripted inference: python -m backend.rag_benchmark

No provider is called. It measures what the server sends (requests and characters), whether
expected requirements survive consolidation, and what local retrieval finds. Provider token
use, cost and answer quality cannot be measured this way.

Pass --tree <path> to run the same documents through another checkout of this repository.
"""

import argparse
import asyncio
import importlib
import inspect
import json
import sys
from pathlib import Path
from time import perf_counter

#: (key, text, duplicate_of). Distinct keys must never be merged.
REQUIREMENTS = [
    ("login", "A registered member can sign in with an email address and password.", None),
    ("bad-password", "The system shows a generic error when the password is wrong.", None),
    ("lock-member", "The system locks a member account for 15 minutes after 5 failed sign-ins.", None),
    ("lock-admin", "The system locks an administrator account for 60 minutes after 3 failed sign-ins.", None),
    ("renew", "A member can renew an active loan online once before the due date.", None),
    ("renew-again", "A member can renew an active loan online once before the due date.", "renew"),
    ("fines", "Only staff can waive an overdue fine.", None),
    ("idle-short", "A signed-in session expires after 15 minutes without activity.", None),
    ("idle-long", "A signed-in session stays active for 60 minutes without activity.", None),
    ("vague", "The portal should be fast and user friendly.", None),
    ("export", "Staff can export the overdue loan list as a CSV file.", None),
    ("notify", "The system emails a member three days before a loan is due.", None),
]
#: Requirement key -> a distant sentence a reviewer would need to judge it.
DISTANT = {
    "renew": "Loan renewal is refused when another member has reserved the book.",
    "lock-member": "A locked member account can be unlocked early by library staff after identity checks.",
    "notify": "Due date reminder emails are never sent to members who opted out of email.",
}
FILLER = "Meeting note {n}: attendees reviewed the agenda, the room booking and the catering for week {n}."


def document(size):
    chosen = REQUIREMENTS[: {"small": 7, "medium": 12, "large": 12}[size]]
    filler = {"small": 4, "medium": 40, "large": 220}[size]
    keys = {k for k, _, _ in chosen}
    lines = [text for _, text, _ in chosen]
    lines += [FILLER.format(n=n) for n in range(filler)]
    lines += [text for key, text in DISTANT.items() if key in keys]
    segments = [
        {"segment_id": f"S.{i}", "source_id": "S", "text": text, "reference": {"paragraph": i + 1}}
        for i, text in enumerate(lines)
    ]
    return chosen, segments


def load(tree):
    sys.path.insert(0, str(tree))
    names = ("ai", "evaluation", "config", "models", "quality", "prompt_registry")
    modules = {name: importlib.import_module("backend.app." + name) for name in names}
    modules["support"] = importlib.import_module("backend.tests.support")
    return modules


class Scripted:
    """Answers from the expected requirements and records the size of every request."""

    def __init__(self, m, expected):
        self.m, self.calls = m, []
        self.by_text = {text: key for key, text, _ in expected}
        self.duplicate = {key: of or key for key, _, of in expected}

    async def template(self, target, name, data, schema, usage=None, stage="inference"):
        ai = self.m["ai"]
        sent = len(self.m["prompt_registry"].prompt(name)) + len(ai.tight(ai.provider_schema(schema)))
        self.calls.append((stage, sent + len(json.dumps(data, ensure_ascii=False))))
        support = self.m["support"]
        if name == "extract":
            found = []
            for segment in data:
                if segment["text"] in self.by_text and not segment.get("context_only"):
                    template = json.loads(json.dumps(support.TEMPLATE))
                    template["functional"][0]["behaviour"] = segment["text"]
                    template["criteria"][0]["then"] = segment["text"]
                    found.append({"title": segment["text"][:80], "description": segment["text"],
                                  "template": template,
                                  "evidence": [{"segment_id": segment["segment_id"], "quote": segment["text"]}]})
            return schema.model_validate(
                {"session_title": "Library portal", "summary": "Portal needs.", "requirements": found}
            )
        if name == "groups":
            groups = {}
            for i, item in enumerate(data):
                groups.setdefault(self.duplicate[self.by_text[item["description"]]], []).append(i)
            return schema.model_validate(
                {"groups": [g for g in groups.values() if len(g) > 1], "clarification_notes": {}}
            )
        if name == "summary":
            return schema(session_title="Library portal", summary="Portal needs.")
        quality = self.m["quality"]
        rows = [
            {"index": item["index"], "components": support.FULL, "alignment_reason": "Stated.",
             "claims": [{"field": "functional", "status": "supported", "finding": "Stated."}]}
            for item in data
        ]
        judged = [
            {"index": item["index"], **{k: {"points": v, "reason": "Fixture."} for k, v in quality.WEIGHTS.items()},
             **support.QUALITY_REPORT, "material_defects": [], "recommendations": []}
            for item in data
        ]
        return schema.model_validate({"assessments": rows, "quality": judged})


def corpus_for(segments, cfg):
    from backend.app.rag.chunking import spans
    from backend.app.rag.embedder import Embedder
    from backend.app.rag.retriever import Corpus, digest

    embedder = Embedder(cfg.embedding_model, cfg.embedding_revision, cfg.embedding_threads)
    started = perf_counter()
    chunks = [
        dict(s, text=s["text"][a:b], content_hash=digest(s["text"][a:b]), order=i)
        for i, s in enumerate(segments)
        for a, b in spans(s["text"])
    ]
    matrix = embedder.encode([c["text"] for c in chunks])
    metrics = {"mode": "hybrid" if matrix is not None else "keyword_only", "queries": 0, "passages": 0,
               "context_characters": 0, "latency_ms": 0.0,
               "indexing_ms": round((perf_counter() - started) * 1000)}
    return Corpus(chunks, matrix, embedder, cfg.rag_min_similarity, metrics), embedder


async def run(m, size, optimized):
    expected, segments = document(size)
    cfg = m["config"].Settings(_env_file=None, llm_provider="lmstudio", llm_model="benchmark",
                               llm_token_budget=16384, chunk_characters=16000)
    target = cfg.resolve()
    provider = Scripted(m, expected)
    sources = {"S": {"source_type": "text", "filename": "brief"}}
    corpus = embedder = None
    extra = {}
    if optimized:
        corpus, embedder = corpus_for(segments, cfg)

        async def similarity(texts):
            vectors = embedder.encode(texts)
            return None if vectors is None else (vectors @ vectors.T).tolist()

        extra["similarity"] = similarity

    async def stage(_):
        pass

    usage = m["ai"].Usage("lmstudio", "benchmark")
    _, rows = await m["ai"].analyze(
        provider, target, segments, sources, target.chunk_characters, stage, usage, **extra
    )
    lookup = {s["segment_id"]: s for s in segments}
    options = {}
    budget = target.chunk_characters
    recall = None
    if corpus:
        related = [m["evaluation"].related_for(corpus, content, refs, cfg) for content, refs in rows]
        options["related"] = related
        budget = target.evaluation_batch_characters
        wanted = hit = 0
        for (content, _), passages in zip(rows, related, strict=True):
            key = provider.by_text.get(content["description"])
            if key in DISTANT:
                wanted += 1
                hit += any(p["segment_text"] == DISTANT[key] for p in passages)
        recall = f"{hit}/{wanted}"
    results = await m["evaluation"].assess(provider, target, rows, lookup, budget, **options)
    kept = {content["description"] for content, _ in rows}
    stages = {}
    for stage_name, characters in provider.calls:
        count, total = stages.get(stage_name, (0, 0))
        stages[stage_name] = (count + 1, total + characters)
    distinct = {text for _, text, of in expected if not of}
    return {
        "size": size,
        "segments": len(segments),
        "requests": len(provider.calls),
        "characters_sent": sum(c for _, c in provider.calls),
        "stages": {k: {"requests": a, "characters": b} for k, (a, b) in stages.items()},
        "coverage": f"{len(distinct & kept)}/{len(distinct)}",
        "false_merges": len(distinct - kept),
        "duplicates_left": len(rows) - len(distinct & kept),
        "evaluated": sum(r["evaluation_status"] == "evaluated" for r in results),
        "retrieval_recall": recall,
        "retrieval": corpus.metrics if corpus else None,
    }


async def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--tree", type=Path, default=Path(__file__).resolve().parents[1])
    args = parser.parse_args()
    modules = load(args.tree)
    optimized = "similarity" in inspect.signature(modules["ai"].analyze).parameters
    for size in ("small", "medium", "large"):
        print(json.dumps(await run(modules, size, optimized)))


if __name__ == "__main__":
    asyncio.run(main())
