"""The application's side of functional testing: planning, the background worker and stopping.

It follows jobs.py: one worker, a queue, interrupted work closed at start-up, and the requester's
permission checked again immediately before anything is started. A run itself is blocking
(processes and pipes), so it executes on a thread.

A unit of work is one run, or one testing session: every registered scenario in turn.
"""

import asyncio
import logging
import threading
from contextlib import suppress
from datetime import timedelta
from types import SimpleNamespace
from uuid import uuid4

from ..app.budget import LEDGER, Ledger
from ..app.rbac import resolve
from ..app.rbac.principal import Principal, ResourceScope
from .access_requests import AccessStore
from .defects import DefectStore
from .environment import drop_target
from .environments import ENVIRONMENTS, ISOLATED
from .external.config import EnvironmentStore
from .reports import purge_reports, write_both, write_session
from .runner import execute, purge_evidence, salvage
from .scenarios import SCENARIOS, unavailable
from .smoke import SuiteStore
from .storage import BLOCKED, CANCELLED, FAILED, PASSED, QUEUED, READY, RUNNING, Busy, RunStore, now

log = logging.getLogger("requirements_studio.functional_testing")

PLAN_LIFETIME = timedelta(minutes=30)
REQUIREMENTS_SEARCHED = 500
PLANNING_LEDGER = "functional_test_planning"
USAGE_KIND = "functional_test_plan"
ANALYSIS_KIND = "functional_test_analysis"


def recover(runs, mongodb_uri, organization_id):
    """Close this owner's unfinished runs and sessions and remove what they left behind: test
    databases, and traces and logs that were never cleaned of credentials."""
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
    for session_id in runs.interrupt_stale_sessions(organization_id):
        write_session(runs, session_id)


def session_outcome(statuses, stopped_by=None):
    """(status, summary) of a session from what became of each of its scenarios."""
    total = len(statuses)
    count = {key: statuses.count(key) for key in (PASSED, FAILED, BLOCKED)}
    unfinished = total - sum(count.values())
    parts = [f"{count[PASSED]} passed", f"{count[FAILED]} failed", f"{count[BLOCKED]} blocked"]
    if unfinished:
        parts.append(f"{unfinished} not completed")
    summary = ", ".join(parts) + f" of {total} scenarios."
    if stopped_by and unfinished:
        return CANCELLED, f"Stopped by {stopped_by}: {summary}"
    if count[FAILED]:
        return FAILED, summary
    return (PASSED if count[PASSED] == total else BLOCKED), summary


class FunctionalTests:
    def __init__(self, store, provider):
        self.app_store, self.provider = store, provider
        self.cfg = store.cfg
        self.uri = self.cfg.mongodb_uri.get_secret_value()
        self.runs = RunStore(self.uri, self.cfg.functional_results_database)
        self.environments = EnvironmentStore(self.runs.db)
        self.defects = DefectStore(self.runs.db)
        self.suites = SuiteStore(self.runs.db)
        self.access = AccessStore(self.runs.db)
        self.queue = asyncio.Queue()  # (kind, id); the store admits one unfinished run or session at a time
        self.cancels = {}  # run_id or session_id -> threading.Event, for unfinished work
        self.admission = asyncio.Lock()  # a run and a session are never admitted at the same moment
        self.task = self.current = self._planner = self._investigator = self.ledger = None
        # The application's own embedding model, shared once the application has created it: requirement
        # retrieval for testing uses the same ranking as the rest of the application.
        self.embedder = None
        self.investigating = set()  # run_ids being investigated now
        self.investigation = None  # (session_id, task) of the investigation a session is waiting for
        self.closing = False

    async def start(self):
        # All planning together is held against this, as well as against the application's allowance.
        self.ledger = Ledger(
            self.app_store.db, self.cfg.functional_tests_plan_allowance_usd, PLANNING_LEDGER,
            "FUNCTIONAL_TESTS_PLAN_ALLOWANCE_USD",
        )
        await self.ledger.open()
        await asyncio.to_thread(self.runs.setup)
        await asyncio.to_thread(self.environments.setup)
        await asyncio.to_thread(self.defects.setup)
        await asyncio.to_thread(self.suites.setup)
        await asyncio.to_thread(self.access.setup)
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
        if self.investigation:
            self.investigation[1].cancel()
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
        async with self.admission:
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
            self.queue.put_nowait(("run", run["run_id"]))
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

    async def start_session(self, who, mode="live", strategy="regression", replay=None, environment=None,
                            device="desktop", suite=None):
        """Admit one exploration, approved replay or registered suite through the same lock."""
        # A session on an authorized application is an autonomous session with an environment: the screen, the owner
        # check and the approval of generated tests all know it by that name.
        strategy = "autonomous" if strategy == "environment" else strategy
        async with self.admission:
            session = await asyncio.to_thread(
                self.runs.create_session,
                who.organization_id,
                [(s.scenario_id, s.title) for s in SCENARIOS.values()] if strategy == "regression" else [],
                {"account_id": who.account_id, "name": who.name},
                mode,
                self.cfg.functional_tests_auto_investigate if strategy == "regression" else False,
                strategy, replay,
                {**({"project_id": environment["project_id"], "environment": environment} if environment else {}),
                 "device": device,
                 **({"smoke": {"suite_id": suite["suite_id"], "name": suite["name"], "cases": suite["cases"]}} if suite else {})},
            )
            self.cancels[session["session_id"]] = threading.Event()
            self.queue.put_nowait(("session", session["session_id"]))
        return session

    async def stop_run(self, who, run_id):
        """Ask one run to stop. False when it had already finished."""
        run = await asyncio.to_thread(self.runs.get, run_id)
        if run and run.get("session_id"):  # stopping one scenario of a session stops the session
            return run["status"] in (QUEUED, RUNNING) and await self.stop_session(who, run["session_id"])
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

    async def stop_session(self, who, session_id):
        """Stop the scenario in progress and everything after it. False when it had already finished."""
        requester = {"account_id": who.account_id, "name": who.name}
        if not await asyncio.to_thread(self.runs.request_session_stop, session_id, requester):
            return False
        # The run in progress records who stopped it before it is told to stop.
        for run in await asyncio.to_thread(self.runs.session_runs, session_id):
            await asyncio.to_thread(self.runs.request_stop, run["run_id"], requester)
        if event := self.cancels.get(session_id):
            event.set()
        if self.investigation and self.investigation[0] == session_id:
            self.investigation[1].cancel()
        # Still waiting in the queue: finish it here. Once claimed, the worker finishes it.
        if await asyncio.to_thread(
            self.runs.finish_session, session_id, CANCELLED, f"Stopped by {who.name} before it started.",
            only=(QUEUED,),
        ):
            await asyncio.to_thread(write_session, self.runs, session_id)
        return True

    def write_if_finished(self, run_id):
        write_both(self.runs, run_id)  # does nothing for a run that is still going

    async def authorized(self, record, permission="functional_tests.run"):
        """Whether whoever asked for this run or session still holds ``permission``, checked before
        anything is started."""
        account_id, project_id = record["requested_by"].get("account_id"), record.get("project_id")
        operator = Principal.local_operator(self.app_store.org_id).account_id
        if not self.cfg.auth_required and account_id in (None, operator):
            return True  # single-user local mode: the server's own operator, which has no account
        if not account_id:
            return False
        db = self.app_store.db
        account = await db.accounts.find_one({"account_id": account_id})
        if account is None:
            return False
        who = await resolve(db, account, self.app_store.org_id)
        portfolio = None
        if project_id:
            project = await db.projects.find_one(
                {"project_id": project_id, "organization_id": self.app_store.org_id}
            )
            if project is None:
                return False
            portfolio = project.get("portfolio_id")
        scope = ResourceScope(self.app_store.org_id, portfolio, project_id)
        if not who.active:
            return False
        if who.allows(permission, scope):
            return True
        if record.get("environment") and permission == "functional_tests.run_all" and project_id:
            # An authorized application is open to whoever may run tests on its project: by role, or by an approved
            # request. Withdrawing either ends the session at its next step.
            return who.allows("functional_tests.run", scope) or await asyncio.to_thread(
                self.access.granted, self.app_store.org_id, account_id, project_id)
        return False

    def execute_in_thread(self, run_id, cancel):
        return asyncio.to_thread(
            execute, self.runs, run_id, self.uri, self.cfg.functional_tests_timeout_seconds, cancel,
            slow_mo_ms=self.cfg.functional_tests_slow_mo_ms,
        )

    async def run_queued(self, run_id, cancel):
        run = await asyncio.to_thread(self.runs.get, run_id)
        if run["status"] != QUEUED:  # stopped while it waited
            return
        if not await self.authorized(run):
            await asyncio.to_thread(self.runs.finish, run_id, BLOCKED, "Access was withdrawn before the run started.")
            await asyncio.to_thread(self.write_if_finished, run_id)
            return
        await self.execute_in_thread(run_id, cancel)

    async def run_session(self, session_id, cancel):
        """Every scenario of one session, one after another. The session is closed however this ends."""
        session = await asyncio.to_thread(self.runs.get_session, session_id)
        if session["status"] != QUEUED or not await asyncio.to_thread(self.runs.start_session, session_id):
            return  # stopped while it waited
        if session.get("strategy", "regression") != "regression":
            from .exploration.execution import explore

            try:
                status, summary = await explore(self, session, cancel)
            except Exception as exc:
                log.warning("exploration worker failed: %s", type(exc).__name__)
                status, summary = BLOCKED, "Worker interrupted. See the evidence collected so far."
            await asyncio.to_thread(self.runs.finish_session, session_id, status, summary)
            await asyncio.to_thread(write_session, self.runs, session_id)
            return
        refused = None
        try:
            for entry in session["scenarios"]:
                if cancel.is_set():
                    break
                if not await self.authorized(session, "functional_tests.run_all"):
                    refused = "Access was withdrawn while the tests were running."
                    break
                try:
                    await self.run_scenario(session, entry["scenario_id"], cancel)
                except Exception:  # one scenario that cannot be run never hides the results of the others
                    log.exception("functional test session: %s could not be run", entry["scenario_id"])
                    await self.abandon_scenario(session_id, entry["scenario_id"])
        finally:
            await self.close_session(session_id, refused)

    async def run_scenario(self, session, scenario_id, cancel):
        session_id, scenario = session["session_id"], SCENARIOS.get(scenario_id)
        reason = unavailable(scenario) if scenario else "This scenario no longer exists."
        if reason:
            await asyncio.to_thread(
                self.runs.set_session_scenario, session_id, scenario_id, status=BLOCKED, summary=reason
            )
            return
        run = await asyncio.to_thread(
            self.runs.create, session["organization_id"], scenario_id, session["requested_by"],
            mode=session["mode"], session_id=session_id,
        )
        run_id = run["run_id"]
        await asyncio.to_thread(
            self.runs.set_session_scenario, session_id, scenario_id, run_id=run_id, status=RUNNING
        )
        # Read after the run exists, so a stop asked for between two scenarios cannot slip past.
        stopped = (await asyncio.to_thread(self.runs.get_session, session_id)).get("stop_requested_by")
        if stopped:
            await asyncio.to_thread(
                self.runs.finish, run_id, CANCELLED, f"Stopped by {stopped['name']} before it started."
            )
        else:
            self.cancels[run_id] = cancel
            try:
                await self.execute_in_thread(run_id, cancel)
            finally:
                self.cancels.pop(run_id, None)
        result = await asyncio.to_thread(self.runs.get, run_id)
        await asyncio.to_thread(
            self.runs.set_session_scenario, session_id, scenario_id, status=result["status"],
            summary=result["summary"],
        )
        if session["investigate"] and result["status"] == FAILED and not cancel.is_set():
            await self.investigate_for(session, result)

    async def abandon_scenario(self, session_id, scenario_id):
        """Close whatever a fault in the worker left open for one scenario."""
        summary = "The test worker failed."
        for run in await asyncio.to_thread(self.runs.session_runs, session_id):
            if run["scenario"] == scenario_id:
                await asyncio.to_thread(self.runs.finish, run["run_id"], BLOCKED, summary)
        await asyncio.to_thread(
            self.runs.set_session_scenario, session_id, scenario_id, status=BLOCKED, summary=summary
        )

    async def investigate_for(self, session, run):
        """The model's opinion on one failed scenario of a session that asks for it. It can be stopped,
        and failing to get it changes nothing about the result."""
        who = SimpleNamespace(**session["requested_by"])
        self.investigating.add(run["run_id"])
        task = asyncio.ensure_future(self.investigate(who, run))
        self.investigation = (session["session_id"], task)
        try:
            await asyncio.wait({task})
            if not task.cancelled() and task.exception():
                log.warning("automatic investigation failed: %s", type(task.exception()).__name__)
        finally:
            self.investigation = None
            self.investigating.discard(run["run_id"])

    async def close_session(self, session_id, refused=None):
        session = await asyncio.to_thread(self.runs.get_session, session_id)
        runs = await asyncio.to_thread(self.runs.session_runs, session_id)
        results = {run["scenario"]: run["status"] for run in runs}
        statuses = [results.get(entry["scenario_id"], entry["status"]) for entry in session["scenarios"]]
        status, summary = session_outcome(statuses, (session.get("stop_requested_by") or {}).get("name"))
        reason = "The application stopped before the tests finished." if self.closing else refused
        if reason and status != CANCELLED and any(s not in (PASSED, FAILED, BLOCKED) for s in statuses):
            summary = f"{reason} {summary}"
        await asyncio.to_thread(self.runs.finish_session, session_id, status, summary)
        await asyncio.to_thread(write_session, self.runs, session_id)

    async def loop(self):
        while True:
            kind, item = await self.queue.get()
            cancel = self.cancels.setdefault(item, threading.Event())
            if self.closing:
                cancel.set()
            work = self.run_session if kind == "session" else self.run_queued
            try:
                self.current = asyncio.ensure_future(work(item, cancel))
                await asyncio.shield(self.current)
                await self.purge()
            except Exception:
                log.exception("functional test worker failed")
                finish = self.runs.finish_session if kind == "session" else self.runs.finish
                with suppress(Exception):
                    await asyncio.to_thread(finish, item, BLOCKED, "The test worker failed.")
            finally:
                self.current = None
                self.cancels.pop(item, None)
