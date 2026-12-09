import asyncio

import pytest
from fastapi.testclient import TestClient
from pymongo import MongoClient

from backend.app.config import Settings
from backend.app.db import Store
from backend.app.evaluation import ASSUMPTION_CAP, NO_EVIDENCE_CAP, UNSUPPORTED_CAP, assess
from backend.app.main import make_app
from backend.app.models import Assessment, Assessments, Guard, Problem
from backend.benchmark import accuracy, benchmark, match

from .support import BASE, CANDIDATE, context_for
from .test_workflow import wait

FULL = {
    "source_grounding": 40,
    "semantic_faithfulness": 30,
    "specificity": 20,
    "assumption_independence": 10,
}


def analyze_one(client, state=None, text="Members must renew library books."):
    if state is not None:
        pass
    sid = client.post("/api/analyses", data={**context_for(client), "context": text}).json()[
        "session_id"
    ]
    info = wait(client, sid)
    assert info["status"] == "completed", info
    rows = client.get("/api/requirements", params={"session_id": sid}).json()
    return sid, rows


def row(content=None, refs=1):
    body = dict(BASE, **(content or {}))
    sources = [{"segment_id": "s.1", "filename": "brief", "original_text": "renew"}] * refs
    return (body, sources[:refs])


class Stub:
    """Mocked inference. No network, no provider quota."""

    def __init__(self, assessments=None, fail=None):
        self.assessments = assessments
        self.fail = fail
        self.calls = 0

    async def template(self, model, name, data, schema, usage=None, stage="inference"):
        self.calls += 1
        if name == "evaluate":
            if self.fail:
                raise Problem(self.fail, 502)
            return Assessments(assessments=self.assessments(data))
        if name == "extract":
            return schema(
                session_title="Library Management System",
                summary="Renewals.",
                requirements=[
                    dict(
                        CANDIDATE,
                        evidence=[{"segment_id": item["segment_id"], "quote": item["text"]}],
                        description="Renew " + item["segment_id"],
                    )
                    for item in data
                ],
            )
        if name == "groups":
            return schema(groups=[], clarification_notes={})
        return schema(session_title="Library Management System", summary="Renewals.")


def assessment(index, **extra):
    return Assessment(
        index=index,
        components=FULL,
        alignment_reason="Reason " + str(index),
        **extra,
    )


TARGET = Settings(_env_file=None, llm_provider="lmstudio", llm_model="test-model").resolve()


def run_assess(provider, rows, segments=None):
    return asyncio.run(assess(provider, TARGET, rows, segments or {"s.1": {"text": "renew"}}, 4000))


def test_assessments_associate_by_index():
    rows = [row({"title": "First"}), row({"title": "Second"})]
    provider = Stub(lambda data: [assessment(item["index"]) for item in reversed(data)])
    results = run_assess(provider, rows)
    assert [r["alignment_reason"] for r in results] == ["Reason 0", "Reason 1"]
    assert all(r["evaluation_status"] == "evaluated" for r in results)


@pytest.mark.parametrize(
    "builder,message",
    [
        (lambda data: [assessment(9)], "invalid evaluation indices"),
        (lambda data: [assessment(0), assessment(0)], "invalid evaluation indices"),
        (lambda data: [assessment(0)], "incomplete evaluation batch"),
    ],
)
def test_invalid_indices_never_become_scores(builder, message):
    # Both full templates must fit in the same response-index namespace.
    rows = [row({"title": "A"}), row({"title": "B"})]
    results = asyncio.run(assess(Stub(builder), TARGET, rows, {"s.1": {"text": "renew"}}, 60000))
    assert all(r["evaluation_status"] == "failed" and r["alignment_score"] is None for r in results)
    assert all(message in r["error"] for r in results)


def test_component_ranges_are_rejected():
    with pytest.raises(ValueError):
        Assessment(index=0, components=dict(FULL, source_grounding=41), alignment_reason="x")
    with pytest.raises(ValueError):
        Assessment(index=0, components=dict(FULL, specificity=-1), alignment_reason="x")


def test_deterministic_safeguards_cap_scores():
    perfect = run_assess(Stub(lambda data: [assessment(0)]), [row()])[0]
    assert perfect["alignment_score"] == 100 and perfect["alignment_band"] == "Strongly supported"

    ungrounded = run_assess(Stub(lambda data: [assessment(0)]), [row(refs=0)])[0]
    assert ungrounded["alignment_score"] == NO_EVIDENCE_CAP
    assert ungrounded["alignment_band"] == "Weakly supported" and ungrounded["score_caps"]

    claimed = run_assess(
        Stub(lambda data: [assessment(0, unsupported_claims=["No source states a 2 second limit."])]),
        [row()],
    )[0]
    assert claimed["alignment_score"] == UNSUPPORTED_CAP and claimed["unsupported_claims"]

    assumed = run_assess(
        Stub(lambda data: [assessment(0, assumptions=["The logo belongs in the header."])]),
        [row()],
    )[0]
    assert assumed["alignment_score"] == ASSUMPTION_CAP and assumed["assumptions"]

    questioned = run_assess(
        Stub(lambda data: [assessment(0, clarification_questions=["Where should the logo go?"])]),
        [row()],
    )[0]
    assert questioned["alignment_score"] == ASSUMPTION_CAP

    unverified = run_assess(
        Stub(lambda data: [assessment(0)]),
        [row({"clarification_notes": ["A proposed quotation could not be verified."]})],
    )[0]
    assert unverified["alignment_score"] == UNSUPPORTED_CAP

    conflicted = run_assess(
        Stub(lambda data: [assessment(0)]),
        [row({"clarification_notes": ["Conflict: stakeholders disagree on the header."]})],
    )[0]
    assert conflicted["alignment_score"] == UNSUPPORTED_CAP


def test_suggested_criteria_are_not_unsupported_claims():
    suggested = BASE["acceptance_criteria"][0]["description"]
    result = run_assess(
        Stub(lambda data: [assessment(0, unsupported_claims=[suggested])]), [row()]
    )[0]
    assert result["unsupported_claims"] == [] and result["alignment_score"] == 100


def test_batch_failure_preserves_other_batches():
    rows = [row({"title": "A" * 40, "description": "A" * 900}) for _ in range(4)]
    calls = {"n": 0}

    def builder(data):
        calls["n"] += 1
        if calls["n"] == 1:
            raise Problem("Provider quota or rate limit reached.", 429)
        return [assessment(item["index"]) for item in data]

    results = run_assess(Stub(builder), rows)
    assert {r["evaluation_status"] for r in results} == {"failed", "evaluated"}
    assert any(r["alignment_score"] == 100 for r in results)
    assert all(r["alignment_score"] is None for r in results if r["evaluation_status"] == "failed")


def test_evaluation_and_usage_recorded_end_to_end(cfg, provider_server):
    provider_server[1]["assessment"] = {
        "assumptions": ["Assumption: the logo belongs in the header."],
        "clarification_questions": ["Where should the logo be positioned?"],
    }
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        sid, rows = analyze_one(c)
        evaluation = rows[0]["evaluation"]
        assert evaluation["evaluation_status"] == "evaluated"
        assert evaluation["alignment_score"] == ASSUMPTION_CAP
        assert evaluation["alignment_band"] == "Strongly supported"
        assert sum(evaluation["components"].values()) == 100
        assert evaluation["assumptions"] and evaluation["clarification_questions"]
        assert evaluation["evaluator_model"] == "test-model" and evaluation["content_version"] == 1
        assert evaluation["evaluated_at"] and evaluation["evaluation_version"] >= 1

        session = c.get("/api/analyses/" + sid).json()
        usage = session["usage"]
        assert usage["tokens_available"] and usage["requests"] >= 2
        assert usage["token_coverage"] == "complete" and usage["tokens_complete"]
        assert usage["total_tokens"] == 18 * usage["attempts"]
        assert usage["input_tokens"] == 11 * usage["attempts"]
        assert usage["output_tokens"] == 7 * usage["attempts"]
        assert usage["stages"]["extraction"] >= 1 and usage["stages"]["evaluation"] >= 1
        assert usage["analysis_seconds"] >= usage["inference_seconds"] > 0
        assert usage["provider"] == "lmstudio" and usage["model"] == "test-model"
        assert session["evaluated_count"] == 1 and session["unevaluated_count"] == 0
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
        records = list(mongo[cfg.mongodb_database].llm_requests.find({"session_id": sid}))
        assert len(records) == usage["requests"]
        assert {r["outcome"] for r in records} == {"succeeded"}
        assert not {"messages", "prompt", "api_key", "payload"} & set(records[0])


def test_usage_unavailable_and_retry_accounting(cfg, provider_server):
    provider_server[1]["usage"] = False
    provider_server[1]["bad"] = 1
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        sid, rows = analyze_one(c)
        usage = c.get("/api/analyses/" + sid).json()["usage"]
        assert usage["tokens_available"] is False
        assert usage["input_tokens"] is None and usage["total_tokens"] is None
        assert usage["retries"] >= 1 and usage["requests"] >= 2
        assert rows[0]["evaluation"]["evaluation_status"] == "evaluated"


def test_failed_evaluation_keeps_requirements(cfg, provider_server):
    provider_server[1]["eval_code"] = 500
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        sid, rows = analyze_one(c)
        assert len(rows) == 1 and rows[0]["title"] == BASE["title"]
        evaluation = rows[0]["evaluation"]
        assert evaluation["evaluation_status"] == "failed"
        assert evaluation["alignment_score"] is None and evaluation["alignment_band"] is None
        assert evaluation["error"] and "server error" in evaluation["error"]
        session = c.get("/api/analyses/" + sid).json()
        assert session["status"] == "completed" and session["count"] == 1
        assert session["unevaluated_count"] == 1 and session["evaluated_count"] == 0

        # An explicit reevaluation recovers once the provider answers again.
        provider_server[1]["eval_code"] = None
        base = "/api/requirements/" + rows[0]["requirement_id"]
        guard = {"version": 1, "sequence": 1, "expected_status": "pending"}
        recovered = c.post(base + "/reevaluation", json=guard).json()
        assert recovered["evaluation"]["evaluation_status"] == "evaluated"
        assert recovered["evaluation"]["alignment_score"] == 100


def test_malformed_evaluation_never_fabricates_a_score(cfg, provider_server):
    provider_server[1]["eval_bad"] = 10
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        _sid, rows = analyze_one(c)
        evaluation = rows[0]["evaluation"]
        assert evaluation["evaluation_status"] == "failed"
        assert evaluation["alignment_score"] is None
        assert "invalid structured output" in evaluation["error"]


def test_rewrite_invalidates_and_reevaluation_restores(cfg, provider_server):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        _sid, rows = analyze_one(c)
        rid = rows[0]["requirement_id"]
        base = "/api/requirements/" + rid
        first = rows[0]["evaluation"]
        assert first["alignment_score"] == 100

        revised = c.post(
            base + "/revision",
            json={
                "version": 1,
                "sequence": 1,
                "expected_status": "pending",
                "content": dict(BASE, description="Renew an active loan online."),
            },
        ).json()
        assert revised["version"] == 2
        assert revised["evaluation"]["evaluation_status"] == "required"
        assert revised["evaluation"]["alignment_score"] is None
        assert revised["evaluation"]["content_version"] == 2

        history = c.get(base + "/history").json()
        assert history[0]["evaluation"]["alignment_score"] == 100
        assert history[1]["previous_evaluation"]["alignment_score"] == 100
        assert history[1]["evaluation"]["evaluation_status"] == "required"

        stale = {"version": 1, "sequence": 1, "expected_status": "pending"}
        assert c.post(base + "/reevaluation", json=stale).status_code == 409

        guard = {"version": 2, "sequence": 2, "expected_status": "pending"}
        again = c.post(base + "/reevaluation", json=guard).json()
        assert again["evaluation"]["evaluation_status"] == "evaluated"
        assert again["evaluation"]["content_version"] == 2
        # A reevaluation is a recorded review event, so it advances the sequence.
        assert again["version"] == 2 and again["sequence"] == 3 and again["status"] == "pending"
        events = c.get(base + "/history").json()
        assert [e["action"] for e in events] == ["extracted", "revised", "reevaluated"]
        assert events[-1]["evaluation"]["content_version"] == 2
        assert events[-1]["previous_evaluation"]["evaluation_status"] == "required"

        # Rejected requirements may still be reevaluated.
        guard = {"version": 2, "sequence": 3, "expected_status": "pending"}
        c.post(base + "/decision", json=dict(guard, status="rejected", reason="Not needed.")).raise_for_status()
        rejected = {"version": 2, "sequence": 4, "expected_status": "rejected"}
        assert (
            c.post(base + "/reevaluation", json=rejected).json()["evaluation"]["alignment_score"]
            == 100
        )

        # Approved requirements and their evaluations stay frozen.
        rejected["sequence"] = 5
        c.post(base + "/decision", json=dict(rejected, status="approved")).raise_for_status()
        frozen = c.get(base).json()
        approved_guard = {"version": 2, "sequence": 6, "expected_status": "approved"}
        assert c.post(base + "/reevaluation", json=approved_guard).status_code == 409
        assert c.get(base).json()["evaluation"] == frozen["evaluation"]


def test_stale_guard_blocks_persistence(cfg, provider_server):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        _sid, rows = analyze_one(c)
        rid = rows[0]["requirement_id"]
        c.post(
            "/api/requirements/" + rid + "/decision",
            json={
                "version": 1, "sequence": 1, "expected_status": "pending",
                "status": "rejected", "reason": "Not needed.",
            },
        ).raise_for_status()
        stored = c.get("/api/requirements/" + rid).json()["evaluation"]

    async def attempt():
        store = Store(cfg)
        try:
            # A guard captured before the decision must not overwrite the stored evaluation.
            with pytest.raises(Problem, match="changed while it was being evaluated"):
                await store.apply_evaluation(
                    rid,
                    Guard(version=1, sequence=1, expected_status="pending"),
                    dict(stored, alignment_score=12, alignment_reason="stale"),
                )
            fresh = await store.apply_evaluation(
                rid,
                Guard(version=1, sequence=2, expected_status="rejected"),
                dict(stored, alignment_score=55),
            )
            return fresh["evaluation"]["alignment_score"]
        finally:
            await store.client.close()

    assert asyncio.run(attempt()) == 55
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        assert c.get("/api/requirements/" + rid).json()["evaluation"]["alignment_score"] == 55


def test_legacy_records_display_not_evaluated(cfg):
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
        db = mongo[cfg.mongodb_database]
        db.analysis_sessions.insert_one({"session_id": "old", "status": "completed"})
        db.requirements.insert_one(
            {
                "requirement_id": "REQ-000007",
                "session_id": "old",
                "title": "Legacy",
                "category": "Functional",
                "description": "Existing record.",
                "acceptance_criteria": [],
                "clarification_notes": [],
                "status": "pending",
                "version": 3,
                "sequence": 1,
                "sources": [],
                "history": [],
            }
        )
    for _ in range(2):
        with TestClient(make_app(cfg), base_url="http://localhost") as c:
            record = c.get("/api/requirements/REQ-000007").json()
            # Schema 2 backfills an unscored evaluation for the record's own content version.
            evaluation = record["evaluation"]
            assert evaluation["evaluation_status"] == "required"
            assert evaluation["alignment_score"] is None and evaluation["content_version"] == 3
            assert record["version"] == 3 and record["title"] == "Legacy"
            assert c.get("/api/requirements", params={"session_id": "old"}).json()[0]["version"] == 3


def test_benchmark_matching_and_metrics(cfg):
    stub = Stub(lambda data: [assessment(item["index"]) for item in data])
    report = asyncio.run(
        benchmark(runs=2, threshold=0.6, model="test-model", provider=stub, cfg=cfg)
    )
    assert report["counts"][0] == report["counts"][1] > 0
    assert report["overlap"][0]["jaccard"] == 1.0
    assert report["overlap"][0]["matched"] == report["counts"][0]
    assert report["results"][0]["alignment"]["bands"]["Strongly supported"] == report["counts"][0]
    assert report["results"][0]["alignment"]["mean"] == 100
    assert report["results"][0]["usage"]["wall_seconds"] >= 0
    assert report["model"] == "test-model" and report["provider"] == "lmstudio"

    produced = report["results"][0]["requirements"]
    perfect = accuracy(produced, [dict(r) for r in produced], 0.6)
    assert perfect["precision"] == perfect["recall"] == perfect["f1"] == 1.0
    missing = accuracy(produced, produced[:1], 0.6)
    assert missing["recall"] == 1.0 and missing["precision"] < 1.0

    # Lexical matching cannot see semantic equivalence: documented limitation.
    paraphrase = [{"title": "Loan extension", "description": "Extend an active borrowing period."}]
    original = [{"title": "Renew loan", "description": "Renew a borrowed book online."}]
    assert match(original, paraphrase, 0.6) == []


def test_benchmark_reports_failure_without_scores(cfg):
    report = asyncio.run(
        benchmark(runs=1, model="test-model", provider=Stub(None, fail="Provider timed out."), cfg=cfg)
    )
    result = report["results"][0]
    assert result["count"] > 0
    assert result["alignment"]["bands"]["Not evaluated"] == result["count"]
    assert result["alignment"]["mean"] is None
