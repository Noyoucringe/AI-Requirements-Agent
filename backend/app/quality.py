"""Versioned quality rubric for the provisional v1.0 enterprise template."""

from datetime import UTC, datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    ValidationError,
    model_validator,
)

from .providers import model_name, provider_name
from .requirement_template import EMPTY, REASON_QUESTION, TEMPLATE_VERSION, Template, cited, spelled

VERSION = "3.0"
WEIGHTS = {
    "user_story_structure": 10,
    "clarity": 15,
    "completeness": 15,
    "acceptance_criteria_quality": 20,
    "testability": 15,
    "positive_and_negative_scenarios": 10,
    "business_rules_and_validations": 5,
    "security_and_non_functional_requirements": 5,
    "consistency": 5,
}
DEFECTS = ("contradiction", "unrelated_behaviours", "unresolvable_ambiguity", "untestable")
REASON_LIMIT, ADVICE_LIMIT = 500, 8


def clipped(value):
    """An over-long sentence is shortened rather than costing the whole judgment."""
    return value.strip()[:REASON_LIMIT] if isinstance(value, str) else value


def first_few(value):
    if not isinstance(value, list):
        return value
    return [line for line in value if not isinstance(line, str) or line.strip()][:ADVICE_LIMIT]


Reason = Annotated[
    str,
    BeforeValidator(clipped),
    StringConstraints(strip_whitespace=True, min_length=1, max_length=REASON_LIMIT),
]
Defect = Annotated[
    Literal["contradiction", "unrelated_behaviours", "unresolvable_ambiguity", "untestable"],
    spelled(*DEFECTS),
]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class Judgment(Strict):
    points: int = Field(ge=0, le=20)
    reason: Reason


class Semantic(Strict):
    index: int = Field(ge=0)
    user_story_structure: Judgment
    clarity: Judgment
    completeness: Judgment
    acceptance_criteria_quality: Judgment
    testability: Judgment
    positive_and_negative_scenarios: Judgment
    business_rules_and_validations: Judgment
    security_and_non_functional_requirements: Judgment
    consistency: Judgment
    strengths: Annotated[list[Reason], BeforeValidator(first_few)] = Field(max_length=8)
    gaps: Annotated[list[Reason], BeforeValidator(first_few)] = Field(max_length=8)
    missing_scenarios: Annotated[list[Reason], BeforeValidator(first_few)] = Field(max_length=8)
    stakeholder_questions: Annotated[list[Reason], BeforeValidator(first_few)] = Field(max_length=8)
    assumptions: Annotated[list[Reason], BeforeValidator(first_few)] = Field(max_length=8)
    improved_user_story: Reason
    improved_acceptance_criteria: Annotated[list[Reason], BeforeValidator(first_few)] = Field(max_length=8)

    @model_validator(mode="after")
    def check_dimension_bounds(self):
        for name, maximum in WEIGHTS.items():
            if getattr(self, name).points > maximum:
                raise ValueError(f"{name} exceeds its rubric maximum.")
        return self

    material_defects: Annotated[list[Defect], AfterValidator(lambda found: list(dict.fromkeys(found)))] = (
        Field(max_length=16)
    )
    recommendations: Annotated[list[Reason], BeforeValidator(first_few)] = Field(max_length=ADVICE_LIMIT)


LIMITS = {
    "contradiction": (59, "Material internal contradiction prevents reliable implementation."),
    "unrelated_behaviours": (79, "Unrelated obligations need separate requirements."),
    "unresolvable_ambiguity": (59, "The obligation has multiple incompatible interpretations."),
    "untestable": (59, "No usable acceptance test defines success."),
}
#: The rubric judgment whose "absent" anchor describes each material defect.
IMPLIED = {
    "clarity": "unresolvable_ambiguity",
    "testability": "untestable",
    "consistency": "contradiction",
}


def blank(content, status="required", reason="Evaluation required."):
    template = content.get("template")
    version = template.get("template_version") if isinstance(template, dict) else None
    if template is None:
        status, reason = "legacy", "Canonical template was not recorded. Flat alignment remains available."
    return dict(
        evaluation_status=status,
        quality_score=None,
        classification=None,
        components={},
        original_total=None,
        score_caps=[],
        explanation=reason,
        missing_information=[],
        ambiguities=[],
        testability_findings=[],
        recommendations=[],
        rubric_version=VERSION,
        template_version=version,
        content_version=content.get("version", 1),
        evaluator_provider=None,
        evaluator_model=None,
        evaluated_at=None,
    )


#: Wording that means "not written yet", compared with trailing punctuation ignored.
PLACEHOLDERS = {
    "todo", "placeholder", "pending", "xxx", "tbc", "tba",
    "to be confirmed", "to be defined", "to be decided", "to be agreed",
}


def meaningful(value):
    if not isinstance(value, str):
        return False
    text = value.strip().casefold()
    plain = text.rstrip(" .!?:;,-")
    return bool(plain) and text not in EMPTY and plain not in EMPTY | PLACEHOLDERS


def classify(score):
    for floor, label in ((90, "Excellent"), (75, "Good"), (60, "Average"), (40, "Poor")):
        if score >= floor:
            return label
    return "Very Poor"


def assess_quality(content, refs, segments, semantic, target):
    result = blank(content)
    template = content.get("template")
    if template is None:
        return result
    if not isinstance(template, dict) or template.get("template_version") != TEMPLATE_VERSION:
        return blank(content, "unavailable", "Unsupported template version.")
    try:
        validated = Template.model_validate(template)
    except ValidationError:
        return blank(content, "unavailable", "Invalid template structure prevents assessment.")
    if semantic is None:
        return blank(content, "failed", "No valid semantic quality assessment was returned.")
    components, caps, missing, tests = {}, [], [], []

    def component(key, points, reason):
        components[key] = {"points": points, "maximum": WEIGHTS[key], "reason": reason}

    def cap(limit, reason):
        caps.append({"limit": limit, "reason": reason})

    for key in WEIGHTS:
        judgment = getattr(semantic, key)
        component(
            key,
            judgment.points,
            judgment.reason,
        )

    structural = sorted(key for key in Template.model_fields if template.get(key) is None)
    objects = validated.model_dump()
    for section in ("metadata", "business", "story", "clarifications"):
        for field, entry in objects[section].items():
            if not isinstance(entry, dict) or "state" not in entry:
                continue
            path = f"{section}.{field}"
            raw = (template.get(section) or {}).get(field)
            if entry["state"] == "tbd":
                missing.append(f"{path}: {entry['note']}")
            if (
                isinstance(raw, dict)
                and ("state" not in raw or raw["state"] != entry["state"])
                or entry["state"] == "not_applicable"
                and (not meaningful(entry["note"]) or entry["note"] == REASON_QUESTION)
                or entry["value"]
                and not meaningful(entry["value"])
            ):
                structural.append(f"{path}: invalid value or state")
    for section, key in (("functional", "ref"), ("workflow", "step"), ("criteria", "ref")):
        ids = [str(row[key]).casefold() for row in template.get(section) or []]
        if len(ids) != len(set(ids)):
            structural.append(f"{section}: duplicate identifiers")
    if structural:
        cap(79, "Invalid mandatory structure: " + ", ".join(structural))
    behaviour = any(meaningful(r.behaviour) for r in validated.functional)

    def covered(entry):
        return meaningful(entry.value) or (
            entry.state == "not_applicable" and meaningful(entry.note) and entry.note != REASON_QUESTION
        )

    story = validated.story
    parts = [covered(entry) for entry in (story.as_a, story.i_want_to, story.so_that)]
    story_limit = sum(points for present, points in zip(parts, (3, 4, 3)) if present)
    detail = components["user_story_structure"]
    if detail["points"] > story_limit:
        absent_parts = [name for name, present in zip(("actor", "goal", "benefit"), parts) if not present]
        component("user_story_structure", story_limit, detail["reason"] + " Missing: " + ", ".join(absent_parts))
    if not behaviour:
        cap(39, "No actionable functional behaviour.")
        missing.append("Core behaviour is missing.")
        component("completeness", 0, "No actionable functional behaviour.")
    triples = [
        tuple(getattr(c, k).strip().casefold() for k in ("given", "when", "then")) for c in validated.criteria
    ]
    usable = sum(all(meaningful(v) for v in triple) for triple in triples)
    if not usable:
        cap(*LIMITS["untestable"])
        tests.append("No complete Given–When–Then criterion.")
    if usable < len(triples):
        tests.append("Incomplete Given–When–Then fields.")
    if len(set(triples)) < len(triples):
        tests.append("Repeated acceptance criteria.")
    if tests:
        j = components["acceptance_criteria_quality"]
        component("acceptance_criteria_quality", min(j["points"], 10 if usable else 0), " ".join([j["reason"], *tests]))
    verified = {
        r.get("segment_id")
        for r in refs
        if r.get("original_text")
        and r["original_text"] in segments.get(r.get("segment_id"), {}).get("text", "")
    }
    invalid = (cited(objects) | {r.get("segment_id") for r in refs}) - segments.keys()
    if invalid or not verified:
        missing.append("Unknown segment references." if invalid else "No verifiable quotation.")
    # An absent judgment describes the same condition as its defect, so it carries that ceiling
    # even when the evaluator did not also flag the defect.
    implied = [IMPLIED[key] for key in IMPLIED if getattr(semantic, key).points == 0]
    for defect in dict.fromkeys([*semantic.material_defects, *implied]):
        limit, reason = LIMITS[defect]
        if {"limit": limit, "reason": reason} not in caps:
            cap(limit, reason)
    total = sum(c["points"] for c in components.values())
    final = max(1, min([total, *(c["limit"] for c in caps)]))
    return dict(
        result,
        evaluation_status="evaluated",
        quality_score=final,
        classification=classify(final),
        original_total=total,
        components=components,
        score_caps=caps,
        missing_information=missing,
        ambiguities=[semantic.clarity.reason] if semantic.clarity.points < WEIGHTS["clarity"] else [],
        testability_findings=tests
        + ([semantic.testability.reason] if semantic.testability.points < WEIGHTS["testability"] else []),
        recommendations=semantic.recommendations,
        **semantic.model_dump(include={"strengths", "gaps", "missing_scenarios", "stakeholder_questions",
                                       "assumptions", "improved_user_story", "improved_acceptance_criteria"}),
        readiness=("Ready" if final >= 90 else "Needs Minor Refinement" if final >= 75
                   else "Needs Major Refinement" if final >= 60 else "Not Ready"),
        explanation=(
            "Score limited by: " + "; ".join(c["reason"] for c in caps if c["limit"] <= total)
            if final < total
            else ""
        ),
        evaluated_at=datetime.now(UTC),
        evaluator_provider=provider_name(target),
        evaluator_model=model_name(target),
    )
