"""Read-only database integrity report.

Reports counts and identifiers only, never document content, password hashes or tokens.
MongoDB validators cannot enforce references between collections, so this check does.
"""

from .rbac import permissions as rbac
from .schema import INDEXES, PROVIDERS, VALIDATORS

CONTEXT = ("project_id", "feature_id", "release_id")
SAMPLE = 5


async def _ids(db, name, key, query=None):
    return set(await db[name].distinct(key, query or {}))


def _finding(name, ids):
    ids = sorted(str(i) for i in ids)
    return {"check": name, "count": len(ids), "examples": ids[:SAMPLE]} if ids else None


async def check(db):
    findings = []

    def add(name, ids):
        if item := _finding(name, ids):
            findings.append(item)

    orgs = await _ids(db, "organizations", "organization_id", {"status": "active"})
    if len(orgs) != 1:
        findings.append({"check": "active organizations (expected exactly one)", "count": len(orgs), "examples": []})
    projects = await _ids(db, "projects", "project_id")
    sessions = await _ids(db, "analysis_sessions", "session_id")
    sources = await _ids(db, "sources", "source_id")
    requirements = await _ids(db, "requirements", "requirement_id")

    for name, key in (("accounts", "_id"), ("projects", "project_id"), ("analysis_sessions", "session_id"), ("requirements", "requirement_id")):
        add(f"{name} outside the workspace organization", await _ids(db, name, key, {"organization_id": {"$nin": list(orgs)}}))
    for kind, key in (("features", "feature_id"), ("releases", "release_id")):
        add(f"{kind} whose project does not exist", await _ids(db, kind, key, {"project_id": {"$nin": list(projects)}}))

    features = {r["feature_id"]: r["project_id"] async for r in db.features.find({}, {"feature_id": 1, "project_id": 1})}
    releases = {r["release_id"]: r["project_id"] async for r in db.releases.find({}, {"release_id": 1, "project_id": 1})}
    bad_sessions = set()
    contexts = {}
    async for row in db.analysis_sessions.find({}, {"session_id": 1, "status": 1, **dict.fromkeys(CONTEXT, 1)}):
        contexts[row.get("session_id")] = row
        p = row.get("project_id")
        if p not in projects or features.get(row.get("feature_id")) != p or releases.get(row.get("release_id")) != p:
            bad_sessions.add(row.get("session_id"))
    add("analyses with an invalid project, feature or release", bad_sessions)

    orphan, mismatched, unfinished, evidence = set(), set(), set(), set()
    segments_by_session = {}
    async for row in db.requirements.find({}, {"requirement_id": 1, "session_id": 1, "sources": 1, **dict.fromkeys(CONTEXT, 1)}):
        rid = row.get("requirement_id")
        session = contexts.get(row.get("session_id"))
        if not session:
            orphan.add(rid)
            continue
        if any(row.get(k) != session.get(k) for k in CONTEXT):
            mismatched.add(rid)
        if session.get("status") != "completed":
            unfinished.add(rid)
        sid = row["session_id"]
        if sid not in segments_by_session:
            segments_by_session[sid] = await _ids(db, "source_segments", "segment_id", {"session_id": sid})
        refs = {s.get("segment_id") for s in row.get("sources") or [] if s.get("segment_id")}
        if refs - segments_by_session[sid]:
            evidence.add(rid)
    add("requirements whose analysis does not exist", orphan)
    add("requirements whose context differs from their analysis", mismatched)
    add("requirements of an analysis that is not completed", unfinished)
    add("requirements citing evidence outside their analysis", evidence)

    add("sources whose analysis does not exist", await _ids(db, "sources", "source_id", {"session_id": {"$nin": list(sessions)}}))
    add("source segments whose source does not exist", await _ids(db, "source_segments", "segment_id", {"source_id": {"$nin": list(sources)}}))
    source_session = {r["source_id"]: r.get("session_id") async for r in db.sources.find({}, {"source_id": 1, "session_id": 1})}
    wrong = set()
    async for row in db.source_segments.find({"source_id": {"$in": list(sources)}}, {"segment_id": 1, "source_id": 1, "session_id": 1}):
        if source_session.get(row["source_id"]) != row.get("session_id"):
            wrong.add(row["segment_id"])
    add("source segments assigned to another analysis than their source", wrong)
    add("embeddings whose analysis does not exist", await _ids(db, "source_embeddings", "embedding_id", {"session_id": {"$nin": list(sessions)}}))
    segments = await _ids(db, "source_segments", "segment_id")
    add("embeddings whose source segment does not exist", await _ids(db, "source_embeddings", "embedding_id", {"segment_id": {"$nin": list(segments)}}))
    add("revisions whose requirement does not exist", await _ids(db, "requirement_revisions", "requirement_id", {"requirement_id": {"$nin": list(requirements)}}))
    add("LLM usage records whose analysis does not exist", await _ids(db, "llm_requests", "session_id", {"session_id": {"$nin": [*sessions, None]}}))
    accounts = await _ids(db, "accounts", "_id")
    add("sign-in sessions whose account does not exist", await _ids(db, "auth_sessions", "email", {"email": {"$nin": list(accounts)}}))

    # Federated identities: one account per Firebase identity, one identity per provider, and
    # no provider this build cannot verify. Keys name the provider and Firebase UID only.
    seen, shared, repeated, unknown = {}, set(), set(), set()
    async for row in db.accounts.find({}, {"identities": 1}):
        providers = set()
        for item in row.get("identities") or []:
            if not isinstance(item, dict):
                unknown.add(str(row["_id"]))
                continue
            provider, key = item.get("provider"), item.get("key")
            if provider not in PROVIDERS or not key or key != f"{provider}:{item.get('firebase_uid')}":
                unknown.add(str(row["_id"]))
                continue
            if provider in providers:
                repeated.add(str(row["_id"]))
            providers.add(provider)
            if key in seen and seen[key] != row["_id"]:
                shared.add(key)
            seen[key] = row["_id"]
    add("accounts sharing one federated identity", shared)
    add("accounts with more than one identity for a provider", repeated)
    add("federated identities that are malformed or use an unsupported provider", unknown)
    await _access(db, add, orgs, projects, accounts, findings)
    pending_deletions = await db.deletions.count_documents({})
    if pending_deletions:
        findings.append({"check": "interrupted deletions (completed on next startup)", "count": pending_deletions, "examples": []})

    invalid = {}
    for name, validator in VALIDATORS.items():
        n = await db[name].count_documents({"$nor": [validator]})
        if n:
            invalid[name] = n
    for name, n in invalid.items():
        findings.append({"check": f"{name} documents failing schema validation", "count": n, "examples": []})

    options = {c["name"]: c.get("options", {}) async for c in await db.list_collections()}
    missing_validators = [n for n in VALIDATORS if not options.get(n, {}).get("validator")]
    missing_indexes = []
    for name, specs in INDEXES.items():
        present = set((await db[name].index_information()).keys()) if name in options else set()
        missing_indexes += [f"{name}.{i}" for i, _, _ in specs if i not in present]
    meta = await db.schema_metadata.find_one({"_id": "schema"}) or {}
    return {
        "database": db.name,
        "schema_version": meta.get("version"),
        "ok": not findings and not missing_validators and not missing_indexes,
        "findings": findings,
        "missing_validators": missing_validators,
        "missing_indexes": missing_indexes,
        "counts": {name: await db[name].estimated_document_count() for name in sorted(options)},
    }


async def _access(db, add, orgs, projects, accounts, findings):
    """Role-based access integrity: roles, memberships, portfolios and cross-organization links."""
    org_ids = set(orgs)
    portfolios = {
        r["portfolio_id"]: r.get("organization_id") async for r in db.portfolios.find({}, {"portfolio_id": 1, "organization_id": 1})
    }
    project_rows = {
        r["project_id"]: r async for r in db.projects.find({}, {"project_id": 1, "portfolio_id": 1, "organization_id": 1})
    }
    account_ids = {
        r.get("account_id"): r["_id"] async for r in db.accounts.find({}, {"account_id": 1})
    }
    bad_role, orphan_account, orphan_scope, cross_org, duplicate = set(), set(), set(), set(), set()
    seen = set()
    async for row in db.memberships.find({}):
        mid = row.get("membership_id")
        role = rbac.role(row.get("role_id"))
        if role is None or row.get("scope_type") not in role.scope_types:
            bad_role.add(mid)
        if row.get("status") == "removed":
            continue
        if row.get("account_id") not in account_ids:
            orphan_account.add(mid)
        scope_type, scope_id = row.get("scope_type"), row.get("scope_id")
        if scope_type == "organization":
            if scope_id not in org_ids:
                orphan_scope.add(mid)
        elif scope_type == "portfolio":
            if scope_id not in portfolios:
                orphan_scope.add(mid)
            elif portfolios[scope_id] != row.get("organization_id"):
                cross_org.add(mid)
        elif scope_type == "project":
            project = project_rows.get(scope_id)
            if project is None:
                orphan_scope.add(mid)
            elif project.get("organization_id") != row.get("organization_id"):
                cross_org.add(mid)
        key = (row.get("account_id"), scope_type, scope_id)
        if row.get("current"):
            if key in seen:
                duplicate.add(mid)
            seen.add(key)
    add("memberships with an unknown role or a role held at an unsupported scope", bad_role)
    add("memberships whose account does not exist", orphan_account)
    add("memberships whose organization, portfolio or project does not exist", orphan_scope)
    add("memberships linking resources of different organizations", cross_org)
    add("accounts holding more than one current membership at one scope", duplicate)
    add(
        "projects assigned to a portfolio that does not exist or belongs to another organization",
        {
            pid for pid, row in project_rows.items()
            if row.get("portfolio_id") and portfolios.get(row["portfolio_id"]) != row.get("organization_id")
        },
    )
    add(
        "portfolios whose owner account does not exist",
        {pid for pid in await _ids(db, "portfolios", "portfolio_id", {"owner_account_id": {"$nin": [None, *account_ids]}})},
    )
    add(
        "workflow actions whose project does not exist",
        await _ids(db, "workflow_actions", "action_id", {"project_id": {"$nin": list(project_rows)}}),
    )
    add(
        "audit events outside the workspace organization",
        await _ids(db, "audit_logs", "audit_id", {"organization_id": {"$nin": list(org_ids)}}),
    )
    meta = await db.schema_metadata.find_one({"_id": "schema"}) or {}
    if "rbac-memberships" in (meta.get("migrations") or []) and accounts:
        supers = await db.memberships.count_documents(
            {"role_id": rbac.SUPER_USER, "status": "active", "current": True}
        )
        if not supers:
            findings.append({"check": "no active Organization Super User", "count": 0, "examples": []})
