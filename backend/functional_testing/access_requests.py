"""Who may run functional tests on which project, beyond what their role already gives.

The Super User may run anywhere and a Quality Engineer may run on the projects they are assigned to. Anyone else
asks, for one project, and the Super User decides. An approved request is the grant: it covers exactly that project
and exactly the execution of tests there; it changes no role and no other permission, and it never lets anyone skip
the authorization of a testing environment. Revoking it takes effect on the next request and at the next step of a
session already running.

Requests, decisions and the notices about them live beside the other functional-testing records, so nothing here
changes the application's own collections or their validation rules.
"""

from datetime import UTC, datetime, timedelta
from uuid import uuid4

from pymongo import ASCENDING, DESCENDING
from pymongo.errors import DuplicateKeyError

PENDING, APPROVED, REJECTED, REVOKED = "pending", "approved", "rejected", "revoked"
PERMISSION = "functional_tests.run"
REASON_LIMIT = 400
#: After a rejection the same person may ask again once this long has passed: a controlled re-request.
COOLDOWN = timedelta(seconds=60)
REQUEST_TYPE, DECISION_TYPE = "functional_access_requested", "functional_access_decided"


class Refused(Exception):
    """The change is not allowed now. The message is safe to show and says why."""

    def __init__(self, message, status=409):
        super().__init__(message)
        self.status = status


def now():
    return datetime.now(UTC)


def clip(text):
    return " ".join(str(text or "").split())[:REASON_LIMIT]


class AccessStore:
    def __init__(self, db):
        self.rows = db.functional_access_requests
        self.notices = db.functional_access_notices

    def setup(self):
        self.rows.create_index("request_id", unique=True)
        # One open request per person and project, however many tabs or clicks.
        self.rows.create_index([("organization_id", ASCENDING), ("project_id", ASCENDING), ("requester.account_id", ASCENDING)],
                               unique=True, partialFilterExpression={"status": PENDING}, name="one_pending_request")
        self.rows.create_index([("organization_id", ASCENDING), ("requester.account_id", ASCENDING), ("status", ASCENDING)],
                               name="by_requester")
        self.rows.create_index([("organization_id", ASCENDING), ("status", ASCENDING), ("requested_at", DESCENDING)],
                               name="by_status")
        self.notices.create_index("notification_id", unique=True)
        self.notices.create_index("dedup_key", unique=True)
        self.notices.create_index([("organization_id", ASCENDING), ("recipient_account_id", ASCENDING),
                                   ("status", ASCENDING), ("created_at", DESCENDING)])
        self.notices.create_index([("organization_id", ASCENDING), ("request_id", ASCENDING)])

    # --- requests ---------------------------------------------------------------------------

    def request(self, organization_id, project, requester, role, reason):
        previous = self.rows.find_one({"organization_id": organization_id, "project_id": project["project_id"],
                                       "requester.account_id": requester["account_id"]},
                                      sort=[("requested_at", DESCENDING)])
        if previous and previous["status"] == APPROVED:
            raise Refused("You already have access to functional testing for this project.")
        if previous and previous["status"] == REJECTED and now() - previous["decided_at"].replace(tzinfo=UTC) < COOLDOWN:
            raise Refused("This request was just rejected. Please wait a minute before asking again.")
        row = {"request_id": "FAR-" + uuid4().hex, "organization_id": organization_id, "project_id": project["project_id"],
               "project_name": project.get("name", ""), "requester": requester, "role": role, "permission": PERMISSION,
               "reason": clip(reason), "status": PENDING, "version": 1, "requested_at": now(), "decided_by": None,
               "decided_at": None, "decision_reason": ""}
        try:
            self.rows.insert_one(dict(row))
        except DuplicateKeyError:
            raise Refused("Your request for this project is already waiting for the Super User.") from None
        return row

    def get(self, organization_id, request_id):
        return self.rows.find_one({"organization_id": organization_id, "request_id": request_id}, {"_id": 0})

    def list(self, organization_id, status=None, limit=200):
        query = {"organization_id": organization_id, **({"status": status} if status else {})}
        return list(self.rows.find(query, {"_id": 0}).sort("requested_at", DESCENDING).limit(limit))

    def counts(self, organization_id):
        found = {row["_id"]: row["n"] for row in self.rows.aggregate([
            {"$match": {"organization_id": organization_id}}, {"$group": {"_id": "$status", "n": {"$sum": 1}}}])}
        return {key: found.get(key, 0) for key in (PENDING, APPROVED, REJECTED, REVOKED)}

    def mine(self, organization_id, account_id):
        """The newest request of this person for each project."""
        latest = {}
        for row in self.rows.find({"organization_id": organization_id, "requester.account_id": account_id}, {"_id": 0}
                                  ).sort("requested_at", ASCENDING):
            latest[row["project_id"]] = row
        return latest

    def granted(self, organization_id, account_id, project_id):
        return self.rows.count_documents({"organization_id": organization_id, "project_id": project_id,
                                          "requester.account_id": account_id, "status": APPROVED}, limit=1) > 0

    def any_granted(self, organization_id, account_id):
        return self.rows.count_documents({"organization_id": organization_id, "requester.account_id": account_id,
                                          "status": APPROVED}, limit=1) > 0

    def decide(self, organization_id, request_id, to, by, reason):
        """Decide a request exactly once: a pending one may be approved or rejected, an approved one revoked."""
        source = APPROVED if to == REVOKED else PENDING
        done = self.rows.find_one_and_update(
            {"organization_id": organization_id, "request_id": request_id, "status": source,
             "requester.account_id": {"$ne": by["account_id"]}},
            {"$set": {"status": to, "decided_by": by, "decided_at": now(), "decision_reason": clip(reason)},
             "$inc": {"version": 1}}, return_document=True, projection={"_id": 0})
        if done is None:
            row = self.get(organization_id, request_id)
            if row is None:
                raise Refused("Request not found.", 404)
            if row["requester"]["account_id"] == by["account_id"]:
                raise Refused("You cannot decide your own request.", 403)
            raise Refused(f"This request is {row['status']}, so it cannot be {to}.")
        return done

    # --- notices (same shape as the application's notifications, in this collection) ----------

    def notify(self, organization_id, recipient, kind, dedup, title, message, request_id, actionable, **extra):
        t = now()
        row = {"notification_id": "NTF-" + uuid4().hex, "dedup_key": dedup, "organization_id": organization_id,
               "recipient_account_id": recipient, "notification_type": kind, "title": title, "message": message,
               "request_id": request_id, "status": "unread", "read_at": None, "action_required": actionable,
               "action_completed_at": None, "created_at": t, "updated_at": t, **extra}
        try:
            self.notices.insert_one(row)
        except DuplicateKeyError:
            return False
        return True

    def complete(self, organization_id, request_id, actor_account_id):
        t = now()
        self.notices.update_many({"organization_id": organization_id, "request_id": request_id, "action_required": True},
                                 {"$set": {"action_required": False, "action_completed_at": t, "completed_by": actor_account_id,
                                           "status": "read", "updated_at": t}})

    def listing(self, organization_id, account_id, limit):
        base = {"organization_id": organization_id, "recipient_account_id": account_id}
        items = list(self.notices.find(base, {"_id": 0, "dedup_key": 0}).sort("created_at", DESCENDING).limit(limit))
        return {"items": items, "unread": self.notices.count_documents({**base, "status": "unread"}),
                "unresolved": self.notices.count_documents({**base, "action_required": True})}

    def mark_read(self, organization_id, account_id, notification_id):
        return self.notices.update_one(
            {"notification_id": notification_id, "organization_id": organization_id,
             "recipient_account_id": account_id, "status": "unread"},
            {"$set": {"status": "read", "read_at": now(), "updated_at": now()}}).modified_count == 1

    def mark_all_read(self, organization_id, account_id):
        return self.notices.update_many(
            {"organization_id": organization_id, "recipient_account_id": account_id, "status": "unread"},
            {"$set": {"status": "read", "read_at": now(), "updated_at": now()}}).modified_count
