"""Persistent administrator notifications.

A notification is a convenience for the person who has to act; it is never the source of truth.
The unresolved work (an account with no role yet) is always derived from the accounts themselves,
so a notification that failed to write cannot hide a pending account. ``reconcile`` recreates any
that are missing, and ``dedup_key`` (unique) makes creation idempotent: a refresh, a second tab, a
retried sign-in or two simultaneous registrations still produce exactly one notification per
recipient.
"""

from datetime import UTC, datetime
from uuid import uuid4

from pymongo.errors import DuplicateKeyError

from .rbac import permissions as p
from .rbac.principal import ResourceScope

NEW_USER = "new_user_pending_role"
# The permission a recipient must hold, checked again whenever notifications are read.
NEEDS = {NEW_USER: "organization_users.create"}
PROJECTION = {"_id": 0, "dedup_key": 0}


def now():
    return datetime.now(UTC)


async def recipients(db, organization_id):
    """Active accounts that may assign roles: the organization's active Super Users."""
    ids = await db.memberships.distinct(
        "account_id",
        {"organization_id": organization_id, "role_id": p.SUPER_USER, "status": "active", "current": True},
    )
    if not ids:
        return []
    rows = await db.accounts.find(
        {"account_id": {"$in": ids}, "status": {"$in": ["active", None]}}, {"account_id": 1}
    ).to_list()
    return [row["account_id"] for row in rows]


def _row(organization_id, recipient, account):
    t = now()
    name = account.get("name") or account["_id"].split("@")[0]
    return {
        "notification_id": "NTF-" + uuid4().hex,
        "dedup_key": f"{NEW_USER}:{account['account_id']}:{recipient}",
        "organization_id": organization_id,
        "recipient_account_id": recipient,
        "notification_type": NEW_USER,
        "target_account_id": account["account_id"],
        "title": "New user registered",
        "message": f"{name} has signed in and is awaiting role assignment.",
        "target_name": name,
        "target_email": account["_id"],
        "status": "unread",
        "read_at": None,
        "action_required": True,
        "action_completed_at": None,
        "created_at": t,
        "updated_at": t,
    }


async def _ensure(db, organization_id, recipient, account):
    """Create the notification unless it already exists. Returns True when one was created."""
    try:
        await db.notifications.insert_one(_row(organization_id, recipient, account))
        return True
    except DuplicateKeyError:
        return False


async def notify_new_user(db, organization_id, account):
    """One notification per active Super User. Safe to call repeatedly for the same account."""
    created = 0
    for recipient in await recipients(db, organization_id):
        created += await _ensure(db, organization_id, recipient, account)
    return created


async def reconcile(db, organization_id, pending_accounts):
    """Create any missing notification for accounts that still need a role. Returns the count."""
    made = 0
    people = await recipients(db, organization_id)
    for account in pending_accounts:
        for recipient in people:
            made += await _ensure(db, organization_id, recipient, account)
    return made


def _allowed(who, notification_type):
    needed = NEEDS.get(notification_type)
    return bool(needed) and who.allows(needed, ResourceScope(who.organization_id))


async def listing(db, who, limit=30):
    """The caller's own notifications, newest first, with unread and unresolved counts."""
    if who.kind != "account" or not any(_allowed(who, t) for t in NEEDS):
        return {"items": [], "unread": 0, "unresolved": 0}
    base = {
        "organization_id": who.organization_id,
        "recipient_account_id": who.account_id,
        "notification_type": {"$in": [t for t in NEEDS if _allowed(who, t)]},
    }
    items = await db.notifications.find(base, PROJECTION).sort("created_at", -1).limit(limit).to_list()
    return {
        "items": items,
        "unread": await db.notifications.count_documents({**base, "status": "unread"}),
        "unresolved": await db.notifications.count_documents({**base, "action_required": True}),
    }


async def mark_read(db, who, notification_id):
    """Read state only. It never approves, assigns or resolves anything."""
    result = await db.notifications.update_one(
        {
            "notification_id": notification_id,
            "organization_id": who.organization_id,
            "recipient_account_id": who.account_id,
            "status": "unread",
        },
        {"$set": {"status": "read", "read_at": now(), "updated_at": now()}},
    )
    return bool(result.modified_count)


async def mark_all_read(db, who):
    result = await db.notifications.update_many(
        {"organization_id": who.organization_id, "recipient_account_id": who.account_id, "status": "unread"},
        {"$set": {"status": "read", "read_at": now(), "updated_at": now()}},
    )
    return result.modified_count


async def complete_for(db, organization_id, target_account_id, actor_account_id):
    """The role was assigned: every recipient's notification becomes a completed record."""
    t = now()
    await db.notifications.update_many(
        {"organization_id": organization_id, "target_account_id": target_account_id, "action_required": True},
        {
            "$set": {
                "action_required": False,
                "action_completed_at": t,
                "completed_by": actor_account_id,
                "status": "read",
                "updated_at": t,
            }
        },
    )
