"""Federated sign-in: token verification, explicit linking, session issuance, unlinking.

Firebase itself is never contacted. Only the blocking decode step is replaced, so the real
claim checks, provider gating, identity storage, uniqueness and session rules are exercised.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from pymongo import MongoClient

from backend.app.auth import COOKIE, hash_password
from backend.app.config import Settings
from backend.app.federated import GOOGLE, MICROSOFT, Verifier
from backend.app.main import make_app
from backend.app.models import Problem

PASSWORD = "correct horse battery"
OTHER_PASSWORD = "a different pass phrase"
EMAIL = "reviewer@example.com"
OTHER_EMAIL = "second@example.com"
UID = "firebase-uid-google-1"
SUBJECT = "109812341234123412341"


class User:
    """The subset of a Firebase user record the verifier reads."""

    def __init__(self, disabled=False, display_name="Reviewer"):
        self.disabled = disabled
        self.display_name = display_name


def claims(
    provider=GOOGLE,
    uid=UID,
    subject=SUBJECT,
    email=EMAIL,
    verified=True,
    age_seconds=5,
    name="Reviewer",
):
    return {
        "uid": uid,
        "email": email,
        "email_verified": verified,
        "name": name,
        "auth_time": int(datetime.now(UTC).timestamp()) - age_seconds,
        "firebase": {
            "sign_in_provider": provider,
            "identities": {provider: [subject]} if subject else {provider: []},
        },
    }


class Stub(Verifier):
    """The real verifier with Firebase's network decode replaced by a scripted answer."""

    def __init__(self, cfg):
        super().__init__(cfg)
        self.answer = claims()
        self.user = User()
        self.raises = None
        self.tokens = []

    def _decode(self, token):
        self.tokens.append(token)
        if self.raises:
            raise self.raises
        return dict(self.answer), self.user


@pytest.fixture
def federated(provider_server, tmp_path):
    """A configured workspace with one account, Google enabled and a stubbed verifier."""
    name = "requirements_studio_test_" + uuid4().hex
    # The verifier only checks that the credentials path exists; it is never read, because the
    # decode step is stubbed. No real service-account key is involved anywhere in these tests.
    credentials = tmp_path / "service-account.json"
    credentials.write_text("{}", encoding="utf-8")
    cfg = Settings(
        _env_file=None,
        mongodb_database=name,
        llm_provider="lmstudio",
        llm_model="test-model",
        llm_api_key=SecretStr(""),
        llm_base_url=provider_server[0],
        auth_required=True,
        auth_max_attempts=5,
        firebase_auth_enabled=True,
        firebase_google_enabled=True,
        firebase_microsoft_enabled=False,
        firebase_project_id="qcoe-test-project",
        google_application_credentials=str(credentials),
    )
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
        mongo[name].accounts.insert_many(
            [
                {"_id": EMAIL, "password_hash": hash_password(PASSWORD), "name": "Reviewer"},
                {
                    "_id": OTHER_EMAIL,
                    "password_hash": hash_password(OTHER_PASSWORD),
                    "name": "Second",
                },
            ]
        )
    try:
        yield cfg, Stub(cfg)
    finally:
        assert name.startswith("requirements_studio_test_")
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo.drop_database(name)


def client(cfg, verifier):
    return TestClient(make_app(cfg, verifier=verifier), base_url="http://localhost")


def sign_in(c, email=EMAIL, password=PASSWORD):
    answer = c.post("/api/auth/login", json={"email": email, "password": password})
    assert answer.status_code == 200, answer.text
    return answer.json()["csrf"]


def link(c, csrf, password=PASSWORD, token="x" * 40):
    return c.post(
        "/api/auth/identities",
        json={"password": password, "id_token": token},
        headers={"X-CSRF-Token": csrf},
    )


def federated_sign_in(c, token="x" * 40):
    return c.post("/api/auth/federated", json={"id_token": token})


def documents(cfg, collection, query=None):
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
        return list(mongo[cfg.mongodb_database][collection].find(query or {}))


def test_session_reports_only_providers_that_can_be_used(federated):
    cfg, verifier = federated
    with client(cfg, verifier) as c:
        state = c.get("/api/auth/session").json()["federated"]
    assert state["enabled"] is True
    assert state["providers"]["google"] == {
        "available": True,
        "configured": True,
        "implemented": True,
        "label": "Google",
    }
    # Microsoft stays declared but unusable: not enabled and not implemented in this release.
    assert state["providers"]["microsoft"]["available"] is False
    assert state["providers"]["microsoft"]["implemented"] is False


def test_an_unlinked_identity_gets_no_session(federated):
    cfg, verifier = federated
    with client(cfg, verifier) as c:
        answer = federated_sign_in(c)
        assert answer.status_code == 403
        assert "linked" in answer.json()["detail"]
        assert COOKIE not in answer.cookies
        assert c.get("/api/settings").status_code == 401
    # Nothing was created: no account, no session, no identity.
    assert len(documents(cfg, "accounts")) == 2
    assert documents(cfg, "auth_sessions") == []


def test_a_matching_email_alone_never_links_an_account(federated):
    cfg, verifier = federated
    # The Firebase identity carries exactly the workspace account's email address.
    verifier.answer = claims(email=EMAIL)
    with client(cfg, verifier) as c:
        assert federated_sign_in(c).status_code == 403
    assert all(not row.get("identities") for row in documents(cfg, "accounts"))


def test_linking_requires_the_account_password_then_grants_sign_in(federated):
    cfg, verifier = federated
    with client(cfg, verifier) as c:
        csrf = sign_in(c)
        assert link(c, csrf, password="wrong").status_code == 403
        assert link(c, "forged").status_code == 403  # CSRF is enforced on linking too
        linked = link(c, csrf)
        assert linked.status_code == 200, linked.text
        google = next(p for p in linked.json()["providers"] if p["provider"] == GOOGLE)
        assert google["linked"] is True and google["email"] == EMAIL
        assert c.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
        issued = federated_sign_in(c)
        assert issued.status_code == 200, issued.text
        body = issued.json()
        assert body["account"]["last_login_provider"] == GOOGLE
        assert body["account"]["providers"] == [GOOGLE]
        assert c.get("/api/settings").status_code == 200
        assert c.get("/api/auth/session").json()["provider"] == GOOGLE
    stored = documents(cfg, "accounts", {"_id": EMAIL})[0]
    identity = stored["identities"][0]
    assert identity["key"] == f"{GOOGLE}:{UID}" and identity["firebase_uid"] == UID
    # Nothing token-shaped is stored, and the subject is not a credential.
    assert "id_token" not in str(stored) and "x" * 40 not in str(stored)
    assert {row["provider"] for row in documents(cfg, "auth_sessions")} == {GOOGLE}


def test_an_identity_cannot_be_moved_between_accounts(federated):
    cfg, verifier = federated
    with client(cfg, verifier) as c:
        csrf = sign_in(c)
        assert link(c, csrf).status_code == 200
        assert link(c, csrf).status_code == 409  # already linked here
        assert c.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
        other = sign_in(c, OTHER_EMAIL, OTHER_PASSWORD)
        stolen = link(c, other, password=OTHER_PASSWORD)
        assert stolen.status_code == 409
        assert "another" in stolen.json()["detail"]
    assert documents(cfg, "accounts", {"identities.key": f"{GOOGLE}:{UID}"})[0]["_id"] == EMAIL


def test_unlinking_needs_the_password_and_ends_that_provider_s_sessions(federated):
    cfg, verifier = federated
    with client(cfg, verifier) as c:
        csrf = sign_in(c)
        assert link(c, csrf).status_code == 200
        assert c.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
        csrf = federated_sign_in(c).json()["csrf"]
        path = f"/api/auth/identities/{GOOGLE}/unlink"
        assert c.post(path, json={"password": "wrong"}, headers={"X-CSRF-Token": csrf}).status_code == 403
        removed = c.post(path, json={"password": PASSWORD}, headers={"X-CSRF-Token": csrf})
        assert removed.status_code == 200, removed.text
        assert removed.json()["providers"][0]["linked"] is False
        # This session was issued by the provider that was just unlinked.
        assert c.get("/api/settings").status_code == 401
        assert federated_sign_in(c).status_code == 403
        # Password sign-in is untouched.
        sign_in(c)
        assert c.get("/api/settings").status_code == 200
    assert documents(cfg, "accounts", {"_id": EMAIL})[0]["identities"] == []


def test_password_sessions_survive_unlinking(federated):
    cfg, verifier = federated
    with client(cfg, verifier) as c:
        csrf = sign_in(c)
        assert link(c, csrf).status_code == 200
        unlinked = c.post(
            f"/api/auth/identities/{GOOGLE}/unlink",
            json={"password": PASSWORD},
            headers={"X-CSRF-Token": csrf},
        )
        assert unlinked.status_code == 200
        assert c.get("/api/settings").status_code == 200


def test_connected_accounts_describes_every_method(federated):
    cfg, verifier = federated
    with client(cfg, verifier) as c:
        assert c.get("/api/auth/identities").status_code == 401
        sign_in(c)
        view = c.get("/api/auth/identities").json()
        assert view["password"] == {"linked": True, "label": "Email and password"}
        assert view["last_login_provider"] == "password"
        microsoft = next(p for p in view["providers"] if p["provider"] == MICROSOFT)
        assert microsoft["linked"] is False and microsoft["available"] is False
        assert "single-tenant" in microsoft["unsupported_reason"]
        # The view carries no credential material: no hash, no token, no Firebase subject.
        assert "hash" not in str(view) and "scrypt" not in str(view) and PASSWORD not in str(view)
        assert SUBJECT not in str(view) and "id_token" not in str(view)


@pytest.mark.parametrize(
    ("answer", "status", "fragment"),
    [
        (claims(provider="password"), 403, "not supported"),
        (claims(provider="apple.com"), 403, "not supported"),
        (claims(provider=MICROSOFT), 403, "not enabled"),
        (claims(verified=False), 403, "verified email"),
        (claims(email=""), 403, "verified email"),
        (claims(subject=""), 401, "could not be verified"),
        (claims(age_seconds=3600), 401, "too old"),
    ],
)
def test_claims_that_are_not_identity_evidence_are_refused(federated, answer, status, fragment):
    cfg, verifier = federated
    verifier.answer = answer
    with client(cfg, verifier) as c:
        refused = federated_sign_in(c)
        assert refused.status_code == status, refused.text
        assert fragment in refused.json()["detail"]
        assert COOKIE not in refused.cookies


def test_a_future_auth_time_beyond_clock_skew_is_refused(federated):
    cfg, verifier = federated
    verifier.answer = claims(age_seconds=-600)
    with client(cfg, verifier) as c:
        assert federated_sign_in(c).status_code == 401


def test_a_missing_auth_time_is_refused(federated):
    cfg, verifier = federated
    verifier.answer = {**claims(), "auth_time": None}
    with client(cfg, verifier) as c:
        assert federated_sign_in(c).status_code == 401


def test_tokens_rejected_by_firebase_are_reported_without_detail(federated):
    cfg, verifier = federated
    verifier.raises = Problem("That sign-in has expired. Sign in again.", 401)
    with client(cfg, verifier) as c:
        answer = federated_sign_in(c)
        assert answer.status_code == 401
        assert answer.json()["detail"] == "That sign-in has expired. Sign in again."


@pytest.mark.parametrize("token", ["", "short", "x" * 9000, "tökén" + "x" * 40])
def test_malformed_tokens_never_reach_firebase(federated, token):
    cfg, verifier = federated
    with client(cfg, verifier) as c:
        assert federated_sign_in(c, token).status_code in {400, 422}
    assert verifier.tokens == []


def test_microsoft_is_refused_even_when_it_is_enabled(federated, tmp_path):
    cfg, _ = federated
    enabled = cfg.model_copy(update={"firebase_microsoft_enabled": True})
    verifier = Stub(enabled)
    verifier.answer = claims(provider=MICROSOFT)
    with client(enabled, verifier) as c:
        state = c.get("/api/auth/session").json()["federated"]["providers"]["microsoft"]
        assert state["configured"] is True and state["available"] is False
        refused = federated_sign_in(c)
        assert refused.status_code == 403
        assert "not available yet" in refused.json()["detail"]
        sign_in(c)
        assert link(c, c.get("/api/auth/session").json()["csrf"]).status_code == 403


def test_disabling_google_withdraws_it_without_removing_the_link(federated):
    cfg, verifier = federated
    with client(cfg, verifier) as c:
        csrf = sign_in(c)
        assert link(c, csrf).status_code == 200
    off = cfg.model_copy(update={"firebase_google_enabled": False})
    with client(off, Stub(off)) as c:
        assert c.get("/api/auth/session").json()["federated"]["enabled"] is False
        assert federated_sign_in(c).status_code == 403
        sign_in(c)
        google = next(
            p for p in c.get("/api/auth/identities").json()["providers"] if p["provider"] == GOOGLE
        )
        # The link survives; it simply cannot be used while the provider is switched off.
        assert google["linked"] is True and google["available"] is False
    assert documents(cfg, "accounts", {"_id": EMAIL})[0]["identities"][0]["provider"] == GOOGLE


def test_password_sign_in_works_when_firebase_is_not_configured(provider_server):
    name = "requirements_studio_test_" + uuid4().hex
    cfg = Settings(
        _env_file=None,
        mongodb_database=name,
        llm_provider="lmstudio",
        llm_model="test-model",
        llm_api_key=SecretStr(""),
        llm_base_url=provider_server[0],
        auth_required=True,
        firebase_auth_enabled=False,
    )
    with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
        mongo[name].accounts.insert_one(
            {"_id": EMAIL, "password_hash": hash_password(PASSWORD), "name": "Reviewer"}
        )
    try:
        with client(cfg, Verifier(cfg)) as c:
            assert c.get("/api/auth/session").json()["federated"]["enabled"] is False
            csrf = sign_in(c)
            assert c.get("/api/settings").status_code == 200
            # Federated routes answer that the server cannot verify anything, not with a session.
            assert federated_sign_in(c).status_code == 503
            assert link(c, csrf).status_code == 503
            view = c.get("/api/auth/identities").json()
            assert [p["available"] for p in view["providers"]] == [False, False]
    finally:
        assert name.startswith("requirements_studio_test_")
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo.drop_database(name)


def test_federated_sign_in_attempts_are_throttled(federated):
    cfg, verifier = federated
    with client(cfg, verifier) as c:
        for _ in range(5):
            assert federated_sign_in(c).status_code == 403
        assert federated_sign_in(c).status_code == 429


def test_unlinking_an_unknown_or_unlinked_provider_is_refused(federated):
    cfg, verifier = federated
    with client(cfg, verifier) as c:
        csrf = sign_in(c)
        for provider in ("apple.com", "password"):
            answer = c.post(
                f"/api/auth/identities/{provider}/unlink",
                json={"password": PASSWORD},
                headers={"X-CSRF-Token": csrf},
            )
            assert answer.status_code == 404
        answer = c.post(
            f"/api/auth/identities/{GOOGLE}/unlink",
            json={"password": PASSWORD},
            headers={"X-CSRF-Token": csrf},
        )
        assert answer.status_code == 404 and "not linked" in answer.json()["detail"]


def test_an_expired_federated_session_is_rejected_like_any_other(federated):
    cfg, verifier = federated
    with client(cfg, verifier) as c:
        csrf = sign_in(c)
        assert link(c, csrf).status_code == 200
        assert c.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
        assert federated_sign_in(c).status_code == 200
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo[cfg.mongodb_database].auth_sessions.update_many(
                {}, {"$set": {"expires_at": datetime.now(UTC) - timedelta(minutes=1)}}
            )
        assert c.get("/api/settings").status_code == 401
