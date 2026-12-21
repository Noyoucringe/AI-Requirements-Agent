"""Plan, run and step records, in a database of their own.

Every state change is a conditional update, so a run can only move forward:
queued -> running -> passed | failed | blocked | cancelled. ``failed`` means the application did not
behave as the scenario requires; ``blocked`` means the run could not be carried out, so it says
nothing about the application; ``cancelled`` means a person stopped it. A plan moves from ready to
used once; a blocked plan never moves.
"""

from datetime import UTC, datetime
from uuid import uuid4

from pymongo import ASCENDING, DESCENDING, MongoClient
from pymongo.errors import DuplicateKeyError

from .environments import ISOLATED

QUEUED, RUNNING = "queued", "running"
PASSED, FAILED, BLOCKED, CANCELLED = "passed", "failed", "blocked", "cancelled"
FINISHED = (PASSED, FAILED, BLOCKED, CANCELLED)
READY, USED = "ready", "used"  # a plan that may not run is BLOCKED
# A scenario of a testing session that has no run yet, and one the session never got to.
PENDING, NOT_RUN = "pending", "not_run"
REVIEWS_KEPT = 50


class Busy(Exception):
    """Another run or testing session of this organization is still queued or running."""


def now():
    return datetime.now(UTC)


def scoped(organization_id, project_ids):
    """With ``project_ids``, only records belonging to those projects; None means all of them."""
    # Registry history and pass rates must not treat an exploration as a registered test.
    # Exploration summaries and evidence are available only through Super User sessions.
    query = {"organization_id": organization_id, "scenario": {"$ne": "autonomous"}}
    if project_ids is not None:
        query["project_id"] = {"$in": list(project_ids)}
    return query


class RunStore:
    def __init__(self, uri, database):
        self.client = MongoClient(uri, tz_aware=True, serverSelectionTimeoutMS=5000)
        self.db = self.client[database]
        self.runs = self.db.functional_test_runs
        self.steps = self.db.functional_test_steps
        self.plans = self.db.functional_test_plans
        self.events = self.db.functional_test_events
        self.diagnostics = self.db.functional_test_diagnostics
        self.sessions = self.db.functional_test_sessions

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
        self.events.create_index([("run_id", ASCENDING), ("seq", ASCENDING)], unique=True)
        self.diagnostics.create_index([("run_id", ASCENDING), ("seq", ASCENDING)], unique=True)
        self.plans.create_index([("organization_id", ASCENDING), ("status", ASCENDING), ("created_at", DESCENDING)])
        self.runs.create_index("session_id", partialFilterExpression={"session_id": {"$exists": True}})
        self.sessions.create_index("session_id", unique=True)
        self.sessions.create_index([("organization_id", ASCENDING), ("requested_at", DESCENDING)])
        self.sessions.create_index(
            "organization_id", name="one_active_session", unique=True, partialFilterExpression={"active": True}
        )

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

    def blocked_plans(self, organization_id, project_ids=None, limit=50):
        """Instructions that were refused at planning, newest first."""
        query = {**scoped(organization_id, project_ids), "status": BLOCKED}
        return list(self.plans.find(query, {"_id": 0}).sort("created_at", DESCENDING).limit(limit))

    # Runs.

    def create(self, organization_id, scenario, requested_by, project_id=None, plan_id=None,
               instruction="", environment=ISOLATED, mode="headless", session_id=None):
        """Queue one run. While a testing session is unfinished only its own runs may be queued."""
        if not session_id and self.sessions.find_one({"organization_id": organization_id, "active": True}, {"_id": 1}):
            raise Busy("A testing session is already in progress.")
        row = {
            "run_id": "FTR-" + uuid4().hex,
            "organization_id": organization_id,
            # None for a run that belongs to the whole organization, not to one project.
            "project_id": project_id,
            "plan_id": plan_id,
            "scenario": scenario,
            "environment": environment,
            "mode": mode,
            "instruction": instruction,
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
            "reviews": [],
            **({"session_id": session_id} if session_id else {}),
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

    def describe_run(self, run_id, **fields):
        """Facts about an unfinished run: how it is shown, what it set out to do, what the browser logged."""
        self.runs.update_one({"run_id": run_id, "status": {"$in": [QUEUED, RUNNING]}}, {"$set": fields})

    def set_live(self, run_id, **fields):
        """What the running browser shows now. Removed when the run finishes."""
        self.describe_run(run_id, **{f"live.{key}": value for key, value in fields.items()})

    def live(self, run_id):
        return (self.runs.find_one({"run_id": run_id}, {"_id": 0, "live": 1}) or {}).get("live") or {}

    def add_event(self, run_id, seq, event):
        self.events.update_one({"run_id": run_id, "seq": seq}, {"$set": {**event, "run_id": run_id, "seq": seq}},
                               upsert=True)

    def recent_events(self, run_id, limit=15):
        """The latest actions, oldest first."""
        rows = self.events.find({"run_id": run_id}, {"_id": 0, "run_id": 0}).sort("seq", DESCENDING).limit(limit)
        return list(rows)[::-1]

    def add_diagnostic(self, run_id, seq, event):
        self.diagnostics.update_one(
            {"run_id": run_id, "seq": seq}, {"$set": {**event, "run_id": run_id, "seq": seq}}, upsert=True
        )

    def diagnostics_of(self, run_id):
        return list(self.diagnostics.find({"run_id": run_id}, {"_id": 0, "run_id": 0}).sort("seq", ASCENDING))

    def set_analysis(self, run_id, analysis):
        """One investigation per finished run; False when there already is one."""
        return self.runs.update_one(
            {"run_id": run_id, "status": {"$in": list(FINISHED)}, "analysis": None}, {"$set": {"analysis": analysis}}
        ).modified_count == 1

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
                "$unset": {"active": "", "live": ""},
            },
        ).modified_count == 1
        if finished:  # a step still marked as running never completed
            self.steps.update_many({"run_id": run_id, "status": RUNNING}, {"$set": {"status": "stopped"}})
        return finished

    def add_review(self, run_id, review):
        """A person's judgement of a finished result. False while the run is unfinished."""
        return self.runs.update_one(
            {"run_id": run_id, "status": {"$in": list(FINISHED)}},
            {"$push": {"reviews": {"$each": [review], "$slice": -REVIEWS_KEPT}}},
        ).modified_count == 1

    def interrupt_stale(self, organization_id):
        """Close runs a stopped process left open. Returns (run_id, test database or None) for each.

        The caller must be the only process that executes this owner's runs."""
        stale = list(
            self.runs.find(
                {"organization_id": organization_id, "status": {"$in": [QUEUED, RUNNING]}},
                {"run_id": 1, "target_database": 1},
            )
        )
        for row in stale:
            self.finish(row["run_id"], BLOCKED, "The process running this test stopped before it finished.")
        return [(row["run_id"], row.get("target_database")) for row in stale]

    def set_evidence(self, run_id, manifest):
        self.runs.update_one({"run_id": run_id, "status": {"$in": list(FINISHED)}}, {"$set": {"evidence": manifest}})

    def with_evidence(self, organization_id):
        """Finished runs whose evidence has not been removed, newest first."""
        query = {"organization_id": organization_id, "status": {"$in": list(FINISHED)},
                 "evidence_removed_at": {"$exists": False}}
        wanted = {"_id": 0, "run_id": 1, "status": 1, "finished_at": 1}
        return list(self.runs.find(query, wanted).sort("finished_at", DESCENDING))

    def evidence_removed(self, run_id):
        self.diagnostics.delete_many({"run_id": run_id})
        self.runs.update_one({"run_id": run_id}, {"$set": {"evidence": [], "evidence_removed_at": now()}})

    def get(self, run_id, organization_id=None):
        query = {"run_id": run_id, **({"organization_id": organization_id} if organization_id else {})}
        return self.runs.find_one(query, {"_id": 0, "active": 0, "live": 0})

    def list(self, organization_id, limit=50, project_ids=None):
        """Newest first."""
        hidden = dict.fromkeys(
            ("_id", "active", "live", "evidence", "checks", "criteria", "scenario_snapshot", "analysis"), 0
        )
        return list(
            self.runs.find(scoped(organization_id, project_ids), hidden)
            .sort("requested_at", DESCENDING)
            .limit(limit)
        )

    def counts(self, organization_id, project_ids=None):
        """How many runs each project has in each status, over all time."""
        return [
            (row["_id"].get("project_id"), row["_id"]["status"], row["count"])
            for row in self.runs.aggregate(
                [
                    {"$match": scoped(organization_id, project_ids)},
                    {"$group": {"_id": {"project_id": "$project_id", "status": "$status"}, "count": {"$sum": 1}}},
                ]
            )
        ]

    def results(self, organization_id, project_ids=None, limit=50):
        """Finished runs with their criterion verdicts and reviews, and nothing that is evidence."""
        query = {**scoped(organization_id, project_ids), "status": {"$in": list(FINISHED)}}
        wanted = ["run_id", "project_id", "scenario", "status", "summary", "requested_at", "finished_at",
                  "criteria", "reviews"]
        return list(
            self.runs.find(query, {"_id": 0, **dict.fromkeys(wanted, 1)})
            .sort("requested_at", DESCENDING)
            .limit(limit)
        )

    def steps_of(self, run_id):
        return list(self.steps.find({"run_id": run_id}, {"_id": 0}).sort("seq", ASCENDING))

    # Testing sessions: every scenario, one after another, started by one action.

    def create_session(self, organization_id, scenarios, requested_by, mode="live", investigate=False,
                       strategy="regression", replay=None, extra=None):
        """``scenarios`` is (scenario_id, title) in the order they will run. Busy while a run or another
        session is unfinished."""
        running = {"organization_id": organization_id, "active": True}
        # A session's own run is unfinished too, so the session is looked for first: it says why.
        if self.sessions.find_one(running, {"_id": 1}):
            raise Busy("A testing session is already in progress.")
        if self.runs.find_one(running, {"_id": 1}):
            raise Busy("A functional test run is already in progress.")
        row = {
            "session_id": "FTS-" + uuid4().hex,
            "organization_id": organization_id,
            "status": QUEUED,
            "active": True,
            "requested_by": requested_by,
            "requested_at": now(),
            "started_at": None,
            "finished_at": None,
            "mode": mode,
            "investigate": bool(investigate),
            "strategy": strategy,
            **({"replay": replay} if replay else {}),
            **(extra or {}),
            "stop_requested_by": None,
            "summary": "",
            "scenarios": [
                {"scenario_id": scenario_id, "title": title, "status": PENDING, "run_id": None, "summary": ""}
                for scenario_id, title in scenarios
            ],
        }
        try:
            self.sessions.insert_one(dict(row))
        except DuplicateKeyError:
            raise Busy("A testing session is already in progress.") from None
        return row

    def approve(self, session, test_id, who):
        return self.sessions.update_one(
            {"session_id": session["session_id"], "organization_id": who.organization_id,
             "status": {"$in": FINISHED}, "exploration.tests.id": test_id,
             f"approvals.{test_id}": {"$exists": False}},
            {"$set": {f"approvals.{test_id}": {"account_id": who.account_id, "at": now()}}},
        ).modified_count == 1

    def start_session(self, session_id):
        """Claim a queued session. False when it is no longer queued."""
        return self.sessions.update_one(
            {"session_id": session_id, "status": QUEUED}, {"$set": {"status": RUNNING, "started_at": now()}}
        ).modified_count == 1

    def set_session_scenario(self, session_id, scenario_id, **fields):
        self.sessions.update_one(
            {"session_id": session_id, "scenarios.scenario_id": scenario_id, "active": True},
            {"$set": {f"scenarios.$.{key}": value for key, value in fields.items()}},
        )

    def request_session_stop(self, session_id, who):
        """Note who asked to stop. False when the session has already finished."""
        return self.sessions.update_one(
            {"session_id": session_id, "status": {"$in": [QUEUED, RUNNING]}}, {"$set": {"stop_requested_by": who}}
        ).matched_count == 1

    def finish_session(self, session_id, status, summary, only=(QUEUED, RUNNING)):
        """Record a session's outcome once. Each scenario takes its run's result; one that never got a
        result is recorded as not run."""
        assert status in FINISHED
        session = self.sessions.find_one({"session_id": session_id, "status": {"$in": list(only)}}, {"scenarios": 1})
        if session is None:
            return False
        finished = {run["scenario"]: run for run in self.session_runs(session_id) if run["status"] in FINISHED}
        entries = []
        for entry in session["scenarios"]:
            if run := finished.get(entry["scenario_id"]):
                entry = {**entry, "status": run["status"], "run_id": run["run_id"], "summary": run["summary"]}
            elif entry["status"] in (PENDING, RUNNING):
                entry = {**entry, "status": NOT_RUN}
            entries.append(entry)
        return self.sessions.update_one(
            {"session_id": session_id, "status": {"$in": list(only)}},
            {"$set": {"status": status, "summary": summary[:2000], "finished_at": now(), "scenarios": entries},
             "$unset": {"active": ""}},
        ).modified_count == 1

    def session_runs(self, session_id):
        """A session's runs in the order they were made."""
        return list(
            self.runs.find({"session_id": session_id}, {"_id": 0, "active": 0, "live": 0})
            .sort("requested_at", ASCENDING)
        )

    def get_session(self, session_id, organization_id=None):
        query = {"session_id": session_id, **({"organization_id": organization_id} if organization_id else {})}
        return self.sessions.find_one(query, {"_id": 0, "active": 0})

    def list_sessions(self, organization_id, limit=10):
        """Newest first."""
        fields = {"_id": 0, "active": 0, "exploration": 0, "replay": 0}
        recent = list(self.sessions.find({"organization_id": organization_id}, fields)
                      .sort("requested_at", DESCENDING).limit(limit))
        # Keep approved artifacts accessible from Earlier sessions after newer runs.
        older = self.sessions.find({
            "organization_id": organization_id, "approvals": {"$exists": True},
            "session_id": {"$nin": [row["session_id"] for row in recent]},
        }, fields).sort("requested_at", DESCENDING)
        return [*recent, *older]

    def interrupt_stale_sessions(self, organization_id):
        """Close sessions a stopped process left open. Close their runs first: each scenario takes its
        run's outcome."""
        stale = [
            row["session_id"]
            for row in self.sessions.find(
                {"organization_id": organization_id, "status": {"$in": [QUEUED, RUNNING]}}, {"session_id": 1}
            )
        ]
        for session_id in stale:
            reason = "The process running these tests stopped before they finished."
            # At most one objective can be executing. Keep its pre-action snapshot and
            # mark it interrupted instead of leaving a live test in a closed report.
            self.sessions.update_one(
                {"session_id": session_id, "active": True, "exploration.tests.status": RUNNING},
                {"$set": {"exploration.tests.$.status": BLOCKED, "exploration.tests.$.actual": reason,
                          "exploration.reason": reason, "exploration.counts.running": 0},
                 "$inc": {"exploration.counts.blocked": 1}},
            )
            self.finish_session(session_id, BLOCKED, reason)
        return stale
