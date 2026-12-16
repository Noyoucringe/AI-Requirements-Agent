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

from ..app.rbac import resolve
from ..app.rbac.principal import ResourceScope
from .environment import drop_target
from .runner import execute
from .storage import BLOCKED, ERROR, INTERRUPTED, QUEUED, READY, Busy, RunStore, now

log = logging.getLogger("requirements_studio.functional_testing")

PLAN_LIFETIME = timedelta(minutes=30)
REQUIREMENTS_SEARCHED = 500


def recover(runs, mongodb_uri, organization_id):
    """Close this owner's unfinished runs and remove the test databases they left behind."""
    for name in runs.interrupt_stale(organization_id):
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
        self.task = self.current = self._planner = None
        self.closing = False

    async def start(self):
        await asyncio.to_thread(self.runs.setup)
        await asyncio.to_thread(recover, self.runs, self.uri, self.app_store.org_id)
        self.task = asyncio.create_task(self.loop())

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

    async def plan(self, who, instruction, project, scope):
        """Plan one instruction and keep the result, ready or blocked, for review."""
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
        usage = None
        try:
            result, usage = await planner.plan(
                instruction,
                permitted=who.allows("functional_tests.run", scope),
                requirements=requirements,
                preferences=await self.app_store.prefs(),
            )
        finally:
            if usage and usage.records:
                await self.app_store.db.llm_requests.insert_many(
                    [dict(row, kind="functional_test_plan") for row in usage.records]
                )
        created = now()
        found = result.get("plan") or {
            "scenario": None, "criteria": [], "reference_criteria": [], "explanation": "",
        }
        plan = {
            "plan_id": "FTP-" + uuid4().hex,
            "organization_id": who.organization_id,
            "project_id": project["project_id"] if project else None,
            "project_name": project.get("name") if project else None,
            "requested_by": {"account_id": who.account_id, "name": who.name},
            "instruction": instruction.strip(),
            "status": BLOCKED if "blocked" in result else READY,
            "blocked": result.get("blocked"),
            **found,
            "limits": {
                "run_timeout_seconds": self.cfg.functional_tests_timeout_seconds,
                "model_calls_during_run": 0,
                "environment": "A throwaway copy of the application with its own database and synthetic "
                "people, removed afterwards. No project record is read or changed.",
            },
            "planner": planner.describe_usage(usage),
            "created_at": created,
            "expires_at": created + PLAN_LIFETIME,
            "run_id": None,
        }
        await asyncio.to_thread(self.runs.save_plan, plan)
        return plan

    # Running and stopping.

    async def submit(self, who, scenario, project_id=None, plan_id=None):
        run = await asyncio.to_thread(
            self.runs.create,
            who.organization_id,
            scenario,
            {"account_id": who.account_id, "name": who.name},
            project_id,
            plan_id,
        )
        self.cancels[run["run_id"]] = threading.Event()
        self.queue.put_nowait(run["run_id"])
        return run

    async def run_plan(self, who, plan):
        """Claim a ready plan and queue its run. None when the plan was no longer ready."""
        if not await asyncio.to_thread(self.runs.claim_plan, plan["plan_id"]):
            return None
        try:
            run = await self.submit(who, plan["scenario"]["scenario_id"], plan["project_id"], plan["plan_id"])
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
            self.runs.finish, run_id, INTERRUPTED, f"Stopped by {who.name} before it started.", only=(QUEUED,)
        )
        return True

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
                        self.runs.finish, run_id, ERROR, "Access was withdrawn before the run started."
                    )
                    continue
                self.current = asyncio.ensure_future(
                    asyncio.to_thread(
                        execute, self.runs, run_id, self.uri, self.cfg.functional_tests_timeout_seconds, cancel
                    )
                )
                await asyncio.shield(self.current)
            except Exception:
                log.exception("functional test worker failed")
                with suppress(Exception):
                    await asyncio.to_thread(self.runs.finish, run_id, ERROR, "The test worker failed.")
            finally:
                self.current = None
                self.cancels.pop(run_id, None)
