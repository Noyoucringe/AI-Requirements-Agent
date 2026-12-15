"""Test design: scenarios, cases, coverage, traceability and their authorization.

Synthetic organization, isolated database, mocked inference. The Quality Engineer designs against
approved requirements; approving needs a separate, explicit grant; nothing crosses projects.
"""

import pytest

from backend.app.testdesign import _safe

from .rbac_world import analyze, context, open_world, populate

pytestmark = pytest.mark.explicit_scope

DENIED = {403, 404}
BASE = "/api/test-design"


@pytest.fixture
def world(provider_server):
    with open_world(provider_server[0]) as w:
        yield populate(w)


def guard(row):
    return {"version": row["version"], "sequence": row["sequence"]}


def approve_requirement(world, row):
    pid = world.ids["PA1"]
    world.grant("outsider", "business_analyst", "project", pid, permissions=["requirements.approve"])
    done = world.user("outsider").post(
        f"/api/requirements/{row['requirement_id']}/decision",
        params={"project_id": pid},
        json={"version": row["version"], "sequence": row["sequence"], "expected_status": "pending", "status": "approved"},
    )
    assert done.status_code == 200, done.text
    return done.json()


@pytest.fixture
def approved(world):
    _, rows = analyze(world.user("ba"), context(world, "PA1"))
    return approve_requirement(world, rows[0])


def scenario(world, req, **extra):
    body = {"requirement_id": req["requirement_id"], "title": "Renewal shows a new due date", "criterion_refs": ["AC-1"], **extra}
    return world.user("qe").post(f"{BASE}/scenarios", params={"project_id": world.ids["PA1"]}, json=body)


def case(world, sid, **extra):
    body = {
        "scenario_id": sid, "title": "Renew once", "steps": [{"action": "Open the loan and renew", "expected": "A new date is shown"}],
        "expected_result": "The new due date is displayed.", **extra,
    }
    return world.user("qe").post(f"{BASE}/cases", params={"project_id": world.ids["PA1"]}, json=body)


def test_design_starts_only_from_an_approved_requirement(world):
    _, rows = analyze(world.user("ba"), context(world, "PA1"))
    pending = rows[0]
    refused = scenario(world, pending)
    assert refused.status_code == 409 and "approved" in refused.json()["detail"]
    ok = scenario(world, approve_requirement(world, pending))
    assert ok.status_code == 201, ok.text
    assert ok.json()["scenario_id"].startswith("TS-") and ok.json()["status"] == "draft"
    assert ok.json()["requirement_version"] >= 1


def test_criteria_must_belong_to_the_requirement(world, approved):
    bad = scenario(world, approved, criterion_refs=["AC-77"])
    assert bad.status_code == 422 and "AC-77" in bad.json()["detail"]
    good = scenario(world, approved)
    assert case(world, good.json()["scenario_id"], criterion_refs=["AC-9"]).status_code == 422
    made = case(world, good.json()["scenario_id"])
    assert made.status_code == 201 and made.json()["criterion_refs"] == ["AC-1"]


def test_the_review_lifecycle_and_who_may_decide(world, approved):
    qe, pid = world.user("qe"), world.ids["PA1"]
    sc = scenario(world, approved).json()
    sid = sc["scenario_id"]
    # Cannot approve a draft, and the Quality Engineer has no approval authority.
    assert qe.post(f"{BASE}/scenarios/{sid}/decision", params={"project_id": pid}, json={**guard(sc), "decision": "approve"}).status_code == 403
    submitted = qe.post(f"{BASE}/scenarios/{sid}/submit", params={"project_id": pid}, json=guard(sc))
    assert submitted.status_code == 200 and submitted.json()["status"] == "in_review"
    sc = submitted.json()
    # Locked while in review.
    edit = {**guard(sc), "title": "Changed", "criterion_refs": ["AC-1"]}
    assert qe.put(f"{BASE}/scenarios/{sid}", params={"project_id": pid}, json=edit).status_code == 409
    # A reviewer may return it with a note, but not approve it.
    rev = world.user("rev")
    assert rev.post(f"{BASE}/scenarios/{sid}/decision", params={"project_id": pid}, json={**guard(sc), "decision": "approve"}).status_code == 403
    assert rev.post(f"{BASE}/scenarios/{sid}/decision", params={"project_id": pid}, json={**guard(sc), "decision": "return"}).status_code == 422
    back = rev.post(f"{BASE}/scenarios/{sid}/decision", params={"project_id": pid}, json={**guard(sc), "decision": "return", "note": "Name the boundary."})
    assert back.status_code == 200 and back.json()["status"] == "draft" and back.json()["review_note"] == "Name the boundary."
    sc = back.json()
    edited = qe.put(f"{BASE}/scenarios/{sid}", params={"project_id": pid}, json={**guard(sc), "title": "Renewal boundary", "criterion_refs": ["AC-1"]})
    assert edited.status_code == 200 and edited.json()["version"] == sc["version"] + 1
    sc = qe.post(f"{BASE}/scenarios/{sid}/submit", params={"project_id": pid}, json=guard(edited.json())).json()
    # An explicit grant is what lets someone approve; a stale guard still loses.
    world.grant("newbie", "quality_engineer", "project", pid, permissions=["test_scenarios.approve", "test_cases.approve"])
    boss = world.user("newbie")
    stale = boss.post(f"{BASE}/scenarios/{sid}/decision", params={"project_id": pid}, json={**guard(sc), "sequence": 1, "decision": "approve"})
    assert stale.status_code == 409
    done = boss.post(f"{BASE}/scenarios/{sid}/decision", params={"project_id": pid}, json={**guard(sc), "decision": "approve"})
    assert done.status_code == 200 and done.json()["status"] == "approved" and done.json()["decided_by"]
    # Approved is frozen and cannot be deleted or resubmitted.
    final = done.json()
    assert qe.put(f"{BASE}/scenarios/{sid}", params={"project_id": pid}, json={**guard(final), "title": "x", "criterion_refs": ["AC-1"]}).status_code == 409
    assert qe.delete(f"{BASE}/scenarios/{sid}", params={"project_id": pid}).status_code == 409
    assert qe.post(f"{BASE}/scenarios/{sid}/submit", params={"project_id": pid}, json=guard(final)).status_code == 409
    actions = [e["action"] for e in world.find("audit_logs", {"resource_id": sid})]
    assert {"test_scenario.create", "test_scenario.submit", "test_scenario.approve"} <= set(actions)


def test_a_case_cannot_be_approved_before_its_scenario(world, approved):
    qe, pid = world.user("qe"), world.ids["PA1"]
    world.grant("newbie", "quality_engineer", "project", pid, permissions=["test_scenarios.approve", "test_cases.approve"])
    boss = world.user("newbie")
    sc = scenario(world, approved).json()
    tc = case(world, sc["scenario_id"]).json()
    tc = qe.post(f"{BASE}/cases/{tc['case_id']}/submit", params={"project_id": pid}, json=guard(tc)).json()
    refused = boss.post(f"{BASE}/cases/{tc['case_id']}/decision", params={"project_id": pid}, json={**guard(tc), "decision": "approve"})
    assert refused.status_code == 409 and "scenario" in refused.json()["detail"]
    sc = qe.post(f"{BASE}/scenarios/{sc['scenario_id']}/submit", params={"project_id": pid}, json=guard(sc)).json()
    assert boss.post(f"{BASE}/scenarios/{sc['scenario_id']}/decision", params={"project_id": pid}, json={**guard(sc), "decision": "approve"}).status_code == 200
    assert boss.post(f"{BASE}/cases/{tc['case_id']}/decision", params={"project_id": pid}, json={**guard(tc), "decision": "approve"}).json()["status"] == "approved"


def test_coverage_and_traceability_are_computed_from_what_exists(world, approved):
    qe, pid = world.user("qe"), world.ids["PA1"]
    empty = qe.get(f"{BASE}/coverage", params={"project_id": pid}).json()
    assert empty["requirements"] == 1 and empty["criteria"] == 1 and empty["cases"] == 0
    assert empty["covered_by_case"] == 0 and empty["uncovered"] == [{"requirement_id": approved["requirement_id"], "criterion": "AC-1"}]
    sc = scenario(world, approved).json()
    case(world, sc["scenario_id"])
    got = qe.get(f"{BASE}/coverage", params={"project_id": pid}).json()
    assert got["covered_by_case"] == 1 and got["covered_by_approved_case"] == 0 and got["uncovered"] == []
    rows = qe.get(f"{BASE}/traceability", params={"project_id": pid}).json()
    crit = rows[0]["criteria"][0]
    assert crit["ref"] == "AC-1" and crit["scenarios"][0]["id"] == sc["scenario_id"] and crit["has_case"] and not crit["has_approved_case"]
    # The authoring checklist reads the same data.
    items = {i["key"]: i for i in world.user("ba").get(f"/api/requirements/{approved['requirement_id']}/checklist", params={"project_id": pid}).json()["items"]}
    assert items["traceable"]["state"] == "met"


def test_isolation_between_projects_and_unauthenticated_access(world, approved):
    pid, other = world.ids["PA1"], world.ids["PB1"]
    sc = scenario(world, approved).json()
    # Another project's analyst cannot see, create or decide anything here.
    for path in ("scenarios", "cases", "coverage", "traceability"):
        assert world.user("ba_b").get(f"{BASE}/{path}", params={"project_id": pid}).status_code == 404
    forged = world.user("ba_b").post(f"{BASE}/scenarios", params={"project_id": other}, json={"requirement_id": approved["requirement_id"], "title": "x", "criterion_refs": ["AC-1"]})
    assert forged.status_code in {403, 404}
    # A same-project identifier taken to another project's context is not found.
    assert world.user("ba_b").post(f"{BASE}/scenarios/{sc['scenario_id']}/submit", params={"project_id": other}, json=guard(sc)).status_code in DENIED
    # The read-only member sees but cannot author.
    mem = world.user("mem")
    assert mem.get(f"{BASE}/scenarios", params={"project_id": pid}).status_code == 200
    assert mem.post(f"{BASE}/scenarios", params={"project_id": pid}, json={"requirement_id": approved["requirement_id"], "title": "x", "criterion_refs": ["AC-1"]}).status_code == 403
    # No session, no access.
    world.client.cookies.clear()
    assert world.client.get(f"{BASE}/scenarios", params={"project_id": pid}).status_code == 401


def test_coverage_is_withheld_without_the_permission_to_read_requirements(world, approved):
    pid = world.ids["PA1"]
    world.grant("newbie", "quality_engineer", "project", pid, restricted=["requirements.read"])
    blind = world.user("newbie")
    assert blind.get(f"{BASE}/coverage", params={"project_id": pid}).status_code == 403
    assert blind.get(f"{BASE}/traceability", params={"project_id": pid}).status_code == 403


def test_the_traceability_export_needs_its_own_permission_and_is_safe(world, approved):
    pid = world.ids["PA1"]
    sc = scenario(world, approved).json()
    case(world, sc["scenario_id"])
    assert world.user("qe").get(f"{BASE}/traceability/export", params={"project_id": pid}).status_code == 403
    got = world.user("qcoe").get(f"{BASE}/traceability/export", params={"project_id": pid})
    assert got.status_code == 200 and got.headers["content-type"].startswith("text/csv")
    lines = got.text.strip().splitlines()
    assert lines[0].startswith("requirement_id,") and approved["requirement_id"] in lines[1] and sc["scenario_id"] in lines[1]
    assert world.find("audit_logs", {"action": "report.export"})
    assert _safe("=HYPERLINK(1)") == "'=HYPERLINK(1)" and _safe("Plain") == "Plain"


def test_deleting_a_requirement_removes_its_test_design(world, approved):
    pid = world.ids["PA1"]
    sc = scenario(world, approved).json()
    case(world, sc["scenario_id"])
    assert world.count("test_scenarios") == 1 and world.count("test_cases") == 1
    world.grant("newbie", "business_analyst", "project", pid, permissions=["requirements.delete"])
    assert world.user("newbie").delete(f"/api/requirements/{approved['requirement_id']}", params={"project_id": pid}).status_code == 200
    assert world.count("test_scenarios") == 0 and world.count("test_cases") == 0


def test_drafts_can_be_removed_but_scenarios_with_cases_cannot(world, approved):
    qe, pid = world.user("qe"), world.ids["PA1"]
    sc = scenario(world, approved).json()
    tc = case(world, sc["scenario_id"]).json()
    assert qe.delete(f"{BASE}/scenarios/{sc['scenario_id']}", params={"project_id": pid}).status_code == 409
    assert qe.delete(f"{BASE}/cases/{tc['case_id']}", params={"project_id": pid}).status_code == 200
    assert qe.delete(f"{BASE}/scenarios/{sc['scenario_id']}", params={"project_id": pid}).status_code == 200
