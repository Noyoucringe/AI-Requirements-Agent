"""Additive, idempotent migration from the administrator/member model to memberships.

Nothing is deleted and no existing value is replaced. The mapping is deliberately conservative:

* A legacy administrator becomes an Organization Super User **only** when named explicitly by the
  operator (``--super-user`` / the bootstrap list). Every other legacy administrator becomes an
  organization-level Organization User (view-only) and is reported for review.
* A designated Super User also receives explicit, visible content permissions equal to what the
  administrator could already do, so the people who work in the application today keep working.
  They are ordinary explicit grants: another Super User can restrict them.
* A legacy member becomes a Business Analyst with explicit legacy permissions on each project
  they own, which is exactly the access they had. Nothing broader.
* Projects without a portfolio stay in a clearly identified legacy/unassigned scope
  (``portfolio_id`` null, ``legacy_unassigned`` true). No portfolio or customer is invented.
"""

from datetime import UTC, datetime
from uuid import uuid4

from pymongo.errors import DuplicateKeyError

from ..models import Problem
from . import permissions as p

MARKER = "rbac-memberships"
# What an owner could do to their own project before roles existed.
LEGACY_OWNER_EXTRA = (
    "requirements.approve",
    "requirements.reject",
    "requirements.request_changes",
    "requirements.delete",
    "requirements.review",
    "projects.update",
    "projects.delete",
)


def now():
    return datetime.now(UTC)


async def seed_roles(db):
    """Mirror the system role definitions into ``roles``. Safe to repeat; the code is authoritative."""
    for role in p.ROLES.values():
        await db.roles.update_one(
            {"role_id": role.role_id},
            {
                "$set": {
                    "label": role.label,
                    "description": role.description,
                    "scope_types": list(role.scope_types),
                    "presets": {k: sorted(v) for k, v in role.presets.items()},
                    "family": role.family,
                    "protected": role.protected,
                    "updated_at": now(),
                }
            },
            upsert=True,
        )


def _row(account, organization_id, scope_type, scope_id, role_id, permissions, source, by):
    t = now()
    return {
        "membership_id": "MEM-" + uuid4().hex,
        "account_id": account["account_id"],
        "organization_id": organization_id,
        "scope_type": scope_type,
        "scope_id": scope_id,
        "role_id": role_id,
        "permissions": sorted(permissions),
        "restricted_permissions": [],
        "status": "active",
        "current": True,
        "source": source,
        "granted_by": by,
        "created_at": t,
        "updated_at": t,
    }


async def plan(db, organization_id, super_users=()):
    """What the migration would do. Reads only."""
    designated = {e.strip().lower() for e in super_users if e and e.strip()}
    accounts = await db.accounts.find({}).to_list()
    by_email = {a["_id"]: a for a in accounts}
    missing = sorted(designated - set(by_email))
    if missing:
        raise Problem("Designated Super User account does not exist: " + ", ".join(missing), 422)
    for account in accounts:
        if not account.get("account_id"):
            raise Problem("An account has no stable identifier. Start the application once, then retry.", 409)

    rows, notes = [], {"super_users": [], "administrators_to_review": [], "members_mapped": [], "unowned_projects": []}
    existing = {
        (m["account_id"], m["scope_type"], m["scope_id"])
        async for m in db.memberships.find({"organization_id": organization_id, "current": True})
    }

    def add(row):
        key = (row["account_id"], row["scope_type"], row["scope_id"])
        if key not in existing:
            existing.add(key)
            rows.append(row)

    for account in accounts:
        role = account.get("role") or "administrator"
        email = account["_id"]
        if email in designated:
            add(_row(account, organization_id, p.ORGANIZATION, organization_id, p.SUPER_USER,
                     p.CONTENT_PERMISSIONS, "bootstrap", "migration"))
            notes["super_users"].append(email)
        elif role == "administrator":
            add(_row(account, organization_id, p.ORGANIZATION, organization_id, p.ORG_USER, (), "migration", "migration"))
            notes["administrators_to_review"].append(email)
    async for project in db.projects.find({"organization_id": organization_id}):
        owner = project.get("owner_account_id")
        holder = next((a for a in accounts if a.get("account_id") == owner), None) if owner else None
        if holder is None:
            notes["unowned_projects"].append(project["project_id"])
            continue
        if holder["_id"] in designated or (holder.get("role") or "administrator") == "administrator":
            # Administrators work through their organization-level grants.
            continue
        add(_row(holder, organization_id, p.PROJECT, project["project_id"], p.BUSINESS_ANALYST,
                 LEGACY_OWNER_EXTRA, "migration", "migration"))
        notes["members_mapped"].append(holder["_id"])
    notes["members_mapped"] = sorted(set(notes["members_mapped"]))
    return rows, notes


async def apply(db, organization_id, super_users=(), dry_run=False):
    """Apply the mapping. Idempotent: a second run creates nothing new."""
    await seed_roles(db)
    rows, notes = await plan(db, organization_id, super_users)
    # Refuse before writing anything: a refusal must leave the database exactly as it was.
    if await db.accounts.estimated_document_count():
        held = await db.memberships.count_documents(
            {"organization_id": organization_id, "role_id": p.SUPER_USER, "status": "active", "current": True}
        )
        if not held and not any(row["role_id"] == p.SUPER_USER for row in rows):
            raise Problem(
                "No Organization Super User would exist. Name at least one existing account with --super-user.", 409
            )
    report = {
        "memberships_to_create": len(rows),
        "super_users": notes["super_users"],
        "administrators_to_review": notes["administrators_to_review"],
        "members_mapped": notes["members_mapped"],
        "unowned_projects": len(notes["unowned_projects"]),
        "dry_run": dry_run,
    }
    if dry_run:
        return report
    created = 0
    for row in rows:
        try:
            await db.memberships.insert_one(dict(row))
            created += 1
        except DuplicateKeyError:
            continue
    # Projects: identify the legacy/unassigned scope. Existing values are never replaced.
    unassigned = 0
    async for project in db.projects.find({"portfolio_id": {"$exists": False}}, {"project_id": 1, "owner_account_id": 1}):
        await db.projects.update_one(
            {"_id": project["_id"], "portfolio_id": {"$exists": False}},
            {"$set": {"portfolio_id": None, "legacy_unassigned": True}},
        )
        unassigned += 1
    # Existing projects are in use; they are not put back into setup.
    await db.projects.update_many({"lifecycle_status": {"$exists": False}}, {"$set": {"lifecycle_status": "active"}})
    await db.projects.update_many({"context": {"$exists": False}}, {"$set": {"context": ""}})
    async for project in db.projects.find({"created_by": {"$exists": False}}, {"owner_account_id": 1}):
        owner = project.get("owner_account_id")
        await db.projects.update_one(
            {"_id": project["_id"], "created_by": {"$exists": False}}, {"$set": {"created_by": owner}}
        )
    await db.accounts.update_many({"authorization_version": {"$exists": False}}, {"$set": {"authorization_version": 0}})
    # Super Users must remain after the mapping (a workspace with accounts and none is locked out).
    if await db.accounts.estimated_document_count():
        remaining = await db.memberships.count_documents(
            {"organization_id": organization_id, "role_id": p.SUPER_USER, "status": "active", "current": True}
        )
        if not remaining:
            raise Problem(
                "No Organization Super User would exist. Name at least one existing account with --super-user.", 409
            )
    report["memberships_created"] = created
    report["projects_marked_unassigned"] = unassigned
    await db.schema_metadata.update_one(
        {"_id": "schema"},
        {
            "$addToSet": {"migrations": MARKER},
            "$set": {"rbac_applied_at": now(), "rbac_report": {k: v for k, v in report.items() if k != "dry_run"}},
        },
        upsert=True,
    )
    return report


async def applied(db):
    meta = await db.schema_metadata.find_one({"_id": "schema"}, {"migrations": 1}) or {}
    return MARKER in (meta.get("migrations") or [])


async def pending(db):
    """True when accounts exist from before memberships and the mapping has not been applied."""
    if await applied(db):
        return False
    return await db.accounts.estimated_document_count() > 0


async def bootstrap_super_user(db, organization_id, email):
    """Grant the Organization Super User role to an existing account. Server-side only."""
    email = (email or "").strip().lower()
    account = await db.accounts.find_one({"_id": email})
    if not account or not account.get("account_id"):
        raise Problem("That account does not exist. Create it first.", 404)
    scope = {"account_id": account["account_id"], "scope_type": p.ORGANIZATION, "scope_id": organization_id, "current": True}
    held = await db.memberships.find_one(scope)
    if held:
        if held["role_id"] == p.SUPER_USER and held["status"] == "active":
            return held["membership_id"]
        await db.memberships.update_one(
            {"membership_id": held["membership_id"]},
            {"$set": {"role_id": p.SUPER_USER, "status": "active", "updated_at": now(), "source": "bootstrap"}},
        )
        return held["membership_id"]
    row = _row(account, organization_id, p.ORGANIZATION, organization_id, p.SUPER_USER, (), "bootstrap", "bootstrap")
    await db.memberships.insert_one(dict(row))
    await db.accounts.update_one({"account_id": account["account_id"]}, {"$inc": {"authorization_version": 1}})
    return row["membership_id"]
