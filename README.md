# Requirements Studio

A local requirements engineering workspace. It collects mixed sources (text, voice, Word, Excel, video), grounds requirements in quoted evidence, records human review, and now controls **who may see and do what** through an organization, portfolio and project hierarchy with role-based access.

React, TypeScript, Vite and Tailwind provide the interface. FastAPI, native MongoDB and local document and speech processors run on Windows, on loopback only.

## Status

| Area | State |
|---|---|
| Requirement generation, evidence checks, review, quality assessment, retrieval | Working |
| Sign-in (password and Google through Firebase), sessions, CSRF | Working |
| [Functional testing](docs/FUNCTIONAL_TESTING.md) | Six registered regression scenarios and opt-in [autonomous testing](docs/AUTONOMOUS_TESTING.md) with synthetic accounts. Authorized [testing environments](docs/TESTING_ENVIRONMENTS.md) of other applications, device profiles (browser emulation), approved smoke suites, defect review and consolidated PDF and Excel reports; see the [presentation walkthrough](docs/PRESENTATION_WALKTHROUGH.md). Verified using a mock model and loopback fixture applications; no hosted model was measured. |
| Role-based access control: permissions, memberships, delegation, audit, migration | **Milestone 1 implemented** (schema v8) |
| Role-specific navigation, user management, dashboards | Milestone 2 (not yet) |
| Discovery & Intake integration, Requirements Register, review assignments, governed approvals, RAG authorization | Milestone 3 (not yet) |
| Test design, coverage, traceability, quality snapshot, Ask Your Project, reports, integrations | Later increments. Nothing depends on them |

See [implementation status](docs/IMPLEMENTATION_STATUS.md) for what was verified and what was not.

## Start on Windows

Use Python 3.13, Node.js 22.18 or compatible, npm, a running native MongoDB service, FFmpeg and FFprobe, and a cached Faster Whisper Small model.

```powershell
Set-Location E:\AI-Requirements-Agent
powershell -ExecutionPolicy Bypass -File .\scripts\setup.ps1
notepad .env
```

`.env` is private and ignored by git. Set the provider credential there or in the server environment, never in the browser or in a request. See [.env.example](.env.example) for every setting and its default.

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\backend.ps1
```

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\frontend.ps1
```

Open the [local workspace](http://127.0.0.1:5173) or the [API documentation](http://127.0.0.1:8000/docs).

## Access control

Access is stored as **memberships**: one account, one scope (organization, portfolio or project) and one role. The server resolves them on every request, so removing a membership ends access immediately, even in an open session. Nothing is decided by the browser.

| Role | Held at | Purpose |
|---|---|---|
| Organization Super User | organization | Organization-wide administration. Created only from the server |
| Organization User | organization, portfolio, project | Administers portfolio and project users in the scope it is given |
| Portfolio Owner | portfolio | Manages one portfolio and its people |
| QCoE Leader | project | Reviews quality and requirements; administers nobody |
| Business Analyst, Quality Engineer, Reviewer, Project Member | project | Work inside assigned projects |

The enforced permissions are in the generated [permission matrix](docs/ROLE_PERMISSION_MATRIX.md). The reasoning is in [role workflow specification](docs/ROLE_WORKFLOW_SPECIFICATION.md) and [RBAC architecture](docs/RBAC_ARCHITECTURE.md).

### First Super User and existing workspaces

On a **new** database, create the account and make it the Super User:

```powershell
.\.venv\Scripts\python.exe -m backend.account --email you@company.com --name "Your Name" --super-user
```

An **existing** workspace keeps working but its accounts have no access until you run the explicit mapping. Take a backup, read the dry run, then apply:

```powershell
.\.venv\Scripts\python.exe -m backend.migrate_rbac --super-user you@company.com
```

```powershell
.\.venv\Scripts\python.exe -m backend.migrate_rbac --apply --confirm requirements_agent --backup-dir E:\QCOE-Backups --super-user you@company.com
```

Details, including what each existing account becomes, are in [database operations](docs/DATABASE_OPERATIONS.md#role-based-access-migration).

## Sign-in and sessions

Sign-in is enforced on the server. Passwords are scrypt hashes verified in constant time. A session is a random token in an HttpOnly, SameSite=Strict cookie, stored only as a digest with an expiry, and state-changing requests carry the session's CSRF token. Failed sign-ins are throttled. Google sign-in works through Firebase for accounts that link it, and optional self-registration creates an account with **no access** until someone grants it. See [Firebase authentication](docs/FIREBASE_AUTHENTICATION.md).

## Generate and review

1. Pick a project, feature and release. A project must be **active**; new projects start in setup and are activated by someone authorized.
2. Add sources in any combination, or record with the browser microphone, and generate. The processing panel reports the stages the server reports.
3. Review each requirement's description, criteria, quoted evidence, alignment score, assumptions and questions. Approve, reject, rewrite or reevaluate according to your permissions. Approved requirements are frozen; changing one creates a new version that returns to review.

Documents and media are parsed locally. **Cloud inference sends extracted text and rewrite inputs to the configured provider. Use synthetic data until company authorization covers the content.**

## Repository

```text
frontend/src/              React interface and the typed API boundary (api.ts)
backend/app/main.py        REST API, ingestion, limits and lifecycle
backend/app/access.py      Request guards: Authorize, ProjectAccess
backend/app/rbac/          Permission registry, roles, principal, delegation, audit, migration
backend/app/routers/       Access and organization-structure routes
backend/app/auth.py        Sessions, password and Google sign-in
backend/app/catalog.py     Projects, features, releases, lifecycle
backend/app/schema.py      Validators, indexes, version, startup initialization
backend/migrate_rbac.py    Explicit, idempotent mapping of existing accounts to memberships
backend/rbac_matrix.py     Generates docs/ROLE_PERMISSION_MATRIX.md from the registry
backend/reset_workspace.py Operator backup, restore and reset (dry run by default)
backend/tests/             Backend tests, including the RBAC suites
docs/                      Status, schema, operations, RBAC and workflow documents
```

Prompt templates are in `backend/app/prompts`. The provider implements the OpenAI-compatible protocol, and Pydantic validates its output. Decisions and revision snapshots use atomic single-document updates guarded by version, sequence and expected status.

## Verify

```powershell
powershell -ExecutionPolicy Bypass -File .\scripts\check.ps1
```

This runs frontend lint, TypeScript, Vitest and the production build, then dependency checks, Ruff and pytest, including a browser test in Edge against a disposable database. Tests create `requirements_studio_test_` databases and remove only their own. Focused runs:

```powershell
.\.venv\Scripts\python.exe -m pytest backend/tests/test_rbac.py backend/tests/test_rbac_migration.py backend/tests/test_rbac_docs.py -q
```

```powershell
.\.venv\Scripts\python.exe -m backend.rbac_matrix --check
```

MongoDB needs free disk space (it refuses writes under about 500 MB on its volume).

## Limits

A single-user-scale, loopback-only application. Defaults allow ten files, 100 MiB per file and 250 MiB per analysis. Model output requires human review. The audit log is append-only in the application but not database-immutable. Invitations for people without an account are redeemed only through Google self-registration, and no email is sent. See [implementation status](docs/IMPLEMENTATION_STATUS.md) for the full list.

The internal role prototype and any confidential company material are kept outside this repository.
