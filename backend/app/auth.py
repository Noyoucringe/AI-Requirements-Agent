"""Limited single-account local authentication.

One account (or a few, created by the server operator) is stored in MongoDB with a scrypt
password hash. Sessions are random tokens held in an HttpOnly, SameSite=Strict cookie; only a
SHA-256 digest of the token is stored, with an expiry. State-changing requests must also carry
the session's CSRF token in the X-CSRF-Token header. Login attempts are throttled.

Not implemented on purpose: registration, password reset, roles, SSO and multi-tenancy.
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

COOKIE = "qcoe_session"
CSRF_HEADER = b"x-csrf-token"
PUBLIC = {"/api/auth/login", "/api/auth/session", "/api/health"}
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


def public_account(doc):
    return {"email": doc["_id"], "name": doc.get("name") or doc["_id"].split("@")[0]}


async def current(db, token):
    """The live session for a cookie token, or None. Expired sessions are removed."""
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
        if scope["type"] != "http" or not self.cfg.auth_required:
            return await self.app(scope, receive, send)
        path = scope["path"]
        if not path.startswith("/api/") or path in PUBLIC:
            return await self.app(scope, receive, send)

        async def deny(code, message):
            await JSONResponse({"detail": message}, status_code=code)(scope, receive, send)

        store = getattr(scope["app"].state, "store", None)
        if store is None:
            return await deny(503, "The service is starting. Try again shortly.")
        session = await current(store.db, cookie_token(scope))
        if session is None:
            return await deny(401, "Sign in to continue.")
        if scope["method"] not in SAFE:
            sent = dict(scope["headers"]).get(CSRF_HEADER, b"").decode("latin1")
            if not sent or not sent.isascii() or not hmac.compare_digest(sent, session["csrf"]):
                return await deny(403, "The request could not be verified. Reload and try again.")
        scope.setdefault("state", {})["account"] = session["email"]
        return await self.app(scope, receive, send)


def make_router(cfg):
    router = APIRouter(prefix="/api/auth")
    throttle = Throttle(cfg.auth_max_attempts, cfg.auth_lockout_minutes * 60)

    def issue(response, token):
        response.set_cookie(
            COOKIE,
            token,
            max_age=int(cfg.auth_session_hours * 3600),
            httponly=True,
            samesite="strict",
            # Services run on loopback HTTP. Set Secure if the app is ever served over HTTPS.
            secure=False,
            path="/",
        )

    @router.get("/session")
    async def session(request: Request):
        if not cfg.auth_required:
            return {"authenticated": True, "enforced": False, "account": None, "csrf": None}
        db = request.app.state.store.db
        found = await current(db, request.cookies.get(COOKIE))
        configured = await db.accounts.estimated_document_count() > 0
        if not found:
            return {"authenticated": False, "enforced": True, "configured": configured}
        account = await db.accounts.find_one({"_id": found["email"]})
        if not account:
            return {"authenticated": False, "enforced": True, "configured": configured}
        return {
            "authenticated": True,
            "enforced": True,
            "account": public_account(account),
            "csrf": found["csrf"],
            "expires_at": found["expires_at"],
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
        stored = account["password_hash"] if account else dummy_hash()
        if not verify_password(body.password, stored) or not account:
            throttle.fail(key)
            return JSONResponse({"detail": "Incorrect email or password."}, status_code=401)
        throttle.clear(key)
        token = secrets.token_urlsafe(32)
        csrf = secrets.token_urlsafe(32)
        expires = datetime.now(UTC) + timedelta(hours=cfg.auth_session_hours)
        await db.auth_sessions.insert_one(
            {
                "_id": digest(token),
                "email": email,
                "csrf": csrf,
                "created_at": datetime.now(UTC),
                "expires_at": expires,
            }
        )
        issue(response, token)
        return {
            "authenticated": True,
            "enforced": True,
            "account": public_account(account),
            "csrf": csrf,
            "expires_at": expires,
        }

    @router.post("/logout")
    async def logout(request: Request, response: Response):
        db = request.app.state.store.db
        token = request.cookies.get(COOKIE)
        if token:
            await db.auth_sessions.delete_one({"_id": digest(token)})
        response.delete_cookie(COOKIE, path="/", samesite="strict", httponly=True)
        return {"authenticated": False}

    return router
