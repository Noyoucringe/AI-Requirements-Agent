"""Local single-account authentication: hashing, sessions, CSRF, throttling, authorization."""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from pymongo import MongoClient

from backend.app.auth import COOKIE, Throttle, digest, hash_password, verify_password
from backend.app.config import Settings
from backend.app.main import make_app
from backend.tests.support import map_legacy_access

PASSWORD = "correct horse battery"
EMAIL = "reviewer@example.com"


@pytest.fixture
def secured(provider_server):
    name = "requirements_studio_test_" + uuid4().hex
    cfg = Settings(
        _env_file=None,
        mongodb_database=name,
        llm_provider="lmstudio",
        llm_model="test-model",
        llm_api_key=SecretStr(""),
        llm_base_url=provider_server[0],
        auth_required=True,
        auth_max_attempts=3,
    )
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
        mongo[name].accounts.insert_one(
            {"_id": EMAIL, "password_hash": hash_password(PASSWORD), "name": "Reviewer"}
        )
    try:
        yield cfg
    finally:
        assert name.startswith("requirements_studio_test_")
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo.drop_database(name)


def sign_in(c, password=PASSWORD, email=EMAIL):
    return c.post("/api/auth/login", json={"email": email, "password": password})


def test_password_hashing():
    stored = hash_password(PASSWORD)
    assert stored.startswith("scrypt$") and PASSWORD not in stored
    assert verify_password(PASSWORD, stored)
    assert not verify_password("wrong", stored)
    assert not verify_password(PASSWORD, "not-a-hash")
    assert hash_password(PASSWORD) != stored


def test_protected_routes_require_a_session(secured):
    with TestClient(make_app(secured), base_url="http://localhost") as c:
        assert c.get("/api/health").status_code == 200
        for path in (
            "/api/settings",
            "/api/analyses",
            "/api/requirements",
            "/api/catalog/projects",
            "/api/settings/providers",
        ):
            assert c.get(path).status_code == 401, path
        assert c.put("/api/settings", json={}).status_code == 401
        state = c.get("/api/auth/session").json()
        assert {k: state[k] for k in ("authenticated", "enforced", "configured")} == {
            "authenticated": False,
            "enforced": True,
            "configured": True,
        }
        # The sign-in screen learns which federated providers are offered, and nothing else.
        assert state["federated"] == {
            "enabled": False,
            "registration": False,
            "providers": {
                "google": {
                    "available": False,
                    "configured": False,
                    "implemented": True,
                    "label": "Google",
                },
                "microsoft": {
                    "available": False,
                    "configured": False,
                    "implemented": False,
                    "label": "Microsoft",
                },
            },
        }


def test_sign_in_session_csrf_and_logout(secured):
    with TestClient(make_app(secured), base_url="http://localhost") as c:
        map_legacy_access(secured, EMAIL)
        bad = sign_in(c, "wrong password")
        assert bad.status_code == 401 and "Incorrect" in bad.json()["detail"]
        assert COOKIE not in bad.cookies
        ok = sign_in(c)
        assert ok.status_code == 200
        body = ok.json()
        assert body["account"].pop("account_id").startswith("ACC-")
        assert body["account"] == {
            "email": EMAIL,
            "name": "Reviewer",
            "providers": [],
            "last_login_provider": "password",
            "has_password": True,
        }
        assert PASSWORD not in str(body) and "hash" not in str(body) and "scrypt" not in str(body)
        cookie = ok.headers["set-cookie"].lower()
        assert "httponly" in cookie and "samesite=strict" in cookie
        csrf = body["csrf"]
        assert c.get("/api/access/me").status_code == 200
        assert c.get("/api/auth/session").json()["csrf"] == csrf
        # State-changing requests need the session's CSRF token.
        create = {"name": "Secured project"}
        assert c.post("/api/catalog/projects", json=create).status_code == 403
        assert (
            c.post("/api/catalog/projects", json=create, headers={"X-CSRF-Token": "forged"}).status_code
            == 403
        )
        made = c.post("/api/catalog/projects", json=create, headers={"X-CSRF-Token": csrf})
        assert made.status_code in {200, 201}, made.text
        assert c.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
        assert c.get("/api/settings").status_code == 401
    with MongoClient(secured.mongodb_uri.get_secret_value()) as mongo:
        assert mongo[secured.mongodb_database].auth_sessions.count_documents({}) == 0


def test_tokens_are_stored_only_as_digests(secured):
    with TestClient(make_app(secured), base_url="http://localhost") as c:
        token = sign_in(c).cookies[COOKIE]
    with MongoClient(secured.mongodb_uri.get_secret_value()) as mongo:
        row = mongo[secured.mongodb_database].auth_sessions.find_one()
        assert row["_id"] == digest(token) and token not in str(row)


def test_expired_sessions_are_rejected(secured):
    with TestClient(make_app(secured), base_url="http://localhost") as c:
        token = sign_in(c).cookies[COOKIE]
        with MongoClient(secured.mongodb_uri.get_secret_value()) as mongo:
            mongo[secured.mongodb_database].auth_sessions.update_one(
                {"_id": digest(token)},
                {"$set": {"expires_at": datetime.now(UTC) - timedelta(minutes=1)}},
            )
        assert c.get("/api/settings").status_code == 401


def test_login_attempts_are_throttled(secured):
    with TestClient(make_app(secured), base_url="http://localhost") as c:
        for _ in range(3):
            assert sign_in(c, "wrong").status_code == 401
        assert sign_in(c).status_code == 429


def test_unknown_accounts_get_the_same_answer(secured):
    with TestClient(make_app(secured), base_url="http://localhost") as c:
        answer = sign_in(c, email="nobody@example.com")
        assert answer.status_code == 401
        assert answer.json()["detail"] == "Incorrect email or password."


def test_cross_origin_requests_are_refused(secured):
    with TestClient(make_app(secured), base_url="http://localhost") as c:
        answer = c.post(
            "/api/auth/login",
            json={"email": EMAIL, "password": PASSWORD},
            headers={"Origin": "https://attacker.example"},
        )
        assert answer.status_code == 403


def test_throttle_is_bounded():
    throttle = Throttle(attempts=2, window_seconds=60, capacity=3)
    for i in range(10):
        throttle.fail(f"k{i}")
    assert len(throttle.failures) == 3
    throttle.fail("x")
    assert not throttle.blocked("x")
    throttle.fail("x")
    assert throttle.blocked("x")
    throttle.clear("x")
    assert not throttle.blocked("x")


def test_disabled_authentication_reports_itself(cfg, provider_server):
    with TestClient(make_app(cfg), base_url="http://localhost") as c:
        state = c.get("/api/auth/session").json()
        assert state["enforced"] is False and state["authenticated"] is True


def test_malformed_cookie_and_csrf_are_controlled(secured):
    with TestClient(make_app(secured), base_url="http://localhost") as c:
        assert c.get("/api/settings", headers={b"cookie": b"qcoe_session=\xff"}).status_code == 401
        sign_in(c)
        assert c.post("/api/auth/logout", headers={b"x-csrf-token": b"\xff"}).status_code == 403
        assert c.get("/api/access/me").status_code == 200


def test_account_rejects_password_above_login_limit(monkeypatch):
    from backend import account

    monkeypatch.setattr(account.getpass, "getpass", lambda _: "x" * 513)
    assert account.main(["--email", "synthetic@example.test"]) == 2
