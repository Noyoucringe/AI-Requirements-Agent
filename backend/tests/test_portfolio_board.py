"""Moving a project into, between and out of portfolios.

Runs against a synthetic organization in an isolated database with mocked inference.
"""

import pytest

from .rbac_world import analyze, context, open_world, populate

pytestmark = pytest.mark.explicit_scope


@pytest.fixture
def world(provider_server):
    with open_world(provider_server[0]) as w:
        yield populate(w)


def move(who, world, project, to, expected, **kw):
    target = world.ids[to] if isinstance(to, str) and to in world.ids else to
    seen = world.ids[expected] if isinstance(expected, str) and expected in world.ids else expected
    return who.post(f"/api/catalog/projects/{world.ids[project]}/portfolio", json={"portfolio_id": target, "expected_portfolio_id": seen}, **kw)


def project_row(world, project):
    return world.find("projects", {"project_id": world.ids[project]})[0]


def moves(world, project):
    return world.find("audit_logs", {"action": "project.assign_portfolio", "resource_id": world.ids[project]})


def test_a_super_user_moves_a_project_and_everything_else_stays_put(world):
    ba = world.user("ba")
    analyze(ba, context(world, "PA1"))
    before_project = project_row(world, "PA1")
    snapshot = {k: world.find(k, {}) for k in ("requirements", "requirement_revisions", "memberships", "sources", "analysis_sessions")}
    assert snapshot["requirements"]

    answer = move(world.user("su"), world, "PA1", "B", "A")
    assert answer.status_code == 200, answer.text
    assert answer.json() == {
        "project_id": world.ids["PA1"], "portfolio_id": world.ids["B"], "previous_portfolio_id": world.ids["A"], "changed": True,
    }
    after = project_row(world, "PA1")
    assert after["portfolio_id"] == world.ids["B"] and after["legacy_unassigned"] is False
    # Only the portfolio, the legacy flag and the timestamp changed: ownership and the rest are untouched.
    changed = {k for k in set(before_project) | set(after) if before_project.get(k) != after.get(k)}
    assert changed == {"portfolio_id", "legacy_unassigned", "updated_at"} or changed == {"portfolio_id", "updated_at"}
    for name, rows in snapshot.items():
        assert world.find(name, {}) == rows, name
    # The analyst's project-scoped membership follows the project.
    assert world.ids["PA1"] in {r["project_id"] for r in ba.get("/api/catalog/projects").json()}

    events = moves(world, "PA1")
    assert len(events) == 1
    assert events[0]["actor_account_id"] == world.account_id("su")
    assert events[0]["before"] == {"portfolio_id": world.ids["A"]} and events[0]["after"] == {"portfolio_id": world.ids["B"]}


def test_unassign_and_assign_again(world):
    su = world.user("su")
    assert move(su, world, "PA2", None, "A").json()["changed"] is True
    row = project_row(world, "PA2")
    assert row["portfolio_id"] is None and row["legacy_unassigned"] is True
    # Visible to a Portfolio Owner of A no more; it sits outside the portfolio.
    assert world.ids["PA2"] not in {r["project_id"] for r in world.user("po").get("/api/catalog/projects").json()}
    assert move(su, world, "PA2", "A", None).json()["changed"] is True
    assert project_row(world, "PA2")["portfolio_id"] == world.ids["A"]
    assert len(moves(world, "PA2")) == 2


def test_repeating_a_move_is_idempotent_and_writes_one_audit_entry(world):
    su = world.user("su")
    assert move(su, world, "PB1", "A", "B").json()["changed"] is True
    again = move(su, world, "PB1", "A", "B")
    assert again.status_code == 200 and again.json()["changed"] is False
    assert len(moves(world, "PB1")) == 1


def test_a_stale_view_is_refused_and_nothing_changes(world):
    su = world.user("su")
    assert move(su, world, "PA1", "B", "A").status_code == 200
    # Someone who still saw the project in A cannot send it elsewhere.
    stale = move(su, world, "PA1", None, "A")
    assert stale.status_code == 409 and "moved by someone else" in stale.json()["detail"]
    assert project_row(world, "PA1")["portfolio_id"] == world.ids["B"]
    assert len(moves(world, "PA1")) == 1
    # The expected portfolio is mandatory.
    missing = su.post(f"/api/catalog/projects/{world.ids['PA1']}/portfolio", json={"portfolio_id": None})
    assert missing.status_code == 422


def test_unknown_targets_and_projects_are_refused(world):
    su = world.user("su")
    assert move(su, world, "PA1", "PORTFOLIO-missing", "A").status_code == 422
    assert su.post("/api/catalog/projects/PROJECT-missing/portfolio", json={"portfolio_id": None, "expected_portfolio_id": None}).status_code == 404
    assert project_row(world, "PA1")["portfolio_id"] == world.ids["A"]


def test_nobody_moves_a_project_they_cannot_see_or_administer_or_into_a_portfolio_they_cannot(world):
    # An owner of portfolio B cannot touch a project in A.
    assert move(world.user("po_b"), world, "PA1", "B", "A").status_code == 404
    # The owner of A sees PA1 but may not push it into B, which they do not administer.
    # B is not theirs to read, so it is refused as an invalid target without confirming it exists.
    refused = move(world.user("po"), world, "PA1", "B", "A")
    assert refused.status_code == 422 and "valid portfolio" in refused.json()["detail"]
    # Nor may they unassign it: that is an organization-level act.
    assert move(world.user("po"), world, "PA1", None, "A").status_code == 403
    # People without project administration cannot move anything.
    for key in ("ba", "qe", "rev", "mem", "qcoe"):
        assert move(world.user(key), world, "PA1", "A", "A").status_code in {403, 404}, key
        assert move(world.user(key), world, "PA1", "B", "A").status_code in {403, 404}, key
    assert move(world.user("outsider"), world, "PA1", "B", "A").status_code == 404
    assert project_row(world, "PA1")["portfolio_id"] == world.ids["A"]
    assert moves(world, "PA1") == []


def test_an_owner_moves_between_portfolios_they_both_administer(world):
    made = world.user("su").post("/api/organization/portfolios", json={"name": "Portfolio C", "description": ""})
    assert made.status_code == 201
    world.ids["C"] = made.json()["portfolio_id"]
    world.grant("po", "portfolio_owner", "portfolio", world.ids["C"])
    answer = move(world.user("po"), world, "PA2", "C", "A")
    assert answer.status_code == 200, answer.text
    assert project_row(world, "PA2")["portfolio_id"] == world.ids["C"]


def test_the_preview_names_whose_portfolio_level_access_changes_and_writes_nothing(world):
    su = world.user("su")
    url = f"/api/catalog/projects/{world.ids['PA1']}/portfolio-move"
    answer = su.get(url, params={"target": world.ids["B"]})
    assert answer.status_code == 200, answer.text
    body = answer.json()
    assert body["changed"] is True
    assert body["from"]["name"] == "Portfolio A" and body["to"]["name"] == "Portfolio B"
    # Portfolio-level memberships only: the project-scoped analyst, reviewer and others never appear.
    assert [(x["name"], x["role_id"]) for x in body["access_ends"]["people"]] == [("OU", "organization_user"), ("PO", "portfolio_owner")]
    assert [(x["name"], x["role_id"]) for x in body["access_begins"]["people"]] == [("PO_B", "portfolio_owner")]
    assert project_row(world, "PA1")["portfolio_id"] == world.ids["A"] and moves(world, "PA1") == []
    # Already there: nothing changes.
    same = su.get(url, params={"target": world.ids["A"]}).json()
    assert same["changed"] is False and same["access_ends"]["count"] == 0 and same["access_begins"]["count"] == 0
    # Someone who may not move it gets no preview.
    assert world.user("ba").get(url, params={"target": world.ids["B"]}).status_code in {403, 404}
    assert world.user("po").get(url, params={"target": world.ids["B"]}).status_code == 422


def test_a_move_changes_who_reaches_the_project_through_portfolios_not_through_projects(world):
    su = world.user("su")
    assert move(su, world, "PA1", "B", "A").status_code == 200
    seen_by = lambda key: {r["project_id"] for r in world.user(key).get("/api/catalog/projects").json()}  # noqa: E731
    assert world.ids["PA1"] in seen_by("po_b") and world.ids["PA1"] not in seen_by("po")
    # The project-scoped analyst keeps access, the portfolio B analyst did not gain any.
    assert world.ids["PA1"] in seen_by("ba")
    # An organization user whose reach was portfolio A loses the project with it; the other portfolio's
    # administrators gain it. Nothing was edited on any membership.
    assert world.ids["PA1"] not in seen_by("ou")
    assert world.ids["PA1"] in seen_by("su")


def test_creating_a_portfolio_is_gated_by_the_server(world):
    body = {"name": "Brand new", "description": "d"}
    assert world.user("ba").post("/api/organization/portfolios", json=body).status_code in {403, 404}
    assert world.user("po").post("/api/organization/portfolios", json=body).status_code == 403
    made = world.user("su").post("/api/organization/portfolios", json=body)
    assert made.status_code == 201
    assert world.user("su").post("/api/organization/portfolios", json=body).status_code == 409
    structure = world.user("su").get("/api/organization/structure").json()
    assert structure["can"]["create_portfolio"] is True
    assert world.user("ba").get("/api/organization/structure").json()["can"]["create_portfolio"] is False
    assert any(e["resource_id"] == made.json()["portfolio_id"] for e in world.find("audit_logs", {"action": "portfolio.create"}))
