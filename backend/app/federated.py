"""Federated sign-in through Firebase Authentication.

Google is implemented. Microsoft (Entra ID) is declared but not implemented: the provider is
rejected unless it is explicitly enabled, and even then this release refuses it, because the
single-tenant Entra registration and the claim semantics it needs are not in place yet.

What this module does and does not do:

- It verifies a Firebase ID token with the Firebase Admin SDK: signature, audience (the
  configured project), issuer, expiry, revocation and the user's disabled state.
- The provider is read from the verified token's ``firebase.sign_in_provider`` claim, never from
  the request body.
- It never registers accounts. A verified identity grants a session only when an operator-created
  MongoDB account has explicitly linked that exact Firebase identity, which requires the
  account's password. Matching email addresses alone never links anything.
- Service-account credentials and ID tokens are never logged or returned.
"""

import asyncio
import logging
import threading
from datetime import UTC, datetime
from pathlib import Path

from .models import Problem

log = logging.getLogger("requirements_studio.auth")

GOOGLE = "google.com"
MICROSOFT = "microsoft.com"
PASSWORD = "password"
# Providers this build can verify. Microsoft is listed so configuration and storage are ready,
# but sign-in with it is refused; see unsupported() below.
KNOWN = {GOOGLE: "Google", MICROSOFT: "Microsoft"}
IMPLEMENTED = {GOOGLE}
LABELS = {PASSWORD: "Email and password", **KNOWN}

DENIED = "This account cannot sign in with that provider. Ask an administrator to link it first."
INVALID = "That sign-in could not be verified. Try again."


def label(provider):
    return LABELS.get(provider, provider)


def identity_key(provider, firebase_uid):
    """Stable key for one Firebase identity, unique across accounts by index."""
    return f"{provider}:{firebase_uid}"


class Identity:
    """A verified federated identity. Carries no token material."""

    def __init__(self, provider, firebase_uid, subject, email, email_verified, auth_time, name=""):
        self.provider = provider
        self.firebase_uid = firebase_uid
        self.subject = subject
        self.email = (email or "").strip().lower()
        self.email_verified = bool(email_verified)
        self.auth_time = auth_time
        self.name = name or ""

    @property
    def key(self):
        return identity_key(self.provider, self.firebase_uid)

    def match(self):
        """The fields that must still hold for this identity to authorize a session.

        The provider's own subject is included, not just the Firebase UID: the UID is local to
        the Firebase project, while the subject is what the provider actually asserted about
        the person who linked the account.
        """
        return {
            "provider": self.provider,
            "key": self.key,
            "firebase_uid": self.firebase_uid,
            "subject": self.subject,
        }

    def matches(self, stored):
        """True when a stored identity row is this exact identity."""
        return isinstance(stored, dict) and all(
            stored.get(field) == value for field, value in self.match().items()
        )

    def record(self):
        """The stored identity document. Deliberately minimal."""
        return {
            "provider": self.provider,
            "key": self.key,
            "firebase_uid": self.firebase_uid,
            "subject": self.subject,
            "email": self.email,
            "linked_at": datetime.now(UTC),
        }


class Verifier:
    """Lazily initialized Firebase Admin verification, shared by one application instance."""

    def __init__(self, cfg):
        self.cfg = cfg
        self._app = None
        self._lock = threading.Lock()
        self._failure = ""

    @property
    def credentials_path(self):
        return (self.cfg.google_application_credentials or "").strip()

    @property
    def configured(self):
        """True when the server has everything it needs to verify tokens."""
        if not self.cfg.firebase_auth_enabled or not self.cfg.firebase_project_id.strip():
            return False
        path = self.credentials_path
        return bool(path) and Path(path).is_file()

    def provider_enabled(self, provider):
        if not self.configured or provider not in KNOWN:
            return False
        if provider == GOOGLE:
            return self.cfg.firebase_google_enabled
        return self.cfg.firebase_microsoft_enabled

    def available(self):
        """Providers a client may offer now: configured, enabled and implemented here."""
        return sorted(p for p in IMPLEMENTED if self.provider_enabled(p))

    def status(self):
        """Public, non-secret provider state for the sign-in screen and account settings."""
        return {
            "enabled": bool(self.available()),
            "registration": bool(
                self.available() and getattr(self.cfg, "auth_google_self_registration_enabled", False)
            ),
            "providers": {
                name: {
                    "available": p in self.available(),
                    "configured": self.provider_enabled(p),
                    "implemented": p in IMPLEMENTED,
                    "label": KNOWN[p],
                }
                for p, name in ((GOOGLE, "google"), (MICROSOFT, "microsoft"))
            },
        }

    def _ensure_project(self, certificate):
        """Refuse a service-account credential that belongs to another Firebase project.

        The credential decides which project's tokens the Admin SDK will accept, so a file from
        a different project would verify the wrong audience. The refusal names neither project
        and nothing about the credential.
        """
        expected = self.cfg.firebase_project_id.strip()
        if (getattr(certificate, "project_id", "") or "") != expected:
            self._failure = (
                "Firebase sign-in is not configured correctly on this server: the "
                "service-account credentials belong to a different project."
            )
            log.error("firebase credentials project does not match the configured project")
            raise Problem(self._failure, 503)

    def _client(self):
        """The Firebase Admin app. Initialized once; failures are reported, never credentials."""
        if self._app is not None:
            return self._app
        with self._lock:
            if self._app is not None:
                return self._app
            if self._failure:
                raise Problem(self._failure, 503)
            try:
                import firebase_admin
                from firebase_admin import credentials
            except ImportError:  # pragma: no cover - dependency is installed in this project
                self._failure = "Firebase sign-in is unavailable on this server."
                log.error("firebase-admin is not installed; federated sign-in is unavailable")
                raise Problem(self._failure, 503) from None
            try:
                certificate = credentials.Certificate(self.credentials_path)
                self._ensure_project(certificate)
                self._app = firebase_admin.initialize_app(
                    certificate,
                    {"projectId": self.cfg.firebase_project_id.strip()},
                    name="qcoe-auth",
                )
            except Problem:
                # Already a sanitized refusal (the project mismatch above); do not relabel it.
                raise
            except ValueError as exc:
                # An app under this name already exists in this process (for example a reloaded
                # application instance); reuse it rather than failing.
                if "already exists" in str(exc):
                    self._app = firebase_admin.get_app("qcoe-auth")
                    return self._app
                self._failure = "Firebase sign-in is not configured correctly on this server."
                log.error("firebase credentials could not be loaded: %s", type(exc).__name__)
                raise Problem(self._failure, 503) from None
            except Exception as exc:
                self._failure = "Firebase sign-in is not configured correctly on this server."
                log.error("firebase initialization failed: %s", type(exc).__name__)
                raise Problem(self._failure, 503) from None
            return self._app

    def _decode(self, token):
        """Blocking verification. Returns (claims, user) or raises Problem."""
        from firebase_admin import auth as fb

        app = self._client()
        try:
            # check_revoked also rejects tokens of a disabled user and of a revoked session.
            claims = fb.verify_id_token(token, app=app, check_revoked=True)
        except fb.ExpiredIdTokenError:
            raise Problem("That sign-in has expired. Sign in again.", 401) from None
        except fb.RevokedIdTokenError:
            raise Problem("That sign-in was revoked. Sign in again.", 401) from None
        except fb.UserDisabledError:
            raise Problem("That account is disabled.", 403) from None
        except (fb.InvalidIdTokenError, fb.CertificateFetchError, ValueError) as exc:
            log.warning("federated token rejected: %s", type(exc).__name__)
            raise Problem(INVALID, 401) from None
        except Exception as exc:  # network or service failure
            log.error("federated verification failed: %s", type(exc).__name__)
            raise Problem("Firebase could not be reached to verify that sign-in.", 503) from None
        try:
            user = fb.get_user(claims["uid"], app=app)
        except Exception as exc:
            log.error("firebase user lookup failed: %s", type(exc).__name__)
            raise Problem("Firebase could not be reached to verify that sign-in.", 503) from None
        if user.disabled:
            raise Problem("That account is disabled.", 403)
        return claims, user

    async def verify(self, token):
        """Verify an ID token and return the Identity it proves. Raises Problem otherwise."""
        if not isinstance(token, str) or not 20 <= len(token) <= 8192 or not token.isascii():
            raise Problem(INVALID, 400)
        if not self.configured:
            raise Problem("Firebase sign-in is not configured on this server.", 503)
        claims, user = await asyncio.to_thread(self._decode, token)
        return self._identity(claims, user)

    def _identity(self, claims, user):
        firebase = claims.get("firebase") or {}
        provider = firebase.get("sign_in_provider")
        if provider not in KNOWN:
            raise Problem("That sign-in provider is not supported.", 403)
        if not self.provider_enabled(provider):
            raise Problem(f"{label(provider)} sign-in is not enabled on this server.", 403)
        if provider not in IMPLEMENTED:
            raise Problem(self.unsupported(provider), 403)
        identities = firebase.get("identities") or {}
        subjects = identities.get(provider) or []
        subject = str(subjects[0]) if subjects else ""
        if not subject:
            raise Problem(INVALID, 401)
        email = claims.get("email") or ""
        verified = claims.get("email_verified")
        if provider == GOOGLE:
            # Google asserts email_verified for Workspace and Gmail identities. Without it the
            # email is not identity evidence, so refuse rather than trust it.
            if not email or not verified:
                raise Problem(
                    "That Google account has no verified email address, so it cannot be used here.",
                    403,
                )
        elif not email or not verified:  # pragma: no cover - Microsoft is refused earlier
            raise Problem(self.unsupported(provider), 403)
        auth_time = claims.get("auth_time")
        if not isinstance(auth_time, int):
            raise Problem(INVALID, 401)
        age = datetime.now(UTC).timestamp() - auth_time
        if age > self.cfg.federated_max_auth_age_minutes * 60 or age < -300:
            raise Problem("That sign-in is too old. Sign in again.", 401)
        return Identity(
            provider=provider,
            firebase_uid=str(claims["uid"]),
            subject=subject,
            email=email,
            email_verified=verified,
            auth_time=auth_time,
            name=claims.get("name") or getattr(user, "display_name", "") or "",
        )

    def unsupported(self, provider):
        if provider == MICROSOFT:
            return (
                "Microsoft sign-in is not available yet. It needs a single-tenant Microsoft Entra "
                "registration, so use email and password or Google."
            )
        return "That sign-in provider is not supported."


def identities_of(account):
    rows = account.get("identities") or []
    return [row for row in rows if isinstance(row, dict) and row.get("provider") in KNOWN]


def linked(account, provider):
    return next((row for row in identities_of(account) if row.get("provider") == provider), None)


def connected(account, verifier):
    """Connected Accounts view of one account. No tokens, no hashes, no subjects."""
    rows = {row["provider"]: row for row in identities_of(account)}
    status = verifier.status()["providers"]
    return {
        "password": {"linked": bool(account.get("password_hash")), "label": LABELS[PASSWORD]},
        "providers": [
            {
                "provider": provider,
                "key": name,
                "label": KNOWN[provider],
                "linked": provider in rows,
                "email": (rows.get(provider) or {}).get("email"),
                "linked_at": (rows.get(provider) or {}).get("linked_at"),
                **{k: status[name][k] for k in ("available", "configured", "implemented")},
                "unsupported_reason": (
                    verifier.unsupported(provider) if provider not in IMPLEMENTED else None
                ),
            }
            for provider, name in ((GOOGLE, "google"), (MICROSOFT, "microsoft"))
        ],
        "last_login_provider": account.get("last_login_provider"),
        "last_login_at": account.get("last_login_at"),
    }
