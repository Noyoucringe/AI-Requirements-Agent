# Requirements Studio database schema

Phase 3 adds optional prompt provenance to `llm_requests`: `prompt_id`, `prompt_version`, `prompt_hash`, `output_schema`, `output_mode`, `temperature`, `max_output_tokens` and `validation_failures`. Completed sessions have a `prompt_versions` map for the original analysis. Historical documents remain readable without these fields. This additive change uses schema v6 and requires no backfill.

Schema version 9 (role-based access and test design, see the last two sections). Defined in `backend/app/schema.py`, initialized on every startup, checked by `python -m backend.check_database`.

The database is a single native MongoDB instance on loopback. No replica set or multi-document transactions are used, so every state change that must be atomic is a single-document update.

## Entity relationships

```mermaid
erDiagram
    organizations ||--o{ accounts : "owns"
    organizations ||--o{ projects : "owns"
    accounts ||--o{ auth_sessions : "signs in with"
    projects ||--o{ features : "has"
    projects ||--o{ releases : "has"
    projects ||--o{ analysis_sessions : "scopes"
    features ||--o{ analysis_sessions : "scopes"
    releases ||--o{ analysis_sessions : "scopes"
    analysis_sessions ||--o{ sources : "contains"
    sources ||--o{ source_segments : "split into"
    analysis_sessions ||--o{ requirements : "produces"
    source_segments ||--o{ requirements : "cited as evidence"
    requirements ||--o{ requirement_revisions : "history"
    analysis_sessions ||--o{ llm_requests : "consumed"
    requirements ||--o{ llm_requests : "rewrite, reevaluation"
```

### Cardinality and ownership rules

| Relationship | Rule | Enforced by |
| --- | --- | --- |
| Organization → projects | Exactly one active organization; every project belongs to it | `catalog.save` assigns `organization_id` on the server; requests carrying it are rejected (strict models) |
| Project → features, releases | Independent children; names unique within the project | `project_name_unique` index; parent checked on create |
| Project + feature + release → analysis | Feature and release must belong to the selected project | `catalog.validate` on every submission |
| Feature × release | Many-to-many through analyses: a feature may be analyzed in several releases | No constraint needed |
| Analysis → sources → segments | A source references its analysis; a segment references its source and the same analysis | Written together by the worker; integrity check |
| Analysis → requirements | Requirements copy the analysis context and organization; evidence must cite segments of the same analysis | `Store.add`, quotation verification in `ai.py`; integrity check |
| Requirement → revisions | One revision per sequence number | `requirement_sequence_unique` index |

MongoDB validators do not enforce references between collections. `backend/app/integrity.py` reports violations instead.

Identifiers are immutable strings: `ORG-`, `PROJECT-`, `FEATURE-`, `RELEASE-`, `SESSION-`, `SOURCE-` followed by 32 hex digits. A segment is `<source_id>.<n>`. A requirement is `REQ-` followed by at least six digits, taken from an atomic counter. All timestamps are UTC BSON dates.

## Project isolation

Each project is a separate requirements workspace inside the one organization. The collections are shared, but every query is scoped by ownership fields. No collection is created per project.

- **Every requirement and analysis endpoint takes a project.**
  - Endpoints: `GET /api/requirements`, `GET /api/analyses`, `GET` and `DELETE /api/analyses/{id}`, and every `/api/requirements/{id}` route (detail, history, decision, proposal, revision, reevaluation, deletion). Catalog records are managed through `/api/catalog/{kind}/{id}`; `DELETE` requires the owning project's exact name and cascades to the analyses and requirements beneath the record.
  - A missing `project_id` is rejected with 422; a project outside the organization returns 404.
- **Filters must belong to the project.** A feature or release from another project returns 422. An analysis session from another project returns 404.
- **Records outside the project can't be reached.** A requirement or analysis of another project returns 404 and is never read, changed or deleted.
- **Evidence for reevaluation** is read only from source segments of the requirement's own analysis.
- **Inherited context.** Generated requirements copy organization, project, feature and release from the server-validated analysis, never from the client. Extraction, consolidation and evaluation run within one analysis, so requirements are never combined across analyses or projects.
- **Organization-wide totals** come only from `GET /api/catalog/projects`. It returns aggregated counts per project, never requirement content.
- **Frontend.**
  - The shell holds one active project. Review, Approved, Analysis History, AI-Assisted Setup and the requirement drawers all use it, and their project picker has no "All projects" choice.
  - Without a project, these pages ask for one and send no requirement or analysis request.
  - Switching projects remounts Review and History, which clears the selected analysis, requirement, filters and detail panels. A response for the previous project is discarded.
  - A running analysis keeps polling its own project. Generate keeps unsent sources and an active recording.

## Collection dictionary

Required fields are marked with an asterisk (\*) and are validated by MongoDB `$jsonSchema` at the `moderate` level: new documents and updates to valid documents are checked. Documents from older versions that do not satisfy the schema stay readable and are reported by the integrity check.

### organizations
| Field | Type | Notes |
| --- | --- | --- |
| organization_id\* | string | Unique |
| name\* | string ≤ 240 | From `WORKSPACE_NAME` when first created; not overwritten later |
| description | string | From `WORKSPACE_DESCRIPTION` |
| status\* | `active` | |
| created_at\*, updated_at\* | date | |

### accounts
| Field | Type | Notes |
| --- | --- | --- |
| _id\* | string | Lower-case email |
| password_hash | string `scrypt$…` | Optional: absent on a Google-only account. Never returned by any API, and never fabricated |
| name\* | string | |
| organization_id | string | Set by `backend.account` or the startup backfill |
| account_id | string | Stable identifier used for project ownership; `_id` stays the lookup key |
| role | `administrator` `member` | Members reach only their own projects |
| status | `active` `suspended` | A suspended account's existing sessions stop working |
| email_verified | bool | |
| registration_method | `password` `google.com` | How the account came into being |
| identity_generation | int ≥ 0 | Raised on unlink; sessions are bound to it |
| identities | array (≤ 8) | Linked federated identities; at most one per provider |
| last_login_provider | `password` `google.com` `microsoft.com` | Last successful sign-in method |
| last_login_at | date | |
| created_at, updated_at | date | |

Each entry of `identities` has `provider`\* (`google.com` or `microsoft.com`), `key`\*
(`<provider>:<firebase_uid>`), `firebase_uid`\*, `linked_at`\*, and optionally `subject` (the
provider's own subject claim) and `email`. No token material is stored. An identity is written
only by the authenticated, password-confirmed linking route; see
[FIREBASE_AUTHENTICATION.md](FIREBASE_AUTHENTICATION.md).

### auth_sessions
`_id`\* (SHA-256 of the cookie token), `email`\*, `csrf`\*, `provider` (`password` or the federated provider that issued it), `created_at`\*, `expires_at`\* (TTL index; also checked on every lookup).

### projects, features, releases
Projects also carry `owner_account_id` (the creating account, or absent on records that predate
ownership; those stay administrator-only until an operator assigns one).

`project_id` / `feature_id` / `release_id`\*, `organization_id`\*, `project_id`\* (features and releases), `name`\* (≤ 240), `normalized_name`\* (NFKC, case-folded, whitespace collapsed), `description` (≤ 4,000), `created_at`\*, `updated_at`\*.

### analysis_sessions
| Field | Type | Notes |
| --- | --- | --- |
| session_id\* | string | |
| organization_id\*, project_id\*, feature_id\*, release_id\* | string | |
| status\* | `queued` `processing` `failing` `failed` `completed` | |
| stage\* | string | Server-reported processing stage |
| session_title, summary | string | From the analysis |
| source_count | int | Sources are referenced, not embedded |
| count, generated_count | int | Requirements generated by the original run; never changed afterwards. `count` is kept for API compatibility |
| evaluated_count, unevaluated_count | int | Stored at completion; the API recomputes them from current requirements |
| configuration | object | Immutable provider snapshot: provider, model, base URL, limits, speech options. No credentials |
| provider, model | string | |
| usage | object | Tokens and coverage, requests, retries, `analysis_seconds`, `inference_seconds`, per-stage counts |
| error, evaluation_error | string | Sanitized user-facing messages only |
| created_by | string or null | Signed-in account; null when sign-in is not enforced |
| created_at\*, updated_at\*, completed_at | date | |

### sources
`source_id`\*, `session_id`\*, `source_type`\* (`text` `word` `excel` `audio` `video` `voice`), `filename`\*, `extension`, `size`\* (bytes), `position`\*, `status`\* (`queued` `processing` `extracted` `failed`), `segments` (count). Uploaded files are written to `.studio/uploads/<database>/<session>` and deleted when processing ends and on startup; they are never stored in MongoDB.

### source_segments
`segment_id`\*, `source_id`\*, `session_id`\*, `text`\*, `reference`\*. The reference keeps the location: `paragraph` and `heading`, or `table` and `row` (Word); `sheet`, `row` and `cells` (Excel); `start_seconds`, `end_seconds` and `language` (audio and video); plus `offset` within the extracted text.

### source_embeddings (schema v7)

One row per retrieval chunk: `embedding_id` (unique), `organization_id`, `project_id`, `feature_id`, `release_id`, `session_id`, `source_id`, `segment_id`, `start`, `end`, `content_hash`, `model`, `model_version`, `dimensions`, `vector` (float32 binary), `created_at`. Indexes: `embedding_id` unique; `(organization_id, project_id, session_id, model, model_version)`; `session_id`. Source text stays in `source_segments`. Deleted with its analysis. See `RAG_ARCHITECTURE.md`.

### spend_ledger (schema v7)

A single document: `allowance_usd`, `spent_usd`, `reserved_usd`, `lifetime_usd`, `updated_at`. Preserved by a workspace reset. See `TOKEN_OPTIMIZATION.md`.

Schema v7 is additive: both collections are created empty and no existing record is changed. `llm_requests` gains optional `reasoning_tokens`, `cached_input_tokens`, `cost_usd`, `price_as_of` and `thinking`; completed sessions may carry `processing_incomplete`.

### requirements
| Field | Type | Notes |
| --- | --- | --- |
| requirement_id\* | `REQ-` + digits | Globally unique, never reused |
| organization_id\*, project_id\*, feature_id\*, release_id\*, session_id\* | string | Copied from the analysis |
| session_number | int | Position within the analysis; unique per analysis |
| rejection_reason | string or null | Why the requirement is rejected. Required with a rejection (`POST /api/requirements/{id}/decision` with `status: rejected` needs a `reason`); cleared by any later approval or confirmed rewrite. The reason is also stored on the rejection's revision event |
| title\*, description\* | | Requirements no longer carry a category. Older documents may still hold a `category` value; it is ignored and never returned for editing or sent to a model |
| acceptance_criteria\* | array ≤ 30 | `{description, origin: explicit or suggested}` |
| clarification_notes\* | array ≤ 30 | Unresolved evidence |
| template | object or `null` | The canonical requirement template; `null` on legacy records. Requires `template_version`. See [REQUIREMENT_TEMPLATE.md](REQUIREMENT_TEMPLATE.md) |
| sources\* | array | Evidence: `segment_id`, exact quote and location |
| status\* | `pending` `approved` `rejected` | |
| version\* | int ≥ 1 | Content version; increments when a rewrite is confirmed |
| sequence\* | int ≥ 1 | Review event counter; the optimistic concurrency guard |
| evaluation\* | object | See below |
| quality_evaluation | object | Quality assessment of the same content version. Requires `content_version`, `evaluation_status`, `rubric_version`. See [Schema v6](#schema-v6--independent-requirement-quality) |
| history | array ≤ 50 | Most recent review events, for atomic recovery |
| created_at\*, updated_at\*, approved_at, approved_by | | |

The embedded `evaluation` is server-managed and tied to one content version: `content_version`\*, `evaluation_status`\* (`evaluated` `required` `unavailable` …), `alignment_score`, `alignment_band`, `components` (rubric scores), `alignment_reason`, `assumptions`, `unsupported_claims`, `clarification_questions`, `score_caps`, `evaluator_provider`, `evaluator_model`, `evaluation_version`, `evaluated_at`, `error`. A rewrite replaces it with a `required` evaluation for the new version. A reevaluation is stored only if version, sequence and status still match the request.

`template` holds the standardized sections (identification and metadata, business context, user story, functional behaviours, workflow steps, Given–When–Then acceptance criteria and clarifications). `acceptance_criteria` and `clarification_notes` are derived from it by the server, so the flat fields every existing reader uses stay in step with the template. Schema version 5 adds `template: null` to records that lack it: additive and idempotent, it fabricates no content and rewrites no approved record or historical revision.

Approved is a filter (`status = approved`) on this collection; there are no separate approved or rejected collections. Approved records are frozen: decisions other than approve, rewrites and reevaluations are refused.

### requirement_revisions
`requirement_id`\*, `sequence`\*, `version`\*, `action`\* (`extracted` `revised` `approved` `rejected` `pending` `reevaluated`), `status` (review status after the event), `actor` (account or null), `at`\*, `content` (snapshot), `evaluation` and `quality_evaluation` (snapshots), `previous_evaluation` and `previous_quality_evaluation` (for rewrites and reevaluations). Immutable: written with `$setOnInsert` only.

### llm_requests
One record per provider request: `provider`\*, `model`, `stage`, `outcome`, `attempts`, token fields and `tokens_missing`, `seconds`, `session_id`, and for rewrite and reevaluation requests `requirement_id` and `kind`. The settings connection test records its requests with `kind: connection_test`, a null `session_id` and no `requirement_id`.

### preferences, counters, deletions, schema_metadata
- `preferences` `{_id: "active"}`: selected provider, per-provider model, `beam_size`, `vad_filter`. No secrets.
- `counters` `{_id: "requirements", value}`: last issued requirement number.
- `deletions`: intent records written before a cascading delete and removed after it; startup completes any interrupted deletion.
- `schema_metadata` `{_id: "schema", version, migrations, initialized_at}`.

## Embedded versus referenced data

| Embedded | Why |
| --- | --- |
| Evaluation in requirement | Read with every requirement; replaced as a unit with the content version |
| Acceptance criteria, clarification notes, evidence | Small, bounded (≤ 30), same lifecycle as the requirement |
| Provider configuration and usage totals in analysis | Fixed at submission and completion |
| Recent history in requirement | Status change and history entry in one atomic update on a standalone server |

| Referenced | Why |
| --- | --- |
| Features, releases | Grow independently of projects; edited separately |
| Sources, segments | Up to 20,000 segments per source; would exceed the 16 MB document limit |
| Requirements | Reviewed individually; up to 100 per analysis |
| Revisions, LLM requests | Unbounded histories |

### History and the revision mirror

Each review change is one `find_one_and_update` that checks version, sequence and expected status. In that same atomic update it sets the new state, increments `sequence` and pushes the event onto `history`, keeping the last 50 events (`$slice`). The event is then written to `requirement_revisions` with an idempotent upsert keyed by requirement and sequence.

`requirement_revisions` is the authoritative full history; the history API reads it. If the mirror write is lost (for example, the process stops between the two writes), the event is still in the embedded history. It is repaired when history is read and by the startup reconciliation. An event could only be lost if 50 more changes to the same requirement succeeded while every one of their mirror writes failed.

The embedded window is bounded at 50 events. Snapshot size follows the evaluator's output, which `LLM_TOKEN_BUDGET` limits: at the default 8192 a requirement document stays within a few megabytes. A far higher budget with verbose findings and many re-checks could approach MongoDB's 16 MB document limit.

## Indexes

| Collection | Index | Serves |
| --- | --- | --- |
| organizations | `organization_id` unique | Workspace lookup |
| accounts | `account_id` unique partial | One stable identifier per account |
| projects | `owner_account_id` | Listing a member's own projects |
| accounts | `identities.key` unique partial | One federated identity belongs to exactly one account |
| auth_sessions | `expires_at` TTL; `email`; `(email, provider)` | Expiry clean-up; signing out an account; ending one provider's sessions |
| projects | `project_id` unique; `(organization_id, normalized_name)` unique | Lookup; organization-scoped names |
| features, releases | id unique; `(project_id, normalized_name)` unique | Lookup; project-scoped names and listing |
| analysis_sessions | `session_id` unique; `(project_id, feature_id, release_id, created_at desc)`; `created_at desc`; `status` | History by context and unscoped; completed-analysis filter |
| sources | `source_id` unique; `(session_id, position)` | Ordered sources of an analysis |
| source_segments | `segment_id` unique; `(session_id, source_id)` | Evidence lookup; worker and integrity queries |
| requirements | `requirement_id` unique; `(session_id, session_number)` unique; `session_id`; `(project_id, feature_id, release_id, status)`; `evaluation.alignment_score` | Lookup; analysis order; Review and Approved filters and dashboard counts; score filters |
| requirement_revisions | `(requirement_id, sequence)` unique | History; idempotent mirror |
| llm_requests | `session_id`; `requirement_id` sparse | Usage per analysis or requirement |

Version 1 indexes are replaced on startup: single-field `status` and `category` on requirements, the three-field context indexes, `session_id` on sources and segments, and global `normalized_name` on projects. An index with the declared key but another name is renamed by being dropped and recreated. No other index is removed.

## UI to API to collection mapping

| UI | API | Collections |
| --- | --- | --- |
| Login, profile menu, sign-out | `/api/auth/session`, `/login`, `/logout` | accounts, auth_sessions |
| Google sign-in | `POST /api/auth/federated` | accounts (`identities.key` lookup only), auth_sessions |
| Account & Security | `/api/auth/identities`, `POST /api/auth/identities`, `POST /api/auth/identities/{provider}/unlink` | accounts, auth_sessions |
| Organization in the sidebar | `GET /api/workspace` | organizations |
| Control Center metrics and action items | `GET /api/catalog/projects` (aggregated counts), `GET /api/analyses` | projects, features, releases, analysis_sessions, requirements |
| Projects list, overview and tabs | `/api/catalog/projects`, `/api/catalog/projects/{id}` | projects (+ counts) |
| Features, releases | `/api/catalog/features`, `/api/catalog/releases` | features, releases |
| AI-Assisted Setup | `POST /api/analyses` | analysis_sessions, sources (files on disk until processed) |
| Processing stages and source queue | `GET /api/analyses/{id}` | analysis_sessions (status, stage), sources (status) |
| Review list and detail | `GET /api/requirements?project_id=…`, `/api/requirements/{id}?project_id=…` | requirements of completed analyses in the project |
| Approved | `GET /api/requirements?project_id=…&approved=true` | requirements of the project filtered by status |
| Evidence | requirement `sources` | requirements → source_segments, sources |
| Clarifications | requirement `clarification_notes` and evaluation questions | requirements |
| Rewrite, decisions, reevaluation | `/proposal`, `/revision`, `/decision`, `/reevaluation` | requirements, requirement_revisions, llm_requests |
| History drawer | `/api/requirements/{id}/history` | requirement_revisions (+ embedded fallback) |
| Analysis History | `GET /api/analyses?project_id=…`, `/api/analyses/{id}?project_id=…` | analysis_sessions, sources, requirements (current coverage) of the project |
| AI Settings | `/api/settings`, `/settings/providers`, `/settings/models`, `/settings/test` | preferences; endpoints and keys stay in server configuration |
| Organization Structure, Users & Roles, Integrations, Governance, Security & Audit | none | Labelled previews; no collections |

## Dashboard aggregation

Project, feature and release counts come from one aggregation each over `requirements`, restricted to requirements whose analysis has status `completed`. A failed or unfinished analysis never contributes, including one interrupted while saving. `total` is the sum of `pending`, `approved` and `rejected`. Feature, release and analysis counts per project are grouped by `project_id`. Nothing is cached, so deletions are reflected on the next request. Analysis evaluation coverage is recomputed from the requirements that exist now; `generated_count` keeps the original total.

## Future extension boundaries

- `organization_id` exists on accounts, projects, analyses and requirements, but the server always uses the single active organization. Multi-tenancy would need organization-scoped authorization on every query, not only this field.
- Accounts have no roles. `actor` and `approved_by` record who acted, not what they were allowed to do.
- No collections exist for the preview modules.

## Schema v6 — independent requirement quality

Each current requirement carries a server-managed quality_evaluation alongside its alignment evaluation. The quality block records the rubric/template/content versions, state, component points and reasons, original total, caps, final score, classification, missing information, gaps, recommendations and evaluator metadata. Missing assessments have null scores. Startup adds only absent quality blocks: `required` for standardized content, `unavailable` for standardized records already approved (they are frozen), and `legacy` for records without a template. Approval closes a `required` assessment still waiting for that content, as `unavailable` with the reason "Approved before this content was assessed." Either assessment may carry `last_failure`, set when a later re-check failed and the earlier result for the same version was kept. It does not allocate IDs or contact a provider. Revision events retain both assessments where available; old snapshots remain as originally recorded. See [Quality assessment](QUALITY_ASSESSMENT.md).

## Schema v10 — onboarding and exclusive roles

`accounts` gains `primary_role` (the one approved role), `activation` (an in-progress assignment; the account grants nothing while it is present), `onboarded_at` and `onboarded_by`. `memberships.source` may be `onboarding`. New collection `notifications`: `notification_id`, `organization_id`, `recipient_account_id`, `type`, `target_account_id`, `title`, `body`, `status` (`open` or `resolved`), `read_at`, `resolved_at`, `created_at` and a unique `dedup_key` (`type:target:recipient`) so a registration is announced once however many times it is retried. The transition is additive; see DATABASE_OPERATIONS.md.

## Schema v8 — role-based access, organization structure and audit

Version 8 is **structural and additive**. Startup creates nine collections with validators and indexes, seeds the `roles` catalogue, and adds optional fields to `projects` and `accounts`. It writes no membership, so it can never change who may do what. Granting access to existing accounts is a separate, explicit, idempotent step: `python -m backend.migrate_rbac` ([DATABASE_OPERATIONS.md](DATABASE_OPERATIONS.md#role-based-access-migration)). Until that step runs, an existing account signs in but holds no access, and `/api/access/me` reports `migration_required`.

```mermaid
erDiagram
    organizations ||--o{ clients : "has"
    clients ||--o{ business_units : "has"
    organizations ||--o{ portfolios : "has"
    portfolios ||--o{ projects : "contains"
    accounts ||--o{ memberships : "holds"
    roles ||--o{ memberships : "defines"
    memberships }o--|| organizations : "scope organization"
    memberships }o--|| portfolios : "scope portfolio"
    memberships }o--|| projects : "scope project"
    organizations ||--o{ invitations : "issues"
    projects ||--o{ workflow_actions : "assigns"
    accounts ||--o{ workflow_actions : "assigned to"
    accounts ||--o{ audit_logs : "acts"
    accounts ||--|| user_preferences : "has"
```

### clients, business_units, portfolios

Organizational metadata. `client_id`, `business_unit_id` and `portfolio_id` are the immutable identifiers. Names are unique within the organization (`normalized_name`). `status` is `setup`, `active` or `archived`. A portfolio records `owner_account_id` (the primary owner, kept in step with the owner's membership), and optional `client_id` and `business_unit_id`. Clients and business units carry no permissions.

### roles

The catalogue, seeded from `backend/app/rbac/permissions.py` on every startup: `role_id`, `label`, `description`, `scope_types`, `presets` (the permissions granted at each scope type), `family` and `protected`. **The code is the authority**; this collection is a readable copy, and a membership naming a role the code does not define grants nothing.

### memberships

The one place access is stored. A row binds an account to a scope with a role.

| Field | Meaning |
| --- | --- |
| `membership_id` | `MEM-` + 32 hex digits |
| `account_id`, `organization_id` | The person and the organization |
| `scope_type`, `scope_id` | `organization`, `portfolio` or `project`, and its identifier |
| `role_id` | One of the roles in `roles` |
| `permissions` | Content permissions added to the role preset for this one membership |
| `restricted_permissions` | Preset permissions taken away for this one membership |
| `status` | `active`, `revoked` or `removed` |
| `current` | True for the row in force or revoked; false for a removed row. A partial unique index on (`account_id`, `scope_type`, `scope_id`) where `current` is true allows one live membership per person and scope, and lets a removed membership be granted again with its history intact |
| `source` | `manual`, `invitation`, `migration` or `bootstrap` |
| `granted_by`, `created_at`, `updated_at`, `revoked_at`, `revoked_by`, `restored_at`, `removed_at` | Attribution and timing |

Effective permissions are computed on every request: the preset of the role at that scope, plus `permissions`, minus `restricted_permissions`, limited to registered permissions. Administrative permissions come only from the preset (the migration alone may store `projects.update` and `projects.delete` on a project membership).

### invitations

A pending access grant for an email that has no account yet: `invitation_id`, `email`, `role_id`, `scope_type`, `scope_id`, `permissions`, `status` (`pending`, `redeemed`, `cancelled` or `invalid`), `issued_by`, `expires_at` (14 days) and, when it failed validation, `invalid_reason` and `invalidated_at`. No secret and no email are involved. It is redeemed by an active account whose address a linked identity provider verified, at Google registration or through `POST /api/access/invitations/redeem`, producing a membership with `source: invitation`. It is re-validated against the issuer's current authority and the scope each time; a failing invitation becomes `invalid`, never `redeemed`. See [RBAC_ARCHITECTURE.md](RBAC_ARCHITECTURE.md#10-invitations-and-registration).

### workflow_actions

The review and approval queue (used by Milestone 3): `action_id`, `project_id`, `resource_type`, `resource_id`, `resource_version`, `action_type`, `assigned_account_id`, `status`, `due_at`, `comments`, and the decision record. An action is valid only for the `resource_version` it was created at.

### audit_logs

Append-only records of administrative and governance events: `audit_id`, `actor_account_id`, `actor_role`, `action`, `outcome` (`success`, `denied`), `resource_type`, `resource_id`, `at`, the scope identifiers (`project_id`, `portfolio_id`), a `before` and `after` snapshot restricted to an allowlist of safe keys (never credentials, tokens or hashes) and the request identifier. A viewer sees only entries inside the scope where they hold `audit.read`. The application only inserts; **the database does not itself prevent edits**, which is a known limitation.

### user_preferences

One row per account (`_id` is the `account_id`): `theme` and `last_workspace`. Provider settings and limits are not personal preferences and are never stored here.

### Changes to existing collections

| Collection | New fields |
| --- | --- |
| projects | `portfolio_id` (null for a legacy project), `legacy_unassigned`, `lifecycle_status` (`setup`, `active`, `archived`), `context`, `created_by` |
| accounts | `authorization_version` (starts at 0; reserved for session invalidation on role change) |

An existing project keeps every field it had. When the mapping runs it is marked `legacy_unassigned: true`, `portfolio_id: null` and `lifecycle_status: active` (it is in use). A project created from now on starts in `setup`.

### Indexes added

`clients` and `portfolios` and `business_units`: identifier and (`organization_id`, `normalized_name`). `memberships`: identifier, the partial unique account-scope index above, and lookups by scope and by account. `invitations`: identifier and email or scope with status. `workflow_actions`: identifier, project with status, assignee with status, and resource with version. `audit_logs`: identifier, organization with time, actor with time, resource with time, and sparse project and portfolio with time. `projects`: `portfolio_id`.

### Preserved by a reset

A development reset clears workspace content (including `workflow_actions`) and marks project-scope memberships removed. The organization hierarchy, portfolios, organization and portfolio memberships, roles, invitations, audit logs, accounts and preferences are kept.

### Integrity checks added

`python -m backend.check_database` now also reports unknown roles or scope types, memberships whose account or scope does not exist, cross-organization links, duplicate current memberships, projects naming a missing portfolio, portfolio owners that do not exist, workflow actions with no project, audit rows outside the organization, and (once the mapping has run) an organization with no active Super User.

## Schema v9 — template 2.0 sections and test design

Additive and idempotent; no existing record is rewritten.

### requirements.sections

Optional object (or null). Absent or null means template 1.0. When present it carries `sections_version` (set by the server) and the authored sections 6 to 12: `rules`, `exceptions`, `nfrs`, `data`, `open_items`, `qa`, `sign_offs`. It is added only by `POST /api/requirements/{id}/upgrade`, is part of the persisted content tuple and of each revision snapshot, and is never generated by a model. Approved requirements are never given sections.

### test_scenarios and test_cases

Scenarios (`TS-000001`) and cases (`TC-000001`) belong to one project and one requirement, reference acceptance criteria by template ref, and carry `status` (`draft`, `in_review`, `approved`, `rejected`), `version`, `sequence`, a review note and an embedded history of the last 50 events. Updates are single guarded `find_one_and_update` operations on version and sequence. Identifiers come from the `counters` collection. Indexes: identifier, project with requirement, project with status, and for cases the scenario. Both collections are workspace data: a development reset clears them, and deleting a requirement deletes its scenarios and cases. Coverage and traceability are computed from these collections and the requirement templates when requested, never stored.
