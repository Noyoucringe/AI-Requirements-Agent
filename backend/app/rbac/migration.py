"""Additive, idempotent migration from the administrator/member model to memberships.

Nothing is deleted and no existing value is replaced. The mapping never broadens access, and it
keeps two things apart:

* **Administrative bootstrap.** A legacy administrator becomes an Organization Super User **only**
  when named explicitly by the operator (``--super-user``). That membership carries administrative
  authority and, through the role preset, every permission. Every other legacy administrator becomes an
  organization-level Organization User (view-only) and is reported for review.
* **Legacy content access.** Anyone, administrator or member, who owns a project keeps exactly what
  an owner could do there through an explicitly scoped Business Analyst membership on that project
  (``LEGACY_OWNER_EXTRA``). Nothing organization-wide is inferred from ownership.

Content permissions at organization scope are never granted automatically. An operator who needs a
bootstrap account to work in everybody's projects states it explicitly with ``--grant-content``,
which adds visible, restrictable explicit content permissions to that account's Super User
membership. Projects without a portfolio stay in a clearly identified legacy/unassigned scope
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
    # A retired role definition is removed only when nothing refers to it. A membership that still
    # names it is never silently dropped: it keeps its definition row until it is converted.
    if not await retired_qe_lead_memberships(db):
        await db.roles.delete_one({"role_id": p.RETIRED_QE_LEAD})


async def retired_qe_lead_memberships(db):
    """Read-only: memberships (any status) that still name the retired QE Lead role."""
    found = []
    async for row in db.memberships.find({"role_id": p.RETIRED_QE_LEAD}):
        found.append(
            {
                "membership_id": row["membership_id"],
                "account_id": row.get("account_id"),
                "scope_type": row.get("scope_type"),
                "scope_id": row.get("scope_id"),
                "status": row.get("status"),
                "permissions": sorted(row.get("permissions") or ()),
            }
        )
    return found


async def convert_qe_lead(db, actor_id="migration"):
    """Convert each QE Lead membership to Quality Engineer, keeping exactly its authority.

    The membership gains the five permissions QE Lead added (``QE_LEAD_AUTHORITY``) as explicit
    grants, so nobody loses access and nobody gains approval authority they did not have. They are
    NOT mapped to Reviewer: Reviewer carries ``requirements.review`` and lacks the traceability and
    export permissions. Idempotent; the account's authorization version is bumped so sessions
    pick the change up. Callers on a live database must hold a verified backup first.
    """
    converted = []
    async for row in db.memberships.find({"role_id": p.RETIRED_QE_LEAD}):
        merged = sorted(set(row.get("permissions") or ()) | set(p.QE_LEAD_AUTHORITY))
        await db.memberships.update_one(
            {"_id": row["_id"], "role_id": p.RETIRED_QE_LEAD},
            {
                "$set": {
                    "role_id": p.QUALITY_ENGINEER,
                    "permissions": merged,
                    "converted_from": p.RETIRED_QE_LEAD,
                    "converted_by": actor_id,
                    "updated_at": now(),
                }
            },
        )
        await db.accounts.update_one({"account_id": row.get("account_id")}, {"$inc": {"authorization_version": 1}})
        converted.append(row["membership_id"])
    await seed_roles(db)
    return converted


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


def _describe(account, designated, with_content, owned, rows):
    """What this account keeps, gains and loses, in words an operator can check."""
    legacy = account.get("role") or "administrator"
    email = account["_id"]
    kept = [f"owner permissions on project {name}" for name in owned]
    added, removed = [], []
    if email in designated:
        added.append("Organization Super User (administration of users, portfolios, projects and settings)")
        if with_content:
            added.append("explicit organization-wide content permissions (requested with --grant-content)")
        else:
            removed.append("content access to projects owned by other people (grant it explicitly if needed)")
    elif legacy == "administrator" and owned:
        # An account holds one role: the owner keeps the project role and gains no second one.
        removed.append("administration of users and settings (hold it through an explicit Super User)")
        removed.append("content access to projects owned by other people")
        removed.append("creating new projects on their own authority (now needs a portfolio-level grant)")
    elif legacy == "administrator":
        added.append("Organization User (view-only; delegated administration only once granted)")
        removed.append("administration of users and settings (hold it through an explicit Super User)")
        removed.append("content access to projects owned by other people")
        removed.append("creating new projects on their own authority (now needs a portfolio-level grant)")
    else:
        removed.append("creating new projects on their own authority (now needs a portfolio-level grant)")
    return {
        "email": email,
        "legacy_role": legacy,
        "memberships": [
            {"role_id": r["role_id"], "scope_type": r["scope_type"], "scope_id": r["scope_id"],
             "explicit_permissions": len(r["permissions"])}
            for r in rows if r["account_id"] == account["account_id"]
        ],
        "kept": kept,
        "added": added,
        "removed": removed,
    }


async def plan(db, organization_id, super_users=(), grant_content=()):
    """What the migration would do. Reads only."""
    designated = {e.strip().lower() for e in super_users if e and e.strip()}
    with_content = {e.strip().lower() for e in grant_content if e and e.strip()}
    accounts = await db.accounts.find({}).to_list()
    by_email = {a["_id"]: a for a in accounts}
    missing = sorted(designated - set(by_email))
    if missing:
        raise Problem("Designated Super User account does not exist: " + ", ".join(missing), 422)
    if with_content - designated:
        raise Problem("--grant-content applies only to an account also named with --super-user.", 422)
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

    # Ownership comes first: an account holds one role, so an owner keeps the owner's role.
    owners = {p_["project_id"]: p_.get("owner_account_id") async for p_ in db.projects.find({"organization_id": organization_id})}
    owns = {o for o in owners.values() if o}
    for account in accounts:
        role = account.get("role") or "administrator"
        email = account["_id"]
        # An account that registered itself with a provider is new, not legacy: it waits for an
        # administrator instead of being mapped to a role.
        selfmade = account.get("registration_method") in ("google.com", "microsoft.com") or account.get("onboarded_at")
        if selfmade and email not in designated:
            continue
        if email in designated:
            add(_row(account, organization_id, p.ORGANIZATION, organization_id, p.SUPER_USER,
                     p.CONTENT_PERMISSIONS if email in with_content else (), "bootstrap", "migration"))
            notes["super_users"].append(email)
        elif role == "administrator" and account["account_id"] not in owns:
            add(_row(account, organization_id, p.ORGANIZATION, organization_id, p.ORG_USER, (), "migration", "migration"))
            notes["administrators_to_review"].append(email)
    owned = {}
    async for project in db.projects.find({"organization_id": organization_id}):
        owner = project.get("owner_account_id")
        holder = next((a for a in accounts if a.get("account_id") == owner), None) if owner else None
        if holder is None:
            notes["unowned_projects"].append(project["project_id"])
            continue
        if holder["_id"] in designated:
            # A Super User does not operate as a Business Analyst. The project stays, with its
            # history, and needs an operational assignment by the Super User.
            notes.setdefault("needs_assignment", []).append(project["project_id"])
            continue
        # Ownership is legacy content access, kept apart from any administrative grant above.
        add(_row(holder, organization_id, p.PROJECT, project["project_id"], p.BUSINESS_ANALYST,
                 LEGACY_OWNER_EXTRA, "migration", "migration"))
        owned.setdefault(holder["_id"], []).append(project.get("name") or project["project_id"])
        if (holder.get("role") or "administrator") != "administrator" and holder["_id"] not in designated:
            notes["members_mapped"].append(holder["_id"])
    notes["members_mapped"] = sorted(set(notes["members_mapped"]))
    notes["accounts"] = [
        _describe(a, designated, a["_id"] in with_content, sorted(owned.get(a["_id"], [])), rows) for a in accounts
    ]
    return rows, notes


async def apply(db, organization_id, super_users=(), dry_run=False, grant_content=()):
    """Apply the mapping. Idempotent: a second run creates nothing new.

    A dry run performs only reads: nothing is seeded, created, indexed or marked before the
    ``dry_run`` return below. Every mutation sits after it."""
    rows, notes = await plan(db, organization_id, super_users, grant_content)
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
        "accounts": notes["accounts"],
        "dry_run": dry_run,
    }
    if dry_run:
        return report
    await seed_roles(db)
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
    await backfill_primary_roles(db, organization_id)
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
            "$set": {"rbac_applied_at": now(), "rbac_report": {k: v for k, v in report.items() if k not in ("dry_run", "accounts")}},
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
            await db.accounts.update_one({"account_id": account["account_id"], "primary_role": None}, {"$set": {"primary_role": p.SUPER_USER}})
            return held["membership_id"]
        await db.memberships.update_one(
            {"membership_id": held["membership_id"]},
            {"$set": {"role_id": p.SUPER_USER, "status": "active", "updated_at": now(), "source": "bootstrap"}},
        )
        await db.accounts.update_one({"account_id": account["account_id"]}, {"$set": {"primary_role": p.SUPER_USER}})
        return held["membership_id"]
    row = _row(account, organization_id, p.ORGANIZATION, organization_id, p.SUPER_USER, (), "bootstrap", "bootstrap")
    await db.memberships.insert_one(dict(row))
    await db.accounts.update_one(
        {"account_id": account["account_id"]}, {"$inc": {"authorization_version": 1}, "$set": {"primary_role": p.SUPER_USER}}
    )
    return row["membership_id"]


async def backfill_primary_roles(db, organization_id):
    """Record the one approved role of every account that holds exactly one. Additive, idempotent.

    An account holding several roles is left alone (it fails closed until resolved), and one
    already carrying a primary role is never changed."""
    changed = 0
    ids = await db.memberships.distinct("account_id", {"organization_id": organization_id, "current": True})
    for account_id in ids:
        roles = await db.memberships.distinct(
            "role_id", {"account_id": account_id, "organization_id": organization_id, "current": True}
        )
        if len(roles) != 1:
            continue
        result = await db.accounts.update_one(
            {"account_id": account_id, "primary_role": None}, {"$set": {"primary_role": roles[0]}}
        )
        changed += result.modified_count
    return changed
