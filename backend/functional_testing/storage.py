"""Plan, run and step records, in a database of their own.

Every state change is a conditional update, so a run can only move forward:
queued -> running -> passed | failed | error | interrupted. ``failed`` means the application did
not behave as the scenario requires; ``error`` means the run could not be carried out. A plan moves
from ready to used once; a blocked plan never moves.
"""

from datetime import UTC, datetime
from uuid import uuid4

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import DuplicateKeyError

QUEUED, RUNNING, PASSED, FAILED, ERROR, INTERRUPTED = "queued", "running", "passed", "failed", "error", "interrupted"
FINISHED = (PASSED, FAILED, ERROR, INTERRUPTED)
READY, BLOCKED, USED = "ready", "blocked", "used"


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
        self.plans = self.db.functional_test_plans

    def close(self):
        self.client.close()

    def setup(self):
        self.runs.create_index("run_id", unique=True)
        self.runs.create_index([("organization_id", ASCENDING), ("requested_at", DESCENDING)])
        # One unfinished run per organization: browsers and servers are heavy, and two runs at once
        # would make timing failures that say nothing about the application.
        self.runs.create_index("organization_id", name="one_active", unique=True, partialFilterExpression={"active": True})
        self.steps.create_index([("run_id", ASCENDING), ("seq", ASCENDING)], unique=True)
        self.plans.create_index("plan_id", unique=True)

    # Plans.

    def save_plan(self, plan):
        self.plans.insert_one(dict(plan))

    def get_plan(self, plan_id, organization_id):
        return self.plans.find_one({"plan_id": plan_id, "organization_id": organization_id}, {"_id": 0})

    def claim_plan(self, plan_id):
        """Take a ready, unexpired plan. False when somebody else already did."""
        return self.plans.update_one(
            {"plan_id": plan_id, "status": READY, "expires_at": {"$gt": now()}}, {"$set": {"status": USED}}
        ).modified_count == 1

    def release_plan(self, plan_id):
        """Give a claimed plan back when its run could not be queued."""
        self.plans.update_one({"plan_id": plan_id, "status": USED, "run_id": None}, {"$set": {"status": READY}})

    def link_plan(self, plan_id, run_id):
        self.plans.update_one({"plan_id": plan_id}, {"$set": {"run_id": run_id}})

    # Runs.

    def create(self, organization_id, scenario, requested_by, project_id=None, plan_id=None):
        row = {
            "run_id": "FTR-" + uuid4().hex,
            "organization_id": organization_id,
            # None for a run that belongs to the whole organization, not to one project.
            "project_id": project_id,
            "plan_id": plan_id,
            "scenario": scenario,
            "status": QUEUED,
            "active": True,
            "requested_by": requested_by,
            "requested_at": now(),
            "started_at": None,
            "finished_at": None,
            "summary": "",
            "target_database": None,
            "stop_requested_by": None,
            "evidence": [],
            "checks": [],
            "criteria": [],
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

    def request_stop(self, run_id, who):
        """Note who asked to stop. False when the run has already finished."""
        return self.runs.update_one(
            {"run_id": run_id, "status": {"$in": [QUEUED, RUNNING]}}, {"$set": {"stop_requested_by": who}}
        ).matched_count == 1

    def add_step(self, run_id, step):
        self.steps.update_one({"run_id": run_id, "seq": step["seq"]}, {"$set": {**step, "run_id": run_id}}, upsert=True)

    def finish(self, run_id, status, summary, evidence=(), checks=(), criteria=(), only=(QUEUED, RUNNING)):
        """Record the outcome once. A finished run is never rewritten."""
        assert status in FINISHED
        finished = self.runs.update_one(
            {"run_id": run_id, "status": {"$in": list(only)}},
            {
                "$set": {
                    "status": status, "summary": summary[:2000], "finished_at": now(),
                    "evidence": list(evidence), "checks": list(checks), "criteria": list(criteria),
                },
                "$unset": {"active": ""},
            },
        ).modified_count == 1
        if finished:  # a step still marked as running never completed
            self.steps.update_many({"run_id": run_id, "status": RUNNING}, {"$set": {"status": "stopped"}})
        return finished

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

    def list(self, organization_id, limit=50, project_ids=None):
        """Newest first. With ``project_ids``, only runs belonging to those projects."""
        query = {"organization_id": organization_id}
        if project_ids is not None:
            query["project_id"] = {"$in": list(project_ids)}
        return list(
            self.runs.find(query, {"_id": 0, "active": 0, "evidence": 0, "checks": 0, "criteria": 0})
            .sort("requested_at", DESCENDING)
            .limit(limit)
        )

    def steps_of(self, run_id):
        return list(self.steps.find({"run_id": run_id}, {"_id": 0}).sort("seq", ASCENDING))
