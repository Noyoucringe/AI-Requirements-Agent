"""Role-based access control: the focused verification cases for Milestone 1.

Every case runs against a synthetic organization in an isolated database, with real password
sessions and a local inference fixture. No real account, workspace or model provider is involved.
"""

import pytest
from fastapi.routing import APIRoute

from backend.app import access
from backend.app.rbac import permissions as p

from .rbac_world import analyze, context, email, open_world, populate

pytestmark = pytest.mark.explicit_scope

DENIED = {403, 404}


@pytest.fixture
def world(provider_server):
    with open_world(provider_server[0]) as w:
        yield populate(w)


def grant_body(key, role, scope_type, scope_id, **extra):
    return {"name": key.upper(), "email": email(key), "role_id": role, "scope_type": scope_type, "scope_id": scope_id, **extra}


def guard(version=1, sequence=1, status="pending"):
    return {"version": version, "sequence": sequence, "expected_status": status}


# 1 -----------------------------------------------------------------------------------------


def test_super_user_creates_an_organization_user(world):
    su = world.user("su")
    made = su.post("/api/access/users", json=grant_body("outsider", "organization_user", "organization", world.org))
    assert made.status_code == 201, made.text
    me = world.user("outsider").get("/api/access/me").json()
    assert me["pending_access"] is False
    assert [m["role_id"] for m in me["memberships"]] == ["organization_user"]
    assert "organization_admin" in me["personas"]
    # A new organization user holds administrative reach but no project content.
    assert world.user("outsider").get("/api/catalog/projects").json() == []
    events = world.find("audit_logs", {"organization_id": world.org})
    assert any(e["actor_account_id"] == world.account_id("su") for e in events)


# 2 -----------------------------------------------------------------------------------------


def test_organization_user_cannot_create_modify_or_revoke_organization_users(world):
    ou = world.user("ou")
    created = ou.post("/api/access/users", json=grant_body("outsider", "organization_user", "organization", world.org))
    assert created.status_code == 403
    target = world.membership_id("ou2", world.org)
    assert ou.put(f"/api/access/memberships/{target}", json={"permissions": []}).status_code in DENIED
    assert ou.post(f"/api/access/memberships/{target}/revoke").status_code in DENIED
    assert ou.delete(f"/api/access/memberships/{target}").status_code in DENIED
    assert ou.post(f"/api/access/accounts/{world.account_id('ou2')}/deactivate").status_code == 403
    assert world.find("memberships", {"membership_id": target})[0]["status"] == "active"
    assert world.user("ou2").get("/api/access/me").status_code == 200


# 3 -----------------------------------------------------------------------------------------


def test_organization_user_creates_memberships_within_authorized_scopes(world):
    ou = world.user("ou")
    ok = ou.post("/api/access/users", json=grant_body("outsider", "business_analyst", "project", world.ids["PA1"]))
    assert ok.status_code == 201, ok.text
    owner = ou.post("/api/access/users", json=grant_body("mem", "portfolio_owner", "portfolio", world.ids["A"]))
    assert owner.status_code == 201, owner.text
    # Not the other portfolio, and never a Super User.
    assert ou.post(
        "/api/access/users", json=grant_body("qe", "business_analyst", "project", world.ids["PB1"])
    ).status_code in DENIED
    assert ou.post(
        "/api/access/users", json=grant_body("qe", "organization_super_user", "organization", world.org)
    ).status_code in DENIED


# 4 -----------------------------------------------------------------------------------------


def test_portfolio_owner_cannot_manage_another_portfolio(world):
    po = world.user("po")
    assert po.post(
        "/api/access/users", json=grant_body("outsider", "business_analyst", "project", world.ids["PA1"])
    ).status_code == 201
    assert po.post(
        "/api/access/users", json=grant_body("outsider", "business_analyst", "project", world.ids["PB1"])
    ).status_code in DENIED
    assert po.put(
        f"/api/organization/portfolios/{world.ids['B']}", json={"name": "Taken over", "status": "active"}
    ).status_code in DENIED
    assert po.put(
        f"/api/catalog/projects/{world.ids['PB1']}", json={"name": "Taken over", "description": ""}
    ).status_code in DENIED
    assert po.get(f"/api/catalog/projects/{world.ids['PB1']}").status_code == 404
    assert po.post(f"/api/access/memberships/{world.membership_id('ba_b', world.ids['PB1'])}/revoke").status_code in DENIED
    assert {r["project_id"] for r in po.get("/api/catalog/projects").json()} == {world.ids["PA1"], world.ids["PA2"]}


# 5 -----------------------------------------------------------------------------------------


def test_qcoe_leader_cannot_administer_users(world):
    qcoe = world.user("qcoe")
    assert qcoe.post(
        "/api/access/users", json=grant_body("outsider", "project_member", "project", world.ids["PA1"])
    ).status_code in DENIED
    target = world.membership_id("ba", world.ids["PA1"])
    assert qcoe.put(f"/api/access/memberships/{target}", json={"permissions": ["requirements.delete"]}).status_code in DENIED
    assert qcoe.post(f"/api/access/memberships/{target}/revoke").status_code in DENIED
    assert qcoe.get("/api/access/users", params={"family": "project_users"}).status_code in DENIED | {200}
    assert world.find("memberships", {"membership_id": target})[0]["permissions"] == []
    assert world.user("qcoe").get("/api/access/audit").status_code in DENIED | {200}


# 6 -----------------------------------------------------------------------------------------


def test_qcoe_leader_cannot_reach_an_unassigned_project(world):
    qcoe = world.user("qcoe")
    assert [r["project_id"] for r in qcoe.get("/api/catalog/projects").json()] == [world.ids["PA1"]]
    for project in ("PA2", "PB1"):
        pid = world.ids[project]
        assert qcoe.get(f"/api/catalog/projects/{pid}").status_code == 404
        assert qcoe.get("/api/requirements", params={"project_id": pid}).status_code == 404
        assert qcoe.get("/api/analyses", params={"project_id": pid}).status_code == 404
    assert qcoe.get("/api/requirements", params={"project_id": world.ids["PA1"]}).status_code == 200


# 7 -----------------------------------------------------------------------------------------


def test_business_analyst_creates_requirements_only_with_the_permission(world):
    ba = world.user("ba")
    _, rows = analyze(ba, context(world, "PA1"))
    assert rows and all(r["status"] == "pending" for r in rows)
    # The same call from a project member, who holds no generate permission, spends nothing.
    before = world.count("llm_requests")
    refused = world.user("mem").post("/api/analyses", data={**context(world, "PA1"), "context": "Members renew books."})
    assert refused.status_code == 403
    assert world.count("llm_requests") == before
    # An analyst without the permission explicitly removed is refused too.
    mid = world.membership_id("ba", world.ids["PA1"])
    assert world.user("su").put(f"/api/access/memberships/{mid}", json={"restricted_permissions": ["discovery.generate"]}).status_code == 200
    assert ba.post("/api/analyses", data={**context(world, "PA1"), "context": "Again."}).status_code == 403


# 8 -----------------------------------------------------------------------------------------


def test_quality_engineer_cannot_approve_and_neither_can_the_analyst(world):
    _, rows = analyze(world.user("ba"), context(world, "PA1"))
    rid = rows[0]["requirement_id"]
    pid = world.ids["PA1"]
    for key in ("qe", "ba", "mem", "qcoe", "rev"):
        answer = world.user(key).post(
            f"/api/requirements/{rid}/decision", params={"project_id": pid}, json={**guard(), "status": "approved"}
        )
        assert answer.status_code == 403, (key, answer.text)
    row = world.user("ba").get(f"/api/requirements/{rid}", params={"project_id": pid}).json()
    assert row["status"] == "pending"
    assert world.user("qe").post(
        f"/api/requirements/{rid}/reevaluation", params={"project_id": pid}, json=guard()
    ).status_code == 403


# 9 -----------------------------------------------------------------------------------------


def test_reviewer_cannot_decide_without_an_assignment_or_direct_permission(world):
    """The assigned-review decision path arrives with the governed approval queue (Milestone 3).

    Until then a Reviewer holds review rights but no direct decision permission.
    """
    _, rows = analyze(world.user("ba"), context(world, "PA1"))
    rid = rows[0]["requirement_id"]
    pid = world.ids["PA1"]
    rev = world.user("rev")
    assert rev.get(f"/api/requirements/{rid}", params={"project_id": pid}).status_code == 200
    assert rev.post(
        f"/api/requirements/{rid}/decision", params={"project_id": pid}, json={**guard(), "status": "approved"}
    ).status_code == 403
    assert rev.post(
        f"/api/requirements/{rid}/decision",
        params={"project_id": pid},
        json={**guard(), "status": "rejected", "reason": "No."},
    ).status_code == 403


# 10 ----------------------------------------------------------------------------------------


def test_project_member_cannot_do_ungranted_operations(world):
    _, rows = analyze(world.user("ba"), context(world, "PA1"))
    rid, pid = rows[0]["requirement_id"], world.ids["PA1"]
    mem = world.user("mem")
    assert mem.get(f"/api/requirements/{rid}", params={"project_id": pid}).status_code == 200
    scope = {"params": {"project_id": pid}}
    assert mem.post(f"/api/requirements/{rid}/reevaluation", json=guard(), **scope).status_code == 403
    assert mem.post(f"/api/requirements/{rid}/proposal", json={**guard(), "instructions": "Shorter"}, **scope).status_code == 403
    assert mem.delete(f"/api/requirements/{rid}", **scope).status_code == 403
    assert mem.put(f"/api/catalog/projects/{pid}", json={"name": "Renamed", "description": ""}).status_code == 403
    assert mem.put("/api/settings", json={}).status_code == 403
    assert mem.post("/api/access/users", json=grant_body("outsider", "project_member", "project", pid)).status_code in DENIED
    assert mem.post(f"/api/catalog/projects/{pid}/lifecycle", json={"status": "archived"}).status_code == 403


# 11 ----------------------------------------------------------------------------------------


def test_manipulated_identifiers_do_not_bypass_authorization(world):
    ba_b = world.user("ba_b")
    _, other = analyze(ba_b, context(world, "PB1"))
    rid = other[0]["requirement_id"]
    ba = world.user("ba")
    # A requirement is only ever served inside its own project, whatever project is claimed.
    for pid in (world.ids["PA1"], world.ids["PB1"], world.ids["PA2"], "PROJECT-forged", ""):
        status = ba.get(f"/api/requirements/{rid}", params={"project_id": pid}).status_code
        assert status in DENIED | {422}, (pid, status)
    assert ba.get(f"/api/requirements/{rid}/history", params={"project_id": world.ids["PB1"]}).status_code == 404
    # A project of one's own cannot be combined with another project's feature or release.
    mixed = {**context(world, "PA1"), "feature_id": world.ids["PB1.feature_id"]}
    before = world.count("llm_requests")
    assert ba.post("/api/analyses", data={**mixed, "context": "Mixed."}).status_code in {403, 404, 422}
    assert world.count("llm_requests") == before
    # Memberships and portfolios are addressed by identifier too.
    foreign = world.membership_id("ba_b", world.ids["PB1"])
    assert world.user("po").put(f"/api/access/memberships/{foreign}", json={"permissions": []}).status_code in DENIED
    assert world.user("po").post(
        "/api/catalog/projects", json={"name": "Hidden", "portfolio_id": world.ids["B"]}
    ).status_code in DENIED | {422}
    assert world.user("po").post(
        "/api/catalog/projects", json={"name": "Hidden", "portfolio_id": "PORTFOLIO-forged"}
    ).status_code in DENIED | {422}


# 12 ----------------------------------------------------------------------------------------


def test_revoked_access_is_rejected_even_with_an_existing_session(world):
    ba, su = world.user("ba"), world.user("su")
    pid = world.ids["PA1"]
    assert ba.get("/api/requirements", params={"project_id": pid}).status_code == 200
    mid = world.membership_id("ba", pid)
    assert su.post(f"/api/access/memberships/{mid}/revoke").status_code == 200
    # Same cookie, same CSRF token: the very next request is refused.
    assert ba.get("/api/requirements", params={"project_id": pid}).status_code == 404
    assert ba.get("/api/catalog/projects").json() == []
    assert su.post(f"/api/access/memberships/{mid}/restore").status_code == 200
    assert ba.get("/api/requirements", params={"project_id": pid}).status_code == 200
    # A removed membership does not come back by itself, and a deactivated account loses its session.
    assert su.delete(f"/api/access/memberships/{mid}").status_code == 200
    assert ba.get("/api/requirements", params={"project_id": pid}).status_code == 404
    assert su.post(f"/api/access/accounts/{world.account_id('mem')}/deactivate").status_code == 200
    assert world.user("mem").get("/api/access/me").status_code == 401
    assert world.find("accounts", {"_id": email("mem")})[0]["status"] != "active"


# 13 ----------------------------------------------------------------------------------------


def test_permission_changes_cannot_elevate_the_acting_user(world):
    own_ou = world.membership_id("ou", world.ids["A"])
    ou = world.user("ou")
    assert ou.put(f"/api/access/memberships/{own_ou}", json={"permissions": ["requirements.approve"]}).status_code in DENIED | {422}
    po = world.user("po")
    pid = world.ids["PA1"]
    # Outside the delegable set, an administrative permission, or an unknown one: all refused.
    for permission in ("requirements.approve", "settings.manage", "organization_users.create", "made.up"):
        refused = po.post(
            "/api/access/users",
            json=grant_body("outsider", "business_analyst", "project", pid, permissions=[permission]),
        )
        assert refused.status_code in {403, 422}, (permission, refused.text)
    assert world.find("memberships", {"account_id": world.account_id("outsider")}) == []
    # Nobody edits their own access, and a Portfolio Owner cannot mint another Portfolio Owner.
    own_po = world.membership_id("po", world.ids["A"])
    assert po.put(f"/api/access/memberships/{own_po}", json={"permissions": ["requirements.review"]}).status_code in DENIED
    assert po.post(
        "/api/access/users", json=grant_body("outsider", "portfolio_owner", "portfolio", world.ids["A"])
    ).status_code in DENIED
    # A project role cannot be widened past what its holder's grantor may delegate.
    ba = world.user("ba")
    own_ba = world.membership_id("ba", pid)
    assert ba.put(f"/api/access/memberships/{own_ba}", json={"permissions": ["requirements.approve"]}).status_code in DENIED
    # The Super User role is never assignable through the API.
    assert world.user("su").post(
        "/api/access/users", json=grant_body("outsider", "organization_super_user", "organization", world.org)
    ).status_code in {403, 422}
    assert "requirements.approve" not in world.find("memberships", {"membership_id": own_ba})[0]["permissions"]


# 16 ----------------------------------------------------------------------------------------


def test_approved_requirements_stay_immutable(world):
    _, rows = analyze(world.user("ba"), context(world, "PA1"))
    row = rows[0]
    rid, pid = row["requirement_id"], world.ids["PA1"]
    # Direct decision rights come only from an explicit grant, as migrated owners hold them.
    world.grant("outsider", "business_analyst", "project", pid, permissions=["requirements.approve", "requirements.reject"])
    approver = world.user("outsider")
    done = approver.post(
        f"/api/requirements/{rid}/decision", params={"project_id": pid}, json={**guard(), "status": "approved"}
    )
    assert done.status_code == 200, done.text
    content = {k: row[k] for k in ("title", "description", "acceptance_criteria", "clarification_notes")}
    later = guard(sequence=2, status="approved")
    for user in ("ba", "outsider"):
        who = world.user(user)
        assert who.post(f"/api/requirements/{rid}/revision", params={"project_id": pid}, json={**later, "content": content}).status_code == 409
        assert who.post(
            f"/api/requirements/{rid}/decision", params={"project_id": pid}, json={**later, "status": "rejected", "reason": "Changed mind."}
        ).status_code in {403, 409}
    assert world.find("requirements", {"requirement_id": rid})[0]["status"] == "approved"


# 17 (scope of listings; dashboards arrive with Milestone 2) ----------------------------------


def test_listings_and_counts_respect_scope(world):
    ids = world.ids
    expected = {
        "su": {ids["PA1"], ids["PA2"], ids["PB1"]},
        "po": {ids["PA1"], ids["PA2"]},
        "po_b": {ids["PB1"]},
        "ou": {ids["PA1"], ids["PA2"]},
        "ou2": set(),
        "ba": {ids["PA1"]},
        "ba_b": {ids["PB1"]},
        "outsider": set(),
    }
    for key, projects in expected.items():
        rows = world.user(key).get("/api/catalog/projects")
        assert rows.status_code == 200, key
        assert {r["project_id"] for r in rows.json()} == projects, key
    # Counts are computed over the caller's projects only.
    analyze(world.user("ba_b"), context(world, "PB1"))
    seen = {r["project_id"]: r["counts"]["total"] for r in world.user("su").get("/api/catalog/projects").json()}
    assert seen[ids["PB1"]] >= 1 and seen[ids["PA1"]] == 0
    assert {r["project_id"]: r["counts"]["total"] for r in world.user("ba").get("/api/catalog/projects").json()} == {ids["PA1"]: 0}


# 18 ----------------------------------------------------------------------------------------


def test_every_api_route_declares_an_authorization_guard(world):
    """A route added without a guard fails here, so no endpoint can quietly be left open."""
    app = world.client.app
    public = ("/api/auth/", "/api/health")
    unguarded = []

    def calls(dependant):
        for dep in dependant.dependencies:
            yield dep.call
            yield from calls(dep)

    for route in app.routes:
        if not isinstance(route, APIRoute) or not route.path.startswith("/api"):
            continue
        if route.path.startswith(public) and not route.path.startswith("/api/health/database"):
            continue
        if not any(getattr(call, "guarded", False) for call in calls(route.dependant)):
            unguarded.append(f"{sorted(route.methods)} {route.path}")
    assert unguarded == [], unguarded


def test_hidden_frontend_actions_are_not_the_only_barrier(world):
    """Capabilities in /me are advisory; the server refuses the same actions regardless."""
    mem = world.user("mem")
    me = mem.get("/api/access/me").json()
    pid = world.ids["PA1"]
    caps = next(x for x in me["capabilities"]["projects"] if x["project_id"] == pid)
    assert "requirements.approve" not in caps["permissions"] and "projects.update" not in caps["permissions"]
    for method, url, body in (
        ("put", f"/api/catalog/projects/{pid}", {"name": "x", "description": ""}),
        ("post", "/api/organization/portfolios", {"name": "x", "description": ""}),
        ("post", f"/api/catalog/projects/{pid}/lifecycle", {"status": "archived"}),
        ("put", "/api/settings", {}),
    ):
        assert getattr(mem, method)(url, json=body).status_code == 403, url


def test_unknown_roles_and_permissions_grant_nothing():
    assert p.effective("made_up_role", "project", ["requirements.approve"], []) == frozenset()
    assert access.Authorize("projects.read").permission == "projects.read"
    with pytest.raises(RuntimeError):
        access.Authorize("made.up")
    with pytest.raises(RuntimeError):
        access.ProjectAccess("made.up")
