"""Project isolation. Every request here names its project explicitly."""

import asyncio
import time

import pytest
from fastapi.testclient import TestClient
from pymongo import AsyncMongoClient

from backend.app.integrity import check
from backend.app.main import make_app

from .support import activate

pytestmark = pytest.mark.explicit_scope

GUARD = {"version": 1, "sequence": 1, "expected_status": "pending"}


def project(c, name):
    p = c.post("/api/catalog/projects", json={"name": name}).json()["project_id"]
    activate(c, p)
    # Same-named feature and release in every project: they must stay independent.
    f = c.post("/api/catalog/features", json={"name": "Loans", "project_id": p}).json()["feature_id"]
    r = c.post("/api/catalog/releases", json={"name": "R1", "project_id": p}).json()["release_id"]
    return {"project_id": p, "feature_id": f, "release_id": r}


def analyze(c, ctx, text):
    sid = c.post("/api/analyses", data={**ctx, "context": text}).json()["session_id"]
    item = None
    for _ in range(500):
        item = c.get(f"/api/analyses/{sid}", params={"project_id": ctx["project_id"]}).json()
        if item["status"] in {"completed", "failed"}:
            break
        time.sleep(0.12)
    assert item["status"] == "completed", item
    rows = c.get("/api/requirements", params={"project_id": ctx["project_id"], "session_id": sid}).json()
    assert rows
    return sid, rows


@pytest.fixture
def two(cfg):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        a, b = project(c, "Project A"), project(c, "Project B")
        sa, ra = analyze(c, a, "Members must renew library books online.")
        sb, rb = analyze(c, b, "Members must renew library books online.")
        yield c, (a, sa, ra), (b, sb, rb)


def ids(rows):
    return {r["requirement_id"] for r in rows}


def test_listings_are_isolated(two):
    c, (a, sa, ra), (b, sb, rb) = two
    assert a["feature_id"] != b["feature_id"]
    for ctx, own, other in ((a, ra, rb), (b, rb, ra)):
        p = {"project_id": ctx["project_id"]}
        listed = c.get("/api/requirements", params=p).json()
        assert ids(listed) == ids(own) and not ids(listed) & ids(other)
        assert all(r["project_id"] == ctx["project_id"] for r in listed)
        history = c.get("/api/analyses", params=p).json()
        assert [h["project_id"] for h in history] == [ctx["project_id"]]
    # Approved views stay isolated too.
    rid = ra[0]["requirement_id"]
    c.post(f"/api/requirements/{rid}/decision", params={"project_id": a["project_id"]}, json=dict(GUARD, status="approved")).raise_for_status()
    assert ids(c.get("/api/requirements", params={"project_id": a["project_id"], "approved": True}).json()) == {rid}
    assert c.get("/api/requirements", params={"project_id": b["project_id"], "approved": True}).json() == []
    # Feature and release filters stay inside the project.
    scoped = {"project_id": a["project_id"], "feature_id": a["feature_id"], "release_id": a["release_id"]}
    assert ids(c.get("/api/requirements", params=scoped).json()) == ids(ra)
    counts = {p["name"]: p["counts"] for p in c.get("/api/catalog/projects").json()}
    assert counts["Project A"]["approved"] == 1 and counts["Project B"]["approved"] == 0
    assert counts["Project A"]["total"] == len(ra) and counts["Project B"]["total"] == len(rb)


def test_missing_and_mismatched_context_is_rejected(two):
    c, (a, sa, ra), (b, sb, rb) = two
    assert c.get("/api/requirements").status_code == 422
    assert c.get("/api/analyses").status_code == 422
    assert c.get("/api/requirements", params={"project_id": "PROJECT-unknown"}).status_code == 404
    assert c.get(f"/api/analyses/{sb}", params={"project_id": a["project_id"]}).status_code == 404
    assert c.get("/api/requirements", params={"project_id": a["project_id"], "session_id": sb}).status_code == 404
    mixed = {"project_id": a["project_id"], "feature_id": b["feature_id"]}
    assert c.get("/api/requirements", params=mixed).status_code == 422
    assert c.get("/api/analyses", params=mixed).status_code == 422
    # Submitting with another project's feature or release is refused.
    bad = dict(a, release_id=b["release_id"])
    assert c.post("/api/analyses", data={**bad, "context": "Renew books."}).status_code == 422


def test_review_operations_cannot_cross_projects(two):
    c, (a, sa, ra), (b, sb, rb) = two
    rid = rb[0]["requirement_id"]
    wrong = {"project_id": a["project_id"]}
    base = f"/api/requirements/{rid}"
    # The standardized template is part of the refused payload: structure grants no access.
    keys = ("title", "description", "acceptance_criteria", "clarification_notes", "template")
    content = {k: rb[0][k] for k in keys}
    assert content["template"]
    for method, path, body in [
        ("GET", base, None),
        ("GET", base + "/history", None),
        ("POST", base + "/decision", dict(GUARD, status="approved")),
        ("POST", base + "/revision", dict(GUARD, content=content)),
        ("POST", base + "/proposal", dict(GUARD, instructions="Rewrite")),
        ("POST", base + "/reevaluation", GUARD),
        ("DELETE", base, None),
    ]:
        response = c.request(method, path, params=wrong, json=body)
        assert response.status_code == 404, (method, path, response.text)
        assert "detail" in response.json()
    unchanged = c.get(base, params={"project_id": b["project_id"]}).json()
    assert unchanged == {**rb[0], **{k: unchanged[k] for k in ("updated_at",)}}
    assert unchanged["status"] == "pending" and unchanged["sequence"] == 1
    assert len(c.get(base + "/history", params={"project_id": b["project_id"]}).json()) == 1


def test_evidence_stays_inside_its_analysis(two, cfg):
    c, (a, sa, ra), (b, sb, rb) = two
    sources = {
        sid: {s["source_id"] for s in c.get(f"/api/analyses/{sid}", params={"project_id": ctx["project_id"]}).json()["sources"]}
        for ctx, sid in ((a, sa), (b, sb))
    }
    for rows, sid in ((ra, sa), (rb, sb)):
        for row in rows:
            for ref in row["sources"]:
                assert ref["segment_id"].split(".")[0] in sources[sid]

    async def report():
        client = AsyncMongoClient(cfg.mongodb_uri.get_secret_value(), tz_aware=True)
        try:
            return await check(client[cfg.mongodb_database])
        finally:
            await client.close()

    assert asyncio.run(report())["ok"]


def test_deleting_one_projects_analysis_leaves_the_other(two):
    c, (a, sa, ra), (b, sb, rb) = two
    assert c.delete(f"/api/analyses/{sa}", params={"project_id": b["project_id"]}).status_code == 404
    assert c.get(f"/api/analyses/{sa}", params={"project_id": a["project_id"]}).status_code == 200
    assert c.delete(f"/api/analyses/{sa}", params={"project_id": a["project_id"]}).status_code == 200
    assert c.get("/api/requirements", params={"project_id": a["project_id"]}).json() == []
    assert ids(c.get("/api/requirements", params={"project_id": b["project_id"]}).json()) == ids(rb)
    counts = {p["name"]: p["counts"] for p in c.get("/api/catalog/projects").json()}
    assert counts["Project A"]["total"] == 0 and counts["Project A"]["analyses"] == 0
    assert counts["Project B"]["total"] == len(rb) and counts["Project B"]["analyses"] == 1
    # A second analysis in the same context keeps its own session identity.
    sb2, rb2 = analyze(c, b, "Members must see due dates.")
    assert sb2 != sb and not ids(rb2) & ids(rb)
    sessions = c.get("/api/analyses", params={"project_id": b["project_id"]}).json()
    assert {s["session_id"] for s in sessions} == {sb, sb2}
