# Federated authentication through Firebase

Requirements Studio can accept Google sign-in through Firebase Authentication in addition to its
local email-and-password accounts. This document covers how it works, how to configure it, what it
deliberately does not do, and how to diagnose it.

Microsoft (Entra ID) is **not implemented in this release**. The provider is modelled in
configuration, storage and the interface so that nothing has to be restructured later, but the
server refuses it and the sign-in screen shows it as *Coming soon*. The Microsoft section below
records what a future release will need.

## Security model

Three rules shape the whole design.

1. **Federated sign-in never creates or finds an account.** A verified Google identity grants a
   session only when an operator-created MongoDB account has already linked that exact Firebase
   identity. A matching email address is not a link and never becomes one. There is no automatic
   registration and no account merging.
2. **Linking requires the account password and the same email address.** An identity is attached
   only from the authenticated *Account & Security* screen, after a fresh password confirmation,
   and only when the verified provider address equals the workspace account's own address
   (both normalized to lower case). The address can therefore only *refuse* a link, never create
   one. Enabling a provider in the Firebase console cannot grant anybody access to this
   workspace: the provider still has to be enabled on the server and linked to an account.
3. **The provider is read from the verified token.** `firebase.sign_in_provider` in the decoded
   token decides which provider signed in. No request field influences it, and only `google.com`
   and `microsoft.com` are recognized at all.

Every successful method — password or federated — ends in the same session issuance: a random
token in an HttpOnly, SameSite=Strict cookie, stored in MongoDB as a SHA-256 digest with an
expiry, paired with a CSRF token held in browser memory only. Federated sign-in grants no extra
privilege and no longer session.

## Request flow

1. The browser loads the Firebase web SDK on demand and runs `signInWithPopup` with
   `GoogleAuthProvider`. Persistence is **in-memory**, so no Firebase credential survives a
   reload; the QCOE cookie is the only thing that keeps a user signed in. The Firebase session is
   signed out again as soon as the ID token has been read.
2. The browser posts `{"id_token": "…"}` to `POST /api/auth/federated`. The token is never written
   to `localStorage`, `sessionStorage`, a cookie or a URL.
3. The server verifies the token with the Firebase Admin SDK: signature against Google's public
   keys, audience equal to the configured project, issuer, expiry, revocation (`check_revoked`)
   and the Firebase user's disabled state. It then checks the provider, the Google subject, a
   verified email address and the token's `auth_time` freshness
   (`FEDERATED_MAX_AUTH_AGE_MINUTES`, with 5 minutes of negative clock skew allowed).
4. The server looks up `accounts.identities.key` for `google.com:<firebase_uid>`. Without a match
   it answers 403 and tells the user to sign in with a password and link the provider. With a
   match it then confirms the **whole stored binding** — provider, key, Firebase UID and the
   provider's own subject — so a reused UID or a row rewritten outside the linking route cannot
   authorize a different identity than the one the account owner linked. Only then is the
   ordinary session issued.

Rejected tokens and rejected identities both count against a bounded per-client throttle, so
guessing is limited the same way password sign-ins are. A **503 is excluded**: Firebase being
unreachable or unconfigured is not the caller's failed attempt, and counting it would let an
outage lock the workspace out of its own federated sign-in. The answers are sanitized: no token
material, claim dump, Firebase project detail or exception text reaches the browser or the logs.
Logs record exception **type names** only.

### Session authorization and unlinking

A federated session is authorized on **every request**, not only when it is issued: `current()`
confirms that the issuing provider is still linked to the account, and deletes the session row
when it is not. Session issuance also re-confirms the exact identity after the session row
exists, and removes it again if the identity disappeared in between. Together these close the
race between a sign-in and a concurrent unlink from both sides — an unlinked identity can
neither keep a Google-origin session nor obtain one by slipping past the unlink's session sweep.
Password sessions are never revalidated this way, so unlinking a provider cannot disturb them.

## Account storage

Accounts gained three additive fields in schema version 3 (see
[DATABASE_SCHEMA.md](DATABASE_SCHEMA.md)):

| Field | Meaning |
| --- | --- |
| `identities` | At most 8 entries, at most one per provider. Each has `provider`, `key` (`<provider>:<firebase_uid>`), `firebase_uid`, `subject`, `email` and `linked_at`. |
| `last_login_provider` | `password`, `google.com` or `microsoft.com`. |
| `last_login_at` | When that sign-in happened. |

`auth_sessions` also records the `provider` that issued each session.

A unique partial index, `accounts.identity_key_unique` on `identities.key`, makes one Firebase
identity usable by exactly one account. Linking refuses with 409 if the identity already belongs
to another account, so an identity is never silently reassigned. If two links of the same identity
race past that check, the unique index decides and the loser's duplicate-key error becomes the
same controlled 409 rather than a server error. The integrity checker reports
shared identities, duplicate providers on one account and malformed or unsupported entries.

The migration is idempotent and additive: it sets `identities: []` and `provider: "password"`
where those fields are missing and touches nothing else. **No reset is required or performed.**

## Linking, unlinking and recovery

*Account & Security*, reachable from the profile menu, shows every sign-in method for the signed-in
account: email and password, Google and Microsoft, each with its linked state, the linked email
address, the link date and the last successful sign-in method.

- **Link** asks for the account password, then opens the provider popup and sends the verified
  token with the password. The password is confirmed server-side with the same throttle as a
  sign-in.
- **Unlink** asks for the account password and then deletes every session that provider issued —
  including the caller's own, if they signed in with it. Password sign-in is never affected, and
  password-issued sessions survive.
- **Recovery.** Password sign-in always works, so losing access to a Google account never locks
  anybody out of the workspace. Conversely, a lost workspace password is reset only by an
  operator with `python -m backend.account`; a linked Google identity does not reset it.
- **`auth/account-exists-with-different-credential`** is never resolved by merging. The client
  tells the user to sign in with the original method and add the new one from *Account &
  Security*.

## Configuration

### Firebase project

1. Create (or reuse) one Firebase project. Everything here uses a single project: one web app
   configuration in the browser and one service account on the server.
2. **Authentication → Sign-in method → Google**: enable it, and set the project support email.
3. **Authentication → Settings → Authorized domains**: add the host the interface is served from
   (`localhost` for local use). Firebase rejects popups from any other origin.
4. **Project settings → Service accounts → Generate new private key**. The credential's own
   project must equal `FIREBASE_PROJECT_ID`; a key from another project is refused at startup of
   the verifier with a sanitized 503, because it would otherwise verify the wrong audience.
   Save the JSON **outside this repository** — for example `E:/QCOE-Secrets/firebase-admin.json`. It is a full
   administrative credential for the project; never commit it, print it or paste it into chat.
5. **Project settings → Your apps → Web app**: copy the public web configuration into
   `frontend/.env.local` (git-ignored). These values are identifiers, not secrets, and are
   embedded in the bundle by design.

### Server variables (root `.env`, git-ignored)

```ini
FIREBASE_AUTH_ENABLED=true
FIREBASE_GOOGLE_ENABLED=true
FIREBASE_MICROSOFT_ENABLED=false
FIREBASE_PROJECT_ID=your-firebase-project-id
GOOGLE_APPLICATION_CREDENTIALS=E:/QCOE-Secrets/firebase-admin.json
MICROSOFT_TENANT_ID=
FEDERATED_MAX_AUTH_AGE_MINUTES=10
```

`FIREBASE_AUTH_ENABLED` defaults to `false`, so federated sign-in is off until an operator turns
it on deliberately. A provider is offered only when the feature is enabled, the project id is
set, the credentials file exists, that provider is enabled and this release implements it. Any
missing piece leaves the button disabled rather than failing at the popup.

### Client variables (`frontend/.env.local`, git-ignored)

```ini
VITE_FIREBASE_API_KEY=…
VITE_FIREBASE_AUTH_DOMAIN=your-project.firebaseapp.com
VITE_FIREBASE_PROJECT_ID=your-firebase-project-id
VITE_FIREBASE_STORAGE_BUCKET=your-project.firebasestorage.app
VITE_FIREBASE_MESSAGING_SENDER_ID=…
VITE_FIREBASE_APP_ID=…
VITE_MICROSOFT_TENANT_ID=
```

The client and the server must name the same project: the Admin SDK checks the token's audience
against `FIREBASE_PROJECT_ID`, so a mismatch is rejected as an invalid sign-in.

### Provider brand marks

Google requires its own official mark on a "Sign in with Google" button, and those files are not
redistributed here. Drop `google.svg` (and later `microsoft.svg`) into `frontend/public/brand/`,
which is git-ignored, to show them; until then the button carries a plain monogram and its label.

## Microsoft (not implemented)

A future release needs all of the following before `FIREBASE_MICROSOFT_ENABLED` can mean anything:

1. **Microsoft Entra ID app registration**, configured as **single-tenant** so only the company
   directory can sign in. Record the tenant id in `MICROSOFT_TENANT_ID` and
   `VITE_MICROSOFT_TENANT_ID`; the client passes it as the popup's `tenant` parameter, which is a
   hint only — the server remains the security boundary.
2. **Redirect URI** `https://<your-project>.firebaseapp.com/__/auth/handler` in the registration.
3. **Client secret** in the registration, copied into Firebase's Microsoft provider configuration.
   Entra secrets expire; note the expiry, rotate before it, and update Firebase at the same time.
   The secret lives in Firebase and Entra only — never in this repository or in `.env`.
4. **Firebase → Sign-in method → Microsoft**: enable it with the application (client) id and the
   secret.
5. **Claim semantics.** Microsoft tokens do not guarantee a verified email address the way Google
   does, so the verifier needs an explicit decision about what counts as identity evidence
   (`oid`/`tid` rather than email). Until that decision is made the server refuses the provider
   even when it is enabled, which is covered by a test.

## Testing

`backend/tests/test_federated.py` replaces only the blocking Firebase decode step, so the real
claim checks, provider gating, storage, uniqueness and session rules all run. **No test contacts
Firebase or uses a real service-account key**; the fixture writes an empty placeholder file purely
so the "credentials present" check passes. Covered: provider advertisement, unlinked identities
getting nothing, matching emails linking nothing, password-confirmed linking, duplicate links,
cross-account reassignment, unlinking and session invalidation, unsupported and unknown providers,
unverified emails, missing subjects, stale and future `auth_time`, malformed tokens that never
reach Firebase, throttling, a disabled provider keeping an existing link unusable, and password
sign-in continuing to work with Firebase switched off entirely.

The hardening cases added afterwards cover: linking refused when the provider address differs,
the address comparison ignoring case and surrounding spaces, sign-in refused when the subject
no longer matches or the stored row was rewritten, a Google session dying the moment its
identity is unlinked, a session issued during a concurrent unlink being rolled back, password
sessions never being revalidated against identities, rejected tokens consuming the throttle, a
Firebase outage **not** consuming it, a raced duplicate link answering 409, and a
service-account credential from another project being refused.

`frontend/src/federated.test.tsx` mocks the Firebase module and covers the Google button's
availability gating, the token exchange, silent popup cancellation, sanitized refusals and the
*Account & Security* link and unlink flows.

Live end-to-end verification needs an operator's browser and a real Google account; it cannot be
automated here.

## Using a forwarded HTTPS address for a demonstration

Firebase refuses sign-in from a domain it does not know. Before a colleague signs in through the forwarded address, add its **hostname only** (for example `abc123-5173.inc1.devtunnels.ms`, no `https://`, no path, no wildcard) in Firebase Console, Authentication, Settings, Authorized domains. Keep `localhost`. Remove the hostname when the demonstration ends. The service-account credential stays in the root `.env` or the server environment, never in the repository and never in the client. See [DEMO_OPERATIONS.md](DEMO_OPERATIONS.md).

## Troubleshooting

| Symptom | Cause |
| --- | --- |
| Google button disabled with *Coming soon* | The server reports the provider unavailable, or `frontend/.env.local` is missing. Check `GET /api/auth/session` → `federated.providers.google`. |
| "Firebase sign-in is not configured on this server." | `FIREBASE_AUTH_ENABLED` is false, `FIREBASE_PROJECT_ID` is empty, or the credentials file is missing at `GOOGLE_APPLICATION_CREDENTIALS`. |
| "No workspace account has linked this Google identity." | Expected. Sign in with the password and link it in *Account & Security*. |
| "That sign-in could not be verified." | Invalid token, or the client and server name different Firebase projects. |
| "That sign-in is too old. Sign in again." | `auth_time` is older than `FEDERATED_MAX_AUTH_AGE_MINUTES`, or the machine clock is skewed. |
| "This address is not an authorized Firebase sign-in domain." | Add the serving host under Authentication → Settings → Authorized domains. |
| "Your browser blocked the sign-in window." | Popup blocker. Allow pop-ups for the serving host. |
| "That Google account has no verified email address…" | The Google identity carries no verified email, so it is not accepted as identity evidence. |
| "That Google identity is already linked to another workspace account." | Expected. Unlink it there first; identities are never reassigned automatically. |
| "That Google account signs in as a different email address than this workspace account." | Linking requires the provider account to use the workspace account's own address. |
| "This account cannot sign in with that provider…" | The stored binding no longer matches the verified identity, or it was unlinked during the sign-in. Link it again from *Account & Security*. |
| "…the service-account credentials belong to a different project." | `GOOGLE_APPLICATION_CREDENTIALS` is a key for another Firebase project than `FIREBASE_PROJECT_ID`. |

## Boundaries

- Loopback HTTP only. The session cookie is not marked Secure; put the service behind HTTPS
  before any network exposure.
- No registration, no password reset, no roles, no multi-tenancy, no SAML.
- One Firebase project, one Admin app, one web app configuration.
- Service-account credentials, client secrets and ID tokens are never logged, returned by an API
  or written to browser storage, and the files holding them stay out of version control.

## Self-registration and account types

Self-registration is **off by default**. With `AUTH_GOOGLE_SELF_REGISTRATION_ENABLED=false` an
unknown verified identity is refused exactly as in earlier releases.

```ini
AUTH_GOOGLE_SELF_REGISTRATION_ENABLED=false
AUTH_REGISTRATION_ALLOWLIST=
AUTH_MIGRATION_OWNER_EMAIL=
```

`AUTH_INVITATIONS_BYPASS_ALLOWLIST` (default `false`) is the onboarding policy for invitations: only when it is `true` does a still-valid invitation let an address register although the allowlist excludes it. A valid invitation is one whose issuer is still active and still authorized for exactly that grant.

`AUTH_REGISTRATION_ALLOWLIST` is an optional comma-separated list of addresses or domains for
controlled internal testing; empty means no allowlist. Registration is **not** restricted to any
one company domain, so Gmail and Google Workspace accounts both work when policy allows them.
Public-facing registration should stay disabled until the company authorizes it.

When it is on, a verified Google identity that no account has linked creates a new account. The
server decides everything from the verified token — the request carries no email, name or role:

| Field | Value |
| --- | --- |
| `_id` | the verified, normalized Google address |
| `account_id` | a fresh stable identifier used for project ownership |
| `role` | `member` — never `administrator` |
| `registration_method` | `google.com` |
| `password_hash` | **absent**, not a fabricated or dummy hash |
| `identities` | the one verified identity |

The new account starts with zero projects, analyses, requirements and approvals, and receives
the ordinary QCOE session. Signing in again with the same identity authenticates that account;
no second account is ever created. Concurrent registrations of one identity or address are
decided by the unique indexes, and the loser uses what the winner created.

**An existing address is never taken over.** If the verified Google address already belongs to a
workspace account that has not linked the identity, registration answers 409 and tells the
owner to sign in with their password and link it from *Account & Security*. Matching addresses
still merge nothing.

**Google-only accounts.** Password sign-in refuses an account without a hash on exactly the same
path, with the same work and the same message as an unknown address, so nothing is revealed.
*Account & Security* reports the real method, never asks for a password that does not exist, and
refuses to unlink the only remaining way in.

## Private project ownership

Every project records `owner_account_id` from the authenticated session. A member reaches only
their own projects; an administrator keeps the whole workspace. The check lives in the server
queries that resolve a project, so a member who edits a project, analysis, requirement, feature,
release, evidence, history, decision, rewrite, reevaluation or deletion identifier in a request
simply gets 404. Shared provider configuration and the connection test are administrator-only,
refused before the request body is even parsed.

Sessions are bound to the account's status and, for federated sessions, to the current linking
generation, so suspending an account or unlinking a provider ends its sessions at once.

### Still to do before unrestricted registration

Per-account inference and upload quotas are **not** implemented. Define and enforce them before
registration is opened beyond controlled internal testing.
