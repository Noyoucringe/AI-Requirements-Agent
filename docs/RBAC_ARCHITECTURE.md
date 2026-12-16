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

### One role per account

An account holds one approved role. `Principal.resolve` uses only that role's grants; if the account somehow holds several and none is recorded as primary, a Super User dominates and any other combination resolves to no grants and the state `inconsistent` (fail closed, shown as a problem to an administrator). Roles are assigned only by an administrator through `POST /api/access/accounts/{id}/assign-role`, which cannot assign Super User and is limited to what the actor may delegate. Nobody can assign or change their own role. The designated Super User is bootstrapped server-side; no client code names an email address for authorization.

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
| Reviewer | project | nobody | read and review; decision rights (`actions.approve`, requirement decisions) only when granted explicitly |
| Project Member | project | nobody | read only |

The Organization Super User holds **every registered permission**, administrative and working, so it can do everything every other role can do, in every portfolio and project. The Organization User administers within delegated scope and holds no requirement permissions unless explicitly granted. Every other role's preset is unchanged. Because the Super User may author and decide requirements, there is no separation of duties for that one account; assign an operational role to a different person where independent review matters.

An individual membership may carry `permissions` (extra **content** permissions) and `restricted_permissions` (preset permissions removed). Administrative permissions can never be added to a membership through the API.

## 6. Delegation

Administrative delegation (who may manage whose access) and content operation (who may read, author or decide requirements) are separate authorities. A Super User or an authorized Organization User may hand out a **grantable content permission** without ever exercising it; holding it personally is not required. Everything below is evaluated from **one qualifying membership**.

`rbac/service.check_admin` is one pure function that every grant, change, revoke, restore and removal passes through. In order:

1. The actor must hold the family permission for the target role at the target scope: `organization_users.*` for Super User and Organization User, `portfolio_users.*` for Portfolio Owner and QCoE Leader, `project_users.*` for project roles.
2. **No self-modification.** An actor may not create, change, revoke or remove their own membership.
3. The Organization Super User role is never assignable through the API.
4. The target role must be in the `assignable` set of a **qualifying membership**. A Portfolio Owner cannot assign Organization User or Portfolio Owner.
5. Every explicit permission must be a content permission in the `delegable` set of a qualifying membership.
6. The scope type must be one the role may be held at, and the scope must exist in the organization.

A *qualifying membership* is an active membership that applies at the target scope (the scope itself or one of its ancestors) **and itself holds the family permission** from step 1 (`qualifying_grants`). `assignable_roles` and `delegable_permissions` read only those memberships. Permissions held through one membership are never paired with the delegation capabilities of another, so a Portfolio Owner who also holds a view-only Organization User membership cannot create another Portfolio Owner or hand out approval rights that the portfolio membership alone does not allow (Milestone 1.1; reproduced by `test_delegation_never_pairs_authority_from_one_membership_with_another_s_capabilities`).

Provisional policy, enforced by the registry:

* Portfolio Owners cannot create another Portfolio Owner by default.
* A Reviewer preset contains no decision permission; `actions.approve` and the requirement decision permissions are granted explicitly, within the delegator's `delegable` set. Assigned-review authority is validated again when Milestone 3 adds workflow actions.
* `GET /api/access/roles` marks a role assignable only through the same qualifying membership, so the screen never offers more than the server accepts.

Changes are guarded by the membership's current `status` and `updated_at`, so two administrators racing cannot silently overwrite each other. Every administrative event, allowed or refused, is audited.

## 7. Requirement decisions

Reading, authoring and deciding are separate permissions.

* **Direct decision**: `requirements.approve`, `requirements.reject` or `requirements.request_changes` on the project. No role preset contains them; they come from an explicit grant or from the migration of a legacy project owner.
* **Assigned decision** (Milestone 3): `requirements.review` plus `actions.approve` plus an open workflow action assigned to the caller **for the current version** of the requirement. A decision on a stale version, a duplicate decision, or a decision without an assignment is refused.
* Approved content is immutable. A later change creates a new version that returns to pending review. This is enforced by the existing guarded single-document update and is covered by tests.
* `requirements.request_changes` is registered and migrated for legacy owners, but **deferred**: nothing enforces or consumes it until the review workflow that needs it exists. The decision API accepts only approve and reject.
* Existing limitation, unchanged: a holder of `requirements.delete` (migrated legacy owners, or an explicit grant) can delete a requirement even after approval, and deleting a project deletes its approved requirements with it. Historical behaviour is deliberately not altered here; restricting deletion of approved requirements is a business decision for a later release.
* The decision route first requires `requirements.read` (so an unreadable project is 404), then the specific decision permission (403).

## 8. Project lifecycle

A project is `setup`, `active` or `archived`. New projects start in `setup`. Generating requirements needs an `active` project (409 otherwise), and moving a project between states needs `projects.activate`. Existing projects are `active`. This prevents extraction against a project nobody has confirmed.

Valid moves (`catalog.LIFECYCLE_TRANSITIONS`): `setup` → `active` or `archived`; `active` → `archived`; `archived` → `active`. Nothing returns to `setup`, which is where a project is still being defined; any other move is refused with 409. A portfolio's primary-owner pointer follows its Portfolio Owner membership: revoking or removing that membership, or deactivating the account, clears it, and restoring re-links it only while the portfolio has no owner. Access never comes from the pointer.

## 9. Audit

`audit.record` writes append-only events for access changes, structure changes, project lifecycle changes and denied administrative attempts. Snapshots keep only an allowlist of non-sensitive keys. `audit.read` is checked per scope, and the reader returns only events inside the viewer's reach. The log is append-only in application code; MongoDB does not enforce it (see Limitations).

## 10. Invitations and registration

Granting access to an email with no account creates an **invitation**: a pending row with an expiry (14 days) and no secret. No email is sent.

An invitation is a pre-authorization and is **re-validated from current state** whenever it could take effect (`service.invitation_problem`): the issuer must still be an active account, the role must still exist at that scope type, the scope must still exist in the organization, and the issuer's current memberships must still allow exactly that grant under `check_admin` (assignable role, delegable permissions, qualifying membership). An invitation that fails is marked `invalid` with a reason; it is never marked `redeemed`, and no membership results.

* **Invalidation.** Revoking or removing an issuer's membership, changing its permissions, or deactivating the account re-checks that person's pending invitations at once. Deleting a project invalidates invitations to it. Restoring the issuer does not revive an invitation already marked invalid.
* **Who may redeem.** Only an active account whose address was verified by a linked identity provider (`verified_identity`: `email_verified` plus a linked identity carrying that exact email). The address comes from the server-side account, never from a request. Two paths: first Google registration, and `POST /api/access/invitations/redeem` for an existing signed-in account. A password account an operator typed an address for is not verified by the person and redeems nothing.
* **Allowlist.** Registration still requires `AUTH_GOOGLE_SELF_REGISTRATION_ENABLED`. An invitation lets an address past `AUTH_REGISTRATION_ALLOWLIST` only when the onboarding policy `AUTH_INVITATIONS_BYPASS_ALLOWLIST=true` says so (default off), and only while the invitation is still valid.

An existing account receives a membership immediately instead. Password accounts are created by the operator (`backend.account`).

## 11. RAG and background work

Retrieval receives the caller's authorized project set and filters by `project_id` (and artifact visibility) **before** any similarity search, so a query can never rank, return or cite a chunk from a project the caller cannot read (Milestone 3).

**Minimal mitigation (Milestone 1.1).** Submission authorization alone is not trusted after revocation. The worker's `Jobs.authorize` rebuilds the submitter's principal from current memberships, as a request would, and requires `discovery.generate` on the analysis's project. It runs at three points: before extraction starts, before the paid generation calls begin, and before results are persisted. If access was withdrawn (account deactivated, membership revoked or narrowed, project gone) the analysis fails with a clear message and the usual cleanup, and no requirements are saved.

**Remaining limitation (Milestone 3).** The job still carries only the submitter's account identifier, not a propagated principal. An analysis that has passed its last check finishes, a model call already in flight is not interrupted, and extraction output stored before a late revocation (sources and segments) is cleaned up by the failure path rather than prevented. Principal propagation and a check between generation batches remain Milestone 3 work. Until then the generation workflow should not be treated as revocation-proof inside a single run.

## 12. API surface added

| Route | Guard |
|---|---|
| `GET /api/access/me`, `PUT /api/access/preferences` | signed in |
| `PUT /api/access/workspace`, `GET /api/access/roles`, `GET /api/access/permissions`, `GET /api/access/users` | any membership; results are scope-filtered |
| `POST /api/access/users`, `PUT/DELETE /api/access/memberships/{id}`, `POST …/revoke`, `POST …/restore`, `DELETE /api/access/invitations/{id}` | `check_admin` (family permission, delegation rules) |
| `POST /api/access/invitations/redeem` | signed in; the caller's own verified address only |
| `GET /api/catalog/migration` | `organization.manage_structure` (it names legacy projects across the organization) |
| `POST /api/access/accounts/{id}/deactivate`, `…/activate` | `organization_users.revoke`, `organization_users.restore` |
| `GET /api/access/audit` | `audit.read` within reach |
| `GET /api/organization/structure`, clients, business units | membership; `organization.manage_structure` to change |
| `GET/POST/PUT /api/organization/portfolios`, `POST …/owner` | `portfolios.create`, `portfolios.update`, `portfolios.assign_owner` |
| `POST /api/catalog/projects/{id}/lifecycle` | `projects.activate` |
| `GET/POST /api/catalog/projects/{id}/portfolio-move` and `…/portfolio` | `projects.update` on the project and `projects.create` where it is going (see below) |
| Settings, health and workspace routes | `settings.manage` for changes; any membership to read |
| Existing analysis and requirement routes | `ProjectAccess(permission)` per operation (read, generate, edit, rewrite, reevaluate, delete, decide) |

## 13. Limitations

* The audit log is not database-immutable.
* Invitations are redeemed through Google registration or by an existing account with a verified linked identity, and no email is sent.
* Project counts in catalog listings are aggregate metadata.
* Reviewer and Project Member presets are conservative defaults pending business approval.
* The supported structure is eight roles. QE Lead was retired: a stored QE Lead membership is never dropped silently. `migration.retired_qe_lead_memberships` lists them (read-only) and `migration.convert_qe_lead` converts each to Quality Engineer plus the five explicit permissions QE Lead added (`test_scenarios.review`, `test_cases.review`, `traceability.confirm`, `reports.export`, `actions.review`), so authority is neither lost nor increased. They are deliberately not mapped to Reviewer, which carries `requirements.review` and lacks the traceability and export permissions. Until converted, such a membership grants nothing (unknown roles fail closed) and its role definition is kept. The live database holds no memberships, so none exist there.
* A legacy owner keeps rights over the projects they owned, but can no longer create projects on their own authority.
* A designated Super User holds every permission through its role preset. `--grant-content` is therefore no longer needed; it remains accepted and only records explicit grants that change nothing.
* Background jobs are revalidated at three points but do not carry a propagated principal (section 11).
* Authorization versioning (`authorization_version`) is reserved; because permissions are resolved per request it is not needed for correctness today.

## 14. Route authorization audit

`backend/tests/route_audit.py` walks every registered route, expanding included and nested routers (this FastAPI version wraps them, so `app.routes` alone shows only the routes declared in `main.py`), counts guards declared on the route, its router and at include time, and `test_every_api_route_declares_an_authorization_guard` compares the unguarded set with two documented lists:

* **Public** (the middleware's own allow-list, reachable without a session): `GET /api/health`, `GET /api/auth/session`, `POST /api/auth/login`, `POST /api/auth/federated`.
* **Session only** (a valid session and CSRF token are required, and the handler acts on the caller's own account and sign-in methods only): `GET/POST /api/auth/identities`, `POST /api/auth/identities/{provider}/unlink`, `POST /api/auth/logout`.

A new route outside both lists without a guard fails the test, and `test_the_route_audit_detects_an_unguarded_route` proves the audit reports a stray route on the real application.

## Moving a project between portfolios

`POST /api/catalog/projects/{id}/portfolio` takes `portfolio_id` (null means unassigned) and a required `expected_portfolio_id`, the portfolio the caller last saw the project in. The caller needs `projects.update` where the project is and `projects.create` at the destination; a destination the caller cannot read is refused as invalid without confirming that it exists, a project the caller cannot see is a 404, and moving to unassigned is an organization-level act. The write is one conditional update on the expected portfolio, so two people moving the same project cannot overwrite each other (the loser gets a 409 and nothing changes). Repeating a move that already happened returns `changed: false` and writes no second audit entry. Each real move writes `project.assign_portfolio` with the actor, project, and `before`/`after` portfolio.

A move edits no ownership, requirement, revision, evidence or membership. What it changes is **which portfolio-level memberships apply** to the project, because a portfolio membership reaches every project inside that portfolio: those of the portfolio it leaves stop applying and those of the portfolio it joins start. Memberships granted directly on the project follow it. `GET …/portfolio-move?target=` returns exactly that (people and roles, or only a count when the caller may not read that portfolio's users) without changing anything, and the board shows it in the confirmation dialog.

