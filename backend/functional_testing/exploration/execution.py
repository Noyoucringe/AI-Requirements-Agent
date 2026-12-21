"""Worker adapter for autonomous sessions and human-approved regression replay."""

import asyncio
import logging
import secrets
import time
from contextlib import AsyncExitStack
from urllib.parse import urlsplit

from ...app.ai import Usage
from ...app.budget import EXHAUSTED, Budget, rates
from ...app.models import Problem
from ..environment import EnvironmentFailed, Target, target_name
from ..external import execution as external
from ..external.safety import Unsafe
from ..redaction import Redactor
from ..runner import EVIDENCE_ROOT, PREVIEW, BrowserLost, TimedOut, salvage
from ..storage import BLOCKED, CANCELLED, FAILED, PASSED
from .browser import Browser
from .graph import EXPLORED, REPLAYED, Explorer
from .smoke_run import SmokeRunner

log = logging.getLogger("requirements_studio.functional_testing")


def provider_target(service, preferences):
    cfg = service.cfg
    if not cfg.auth_required or not cfg.functional_tests_autonomous:
        raise Problem("Autonomous testing requires sign-in and explicit server spending approval.", 409)
    target = service.planner().target(preferences)
    address = urlsplit(target.base_url)
    if not target.local and (address.scheme != "https" or address.hostname != "api.deepseek.com"
                             or not cfg.configured(target.provider) or rates(cfg, target) is None):
        raise Problem("Select the configured, priced DeepSeek model or a loopback testing provider.", 409)
    # Planning replies are small, and every request reserves its whole budget before it is sent.
    return target.using(retries=0, transient_retries=0, token_budget=min(target.token_budget, 4096))


class StartupGuard:
    """Include disposable provisioning in the session deadline."""

    def __init__(self, cancel, deadline):
        self.cancel, self.deadline = cancel, deadline

    def is_set(self):
        if time.monotonic() >= self.deadline:
            raise TimedOut
        return self.cancel.is_set()


async def explore(service, session, cancel):
    store, cfg = service.runs, service.cfg
    sid = session["session_id"]
    if not await service.authorized(session, "functional_tests.run_all"):
        return BLOCKED, "Access withdrawn before exploration."
    if cancel.is_set():
        return CANCELLED, "Stopped before exploration."
    row = None
    if session.get("environment"):
        row, refusal = await external.load(service, session)
        if refusal:
            return BLOCKED, refusal
    run = await asyncio.to_thread(store.create, session["organization_id"], "autonomous",
                                  session["requested_by"], project_id=row["project_id"] if row else None,
                                  mode=session["mode"], session_id=sid)
    rid, database = run["run_id"], ("external:" + row["environment_id"] if row else target_name())
    folder = EVIDENCE_ROOT / rid
    status, summary, explorer, redactor, kept = BLOCKED, "Exploration interrupted.", None, None, ()
    preferences = await service.app_store.prefs()
    # Not an analysis session: the request rows must not point at one.
    usage = Usage(preferences.get("provider"), None)
    usage.budget = Budget(cfg.functional_tests_agent_requests, cfg.functional_tests_agent_tokens,
                          cfg.functional_tests_agent_cost_usd)
    usage.ledger = service.ledger
    try:
        await asyncio.to_thread(store.start, rid, database)
        (folder / PREVIEW).mkdir(parents=True, exist_ok=True)
        model = None if session.get("replay") or session.get("strategy") == "smoke" else provider_target(service, preferences)
        password = secrets.token_urlsafe(24)
        limit = min(cfg.functional_tests_timeout_seconds, row["limits"]["minutes"] * 60) if row \
            else cfg.functional_tests_timeout_seconds
        deadline = time.monotonic() + limit
        async with AsyncExitStack() as stack:
            if row:
                browser, redactor = await external.attach(service, row, run, folder, cancel, deadline)
            else:
                target = Target(service.uri, database, password, folder / "application.log", "autonomous",
                                cancel=StartupGuard(cancel, deadline))
                await asyncio.to_thread(target.__enter__)
                stack.push_async_callback(asyncio.to_thread, target.close)
                browser = await asyncio.to_thread(Browser, target, store, run, folder, Redactor(password),
                                                  cancel, deadline, cfg.functional_tests_slow_mo_ms)
            browser.embedder = service.embedder
            browser.device = session.get("device") or "desktop"
            browser.check()
            await asyncio.to_thread(browser.__enter__)
            stack.push_async_callback(asyncio.to_thread, browser.__exit__, None, None, None)
            if session.get("strategy") == "smoke":
                # No model: the approved cases are the plan.
                explorer = SmokeRunner(browser, service, session, session["smoke"], usage)
            else:
                explorer = Explorer(browser, service, session, model, usage)
            if row:  # an environment can shorten a session, never lengthen it
                explorer.cfg = cfg.model_copy(update={"functional_tests_max_actions": row["limits"]["max_actions"]})
            summary = await explorer.run()
            if summary in (EXPLORED, REPLAYED, SmokeRunner.DONE):
                status = PASSED
    except InterruptedError:
        status, summary = CANCELLED, "Testing stopped."
    except (TimedOut, TimeoutError):
        summary = "Execution time limit reached."
    except BrowserLost:
        summary = "Browser lost. Remaining coverage is unverified."
    except PermissionError:
        summary = "Authorization withdrawn."
    except Problem as exc:
        summary = "Model budget reached." if exc.category == EXHAUSTED else "Model planning unavailable."
    except EnvironmentFailed:
        summary = "Isolated environment unavailable."
    except Unsafe as exc:
        summary = str(exc)
    except Exception as exc:
        log.warning("Exploration interrupted: %s", type(exc).__name__)
        summary = "Worker interrupted. Remaining coverage is unverified."
    finally:
        try:
            if explorer:
                for test in explorer.last.get("tests", []):
                    if test["status"] == "running":
                        test.update(status="blocked", actual=summary)
                result = await explorer.persist(explorer.last, summary)
                tally = result["counts"]
                if status != CANCELLED and tally["failed"]:
                    status = FAILED
                elif status == PASSED and (not tally["passed"] or tally["blocked"] or tally["unverified"]):
                    status = BLOCKED
                summary = (f"{tally['passed']} passed, {tally['failed']} failed, {tally['blocked']} blocked, "
                           f"{tally['unverified']} unverified. {summary}")
            if usage.records:
                await service.app_store.db.llm_requests.insert_many([
                    dict(row, kind="functional_exploration", run_id=rid, exploration_session_id=sid,
                         account_id=session["requested_by"]["account_id"]) for row in usage.records
                ])
        finally:
            # Only masked screenshots survive, even on a worker or browser fault.
            try:
                if row and redactor:
                    kept, notes = await asyncio.to_thread(external.finalize, folder, redactor, cfg)
                    if explorer and notes:
                        explorer.last["notes"] = notes
                manifest = await asyncio.to_thread(salvage, rid, kept)
            except OSError:
                manifest = []
            await asyncio.to_thread(store.finish, rid, status, summary, manifest)
    return status, summary
