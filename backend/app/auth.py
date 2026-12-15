"""Limited local authentication, optionally with federated sign-in.

One account (or a few, created by the server operator) is stored in MongoDB with a scrypt
password hash. Sessions are random tokens held in an HttpOnly, SameSite=Strict cookie; only a
SHA-256 digest of the token is stored, with an expiry. State-changing requests must also carry
the session's CSRF token in the X-CSRF-Token header. Login attempts are throttled.

Google sign-in through Firebase issues exactly the same session, and only for an account that
already exists and has had that Firebase identity linked to it with its password. See
federated.py for verification.

Authorization is separate: after a session is validated, the caller is resolved into a
role-and-scope principal from stored memberships on every request (see access.py and
backend/app/rbac). Self-registration creates an account with no access until an administrator
grants a membership or a pre-authorized invitation for the verified address is redeemed.

Not implemented on purpose: password reset and multi-tenancy.
"""

import base64
import hashlib
import hmac
import secrets
import time
from collections import OrderedDict
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field
from pymongo.errors import DuplicateKeyError

from .federated import (
    DENIED,
    GOOGLE,
    KNOWN,
    PASSWORD,
    connected,
    identities_of,
    label,
    linked,
)
from .models import Problem
from .rbac import Principal, onboarding, resolve
from .rbac import service as rbac_service

ACTIVE = "active"
COOKIE = "qcoe_session"
CSRF_HEADER = b"x-csrf-token"
PUBLIC = {"/api/auth/login", "/api/auth/federated", "/api/auth/session", "/api/health"}
SAFE = {"GET", "HEAD", "OPTIONS"}
SCRYPT = {"n": 2**14, "r": 8, "p": 1}
# A precomputed hash so an unknown email costs the same as a wrong password.
_DUMMY = None


def _b64(data):
    return base64.b64encode(data).decode("ascii")


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, dklen=32, **SCRYPT)
    return f"scrypt${SCRYPT['n']}${SCRYPT['r']}${SCRYPT['p']}${_b64(salt)}${_b64(digest)}"


def verify_password(password, stored):
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        expected = base64.b64decode(digest)
        actual = hashlib.scrypt(
            password.encode("utf-8"),
            salt=base64.b64decode(salt),
            n=int(n),
            r=int(r),
            p=int(p),
            dklen=len(expected),
        )
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(actual, expected)


def dummy_hash():
    global _DUMMY
    if _DUMMY is None:
        _DUMMY = hash_password(secrets.token_urlsafe(16))
    return _DUMMY


def digest(token):
    return hashlib.sha256(token.encode("ascii")).hexdigest()


class Throttle:
    """Bounded in-memory login throttle keyed by client address and email."""

    def __init__(self, attempts, window_seconds, capacity=4096):
        self.attempts = attempts
        self.window = window_seconds
        self.capacity = capacity
        self.failures = OrderedDict()

    def _recent(self, key, now):
        times = [t for t in self.failures.get(key, []) if now - t < self.window]
        if times:
            self.failures[key] = times
        else:
            self.failures.pop(key, None)
        return times

    def blocked(self, key):
        times = self._recent(key, time.monotonic())
        return len(times) >= self.attempts

    def fail(self, key):
        now = time.monotonic()
        times = self._recent(key, now)
        self.failures[key] = [*times, now]
        self.failures.move_to_end(key)
        while len(self.failures) > self.capacity:
            self.failures.popitem(last=False)

    def clear(self, key):
        self.failures.pop(key, None)


class Login(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    email: str = Field(min_length=3, max_length=254)
    password: str = Field(min_length=1, max_length=512)


class Federated(BaseModel):
    """A Firebase ID token. The provider is read from the verified token, never from here."""

    model_config = ConfigDict(extra="forbid", strict=True)
    id_token: str = Field(min_length=20, max_length=8192)


class LinkIdentity(Federated):
    """Linking needs the account's own password as fresh confirmation.

    Empty is allowed only so a Google-only account, which has no password, can be answered by
    the route rather than by request validation; the route still refuses a wrong one.
    """

    password: str = Field("", max_length=512)


class Confirmation(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    password: str = Field("", max_length=512)


def public_account(doc):
    return {
        "email": doc["_id"],
        "name": doc.get("name") or doc["_id"].split("@")[0],
        "providers": [row["provider"] for row in identities_of(doc)],
        "last_login_provider": doc.get("last_login_provider"),
        "account_id": doc.get("account_id"),
        "has_password": bool(doc.get("password_hash")),
    }


async def current(db, token):
    """The live session for a cookie token, or None. Dead sessions are removed.

    A session issued by a federated provider stays valid only while that provider is still
    linked to the account. Checking it here, on every request, means unlinking cannot be
    outrun: a session that a concurrent sign-in managed to insert after the unlink swept the
    collection is rejected and deleted the first time it is used.
    """
    if not token or len(token) > 200 or not token.isascii():
        return None
    key = digest(token)
    session = await db.auth_sessions.find_one({"_id": key})
    if not session:
        return None
    expires = session["expires_at"]
    if expires.tzinfo is None:
        expires = expires.replace(tzinfo=UTC)
    if expires <= datetime.now(UTC):
        await db.auth_sessions.delete_one({"_id": key})
        return None
    account = await db.accounts.find_one({"_id": session["email"]})
    # A deleted or suspended account cannot keep using a session it was already issued.
    if not account or (account.get("status") or ACTIVE) != ACTIVE:
        await db.auth_sessions.delete_one({"_id": key})
        return None
    provider = session.get("provider", PASSWORD)
    if provider in KNOWN:
        # The link must still exist, and must be the same linking generation the session was
        # bound to: relinking after an unlink does not revive the old session.
        if not linked(account, provider) or account.get("identity_generation", 0) != session.get(
            "generation", 0
        ):
            await db.auth_sessions.delete_one({"_id": key})
            return None
    session["account"] = account
    return session


def cookie_token(scope):
    for name, value in scope.get("headers", []):
        if name == b"cookie":
            for part in value.decode("latin1").split(";"):
                key, _, item = part.strip().partition("=")
                if key == COOKIE:
                    return item
    return None


class RequireSession:
    """Server-side authorization for every protected API route, plus CSRF validation."""

    def __init__(self, app, cfg):
        self.app = app
        self.cfg = cfg

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            return await self.app(scope, receive, send)
        path = scope["path"]
        if not path.startswith("/api/") or path in PUBLIC:
            return await self.app(scope, receive, send)

        async def deny(code, message):
            await JSONResponse({"detail": message}, status_code=code)(scope, receive, send)

        store = getattr(scope["app"].state, "store", None)
        if store is None:
            return await deny(503, "The service is starting. Try again shortly.")
        if not self.cfg.auth_required:
            # An explicit, server-created context for single-user local mode. It is never what a
            # missing caller falls back to: a request without a principal is refused.
            state = scope.setdefault("state", {})
            state["principal"] = Principal.local_operator(store.org_id)
            state["request_id"] = secrets.token_hex(8)
            return await self.app(scope, receive, send)
        session = await current(store.db, cookie_token(scope))
        if session is None:
            return await deny(401, "Sign in to continue.")
        if scope["method"] not in SAFE:
            sent = dict(scope["headers"]).get(CSRF_HEADER, b"").decode("latin1")
            if not sent or not sent.isascii() or not hmac.compare_digest(sent, session["csrf"]):
                return await deny(403, "The request could not be verified. Reload and try again.")
        state = scope.setdefault("state", {})
        state["account"] = session["email"]
        state["request_id"] = secrets.token_hex(8)
        # Resolved from stored memberships on every request, so a revocation applies at once,
        # even to a session issued before it.
        state["principal"] = await resolve(store.db, session["account"], store.org_id)
        return await self.app(scope, receive, send)


def make_router(cfg):
    router = APIRouter(prefix="/api/auth")
    throttle = Throttle(cfg.auth_max_attempts, cfg.auth_lockout_minutes * 60)

    def issue(response, token, secure=False):
        response.set_cookie(
            COOKIE,
            token,
            max_age=int(cfg.auth_session_hours * 3600),
            httponly=True,
            samesite="strict",
            # Host-only (no Domain), HttpOnly, and Secure whenever the browser reached us over
            # HTTPS (the forwarded demonstration origin). Plain loopback HTTP stays non-Secure.
            secure=secure,
            path="/",
        )

    async def start(db, account, response, provider, identity=None, secure=False):
        """Issue one QCOE session. Every sign-in method ends here, federated included.

        For a federated provider the exact identity is confirmed again after the session row
        exists. If it has been unlinked in the meantime the session is removed before it is ever
        returned, so a concurrent unlink cannot be raced into a usable Google-origin session.
        """
        if (account.get("status") or ACTIVE) != ACTIVE:
            raise Problem("Your account has been suspended. Contact your administrator.", 403)
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        issued = datetime.now(UTC)
        expires = issued + timedelta(hours=cfg.auth_session_hours)
        await db.auth_sessions.insert_one(
            {
                "_id": digest(token),
                "email": account["_id"],
                "csrf": csrf,
                "provider": provider,
                "account_id": account.get("account_id"),
                "generation": account.get("identity_generation", 0),
                "created_at": issued,
                "expires_at": expires,
            }
        )
        if identity is not None and not await db.accounts.find_one(
            {"_id": account["_id"], "identities": {"$elemMatch": identity.match()}}, {"_id": 1}
        ):
            await db.auth_sessions.delete_one({"_id": digest(token)})
            raise Problem(DENIED, 403)
        await db.accounts.update_one(
            {"_id": account["_id"]},
            {"$set": {"last_login_provider": provider, "last_login_at": issued}},
        )
        issue(response, token, secure)
        account = await db.accounts.find_one({"_id": account["_id"]})
        return {
            "authenticated": True,
            "enforced": True,
            "account": public_account(account),
            "csrf": csrf,
            "expires_at": expires,
        }

    def verifier(request):
        return request.app.state.verifier

    def secure_request(request):
        """True when the browser reached the application over HTTPS.

        Forwarded metadata is believed only in demonstration mode, only from a process on this
        machine (the web gateway), and only for the one configured public host."""
        if request.url.scheme == "https":
            return True
        if not cfg.demo_mode_enabled:
            return False
        peer = request.client.host if request.client else ""
        return (
            peer in {"127.0.0.1", "::1"}
            and request.headers.get("x-forwarded-proto", "").lower() == "https"
            and request.headers.get("x-forwarded-host", "").lower() == cfg.demo_host
        )

    async def invited(db, email, org_id):
        """A still-valid invitation counts only when the onboarding policy lets it bypass the allowlist."""
        return cfg.auth_invitations_bypass_allowlist and await rbac_service.valid_invitation_exists(db, email, org_id)

    def allowed_to_register(email):
        """An optional allowlist for controlled internal testing. Empty means no allowlist."""
        entries = [e.strip().lower() for e in cfg.auth_registration_allowlist.split(",")]
        entries = [e for e in entries if e]
        if not entries:
            return True
        domain = email.rpartition("@")[2]
        return email in entries or domain in entries or ("@" + domain) in entries

    async def signed_in(request):
        """The account of the caller's session. RequireSession has already validated it."""
        db = request.app.state.store.db
        email = getattr(request.state, "account", None)
        account = await db.accounts.find_one({"_id": email}) if email else None
        if not account:
            raise Problem("Sign in to continue.", 401)
        return db, account

    def confirm(request, account, password):
        """Fresh password confirmation, throttled like a sign-in.

        A Google-only account has no password, so it is never asked for one; its session is
        already proof of the provider sign-in that created it.
        """
        if not account.get("password_hash"):
            if password:
                raise Problem("This account signs in with Google and has no password.", 400)
            return
        client = request.client.host if request.client else "local"
        key = f"{client}|confirm|{account['_id']}"
        if throttle.blocked(key):
            raise Problem("Too many attempts. Wait a few minutes and try again.", 429)
        if not verify_password(password, account.get("password_hash") or dummy_hash()):
            throttle.fail(key)
            raise Problem("That password is incorrect.", 403)
        throttle.clear(key)

    @router.get("/session")
    async def session(request: Request):
        federated = verifier(request).status()
        if not cfg.auth_required:
            return {
                "authenticated": True,
                "enforced": False,
                "account": None,
                "csrf": None,
                "federated": federated,
            }
        db = request.app.state.store.db
        found = await current(db, request.cookies.get(COOKIE))
        configured = await db.accounts.estimated_document_count() > 0
        base = {"enforced": True, "configured": configured, "federated": federated}
        if not found:
            return {"authenticated": False, **base}
        account = await db.accounts.find_one({"_id": found["email"]})
        if not account:
            return {"authenticated": False, **base}
        return {
            "authenticated": True,
            **base,
            "account": public_account(account),
            "csrf": found["csrf"],
            "expires_at": found["expires_at"],
            "provider": found.get("provider", PASSWORD),
        }

    @router.post("/login")
    async def login(body: Login, request: Request, response: Response):
        if not cfg.auth_required:
            return JSONResponse({"detail": "Authentication is disabled."}, status_code=404)
        db = request.app.state.store.db
        email = body.email.strip().lower()
        client = request.client.host if request.client else "local"
        key = f"{client}|{email}"
        if throttle.blocked(key):
            return JSONResponse(
                {"detail": "Too many sign-in attempts. Wait a few minutes and try again."},
                status_code=429,
            )
        if await db.accounts.estimated_document_count() == 0:
            return JSONResponse(
                {
                    "detail": "No account is configured. The administrator can create one with "
                    "python -m backend.account."
                },
                status_code=503,
            )
        account = await db.accounts.find_one({"_id": email})
        # A Google-only account has no hash. It takes the same path, the same work and the same
        # answer as an unknown address, so password login reveals nothing about either.
        stored = (account or {}).get("password_hash") or dummy_hash()
        if not verify_password(body.password, stored) or not account or not account.get("password_hash"):
            throttle.fail(key)
            return JSONResponse({"detail": "Incorrect email or password."}, status_code=401)
        throttle.clear(key)
        return await start(db, account, response, PASSWORD, secure=secure_request(request))

    @router.post("/federated")
    async def federated(body: Federated, request: Request, response: Response):
        """Sign in with a verified Firebase identity that an account has already linked.

        No account is ever created or matched by email here: without an explicit link the
        verified identity gets nothing.
        """
        if not cfg.auth_required:
            return JSONResponse({"detail": "Authentication is disabled."}, status_code=404)
        db = request.app.state.store.db
        client = request.client.host if request.client else "local"
        key = f"{client}|federated"
        if throttle.blocked(key):
            raise Problem("Too many sign-in attempts. Wait a few minutes and try again.", 429)
        try:
            identity = await verifier(request).verify(body.id_token)
        except Problem as exc:
            # A rejected token is a failed authentication attempt and is counted. A 503 is
            # Firebase being unreachable or unconfigured, which is not the caller's attempt and
            # must not consume their allowance or lock the workspace out during an outage.
            if exc.code != 503:
                throttle.fail(key)
            raise
        account = await db.accounts.find_one({"identities.key": identity.key})
        if not account:
            account = await register(db, identity, key, request.app.state.store.org_id)
        # The key alone proves provider and Firebase UID. Confirm the whole stored binding,
        # including the provider's own subject, so a reused UID or a rewritten row cannot
        # authorize a different identity than the one the account owner linked.
        stored = linked(account, identity.provider)
        if not stored or not identity.matches(stored):
            throttle.fail(key)
            raise Problem(DENIED, 403)
        throttle.clear(key)
        return await start(db, account, response, identity.provider, identity, secure=secure_request(request))

    async def register(db, identity, key, org_id):
        """Create an account for a verified identity nobody has linked, if policy allows it.

        Everything here is decided by the server from the verified token: the caller supplies
        no email, no name and no role. Without self-registration this simply refuses, which is
        the behaviour every earlier release had.
        """
        unknown = (
            f"No workspace account has linked this {label(identity.provider)} identity. Sign "
            "in with your email and password, then link it in Account & Security."
        )
        if not cfg.auth_google_self_registration_enabled or identity.provider != GOOGLE:
            throttle.fail(key)
            raise Problem(unknown, 403)
        if not allowed_to_register(identity.email) and not await invited(db, identity.email, org_id):
            throttle.fail(key)
            raise Problem(
                "This workspace is not open for registration with that email address.", 403
            )
        existing = await db.accounts.find_one({"_id": identity.email}, {"_id": 1})
        if existing:
            # The address already belongs to a workspace account that has not linked this
            # identity. Matching addresses never merge accounts; the owner must link it with
            # their password from Account & Security.
            throttle.fail(key)
            raise Problem(
                "An account already exists for that email address. Sign in with your password "
                f"and link {label(identity.provider)} in Account & Security.",
                409,
            )
        issued = datetime.now(UTC)
        document = {
            "_id": identity.email,
            "account_id": "ACC-" + secrets.token_hex(16),
            "name": identity.name or identity.email.split("@")[0],
            "organization_id": org_id,
            # A Google-only account has no password hash at all, fabricated or otherwise. It holds
            # no access until a membership is granted or an invitation for this address is redeemed.
            "status": ACTIVE,
            "email_verified": True,
            "registration_method": identity.provider,
            "identity_generation": 0,
            "authorization_version": 0,
            "identities": [identity.record()],
            "created_at": issued,
            "updated_at": issued,
        }
        try:
            await db.accounts.insert_one(document)
        except DuplicateKeyError:
            # Two registrations of the same identity or address raced. The unique indexes
            # decide; the loser uses whatever the winner created rather than making a second
            # account for the same person.
            account = await db.accounts.find_one({"identities.key": identity.key})
            if not account:
                throttle.fail(key)
                raise Problem(unknown, 403) from None
            return account
        created = await db.accounts.find_one({"_id": identity.email})
        # A pre-authorized invitation for exactly this verified address becomes access now.
        redeemed = await rbac_service.redeem_invitations(db, created, org_id)
        # Without one the account waits for an administrator: record it and notify them. The
        # account is discoverable from its own state even if this bookkeeping fails.
        if redeemed:
            await onboarding.registered(db, org_id, created, notify=False)
        else:
            await onboarding.registered(db, org_id, created)
        return created

    @router.get("/identities")
    async def identities(request: Request):
        """Connected Accounts for the signed-in account."""
        _db, account = await signed_in(request)
        return connected(account, verifier(request))

    @router.post("/identities")
    async def link(body: LinkIdentity, request: Request):
        """Link a verified federated identity to the signed-in account."""
        db, account = await signed_in(request)
        confirm(request, account, body.password)
        identity = await verifier(request).verify(body.id_token)
        # The verified identity must belong to this account's own address. Linking is the one
        # place where an email address is allowed to matter, and only as a restriction: it can
        # refuse a link, never create one. Both sides are already normalized to lower case.
        if identity.email != account["_id"]:
            raise Problem(
                f"That {label(identity.provider)} account signs in as a different email address "
                "than this workspace account. Use the provider account with the same address.",
                403,
            )
        if linked(account, identity.provider):
            raise Problem(f"{label(identity.provider)} is already linked to this account.", 409)
        owner = await db.accounts.find_one({"identities.key": identity.key}, {"_id": 1})
        if owner:
            # Never move an identity between accounts: the other account would silently lose it.
            raise Problem(
                f"That {label(identity.provider)} identity is already linked to another "
                "workspace account.",
                409,
            )
        try:
            result = await db.accounts.update_one(
                {"_id": account["_id"], "identities.provider": {"$ne": identity.provider}},
                {
                    "$push": {"identities": identity.record()},
                    "$set": {"updated_at": datetime.now(UTC)},
                },
            )
        except DuplicateKeyError:
            # Two links of the same identity raced past the ownership check above. The unique
            # index is the decider; the loser is told the identity is taken, not shown an error.
            raise Problem(
                f"That {label(identity.provider)} identity is already linked to another "
                "workspace account.",
                409,
            ) from None
        if not result.modified_count:
            raise Problem(f"{label(identity.provider)} is already linked to this account.", 409)
        return connected(await db.accounts.find_one({"_id": account["_id"]}), verifier(request))

    @router.post("/identities/{provider}/unlink")
    async def unlink(provider: str, body: Confirmation, request: Request):
        """Unlink a provider and end the sessions it issued. Password sign-in is unaffected."""
        db, account = await signed_in(request)
        if provider not in KNOWN:
            raise Problem("That sign-in provider is not supported.", 404)
        confirm(request, account, body.password)
        if not linked(account, provider):
            raise Problem(f"{label(provider)} is not linked to this account.", 404)
        remaining = [row for row in identities_of(account) if row["provider"] != provider]
        if not account.get("password_hash") and not remaining:
            raise Problem(
                f"{label(provider)} is the only way to sign in to this account. Ask an "
                "administrator to add a password before removing it.",
                409,
            )
        await db.accounts.update_one(
            {"_id": account["_id"]},
            {
                "$pull": {"identities": {"provider": provider}},
                # Raising the generation kills every session bound to the old linking state,
                # including any that a concurrent sign-in inserted after the sweep below.
                "$inc": {"identity_generation": 1},
                "$set": {"updated_at": datetime.now(UTC)},
            },
        )
        # Sessions that this provider issued can no longer be trusted, including this one.
        await db.auth_sessions.delete_many({"email": account["_id"], "provider": provider})
        return connected(await db.accounts.find_one({"_id": account["_id"]}), verifier(request))

    @router.post("/logout")
    async def logout(request: Request, response: Response):
        db = request.app.state.store.db
        token = request.cookies.get(COOKIE)
        if token:
            await db.auth_sessions.delete_one({"_id": digest(token)})
        response.delete_cookie(
            COOKIE, path="/", samesite="strict", httponly=True, secure=secure_request(request)
        )
        return {"authenticated": False}

    return router
