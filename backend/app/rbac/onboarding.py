"""First access for a verified account: pending role, administrator assignment, activation.

Registration proves identity and nothing else. A new account has no role and no permission until
an administrator assigns one here. The account's access state is *derived* from stored records, so
it cannot contradict them:

``pending_role``          no membership and no approved role
``awaiting_assignment``   an approved role, but no resource assigned yet
``active``                an approved role with at least one active membership
``revoked``               memberships existed and none is active now
``suspended``             the account itself is deactivated
``inconsistent``          conflicting roles; nothing is granted until an administrator resolves it

Assignment is an explicit state machine because the database may be a standalone MongoDB without
multi-document transactions:

1. *claim*     one conditional update on the account records the intended role and scopes
               (``activation``) and sets the approved role. Only one claim can win, so two
               administrators cannot give the same person conflicting roles. The principal
               resolver grants nothing while ``activation`` is present, so a half-finished
               assignment is never usable.
2. *finish*    the memberships are created (idempotently), then the claim is cleared with a
               conditional update; only then is access visible. Anything that was interrupted is
               completed by ``recover_activations`` at startup and whenever pending accounts are
               listed, from the stored intent.
"""

from datetime import timedelta
from uuid import uuid4

from pymongo.errors import DuplicateKeyError

from .. import notifications
from ..models import Problem
from . import audit
from . import permissions as p
from .principal import ACTIVE, Principal, ResourceScope
from .service import check_admin, now, scope_of, validate_target

# Every role that onboarding may assign. The Super User role is never among them.
ASSIGNABLE = tuple(r for r in p.WORKSPACE_ORDER if r != p.SUPER_USER)
MAX_SCOPES = 50
STALE_AFTER = timedelta(seconds=20)

MESSAGES = {
    "pending_role": "Please wait for the administrator to assign your role.",
    "awaiting_assignment": "Your role has been assigned. Please wait for the administrator to assign your workspace.",
    "revoked": "Your access has been revoked. Contact your administrator.",
    "suspended": "Your account has been suspended. Contact your administrator.",
    "inconsistent": "Your access is being reviewed. Contact your administrator.",
}


def system(organization_id, purpose, account_id=None):
    return Principal.system(organization_id, purpose, actor_account_id=account_id)


async def has_memberships(db, organization_id, account_id):
    return bool(
        await db.memberships.find_one({"account_id": account_id, "organization_id": organization_id}, {"_id": 1})
    )


def state_of(account, principal, any_membership):
    """The derived access state for an account, given the principal resolved for it."""
    if (account.get("status") or ACTIVE) != ACTIVE:
        return "suspended"
    if principal is not None and principal.extra.get("inconsistent"):
        return "inconsistent"
    if principal is not None and principal.grants:
        return "active"
    if account.get("activation"):
        return "pending_role"
    if any_membership:
        return "revoked"
    if account.get("primary_role"):
        return "awaiting_assignment"
    return "pending_role"


async def access_state(db, organization_id, account, principal):
    any_membership = False
    if not (principal is not None and principal.grants) and account.get("account_id"):
        any_membership = await has_memberships(db, organization_id, account["account_id"])
    state = state_of(account, principal, any_membership)
    return {"state": state, "message": MESSAGES.get(state, "")}


# --- registration --------------------------------------------------------------------------------


async def registered(db, organization_id, account, request_id=None, notify=True):
    """Record that a new account is waiting for a role and tell the administrators.

    Auditing and notifying are best effort: the account already exists and is discoverable from its
    own state, so a failure here cannot lose it. ``reconcile`` repairs a missing notification."""
    who = system(organization_id, "registration", account.get("account_id"))
    try:
        await audit.record(
            db, who, "account.register", resource_type="account", resource_id=account["account_id"],
            after={"account_id": account["account_id"], "email": account["_id"], "name": account.get("name"),
                   "status": account.get("status") or ACTIVE},
            detail=f"Registered with {account.get('registration_method') or 'password'}.", request_id=request_id,
        )
        if notify:
            await audit.record(
                db, who, "account.pending_role", resource_type="account", resource_id=account["account_id"],
                after={"account_id": account["account_id"], "email": account["_id"]},
                detail="Awaiting role assignment.", request_id=request_id,
            )
            await notifications.notify_new_user(db, organization_id, account)
    except Exception:  # noqa: BLE001 - never let bookkeeping undo a successful registration
        import logging

        logging.getLogger("requirements_studio").exception("Registration bookkeeping failed")


# --- listing -------------------------------------------------------------------------------------


def _provider(account):
    rows = [r.get("provider") for r in account.get("identities") or []]
    if "google.com" in rows:
        return "Google"
    if "microsoft.com" in rows:
        return "Microsoft"
    return "Password" if account.get("password_hash") else "—"


def _view(account, state):
    primary = account.get("primary_role")
    definition = p.role(primary)
    return {
        "account_id": account["account_id"],
        "name": account.get("name") or account["_id"].split("@")[0],
        "email": account["_id"],
        "provider": _provider(account),
        "registered_at": account.get("created_at"),
        "state": state,
        "role_id": primary,
        "role_label": definition.label if definition else None,
        "assignment": "Role assigned" if primary else "Role not assigned",
        "assigned_at": account.get("onboarded_at"),
    }


async def _accounts_without_memberships(db, organization_id):
    held = await db.memberships.distinct("account_id", {"organization_id": organization_id})
    query = {
        "account_id": {"$type": "string", "$nin": held},
        "status": {"$in": [ACTIVE, None]},
        "$or": [{"organization_id": organization_id}, {"organization_id": {"$exists": False}}],
    }
    return await db.accounts.find(query).sort("created_at", -1).to_list()


async def pending_count(db, organization_id):
    """Accounts that still need a role, derived from the accounts themselves."""
    return sum(1 for a in await _accounts_without_memberships(db, organization_id) if not a.get("primary_role"))


async def pending_accounts(db, organization_id, *, view="pending", q="", limit=50, skip=0):
    """Server-backed pending and assigned accounts. Also repairs interrupted work first."""
    await recover_activations(db, organization_id)
    needle = (q or "").strip().lower()
    waiting = await _accounts_without_memberships(db, organization_id)
    # Make sure every waiting account has its notification, even if one was never written.
    await notifications.reconcile(db, organization_id, [a for a in waiting if not a.get("primary_role")])
    rows = []
    if view in ("pending", "all"):
        for account in waiting:
            state = "awaiting_assignment" if account.get("primary_role") else "pending_role"
            if account.get("activation"):
                state = "pending_role"
            rows.append(_view(account, state))
    if view in ("assigned", "all"):
        assigned = await db.accounts.find(
            {"organization_id": organization_id, "onboarded_at": {"$ne": None}, "account_id": {"$type": "string"}}
        ).sort("onboarded_at", -1).to_list()
        listed = {r["account_id"] for r in rows}
        for account in assigned:
            if account["account_id"] in listed:
                continue
            any_membership = await has_memberships(db, organization_id, account["account_id"])
            active = bool(
                await db.memberships.find_one(
                    {"account_id": account["account_id"], "organization_id": organization_id,
                     "status": ACTIVE, "current": True}, {"_id": 1}
                )
            )
            status = account.get("status") or ACTIVE
            state = "suspended" if status != ACTIVE else "active" if active else "revoked" if any_membership else "awaiting_assignment"
            rows.append(_view(account, state))
    if needle:
        rows = [r for r in rows if needle in r["name"].lower() or needle in r["email"].lower()]
    total = len(rows)
    return {
        "items": rows[skip : skip + limit],
        "total": total,
        "pending": sum(1 for a in waiting if not a.get("primary_role")),
        "awaiting_workspace": sum(1 for a in waiting if a.get("primary_role")),
    }


# --- assignment ----------------------------------------------------------------------------------


def _same(activation, role_id, scopes):
    return activation.get("role_id") == role_id and {
        (s["scope_type"], s["scope_id"]) for s in activation.get("scopes", [])
    } == {(s["scope_type"], s["scope_id"]) for s in scopes}


async def _deny(db, actor, account_id, role_id, reason, request_id, code=403):
    await audit.record(
        db, actor, "access.assign_role", resource_type="account", resource_id=account_id, outcome="denied",
        after={"account_id": account_id, "role_id": role_id}, detail=reason, request_id=request_id,
    )
    raise Problem(reason, code)


async def assign_role(db, actor, organization, account_id, *, role_id, scopes, permissions=(), restricted=(),
                      request_id=None):
    """Give a waiting account its one role and the resources it works on. Idempotent."""
    organization_id = organization["organization_id"]
    if actor.kind != "account" or not actor.active:
        raise Problem("Sign in to continue.", 401)
    if role_id == p.SUPER_USER:
        await _deny(db, actor, account_id, role_id,
                    "The Organization Super User role is assigned only through the server bootstrap.", request_id)
    if role_id not in ASSIGNABLE:
        raise Problem("That role cannot be assigned here.", 422)
    if len(scopes) > MAX_SCOPES:
        raise Problem("Too many resources selected.", 422)
    clean, seen = [], set()
    for item in scopes:
        key = (item["scope_type"], item["scope_id"])
        if key in seen:
            continue
        seen.add(key)
        clean.append({"scope_type": key[0], "scope_id": key[1]})
    for item in clean:
        validate_target(role_id, item["scope_type"], permissions, restricted)
    if not clean:
        validate_target(role_id, p.role(role_id).scope_types[0], permissions, restricted)
    account = await db.accounts.find_one({"account_id": account_id})
    if not account or account.get("organization_id", organization_id) != organization_id:
        raise Problem("That account was not found.", 404)
    if account_id == actor.account_id:
        await _deny(db, actor, account_id, role_id, "You cannot change your own access.", request_id)
    if (account.get("status") or ACTIVE) != ACTIVE:
        raise Problem("That account is suspended and cannot be given a role here.", 409)

    resolved = []
    for item in clean:
        scope = await scope_of(db, organization_id, item["scope_type"], item["scope_id"])
        if scope is None or not actor.allows(p.family_permission(role_id, "read"), scope):
            raise Problem("That resource was not found.", 404)
        resolved.append((item, scope))
    for _item, scope in resolved or [(None, ResourceScope(organization_id))]:
        reason = check_admin(
            actor, "create", role_id, scope, target_account_id=account_id,
            permissions=permissions, restricted=restricted,
        )
        if reason:
            await _deny(db, actor, account_id, role_id, reason, request_id)
    if role_id == p.PORTFOLIO_OWNER:
        for item in clean:
            row = await db.portfolios.find_one({"portfolio_id": item["scope_id"], "organization_id": organization_id})
            if row and row.get("owner_account_id") not in (None, account_id):
                raise Problem(f"{row['name']} already has a Portfolio Owner.", 409)

    version = account.get("authorization_version")
    if await has_memberships(db, organization_id, account_id) and not account.get("activation"):
        return await _already(db, organization_id, account, role_id, clean)
    activation = {
        "id": uuid4().hex, "role_id": role_id, "scopes": clean, "permissions": list(permissions),
        "restricted_permissions": list(restricted), "by": actor.account_id, "at": now(),
    }
    claimed = await db.accounts.update_one(
        {"account_id": account_id, "status": {"$in": [ACTIVE, None]}, "activation": None,
         "authorization_version": version, "primary_role": {"$in": [None, role_id]}},
        {"$set": {"activation": activation, "primary_role": role_id, "updated_at": now()}},
    )
    if not claimed.matched_count:
        current = await db.accounts.find_one({"account_id": account_id}) or {}
        mine = current.get("activation")
        if mine and _same(mine, role_id, clean):
            activation = mine  # a concurrent identical request: finish it rather than fail
        elif await has_memberships(db, organization_id, account_id) and not mine:
            return await _already(db, organization_id, current, role_id, clean)
        else:
            await _deny(db, actor, account_id, role_id,
                        "Another assignment is in progress or this account already holds a different role.",
                        request_id, 409)
    await finish_activation(db, organization_id, account_id, actor, request_id)
    final = await db.accounts.find_one({"account_id": account_id})
    return {
        "account_id": account_id,
        "role_id": role_id,
        "scopes": clean,
        "state": "awaiting_assignment" if not clean else "active",
        "already_assigned": False,
        "onboarded_at": (final or {}).get("onboarded_at"),
    }


async def _already(db, organization_id, account, role_id, scopes):
    """The same assignment again is a no-op; a different one must go through Users & Roles."""
    rows = await db.memberships.find(
        {"account_id": account["account_id"], "organization_id": organization_id, "status": ACTIVE, "current": True}
    ).to_list()
    held = {(r["scope_type"], r["scope_id"]) for r in rows if r["role_id"] == role_id}
    wanted = {(s["scope_type"], s["scope_id"]) for s in scopes}
    if account.get("primary_role") == role_id and wanted <= held:
        return {"account_id": account["account_id"], "role_id": role_id, "scopes": scopes, "state": "active",
                "already_assigned": True, "onboarded_at": account.get("onboarded_at")}
    raise Problem("This account already has access. Change it in Users & Roles.", 409)


async def finish_activation(db, organization_id, account_id, actor=None, request_id=None):
    """Create the memberships recorded in the claim, then clear it. Safe to run any number of times."""
    account = await db.accounts.find_one({"account_id": account_id})
    activation = (account or {}).get("activation")
    if not activation:
        return False
    who = actor or system(organization_id, "onboarding", activation.get("by"))
    role_id = activation["role_id"]
    created = []
    for item in activation["scopes"]:
        scope = await scope_of(db, organization_id, item["scope_type"], item["scope_id"])
        if scope is None:
            raise Problem("A selected resource no longer exists.", 409)
        existing = await db.memberships.find_one(
            {"account_id": account_id, "scope_type": item["scope_type"], "scope_id": item["scope_id"], "current": True}
        )
        if existing:
            if existing["role_id"] != role_id:
                raise Problem("This account already holds a different role there.", 409)
            continue
        t = now()
        row = {
            "membership_id": "MEM-" + uuid4().hex,
            "account_id": account_id,
            "organization_id": organization_id,
            "scope_type": item["scope_type"],
            "scope_id": item["scope_id"],
            "role_id": role_id,
            "permissions": activation.get("permissions") or [],
            "restricted_permissions": activation.get("restricted_permissions") or [],
            "status": "active",
            "current": True,
            "source": "onboarding",
            "granted_by": activation.get("by"),
            "created_at": t,
            "updated_at": t,
        }
        try:
            await db.memberships.insert_one(dict(row))
        except DuplicateKeyError:
            continue  # a concurrent finisher created it
        created.append((row, scope))
        if role_id == p.PORTFOLIO_OWNER and item["scope_type"] == p.PORTFOLIO:
            await db.portfolios.update_one(
                {"portfolio_id": item["scope_id"], "owner_account_id": None},
                {"$set": {"owner_account_id": account_id, "updated_at": t}},
            )
    t = now()
    done = await db.accounts.update_one(
        {"account_id": account_id, "activation.id": activation["id"]},
        {"$unset": {"activation": ""}, "$set": {"onboarded_at": t, "onboarded_by": activation.get("by"), "updated_at": t},
         "$inc": {"authorization_version": 1}},
    )
    if not done.modified_count:
        return False
    label = p.role(role_id).label
    for row, scope in created:
        await audit.record(
            db, who, "access.scope_assigned", resource_type="membership", resource_id=row["membership_id"],
            after=dict(row, email=account["_id"]), portfolio_id=scope.portfolio_id, project_id=scope.project_id,
            request_id=request_id, scope=scope,
        )
    await audit.record(
        db, who, "access.assign_role", resource_type="account", resource_id=account_id,
        after={"account_id": account_id, "email": account["_id"], "role_id": role_id},
        detail=f"{label} assigned at {len(activation['scopes'])} resource(s).", request_id=request_id,
    )
    await audit.record(
        db, who, "account.activated", resource_type="account", resource_id=account_id,
        after={"account_id": account_id, "email": account["_id"], "role_id": role_id,
               "status": "active" if activation["scopes"] else "awaiting_assignment"},
        request_id=request_id,
    )
    await notifications.complete_for(db, organization_id, account_id, activation.get("by"))
    return True


async def recover_activations(db, organization_id, *, everything=False):
    """Finish assignments that were interrupted. Returns how many were completed."""
    query = {"activation": {"$ne": None}, "organization_id": organization_id}
    if not everything:
        query["activation.at"] = {"$lt": now() - STALE_AFTER}
    done = 0
    async for account in db.accounts.find(query, {"account_id": 1}):
        try:
            done += bool(await finish_activation(db, organization_id, account["account_id"]))
        except Problem:
            continue  # stays inert and visible; an administrator can retry or correct it
    return done
