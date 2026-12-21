"""Human review of the defects a testing session reported, and their publication to an issue tracker.

An automated session only suspects: a person decides. A decision is recorded once per state change, with who and
why, guarded by a version so that two reviewers cannot both win. Nothing is published to a tracker before approval,
and publishing twice never creates a second issue.
"""

import re
from datetime import UTC, datetime
from hashlib import sha256

from pymongo import ASCENDING, MongoClient
from pymongo.errors import DuplicateKeyError

PENDING, APPROVED, REJECTED, INVESTIGATE = "pending_review", "approved", "rejected", "needs_investigation"
STATES = (PENDING, APPROVED, REJECTED, INVESTIGATE)
FROM = {PENDING: (APPROVED, REJECTED, INVESTIGATE), INVESTIGATE: (APPROVED, REJECTED), APPROVED: (), REJECTED: ()}
NEEDS_NOTE = (REJECTED, INVESTIGATE)


class Conflict(Exception):
    """The defect was decided by somebody else, or the change is not allowed from its present state."""


def now():
    return datetime.now(UTC)


def label_of(organization_id, session_id, defect_id):
    """The same label for the same defect for ever: how an issue already created is found again."""
    return "studio-" + sha256(f"{organization_id}|{session_id}|{defect_id}".encode()).hexdigest()[:20]


class DefectStore:
    def __init__(self, db):
        self.rows = db.functional_test_defect_reviews

    def setup(self):
        self.rows.create_index([("organization_id", ASCENDING), ("session_id", ASCENDING), ("defect_id", ASCENDING)],
                               unique=True, name="one_review_per_defect")
        self.rows.create_index([("organization_id", ASCENDING), ("project_id", ASCENDING), ("state", ASCENDING)],
                               name="by_project_state")

    def get(self, organization_id, session_id, defect_id):
        return self.rows.find_one({"organization_id": organization_id, "session_id": session_id,
                                   "defect_id": defect_id}, {"_id": 0})

    def for_session(self, organization_id, session_id):
        return {r["defect_id"]: r for r in self.rows.find(
            {"organization_id": organization_id, "session_id": session_id}, {"_id": 0})}

    def decide(self, organization_id, session, defect_id, to, note, by, version):
        """Record a decision. ``version`` is what the reviewer saw (0 when nobody had decided anything)."""
        if to not in (APPROVED, REJECTED, INVESTIGATE):
            raise Conflict("Choose approve, reject or needs investigation.")
        note = (note or "").strip()
        if to in NEEDS_NOTE and len(note) < 3:
            raise Conflict("Say why: a short note is required for this decision.")
        entry = {"state": to, "note": note[:600], "by": by, "at": now()}
        key = {"organization_id": organization_id, "session_id": session["session_id"], "defect_id": defect_id}
        if version == 0:
            try:
                self.rows.insert_one({**key, "project_id": session.get("project_id"), "state": to, "version": 1,
                                      "history": [entry], "issue": None})
            except DuplicateKeyError:
                raise Conflict("Somebody decided this defect first. Reload it.") from None
            return 1
        allowed = [s for s, targets in FROM.items() if to in targets]
        done = self.rows.update_one({**key, "version": version, "state": {"$in": allowed}},
                                    {"$set": {"state": to}, "$inc": {"version": 1}, "$push": {"history": entry}})
        if done.modified_count != 1:
            raise Conflict("The defect changed, or this decision is not possible from its present state. Reload it.")
        return version + 1

    def record_issue(self, organization_id, session_id, defect_id, issue, by):
        """Remember the issue created for an approved defect. False when one is already remembered."""
        return self.rows.update_one(
            {"organization_id": organization_id, "session_id": session_id, "defect_id": defect_id,
             "state": APPROVED, "issue": None},
            {"$set": {"issue": {**issue, "published_by": by, "published_at": now()}}, "$inc": {"version": 1}},
        ).modified_count == 1


def open_store(uri, database):
    return MongoClient(uri)[database]


SECRET_LIKE = re.compile(r"(?i)(?:token|secret|password|authorization|api[_-]?key)\s*[:=]\s*\S+")


def clean(text, limit=3000):
    """Text that is safe to put in another system: no value that looks like a credential, and bounded."""
    return SECRET_LIKE.sub("[removed]", str(text or ""))[:limit]


def issue_of(defect, session, label, requirement_text=""):
    """The title and description a tracker is sent. Evidence stays here: only its names are mentioned."""
    steps = "\n".join(f"{n}. {clean(s, 300)}" for n, s in enumerate(defect.get("steps") or [], 1)) or "Not recorded."
    shots = ", ".join(defect.get("screenshots") or []) or "none"
    title = clean(f"{defect.get('feature', 'Defect')}: {defect.get('actual', '')}", 240).replace("\n", " ")
    body = (
        f"*Reported by an automated functional testing session, approved by a person.*\n\n"
        f"*Severity:* {clean(defect.get('severity', ''), 40)}\n"
        f"*Expected:* {clean(defect.get('expected'))}\n"
        f"*Actual:* {clean(defect.get('actual'))}\n"
        f"*Suspected cause:* {clean(defect.get('cause') or 'Not determined.')}\n"
        f"*Requirement:* {clean(requirement_text or defect.get('requirement') or 'None linked.', 400)}\n\n"
        f"*Steps to reproduce*\n{steps}\n\n"
        f"*Evidence (kept in Requirements Studio, not attached):* screenshots {shots}\n"
        f"*Session:* {session['session_id']} · *Defect:* {defect.get('id')}"
    )
    return {"summary": title, "description": body, "labels": [label, "automated-functional-testing"]}
