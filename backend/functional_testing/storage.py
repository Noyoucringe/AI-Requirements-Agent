"""Run and step records, in a database of their own.

Every state change is a conditional update, so a run can only move forward:
queued -> running -> passed | failed | error | interrupted. ``failed`` means the application did
not behave as the scenario requires; ``error`` means the run could not be carried out.
"""

from datetime import UTC, datetime
from uuid import uuid4

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import DuplicateKeyError

QUEUED, RUNNING, PASSED, FAILED, ERROR, INTERRUPTED = "queued", "running", "passed", "failed", "error", "interrupted"
FINISHED = (PASSED, FAILED, ERROR, INTERRUPTED)


class Busy(Exception):
    """Another run of this organization is still queued or running."""


def now():
    return datetime.now(UTC)


class RunStore:
    def __init__(self, uri, database):
        self.client = MongoClient(uri, tz_aware=True, serverSelectionTimeoutMS=5000)
        self.db = self.client[database]
        self.runs = self.db.functional_test_runs
        self.steps = self.db.functional_test_steps

    def close(self):
        self.client.close()

    def setup(self):
        self.runs.create_index("run_id", unique=True)
        self.runs.create_index([("organization_id", ASCENDING), ("requested_at", DESCENDING)])
        # One unfinished run per organization: browsers and servers are heavy, and two runs at once
        # would make timing failures that say nothing about the application.
        self.runs.create_index("organization_id", name="one_active", unique=True, partialFilterExpression={"active": True})
        self.steps.create_index([("run_id", ASCENDING), ("seq", ASCENDING)], unique=True)

    def create(self, organization_id, scenario, requested_by):
        row = {
            "run_id": "FTR-" + uuid4().hex,
            "organization_id": organization_id,
            "scenario": scenario,
            "status": QUEUED,
            "active": True,
            "requested_by": requested_by,
            "requested_at": now(),
            "started_at": None,
            "finished_at": None,
            "summary": "",
            "target_database": None,
            "evidence": [],
            "checks": [],
        }
        try:
            self.runs.insert_one(dict(row))
        except DuplicateKeyError:
            raise Busy("A functional test run is already in progress.") from None
        return row

    def start(self, run_id, target_database):
        """Claim a queued run. False when it is no longer queued."""
        return self.runs.update_one(
            {"run_id": run_id, "status": QUEUED},
            {"$set": {"status": RUNNING, "started_at": now(), "target_database": target_database}},
        ).modified_count == 1

    def add_step(self, run_id, step):
        self.steps.update_one({"run_id": run_id, "seq": step["seq"]}, {"$set": {**step, "run_id": run_id}}, upsert=True)

    def finish(self, run_id, status, summary, evidence=(), checks=()):
        """Record the outcome once. A finished run is never rewritten."""
        assert status in FINISHED
        return self.runs.update_one(
            {"run_id": run_id, "status": {"$in": [QUEUED, RUNNING]}},
            {
                "$set": {
                    "status": status, "summary": summary[:2000], "finished_at": now(),
                    "evidence": list(evidence), "checks": list(checks),
                },
                "$unset": {"active": ""},
            },
        ).modified_count == 1

    def interrupt_stale(self, organization_id):
        """Close runs a stopped process left open, and say which test databases they were using.

        The caller must be the only process that executes this owner's runs."""
        stale = list(
            self.runs.find(
                {"organization_id": organization_id, "status": {"$in": [QUEUED, RUNNING]}},
                {"run_id": 1, "target_database": 1},
            )
        )
        for row in stale:
            self.finish(row["run_id"], INTERRUPTED, "The process running this test stopped before it finished.")
        return [row["target_database"] for row in stale if row.get("target_database")]

    def get(self, run_id, organization_id=None):
        query = {"run_id": run_id, **({"organization_id": organization_id} if organization_id else {})}
        return self.runs.find_one(query, {"_id": 0, "active": 0})

    def list(self, organization_id, limit=50):
        return list(
            self.runs.find({"organization_id": organization_id}, {"_id": 0, "active": 0, "evidence": 0, "checks": 0})
            .sort("requested_at", DESCENDING)
            .limit(limit)
        )

    def steps_of(self, run_id):
        return list(self.steps.find({"run_id": run_id}, {"_id": 0}).sort("seq", ASCENDING))
