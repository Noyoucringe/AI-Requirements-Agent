"""The application's side of functional testing: planning, the background worker and stopping.

It follows jobs.py: one worker, a queue, interrupted work closed at start-up, and the requester's
permission checked again immediately before anything is started. A run itself is blocking
(processes and pipes), so it executes on a thread.
"""

import asyncio
import logging
import threading
from contextlib import suppress
from datetime import timedelta
from uuid import uuid4

from ..app.budget import LEDGER, Ledger
from ..app.rbac import resolve
from ..app.rbac.principal import ResourceScope
from .environment import drop_target
from .environments import ENVIRONMENTS, ISOLATED
from .reports import purge_reports, write_both
from .runner import execute, purge_evidence, salvage
from .scenarios import SCENARIOS
from .storage import BLOCKED, CANCELLED, QUEUED, READY, Busy, RunStore, now

log = logging.getLogger("requirements_studio.functional_testing")

PLAN_LIFETIME = timedelta(minutes=30)
REQUIREMENTS_SEARCHED = 500
PLANNING_LEDGER = "functional_test_planning"
USAGE_KIND = "functional_test_plan"
ANALYSIS_KIND = "functional_test_analysis"


def recover(runs, mongodb_uri, organization_id):
    """Close this owner's unfinished runs and remove what they left behind: test databases, and
    traces and logs that were never cleaned of credentials."""
    for run_id, name in runs.interrupt_stale(organization_id):
        try:
            runs.set_evidence(run_id, salvage(run_id))
        except OSError as exc:
            log.warning("could not tidy evidence of %s: %s", run_id, type(exc).__name__)
        write_both(runs, run_id)
        if not name:
            continue
        try:
            drop_target(mongodb_uri, name)
        except Exception as exc:  # recovery must not stop the application from starting
            log.warning("could not remove test database %s: %s", name, type(exc).__name__)


class FunctionalTests:
    def __init__(self, store, provider):
        self.app_store, self.provider = store, provider
        self.cfg = store.cfg
        self.uri = self.cfg.mongodb_uri.get_secret_value()
        self.runs = RunStore(self.uri, self.cfg.functional_results_database)
        self.queue = asyncio.Queue()  # the store admits one unfinished run at a time
        self.cancels = {}  # run_id -> threading.Event, one per unfinished run
        self.task = self.current = self._planner = self._investigator = self.ledger = None
        self.investigating = set()  # run_ids being investigated now
        self.closing = False

    async def start(self):
        # All planning together is held against this, as well as against the application's allowance.
        self.ledger = Ledger(
            self.app_store.db, self.cfg.functional_tests_plan_allowance_usd, PLANNING_LEDGER,
            "FUNCTIONAL_TESTS_PLAN_ALLOWANCE_USD",
        )
        await self.ledger.open()
        await asyncio.to_thread(self.runs.setup)
        await asyncio.to_thread(recover, self.runs, self.uri, self.app_store.org_id)
        await self.purge()
        self.task = asyncio.create_task(self.loop())

    async def purge(self):
        """Apply the evidence retention limits. A fault here never stops a run or the application."""
        try:
            await asyncio.to_thread(
                purge_evidence, self.runs, self.app_store.org_id,
                self.cfg.functional_tests_evidence_days, self.cfg.functional_tests_evidence_runs,
                self.cfg.functional_tests_failed_evidence_days,
            )
            await asyncio.to_thread(purge_reports, self.cfg.functional_tests_report_days)
        except Exception:
            log.exception("could not apply evidence retention")

    async def stop(self):
        self.closing = True
        for event in self.cancels.values():
            event.set()
        if self.current:
            # A thread cannot be cancelled: wait for it to stop its processes and clean up.
            with suppress(Exception):
                await asyncio.shield(self.current)
        if self.task:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
        self.runs.close()

    # Planning.

    def planner(self):
        if self._planner is None:
            from .planner import Planner  # LangGraph is loaded only when a plan is first asked for

            self._planner = Planner(self.provider, self.cfg)
        return self._planner

    async def spending(self):
        """What planning and the whole application have spent against their allowances."""
        rows = {
            row["_id"]: row
            async for row in self.app_store.db.spend_ledger.find({"_id": {"$in": [PLANNING_LEDGER, LEDGER]}})
        }

        def summary(name):
            row = rows.get(name) or {}
            spent = row.get("spent_usd", 0.0) + row.get("reserved_usd", 0.0)
            return {"allowance_usd": row.get("allowance_usd"), "spent_usd": round(spent, 6)}

        return {"planning": summary(PLANNING_LEDGER), "application": summary(LEDGER)}

    async def plan(self, who, instruction, project, scope, environment=ISOLATED, scenario_id=None):
        """Plan one instruction and keep the result, ready or blocked, for review. Nothing is run."""
        requirements = []
        if project and who.allows("requirements.read", scope):
            requirements = await (
                self.app_store.db.requirements.find(
                    {
                        "organization_id": who.organization_id,
                        "project_id": project["project_id"],
                        "status": "approved",
                    },
                    {"_id": 0, "requirement_id": 1, "title": 1, "version": 1, "template.criteria": 1,
                     "acceptance_criteria": 1},
                )
                .sort("requirement_id", 1)
                .limit(REQUIREMENTS_SEARCHED)
                .to_list()
            )
        planner = self.planner()
        plan_id = "FTP-" + uuid4().hex
        preferences = await self.app_store.prefs()
        usage = planner.usage(preferences, self.ledger)
        try:
            result, _ = await planner.plan(
                instruction,
                permitted=who.allows("functional_tests.run", scope),
                requirements=requirements,
                preferences=preferences,
                usage=usage,
                selected=scenario_id,
            )
        finally:
            # Kept even when planning is cancelled: a request that was sent may have been billed.
            if usage.records:
                await self.app_store.db.llm_requests.insert_many(
                    [
                        dict(row, kind=USAGE_KIND, plan_id=plan_id, account_id=who.account_id,
                             project_id=project["project_id"] if project else None)
                        for row in usage.records
                    ]
                )
        created = now()
        found = result.get("plan") or {
            "scenario": None, "criteria": [], "reference_criteria": [], "explanation": "",
        }
        plan = {
            "plan_id": plan_id,
            "organization_id": who.organization_id,
            "project_id": project["project_id"] if project else None,
            "project_name": project.get("name") if project else None,
            "environment": {"environment_id": environment, "title": ENVIRONMENTS[environment].title},
            "requested_by": {"account_id": who.account_id, "name": who.name},
            "instruction": instruction.strip(),
            "status": BLOCKED if "blocked" in result else READY,
            "blocked": result.get("blocked"),
            **found,
            "limits": {
                "run_timeout_seconds": self.cfg.functional_tests_timeout_seconds,
                "model_calls_during_run": 0,
                "environment": ENVIRONMENTS[environment].description,
            },
            "planner": planner.describe_usage(usage),
            "created_at": created,
            "expires_at": created + PLAN_LIFETIME,
            "run_id": None,
        }
        await asyncio.to_thread(self.runs.save_plan, plan)
        return plan

    # Investigating a failure.

    async def investigate(self, who, run):
        """Ask the model for suspected causes of one finished run, within the planning limits."""
        if self._investigator is None:
            from .investigator import Investigator

            self._investigator = Investigator(self.planner())
        run_id = run["run_id"]
        steps = await asyncio.to_thread(self.runs.steps_of, run_id)
        events = await asyncio.to_thread(self.runs.diagnostics_of, run_id)
        preferences = await self.app_store.prefs()
        usage = self.planner().usage(preferences, self.ledger)
        try:
            result = await self._investigator.investigate(
                run, steps, events, SCENARIOS.get(run["scenario"]), preferences=preferences, usage=usage
            )
        finally:
            if usage.records:  # kept even when cancelled: a request that was sent may have been billed
                await self.app_store.db.llm_requests.insert_many(
                    [
                        dict(row, kind=ANALYSIS_KIND, run_id=run_id, account_id=who.account_id,
                             project_id=run.get("project_id"))
                        for row in usage.records
                    ]
                )
        result.update(at=now(), requested_by=who.name)
        # A result that could not be had is not kept, so it can be asked for again.
        if not result["unavailable"] and await asyncio.to_thread(self.runs.set_analysis, run_id, result):
            await asyncio.to_thread(self.write_if_finished, run_id)
        return result

    # Running and stopping.

    async def submit(self, who, plan, mode="headless"):
        run = await asyncio.to_thread(
            self.runs.create,
            who.organization_id,
            plan["scenario"]["scenario_id"],
            {"account_id": who.account_id, "name": who.name},
            plan["project_id"],
            plan["plan_id"],
            plan["instruction"],
            plan["environment"]["environment_id"],
            mode,
        )
        self.cancels[run["run_id"]] = threading.Event()
        self.queue.put_nowait(run["run_id"])
        return run

    async def run_plan(self, who, plan, mode="headless"):
        """Claim a ready plan and queue its run: the only way the API starts one. None when the plan
        was no longer ready."""
        if not await asyncio.to_thread(self.runs.claim_plan, plan["plan_id"]):
            return None
        try:
            run = await self.submit(who, plan, mode)
        except Busy:
            await asyncio.to_thread(self.runs.release_plan, plan["plan_id"])
            raise
        await asyncio.to_thread(self.runs.link_plan, plan["plan_id"], run["run_id"])
        return run

    async def stop_run(self, who, run_id):
        """Ask one run to stop. False when it had already finished."""
        requester = {"account_id": who.account_id, "name": who.name}
        if not await asyncio.to_thread(self.runs.request_stop, run_id, requester):
            return False
        if event := self.cancels.get(run_id):
            event.set()
        # Still waiting in the queue: finish it here. Once claimed, the run stops itself.
        await asyncio.to_thread(
            self.runs.finish, run_id, CANCELLED, f"Stopped by {who.name} before it started.", only=(QUEUED,)
        )
        await asyncio.to_thread(self.write_if_finished, run_id)
        return True

    def write_if_finished(self, run_id):
        write_both(self.runs, run_id)  # does nothing for a run that is still going

    async def authorized(self, run):
        account_id = run["requested_by"].get("account_id")
        if not account_id:
            return not self.cfg.auth_required  # single-user local mode records no account
        db = self.app_store.db
        account = await db.accounts.find_one({"account_id": account_id})
        if account is None:
            return False
        who = await resolve(db, account, self.app_store.org_id)
        portfolio = None
        if run.get("project_id"):
            project = await db.projects.find_one(
                {"project_id": run["project_id"], "organization_id": self.app_store.org_id}
            )
            if project is None:
                return False
            portfolio = project.get("portfolio_id")
        scope = ResourceScope(self.app_store.org_id, portfolio, run.get("project_id"))
        return who.active and who.allows("functional_tests.run", scope)

    async def loop(self):
        while True:
            run_id = await self.queue.get()
            cancel = self.cancels.setdefault(run_id, threading.Event())
            if self.closing:
                cancel.set()
            try:
                run = await asyncio.to_thread(self.runs.get, run_id)
                if run["status"] != QUEUED:  # stopped while it waited
                    continue
                if not await self.authorized(run):
                    await asyncio.to_thread(
                        self.runs.finish, run_id, BLOCKED, "Access was withdrawn before the run started."
                    )
                    await asyncio.to_thread(self.write_if_finished, run_id)
                    continue
                self.current = asyncio.ensure_future(
                    asyncio.to_thread(
                        execute, self.runs, run_id, self.uri, self.cfg.functional_tests_timeout_seconds, cancel,
                        slow_mo_ms=self.cfg.functional_tests_slow_mo_ms,
                    )
                )
                await asyncio.shield(self.current)
                await self.purge()
            except Exception:
                log.exception("functional test worker failed")
                with suppress(Exception):
                    await asyncio.to_thread(self.runs.finish, run_id, BLOCKED, "The test worker failed.")
            finally:
                self.current = None
                self.cancels.pop(run_id, None)
