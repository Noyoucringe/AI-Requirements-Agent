"""Invitation hardening (Milestone 1.1).

An invitation is a pre-authorization, so it is re-validated from current state whenever it could take
effect: the issuer must still be an active account that is authorized to make exactly that grant,
the role, permissions and scope must still be valid, and the redeeming account's address must be
verified. A failing invitation is marked ``invalid`` with a reason and is never reported redeemed.
"""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from pymongo import AsyncMongoClient, MongoClient

from backend.app.auth import hash_password
from backend.app.federated import GOOGLE
from backend.app.rbac import service
from backend.tests.rbac_world import PASSWORD, email, open_world, populate
from backend.tests.test_accounts import A, client, documents, google, make_project, sign_in_admin, workspace  # noqa: F401
from backend.tests.test_rbac import grant_body

pytestmark = pytest.mark.explicit_scope

NEW = "newcomer"


@pytest.fixture
def world(provider_server):
    with open_world(provider_server[0]) as w:
        yield populate(w)


def add_account(world, key, *, verified=True, status="active"):
    """An account created after the invitation was issued; verified ones link a Google identity."""
    now = datetime.now(UTC)
    address = email(key)
    row = {
        "_id": address, "account_id": "ACC-" + uuid4().hex, "password_hash": hash_password(PASSWORD),
        "name": key.upper(), "status": status, "email_verified": verified, "identities": [],
        "created_at": now, "updated_at": now,
    }
    if verified:
        row["identities"] = [{"provider": GOOGLE, "key": f"{GOOGLE}:{address}", "firebase_uid": "uid-" + key,
                              "subject": "sub-" + key, "email": address, "linked_at": now}]
    with MongoClient(world.cfg.mongodb_uri.get_secret_value()) as mongo:
        mongo[world.cfg.mongodb_database].accounts.insert_one(row)


def update(world, collection, query, change):
    with MongoClient(world.cfg.mongodb_uri.get_secret_value()) as mongo:
        mongo[world.cfg.mongodb_database][collection].update_many(query, change)


def invite(world, issuer, role, scope_type, scope_id, key=NEW, **extra):
    made = world.user(issuer).post("/api/access/users", json=grant_body(key, role, scope_type, scope_id, **extra))
    assert made.status_code == 201, made.text
    assert made.json()["pending"] is True
    return made.json()["id"]


def state(world, invitation_id):
    return world.find("invitations", {"invitation_id": invitation_id})[0]


def memberships_of(world, key):
    return world.find("memberships", {"account_id": world.account_id(key)})


def test_a_valid_invitation_is_redeemed_by_the_verified_account(world):
    pid = world.ids["PA1"]
    inv = invite(world, "po", "reviewer", "project", pid, permissions=["requirements.review"])
    add_account(world, NEW)
    got = world.user(NEW).post("/api/access/invitations/redeem")
    assert got.status_code == 200, got.text
    assert [(m["role_id"], m["scope_id"]) for m in got.json()["redeemed"]] == [("reviewer", pid)]
    assert state(world, inv)["status"] == "redeemed"
    mine = memberships_of(world, NEW)
    assert len(mine) == 1 and mine[0]["source"] == "invitation" and mine[0]["permissions"] == ["requirements.review"]
    # Nothing more to redeem the second time.
    assert world.user(NEW).post("/api/access/invitations/redeem").json()["redeemed"] == []
    assert len(memberships_of(world, NEW)) == 1


def test_an_unverified_account_cannot_redeem(world):
    inv = invite(world, "po", "reviewer", "project", world.ids["PA1"])
    add_account(world, NEW, verified=False)
    assert world.user(NEW).post("/api/access/invitations/redeem").status_code == 403
    assert state(world, inv)["status"] == "pending" and memberships_of(world, NEW) == []


def test_an_account_can_only_redeem_invitations_for_its_own_address(world):
    invite(world, "po", "reviewer", "project", world.ids["PA1"], key="someone")  # addressed to someone else
    add_account(world, NEW)
    assert world.user(NEW).post("/api/access/invitations/redeem").json()["redeemed"] == []
    assert memberships_of(world, NEW) == []


def test_revoking_the_issuer_invalidates_their_pending_invitations_at_once(world):
    pid = world.ids["PA1"]
    inv = invite(world, "po", "reviewer", "project", pid)
    add_account(world, NEW)
    revoked = world.user("su").post(f"/api/access/memberships/{world.membership_id('po', world.ids['A'])}/revoke")
    assert revoked.status_code == 200, revoked.text
    row = state(world, inv)
    assert row["status"] == "invalid" and row["invalid_reason"]
    assert world.user(NEW).post("/api/access/invitations/redeem").json()["redeemed"] == []
    assert memberships_of(world, NEW) == []
    # Restoring the issuer does not revive an invitation that was withdrawn.
    world.user("su").post(f"/api/access/memberships/{world.membership_id('po', world.ids['A'])}/restore")
    assert state(world, inv)["status"] == "invalid"


def test_deactivating_the_issuer_invalidates_their_pending_invitations(world):
    inv = invite(world, "ou", "reviewer", "project", world.ids["PA1"])
    done = world.user("su").post(f"/api/access/accounts/{world.account_id('ou')}/deactivate")
    assert done.status_code == 200, done.text
    assert state(world, inv)["status"] == "invalid"
    assert "active" in state(world, inv)["invalid_reason"].lower()


def test_redemption_rechecks_the_issuer_even_without_the_revocation_hook(world):
    """The guarantee holds when authority was lost by any route, including a direct data change."""
    inv = invite(world, "po", "reviewer", "project", world.ids["PA1"])
    add_account(world, NEW)
    update(world, "memberships", {"account_id": world.account_id("po")}, {"$set": {"status": "revoked"}})
    assert state(world, inv)["status"] == "pending"  # nothing noticed yet
    assert world.user(NEW).post("/api/access/invitations/redeem").json()["redeemed"] == []
    assert state(world, inv)["status"] == "invalid" and memberships_of(world, NEW) == []


def test_a_deleted_scope_is_never_marked_redeemed(world):
    doomed = world.ids["PA2"]
    inv = invite(world, "po", "reviewer", "project", doomed)
    # A scope that disappears by some other route is caught when redemption is attempted.
    other = invite(world, "po", "reviewer", "project", world.ids["PA1"], key="late")
    gone = world.user("su").request("DELETE", f"/api/catalog/projects/{doomed}", json={"project_name": "Project A2"})
    assert gone.status_code == 200, gone.text
    assert state(world, inv)["status"] == "invalid"
    update(world, "projects", {"project_id": world.ids["PA1"]}, {"$set": {"organization_id": "someone-else"}})
    add_account(world, NEW)
    add_account(world, "late")
    assert world.user(NEW).post("/api/access/invitations/redeem").json()["redeemed"] == []
    assert world.user("late").post("/api/access/invitations/redeem").json()["redeemed"] == []
    row = state(world, other)
    assert row["status"] == "invalid" and "scope" in row["invalid_reason"].lower()
    assert "redeemed_at" not in row and memberships_of(world, NEW) == [] and memberships_of(world, "late") == []


def test_an_invitation_beyond_the_issuer_s_delegation_never_redeems(world):
    """Role and permissions are checked against the issuer's qualifying membership at redemption."""
    add_account(world, NEW)
    now = datetime.now(UTC)

    def forge(role, scope_type, scope_id, issuer, permissions=()):
        row = {"invitation_id": "INV-" + uuid4().hex, "organization_id": world.org, "email": email(NEW), "name": "",
               "role_id": role, "scope_type": scope_type, "scope_id": scope_id, "permissions": list(permissions),
               "restricted_permissions": [], "status": "pending", "issued_by": issuer, "created_at": now,
               "expires_at": now + timedelta(days=1)}
        with MongoClient(world.cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo[world.cfg.mongodb_database].invitations.insert_one(row)
        return row["invitation_id"]

    forged = [
        forge("organization_super_user", "organization", world.org, world.account_id("ou")),  # never assignable
        forge("portfolio_owner", "portfolio", world.ids["A"], world.account_id("po")),  # a Portfolio Owner may not
        forge("reviewer", "project", world.ids["PB1"], world.account_id("po")),  # another portfolio
        forge("reviewer", "project", world.ids["PA1"], world.account_id("mem")),  # no administrative authority
        forge("reviewer", "project", world.ids["PA1"], "local_operator"),  # an issuer with no account
        forge("reviewer", "project", world.ids["PA1"], world.account_id("po"), ["not.a.permission"]),
    ]
    assert world.user(NEW).post("/api/access/invitations/redeem").json()["redeemed"] == []
    assert memberships_of(world, NEW) == []
    assert {state(world, i)["status"] for i in forged} == {"invalid"}
    assert all(state(world, i)["invalid_reason"] for i in forged)


def test_a_suspended_account_cannot_redeem(world):
    inv = invite(world, "po", "reviewer", "project", world.ids["PA1"])
    add_account(world, NEW, status="suspended")
    async def attempt():
        c = AsyncMongoClient(world.cfg.mongodb_uri.get_secret_value(), tz_aware=True)
        try:
            db = c[world.cfg.mongodb_database]
            return await service.redeem_invitations(db, await db.accounts.find_one({"_id": email(NEW)}), world.org)
        finally:
            await c.close()

    assert asyncio.run(attempt()) == []
    assert state(world, inv)["status"] == "pending" and memberships_of(world, NEW) == []


# Registration policy ---------------------------------------------------------------------------


def invited_workspace(workspace, bypass):  # noqa: F811
    cfg, _ = workspace
    cfg = cfg.model_copy(update={"auth_registration_allowlist": "workspace.example", "auth_invitations_bypass_allowlist": bypass})
    from backend.tests.test_federated import Stub

    return cfg, Stub(cfg)


def issue(c, csrf, who, project):
    answer = c.post(
        "/api/access/users",
        json={"name": "Invited", "email": who, "role_id": "reviewer", "scope_type": "project", "scope_id": project,
              "permissions": ["requirements.review"]},
        headers={"X-CSRF-Token": csrf},
    )
    assert answer.status_code == 201, answer.text
    return answer.json()["id"]


def test_an_invitation_does_not_bypass_the_allowlist_unless_the_policy_says_so(workspace):  # noqa: F811
    cfg, verifier = invited_workspace(workspace, bypass=False)
    with client(cfg, verifier) as c:
        csrf = sign_in_admin(c, cfg)
        project = make_project(c, csrf, "Invited project")
        issue(c, csrf, A, project)
        c.cookies.clear()
        refused = google(c, verifier, A)
        assert refused.status_code == 403 and "not open for registration" in refused.json()["detail"]
    assert [r["_id"] for r in documents(cfg, "accounts", {"_id": A})] == []
    assert documents(cfg, "invitations")[0]["status"] == "pending"


def test_an_authorized_invitation_may_bypass_the_allowlist_by_explicit_policy(workspace):  # noqa: F811
    cfg, verifier = invited_workspace(workspace, bypass=True)
    with client(cfg, verifier) as c:
        csrf = sign_in_admin(c, cfg)
        project = make_project(c, csrf, "Invited project")
        issue(c, csrf, A, project)
        c.cookies.clear()
        assert google(c, verifier, A).status_code == 200
    mine = documents(cfg, "memberships", {"account_id": documents(cfg, "accounts", {"_id": A})[0]["account_id"]})
    assert [(m["role_id"], m["scope_id"], m["source"]) for m in mine] == [("reviewer", project, "invitation")]
    assert documents(cfg, "invitations")[0]["status"] == "redeemed"


def test_a_stale_invitation_does_not_open_registration_even_with_the_bypass(workspace):  # noqa: F811
    cfg, verifier = invited_workspace(workspace, bypass=True)
    with client(cfg, verifier) as c:
        csrf = sign_in_admin(c, cfg)
        project = make_project(c, csrf, "Doomed project")
        issue(c, csrf, A, project)
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo[cfg.mongodb_database].projects.delete_many({"project_id": project})
        c.cookies.clear()
        refused = google(c, verifier, A)
        assert refused.status_code == 403
    assert documents(cfg, "accounts", {"_id": A}) == []


# Portfolio ownership, lifecycle transitions and background-job revalidation ----------------------


def portfolio_owner(world, portfolio):
    return world.find("portfolios", {"portfolio_id": portfolio})[0]["owner_account_id"]


def test_the_portfolio_owner_link_follows_the_owner_s_membership(world):
    su, A = world.user("su"), world.ids["A"]
    assigned = su.post(f"/api/organization/portfolios/{A}/owner", json={"name": "Outsider", "email": email("outsider")})
    assert assigned.status_code == 200, assigned.text
    owner = world.account_id("outsider")
    assert portfolio_owner(world, A) == owner
    mid = world.membership_id("outsider", A)
    assert su.post(f"/api/access/memberships/{mid}/revoke").status_code == 200
    assert portfolio_owner(world, A) is None
    assert su.post(f"/api/access/memberships/{mid}/restore").status_code == 200
    assert portfolio_owner(world, A) == owner
    assert su.delete(f"/api/access/memberships/{mid}").status_code == 200
    assert portfolio_owner(world, A) is None
    # Someone else's change never clears a pointer that names a different person.
    other = world.account_id("po")
    update(world, "portfolios", {"portfolio_id": A}, {"$set": {"owner_account_id": other}})
    world.user("su").post(f"/api/access/memberships/{world.membership_id('mem', world.ids['PA1'])}/revoke")
    assert portfolio_owner(world, A) == other


def test_deactivating_the_owner_clears_the_pointer_and_reactivating_restores_it(world):
    su, B = world.user("su"), world.ids["B"]
    owner = world.account_id("po_b")  # seeded as Portfolio Owner of B
    update(world, "portfolios", {"portfolio_id": B}, {"$set": {"owner_account_id": owner}})
    assert su.post(f"/api/access/accounts/{owner}/deactivate").status_code == 200
    assert portfolio_owner(world, B) is None
    assert su.post(f"/api/access/accounts/{owner}/activate").status_code == 200
    assert portfolio_owner(world, B) == owner


def test_project_lifecycle_only_makes_valid_moves(world):
    su, pid = world.user("su"), world.ids["PA2"]

    def move(status):
        return su.post(f"/api/catalog/projects/{pid}/lifecycle", json={"status": status})

    assert move("active").status_code == 200  # already active: no change
    assert move("setup").status_code == 409  # active -> setup is not a move
    assert move("archived").status_code == 200
    assert move("setup").status_code == 409  # archived -> setup is not a move
    assert move("active").status_code == 200  # reactivation is
    fresh = su.post("/api/catalog/projects", json={"name": "Fresh", "portfolio_id": world.ids["A"]}).json()["project_id"]
    assert world.find("projects", {"project_id": fresh})[0]["lifecycle_status"] == "setup"
    assert su.post(f"/api/catalog/projects/{fresh}/lifecycle", json={"status": "archived"}).status_code == 200
    assert su.post(f"/api/catalog/projects/{fresh}/lifecycle", json={"status": "active"}).status_code == 200
    assert su.post(f"/api/catalog/projects/{fresh}/lifecycle", json={"status": "setup"}).status_code == 409


def test_a_queued_analysis_is_refused_when_its_submitter_loses_access(world):
    """The worker re-checks the submitter before extraction, before generation and before saving."""
    import threading
    import time

    from backend.tests.rbac_world import context

    ctx = context(world, "PA1")
    jobs = world.client.app.state.jobs
    entered, gate = threading.Event(), threading.Event()
    original = jobs.processor.read

    async def held(*args, **kwargs):
        entered.set()
        await asyncio.to_thread(gate.wait, 30)
        return await original(*args, **kwargs)

    jobs.processor.read = held
    try:
        answer = world.user("ba").post("/api/analyses", data={**ctx, "context": "Members must renew books online."})
        assert answer.status_code == 202, answer.text
        sid = answer.json()["session_id"]
        assert entered.wait(15), "the worker never started extracting"
        update(world, "memberships", {"account_id": world.account_id("ba")}, {"$set": {"status": "revoked"}})
        gate.set()
        deadline = time.monotonic() + 30
        while True:
            row = world.find("analysis_sessions", {"session_id": sid})[0]
            if row["status"] in {"completed", "failed"}:
                break
            assert time.monotonic() < deadline
            time.sleep(0.1)
    finally:
        jobs.processor.read = original
        gate.set()
    assert row["status"] == "failed" and "Access was withdrawn" in row["error"]
    assert world.find("requirements", {"session_id": sid}) == []
    assert world.find("llm_requests", {"session_id": sid}) == []  # no model call was made for them


def test_the_worker_check_refuses_every_way_of_losing_access(world):
    jobs = world.client.app.state.jobs
    portal = world.client.portal
    pid = world.ids["PA1"]

    def check(created_by, project=pid):
        return portal.call(jobs.authorize, {"created_by": created_by, "project_id": project})

    ba = world.account_id("ba")
    check(ba)  # allowed while the membership stands
    from backend.app.models import Problem

    def refused(created_by, project=pid):
        with pytest.raises(Problem) as caught:
            check(created_by, project)
        assert "Access was withdrawn" in caught.value.message

    refused(world.account_id("mem"))  # a read-only member never could generate
    refused("ACC-unknown")
    refused(None)  # authentication is on, so an unrecorded submitter is refused
    refused(ba, "PROJECT-gone")
    update(world, "accounts", {"account_id": ba}, {"$set": {"status": "suspended"}})
    refused(ba)
    update(world, "accounts", {"account_id": ba}, {"$set": {"status": "active"}})
    check(ba)
    update(world, "memberships", {"account_id": ba}, {"$set": {"status": "revoked"}})
    refused(ba)
