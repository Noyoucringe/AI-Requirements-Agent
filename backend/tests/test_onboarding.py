"""Registration, pending access, administrator notifications and role assignment.

Everything uses isolated databases, a stubbed Firebase verifier and synthetic people. No
inference provider is called.
"""

import asyncio
from contextlib import contextmanager

import pytest
from fastapi.testclient import TestClient
from pymongo import MongoClient

from backend.app.main import make_app
from backend.app.rbac import onboarding, resolve

from .rbac_world import PEOPLE, World, email, populate, seed_accounts, settings
from .test_federated import Stub, claims

TOKEN = "x" * 40


class Visitor:
    """A person who signs in with Google. Requests carry only their own cookie jar and CSRF token."""

    def __init__(self, env, address, name="New Person"):
        self.env, self.address, self.name = env, address, name
        self.cookies, self.csrf = {}, ""

    def sign_in(self):
        client = self.env.world.client
        self.env.stub.answer = claims(
            email=self.address, uid="uid-" + self.address, subject="sub-" + self.address, name=self.name
        )
        client.cookies.clear()
        answer = client.post("/api/auth/federated", json={"id_token": TOKEN})
        if answer.status_code == 200:
            self.cookies, self.csrf = dict(client.cookies), answer.json()["csrf"]
        return answer

    def request(self, method, url, **kwargs):
        client = self.env.world.client
        client.cookies.clear()
        client.cookies.update(self.cookies)
        headers = dict(kwargs.pop("headers", {}), **{"X-CSRF-Token": self.csrf})
        return client.request(method, url, headers=headers, **kwargs)

    def get(self, url, **kw):
        return self.request("GET", url, **kw)

    def post(self, url, **kw):
        return self.request("POST", url, **kw)

    def put(self, url, **kw):
        return self.request("PUT", url, **kw)

    def me(self):
        return self.get("/api/access/me").json()


class Env:
    def __init__(self, world, stub):
        self.world, self.stub = world, stub

    def visitor(self, address="new.person@example.com", name="New Person"):
        person = Visitor(self, address, name)
        assert person.sign_in().status_code == 200
        return person

    def account(self, address):
        return self.world.find("accounts", {"_id": address})[0]

    def run(self, coroutine_function):
        """Run a coroutine in the application's own event loop with its database."""
        db = self.world.client.app.state.store.db
        return self.world.client.portal.call(lambda: coroutine_function(db))


@contextmanager
def make_env(provider_url, tmp_path, **extra):
    credentials = tmp_path / "service-account.json"
    credentials.write_text("{}", encoding="utf-8")
    cfg = settings(
        provider_url,
        firebase_auth_enabled=True,
        firebase_project_id="qcoe-test-project",
        google_application_credentials=str(credentials),
        auth_google_self_registration_enabled=True,
        **extra,
    )
    # Only people who already hold a role: anyone else would (correctly) count as pending.
    seed_accounts(cfg, (*[k for k in PEOPLE if k not in {"outsider", "newbie", "newbie2"}], "su2"))
    stub = Stub(cfg)
    try:
        with TestClient(make_app(cfg, verifier=stub), base_url="http://localhost") as client:
            world = populate(World(cfg, client))
            world.grant("su2", "organization_super_user", "organization", world.org)
            yield Env(world, stub)
    finally:
        assert cfg.mongodb_database.startswith("requirements_studio_test_")
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo.drop_database(cfg.mongodb_database)


@pytest.fixture
def env(provider_server, tmp_path):
    with make_env(provider_server[0], tmp_path) as made:
        yield made


def assign(admin, person, role, *scopes, **extra):
    return admin.post(
        f"/api/access/accounts/{person.me()['account']['account_id']}/assign-role",
        json={"role_id": role, "scopes": [{"scope_type": t, "scope_id": i} for t, i in scopes], **extra},
    )


def project(env, tag="PA1"):
    return ("project", env.world.ids[tag])


# --- registration ---------------------------------------------------------------------------


def test_a_new_verified_user_gets_one_account_and_no_role(env):
    before = env.world.count("accounts")
    person = env.visitor()
    assert env.world.count("accounts") == before + 1
    me = person.me()
    assert me["access"]["state"] == "pending_role"
    assert me["access"]["message"] == "Please wait for the administrator to assign your role."
    assert me["memberships"] == [] and me["workspaces"] == [] and me["workspace_role"] is None
    assert me["capabilities"] == {"organization": [], "portfolios": [], "projects": []}
    stored = env.account("new.person@example.com")
    assert not stored.get("primary_role") and stored["status"] == "active"
    assert env.world.find("memberships", {"account_id": stored["account_id"]}) == []
    kinds = {row["action"] for row in env.world.find("audit_logs", {"resource_id": stored["account_id"]})}
    assert {"account.register", "account.pending_role"} <= kinds


def test_registering_again_creates_no_second_account_or_notification(env):
    person = env.visitor()
    for _ in range(3):
        assert person.sign_in().status_code == 200
    other_tab = Visitor(env, "new.person@example.com")
    assert other_tab.sign_in().status_code == 200
    assert env.world.count("accounts", {"_id": "new.person@example.com"}) == 1
    target = env.account("new.person@example.com")["account_id"]
    # One per active Super User, however many times the same person signed in.
    assert env.world.count("notifications", {"target_account_id": target}) == 2


def test_an_unverified_identity_creates_nothing(env):
    before = env.world.count("accounts")
    env.stub.answer = claims(email="unverified@example.com", uid="u1", subject="s1", verified=False)
    answer = env.world.client.post("/api/auth/federated", json={"id_token": TOKEN})
    assert answer.status_code == 403
    assert env.world.count("accounts") == before and env.world.count("notifications") == 0


def test_the_registration_allowlist_still_applies(provider_server, tmp_path):
    with make_env(provider_server[0], tmp_path, auth_registration_allowlist="allowed.example") as env:
        refused = Visitor(env, "someone@elsewhere.example")
        assert refused.sign_in().status_code == 403
        assert env.world.count("notifications") == 0
        assert env.visitor("someone@allowed.example").me()["access"]["state"] == "pending_role"


# --- pending accounts hold no authority -----------------------------------------------------


def test_a_pending_user_can_read_only_their_own_status(env):
    person = env.visitor()
    me = person.get("/api/access/me")
    assert me.status_code == 200 and me.json()["account"]["email"] == "new.person@example.com"
    other = env.world.account_id("ba")
    pid = env.world.ids["PA1"]
    refused = [
        ("GET", f"/api/requirements?project_id={pid}", None),
        ("GET", f"/api/analyses?project_id={pid}", None),
        ("GET", f"/api/test-design/scenarios?project_id={pid}", None),
        ("GET", f"/api/test-design/coverage?project_id={pid}", None),
        ("GET", "/api/settings", None),
        ("GET", "/api/settings/providers", None),
        ("GET", "/api/settings/models", None),
        ("GET", "/api/workspace", None),
        ("GET", "/api/access/users?family=organization_users", None),
        ("GET", "/api/access/pending", None),
        ("GET", "/api/access/audit", None),
        ("GET", "/api/notifications", None),
        ("POST", "/api/notifications/read-all", {}),
        ("POST", f"/api/access/accounts/{other}/assign-role", {"role_id": "reviewer", "scopes": []}),
        ("POST", f"/api/access/accounts/{other}/deactivate", {}),
        ("POST", "/api/access/users", {"name": "x", "email": "new.person@example.com", "role_id": "business_analyst",
                                        "scope_type": "project", "scope_id": pid}),
    ]
    for method, url, body in refused:
        answer = person.request(method, url, **({"json": body} if body is not None else {}))
        assert answer.status_code in {401, 403, 404}, (method, url, answer.status_code, answer.text[:120])
    # Listings that are filtered rather than refused contain nothing.
    assert person.get("/api/catalog/projects").json() == []
    generate = person.post("/api/analyses", data={"project_id": pid, "context": "Members renew books online."})
    assert generate.status_code in {403, 404}
    assert env.world.count("analysis_sessions") == 0


def test_a_pending_user_cannot_give_themselves_a_role(env):
    person = env.visitor()
    me = person.me()
    own = me["account"]["account_id"]
    pid = env.world.ids["PA1"]
    attempts = [
        ("POST", f"/api/access/accounts/{own}/assign-role",
         {"role_id": "business_analyst", "scopes": [{"scope_type": "project", "scope_id": pid}]}),
        ("POST", "/api/access/users", {"name": "n", "email": "new.person@example.com", "role_id": "organization_super_user",
                                        "scope_type": "organization", "scope_id": env.world.org}),
        ("PUT", "/api/access/workspace", {"role_id": "organization_super_user"}),
        ("PUT", "/api/access/memberships/MEM-none", {"role_id": "organization_super_user"}),
    ]
    for method, url, body in attempts:
        assert person.request(method, url, json=body).status_code in {401, 403, 404, 405}, url
    env.world.run_preference("ba", "last_workspace_role", "organization_super_user")
    assert person.me()["access"]["state"] == "pending_role"
    assert env.world.find("memberships", {"account_id": own}) == []


def test_a_pending_user_never_sees_another_account(env):
    person = env.visitor()
    me = person.me()
    assert set(me) >= {"account", "access"}
    text = str(me)
    for key in ("su", "ba", "ou", "po"):
        assert email(key) not in text


# --- administrator notification -------------------------------------------------------------


def test_registration_notifies_each_super_user_once_and_only_them(env):
    person = env.visitor("Taylor@Example.com".lower(), "Taylor Example")
    target = person.me()["account"]["account_id"]
    rows = env.world.find("notifications", {"target_account_id": target})
    assert len(rows) == 2
    one = rows[0]
    assert one["notification_type"] == "new_user_pending_role" and one["status"] == "unread"
    assert one["action_required"] is True and one["target_email"] == "taylor@example.com"
    assert "awaiting role assignment" in one["message"] and one["organization_id"] == env.world.org
    su = env.world.user("su").get("/api/notifications").json()
    assert su["unread"] == 1 and su["unresolved"] == 1 and su["items"][0]["target_email"] == "taylor@example.com"
    assert {i["recipient_account_id"] for i in su["items"]} == {env.world.account_id("su")}
    # Nobody without the authority to assign roles can read them, whatever they hold.
    for key in ("ba", "ou", "po", "qcoe", "qe", "rev", "mem"):
        assert env.world.user(key).get("/api/notifications").status_code == 403, key
    assert person.get("/api/notifications").status_code == 403


def test_reading_a_notification_does_not_activate_anyone(env):
    person = env.visitor()
    su = env.world.user("su")
    note = su.get("/api/notifications").json()["items"][0]
    assert su.post(f"/api/notifications/{note['notification_id']}/read").status_code == 200
    after = su.get("/api/notifications").json()
    assert after["unread"] == 0 and after["unresolved"] == 1
    assert person.me()["access"]["state"] == "pending_role"
    assert su.post(f"/api/notifications/{note['notification_id']}/read").status_code == 404
    # Another Super User cannot mark this one's notification.
    other = env.world.user("su2")
    assert other.post(f"/api/notifications/{note['notification_id']}/read").status_code == 404


def test_a_missing_notification_never_hides_a_pending_account(env):
    person = env.visitor()
    with MongoClient(env.world.cfg.mongodb_uri.get_secret_value()) as mongo:
        mongo[env.world.cfg.mongodb_database].notifications.delete_many({})
    assert env.world.user("su").get("/api/notifications").json()["items"] == []
    listed = env.world.user("su").get("/api/access/pending").json()
    assert [r["email"] for r in listed["items"]] == ["new.person@example.com"] and listed["pending"] == 1
    # Listing reconciled the missing notifications.
    assert env.world.user("su").get("/api/notifications").json()["unresolved"] == 1
    assert person.me()["access"]["state"] == "pending_role"


# --- assignment -----------------------------------------------------------------------------


def test_a_super_user_assigns_a_role_and_the_user_becomes_active(env):
    person = env.visitor()
    su = env.world.user("su")
    assert su.get("/api/access/pending").json()["pending"] == 1
    done = assign(su, person, "business_analyst", project(env))
    assert done.status_code == 200, done.text
    assert done.json()["state"] == "active" and done.json()["already_assigned"] is False
    me = person.me()
    assert me["access"]["state"] == "active"
    assert [w["role_id"] for w in me["workspaces"]] == ["business_analyst"] and me["workspace_role"] == "business_analyst"
    assert [m["scope_id"] for m in me["memberships"]] == [env.world.ids["PA1"]]
    assert [r["project_id"] for r in person.get("/api/catalog/projects").json()] == [env.world.ids["PA1"]]
    assert person.get(f"/api/requirements?project_id={env.world.ids['PB1']}").status_code == 404
    assert person.get("/api/access/pending").status_code == 403
    # The pending count, the notification and the audit trail all moved.
    assert su.get("/api/access/pending").json()["pending"] == 0
    summary = su.get("/api/notifications").json()
    assert summary["unresolved"] == 0 and summary["items"][0]["action_completed_at"] is not None
    account_id = me["account"]["account_id"]
    actions = {r["action"] for r in env.world.find("audit_logs", {"resource_id": {"$in": [account_id]}})}
    assert {"account.register", "access.assign_role", "account.activated"} <= actions
    scoped = env.world.find("audit_logs", {"action": "access.scope_assigned"})
    assert scoped and scoped[0]["project_id"] == env.world.ids["PA1"]
    assigned = su.get("/api/access/pending", params={"view": "assigned"}).json()["items"]
    assert [r["email"] for r in assigned] == ["new.person@example.com"] and assigned[0]["role_label"] == "Business Analyst"
    # No credential or token reaches the audit trail.
    assert "id_token" not in str(env.world.find("audit_logs", {}))


def test_the_role_must_be_valid_and_never_the_super_user(env):
    person = env.visitor()
    su = env.world.user("su")
    assert assign(su, person, "organization_super_user", ("organization", env.world.org)).status_code == 403
    assert assign(su, person, "janitor", project(env)).status_code == 422
    assert env.world.find("memberships", {"account_id": person.me()["account"]["account_id"]}) == []
    assert person.me()["access"]["state"] == "pending_role"
    assert any(r["outcome"] == "denied" and r["action"] == "access.assign_role" for r in env.world.find("audit_logs", {}))


def test_scopes_are_validated_against_the_role(env):
    person = env.visitor()
    su = env.world.user("su")
    assert assign(su, person, "business_analyst", ("project", "PROJECT-missing")).status_code == 404
    assert assign(su, person, "business_analyst", ("portfolio", env.world.ids["A"])).status_code == 422
    assert assign(su, person, "portfolio_owner", project(env)).status_code == 422
    assert assign(su, person, "business_analyst", ("organization", env.world.org)).status_code == 422
    assert person.me()["access"]["state"] == "pending_role"
    owner = assign(su, person, "portfolio_owner", ("portfolio", env.world.ids["A"]))
    assert owner.status_code == 200, owner.text
    assert env.world.find("portfolios", {"portfolio_id": env.world.ids["A"]})[0]["owner_account_id"] == person.me()["account"]["account_id"]


def test_a_role_without_a_workspace_waits_for_one(env):
    person = env.visitor()
    su = env.world.user("su")
    waiting = assign(su, person, "reviewer")
    assert waiting.status_code == 200 and waiting.json()["state"] == "awaiting_assignment"
    me = person.me()
    assert me["access"]["state"] == "awaiting_assignment" and "workspace" in me["access"]["message"]
    assert me["workspaces"] == [] and person.get("/api/catalog/projects").json() == []
    assert su.get("/api/notifications").json()["unresolved"] == 0
    assert su.get("/api/access/pending").json()["awaiting_workspace"] == 1
    finished = assign(su, person, "reviewer", project(env))
    assert finished.status_code == 200 and person.me()["access"]["state"] == "active"
    # Only the same role may complete it.
    other = env.visitor("second.person@example.com", "Second Person")
    assert assign(su, other, "reviewer").status_code == 200
    assert assign(su, other, "quality_engineer", project(env)).status_code == 409


def test_assigning_twice_is_idempotent_and_conflicts_are_refused(env):
    person = env.visitor()
    su = env.world.user("su")
    first = assign(su, person, "business_analyst", project(env))
    again = assign(su, person, "business_analyst", project(env))
    assert first.status_code == 200 and again.status_code == 200 and again.json()["already_assigned"] is True
    assert env.world.count("memberships", {"account_id": person.me()["account"]["account_id"]}) == 1
    assert assign(su, person, "reviewer", project(env)).status_code == 409
    assert assign(su, person, "business_analyst", project(env, "PA2")).status_code == 409  # use Users & Roles
    assert env.world.count("audit_logs", {"action": "account.activated"}) == 1


def test_only_authorized_administrators_assign_and_never_beyond_their_scope(env):
    person = env.visitor()
    for key in ("ba", "qe", "rev", "mem", "qcoe", "po", "ou"):
        denied = assign(env.world.user(key), person, "reviewer", project(env))
        assert denied.status_code == 403, (key, denied.status_code)
    assert person.me()["access"]["state"] == "pending_role"
    # Nobody assigns themselves a role, the Super User included.
    su = env.world.user("su")
    mine = env.world.account_id("su")
    assert su.post(f"/api/access/accounts/{mine}/assign-role",
                   json={"role_id": "reviewer", "scopes": []}).status_code == 403


def test_one_role_per_account_across_every_path(env):
    person = env.visitor()
    su = env.world.user("su")
    assert assign(su, person, "business_analyst", project(env), project(env, "PA2")).status_code == 200
    me = person.me()
    assert len(me["memberships"]) == 2 and {m["role_id"] for m in me["memberships"]} == {"business_analyst"}
    # More scopes under the same role are fine; a second role is not, by any route.
    more = su.post("/api/access/users", json={"name": "n", "email": "new.person@example.com", "role_id": "business_analyst",
                                              "scope_type": "project", "scope_id": env.world.ids["PB1"]})
    assert more.status_code == 201
    other_role = su.post("/api/access/users", json={"name": "n", "email": "new.person@example.com", "role_id": "reviewer",
                                                    "scope_type": "project", "scope_id": env.world.ids["PA1"]})
    assert other_role.status_code == 409
    assert su.post("/api/access/users", json={"name": "n", "email": email("su"), "role_id": "business_analyst",
                                              "scope_type": "project", "scope_id": env.world.ids["PA1"]}).status_code in {403, 409}
    assert env.world.find("accounts", {"_id": "new.person@example.com"})[0]["primary_role"] == "business_analyst"


def test_revoking_access_ends_it_and_keeps_history(env):
    person = env.visitor()
    su = env.world.user("su")
    assert assign(su, person, "business_analyst", project(env)).status_code == 200
    mid = env.world.membership_id_for(person.me()["account"]["account_id"], env.world.ids["PA1"])
    assert su.post(f"/api/access/memberships/{mid}/revoke").status_code == 200
    me = person.me()
    assert me["access"]["state"] == "revoked" and me["workspaces"] == []
    assert person.get(f"/api/requirements?project_id={env.world.ids['PA1']}").status_code == 404
    assert env.world.find("memberships", {"membership_id": mid})[0]["status"] == "revoked"
    assert su.get("/api/access/pending").json()["pending"] == 0


# --- state machine, concurrency and recovery -----------------------------------------------


def test_two_administrators_cannot_assign_conflicting_roles(env):
    person = env.visitor()
    account_id = person.me()["account"]["account_id"]
    org = env.world.client.app.state.store.organization
    pid = env.world.ids["PA1"]

    async def race(db):
        from backend.app.rbac import resolve as resolve_principal

        actors = []
        for key in ("su", "su2"):
            account = await db.accounts.find_one({"_id": email(key)})
            actors.append(await resolve_principal(db, account, org["organization_id"]))
        scope = [{"scope_type": "project", "scope_id": pid}]

        async def attempt(actor, role):
            try:
                return await onboarding.assign_role(db, actor, org, account_id, role_id=role, scopes=scope)
            except Exception as exc:  # noqa: BLE001
                return exc

        return await asyncio.gather(attempt(actors[0], "business_analyst"), attempt(actors[1], "reviewer"))

    results = env.run(lambda db: race(db))
    won = [r for r in results if isinstance(r, dict)]
    lost = [r for r in results if not isinstance(r, dict)]
    assert len(won) == 1 and len(lost) == 1 and getattr(lost[0], "code", None) == 409
    rows = env.world.find("memberships", {"account_id": account_id})
    assert len(rows) == 1 and rows[0]["role_id"] == won[0]["role_id"]
    assert env.world.find("accounts", {"account_id": account_id})[0]["primary_role"] == won[0]["role_id"]


def test_an_interrupted_assignment_grants_nothing_and_is_completed_later(env):
    person = env.visitor()
    account_id = person.me()["account"]["account_id"]
    pid = env.world.ids["PA1"]
    # The claim was recorded but the process stopped before any membership existed.
    with MongoClient(env.world.cfg.mongodb_uri.get_secret_value()) as mongo:
        mongo[env.world.cfg.mongodb_database].accounts.update_one(
            {"account_id": account_id},
            {"$set": {"primary_role": "business_analyst", "activation": {
                "id": "ACT-1", "role_id": "business_analyst", "scopes": [{"scope_type": "project", "scope_id": pid}],
                "permissions": [], "restricted_permissions": [], "by": env.world.account_id("su"),
                "at": __import__("datetime").datetime.now(__import__("datetime").UTC)}}},
        )
    me = person.me()
    assert me["access"]["state"] == "pending_role" and me["workspaces"] == [] and me["memberships"] == []
    assert person.get("/api/catalog/projects").json() == []
    # Recovery finishes it from the stored intent, exactly once, even if run repeatedly.
    assert env.run(lambda db: onboarding.recover_activations(db, env.world.org, everything=True)) == 1
    assert env.run(lambda db: onboarding.recover_activations(db, env.world.org, everything=True)) == 0
    assert person.me()["access"]["state"] == "active"
    assert env.world.count("memberships", {"account_id": account_id}) == 1
    assert env.world.find("accounts", {"account_id": account_id})[0].get("activation") is None


def test_a_half_finished_assignment_is_recovered_when_pending_accounts_are_listed(env):
    person = env.visitor()
    account_id = person.me()["account"]["account_id"]
    pid = env.world.ids["PA1"]
    stale = __import__("datetime").datetime.now(__import__("datetime").UTC) - __import__("datetime").timedelta(minutes=5)
    with MongoClient(env.world.cfg.mongodb_uri.get_secret_value()) as mongo:
        mongo[env.world.cfg.mongodb_database].accounts.update_one(
            {"account_id": account_id},
            {"$set": {"primary_role": "reviewer", "activation": {
                "id": "ACT-2", "role_id": "reviewer", "scopes": [{"scope_type": "project", "scope_id": pid}],
                "permissions": [], "restricted_permissions": [], "by": env.world.account_id("su"), "at": stale}}},
        )
    assert env.world.user("su").get("/api/access/pending").status_code == 200
    assert person.me()["access"]["state"] == "active"


def test_activation_is_stored_not_held_in_memory(env):
    """Access is resolved from stored records on every request, so it survives a restart."""
    person = env.visitor()
    assert assign(env.world.user("su"), person, "quality_engineer", project(env)).status_code == 200
    account = env.account("new.person@example.com")
    principal = env.run(lambda db: resolve(db, account, env.world.org))
    assert [g.role_id for g in principal.grants] == ["quality_engineer"] and not account.get("activation")
    assert account["primary_role"] == "quality_engineer" and account["onboarded_at"]
    # A new sign-in (a new session) lands in the same workspace without any further action.
    again = Visitor(env, "new.person@example.com")
    assert again.sign_in().status_code == 200
    assert again.me()["workspace_role"] == "quality_engineer"


def test_the_pending_list_supports_search_and_filters(env):
    first = env.visitor("alpha.person@example.com", "Alpha Person")
    env.visitor("beta.person@example.com", "Beta Person")
    su = env.world.user("su")
    assert su.get("/api/access/pending", params={"q": "alpha"}).json()["total"] == 1
    assert su.get("/api/access/pending", params={"q": "BETA PERSON"}).json()["items"][0]["email"] == "beta.person@example.com"
    assert su.get("/api/access/pending").json()["total"] == 2
    assert assign(su, first, "project_member", project(env)).status_code == 200
    assert su.get("/api/access/pending").json()["total"] == 1
    assert su.get("/api/access/pending", params={"view": "assigned"}).json()["total"] == 1
    assert su.get("/api/access/pending", params={"view": "all"}).json()["total"] == 2
    row = su.get("/api/access/pending", params={"view": "all", "q": "alpha"}).json()["items"][0]
    assert row["provider"] == "Google" and row["registered_at"] and row["state"] == "active"
