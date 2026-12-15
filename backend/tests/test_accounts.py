"""Google self-registration, Google-only accounts and user-level project authorization.

Three synthetic accounts: a password administrator, Google user A and Google user B. Firebase
verification is mocked throughout; no project is contacted and no real key is used.
"""

import time
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from pymongo import MongoClient

from backend.app.auth import COOKIE, hash_password
from backend.app.config import Settings
from backend.app.federated import GOOGLE
from backend.app.main import make_app
from backend.tests.support import map_legacy_access
from backend.tests.test_federated import Stub, claims

ADMIN = "administrator@example.com"
ADMIN_PASSWORD = "an administrator pass phrase"
A = "user.a@gmail.com"
B = "user.b@workspace.example"
TOKEN = "x" * 40


def settings(name, provider_url, credentials, **extra):
    return Settings(
        _env_file=None,
        mongodb_database=name,
        llm_provider="lmstudio",
        llm_model="test-model",
        llm_api_key=SecretStr(""),
        llm_base_url=provider_url,
        auth_required=True,
        auth_max_attempts=20,
        firebase_auth_enabled=True,
        firebase_project_id="qcoe-test-project",
        google_application_credentials=str(credentials),
        **extra,
    )


@pytest.fixture
def workspace(provider_server, tmp_path):
    """A workspace with one password administrator and self-registration switched on."""
    name = "requirements_studio_test_" + uuid4().hex
    credentials = tmp_path / "service-account.json"
    credentials.write_text("{}", encoding="utf-8")
    cfg = settings(
        name, provider_server[0], credentials, auth_google_self_registration_enabled=True
    )
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
        mongo[name].accounts.insert_one(
            {"_id": ADMIN, "password_hash": hash_password(ADMIN_PASSWORD), "name": "Administrator"}
        )
    try:
        yield cfg, Stub(cfg)
    finally:
        assert name.startswith("requirements_studio_test_")
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo.drop_database(name)


def client(cfg, verifier):
    return TestClient(make_app(cfg, verifier=verifier), base_url="http://localhost")


def documents(cfg, collection, query=None):
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
        return list(mongo[cfg.mongodb_database][collection].find(query or {}))


def google(c, verifier, email, uid=None, subject=None):
    """Sign in (or register) with a Google identity, returning the response."""
    verifier.answer = claims(
        email=email, uid=uid or ("uid-" + email), subject=subject or ("sub-" + email)
    )
    return c.post("/api/auth/federated", json={"id_token": TOKEN})


def sign_in_admin(c, cfg):
    """Sign in the legacy administrator after the explicit data mapping makes it the Super User."""
    map_legacy_access(cfg, ADMIN)
    answer = c.post("/api/auth/login", json={"email": ADMIN, "password": ADMIN_PASSWORD})
    assert answer.status_code == 200, answer.text
    return answer.json()["csrf"]


def make_project(c, csrf, name):
    answer = c.post("/api/catalog/projects", json={"name": name}, headers={"X-CSRF-Token": csrf})
    assert answer.status_code in {200, 201}, answer.text
    return answer.json()["project_id"]


def logout(c, csrf):
    assert c.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200


# --- Registration ---------------------------------------------------------------------------


def test_first_registration_then_direct_sign_in_creates_exactly_one_account(workspace):
    cfg, verifier = workspace
    with client(cfg, verifier) as c:
        first = google(c, verifier, A)
        assert first.status_code == 200, first.text
        body = first.json()
        assert body["account"]["email"] == A
        assert "role" not in body["account"]
        assert body["account"]["has_password"] is False
        assert body["account"]["providers"] == [GOOGLE]
        assert c.get("/api/access/me").status_code == 200
        logout(c, body["csrf"])
        # The same identity again authenticates the account that already exists.
        again = google(c, verifier, A)
        assert again.status_code == 200
        assert again.json()["account"]["email"] == A
    accounts = documents(cfg, "accounts")
    assert sorted(row["_id"] for row in accounts) == sorted([ADMIN, A])
    created = next(row for row in accounts if row["_id"] == A)
    # A Google-only account carries no password hash, fabricated or otherwise.
    assert "password_hash" not in created or created["password_hash"] is None
    assert created["registration_method"] == GOOGLE and "role" not in created
    assert created["status"] == "active" and created["email_verified"] is True
    assert created["account_id"].startswith("ACC-")


def test_registration_disabled_still_refuses_unknown_identities(provider_server, tmp_path):
    name = "requirements_studio_test_" + uuid4().hex
    credentials = tmp_path / "service-account.json"
    credentials.write_text("{}", encoding="utf-8")
    cfg = settings(name, provider_server[0], credentials)
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
        mongo[name].accounts.insert_one(
            {"_id": ADMIN, "password_hash": hash_password(ADMIN_PASSWORD), "name": "Administrator"}
        )
    try:
        verifier = Stub(cfg)
        with client(cfg, verifier) as c:
            assert c.get("/api/auth/session").json()["federated"]["registration"] is False
            refused = google(c, verifier, A)
            assert refused.status_code == 403
            assert "has linked" in refused.json()["detail"]
            assert COOKIE not in refused.cookies
        assert [row["_id"] for row in documents(cfg, "accounts")] == [ADMIN]
    finally:
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo.drop_database(name)


def test_an_allowlist_limits_who_may_register(workspace):
    cfg, _ = workspace
    limited = cfg.model_copy(update={"auth_registration_allowlist": "workspace.example"})
    verifier = Stub(limited)
    with client(limited, verifier) as c:
        refused = google(c, verifier, A)
        assert refused.status_code == 403 and "not open for registration" in refused.json()["detail"]
        assert google(c, verifier, B).status_code == 200
    assert sorted(row["_id"] for row in documents(cfg, "accounts")) == sorted([ADMIN, B])


def test_registration_never_takes_over_an_existing_password_account(workspace):
    cfg, verifier = workspace
    with client(cfg, verifier) as c:
        collision = google(c, verifier, ADMIN)
        assert collision.status_code == 409
        assert "link" in collision.json()["detail"].lower()
        assert COOKIE not in collision.cookies
        # The administrator's password still works and nothing was linked to the account.
        sign_in_admin(c, cfg)
        assert c.get("/api/auth/identities").json()["providers"][0]["linked"] is False
    assert len(documents(cfg, "accounts")) == 2 or len(documents(cfg, "accounts")) == 1
    assert documents(cfg, "accounts", {"_id": ADMIN})[0]["password_hash"].startswith("scrypt$")


def test_simultaneous_registration_of_one_identity_makes_one_account(workspace):
    """The loser of the race uses the account the winner created."""
    cfg, verifier = workspace
    with client(cfg, verifier) as c:
        store = c.app.state.store
        collection = type(store.db.accounts)
        original = collection.insert_one
        twin = {"done": False}

        async def insert_twice(self, document, *args, **kwargs):
            if self.name == "accounts" and not twin["done"]:
                twin["done"] = True
                await original(self, dict(document), *args, **kwargs)
            return await original(self, document, *args, **kwargs)

        collection.insert_one = insert_twice
        try:
            raced = google(c, verifier, A)
        finally:
            collection.insert_one = original
        assert raced.status_code == 200, raced.text
        assert raced.json()["account"]["email"] == A
    assert len(documents(cfg, "accounts", {"_id": A})) == 1


def test_a_google_only_account_cannot_sign_in_with_a_password(workspace):
    cfg, verifier = workspace
    with client(cfg, verifier) as c:
        assert google(c, verifier, A).status_code == 200
        refused = c.post("/api/auth/login", json={"email": A, "password": "anything at all"})
        assert refused.status_code == 401
        # Exactly the answer an unknown address gets: nothing is revealed about the account.
        unknown = c.post("/api/auth/login", json={"email": "nobody@example.com", "password": "x"})
        assert refused.json()["detail"] == unknown.json()["detail"]


def test_a_google_only_account_keeps_its_only_sign_in_method(workspace):
    cfg, verifier = workspace
    with client(cfg, verifier) as c:
        csrf = google(c, verifier, A).json()["csrf"]
        view = c.get("/api/auth/identities").json()
        # The screen reports the real method and never claims a password exists.
        assert view["password"]["linked"] is False
        assert view["providers"][0]["linked"] is True
        refused = c.post(
            f"/api/auth/identities/{GOOGLE}/unlink",
            json={"password": ""},
            headers={"X-CSRF-Token": csrf},
        )
        assert refused.status_code == 409 and "only way to sign in" in refused.json()["detail"]
        assert c.get("/api/access/me").status_code == 200
    assert documents(cfg, "accounts", {"_id": A})[0]["identities"] != []


def test_revoked_and_invalid_tokens_never_register_anything(workspace):
    cfg, verifier = workspace
    from backend.app.models import Problem

    with client(cfg, verifier) as c:
        verifier.raises = Problem("That sign-in was revoked. Sign in again.", 401)
        assert c.post("/api/auth/federated", json={"id_token": TOKEN}).status_code == 401
        verifier.raises = None
        verifier.answer = claims(email=A, verified=False)
        assert c.post("/api/auth/federated", json={"id_token": TOKEN}).status_code == 403
    assert [row["_id"] for row in documents(cfg, "accounts")] == [ADMIN]


def test_a_suspended_account_cannot_keep_using_its_session(workspace):
    cfg, verifier = workspace
    with client(cfg, verifier) as c:
        assert google(c, verifier, A).status_code == 200
        assert c.get("/api/access/me").status_code == 200
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo[cfg.mongodb_database].accounts.update_one(
                {"_id": A}, {"$set": {"status": "suspended"}}
            )
        assert c.get("/api/settings").status_code == 401
        # A suspended account is told so at sign-in and gets no session.
        refused = google(c, verifier, A)
        assert refused.status_code == 403 and "suspended" in refused.json()["detail"]
    assert documents(cfg, "accounts", {"_id": A})[0]["status"] == "suspended"


# --- User-level authorization ---------------------------------------------------------------


def grant(c, csrf, project, email, role="business_analyst"):
    """The administrator gives an existing account a project role through the real API."""
    answer = c.post(
        "/api/access/users",
        json={"name": email, "email": email, "role_id": role, "scope_type": "project", "scope_id": project},
        headers={"X-CSRF-Token": csrf},
    )
    assert answer.status_code == 201, answer.text
    return answer.json()


def test_a_new_user_has_no_access_until_one_is_assigned(workspace):
    cfg, verifier = workspace
    with client(cfg, verifier) as c:
        csrf = sign_in_admin(c, cfg)
        make_project(c, csrf, "Administrator project")
        logout(c, csrf)
        assert google(c, verifier, A).status_code == 200
        me = c.get("/api/access/me").json()
        assert me["pending_access"] is True and me["memberships"] == []
        assert c.get("/api/catalog/projects").json() == []
        assert c.get("/api/settings").status_code == 403


def test_members_cannot_reach_each_other_s_projects_by_identifier(workspace):
    cfg, verifier = workspace
    with client(cfg, verifier) as c:
        google(c, verifier, A)
        logout(c, c.get("/api/auth/session").json()["csrf"])
        google(c, verifier, B)
        logout(c, c.get("/api/auth/session").json()["csrf"])
        admin = sign_in_admin(c, cfg)
        a_project = make_project(c, admin, "Project A")
        b_project = make_project(c, admin, "Project B")
        for project in (a_project, b_project):
            assert c.post(
                f"/api/catalog/projects/{project}/lifecycle", json={"status": "active"}, headers={"X-CSRF-Token": admin}
            ).status_code == 200
        grant(c, admin, a_project, A)
        grant(c, admin, b_project, B)
        logout(c, admin)
        b_csrf = google(c, verifier, B).json()["csrf"]
        # B sees only its own project, whatever identifier it sends.
        assert [row["project_id"] for row in c.get("/api/catalog/projects").json()] == [b_project]
        assert c.get(f"/api/catalog/projects/{a_project}").status_code == 404
        for path in (
            f"/api/requirements?project_id={a_project}",
            f"/api/analyses?project_id={a_project}",
            f"/api/requirements?project_id={a_project}&approved=true",
        ):
            assert c.get(path).status_code == 404, path
        assert c.get(f"/api/requirements/REQ-1?project_id={a_project}").status_code == 404
        assert c.get(f"/api/analyses/SES-1?project_id={a_project}").status_code == 404
        assert c.post(
            "/api/catalog/features",
            json={"name": "Stolen feature", "project_id": a_project},
            headers={"X-CSRF-Token": b_csrf},
        ).status_code == 422
        assert c.put(
            f"/api/catalog/projects/{a_project}",
            json={"name": "Renamed", "description": ""},
            headers={"X-CSRF-Token": b_csrf},
        ).status_code == 404
        assert c.delete(
            f"/api/analyses/SES-1?project_id={a_project}", headers={"X-CSRF-Token": b_csrf}
        ).status_code == 404
        logout(c, b_csrf)
        a_csrf = google(c, verifier, A).json()["csrf"]
        assert [row["project_id"] for row in c.get("/api/catalog/projects").json()] == [a_project]
        logout(c, a_csrf)


def test_members_cannot_read_or_reassess_each_other_s_requirements(workspace):
    cfg, verifier = workspace
    with client(cfg, verifier) as c:
        google(c, verifier, A)
        logout(c, c.get("/api/auth/session").json()["csrf"])
        google(c, verifier, B)
        logout(c, c.get("/api/auth/session").json()["csrf"])
        admin = sign_in_admin(c, cfg)
        project = make_project(c, admin, "Project A")
        own = make_project(c, admin, "Project B")
        for pid in (project, own):
            c.post(
                f"/api/catalog/projects/{pid}/lifecycle", json={"status": "active"}, headers={"X-CSRF-Token": admin}
            ).raise_for_status()
        grant(c, admin, project, A)
        grant(c, admin, own, B)
        context = {"project_id": project}
        for kind, key in (("features", "feature_id"), ("releases", "release_id")):
            made = c.post(
                "/api/catalog/" + kind, json={"name": kind, "project_id": project}, headers={"X-CSRF-Token": admin}
            )
            assert made.status_code == 201, made.text
            context[key] = made.json()[key]
        logout(c, admin)
        csrf = google(c, verifier, A).json()["csrf"]
        sid = c.post(
            "/api/analyses",
            data={**context, "context": "Members must renew library books."},
            headers={"X-CSRF-Token": csrf},
        ).json()["session_id"]
        scope = f"?project_id={project}"
        deadline = time.monotonic() + 60
        while c.get(f"/api/analyses/{sid}{scope}").json()["status"] not in {"completed", "failed"}:
            assert time.monotonic() < deadline
            time.sleep(0.1)
        row = c.get(f"/api/requirements{scope}&session_id={sid}").json()[0]
        assert row["quality_evaluation"]["quality_score"] is not None
        base = f"/api/requirements/{row['requirement_id']}"
        logout(c, csrf)

        other = google(c, verifier, B).json()["csrf"]
        guard = {"expected_status": "pending", "version": 1, "sequence": 1}
        keys = ("title", "description", "acceptance_criteria", "clarification_notes", "template")
        content = {k: row[k] for k in keys}
        calls = len(documents(cfg, "llm_requests"))
        for project_id in (project, own):
            query = f"?project_id={project_id}"
            assert c.get(base + query).status_code == 404
            assert c.get(base + "/history" + query).status_code == 404
            for suffix, body in (
                ("/reevaluation", guard),
                ("/proposal", dict(guard, instructions="Rewrite")),
                ("/revision", dict(guard, content=content)),
                ("/decision", dict(guard, status="approved")),
            ):
                answer = c.post(base + suffix + query, json=body, headers={"X-CSRF-Token": other})
                assert answer.status_code == 404, (suffix, answer.text)
            removed = c.delete(base + query, headers={"X-CSRF-Token": other}).status_code
            # A project the caller cannot see is not found; their own project refuses a delete they lack.
            assert removed == (404 if project_id == project else 403)
        # No inference was spent, and nothing about the record changed.
        assert len(documents(cfg, "llm_requests")) == calls
        logout(c, other)
        google(c, verifier, A)
        assert c.get(base + scope).json() == row


def test_members_cannot_reach_administrator_settings(workspace):
    cfg, verifier = workspace
    with client(cfg, verifier) as c:
        csrf = google(c, verifier, A).json()["csrf"]
        assert c.put("/api/settings", json={}, headers={"X-CSRF-Token": csrf}).status_code == 403
        assert (
            c.post("/api/settings/test", json={}, headers={"X-CSRF-Token": csrf}).status_code == 403
        )


def test_the_designated_super_user_keeps_the_whole_workspace(workspace):
    cfg, verifier = workspace
    with client(cfg, verifier) as c:
        google(c, verifier, A)
        logout(c, c.get("/api/auth/session").json()["csrf"])
        csrf = sign_in_admin(c, cfg)
        own = make_project(c, csrf, "Administrator project")
        assert {row["name"] for row in c.get("/api/catalog/projects").json()} == {"Administrator project"}
        assert c.get(f"/api/catalog/projects/{own}").status_code == 200
        assert c.put("/api/settings", json={}, headers={"X-CSRF-Token": csrf}).status_code != 403


def test_existing_projects_are_not_assigned_without_the_explicit_mapping(workspace):
    """Startup alone never grants anyone access to legacy data. The mapping is a deliberate step."""
    cfg, verifier = workspace
    import datetime

    now = datetime.datetime.now(datetime.UTC)
    with client(cfg, verifier) as c:
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo[cfg.mongodb_database].projects.insert_one(
                {
                    "project_id": "PROJECT-legacy",
                    "organization_id": c.app.state.store.org_id,
                    "name": "Legacy project",
                    "normalized_name": "legacy project",
                    "description": "",
                    "created_at": now,
                    "updated_at": now,
                }
            )
        csrf = c.post("/api/auth/login", json={"email": ADMIN, "password": ADMIN_PASSWORD}).json()["csrf"]
        me = c.get("/api/access/me").json()
        assert me["pending_access"] is True and me["migration_required"] is True
        assert c.get("/api/catalog/projects").json() == []
        logout(c, csrf)
        report = map_legacy_access(cfg, ADMIN)
        assert report["super_users"] == [ADMIN]
        csrf = sign_in_admin(c, cfg)
        names = [row["name"] for row in c.get("/api/catalog/projects").json()]
        assert names == ["Legacy project"]
    legacy = documents(cfg, "projects", {"project_id": "PROJECT-legacy"})[0]
    # Kept in an identifiable, unassigned legacy scope rather than silently attached to a portfolio.
    assert legacy["portfolio_id"] is None and legacy["legacy_unassigned"] is True


def test_logout_ends_a_google_session(workspace):
    cfg, verifier = workspace
    with client(cfg, verifier) as c:
        csrf = google(c, verifier, A).json()["csrf"]
        logout(c, csrf)
        assert c.get("/api/settings").status_code == 401
    assert documents(cfg, "auth_sessions") == []
