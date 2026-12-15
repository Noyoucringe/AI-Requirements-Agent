"""Federated sign-in: token verification, explicit linking, session issuance, unlinking.

Firebase itself is never contacted. Only the blocking decode step is replaced, so the real
claim checks, provider gating, identity storage, uniqueness and session rules are exercised.
"""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from pydantic import SecretStr
from pymongo import MongoClient

from backend.app.auth import COOKIE, hash_password
from backend.app.config import Settings
from backend.app.federated import GOOGLE, MICROSOFT, Verifier
from backend.app.federated import INVALID as INVALID_TOKEN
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
        assert c.get("/api/access/me").status_code == 200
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
        # The same Firebase identity, now presenting the second account's own address so it gets
        # past the email binding and reaches the ownership check.
        verifier.answer = claims(email=OTHER_EMAIL)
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
        assert c.get("/api/access/me").status_code == 200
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
        assert c.get("/api/access/me").status_code == 200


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
            assert c.get("/api/access/me").status_code == 200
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


# --- Hardened identity binding and session authorization -----------------------------------


def test_linking_requires_the_provider_account_to_use_the_same_address(federated):
    """A verified identity may only be linked to the account whose own address it asserts."""
    cfg, verifier = federated
    verifier.answer = claims(email="someone.else@example.com")
    with client(cfg, verifier) as c:
        csrf = sign_in(c)
        refused = link(c, csrf)
        assert refused.status_code == 403
        assert "different email address" in refused.json()["detail"]
        # The password was correct, so this is a binding refusal, not a failed confirmation.
        assert c.get("/api/auth/identities").json()["providers"][0]["linked"] is False
    assert documents(cfg, "accounts", {"_id": EMAIL})[0].get("identities") in (None, [])


def test_the_address_comparison_ignores_case_and_spacing(federated):
    cfg, verifier = federated
    verifier.answer = claims(email="  Reviewer@Example.COM ")
    with client(cfg, verifier) as c:
        csrf = sign_in(c)
        assert link(c, csrf).status_code == 200
    assert documents(cfg, "accounts", {"_id": EMAIL})[0]["identities"][0]["email"] == EMAIL


def test_sign_in_refuses_an_identity_whose_subject_no_longer_matches(federated):
    """The Firebase UID is not enough: the provider's own subject must match what was linked."""
    cfg, verifier = federated
    with client(cfg, verifier) as c:
        csrf = sign_in(c)
        assert link(c, csrf).status_code == 200
        assert c.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
        # Same provider and Firebase UID, a different Google subject.
        verifier.answer = claims(subject="209900000000000000001")
        refused = federated_sign_in(c)
        assert refused.status_code == 403
        assert c.get("/api/settings").status_code == 401
        # The original identity still signs in, so nothing was damaged by the refusal.
        verifier.answer = claims()
        assert federated_sign_in(c).status_code == 200
    assert documents(cfg, "auth_sessions", {"provider": GOOGLE}) != []


def test_sign_in_refuses_a_rewritten_identity_row(federated):
    """A stored row edited outside the linking route cannot authorize the verified identity."""
    cfg, verifier = federated
    with client(cfg, verifier) as c:
        csrf = sign_in(c)
        assert link(c, csrf).status_code == 200
        assert c.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo[cfg.mongodb_database].accounts.update_one(
                {"_id": EMAIL},
                {"$set": {"identities.0.subject": "rewritten"}},
                bypass_document_validation=True,
            )
        assert federated_sign_in(c).status_code == 403
        assert documents(cfg, "auth_sessions") == []


def test_a_google_session_dies_the_moment_its_identity_is_unlinked(federated):
    """Covers the race: a session row that outlives the unlink sweep is still refused."""
    cfg, verifier = federated
    with client(cfg, verifier) as c:
        csrf = sign_in(c)
        assert link(c, csrf).status_code == 200
        assert c.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
        assert federated_sign_in(c).status_code == 200
        assert c.get("/api/access/me").status_code == 200
        # Remove only the identity, leaving the session row behind exactly as a concurrent
        # sign-in would have done by inserting it just after the unlink deleted sessions.
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo[cfg.mongodb_database].accounts.update_one(
                {"_id": EMAIL}, {"$set": {"identities": []}}
            )
        assert documents(cfg, "auth_sessions", {"provider": GOOGLE}) != []
        assert c.get("/api/settings").status_code == 401
        assert c.get("/api/auth/session").json()["authenticated"] is False
    # The dead session is removed when it is rejected, not merely ignored.
    assert documents(cfg, "auth_sessions", {"provider": GOOGLE}) == []


def test_a_session_issued_while_the_identity_is_unlinked_is_rolled_back(federated):
    """Issuance re-confirms the identity, so the racing sign-in returns no session at all."""
    cfg, verifier = federated
    with client(cfg, verifier) as c:
        csrf = sign_in(c)
        assert link(c, csrf).status_code == 200
        assert c.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200

        # Unlink between the lookup and the session insert, which is the window the race needs.
        # A collection object is rebuilt on every attribute access, so the seam is the class.
        store = c.app.state.store
        collection = type(store.db.auth_sessions)
        original = collection.insert_one

        async def unlink_then_insert(self, document, *args, **kwargs):
            if self.name == "auth_sessions":
                await store.db.accounts.update_one({"_id": EMAIL}, {"$set": {"identities": []}})
            return await original(self, document, *args, **kwargs)

        collection.insert_one = unlink_then_insert
        try:
            raced = federated_sign_in(c)
        finally:
            collection.insert_one = original
        assert raced.status_code == 403
        assert COOKIE not in raced.cookies
        assert c.get("/api/settings").status_code == 401
    assert documents(cfg, "auth_sessions") == []
    # The rolled-back attempt left no trace of a successful federated sign-in.
    assert documents(cfg, "accounts", {"_id": EMAIL})[0].get("last_login_provider") == "password"


def test_password_sessions_are_never_revalidated_against_identities(federated):
    """The per-request identity check applies only to federated sessions."""
    cfg, verifier = federated
    with client(cfg, verifier) as c:
        sign_in(c)
        with MongoClient(cfg.mongodb_uri.get_secret_value()) as mongo:
            mongo[cfg.mongodb_database].accounts.update_one(
                {"_id": EMAIL}, {"$set": {"identities": []}}
            )
        assert c.get("/api/access/me").status_code == 200


def test_rejected_tokens_and_identities_consume_the_throttle(federated):
    cfg, verifier = federated
    verifier.raises = Problem(INVALID_TOKEN, 401)
    with client(cfg, verifier) as c:
        for _ in range(5):
            assert federated_sign_in(c).status_code == 401
        blocked = federated_sign_in(c)
        assert blocked.status_code == 429
        # A valid token is refused too while the throttle is closed.
        verifier.raises = None
        assert federated_sign_in(c).status_code == 429


def test_a_firebase_outage_does_not_consume_the_throttle(federated):
    """An unreachable Firebase is not a failed credential and must not lock anybody out."""
    cfg, verifier = federated
    verifier.raises = Problem("Firebase could not be reached to verify that sign-in.", 503)
    with client(cfg, verifier) as c:
        for _ in range(8):
            assert federated_sign_in(c).status_code == 503
        # Still no lockout, and a real sign-in works the moment Firebase recovers.
        verifier.raises = None
        csrf = sign_in(c)
        assert link(c, csrf).status_code == 200
        assert c.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
        assert federated_sign_in(c).status_code == 200


def test_concurrent_linking_of_one_identity_is_refused_by_the_unique_index(federated):
    """The duplicate-key error becomes a controlled 409, never a 500."""
    cfg, verifier = federated
    with client(cfg, verifier) as c:
        csrf = sign_in(c)
        assert link(c, csrf).status_code == 200
        assert c.post("/api/auth/logout", headers={"X-CSRF-Token": csrf}).status_code == 200
        other = sign_in(c, OTHER_EMAIL, OTHER_PASSWORD)
        verifier.answer = claims(email=OTHER_EMAIL)
        # Hide the first account's row from the ownership check so the write itself has to be
        # the one that refuses, which is what a true concurrent link looks like.
        store = c.app.state.store
        collection = type(store.db.accounts)
        original = collection.find_one

        async def blind(self, query=None, *args, **kwargs):
            if self.name == "accounts" and "identities.key" in (query or {}):
                return None
            return await original(self, query, *args, **kwargs)

        collection.find_one = blind
        try:
            raced = link(c, other, password=OTHER_PASSWORD)
        finally:
            collection.find_one = original
        assert raced.status_code == 409, raced.text
        assert "another" in raced.json()["detail"]
    owners = documents(cfg, "accounts", {"identities.key": f"{GOOGLE}:{UID}"})
    assert [row["_id"] for row in owners] == [EMAIL]


def test_credentials_from_another_firebase_project_are_refused(federated):
    """The service-account project must match FIREBASE_PROJECT_ID.

    Checked against the credential object the Admin SDK builds. Reaching this through the API
    would need a syntactically complete service-account key, which no test may hold, so the
    guard is exercised directly; `test_a_broken_credentials_file_is_reported_without_detail`
    covers the sanitized answer the API gives.
    """
    cfg, _ = federated
    verifier = Verifier(cfg)
    for project in ("another-firebase-project", "", None):
        with pytest.raises(Problem) as refused:
            verifier._ensure_project(SimpleNamespace(project_id=project))
        assert refused.value.code == 503
        detail = refused.value.message
        assert "different project" in detail
        # Neither project is named, and nothing about the credential or its path leaks.
        assert cfg.firebase_project_id not in detail and str(project or "x" * 40) not in detail
        assert cfg.google_application_credentials not in detail
    # The matching credential passes, so the check cannot refuse a correct configuration.
    verifier._ensure_project(SimpleNamespace(project_id=cfg.firebase_project_id))


def test_a_broken_credentials_file_is_reported_without_detail(federated):
    """Any credential failure answers 503 with nothing about the file or the project."""
    cfg, _ = federated
    # The fixture's placeholder file is not a usable service-account key.
    with client(cfg, Verifier(cfg)) as c:
        answer = federated_sign_in(c)
        assert answer.status_code == 503
        detail = answer.json()["detail"]
        assert detail == "Firebase sign-in is not configured correctly on this server."
        assert cfg.google_application_credentials not in detail
