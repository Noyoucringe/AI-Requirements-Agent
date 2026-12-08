"""User-level authorization: who is calling, and which projects they may touch.

Project isolation keeps one project's records out of another's. This module adds the second
half: keeping one *account's* projects out of another account's reach. Every project-scoped
query goes through :func:`project_filter`, so a member cannot reach another member's data by
editing a project, analysis or requirement identifier in a request.

The caller is published by the authentication middleware in a context variable rather than
threaded through every signature, so a route that forgets to ask still gets the restriction.
"""

from contextvars import ContextVar

from .models import Problem

ADMINISTRATOR = "administrator"
MEMBER = "member"
ACTIVE = "active"

_caller: ContextVar[dict | None] = ContextVar("qcoe_caller", default=None)


def set_caller(account):
    """Publish the authenticated account for this request. Returns the reset token."""
    if account is None:
        return _caller.set(None)
    return _caller.set(
        {
            "email": account["_id"],
            "account_id": account.get("account_id"),
            "role": account.get("role") or ADMINISTRATOR,
            "status": account.get("status") or ACTIVE,
        }
    )


def reset_caller(token):
    _caller.reset(token)


def caller():
    return _caller.get()


def is_administrator():
    """True when there is no enforced caller (authentication disabled) or they administer."""
    who = caller()
    return who is None or who["role"] == ADMINISTRATOR


def account_id():
    who = caller()
    return who["account_id"] if who else None


def require_administrator():
    if not is_administrator():
        raise Problem("This operation is restricted to workspace administrators.", 403)


def project_filter():
    """Query terms that limit a projects query to what the caller may see.

    Administrators see the whole workspace, including projects created before ownership
    existed. A member sees only projects they own, and nothing else — an unowned project is
    not theirs by default.
    """
    if is_administrator():
        return {}
    owner = account_id()
    if not owner:
        # A member without a stable identifier can own nothing; show them nothing rather than
        # falling back to the whole workspace.
        return {"owner_account_id": "\x00none"}
    return {"owner_account_id": owner}


async def visible_project_ids(db, org_id):
    """Project identifiers the caller may use, or None when they may use all of them."""
    if is_administrator():
        return None
    rows = await db.projects.find(
        {"organization_id": org_id, **project_filter()}, {"project_id": 1}
    ).to_list()
    return [row["project_id"] for row in rows]


def restrict_projects(query, ids):
    """Add a project restriction to a query unless the caller may use every project."""
    if ids is None:
        return query
    existing = query.get("project_id")
    if isinstance(existing, str):
        return query if existing in ids else {**query, "project_id": "\x00none"}
    return {**query, "project_id": {"$in": ids}}
