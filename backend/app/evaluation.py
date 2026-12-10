"""Heuristic Context Alignment Score: rubric, deterministic safeguards and batch evaluation.

The score is a review aid computed from evaluator-supplied rubric components. It is not a
calibrated probability of correctness and never changes a requirement's review status.
"""

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import BeforeValidator, Field, OnErrorOmit, model_validator

from . import quality
from .ai import OVERSIZED, batches, headroom, serialized
from .budget import EXHAUSTED
from .models import Assessment, Assessments, Body, Problem, Strict
from .providers import model_name, provider_name, sized
from .quality import Semantic
from .requirement_template import cited, spelled

EVALUATION_VERSION = 2
CLAIM_LIMIT = 50
#: Limit on each free-text list of an assessment (see models.Assessment).
LIST_LIMIT = 20
#: Claim findings that limit a score, most serious first.
LIMITING = ("contradiction", "unsupported", "uncertain")


class Claim(Strict):
    field: Body
    finding: Body
    status: Annotated[
        Literal["supported", "inferred", "suggested", "unsupported", "contradiction", "uncertain"],
        spelled("supported", "inferred", "suggested", *LIMITING),
    ]


def worst_first(claims):
    """An over-long list is cut, never at the expense of a finding that limits the score."""
    if not isinstance(claims, list) or len(claims) <= CLAIM_LIMIT:
        return claims

    def rank(claim):
        status = str(claim.get("status", "")).strip().casefold() if isinstance(claim, dict) else ""
        return LIMITING.index(status) if status in LIMITING else len(LIMITING)

    return sorted(claims, key=rank)[:CLAIM_LIMIT]


class TemplateAlignment(Assessment):
    claims: Annotated[list[Claim], BeforeValidator(worst_first)] = Field(
        min_length=1, max_length=CLAIM_LIMIT
    )

    @model_validator(mode="before")
    @classmethod
    def tidy(cls, data):
        """Blank list lines are dropped and over-long free-text lists are cut to their limit.

        Each of these lists is needed only as a non-empty signal or for display, so no score
        changes. The claims, which do set scores, are never cut here.
        """
        if not isinstance(data, dict):
            return data
        tidied = dict(data)
        for name in ("assumptions", "unsupported_claims", "clarification_questions"):
            value = tidied.get(name)
            if isinstance(value, list):
                tidied[name] = [v for v in value if not isinstance(v, str) or v.strip()][:LIST_LIMIT]
        return tidied


class Combined(Strict):
    assessments: list[OnErrorOmit[TemplateAlignment]] = Field(default_factory=list, max_length=100)
    quality: list[OnErrorOmit[Semantic]] = Field(default_factory=list, max_length=100)

    @model_validator(mode="after")
    def some_valid_results(self):
        if not self.assessments and not self.quality:
            raise ValueError("No valid assessment results.")
        return self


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
        applied.append((NO_EVIDENCE_CAP, "No verified source evidence, so grounding cannot be confirmed."))
    if assessment.unsupported_claims or UNVERIFIED_NOTE in notes:
        applied.append((UNSUPPORTED_CAP, "Material unsupported claims or unverified quotations remain."))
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
    findings = getattr(assessment, "claims", [])
    claims.extend(
        c.finding
        for c in findings
        if c.status in {"unsupported", "contradiction"} and c.finding not in claims
    )
    assessment = assessment.model_copy(update={"unsupported_claims": claims})
    applied = caps(content, refs, assessment)
    if any(c.status == "contradiction" for c in findings):
        applied.append((39, "A template assertion contradicts its source."))
    if any(c.status == "uncertain" for c in findings):
        applied.append((ASSUMPTION_CAP, "Insufficient evidence for one or more template claims."))
    final = min([total, *[limit for limit, _ in applied]])
    return {
        "evaluation_status": "evaluated",
        "alignment_score": final,
        "alignment_band": band(final),
        "alignment_reason": assessment.alignment_reason,
        "components": components,
        "assumptions": list(assessment.assumptions),
        "claim_findings": [c.model_dump() for c in findings],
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


def compact(node):
    """The template without what carries no information: unknown entries and empty values."""
    if isinstance(node, dict):
        if node.get("state") == "tbd" and not node.get("value"):
            return None
        kept = {key: compact(value) for key, value in node.items()}
        return {key: value for key, value in kept.items() if value not in (None, "", [], {})} or None
    if isinstance(node, list):
        return [value for value in map(compact, node) if value not in (None, "", [], {})]
    return node


def shared(requests):
    """Give each segment's text once per request; later references name the segment only."""
    seen = set()
    found = []
    for request in requests:
        request = dict(request)
        for name in ("cited_context", "verified_evidence", "related_context"):
            rows = []
            for row in request.get(name, []):
                if row["segment_id"] in seen:
                    row = {k: v for k, v in row.items() if k != "segment_text"}
                    if name == "related_context":
                        row = {"segment_id": row["segment_id"]}
                else:
                    seen.add(row["segment_id"])
                rows.append(row)
            if name in request:
                request[name] = rows
        found.append(request)
    return found


def related_for(corpus, content, refs, cfg):
    """Passages from the same analysis worth checking this requirement against."""
    template = content.get("template") or {}
    actor = ((template.get("story") or {}).get("as_a") or {}).get("value", "")
    query = " ".join(
        [content["title"], content["description"], actor,
         *(c.get("description", "") for c in content.get("acceptance_criteria", []))]
    )
    anchors = {r.get("segment_id") for r in refs}
    return corpus.search(
        query,
        exclude=anchors | cited(template),
        top_k=cfg.rag_top_k,
        max_characters=cfg.rag_context_characters,
        anchors=anchors,
    )


def retrieved(passages, sources):
    """Where the supplemental passages came from, without copying their text."""
    return [
        {"segment_id": p["segment_id"], "reference": p["reference"],
         "filename": (sources.get(p["source_id"]) or {}).get("filename", "")}
        for p in passages
    ]


def request_for(index, content, refs, segments, related=()):
    template = content.get("template")
    linked = cited(template) if template else set()
    requirement = {
        "title": content["title"],
        "template": compact(template) if template else template,
        "description": content["description"],
        "clarification_notes": content["clarification_notes"],
    }
    if not template:
        # A standardized record states its criteria in the template; only legacy ones need this.
        requirement["acceptance_criteria"] = content["acceptance_criteria"]
    request = {
        "cited_context": [
            {"segment_id": key, "segment_text": segments[key]["text"][:4000]}
            for key in sorted(linked - {r.get("segment_id") for r in refs})
            if key in segments
        ],
        "index": index,
        "requirement": requirement,
        # Verified quotations are mandatory: batches are split to fit them, never trimmed.
        "verified_evidence": context_for(refs, segments),
    }
    if related:
        request["related_context"] = [
            {"segment_id": r["segment_id"], "segment_text": r["segment_text"]} for r in related
        ]
    return request


def weight(item):
    """Every serialized field counts, so one candidate cannot quietly exceed the batch budget."""
    return serialized(item[1]) + 200


async def assess(
    provider,
    target,
    rows,
    segments,
    budget,
    stage=None,
    usage=None,
    results=None,
    depth=0,
    group=None,
    quality_results=None,
    related=None,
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
        else [
            (i, request_for(i, content, refs, segments, related[i] if related else ()))
            for i, (content, refs) in enumerate(rows)
        ]
    )
    schema = Combined if any(c.get("template") is not None for c, _ in rows) else Assessments
    room = headroom("evaluate", schema, budget)
    most = getattr(target, "evaluation_batch_size", 4)
    groups = [requests] if group is not None else [
        part[start : start + most]
        for part in batches(requests, room, weight)
        for start in range(0, len(part), most)
    ]
    for number, batch in enumerate(groups, 1):
        if stage and depth == 0:
            await stage(f"Evaluating context alignment {number}")
        index = {i for i, _ in batch}
        try:
            payload = shared([request for _, request in batch])
            # Room for each answer, not the whole allowance for a short one.
            allowance = sized(target, 1500 + 2500 * len(batch))
            try:
                answer = await provider.template(
                    allowance, "evaluate", payload, schema, usage=usage, stage="evaluation"
                )
            except Problem as exc:
                # A lone requirement cannot be split, so a cut-off reply gets the full allowance once.
                if exc.category != "output_truncated" or len(batch) > 1 or allowance == target:
                    raise
                answer = await provider.template(
                    target, "evaluate", payload, schema, usage=usage, stage="evaluation"
                )
            if quality_results is not None:
                judgments = getattr(answer, "quality", [])
                # A judgment counts only when its index names one requirement of this batch, and
                # only once. Any other index means the evaluator renumbered its answers, so none
                # of them can be attributed to a requirement.
                numbered = [q.index for q in judgments]
                trusted = len(set(numbered)) == len(numbered) and set(numbered) <= index
                for i, _ in batch:
                    matches = [q for q in judgments if q.index == i]
                    content, refs = rows[i]
                    quality_results[i] = quality.assess_quality(
                        content, refs, segments, matches[0] if trusted and len(matches) == 1 else None, target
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
                            provider,
                            target,
                            rows,
                            segments,
                            budget,
                            None,
                            usage,
                            results,
                            depth + 1,
                            part,
                            quality_results,
                            related,
                        )
                    continue
                cut_off = exc.category == "output_truncated"
                for i, _ in batch:
                    results[i] = unavailable(
                        rows[i][0].get("version", 1),
                        "unavailable",
                        "The evaluator's reply was cut off at the model's output limit, so this requirement "
                        "was not scored. Use Reevaluate."
                        if cut_off
                        else "This requirement is too large to evaluate within the model's context.",
                    )
                continue
            for i, _ in batch:
                results[i] = unavailable(rows[i][0].get("version", 1), "failed", exc.message)
            if exc.category in {"quota_exhausted", EXHAUSTED}:
                for i, _ in requests:
                    if results[i] is None:
                        results[i] = unavailable(rows[i][0].get("version", 1), "unavailable", exc.message)
                break
    if depth == 0 and group is None:
        for i, result in enumerate(results):
            if result is None:
                results[i] = unavailable(
                    rows[i][0].get("version", 1), "unavailable", "Evaluation did not run."
                )
    return results
