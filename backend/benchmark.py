"""Opt-in consistency benchmark for repeated inference over one synthetic input.

Run it manually only. Nothing in the application imports or schedules this module, and it
never touches MongoDB. It drives the real extraction, consolidation and evaluation pipeline
with the configured provider, so each run consumes provider quota.

    ./.venv/Scripts/python.exe -m backend.benchmark --runs 3
    ./.venv/Scripts/python.exe -m backend.benchmark --runs 3 --reference samples/reference.json

The configured provider, base URL, model and credentials come from the ignored root .env,
exactly as the API uses them, so Groq, Gemini or a local model are selected by editing
LLM_PROVIDER, LLM_BASE_URL and LLM_MODEL there and rerunning the command. Add --model to
override the model for one run without editing configuration.

Matching is deliberately lightweight: requirement text is casefolded, punctuation is
dropped, a small stop-word list is removed, and two requirements are considered the same
when the Jaccard overlap of their remaining token sets reaches --threshold. Pairing is
greedy from the highest similarity downwards, one-to-one. Lexical overlap is NOT proof of
semantic equivalence: two requirements can share wording and mean different things, or mean
the same thing in different words. Treat every number here as an indicator, not a verdict.
"""

import argparse
import asyncio
import json
import re
import sys
from pathlib import Path
from time import perf_counter

from .app.ai import Provider, Usage, analyze
from .app.config import settings
from .app.evaluation import BANDS, WEAK, assess
from .app.models import Problem

SOURCE = {"source_id": "BENCH-SOURCE", "source_type": "text", "filename": "synthetic-brief.txt"}
SYNTHETIC = [
    "Library members must be able to renew a borrowed book online before its due date.",
    "A member may renew a loan at most twice unless another member has reserved the title.",
    "Library staff need a daily list of overdue loans so they can contact those members.",
    "The catalogue search should return results quickly, but nobody stated a target time.",
    "One stakeholder asked for the company logo on every page; another wants a plain header.",
]
STOP = {
    "a", "an", "and", "are", "as", "at", "be", "by", "can", "for", "from", "in", "is", "it",
    "its", "must", "of", "on", "or", "should", "that", "the", "their", "them", "they", "this",
    "to", "when", "which", "will", "with",
}


def tokens(text):
    words = re.findall(r"[a-z0-9]+", text.casefold())
    return frozenset(w for w in words if w not in STOP and len(w) > 2)


def similarity(left, right):
    if not left or not right:
        return 0.0
    return len(left & right) / len(left | right)


def phrase(requirement):
    return tokens(requirement["title"] + " " + requirement["description"])


def match(left, right, threshold):
    """Greedy one-to-one pairing of two requirement lists by descending Jaccard similarity."""
    scores = sorted(
        (
            (similarity(phrase(a), phrase(b)), i, j)
            for i, a in enumerate(left)
            for j, b in enumerate(right)
        ),
        key=lambda row: (-row[0], row[1], row[2]),
    )
    used_left, used_right, pairs = set(), set(), []
    for value, i, j in scores:
        if value < threshold or i in used_left or j in used_right:
            continue
        used_left.add(i)
        used_right.add(j)
        pairs.append({"left": i, "right": j, "similarity": round(value, 3)})
    return pairs


def segments():
    return [
        {
            "segment_id": f"BENCH.{i}",
            "source_id": SOURCE["source_id"],
            "text": text,
            "reference": {"paragraph": i},
        }
        for i, text in enumerate(SYNTHETIC, 1)
    ]


def distribution(scores):
    labels = {label: 0 for _, label in BANDS}
    labels[WEAK] = 0
    labels["Not evaluated"] = 0
    numbers = [s for s in scores if s is not None]
    for value in scores:
        if value is None:
            labels["Not evaluated"] += 1
            continue
        for floor, label in BANDS:
            if value >= floor:
                labels[label] += 1
                break
        else:
            labels[WEAK] += 1
    return {
        "bands": labels,
        "minimum": min(numbers) if numbers else None,
        "maximum": max(numbers) if numbers else None,
        "mean": round(sum(numbers) / len(numbers), 2) if numbers else None,
    }


async def once(provider, target, cfg, rows):
    """One full pipeline pass. Returns requirements, alignment scores and provider metrics."""
    usage = Usage(target.provider, "benchmark")
    clock = perf_counter()

    async def stage(_name):
        return None

    error = None
    requirements, scores = [], []
    try:
        _summary, extracted = await analyze(
            provider, target, rows, {SOURCE["source_id"]: SOURCE}, target.chunk_characters, stage, usage
        )
        evaluations = await assess(
            provider,
            target,
            extracted,
            {row["segment_id"]: row for row in rows},
            target.chunk_characters,
            usage=usage,
        )
        requirements = [
            {"title": content["title"], "description": content["description"], "evidence": len(refs)}
            for content, refs in extracted
        ]
        scores = [
            e["alignment_score"] if e["evaluation_status"] == "evaluated" else None
            for e in evaluations
        ]
    except Problem as exc:
        error = exc.message
    totals = usage.totals()
    totals["wall_seconds"] = round(perf_counter() - clock, 3)
    return {
        "requirements": requirements,
        "count": len(requirements),
        "alignment": distribution(scores),
        "usage": totals,
        "error": error,
    }


async def benchmark(runs=2, threshold=0.6, reference=None, model=None, provider=None, cfg=None):
    cfg = cfg or settings()
    provider = provider or Provider(cfg)
    target = cfg.resolve(model=model)
    rows = segments()
    results = [await once(provider, target, cfg, rows) for _ in range(runs)]
    overlap = []
    for i in range(len(results) - 1):
        left, right = results[i]["requirements"], results[i + 1]["requirements"]
        pairs = match(left, right, threshold)
        union = len(left) + len(right) - len(pairs)
        overlap.append(
            {
                "runs": [i + 1, i + 2],
                "counts": [len(left), len(right)],
                "matched": len(pairs),
                "jaccard": round(len(pairs) / union, 3) if union else None,
            }
        )
    report = {
        "provider": target.provider,
        "model": target.model,
        "runs": runs,
        "threshold": threshold,
        "matching": "normalized token-set Jaccard, greedy one-to-one; lexical only",
        "disclaimer": "Lexical similarity is not proof of semantic equivalence.",
        "results": results,
        "overlap": overlap,
        "counts": [r["count"] for r in results],
        "seconds": [r["usage"]["wall_seconds"] for r in results],
        "tokens": [r["usage"]["total_tokens"] for r in results],
    }
    if reference:
        report["accuracy"] = [accuracy(r["requirements"], reference, threshold) for r in results]
    return report


def accuracy(produced, reference, threshold):
    pairs = match(produced, reference, threshold)
    precision = len(pairs) / len(produced) if produced else 0.0
    recall = len(pairs) / len(reference) if reference else 0.0
    f1 = 2 * precision * recall / (precision + recall) if precision + recall else 0.0
    return {
        "matched": len(pairs),
        "produced": len(produced),
        "reference": len(reference),
        "precision": round(precision, 3),
        "recall": round(recall, 3),
        "f1": round(f1, 3),
    }


def main(argv=None):
    parser = argparse.ArgumentParser(description="Repeated-input consistency benchmark.")
    parser.add_argument("--runs", type=int, default=2, help="repeated pipeline runs, default 2")
    parser.add_argument("--threshold", type=float, default=0.6, help="Jaccard match threshold")
    parser.add_argument("--model", help="override the configured model for this benchmark")
    parser.add_argument(
        "--reference",
        type=Path,
        help='JSON list of {"title","description"} reference requirements for precision and recall',
    )
    parser.add_argument("--out", type=Path, help="write the JSON report to this path")
    args = parser.parse_args(argv)
    if args.runs < 1 or args.runs > 20:
        parser.error("--runs must be between 1 and 20")
    reference = json.loads(args.reference.read_text(encoding="utf8")) if args.reference else None
    report = asyncio.run(
        benchmark(args.runs, args.threshold, reference, args.model)
    )
    text = json.dumps(report, indent=2, default=str)
    if args.out:
        args.out.write_text(text, encoding="utf8")
    print(text)
    return 0


if __name__ == "__main__":
    sys.exit(main())
