"""Identity, workspaces and access administration.

``GET /api/access/me`` is the typed source of truth for what the signed-in person may see and
do. The frontend renders from it, but every route re-checks on the server: capabilities improve
the interface, they never replace authorization.
"""

import re
from typing import Literal

from fastapi import APIRouter, Depends, Query, Request

from ..access import Authorize, principal_of
from ..db import now
from ..federated import identities_of
from ..models import Problem, Short, Strict
from ..rbac import ResourceScope, audit, migration, onboarding, service
from ..rbac import permissions as p

router = APIRouter(prefix="/api/access")

Family = Literal["organization_users", "portfolio_users", "project_users"]


def request_id(request):
    return getattr(request.state, "request_id", None)


async def project_rows(db, who):
    """Projects the caller can read, with the permissions they hold on each."""
    rows = await db.projects.find(
        who.project_query("projects.read", who.organization_id),
        {"_id": 0, "project_id": 1, "name": 1, "portfolio_id": 1, "lifecycle_status": 1, "legacy_unassigned": 1},
    ).sort("name", 1).to_list()
    out = []
    for row in rows:
        scope = ResourceScope(who.organization_id, row.get("portfolio_id"), row["project_id"])
        out.append(
            {
                "project_id": row["project_id"],
                "name": row["name"],
                "portfolio_id": row.get("portfolio_id"),
                "lifecycle_status": row.get("lifecycle_status", "active"),
                "unassigned": row.get("portfolio_id") is None,
                "permissions": sorted(who.permissions_at(scope)),
            }
        )
    return out


async def portfolio_rows(db, who):
    reach = who.reach("portfolios.read", who.organization_id)
    query = {"organization_id": who.organization_id}
    if not reach.everything:
        query["portfolio_id"] = {"$in": sorted(reach.portfolios) or ["\x00none"]}
    rows = await db.portfolios.find(query, {"_id": 0, "portfolio_id": 1, "name": 1, "status": 1}).sort("name", 1).to_list()
    return [
        dict(row, permissions=sorted(who.permissions_at(ResourceScope(who.organization_id, row["portfolio_id"]))))
        for row in rows
    ]


@router.get("/me", dependencies=[Depends(Authorize())])
async def me(request: Request):
    who = principal_of(request)
    store = request.app.state.store
    db = store.db
    org = store.organization
    account = None
    if who.kind == "account":
        account = await db.accounts.find_one({"account_id": who.account_id})
    memberships = []
    for grant in who.grants:
        if who.kind != "account":
            continue
        definition = p.role(grant.role_id)
        memberships.append(
            {
                "membership_id": grant.membership_id,
                "role_id": grant.role_id,
                "role_label": definition.label if definition else grant.role_id,
                "scope_type": grant.scope_type,
                "scope_id": grant.scope_id,
                "scope_name": await service.scope_name(db, grant.scope_type, grant.scope_id, org),
                "permissions": sorted(grant.permissions),
            }
        )
    org_scope = ResourceScope(who.organization_id)
    personas = who.personas() if who.kind == "account" else ["organization_admin"]
    preference = await db.user_preferences.find_one({"_id": who.account_id}) if who.kind == "account" else None
    # The workspace follows the one approved role. A stored preference can never choose it.
    workspace = personas[0] if personas else None
    workspaces = who.workspaces() if who.kind == "account" else []
    ids = [w["role_id"] for w in workspaces]
    workspace_role = ids[0] if ids else None
    access = (
        await onboarding.access_state(db, who.organization_id, account, who)
        if account
        else {"state": "active", "message": ""}
    )
    return {
        "account": {
            "account_id": who.account_id,
            "email": who.email,
            "name": who.name,
            "status": who.status,
            "providers": [row["provider"] for row in identities_of(account)] if account else [],
        },
        "organization": {"organization_id": org["organization_id"], "name": org["name"]},
        "trusted": who.kind if who.trusted else None,
        "pending_access": who.pending,
        # Derived from stored records on every request; authentication is a separate matter.
        "access": access,
        # Optional parts of the server, so the client offers only what is actually mounted.
        "features": {"functional_tests": getattr(request.app.state, "functional", None) is not None},
        "migration_required": await migration.pending(db),
        "memberships": memberships,
        "personas": personas,
        "workspace": workspace,
        # Exactly one workspace: the one approved role. There is nothing to switch to.
        "workspaces": workspaces,
        "workspace_role": workspace_role,
        "capabilities": {
            "organization": sorted(who.permissions_at(org_scope)),
            "portfolios": await portfolio_rows(db, who),
            "projects": await project_rows(db, who),
        },
        "preferences": {"theme": (preference or {}).get("theme")},
    }


class Preference(Strict):
    theme: Literal["light", "dark"]


@router.put("/preferences", dependencies=[Depends(Authorize())])
async def set_preferences(body: Preference, request: Request):
    """Personal interface preferences only. Provider settings and limits are not stored here."""
    who = principal_of(request)
    if who.kind != "account":
        raise Problem("Preferences belong to a signed-in account.", 400)
    await request.app.state.store.db.user_preferences.update_one(
        {"_id": who.account_id}, {"$set": {"theme": body.theme, "updated_at": now()}}, upsert=True
    )
    return {"theme": body.theme}


@router.get("/roles", dependencies=[Depends(Authorize(member=True))])
async def roles(request: Request):
    """The role catalogue, marking the roles the caller's own roles may assign."""
    who = principal_of(request)
    # A role is assignable only through a membership that also holds that role family's create
    # permission, the same rule check_admin enforces. This is advisory: the server decides again.
    assignable = {
        role_id
        for grant in who.grants
        if p.role(grant.role_id)
        for role_id in p.role(grant.role_id).assignable
        if p.family_permission(role_id, "create") in grant.permissions
    }
    return [
        {
            "role_id": r.role_id,
            "label": r.label,
            "description": r.description,
            "family": r.family,
            "scope_types": list(r.scope_types),
            "protected": r.protected,
            "assignable": r.role_id in assignable,
            "presets": {k: sorted(v) for k, v in r.presets.items()},
        }
        for r in p.ROLES.values()
    ]


@router.get("/permissions", dependencies=[Depends(Authorize(member=True))])
async def permission_registry():
    return {
        "groups": {name: list(items) for name, items in p.PERMISSION_GROUPS.items()},
        "descriptions": p.PERMISSIONS,
        "content": sorted(p.CONTENT_PERMISSIONS),
    }


@router.get("/users", dependencies=[Depends(Authorize(member=True))])
async def users(
    request: Request,
    family: Family,
    scope_type: Literal["organization", "portfolio", "project"] | None = None,
    scope_id: str | None = Query(None, max_length=80),
    q: str = Query("", max_length=120),
    status: str = Query("", max_length=20),
):
    who = principal_of(request)
    store = request.app.state.store
    return await service.list_access(
        store.db, who, store.organization, family, scope_type=scope_type, scope_id=scope_id, q=q, status=status
    )


class Grant(Strict):
    name: Short
    email: Short
    role_id: str
    scope_type: Literal["organization", "portfolio", "project"]
    scope_id: str
    permissions: list[str] = []
    restricted_permissions: list[str] = []


@router.post("/users", status_code=201, dependencies=[Depends(Authorize(member=True))])
async def create_user(body: Grant, request: Request):
    who = principal_of(request)
    store = request.app.state.store
    return await service.grant_access(
        store.db, who, store.organization, email=body.email, name=body.name, role_id=body.role_id,
        scope_type=body.scope_type, scope_id=body.scope_id, permissions=body.permissions,
        restricted=body.restricted_permissions, request_id=request_id(request),
    )


class Change(Strict):
    role_id: str | None = None
    permissions: list[str] | None = None
    restricted_permissions: list[str] | None = None


@router.put("/memberships/{membership_id}", dependencies=[Depends(Authorize(member=True))])
async def update_membership(membership_id: str, body: Change, request: Request):
    who = principal_of(request)
    store = request.app.state.store
    return await service.change_access(
        store.db, who, store.organization, membership_id, "update_permissions",
        permissions=body.permissions, restricted=body.restricted_permissions, role_id=body.role_id,
        request_id=request_id(request),
    )


@router.post("/memberships/{membership_id}/revoke", dependencies=[Depends(Authorize(member=True))])
async def revoke(membership_id: str, request: Request):
    store = request.app.state.store
    return await service.change_access(
        store.db, principal_of(request), store.organization, membership_id, "revoke", request_id=request_id(request)
    )


@router.post("/memberships/{membership_id}/restore", dependencies=[Depends(Authorize(member=True))])
async def restore(membership_id: str, request: Request):
    store = request.app.state.store
    return await service.change_access(
        store.db, principal_of(request), store.organization, membership_id, "restore", request_id=request_id(request)
    )


@router.delete("/memberships/{membership_id}", dependencies=[Depends(Authorize(member=True))])
async def remove(membership_id: str, request: Request):
    store = request.app.state.store
    return await service.change_access(
        store.db, principal_of(request), store.organization, membership_id, "remove_access",
        request_id=request_id(request),
    )


@router.post("/invitations/redeem", dependencies=[Depends(Authorize())])
async def redeem_own_invitations(request: Request):
    """Redeem invitations addressed to the signed-in account's own verified email.

    The address comes from the server-side account, never from the request. An invitation is
    re-validated first (issuer still authorized, scope and role intact); one that fails is marked
    invalid. Accounts whose address no provider has verified redeem nothing."""
    who = principal_of(request)
    store = request.app.state.store
    account = await store.db.accounts.find_one({"account_id": who.account_id}) if who.kind == "account" else None
    if not account:
        raise Problem("Sign in with an account to redeem an invitation.", 403)
    if not service.verified_identity(account):
        raise Problem("Link a verified identity for this email address before redeeming an invitation.", 403)
    created = await service.redeem_invitations(store.db, account, who.organization_id)
    return {"redeemed": [{"membership_id": m["membership_id"], "role_id": m["role_id"],
                          "scope_type": m["scope_type"], "scope_id": m["scope_id"]} for m in created]}


@router.delete("/invitations/{invitation_id}", dependencies=[Depends(Authorize(member=True))])
async def cancel_invitation(invitation_id: str, request: Request):
    store = request.app.state.store
    return await service.cancel_invitation(
        store.db, principal_of(request), store.organization, invitation_id, request_id(request)
    )


@router.post("/accounts/{account_id}/deactivate", dependencies=[Depends(Authorize("organization_users.revoke"))])
async def deactivate(account_id: str, request: Request):
    store = request.app.state.store
    return await service.set_account_active(
        store.db, principal_of(request), store.organization, account_id, False, request_id(request)
    )


@router.post("/accounts/{account_id}/activate", dependencies=[Depends(Authorize("organization_users.restore"))])
async def activate(account_id: str, request: Request):
    store = request.app.state.store
    return await service.set_account_active(
        store.db, principal_of(request), store.organization, account_id, True, request_id(request)
    )


@router.get("/audit", dependencies=[Depends(Authorize(member=True))])
async def audit_history(
    request: Request,
    limit: int = Query(100, ge=1, le=500),
    action: str = Query("", max_length=60),
    project_id: str | None = Query(None, max_length=80),
):
    """Audit events the caller may read, newest first. Read-only: nothing here edits history."""
    who = principal_of(request)
    store = request.app.state.store
    query = audit.view_query(who, who.organization_id)
    if action:
        query["action"] = {"$regex": "^" + re.escape(action)}
    if project_id:
        query["project_id"] = project_id
    rows = await store.db.audit_logs.find(query, {"_id": 0}).sort("at", -1).limit(limit).to_list()
    return rows


class Scope(Strict):
    scope_type: Literal["organization", "portfolio", "project"]
    scope_id: Short


class Assignment(Strict):
    role_id: str
    scopes: list[Scope] = []
    permissions: list[str] = []
    restricted_permissions: list[str] = []


@router.get("/pending", dependencies=[Depends(Authorize("organization_users.create"))])
async def pending(
    request: Request,
    view: Literal["pending", "assigned", "all"] = "pending",
    q: str = Query("", max_length=120),
    limit: int = Query(50, ge=1, le=200),
    skip: int = Query(0, ge=0, le=100000),
):
    """Accounts waiting for a role (and, optionally, those assigned through onboarding).

    Derived from the accounts themselves, not from notifications, so nothing can be missed."""
    who = principal_of(request)
    store = request.app.state.store
    return await onboarding.pending_accounts(
        store.db, who.organization_id, view=view, q=q, limit=limit, skip=skip
    )


@router.post("/accounts/{account_id}/assign-role", dependencies=[Depends(Authorize("organization_users.create"))])
async def assign_role(account_id: str, body: Assignment, request: Request):
    """Give a waiting account its one role and resources. The server re-checks every rule."""
    who = principal_of(request)
    store = request.app.state.store
    return await onboarding.assign_role(
        store.db, who, store.organization, account_id, role_id=body.role_id,
        scopes=[s.model_dump() for s in body.scopes], permissions=body.permissions,
        restricted=body.restricted_permissions, request_id=request_id(request),
    )
