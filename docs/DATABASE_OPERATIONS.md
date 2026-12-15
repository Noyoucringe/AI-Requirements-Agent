# Database operations

All commands run from the repository root with the project virtual environment. They read `MONGODB_URI` and `MONGODB_DATABASE` from `.env`. The reset utility refuses any MongoDB URI that is not a loopback address, and refuses the `admin`, `local` and `config` databases.

## Initialization

Startup runs `schema.initialize` every time. It is idempotent and never deletes user data. Steps, in order:

1. **Organization**: creates the single workspace organization if none exists, named from `WORKSPACE_NAME` (default `Thought Frameworks`) and `WORKSPACE_DESCRIPTION`. An existing organization is never renamed or replaced.
2. **Legacy migration**: additive backfills only:
   - analysis titles and requirement positions;
   - the requirement counter raised to the highest existing ID;
   - `organization_id` on accounts, projects, features, releases, analyses and requirements;
   - `generated_count` and `completed_at` on analyses;
   - a legacy project, feature and release for analyses created before projects existed;
   - an empty `identities` list on accounts and `provider: "password"` on existing sign-in
     sessions, so federated linking has somewhere to write. No identity is ever created by a
     migration, and no account is modified in any other way;
   - a stable `account_id`, the `administrator` role, `active` status, verified email and
     `password` registration method on accounts that predate self-registration;
   - `owner_account_id` on projects that predate ownership, taken from
     `AUTH_MIGRATION_OWNER_EMAIL` or, when that is empty, from the single administrator. With
     several administrators and no configured owner the projects stay unowned, which keeps
     them visible to administrators only. A newly registered user is never given them.
3. **Indexes**: creates the declared indexes and drops only the listed version 1 indexes they replace.
4. **Validators**: applies `$jsonSchema` validators with `validationLevel: moderate`.
5. **Metadata**: records the schema version in `schema_metadata`.

Startup then completes interrupted deletions, repairs the revision mirror, and marks analyses that were interrupted mid-processing as failed.

Create or reset the sign-in account. The password is prompted for and stored only as a hash:

```powershell
.\.venv\Scripts\python.exe -m backend.account --email you@company.com --name "Your Name"
```

## Integrity check

```powershell
.\.venv\Scripts\python.exe -m backend.check_database
```

Read-only. It reports:
- organization count;
- records outside the organization;
- features or releases without a project;
- analyses with an invalid context;
- requirements without an analysis, with a mismatched context, belonging to an unfinished analysis, or citing evidence from another analysis;
- orphaned sources, segments, revisions, LLM usage and sign-in sessions;
- accounts sharing one federated identity, accounts with more than one identity for a provider,
  and identities that are malformed or name an unsupported provider;
- interrupted deletions;
- documents failing validation;
- missing validators and indexes.

Output is counts and identifiers only. Exit code 0 means no problems. Run it while no analysis is processing, because an analysis that is still saving is reported as unfinished. `--json` prints the full report.

## Backup and restore

The reset utility writes backups itself, so no MongoDB Database Tools are needed. Each collection is written as `<dir>/<database>-<UTC time>/<database>/<collection>.bson`, in the same layout `mongodump` produces, with a `manifest.json` holding document counts and SHA-256 digests. After writing, every file is read back and checked against the manifest and the live count. The application lock is held throughout, so nothing writes during the backup.

Backups contain password hashes, linked federated identity keys, requirement content and source text. The utility refuses a backup directory inside the repository; keep backups on private local storage and never commit them.

Backup only (changes nothing):

```powershell
.\.venv\Scripts\python.exe -m backend.reset_workspace --backup-dir D:\studio-backups
```

Restore into an empty database (the target must not contain data):

```powershell
.\.venv\Scripts\python.exe -m backend.reset_workspace --restore D:\studio-backups\requirements_agent-20261207T120000Z --target requirements_agent_restored --confirm requirements_agent_restored
```

Then set `MONGODB_DATABASE` to the restored name and restart. With MongoDB Database Tools installed, `mongorestore --nsInclude "<db>.*" <backup folder>` reads the same files.

## Fresh workspace

Every write mode requires the application to be stopped (it takes the same file lock as the API worker) and the current database name typed with `--confirm`.

**1. Dry run** (the default). Shows the database, host, each collection's document count and what would happen to it:

```powershell
.\.venv\Scripts\python.exe -m backend.reset_workspace
```

**2a. Preferred: a new empty database.** The old database is left untouched as a rollback source:

```powershell
.\.venv\Scripts\python.exe -m backend.reset_workspace --new-database requirements_studio --confirm requirements_agent --backup-dir D:\studio-backups
```

This creates `requirements_studio` with the same organization, accounts, provider preferences and requirement counter, then initializes schema, validators and indexes. No sign-in session is copied. Set `MONGODB_DATABASE=requirements_studio` in `.env` and restart. To roll back, set it back to the old name. `--backup-dir` is optional here because nothing is deleted.

**2b. Alternative: clear in place.** A verified backup is mandatory:

```powershell
.\.venv\Scripts\python.exe -m backend.reset_workspace --apply --confirm requirements_agent --backup-dir D:\studio-backups
```

What happens to each collection:

| Cleared | Kept |
| --- | --- |
| projects, features, releases, analysis_sessions, sources, source_segments, requirements, requirement_revisions, llm_requests, deletions, all sign-in sessions, legacy migration markers | organizations, accounts, preferences, counters, schema_metadata |

Collections outside this list are never touched.

**Requirement counter.** It is kept by default so IDs issued before the reset are never reissued. `--reset-counter` is accepted only with `--new-database`, for an isolated development database.

**Files that are never touched:** `.env`, API keys, model caches, logo assets, source code and other databases.

**3. Verify the fresh workspace:**

```powershell
.\.venv\Scripts\python.exe -m backend.check_database
```

Start the application, sign in, and confirm that Control Center, Projects, Analysis History, Review and Approved are empty. No project is recreated automatically.

## Full development reset (requested before Phase 6)

This clears every project and everything under it in the configured database, keeping the account, organization, provider preferences, schema metadata and the requirement counter. Indexes and validators are kept and re-applied. It uses the clear-in-place mode above.

1. Stop the backend (Ctrl+C in its window). The reset refuses to run while it holds the database lock.
2. Dry run. Check that the database is `requirements_agent` on `127.0.0.1:27017` and review the counts:

   ```powershell
   .\.venv\Scripts\python.exe -m backend.reset_workspace
   ```

3. Back up, verify and clear. The backup folder must be outside the repository:

   ```powershell
   .\.venv\Scripts\python.exe -m backend.reset_workspace --apply --confirm requirements_agent --backup-dir D:\studio-backups
   ```

4. Verify, then start the backend and sign in:

   ```powershell
   .\.venv\Scripts\python.exe -m backend.check_database
   ```

5. Control Center, Projects, Review, Approved and Analysis History should be empty. Provider settings and the sign-in account are unchanged. Create an account with `backend.account` if the dry run shows none.

## Retention limitations

- Deleting a requirement or analysis is permanent. Revisions, sources, segments and LLM usage of a deleted analysis are removed with it. The only recovery is a backup.
- Deleting a project, feature or release (`DELETE /api/catalog/{kind}/{id}`) is permanent and requires the exact project name in the request body. A project takes its features and releases with it; a feature or release leaves its project in place. All analyses and requirements under the deleted record are removed as described above. The request is refused with 409 while any affected analysis is queued, processing or failing.
- Embedded history keeps the latest 50 events per requirement; the complete history is in `requirement_revisions`.
- For analyses created before schema version 2, `generated_count` is copied from the stored count. Earlier versions overwrote that count when a requirement was deleted.
- Sign-in sessions expire after `AUTH_SESSION_HOURS`. The login throttle is kept in memory only.
- There is no automatic backup schedule.

## Role-based access migration

Schema v8 adds the access collections at startup but grants nobody anything. Existing accounts keep signing in and see an empty workspace with a "pending access" notice until an operator runs the explicit mapping. This keeps a normal restart from ever changing who can see data.

What the mapping does:

| Existing state | Result |
| --- | --- |
| An account named with `--super-user` | `organization_super_user` at the organization: administrative authority only, **no content permissions**. Organization-wide content is added only when the operator also passes `--grant-content` for that account |
| Any other account recorded as an administrator | `organization_user` at the organization, view only, and listed in the report for review. It is never promoted silently |
| Any account, administrator or member, that owns a project | `business_analyst` on each owned project, plus explicit `requirements.approve`, `requirements.reject`, `requirements.request_changes`, `requirements.delete`, `requirements.review`, `projects.update` and `projects.delete`, which preserves the owner's previous ability to decide and edit. This is separate from the administrative grant and never widens beyond the owned project |
| A project with no owner | No membership. It stays visible through the Super User's structure access, with no content access for anyone |
| Every project without `portfolio_id` | `portfolio_id: null`, `legacy_unassigned: true`, `lifecycle_status: active`. No portfolio or client is invented |

It never changes requirements, revisions, analyses, sources, embeddings or catalog names, and refuses to run if the result would leave no Super User.

```powershell
# 1. Dry run. Reads only: no collection, index, role seed or marker is written. Prints the memberships it
#    would create and, for every existing account, what it keeps, gains and loses.
.\.venv\Scripts\python.exe -m backend.migrate_rbac --super-user you@company.com

# 2. Apply. Takes a lock, writes and verifies a backup first, maps, then runs the integrity check.
.\.venv\Scripts\python.exe -m backend.migrate_rbac --apply --confirm requirements_agent --backup-dir E:\QCOE-Backups --super-user you@company.com
```

`--grant-content you@company.com` (the same account as a `--super-user`) additionally gives that bootstrap account explicit organization-wide content permissions; leave it out unless that person must work in every project, because content is otherwise granted separately. The dry run is covered by a test that compares every collection, index, validator and document before and after.

Both forms are idempotent: running again creates no membership. `--apply` refuses without the typed database name, a backup directory and at least one `--super-user`. It refuses a database that is not on loopback. Take a backup and read the dry-run report before the first apply on a real workspace. Restoring is the procedure in [Backup and restore](#backup-and-restore).

Grant the first Super User without migrating (for example on a new database), then add everyone else through the application:

```powershell
.\.venv\Scripts\python.exe -m backend.account --email you@company.com --name "Your Name" --super-user
```

The account must exist in the configured organization. The command is the only way to create a Super User; the API cannot.

### Transition to exclusive, administrator-assigned roles (schema 10)

`python -m backend.migrate_onboarding --super-user EMAIL` is a read-only preview: schema version, document counts, each account's roles after the change, the memberships it would retire and any project that would need an operational Business Analyst. Applying (`--apply --confirm DATABASE --backup-dir DIR --super-user EMAIL`, application stopped) writes a verified backup, brings the schema to version 10, retires the designated Super User's other memberships (status `removed`, `current` false, reason recorded; the rows stay so history and ownership references resolve), records each account's primary role and writes one audit event per change. It never deletes a document, never transfers ownership, never creates or promotes an account, and a second run changes nothing. Afterwards compare the printed counts: only `audit_logs` (and the new `notifications`) may differ.

### Reset behaviour

`python -m backend.reset_workspace` still clears workspace content. It now also marks project-scope memberships removed and clears `workflow_actions`; it keeps organization and portfolio access, the organization structure, roles, invitations and the audit log. After a reset the Super User signs in, creates projects and assigns people again.

### Audit retention

The audit log is append-only at the application layer and has no expiry. MongoDB does not enforce immutability, so access to the database must be limited to the operators who may already read it. Back it up with the rest of the workspace.

