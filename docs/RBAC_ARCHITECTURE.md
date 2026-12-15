# Role-based access architecture

How Requirements Studio decides who may do what. The roles and their reasons are in [ROLE_WORKFLOW_SPECIFICATION.md](ROLE_WORKFLOW_SPECIFICATION.md); the exact permissions are in the generated [ROLE_PERMISSION_MATRIX.md](ROLE_PERMISSION_MATRIX.md); the collections are in [DATABASE_SCHEMA.md](DATABASE_SCHEMA.md#schema-v8--role-based-access-organization-structure-and-audit).

## 1. Model

```text
identity ─► active account ─► active membership(s) ─► role ─► effective permission ─► resource scope
```

A request is allowed only if **every** link holds. The code lives in `backend/app/rbac/` (the model) and `backend/app/access.py` (the request guards).

| Part | Where | Notes |
|---|---|---|
| Permission registry | `rbac/permissions.py` | 73 permissions: 34 administrative, 39 content. A permission that is not registered does not exist |
| Roles and presets | `rbac/permissions.py` | Nine roles. A preset is what a role grants at one scope type |
| Principal | `rbac/principal.py` | The caller's active memberships, resolved on every request |
| Guards | `access.py` | `Authorize`, `ProjectAccess`, `authorize_project` |
| Administration | `rbac/service.py` | Grant, change, revoke, restore, remove, invitations, delegation rules |
| Audit | `rbac/audit.py` | Append-only event writer and the scope-filtered reader |
| Mapping | `rbac/migration.py`, `backend/migrate_rbac.py` | Existing accounts to memberships |

## 2. Fail closed

* A request with no principal is **401**. There is no code path in which a missing caller is treated as an administrator. The old module-level "administrator unless a caller is set" default no longer exists.
* A route without a guard fails a test (`test_every_api_route_declares_an_authorization_guard`), so a new endpoint cannot be added open by accident.
* An unknown role, scope type or permission grants nothing. The registry is checked when the module is imported.
* When authentication is switched off for local development (`AUTH_REQUIRED=false`), the server creates an explicit `Principal.local_operator` holding every permission. It is made by the server, never inferred from the absence of a caller, and it is never available when authentication is required.

## 3. Authentication to principal

1. The middleware validates the session cookie and CSRF token (unchanged) and loads the account.
2. An account that is not `active` is refused (401).
3. `rbac.resolve` reads the account's `active` and `current` memberships in the organization, drops any whose role or scope type is unknown, and builds a `Principal`.
4. The principal is placed on the request. Handlers read it from there and never from a header, cookie, query or body.
5. `GET /api/access/me` returns the caller's memberships, personas, per-scope permissions (`capabilities`), preferences and whether access is pending or the mapping is required. The client renders from this and nothing else.

Because the principal is rebuilt from the database on every request, **revoking a membership or deactivating an account takes effect on the next request, even with an open session**. There is no cached role to expire.

A person with no membership (a new Google registrant, or a legacy account before the mapping) is signed in with `pending_access: true`. They can reach only their own profile and sign-out; every resource route returns an empty list, 403 or 404.

## 4. Scope and inheritance

The scope chain is project → portfolio → organization. `ResourceScope(organization_id, portfolio_id, project_id)` names where a resource sits, and `principal.allows(permission, scope)` is true only if the caller holds the permission through a membership at that resource **or at one of its ancestors**. Memberships at a descendant, a sibling or another branch never apply.

* A project's `portfolio_id` is read from the database, not the request, when its scope is built.
* A project with no portfolio (a legacy project) sits directly under the organization, so only organization-scope memberships reach it.
* Listings are filtered with `principal.project_query(permission)`, so the database returns only reachable rows, and counts are computed over the same query.

**Not found versus forbidden.** If the caller cannot read a project, every route on it answers 404 "Project was not found", so identifiers cannot be probed. If they can read it but lack the permission for the action, the answer is 403. Administration routes follow the same rule: a scope the caller cannot see is 404, a visible scope with insufficient authority is 403 (or 404 where seeing the scope itself needs the missing permission; both refuse and neither confirms existence).

## 5. Roles and presets

| Role | Held at | Administers | Content by default |
|---|---|---|---|
| Organization Super User | organization | everyone below, except another Super User | none (administration only) |
| Organization User | organization (view only), portfolio, project | portfolio owners, QCoE leaders and project roles inside assigned scope | none |
| Portfolio Owner | portfolio | QCoE leaders and project roles in its portfolio | review and approve assigned actions, read |
| QCoE Leader | project | nobody | read and review |
| Business Analyst | project | nobody | discovery, requirement authoring |
| Quality Engineer | project | nobody | test design |
| QE Lead | project | nobody | test design and review |
| Reviewer | project | nobody | review and assigned approvals |
| Project Member | project | nobody | read only |

The Super User and Organization User administer; they hold no requirement permissions unless explicitly granted. This is deliberate: administering people and deciding requirements are different authorities.

An individual membership may carry `permissions` (extra **content** permissions) and `restricted_permissions` (preset permissions removed). Administrative permissions can never be added to a membership through the API.

## 6. Delegation

`rbac/service.check_admin` is one pure function that every grant, change, revoke, restore and removal passes through. In order:

1. The actor must hold the family permission for the target role at the target scope: `organization_users.*` for Super User and Organization User, `portfolio_users.*` for Portfolio Owner and QCoE Leader, `project_users.*` for project roles.
2. **No self-modification.** An actor may not create, change, revoke or remove their own membership.
3. The Organization Super User role is never assignable through the API.
4. The target role must be in the actor's `assignable` set. A Portfolio Owner cannot assign Organization User or Portfolio Owner.
5. Every explicit permission must be in the actor's `delegable` set, and be a content permission. Nobody can hand out more than they may delegate, and nobody delegates what they do not hold.
6. The scope type must be one the role may be held at, and the scope must exist in the organization.

Changes are guarded by the membership's current `status` and `updated_at`, so two administrators racing cannot silently overwrite each other. Every administrative event, allowed or refused, is audited.

## 7. Requirement decisions

Reading, authoring and deciding are separate permissions.

* **Direct decision**: `requirements.approve`, `requirements.reject` or `requirements.request_changes` on the project. No role preset contains them; they come from an explicit grant or from the migration of a legacy project owner.
* **Assigned decision** (Milestone 3): `requirements.review` plus `actions.approve` plus an open workflow action assigned to the caller **for the current version** of the requirement. A decision on a stale version, a duplicate decision, or a decision without an assignment is refused.
* Approved content is immutable. A later change creates a new version that returns to pending review. This is enforced by the existing guarded single-document update and is covered by tests.
* The decision route first requires `requirements.read` (so an unreadable project is 404), then the specific decision permission (403).

## 8. Project lifecycle

A project is `setup`, `active` or `archived`. New projects start in `setup`. Generating requirements needs an `active` project (409 otherwise), and moving a project between states needs `projects.activate`. Existing projects are `active`. This prevents extraction against a project nobody has confirmed.

## 9. Audit

`audit.record` writes append-only events for access changes, structure changes, project lifecycle changes and denied administrative attempts. Snapshots keep only an allowlist of non-sensitive keys. `audit.read` is checked per scope, and the reader returns only events inside the viewer's reach. The log is append-only in application code; MongoDB does not enforce it (see Limitations).

## 10. Invitations and registration

Granting access to an email with no account creates an **invitation**: a pending row with an expiry (14 days) and no secret. No email is sent. When that person signs in with Google and registers (self-registration must be enabled), the verified email is matched, and the memberships are created and audited. A live invitation also lets the address through the registration allowlist. An existing account receives the membership immediately. Password accounts are created by the operator (`backend.account`).

## 11. RAG and background work (Milestone 3)

Retrieval will receive the caller's authorized project set and filter by `project_id` (and artifact visibility) **before** any similarity search, so a query can never rank, return or cite a chunk from a project the caller cannot read. Background analysis jobs carry the submitting principal's trusted context and revalidate it before the queue runs and again before results are written, so revoked access stops a queued job. Until then, retrieval is already scoped by the project the analysis belongs to, and the analysis route requires `discovery.generate` on that project.

## 12. API surface added

| Route | Guard |
|---|---|
| `GET /api/access/me`, `PUT /api/access/preferences` | signed in |
| `PUT /api/access/workspace`, `GET /api/access/roles`, `GET /api/access/permissions`, `GET /api/access/users` | any membership; results are scope-filtered |
| `POST /api/access/users`, `PUT/DELETE /api/access/memberships/{id}`, `POST …/revoke`, `POST …/restore`, `DELETE /api/access/invitations/{id}` | `check_admin` (family permission, delegation rules) |
| `POST /api/access/accounts/{id}/deactivate`, `…/activate` | `organization_users.revoke`, `organization_users.restore` |
| `GET /api/access/audit` | `audit.read` within reach |
| `GET /api/organization/structure`, clients, business units | membership; `organization.manage_structure` to change |
| `GET/POST/PUT /api/organization/portfolios`, `POST …/owner` | `portfolios.create`, `portfolios.update`, `portfolios.assign_owner` |
| `POST /api/catalog/projects/{id}/lifecycle`, `…/portfolio` | `projects.activate`, `projects.update` |
| Settings, health and workspace routes | `settings.manage` for changes; any membership to read |
| Existing analysis and requirement routes | `ProjectAccess(permission)` per operation (read, generate, edit, rewrite, reevaluate, delete, decide) |

## 13. Limitations

* The audit log is not database-immutable.
* Invitations are redeemed only through Google self-registration, and no email is sent.
* Project counts in catalog listings are aggregate metadata.
* QE Lead, Reviewer and Project Member presets are conservative defaults pending business approval.
* A legacy member keeps rights over the projects they owned, but can no longer create projects on their own authority.
* Authorization versioning (`authorization_version`) is reserved; because permissions are resolved per request it is not needed for correctness today.
