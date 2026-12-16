"""The application's background worker for functional test runs.

It follows jobs.py: one worker, a queue, interrupted work closed at start-up, and the requester's
permission checked again immediately before anything is started. A run itself is blocking
(processes and pipes), so it executes on a thread.
"""

import asyncio
import logging
import threading
from contextlib import suppress

from ..app.rbac import resolve
from ..app.rbac.principal import ResourceScope
from .environment import drop_target
from .runner import execute
from .storage import ERROR, RunStore

log = logging.getLogger("requirements_studio.functional_testing")


def recover(runs, mongodb_uri, organization_id):
    """Close this owner's unfinished runs and remove the test databases they left behind."""
    for name in runs.interrupt_stale(organization_id):
        try:
            drop_target(mongodb_uri, name)
        except Exception as exc:  # recovery must not stop the application from starting
            log.warning("could not remove test database %s: %s", name, type(exc).__name__)


class FunctionalTests:
    def __init__(self, store):
        self.app_store = store
        self.cfg = store.cfg
        self.uri = self.cfg.mongodb_uri.get_secret_value()
        self.runs = RunStore(self.uri, self.cfg.functional_results_database)
        self.queue = asyncio.Queue()  # the store admits one unfinished run at a time
        self.cancel = threading.Event()
        self.task = self.current = None

    async def start(self):
        await asyncio.to_thread(self.runs.setup)
        await asyncio.to_thread(recover, self.runs, self.uri, self.app_store.org_id)
        self.task = asyncio.create_task(self.loop())

    async def stop(self):
        self.cancel.set()
        if self.current:
            # A thread cannot be cancelled: wait for it to stop its processes and clean up.
            with suppress(Exception):
                await asyncio.shield(self.current)
        if self.task:
            self.task.cancel()
            with suppress(asyncio.CancelledError):
                await self.task
        self.runs.close()

    async def submit(self, who, scenario):
        run = await asyncio.to_thread(
            self.runs.create, who.organization_id, scenario, {"account_id": who.account_id, "name": who.name}
        )
        self.queue.put_nowait(run["run_id"])
        return run

    async def authorized(self, run):
        account_id = run["requested_by"].get("account_id")
        if not account_id:
            return not self.cfg.auth_required  # single-user local mode records no account
        account = await self.app_store.db.accounts.find_one({"account_id": account_id})
        if account is None:
            return False
        who = await resolve(self.app_store.db, account, self.app_store.org_id)
        return who.active and who.allows("functional_tests.run", ResourceScope(self.app_store.org_id))

    async def loop(self):
        while True:
            run_id = await self.queue.get()
            try:
                run = await asyncio.to_thread(self.runs.get, run_id)
                if not await self.authorized(run):
                    await asyncio.to_thread(
                        self.runs.finish, run_id, ERROR, "Access was withdrawn before the run started."
                    )
                    continue
                self.current = asyncio.ensure_future(
                    asyncio.to_thread(
                        execute, self.runs, run_id, self.uri, self.cfg.functional_tests_timeout_seconds, self.cancel
                    )
                )
                await asyncio.shield(self.current)
            except Exception:
                log.exception("functional test worker failed")
                with suppress(Exception):
                    await asyncio.to_thread(self.runs.finish, run_id, ERROR, "The test worker failed.")
            finally:
                self.current = None
