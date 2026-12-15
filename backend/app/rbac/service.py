"""Membership administration with delegation boundaries, built on the permission registry.

Every operation here re-derives the caller's authority from the :class:`Principal` that the
server resolved; nothing is taken from the request body except the *target* of the change. The
rules, in the order they are enforced:

1. the target scope exists in the caller's organization (the caller cannot probe other scopes);
2. the caller may *see* that scope's users, otherwise the answer is "not found";
3. the caller holds the administration permission for the target role's family at that scope,
   for example ``project_users.create`` on the project (or its portfolio, or the organization);
4. the target role is one the caller's own role may assign: nobody can create or alter a role
   equal to or above their own, and the Organization Super User role is never assignable here;
5. explicit permissions stay inside what the caller's role may delegate;
6. nobody changes their own access, so a permission change can never elevate the actor.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from pymongo import ReturnDocument
from pymongo.errors import DuplicateKeyError

from ..models import Problem
from . import audit
from . import permissions as p
from .principal import ACTIVE, ResourceScope, resolve

INVITATION_DAYS = 14
OPERATIONS = ("read", "create", "update_permissions", "revoke", "restore", "remove_access")


def now():
    return datetime.now(UTC)


def normalize_email(value):
    email = (value or "").strip().lower()
    if "@" not in email or len(email) > 254 or any(c.isspace() for c in email):
        raise Problem("Enter a valid email address.", 422)
    return email


async def scope_of(db, organization_id, scope_type, scope_id):
    """The :class:`ResourceScope` for a stored scope, or None when it is not in the organization."""
    if scope_type == p.ORGANIZATION:
        return ResourceScope(organization_id) if scope_id == organization_id else None
    if scope_type == p.PORTFOLIO:
        row = await db.portfolios.find_one({"portfolio_id": scope_id, "organization_id": organization_id}, {"_id": 1})
        return ResourceScope(organization_id, portfolio_id=scope_id) if row else None
    if scope_type == p.PROJECT:
        row = await db.projects.find_one(
            {"project_id": scope_id, "organization_id": organization_id}, {"portfolio_id": 1}
        )
        if row:
            return ResourceScope(organization_id, row.get("portfolio_id"), scope_id)
    return None


async def scope_name(db, scope_type, scope_id, organization):
    if scope_type == p.ORGANIZATION:
        return organization.get("name", "Organization")
    collection, key = ("portfolios", "portfolio_id") if scope_type == p.PORTFOLIO else ("projects", "project_id")
    row = await db[collection].find_one({key: scope_id}, {"name": 1})
    return (row or {}).get("name", scope_id)


def qualifying_grants(actor, scope, needed):
    """The actor's memberships that apply at ``scope`` **and themselves hold** ``needed``.

    Administrative authority, assignable roles and delegable permissions are always taken from the
    same membership. A permission held through one membership is never paired with the delegation
    capabilities of another, so holding an extra view-only membership cannot widen what a person
    may administer.
    """
    return tuple(grant for grant in actor.grants_at(scope) if needed in grant.permissions)


def assignable_roles(actor, scope, needed):
    """Role identifiers the actor may assign at this scope through a membership holding ``needed``."""
    roles = set()
    for grant in qualifying_grants(actor, scope, needed):
        definition = p.role(grant.role_id)
        if definition:
            roles |= definition.assignable
    return roles


def delegable_permissions(actor, scope, needed):
    """Explicit content permissions the actor may include in a grant at this scope, taken only
    from memberships that hold ``needed``. Holding them personally is not required: delegating a
    content permission and exercising it are separate authorities."""
    found = set()
    for grant in qualifying_grants(actor, scope, needed):
        definition = p.role(grant.role_id)
        if definition:
            found |= definition.delegable
    return found


ONE_ROLE = "Each account holds one approved role. This person already holds a different role; their role must be retired first."


async def held_roles(db, organization_id, account_id, ignore_membership=None):
    """Distinct roles among the account's memberships that are in force or revoked (not removed)."""
    query = {"account_id": account_id, "organization_id": organization_id, "current": True}
    if ignore_membership:
        query["membership_id"] = {"$ne": ignore_membership}
    return set(await db.memberships.distinct("role_id", query))


async def bind_primary_role(db, organization_id, account, role_id):
    """Record the account's one approved role, atomically, or refuse when it holds another.

    Memberships may be held at many scopes, but only under a single role. The conditional update
    is what decides between two concurrent grants of different roles: exactly one can set the field.
    """
    others = await held_roles(db, organization_id, account["account_id"]) - {role_id}
    if others:
        raise Problem(ONE_ROLE, 409)
    bound = await db.accounts.update_one(
        {"account_id": account["account_id"], "$or": [{"primary_role": None}, {"primary_role": role_id}]},
        {"$set": {"primary_role": role_id, "updated_at": now()}},
    )
    if not bound.matched_count:
        raise Problem(ONE_ROLE, 409)


def validate_target(role_id, scope_type, permissions, restricted):
    definition = p.role(role_id)
    if definition is None:
        raise Problem("That role does not exist.", 422)
    if scope_type not in definition.scope_types:
        raise Problem(f"{definition.label} cannot be held at {scope_type} scope.", 422)
    permissions, restricted = list(dict.fromkeys(permissions or ())), list(dict.fromkeys(restricted or ()))
    unknown = [x for x in (*permissions, *restricted) if x not in p.ALL_PERMISSIONS]
    if unknown:
        raise Problem("Unknown permission identifier.", 422)
    if any(x not in p.CONTENT_PERMISSIONS for x in permissions):
        raise Problem("Administrative permissions come from a role and cannot be granted one by one.", 422)
    return definition, permissions, restricted


def check_admin(actor, operation, role_id, scope, *, target_account_id=None, permissions=(), restricted=()):
    """None when the actor may perform ``operation`` on a membership of ``role_id`` at ``scope``,
    otherwise the reason it is refused. Pure: no database access."""
    if not actor.active:
        return "This account is not active."
    definition = p.role(role_id)
    if definition is None:
        return "That role does not exist."
    needed = p.family_permission(role_id, operation)
    if not actor.allows(needed, scope):
        return "You do not have permission to manage this access."
    if target_account_id and target_account_id == actor.account_id:
        return "You cannot change your own access."
    if role_id == p.SUPER_USER:
        return "The Organization Super User role is assigned only through the server bootstrap."
    if role_id not in assignable_roles(actor, scope, needed):
        return "Your role cannot manage access of that role."
    extra = set(permissions)
    if extra and not extra <= delegable_permissions(actor, scope, needed):
        return "You cannot grant permissions beyond your own delegation boundary."
    return None


def row_view(row, account, role_label, name, organization_id):
    effective = p.effective(
        row["role_id"], row["scope_type"], row.get("permissions") or (), row.get("restricted_permissions") or ()
    )
    status = row["status"]
    if account and (account.get("status") or ACTIVE) != ACTIVE and status == "active":
        status = "deactivated"
    return {
        "kind": "membership",
        "id": row["membership_id"],
        "membership_id": row["membership_id"],
        "account_id": row["account_id"],
        "name": (account or {}).get("name") or "",
        "email": (account or {}).get("_id") or "",
        "role_id": row["role_id"],
        "role_label": role_label,
        "scope_type": row["scope_type"],
        "scope_id": row["scope_id"],
        "scope_name": name,
        "status": status,
        "permissions": sorted(effective),
        "granted_permissions": sorted(row.get("permissions") or ()),
        "restricted_permissions": sorted(row.get("restricted_permissions") or ()),
        "source": row.get("source", "manual"),
        "created_at": row["created_at"],
        "granted_by": row.get("granted_by"),
    }


async def _bump(db, account_id):
    await db.accounts.update_one({"account_id": account_id}, {"$inc": {"authorization_version": 1}})


async def grant_access(db, actor, organization, *, email, name, role_id, scope_type, scope_id, permissions=(),
                       restricted=(), request_id=None, source="manual"):
    """Give a person a role at a scope. An existing account gets the membership immediately; an
    unknown address gets a pending invitation that is redeemed when that verified email registers.
    """
    organization_id = organization["organization_id"]
    definition, permissions, restricted = validate_target(role_id, scope_type, permissions, restricted)
    email = normalize_email(email)
    scope = await scope_of(db, organization_id, scope_type, scope_id)
    if scope is None:
        raise Problem("That scope was not found.", 404)
    # The caller must at least be able to see the users of this scope to learn it exists.
    if not actor.allows(p.family_permission(role_id, "read"), scope):
        raise Problem("That scope was not found.", 404)
    account = await db.accounts.find_one({"_id": email})
    reason = check_admin(
        actor, "create", role_id, scope,
        target_account_id=(account or {}).get("account_id"),
        permissions=permissions, restricted=restricted,
    )
    resource = {"role_id": role_id, "scope_type": scope_type, "scope_id": scope_id, "email": email}
    if reason:
        await audit.record(db, actor, "access.grant", resource_type="membership", outcome="denied",
                           after=resource, detail=reason, request_id=request_id, scope=scope,
                           **_scope_ids(scope))
        raise Problem(reason, 403)
    if account is None:
        return await _invite(db, actor, organization_id, email, name, definition, scope_type, scope_id, scope,
                             permissions, restricted, request_id)
    await bind_primary_role(db, organization_id, account, role_id)
    t = now()
    row = {
        "membership_id": "MEM-" + uuid4().hex,
        "account_id": account["account_id"],
        "organization_id": organization_id,
        "scope_type": scope_type,
        "scope_id": scope_id,
        "role_id": role_id,
        "permissions": permissions,
        "restricted_permissions": restricted,
        "status": "active",
        "current": True,
        "source": source,
        "granted_by": actor.account_id or actor.kind,
        "created_at": t,
        "updated_at": t,
    }
    try:
        await db.memberships.insert_one(dict(row))
    except DuplicateKeyError:
        raise Problem("This person already has access at that scope. Change or restore it instead.", 409) from None
    await _bump(db, account["account_id"])
    await audit.record(
        db, actor, "access.grant", resource_type="membership", resource_id=row["membership_id"],
        after=dict(row, email=email), request_id=request_id, scope=scope, **_scope_ids(scope),
    )
    return {"kind": "membership", "id": row["membership_id"], "pending": False}


def _scope_ids(scope):
    return {"portfolio_id": scope.portfolio_id, "project_id": scope.project_id}


async def _invite(db, actor, organization_id, email, name, definition, scope_type, scope_id, scope, permissions,
                  restricted, request_id):
    existing = await db.invitations.find_one(
        {"organization_id": organization_id, "email": email, "scope_type": scope_type, "scope_id": scope_id,
         "status": "pending", "expires_at": {"$gt": now()}}
    )
    if existing:
        raise Problem("An invitation for this person and scope is already pending.", 409)
    t = now()
    row = {
        "invitation_id": "INV-" + uuid4().hex,
        "organization_id": organization_id,
        "email": email,
        "name": (name or "").strip()[:240],
        "role_id": definition.role_id,
        "scope_type": scope_type,
        "scope_id": scope_id,
        "permissions": permissions,
        "restricted_permissions": restricted,
        "status": "pending",
        "issued_by": actor.account_id or actor.kind,
        "created_at": t,
        "expires_at": t + timedelta(days=INVITATION_DAYS),
    }
    await db.invitations.insert_one(dict(row))
    await audit.record(
        db, actor, "access.invite", resource_type="invitation", resource_id=row["invitation_id"],
        after=dict(row, role_id=definition.role_id), request_id=request_id, scope=scope, **_scope_ids(scope),
    )
    # No email is sent: the address is pre-authorized and takes effect when it signs in.
    return {"kind": "invitation", "id": row["invitation_id"], "pending": True}


def verified_identity(account):
    """True when the account's address was verified by an identity provider it has linked.

    An address typed by an operator is not verified by the person. Redemption needs the person
    to have proven control of the invited address: a linked provider identity carrying that exact
    email, on an account whose address is marked verified."""
    if not account or account.get("email_verified") is not True:
        return False
    return any((i.get("email") or "").lower() == account["_id"] for i in account.get("identities") or ())


async def invitation_problem(db, inv, organization_id):
    """Why a pending invitation can no longer be redeemed, or None when it still can.

    Evaluated from current state every time, never from what was true when it was issued: the
    issuer must still be an active account that holds the administration permission at the scope,
    and the role and every explicit permission must still be inside what that issuer may assign
    and delegate there, through one qualifying membership (the same ``check_admin`` rules a live
    grant faces). The scope must still exist inside the organization."""
    if inv.get("status") != "pending":
        return "The invitation is no longer pending."
    expires = inv["expires_at"]
    if (expires if expires.tzinfo else expires.replace(tzinfo=UTC)) <= now():
        return "The invitation has expired."
    definition = p.role(inv.get("role_id"))
    if definition is None or inv.get("scope_type") not in definition.scope_types:
        return "The invited role no longer exists at that scope type."
    scope = await scope_of(db, organization_id, inv["scope_type"], inv["scope_id"])
    if scope is None:
        return "The invited scope no longer exists."
    issuer = await db.accounts.find_one({"account_id": inv.get("issued_by")}) if inv.get("issued_by") else None
    if issuer is None:
        # A server-side or local-operator issuer has no account whose authority can be checked.
        return "The issuer is not an account whose authority can be checked."
    if (issuer.get("status") or ACTIVE) != ACTIVE:
        return "The issuer's account is no longer active."
    permissions, restricted = inv.get("permissions") or [], inv.get("restricted_permissions") or []
    try:
        validate_target(inv["role_id"], inv["scope_type"], permissions, restricted)
    except Problem as exc:
        return exc.message
    authority = await resolve(db, issuer, organization_id)
    return check_admin(authority, "create", inv["role_id"], scope, permissions=permissions, restricted=restricted)


async def _invalidate(db, inv, reason, organization_id):
    result = await db.invitations.update_one(
        {"invitation_id": inv["invitation_id"], "status": "pending"},
        {"$set": {"status": "invalid", "invalid_reason": reason[:240], "invalidated_at": now()}},
    )
    if result.modified_count:
        scope = await scope_of(db, organization_id, inv["scope_type"], inv["scope_id"])
        await audit.record(
            db, _SystemActor(organization_id), "access.invitation_invalidated", resource_type="invitation",
            resource_id=inv["invitation_id"], outcome="denied", detail=reason, after={"email": inv["email"]},
            **(_scope_ids(scope) if scope else {}),
        )
    return bool(result.modified_count)


async def valid_invitation_exists(db, email, organization_id):
    """Whether this address holds an invitation that could still be redeemed right now."""
    async for inv in db.invitations.find(
        {"organization_id": organization_id, "email": email, "status": "pending", "expires_at": {"$gt": now()}}
    ):
        if await invitation_problem(db, inv, organization_id) is None:
            return True
    return False


async def invalidate_issued_by(db, organization_id, account_id):
    """Re-check every pending invitation an account issued, after its authority may have changed.
    Returns the number invalidated."""
    count = 0
    async for inv in db.invitations.find(
        {"organization_id": organization_id, "issued_by": account_id, "status": "pending"}
    ):
        problem = await invitation_problem(db, inv, organization_id)
        if problem and await _invalidate(db, inv, problem, organization_id):
            count += 1
    return count


async def invalidate_for_scope(db, organization_id, scope_type, scope_id, reason):
    """Invalidate pending invitations to a scope that is going away."""
    count = 0
    async for inv in db.invitations.find(
        {"organization_id": organization_id, "scope_type": scope_type, "scope_id": scope_id, "status": "pending"}
    ):
        if await _invalidate(db, inv, reason, organization_id):
            count += 1
    return count


async def redeem_invitations(db, account, organization_id):
    """Turn pending invitations for this account's verified address into memberships.

    Only an active account whose address a linked identity provider verified may redeem. Each
    invitation is re-validated first (issuer, delegation, role, scope); one that fails is marked
    ``invalid`` with the reason, never ``redeemed``. Returns the memberships created."""
    created = []
    if (account.get("status") or ACTIVE) != ACTIVE or not account.get("account_id") or not verified_identity(account):
        return created
    async for inv in db.invitations.find(
        {"organization_id": organization_id, "email": account["_id"], "status": "pending", "expires_at": {"$gt": now()}}
    ):
        problem = await invitation_problem(db, inv, organization_id)
        if problem:
            await _invalidate(db, inv, problem, organization_id)
            continue
        # Claim first so two concurrent redemptions cannot both succeed.
        claimed = await db.invitations.find_one_and_update(
            {"invitation_id": inv["invitation_id"], "status": "pending"},
            {"$set": {"status": "redeemed", "redeemed_at": now(), "redeemed_by": account["account_id"]}},
        )
        if not claimed:
            continue
        scope = await scope_of(db, organization_id, inv["scope_type"], inv["scope_id"])
        try:
            await bind_primary_role(db, organization_id, account, inv["role_id"])
        except Problem:
            await db.invitations.update_one(
                {"invitation_id": inv["invitation_id"]},
                {"$set": {"status": "invalid", "invalid_reason": "The account already holds a different role.",
                          "invalidated_at": now()}, "$unset": {"redeemed_at": "", "redeemed_by": ""}},
            )
            continue
        t = now()
        row = {
            "membership_id": "MEM-" + uuid4().hex,
            "account_id": account["account_id"],
            "organization_id": organization_id,
            "scope_type": inv["scope_type"],
            "scope_id": inv["scope_id"],
            "role_id": inv["role_id"],
            "permissions": inv.get("permissions") or [],
            "restricted_permissions": inv.get("restricted_permissions") or [],
            "status": "active",
            "current": True,
            "source": "invitation",
            "granted_by": inv["issued_by"],
            "created_at": t,
            "updated_at": t,
        }
        try:
            await db.memberships.insert_one(dict(row))
        except DuplicateKeyError:
            # Nothing was granted, so it must not read as redeemed.
            await db.invitations.update_one(
                {"invitation_id": inv["invitation_id"]},
                {"$set": {"status": "invalid", "invalid_reason": "The account already has access at that scope.",
                          "invalidated_at": now()}, "$unset": {"redeemed_at": "", "redeemed_by": ""}},
            )
            continue
        created.append(row)
        await audit.record(
            db, _SystemActor(organization_id), "access.redeem", resource_type="membership",
            resource_id=row["membership_id"], after=dict(row, email=account["_id"]),
            **_scope_ids(scope),
        )
    if created:
        await _bump(db, account["account_id"])
    return created


class _SystemActor:
    """Audit identity for server-side steps that no person performs (invitation redemption)."""

    kind = "system"
    account_id = None

    def __init__(self, organization_id):
        self.organization_id = organization_id

    def grants_at(self, scope):
        return ()

    grants = ()


async def _load(db, actor, organization_id, membership_id):
    row = await db.memberships.find_one(
        {"membership_id": membership_id, "organization_id": organization_id, "current": True}
    )
    if not row:
        raise Problem("That access record was not found.", 404)
    scope = await scope_of(db, organization_id, row["scope_type"], row["scope_id"])
    if scope is None or not actor.allows(p.family_permission(row["role_id"], "read"), scope):
        raise Problem("That access record was not found.", 404)
    return row, scope


async def change_access(db, actor, organization, membership_id, operation, *, permissions=None, restricted=None,
                        role_id=None, request_id=None):
    """Update permissions/role, revoke, restore or remove one membership."""
    organization_id = organization["organization_id"]
    row, scope = await _load(db, actor, organization_id, membership_id)
    target_role = row["role_id"]
    new_permissions = list(row.get("permissions") or ())
    new_restricted = list(row.get("restricted_permissions") or ())
    update = {}
    if operation == "update_permissions":
        if role_id and role_id != target_role:
            _, _, _ = validate_target(role_id, row["scope_type"], (), ())
            # The new role must also be one the actor may assign.
            reason = check_admin(actor, operation, role_id, scope, target_account_id=row["account_id"])
            if reason:
                await _denied(db, actor, row, scope, operation, reason, request_id)
            # A role change is allowed only while the account holds nothing under another role.
            if await held_roles(db, organization_id, row["account_id"], ignore_membership=membership_id) - {role_id}:
                raise Problem(ONE_ROLE, 409)
            update["role_id"] = role_id
        if permissions is not None:
            new_permissions = permissions
        if restricted is not None:
            new_restricted = restricted
        _, new_permissions, new_restricted = validate_target(
            update.get("role_id", target_role), row["scope_type"], new_permissions, new_restricted
        )
        update.update(permissions=new_permissions, restricted_permissions=new_restricted)
        needs = [x for x in new_permissions if x not in (row.get("permissions") or ())]
        reason = check_admin(actor, operation, target_role, scope, target_account_id=row["account_id"], permissions=needs)
    elif operation == "revoke":
        if row["status"] != "active":
            raise Problem("That access is not active.", 409)
        update = {"status": "revoked", "revoked_at": now(), "revoked_by": actor.account_id or actor.kind}
        reason = check_admin(actor, operation, target_role, scope, target_account_id=row["account_id"])
    elif operation == "restore":
        if row["status"] != "revoked":
            raise Problem("That access is not revoked.", 409)
        update = {"status": "active", "restored_at": now()}
        reason = check_admin(actor, operation, target_role, scope, target_account_id=row["account_id"])
    elif operation == "remove_access":
        update = {"status": "removed", "current": False, "removed_at": now()}
        reason = check_admin(actor, operation, target_role, scope, target_account_id=row["account_id"])
    else:
        raise Problem("Unknown operation.", 422)
    if reason:
        await _denied(db, actor, row, scope, operation, reason, request_id)
    update["updated_at"] = now()
    # Guard on the state that was authorized so a concurrent change cannot be overwritten.
    result = await db.memberships.find_one_and_update(
        {"membership_id": membership_id, "status": row["status"], "updated_at": row["updated_at"]},
        {"$set": update},
        return_document=ReturnDocument.AFTER,
    )
    if result is None:
        raise Problem("This access record changed. Reload and try again.", 409)
    if update.get("role_id"):
        await db.accounts.update_one({"account_id": row["account_id"]}, {"$set": {"primary_role": update["role_id"]}})
    await _bump(db, row["account_id"])
    # The person's authority may have changed: invitations they issued are re-checked at once.
    await invalidate_issued_by(db, organization_id, row["account_id"])
    await _sync_portfolio_owner(db, row, result)
    await audit.record(
        db, actor, f"access.{operation}", resource_type="membership", resource_id=membership_id,
        before=row, after=result, request_id=request_id, scope=scope, **_scope_ids(scope),
    )
    return {"id": membership_id, "status": result["status"]}


async def _sync_portfolio_owner(db, before, after):
    """Keep a portfolio's primary-owner link consistent with the Portfolio Owner membership.

    The link is a convenience pointer, never an authority; access comes only from memberships.
    When the owner's membership stops being active or current, the pointer is cleared so the
    portfolio shows no owner rather than a person who can no longer act as one. Restoring the
    membership re-links it only while the portfolio still has no owner."""
    if before.get("role_id") != p.PORTFOLIO_OWNER or before.get("scope_type") != p.PORTFOLIO:
        return
    portfolio_id, account_id = before["scope_id"], before["account_id"]
    if after.get("status") == "active" and after.get("current", True):
        await db.portfolios.update_one(
            {"portfolio_id": portfolio_id, "owner_account_id": None},
            {"$set": {"owner_account_id": account_id, "updated_at": now()}},
        )
    else:
        await db.portfolios.update_one(
            {"portfolio_id": portfolio_id, "owner_account_id": account_id},
            {"$set": {"owner_account_id": None, "updated_at": now()}},
        )


async def _denied(db, actor, row, scope, operation, reason, request_id):
    await audit.record(
        db, actor, f"access.{operation}", resource_type="membership", resource_id=row["membership_id"],
        before=row, outcome="denied", detail=reason, request_id=request_id, scope=scope, **_scope_ids(scope),
    )
    raise Problem(reason, 403)


async def cancel_invitation(db, actor, organization, invitation_id, request_id=None):
    organization_id = organization["organization_id"]
    inv = await db.invitations.find_one({"invitation_id": invitation_id, "organization_id": organization_id})
    scope = await scope_of(db, organization_id, inv["scope_type"], inv["scope_id"]) if inv else None
    if not inv or scope is None or not actor.allows(p.family_permission(inv["role_id"], "read"), scope):
        raise Problem("That invitation was not found.", 404)
    reason = check_admin(actor, "remove_access", inv["role_id"], scope)
    if reason:
        raise Problem(reason, 403)
    result = await db.invitations.update_one(
        {"invitation_id": invitation_id, "status": "pending"}, {"$set": {"status": "cancelled"}}
    )
    if not result.modified_count:
        raise Problem("That invitation is no longer pending.", 409)
    await audit.record(db, actor, "access.invitation_cancel", resource_type="invitation", resource_id=invitation_id,
                       before=inv, request_id=request_id, scope=scope, **_scope_ids(scope))
    return {"id": invitation_id, "status": "cancelled"}


async def active_super_users(db, organization_id, exclude_account=None):
    """Active Organization Super Users whose accounts are themselves active."""
    ids = await db.memberships.distinct(
        "account_id",
        {"organization_id": organization_id, "role_id": p.SUPER_USER, "status": "active", "current": True},
    )
    if exclude_account:
        ids = [i for i in ids if i != exclude_account]
    if not ids:
        return []
    rows = await db.accounts.find(
        {"account_id": {"$in": ids}, "status": {"$in": [ACTIVE, None]}}, {"account_id": 1}
    ).to_list()
    return [r["account_id"] for r in rows]


async def set_account_active(db, actor, organization, account_id, active, request_id=None):
    """Deactivate or reactivate an account. Super Users only; never the last active one."""
    organization_id = organization["organization_id"]
    scope = ResourceScope(organization_id)
    permission = "organization_users.restore" if active else "organization_users.revoke"
    if not actor.allows(permission, scope):
        raise Problem("You do not have permission to manage accounts.", 403)
    account = await db.accounts.find_one({"account_id": account_id})
    if not account:
        raise Problem("That account was not found.", 404)
    if account_id == actor.account_id:
        raise Problem("You cannot change your own account status.", 403)
    held = await db.memberships.find_one(
        {"account_id": account_id, "organization_id": organization_id, "current": True}, {"_id": 1}
    )
    if not held and (account.get("organization_id") or organization_id) != organization_id:
        raise Problem("That account was not found.", 404)
    if not active and not await active_super_users(db, organization_id, exclude_account=account_id):
        raise Problem("The last active Organization Super User cannot be deactivated.", 409)
    status = ACTIVE if active else "suspended"
    await db.accounts.update_one(
        {"account_id": account_id}, {"$set": {"status": status, "updated_at": now()}, "$inc": {"authorization_version": 1}}
    )
    if not active:
        await db.auth_sessions.delete_many({"email": account["_id"]})
        await invalidate_issued_by(db, organization_id, account_id)
        await db.portfolios.update_many(
            {"organization_id": organization_id, "owner_account_id": account_id},
            {"$set": {"owner_account_id": None, "updated_at": now()}},
        )
    else:
        async for m in db.memberships.find(
            {"account_id": account_id, "organization_id": organization_id, "role_id": p.PORTFOLIO_OWNER,
             "scope_type": p.PORTFOLIO, "status": "active", "current": True}
        ):
            await db.portfolios.update_one(
                {"portfolio_id": m["scope_id"], "owner_account_id": None},
                {"$set": {"owner_account_id": account_id, "updated_at": now()}},
            )
    await audit.record(
        db, actor, "account.activate" if active else "account.deactivate", resource_type="account",
        resource_id=account_id, before={"status": account.get("status") or ACTIVE}, after={"status": status},
        request_id=request_id,
    )
    return {"account_id": account_id, "status": status}


async def list_access(db, actor, organization, family, *, scope_type=None, scope_id=None, q="", status=""):
    """Access records of one family the actor may see, with the actions they may take on each."""
    organization_id = organization["organization_id"]
    roles = [r.role_id for r in p.ROLES.values() if r.family == family]
    if not roles:
        raise Problem("Unknown user group.", 422)
    query = {"organization_id": organization_id, "current": True, "role_id": {"$in": roles}}
    if scope_type:
        query["scope_type"] = scope_type
    if scope_id:
        query["scope_id"] = scope_id
    rows = await db.memberships.find(query).sort("created_at", 1).to_list()
    projects = {
        r["project_id"]: r async for r in db.projects.find(
            {"organization_id": organization_id, "project_id": {"$in": [x["scope_id"] for x in rows if x["scope_type"] == "project"]}},
            {"project_id": 1, "portfolio_id": 1, "name": 1},
        )
    }
    portfolios = {
        r["portfolio_id"]: r async for r in db.portfolios.find(
            {"organization_id": organization_id}, {"portfolio_id": 1, "name": 1}
        )
    }
    accounts = {
        r["account_id"]: r async for r in db.accounts.find({"account_id": {"$in": [x["account_id"] for x in rows]}})
    }
    out = []
    for row in rows:
        scope = _resolved(organization_id, row, projects)
        if scope is None or not actor.allows(f"{family}.read", scope):
            continue
        name = _name(organization, row, projects, portfolios)
        view = row_view(row, accounts.get(row["account_id"]), p.ROLES[row["role_id"]].label if p.role(row["role_id"]) else row["role_id"], name, organization_id)
        view["can"] = {
            op: check_admin(actor, op, row["role_id"], scope, target_account_id=row["account_id"]) is None
            and _state_allows(op, row["status"])
            for op in OPERATIONS[2:]
        }
        out.append(view)
    # Pending invitations belong to the same list.
    inv_query = {"organization_id": organization_id, "role_id": {"$in": roles}, "status": "pending", "expires_at": {"$gt": now()}}
    async for inv in db.invitations.find(inv_query).sort("created_at", 1):
        if scope_type and inv["scope_type"] != scope_type or scope_id and inv["scope_id"] != scope_id:
            continue
        scope = await scope_of(db, organization_id, inv["scope_type"], inv["scope_id"])
        if scope is None or not actor.allows(f"{family}.read", scope):
            continue
        definition = p.role(inv["role_id"])
        effective = p.effective(inv["role_id"], inv["scope_type"], inv.get("permissions") or (), inv.get("restricted_permissions") or ())
        out.append(
            {
                "kind": "invitation", "id": inv["invitation_id"], "membership_id": None, "account_id": None,
                "name": inv.get("name") or "", "email": inv["email"], "role_id": inv["role_id"],
                "role_label": definition.label if definition else inv["role_id"],
                "scope_type": inv["scope_type"], "scope_id": inv["scope_id"],
                "scope_name": await scope_name(db, inv["scope_type"], inv["scope_id"], organization),
                "status": "invited", "permissions": sorted(effective),
                "granted_permissions": sorted(inv.get("permissions") or ()),
                "restricted_permissions": sorted(inv.get("restricted_permissions") or ()),
                "source": "invitation", "created_at": inv["created_at"], "granted_by": inv["issued_by"],
                "expires_at": inv["expires_at"],
                "can": {"update_permissions": False, "revoke": False, "restore": False,
                        "remove_access": check_admin(actor, "remove_access", inv["role_id"], scope) is None},
            }
        )
    needle = (q or "").strip().casefold()
    if needle:
        out = [r for r in out if needle in " ".join((r["name"], r["email"], r["role_label"], r["scope_name"])).casefold()]
    if status:
        out = [r for r in out if r["status"] == status]
    return out


def _state_allows(operation, status):
    return {
        "update_permissions": status in {"active", "revoked"},
        "revoke": status == "active",
        "restore": status == "revoked",
        "remove_access": status in {"active", "revoked"},
    }[operation]


def _resolved(organization_id, row, projects):
    if row["scope_type"] == p.ORGANIZATION:
        return ResourceScope(organization_id) if row["scope_id"] == organization_id else None
    if row["scope_type"] == p.PORTFOLIO:
        return ResourceScope(organization_id, portfolio_id=row["scope_id"])
    project = projects.get(row["scope_id"])
    return ResourceScope(organization_id, project.get("portfolio_id"), row["scope_id"]) if project else None


def _name(organization, row, projects, portfolios):
    if row["scope_type"] == p.ORGANIZATION:
        return organization.get("name", "Organization")
    if row["scope_type"] == p.PORTFOLIO:
        return (portfolios.get(row["scope_id"]) or {}).get("name", row["scope_id"])
    return (projects.get(row["scope_id"]) or {}).get("name", row["scope_id"])
