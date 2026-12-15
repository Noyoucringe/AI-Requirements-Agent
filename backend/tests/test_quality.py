import asyncio
import json
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from pymongo import MongoClient

from backend.app import schema
from backend.app.db import Store
from backend.app.evaluation import Combined, assess, compact, request_for
from backend.app.main import make_app
from backend.app.models import Guard, Problem
from backend.app.quality import WEIGHTS, Semantic, assess_quality, classify
from backend.app.requirement_template import Template

from .support import BASE, QUALITY_REPORT
from .test_evaluation import FULL, TARGET, analyze_one


def entry(value):
    return {"state": "stated", "value": value} if value else {"state": "tbd"}


def inputs(case):
    x = case["input"]
    metadata = {"business_owner": entry(x.get("owner", ""))}
    if x.get("module") == "not_applicable":
        metadata["module"] = {"state": "not_applicable", "note": "Standalone depot scanner."}
    template = Template.model_validate(
        {
            "metadata": metadata,
            "business": {"objective": entry(x["value"])},
            "story": {"as_a": entry(x["actor"]), "i_want_to": entry(x["goal"]), "so_that": entry(x["value"])},
            "functional": [{"ref": "F1", "behaviour": x["behaviour"], "sources": ["s"]}],
            "criteria": [{"ref": "C1", **{key: x[key] for key in ("given", "when", "then")}}],
        }
    ).model_dump()
    content = {
        "title": "Parcel receipt",
        "description": x["behaviour"],
        "acceptance_criteria": [],
        "clarification_notes": [],
        "template": template,
    }
    semantic = Semantic(
        index=0,
        **{
            k: {"points": {"met": WEIGHTS[k], "partial": WEIGHTS[k] // 2, "absent": 0}[case["reviewer_levels"].get(k, "met")], "reason": case["rationale"]}
            for k in WEIGHTS
        },
        material_defects=case["material_defects"],
        **QUALITY_REPORT, recommendations=[],
    )
    return (
        content,
        [{"segment_id": "s", "original_text": x["source"]}],
        {"s": {"text": x["source"]}},
        semantic,
    )


CASES = [
    case
    for path in sorted((Path(__file__).resolve().parents[2] / "samples/quality").glob("*.json"))
    for case in json.loads(path.read_text())
]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["id"])
def test_synthetic_reference(case):
    content, refs, segments, judgment = inputs(case)
    result = assess_quality(content, refs, segments, judgment, TARGET)
    low, high = case["quality_range"]
    assert low <= result["quality_score"] <= high
    assert result["original_total"] == sum(x["points"] for x in result["components"].values())
    assert result["classification"] == classify(result["quality_score"])


def test_structure_and_references():
    content, refs, segments, judgment = inputs(CASES[0])
    t = content["template"]
    t["criteria"] *= 2
    del t["workflow"]
    t["functional"][0]["sources"] = ["foreign"]
    result = assess_quality(content, refs, segments, judgment, TARGET)
    assert result["quality_score"] <= 79
    assert "Unknown segment references." in result["missing_information"]
    assert any("duplicate identifiers" in cap["reason"] for cap in result["score_caps"])
    assert "Repeated acceptance criteria." in result["testability_findings"]
    assert (
        assess_quality(dict(content, template=None), refs, segments, judgment, TARGET)["evaluation_status"]
        == "legacy"
    )


@pytest.mark.parametrize("broken", ["quality", "alignment", None])
def test_combined_batch_isolates_assessments(broken):
    content, refs, segments, judgment = inputs(next(c for c in CASES if c["id"] == "unsupported-owner"))

    class Provider:
        calls = 0

        async def template(self, target, name, payload, schema, **kwargs):
            self.calls += 1
            assert (
                payload[0]["requirement"]["template"]["metadata"]["business_owner"]["value"]
                == "Regional Treasury Director"
            )
            alignment = {
                "index": 0,
                "components": FULL,
                "alignment_reason": "Owner is unsupported.",
                "claims": [
                    {
                        "field": "metadata.business_owner",
                        "status": "unsupported",
                        "finding": "Source does not name an owner.",
                    }
                ],
            }
            assert schema is Combined
            return schema.model_validate(
                {
                    "assessments": [{} if broken == "alignment" else alignment],
                    "quality": [{} if broken == "quality" else judgment.model_dump()],
                }
            )

    provider = Provider()
    qualities = [None]
    alignment = asyncio.run(
        assess(provider, TARGET, [(content, refs)], segments, 10000, quality_results=qualities)
    )[0]
    assert provider.calls == 1
    assert alignment["alignment_score"] == (None if broken == "alignment" else 89)
    assert qualities[0]["quality_score"] == (None if broken == "quality" else 100)


@pytest.mark.parametrize(
    "name, claim_status, expected_alignment",
    [
        ("reversed-policy", "contradiction", 39),
        ("grounded-poor", "supported", 100),
    ],
)
def test_independent_scales(name, claim_status, expected_alignment):
    from backend.app.evaluation import TemplateAlignment, score

    case = next(c for c in CASES if c["id"] == name)
    content, refs, segments, judgment = inputs(case)
    alignment = TemplateAlignment(
        index=0,
        components=FULL,
        alignment_reason=case["rationale"],
        claims=[{"field": "functional", "status": claim_status, "finding": case["rationale"]}],
    )
    quality = assess_quality(content, refs, segments, judgment, TARGET)
    assert score(content, refs, alignment, TARGET)["alignment_score"] == expected_alignment
    assert case["quality_range"][0] <= quality["quality_score"] <= case["quality_range"][1]


def test_bounds_and_missing_information_policy():
    from pydantic import ValidationError

    from backend.app.quality import WEIGHTS

    assert sum(WEIGHTS.values()) == 100
    content, refs, segments, judgment = inputs(next(c for c in CASES if c["id"] == "legitimate-unknowns"))
    result = assess_quality(content, refs, segments, judgment, TARGET)
    assert any("business_analyst" in finding for finding in result["missing_information"])
    assert not any("metadata.module" in finding for finding in result["missing_information"])
    assert result["components"]["security_and_non_functional_requirements"]["points"] == 5
    with pytest.raises(ValidationError):
        Semantic.model_validate(dict(judgment.model_dump(), clarity={"points": 16, "reason": "x"}))


# --- Lifecycle of the two assessments -------------------------------------------------------

#: Where each half is stored, and the field holding its score.
HALVES = {"alignment": ("evaluation", "alignment_score"), "quality": ("quality_evaluation", "quality_score")}


def guard(row):
    return {"expected_status": row["status"], "version": row["version"], "sequence": row["sequence"]}


def reassess(client, row):
    answer = client.post(f"/api/requirements/{row['requirement_id']}/reevaluation", json=guard(row))
    assert answer.status_code == 200, answer.text
    return answer.json()


def revise(client, row):
    keys = ("title", "description", "acceptance_criteria", "clarification_notes", "template")
    content = dict({k: row[k] for k in keys}, description="Renew an active loan online.")
    answer = client.post(
        f"/api/requirements/{row['requirement_id']}/revision", json=dict(guard(row), content=content)
    )
    assert answer.status_code == 200, answer.text
    return answer.json()


@pytest.mark.parametrize("broken", ["alignment", "quality"])
def test_each_assessment_fails_and_recovers_on_its_own(cfg, provider_server, broken):
    key, points = HALVES[broken]
    other, other_points = HALVES["quality" if broken == "alignment" else "alignment"]
    provider_server[1]["eval_break"] = broken
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        row = analyze_one(c)[1][0]
        assert row[key]["evaluation_status"] == "failed" and row[key][points] is None
        assert row[other]["evaluation_status"] == "evaluated" and row[other][other_points] == 100

        provider_server[1]["eval_break"] = None
        row = reassess(c, row)
        for name, score_field in HALVES.values():
            assert row[name]["evaluation_status"] == "evaluated" and row[name][score_field] == 100
            assert row[name]["content_version"] == row["version"] == 1

        # A later attempt that loses one half keeps the good result for this same version.
        provider_server[1]["eval_break"] = broken
        row = reassess(c, row)
        assert row[key]["evaluation_status"] == "evaluated" and row[key][points] == 100
        assert row[key]["last_failure"]
        assert row[other]["evaluation_status"] == "evaluated" and not row[other].get("last_failure")

        # Never across versions: after an edit the old score is gone, not carried forward.
        row = revise(c, row)
        for name, score_field in HALVES.values():
            assert row[name]["evaluation_status"] == "required" and row[name][score_field] is None
            assert row[name]["content_version"] == 2
        row = reassess(c, row)
        assert row[key]["evaluation_status"] == "failed" and row[key][points] is None
        assert row[key]["content_version"] == 2 and not row[key].get("last_failure")

        events = c.get(f"/api/requirements/{row['requirement_id']}/history").json()
        edit = next(e for e in events if e["action"] == "revised")
        assert edit["previous_evaluation"]["alignment_score"] == 100
        assert edit["previous_quality_evaluation"]["quality_score"] == 100


def test_a_result_for_another_version_is_never_stored(cfg, provider_server):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        row = analyze_one(c)[1][0]

    async def attempt():
        store = Store(cfg)
        try:
            alignment, quality = row["evaluation"], row["quality_evaluation"]
            for pair in (
                (dict(alignment, content_version=2), quality),
                (alignment, dict(quality, content_version=2)),
            ):
                with pytest.raises(Problem, match="does not match the review version"):
                    await store.apply_evaluation(
                        row["requirement_id"], Guard(**guard(row)), pair[0], quality_evaluation=pair[1]
                    )
        finally:
            await store.client.close()

    asyncio.run(attempt())


def test_approval_freezes_both_assessments(cfg, provider_server):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        row = analyze_one(c)[1][0]
        base = f"/api/requirements/{row['requirement_id']}"
        c.post(base + "/decision", json=dict(guard(row), status="approved")).raise_for_status()
        frozen, history = c.get(base).json(), c.get(base + "/history").json()
        assert frozen["quality_evaluation"]["quality_score"] == 100
        keys = ("title", "description", "acceptance_criteria", "clarification_notes", "template")
        content = {k: frozen[k] for k in keys}
        for suffix, body in (
            ("/reevaluation", guard(frozen)),
            ("/revision", dict(guard(frozen), content=content)),
            ("/proposal", dict(guard(frozen), instructions="Shorten")),
            ("/decision", dict(guard(frozen), status="rejected", reason="Not needed.")),
        ):
            assert c.post(base + suffix, json=body).status_code == 409, suffix
        assert c.get(base).json() == frozen
        assert c.get(base + "/history").json() == history


V4_MIGRATIONS = [
    "session-numbers", "organization", "session-counts", "evaluations", "identities", "accounts", "project-owners",
]


def test_upgrade_from_schema_four_adds_null_templates_and_legacy_blocks(cfg, provider_server):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        rows = [analyze_one(c)[1][0] for _ in range(3)]
        c.post(
            f"/api/requirements/{rows[2]['requirement_id']}/decision",
            json=dict(guard(rows[2]), status="approved"),
        ).raise_for_status()
    with MongoClient(cfg.mongodb_uri.get_secret_value(), tz_aware=True) as mongo:
        db = mongo[cfg.mongodb_database]
        # The shape of a schema 4 workspace: no record has a template or a quality block.
        db.requirements.update_many({}, {"$unset": {"template": "", "quality_evaluation": ""}})
        db.schema_metadata.update_one({"_id": "schema"}, {"$set": {"version": 4, "migrations": V4_MIGRATIONS}})
        before = {d["requirement_id"]: d for d in db.requirements.find({})}
        revisions = list(db.requirement_revisions.find({}).sort("_id"))
        with TestClient(make_app(cfg), base_url="http://localhost"):
            pass
        after = {d["requirement_id"]: d for d in db.requirements.find({})}
        blocks = {rid: d.pop("quality_evaluation") for rid, d in after.items()}
        assert {b["evaluation_status"] for b in blocks.values()} == {"legacy"}
        assert all(d.pop("template") is None for d in after.values())
        # Additive: apart from the two new fields, every record is unchanged.
        assert after == before
        assert list(db.requirement_revisions.find({}).sort("_id")) == revisions
        meta = db.schema_metadata.find_one({"_id": "schema"})
        assert meta["version"] == schema.SCHEMA_VERSION
        assert set(V4_MIGRATIONS) | {"requirement-template", "quality-assessment"} <= set(meta["migrations"])
        with TestClient(make_app(cfg), base_url="http://localhost"):
            pass
        assert {d["requirement_id"]: d["quality_evaluation"] for d in db.requirements.find({})} == blocks


def test_upgrade_from_schema_five_marks_unassessed_records(cfg, provider_server):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        pending, approved = (analyze_one(c)[1][0] for _ in range(2))
        c.post(
            f"/api/requirements/{approved['requirement_id']}/decision",
            json=dict(guard(approved), status="approved"),
        ).raise_for_status()
    with MongoClient(cfg.mongodb_uri.get_secret_value(), tz_aware=True) as mongo:
        db = mongo[cfg.mongodb_database]
        # Schema 5 had templates but no quality blocks.
        db.requirements.update_many({}, {"$unset": {"quality_evaluation": ""}})
        db.schema_metadata.update_one(
            {"_id": "schema"}, {"$set": {"version": 5, "migrations": V4_MIGRATIONS + ["requirement-template"]}}
        )
        with TestClient(make_app(cfg), base_url="http://localhost"):
            pass
        blocks = {d["requirement_id"]: d["quality_evaluation"] for d in db.requirements.find({})}
    assert blocks[pending["requirement_id"]]["evaluation_status"] == "required"
    frozen = blocks[approved["requirement_id"]]
    assert frozen["evaluation_status"] == "unavailable"
    assert "Approved" in frozen["explanation"]


# --- What the evaluator is given ------------------------------------------------------------


def test_the_evaluator_receives_the_whole_template_and_every_cited_segment(cfg, provider_server):
    segments = {"s.1": {"text": "renew"}, "s.2": {"text": "Only staff may waive fines."}}
    content = json.loads(json.dumps(BASE))
    content["template"]["criteria"][0]["sources"] = ["s.2", "elsewhere.9"]
    refs = [{"segment_id": "s.1", "filename": "brief", "original_text": "renew"}]
    sent = request_for(0, content, refs, segments)
    # Everything the record states is sent; unknown entries and empty values are left out.
    assert sent["requirement"]["template"] == compact(content["template"])
    assert sent["requirement"]["template"]["criteria"][0]["then"] == content["template"]["criteria"][0]["then"]
    assert sent["cited_context"] == [{"segment_id": "s.2", "segment_text": "Only staff may waive fines."}]
    assert [e["segment_id"] for e in sent["verified_evidence"]] == ["s.1"]

    # A reevaluation reads cited segments from this analysis only.
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        other = analyze_one(c, text="Another analysis: members renew films.")[1][0]
        row = analyze_one(c, text="Members must renew library books.\n\nStaff may waive fines.")[1][0]
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            db = mongo[cfg.mongodb_database]
            mine = [s["segment_id"] for s in db.source_segments.find({"session_id": row["session_id"]})]
            unused = [s for s in mine if s not in {r["segment_id"] for r in row["sources"]}]
            foreign = other["sources"][0]["segment_id"]
            db.requirements.update_one(
                {"requirement_id": row["requirement_id"]},
                {"$set": {"template.functional.0.sources": unused + [foreign]}},
            )
        assert unused, "the second paragraph should not already be quoted evidence"
        reassess(c, row)
        payload = provider_server[1]["evaluation_request"][0]
        assert [s["segment_id"] for s in payload["cited_context"]] == sorted(unused)
        assert "films" not in json.dumps(payload)


def test_harmless_variations_do_not_discard_an_assessment():
    claims = [{"field": f"f{i}", "status": "Supported", "finding": "ok"} for i in range(60)]
    claims.append({"field": "metadata.priority", "status": "Contradiction", "finding": "reversed"})
    judgment = {"points": 4, "reason": "x" * 700}
    answer = Combined.model_validate_json(
        json.dumps(
            {
                "assessments": [
                    {"index": 0, "components": FULL, "alignment_reason": "r", "claims": claims}
                ],
                "quality": [
                    {
                        "index": 0,
                        **{k: judgment for k in WEIGHTS},
                        **QUALITY_REPORT, "material_defects": ["Unrelated behaviours", "unrelated_behaviours"],
                        "recommendations": [f"step {i}" for i in range(12)],
                    }
                ],
            }
        )
    )
    kept = answer.assessments[0].claims
    # The list is trimmed, never at the expense of a contradiction.
    assert len(kept) == 50 and kept[0].status == "contradiction"
    semantic = answer.quality[0]
    assert semantic.clarity.points == 4 and len(semantic.clarity.reason) == 500
    assert semantic.material_defects == ["unrelated_behaviours"] and len(semantic.recommendations) == 8


# --- Defects found in the final review -----------------------------------------------------

class Canned:
    """A provider that answers every batch with one fixed payload."""

    def __init__(self, payload):
        self.payload = payload

    async def template(self, target, name, requests, schema, usage=None, stage=None):
        return schema.model_validate(self.payload)


JUDGMENTS = WEIGHTS


def aligned(index):
    return {
        "index": index,
        "components": FULL,
        "alignment_reason": "The cited segment states the obligation.",
        "claims": [{"field": "functional", "status": "supported", "finding": "Quoted."}],
    }


def judged(index, **levels):
    return {
        "index": index,
        **{key: {"points": 0 if levels.get(key) == "absent" else WEIGHTS[key], "reason": "Fixture anchor."} for key in JUDGMENTS},
        **QUALITY_REPORT, "material_defects": [],
        "recommendations": [],
    }


def evidence():
    text = "Members must renew library books online."
    return [{"segment_id": "s.1", "filename": "brief", "original_text": text}], {"s.1": {"text": text}}


def test_renumbered_judgments_never_reach_another_requirement():
    rows = [(dict(BASE, version=1), []), (dict(BASE, version=1, title="Second loan"), [])]
    qualities = [None, None]
    answer = {"assessments": [aligned(1), aligned(2)], "quality": [judged(1), judged(2)]}
    results = asyncio.run(assess(Canned(answer), TARGET, rows, {}, 40000, quality_results=qualities))
    assert [r["evaluation_status"] for r in results] == ["failed", "failed"]
    assert [q["evaluation_status"] for q in qualities] == ["failed", "failed"]


def test_slips_in_lists_never_discard_an_assessment():
    item = dict(
        aligned(0),
        assumptions=["", "Assumption: the logo sits in the header."],
        unsupported_claims=[f"Unsupported {n}." for n in range(25)],
        clarification_questions=[f"Question {n}?" for n in range(21)],
    )
    kept = Combined.model_validate({"assessments": [item], "quality": []}).assessments[0]
    assert kept.assumptions == ["Assumption: the logo sits in the header."]
    assert len(kept.unsupported_claims) == 20 and len(kept.clarification_questions) == 20


def test_approving_unassessed_content_closes_both_blocks(cfg, provider_server):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        revised = revise(c, analyze_one(c)[1][0])
        assert revised["quality_evaluation"]["evaluation_status"] == "required"
        base = f"/api/requirements/{revised['requirement_id']}"
        c.post(base + "/decision", json=dict(guard(revised), status="approved")).raise_for_status()
        frozen = c.get(base).json()
        reason = "Approved before this content was assessed."
        assert frozen["evaluation"]["evaluation_status"] == "unavailable"
        assert frozen["evaluation"]["error"] == reason
        assert frozen["quality_evaluation"]["evaluation_status"] == "unavailable"
        assert frozen["quality_evaluation"]["explanation"] == reason
        last = c.get(base + "/history").json()[-1]
        assert last["quality_evaluation"]["evaluation_status"] == "unavailable"


def test_an_absent_judgment_carries_the_ceiling_of_its_defect():
    refs, segments = evidence()
    semantic = Semantic.model_validate(judged(0, consistency="absent"))
    result = assess_quality(dict(BASE, version=1), refs, segments, semantic, TARGET)
    assert result["quality_score"] == 59
    assert any(cap["limit"] == 59 for cap in result["score_caps"])


@pytest.mark.parametrize("word", ["TBC", "TBD.", "To be confirmed"])
def test_placeholder_wording_is_neither_behaviour_nor_a_test(word):
    template = json.loads(json.dumps(BASE["template"]))
    template["functional"][0]["behaviour"] = word
    for criterion in template["criteria"]:
        criterion.update(given=word, when=word, then=word)
    refs, segments = evidence()
    result = assess_quality(
        dict(BASE, version=1, template=template), refs, segments, Semantic.model_validate(judged(0)), TARGET
    )
    assert result["quality_score"] <= 39
    assert "No actionable functional behaviour." in [cap["reason"] for cap in result["score_caps"]]

@pytest.mark.parametrize(("points", "score", "band", "readiness"), [
    ([10, 15, 15, 19, 14, 10, 5, 4, 4], 96, "Excellent", "Ready"),
    ([7, 4, 3, 3, 2, 2, 1, 1, 1], 24, "Very Poor", "Not Ready"),
    ([0] * 9, 1, "Very Poor", "Not Ready"),
])
def test_framework_examples(points, score, band, readiness):
    content, refs, segments, judgment = inputs(CASES[0])
    payload = judgment.model_dump()
    for dimension, value in zip(WEIGHTS, points, strict=True):
        payload[dimension]["points"] = value
    result = assess_quality(content, refs, segments, Semantic.model_validate(payload), TARGET)
    assert result["original_total"] == sum(points)
    assert (result["quality_score"], result["classification"], result["readiness"]) == (score, band, readiness)
    assert result["improved_user_story"] == QUALITY_REPORT["improved_user_story"]
