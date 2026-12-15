"""The persistent, append-only audit trail.

Events are only ever inserted. No route updates or deletes them, and what is stored is limited
to safe fields: identifiers, roles, statuses and permission names. Credentials, tokens, password
hashes and source content are never recorded.
"""

from datetime import UTC, datetime
from uuid import uuid4

# The only keys that may appear in a stored before/after snapshot.
SAFE_KEYS = frozenset(
    {
        "membership_id",
        "account_id",
        "email",
        "name",
        "role_id",
        "scope_type",
        "scope_id",
        "permissions",
        "restricted_permissions",
        "status",
        "owner_account_id",
        "portfolio_id",
        "project_id",
        "lifecycle_status",
        "client_id",
        "business_unit_id",
        "decision",
        "resource_version",
        "count",
        "expires_at",
        "requirement_id",
        "action_id",
        "assigned_account_id",
        "candidate_id",
        "kind",
    }
)


def safe(state):
    """A snapshot reduced to the allowlisted keys; scalars and lists of strings only."""
    if not state:
        return None
    out = {}
    for key in SAFE_KEYS & set(state):
        value = state[key]
        if isinstance(value, datetime | str | int | bool) or value is None:
            out[key] = value
        elif isinstance(value, list | tuple | set | frozenset):
            out[key] = sorted(str(v) for v in value)[:200]
    return out or None


def actor_role(principal, scope=None):
    """The role that gave the actor authority, for the record. Never inferred from the request."""
    if principal.kind != "account":
        return principal.kind
    grants = principal.grants_at(scope) if scope is not None else principal.grants
    roles = sorted({g.role_id for g in grants})
    return ",".join(roles) or "none"


async def record(
    db,
    principal,
    action,
    *,
    resource_type=None,
    resource_id=None,
    portfolio_id=None,
    project_id=None,
    before=None,
    after=None,
    outcome="success",
    detail="",
    request_id=None,
    scope=None,
):
    """Append one audit event. Returns its identifier."""
    audit_id = "AUD-" + uuid4().hex
    await db.audit_logs.insert_one(
        {
            "audit_id": audit_id,
            "organization_id": principal.organization_id,
            "actor_account_id": principal.account_id or principal.kind,
            "actor_role": actor_role(principal, scope),
            "action": action,
            "outcome": outcome,
            "resource_type": resource_type,
            "resource_id": resource_id,
            "portfolio_id": portfolio_id,
            "project_id": project_id,
            "before": safe(before),
            "after": safe(after),
            "detail": (detail or "")[:500],
            "request_id": request_id,
            "at": datetime.now(UTC),
        }
    )
    return audit_id


def view_query(principal, organization_id):
    """Which audit rows this principal may read, as a MongoDB filter.

    ``audit.read`` at the organization shows the whole trail; at a portfolio or project it shows
    only events recorded against that portfolio or project. Without it, nothing.
    """
    reach = principal.reach("audit.read", organization_id)
    if reach.everything:
        return {"organization_id": organization_id}
    clauses = []
    if reach.portfolios:
        clauses.append({"portfolio_id": {"$in": sorted(reach.portfolios)}})
    if reach.projects:
        clauses.append({"project_id": {"$in": sorted(reach.projects)}})
    if not clauses:
        return {"organization_id": organization_id, "audit_id": "\x00none"}
    return {"organization_id": organization_id, "$or": clauses}


def public(row):
    return {k: v for k, v in row.items() if k != "_id"}


__all__ = ["record", "safe", "view_query", "public"]
