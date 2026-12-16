"""Role-based access control: the focused verification cases for Milestone 1.

Every case runs against a synthetic organization in an isolated database, with real password
sessions and a local inference fixture. No real account, workspace or model provider is involved.
"""

import pytest

from backend.app import access
from backend.app.rbac import permissions as p

from . import route_audit
from .rbac_world import PASSWORD, analyze, context, email, open_world, populate, settings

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
    owner = ou.post("/api/access/users", json=grant_body("newbie", "portfolio_owner", "portfolio", world.ids["A"]))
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
    # A deactivated account is told so at sign-in and cannot obtain a session at all.
    blocked = world.client.post("/api/auth/login", json={"email": email("mem"), "password": PASSWORD})
    assert blocked.status_code == 403 and "suspended" in blocked.json()["detail"]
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
    seen = {r["project_id"]: r["counts"]["total"] for r in world.user("po_b").get("/api/catalog/projects").json()}
    assert seen[ids["PB1"]] >= 1 and set(seen) == {ids["PB1"]}
    # An administrator who may not read requirements gets no figure at all, not a zero; the Super User
    # holds every permission, so it sees every figure.
    assert all("total" not in r["counts"] for r in world.user("ou").get("/api/catalog/projects").json())
    assert all("total" in r["counts"] for r in world.user("su").get("/api/catalog/projects").json())
    assert {r["project_id"]: r["counts"]["total"] for r in world.user("ba").get("/api/catalog/projects").json()} == {ids["PA1"]: 0}


# 18 ----------------------------------------------------------------------------------------


# Endpoints that declare no RBAC guard on purpose. Everything else must carry one.
#
# PUBLIC: reachable without a session (the middleware's own allow-list). They authenticate a caller
# or report liveness; none returns workspace data.
PUBLIC_ENDPOINTS = {
    "GET /api/health",
    "GET /api/auth/session",
    "POST /api/auth/login",
    "POST /api/auth/federated",
}
# SESSION ONLY: the middleware requires a valid session and CSRF token, and the handler acts only
# on the caller's own account and sign-in methods. They never touch a project, portfolio or another
# person, so there is no resource scope to authorize.
SESSION_ONLY_ENDPOINTS = {
    "GET /api/auth/identities",
    "POST /api/auth/identities",
    "POST /api/auth/identities/{provider}/unlink",
    "POST /api/auth/logout",
}


def test_every_api_route_declares_an_authorization_guard(world):
    """Walks every included router, so a route added without a guard fails here."""
    from backend.app import auth

    app = world.client.app
    seen = route_audit.describe(app)
    assert len(seen) > 55, "the walk found too few routes; included routers are probably not expanded"
    assert {path for path in (r.split(" ", 1)[1] for r in PUBLIC_ENDPOINTS)} == set(auth.PUBLIC)
    assert route_audit.unguarded(app) == sorted(PUBLIC_ENDPOINTS | SESSION_ONLY_ENDPOINTS)
    # The routers that used to be skipped are covered, and the legacy-association route is guarded.
    by_route = dict(seen)
    assert by_route["GET /api/access/users"] == "member"
    assert by_route["POST /api/organization/portfolios"] == "portfolios.create"
    assert by_route["GET /api/catalog/migration"] == "organization.manage_structure"
    assert by_route["POST /api/requirements/{rid}/revision"] == "project:requirements.edit"


def test_the_route_audit_detects_an_unguarded_route():
    """The audit itself is tested: nested and included routers, router-level and route-level guards."""
    from fastapi import APIRouter, Depends, FastAPI

    from backend.app.access import Authorize

    inner = APIRouter(prefix="/inner")

    @inner.get("/open")
    async def open_route():
        return {}

    @inner.get("/closed", dependencies=[Depends(Authorize("projects.read"))])
    async def closed_route():
        return {}

    outer = APIRouter(prefix="/api/outer")
    outer.include_router(inner)

    @outer.get("/direct")
    async def direct_route():
        return {}

    guarded = APIRouter(prefix="/api/guarded", dependencies=[Depends(Authorize())])

    @guarded.get("/anything")
    async def anything():
        return {}

    app = FastAPI()
    app.include_router(outer)
    app.include_router(guarded)
    assert route_audit.unguarded(app) == ["GET /api/outer/direct", "GET /api/outer/inner/open"]
    assert dict(route_audit.describe(app))["GET /api/outer/inner/closed"] == "projects.read"
    assert dict(route_audit.describe(app))["GET /api/guarded/anything"] == "signed-in"

    # The real application: a route added without a guard is reported, whichever router it joins.
    from backend.app.main import make_app

    real = make_app(settings("http://127.0.0.1:1/v1"))
    before = route_audit.unguarded(real)
    stray = APIRouter(prefix="/api/stray")

    @stray.post("/open")
    async def stray_open():
        return {}

    real.include_router(stray)
    assert route_audit.unguarded(real) == sorted([*before, "POST /api/stray/open"])


def test_legacy_association_data_needs_organization_administration(world):
    """Ordinary membership must not reveal legacy project identifiers."""
    for key in ("ba", "po", "qcoe", "mem", "outsider", "ou"):
        assert world.user(key).get("/api/catalog/migration").status_code == 403, key
    assert world.user("su").get("/api/catalog/migration").status_code == 200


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


# Milestone 1.1: administrative authority, assignable roles and delegable permissions come from
# the same membership --------------------------------------------------------------------------


def _who(*grants):
    from backend.app.rbac.principal import Grant, Principal

    return Principal(
        "ACC-actor", "actor@example.test", "Actor", "O", "active",
        tuple(Grant(f"M{i}", role, st, sid, "O", p.effective(role, st, (), ())) for i, (role, st, sid) in enumerate(grants)),
    )


def test_delegation_never_pairs_authority_from_one_membership_with_another_s_capabilities():
    from backend.app.rbac import service
    from backend.app.rbac.principal import ResourceScope

    scope = ResourceScope("O", portfolio_id="A")
    owner = ("portfolio_owner", "portfolio", "A")
    view_only = ("organization_user", "organization", "O")
    delegating = ("organization_user", "portfolio", "A")

    def check(grants, role, permissions=()):
        return service.check_admin(_who(*grants), "create", role, scope, permissions=permissions)

    # Negative: the reproduced escalation. A view-only organization membership adds nothing.
    assert check([owner], "portfolio_owner")
    assert check([owner, view_only], "portfolio_owner")
    assert check([owner, view_only], "business_analyst", ["requirements.approve"])
    assert check([view_only], "business_analyst")
    # Positive: what each membership legitimately allows, alone or alongside another.
    assert check([owner], "business_analyst", ["requirements.review"]) is None
    assert check([owner, view_only], "business_analyst", ["requirements.review"]) is None
    assert check([owner], "qcoe_leader") is None
    # The delegating membership may name a Portfolio Owner and delegate content it does not exercise.
    assert check([delegating], "portfolio_owner") is None
    assert check([delegating], "business_analyst", ["requirements.approve"]) is None
    assert check([delegating, owner], "portfolio_owner") is None
    # Authority at another portfolio does not carry over.
    assert service.check_admin(
        _who(("portfolio_owner", "portfolio", "B")), "create", "business_analyst", scope
    )


def test_the_roles_listing_only_marks_roles_the_caller_can_really_assign(world):
    flagged = {r["role_id"] for r in world.user("po").get("/api/access/roles").json() if r["assignable"]}
    assert "portfolio_owner" not in flagged and "organization_user" not in flagged
    assert "business_analyst" in flagged
    # A view-only Organization User administers nobody.
    world.grant("newbie", "organization_user", "organization", world.org)
    viewer = {r["role_id"] for r in world.user("newbie").get("/api/access/roles").json() if r["assignable"]}
    assert viewer == set()
    ou = {r["role_id"] for r in world.user("ou").get("/api/access/roles").json() if r["assignable"]}
    assert "portfolio_owner" in ou and "organization_super_user" not in ou


def test_a_portfolio_owner_cannot_also_hold_an_organization_membership(world):
    """One role per account: a second, view-only role is refused rather than blended in."""
    refused = world.user("su").post(
        "/api/access/users", json=grant_body("po", "organization_user", "organization", world.org)
    )
    assert refused.status_code == 409, refused.text
    po = world.user("po")
    created = po.post(
        "/api/access/users", json=grant_body("outsider", "portfolio_owner", "portfolio", world.ids["A"])
    )
    assert created.status_code == 403, created.text
    approve = po.post(
        "/api/access/users",
        json=grant_body("outsider", "business_analyst", "project", world.ids["PA1"], permissions=["requirements.approve"]),
    )
    assert approve.status_code == 403, approve.text
    assert world.find("memberships", {"account_id": world.account_id("outsider")}) == []
    # What the portfolio membership itself allows still works.
    allowed = po.post(
        "/api/access/users", json=grant_body("outsider", "reviewer", "project", world.ids["PA1"], permissions=["requirements.review"])
    )
    assert allowed.status_code == 201, allowed.text


def test_content_permissions_are_delegated_without_being_exercised(world):
    """An Organization User holds no requirement permission, yet may grant one inside its scope."""
    ou = world.user("ou")
    pid = world.ids["PA1"]
    granted = ou.post(
        "/api/access/users",
        json=grant_body("outsider", "reviewer", "project", pid, permissions=["actions.approve", "requirements.approve"]),
    )
    assert granted.status_code == 201, granted.text
    # The grantee then holds exactly that, and the grantor still cannot approve anything.
    me = world.user("outsider").get("/api/access/me").json()
    perms = next(x for x in me["capabilities"]["projects"] if x["project_id"] == pid)["permissions"]
    assert "requirements.approve" in perms and "actions.approve" in perms
    ou_me = ou.get("/api/access/me").json()
    assert all("requirements.approve" not in x["permissions"] for x in ou_me["capabilities"]["projects"])
    # Outside the grantor's scope it still fails.
    assert ou.post(
        "/api/access/users", json=grant_body("qe", "reviewer", "project", world.ids["PB1"], permissions=["requirements.approve"])
    ).status_code in DENIED


def test_a_reviewer_has_no_decision_permission_unless_granted():
    assert "actions.approve" not in p.preset(p.REVIEWER, p.PROJECT)
    assert not {"requirements.approve", "requirements.reject", "requirements.request_changes"} & p.preset(p.REVIEWER, p.PROJECT)
    # A Portfolio Owner may delegate the decision permission inside its own portfolio.
    assert "actions.approve" in p.ROLES[p.PORTFOLIO_OWNER].delegable
    assert p.PORTFOLIO_OWNER not in p.ROLES[p.PORTFOLIO_OWNER].assignable


def test_project_metadata_access_does_not_leak_requirement_or_analysis_statistics(world):
    ctx = context(world, "PA1")
    sid, rows = analyze(world.user("ba"), ctx)
    assert rows
    # Someone who administers the project sees that it exists, never what was generated in it.
    for key in ("ou", "po_b"):
        listing = world.user(key).get("/api/catalog/projects").json()
        for project in listing:
            if project["project_id"] != world.ids["PA1"]:
                continue
            assert not ({"total", "pending", "approved", "rejected", "analyses", "failed", "active"} & set(project["counts"])), key
            assert "requirements" in project["restricted_counts"] and "analyses" in project["restricted_counts"]
            assert {"features", "releases"} <= set(project["counts"])
        for kind in ("features", "releases"):
            for row in world.user(key).get(f"/api/catalog/{kind}").json():
                if row["project_id"] == world.ids["PA1"]:
                    assert "total" not in row["counts"] and row["restricted_counts"] == ["requirements"], (key, kind)
    # Someone who may read the project's requirements does see them, and nothing is flagged. That
    # includes the Super User, who holds every permission.
    boss = next(r for r in world.user("su").get("/api/catalog/projects").json() if r["project_id"] == world.ids["PA1"])
    assert boss["counts"]["total"] == len(rows) and "restricted_counts" not in boss
    mine = next(r for r in world.user("mem").get("/api/catalog/projects").json() if r["project_id"] == world.ids["PA1"])
    assert mine["counts"]["total"] == len(rows) and "restricted_counts" not in mine
    assert mine["counts"]["analyses"] == 1
    # The signed-in summary carries capabilities, not statistics.
    me = world.user("ou").get("/api/access/me").json()
    assert all("counts" not in x for x in me["capabilities"]["projects"])


def test_an_account_has_exactly_one_workspace_and_nothing_to_switch_to(world):
    su = world.user("su")
    me = su.get("/api/access/me").json()
    assert [w["role_id"] for w in me["workspaces"]] == ["organization_super_user"]
    assert me["workspace_role"] == "organization_super_user"
    assert me["access"]["state"] == "active"
    # A second role is refused through the API...
    assert su.post("/api/access/users", json=grant_body("ba", "quality_engineer", "project", world.ids["PA2"])).status_code == 409
    # ...and a conflicting pair that predates the rule fails closed instead of choosing for the person.
    world.grant("ba", "quality_engineer", "project", world.ids["PA2"])
    both = world.user("ba")
    inconsistent = both.get("/api/access/me").json()
    assert inconsistent["workspaces"] == [] and inconsistent["access"]["state"] == "inconsistent"
    assert both.get("/api/catalog/projects").json() == []
    # There is no way to select a workspace: the endpoint is gone, and a stored preference is ignored.
    for role in ("business_analyst", "quality_engineer", "organization_super_user"):
        assert both.put("/api/access/workspace", json={"role_id": role}).status_code in {404, 405}
    world.run_preference("ba", "last_workspace_role", "quality_engineer")
    assert both.get("/api/access/me").json()["workspace_role"] is None
    # A Super User with a leftover operational membership operates only as the Super User.
    world.grant("su", "business_analyst", "project", world.ids["PA1"])
    only = world.user("su").get("/api/access/me").json()
    assert [w["role_id"] for w in only["workspaces"]] == ["organization_super_user"]
    assert all(m["role_id"] == "organization_super_user" for m in only["memberships"])
    # ...but that Super User holds every permission, so its one role reaches the project's requirements.
    assert world.user("su").get("/api/requirements", params={"project_id": world.ids["PA1"]}).status_code == 200
