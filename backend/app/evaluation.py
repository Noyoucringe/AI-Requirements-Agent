"""Heuristic Context Alignment Score: rubric, deterministic safeguards and batch evaluation.

The score is a review aid computed from evaluator-supplied rubric components. It is not a
calibrated probability of correctness and never changes a requirement's review status.
"""

from datetime import UTC, datetime

from .ai import OVERSIZED, batches, headroom, serialized
from .models import Assessments, Problem
from .providers import model_name, provider_name

EVALUATION_VERSION = 1

# Component ceilings. The server sums validated components; the model never reports a total.
RUBRIC = {
    "source_grounding": 40,
    "semantic_faithfulness": 30,
    "specificity": 20,
    "assumption_independence": 10,
}

BANDS = ((90, "Strongly supported"), (70, "Mostly supported"), (40, "Requires clarification"))
WEAK = "Weakly supported"

# Deterministic ceilings applied after component validation, lowest applicable ceiling wins.
NO_EVIDENCE_CAP = 39
UNSUPPORTED_CAP = 89
ASSUMPTION_CAP = 99

UNVERIFIED_NOTE = "could not be verified"
CONFLICT_TERMS = ("conflict", "contradict", "inconsistent")


def band(score):
    for floor, label in BANDS:
        if score >= floor:
            return label
    return WEAK


def pending(version, reason="Requirement content changed. Request a new evaluation."):
    """Server-managed evaluation block for content that has never been scored."""
    return {
        "evaluation_status": "required",
        "alignment_score": None,
        "alignment_band": None,
        "alignment_reason": reason,
        "components": None,
        "assumptions": [],
        "unsupported_claims": [],
        "clarification_questions": [],
        "score_caps": [],
        "evaluated_at": None,
        "evaluator_model": None,
        "evaluator_provider": None,
        "evaluation_version": EVALUATION_VERSION,
        "content_version": version,
        "error": None,
    }


def unavailable(version, status, reason):
    return dict(pending(version), evaluation_status=status, alignment_reason="", error=reason)


def suggested(content):
    return {
        c["description"].casefold().strip()
        for c in content.get("acceptance_criteria", [])
        if c.get("origin") == "suggested"
    }


def caps(content, refs, assessment):
    """Ceilings that no evaluator response can lift, with the reason each one is applied."""
    applied = []
    notes = " ".join(content.get("clarification_notes", [])).casefold()
    if not refs:
        applied.append(
            (NO_EVIDENCE_CAP, "No verified source evidence, so grounding cannot be confirmed.")
        )
    if assessment.unsupported_claims or UNVERIFIED_NOTE in notes:
        applied.append(
            (UNSUPPORTED_CAP, "Material unsupported claims or unverified quotations remain.")
        )
    if any(term in notes for term in CONFLICT_TERMS):
        applied.append((UNSUPPORTED_CAP, "Conflicting source statements remain unresolved."))
    if assessment.assumptions or assessment.clarification_questions:
        applied.append((ASSUMPTION_CAP, "Unresolved AI assumptions or open clarification questions."))
    return applied


def score(content, refs, assessment, target):
    """Compose one stored evaluation from validated components and deterministic ceilings."""
    components = assessment.components.model_dump()
    total = sum(components.values())
    ignore = suggested(content)
    claims = [c for c in assessment.unsupported_claims if c.casefold().strip() not in ignore]
    assessment = assessment.model_copy(update={"unsupported_claims": claims})
    applied = caps(content, refs, assessment)
    final = min([total, *[limit for limit, _ in applied]])
    return {
        "evaluation_status": "evaluated",
        "alignment_score": final,
        "alignment_band": band(final),
        "alignment_reason": assessment.alignment_reason,
        "components": components,
        "assumptions": list(assessment.assumptions),
        "unsupported_claims": claims,
        "clarification_questions": list(assessment.clarification_questions),
        "score_caps": [reason for limit, reason in applied if limit < total],
        "evaluated_at": datetime.now(UTC),
        "evaluator_model": model_name(target),
        "evaluator_provider": provider_name(target),
        "evaluation_version": EVALUATION_VERSION,
        "content_version": content.get("version", 1),
        "error": None,
    }


def context_for(refs, segments, limit=4000):
    """Relevant original context: the verified quotation plus its surrounding analyzed segment."""
    seen = {}
    for ref in refs:
        key = ref.get("segment_id")
        if key in seen:
            continue
        text = (segments.get(key) or {}).get("text") or ref.get("original_text", "")
        seen[key] = {
            "segment_id": key,
            "filename": ref.get("filename", ""),
            "verified_quote": ref.get("original_text", ""),
            "segment_text": text[:limit],
        }
    return list(seen.values())


def request_for(index, content, refs, segments):
    return {
        "index": index,
        "requirement": {
            "title": content["title"],
            "category": content["category"],
            "description": content["description"],
            "acceptance_criteria": content["acceptance_criteria"],
            "clarification_notes": content["clarification_notes"],
        },
        "verified_evidence": context_for(refs, segments),
    }


def weight(item):
    """Every serialized field counts, so one candidate cannot quietly exceed the batch budget."""
    return serialized(item[1]) + 200


async def assess(
    provider, target, rows, segments, budget, stage=None, usage=None, results=None, depth=0, group=None
):
    """Evaluate consolidated requirements in bounded batches.

    Results are written into `results` as each batch completes, so an outer deadline that stops
    this call still leaves every finished evaluation in place. A failed batch marks only its own
    rows, so extraction output is never discarded.
    """
    if results is None:
        results = [None] * len(rows)
    requests = (
        group
        if group is not None
        else [(i, request_for(i, content, refs, segments)) for i, (content, refs) in enumerate(rows)]
    )
    room = headroom("evaluate", Assessments, budget)
    groups = [requests] if group is not None else list(batches(requests, room, weight))
    for number, batch in enumerate(groups, 1):
        if stage and depth == 0:
            await stage(f"Evaluating context alignment {number}")
        index = {i for i, _ in batch}
        try:
            answer = await provider.template(
                target,
                "evaluate",
                [request for _, request in batch],
                Assessments,
                usage=usage,
                stage="evaluation",
            )
            seen = {}
            for assessment in answer.assessments:
                if assessment.index not in index or assessment.index in seen:
                    raise Problem("Provider returned invalid evaluation indices.", 502)
                seen[assessment.index] = assessment
            if len(seen) != len(index):
                raise Problem("Provider returned an incomplete evaluation batch.", 502)
            for i, _ in batch:
                content, refs = rows[i]
                results[i] = score(content, refs, seen[i], target)
        except Problem as exc:
            # An oversized batch is split; a single oversized candidate is marked unavailable
            # rather than dropped, truncated or allowed to fail the whole analysis.
            if exc.category in OVERSIZED and depth < getattr(target, "split_depth", 0):
                if len(batch) > 1:
                    middle = len(batch) // 2
                    for part in (batch[:middle], batch[middle:]):
                        await assess(
                            provider, target, rows, segments, budget, None, usage, results, depth + 1, part
                        )
                    continue
                for i, _ in batch:
                    results[i] = unavailable(
                        rows[i][0].get("version", 1),
                        "unavailable",
                        "This requirement is too large to evaluate within the model's context.",
                    )
                continue
            for i, _ in batch:
                results[i] = unavailable(rows[i][0].get("version", 1), "failed", exc.message)
    if depth == 0 and group is None:
        for i, result in enumerate(results):
            if result is None:
                results[i] = unavailable(
                    rows[i][0].get("version", 1), "unavailable", "Evaluation did not run."
                )
    return results
