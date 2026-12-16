"""Carry out one queued run from start to recorded outcome.

The same code serves the command line and the application's worker. Whatever happens, the run ends
in a finished state and the test database is removed.
"""

import hashlib
import json
import logging
import secrets
import shutil
import threading
import time
from queue import Empty

from ..app.config import ROOT, STATE
from .environment import EnvironmentFailed, Target, child_environment, kill_tree, lines_of, spawn, target_name
from .scenarios import SCENARIOS, verdicts
from .storage import ERROR, FAILED, INTERRUPTED, PASSED, RUNNING

log = logging.getLogger("requirements_studio.functional_testing")

EVIDENCE_ROOT = STATE / "functional-tests"
EVIDENCE_TYPES = {".png": "image/png", ".json": "application/json", ".log": "text/plain", ".txt": "text/plain"}


def evidence_manifest(folder):
    rows = []
    for path in sorted(folder.iterdir()):
        if path.is_file() and path.suffix in EVIDENCE_TYPES:
            data = path.read_bytes()
            rows.append({"name": path.name, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
    return rows


def drive(scenario, url, folder, password, record, deadline, cancel):
    """Run the browser script, record each step as it is reported, and return its own result."""
    node = shutil.which("node")
    if not node:
        raise EnvironmentFailed("Node.js is required to drive the browser and was not found.")
    env = child_environment({"STUDIO_TEST_PASSWORD": password, "STUDIO_TEST_EVIDENCE": str(folder)})
    with open(folder / "browser.log", "w", encoding="utf-8") as errors:
        process = spawn([node, str(ROOT / scenario.script), url], env, errors)
        try:
            output, steps, result = lines_of(process.stdout), [], None
            while True:
                if cancel.is_set():
                    raise InterruptedError
                if time.monotonic() > deadline:
                    raise EnvironmentFailed("The run exceeded its time limit and was stopped.")
                try:
                    line = output.get(timeout=0.5)
                except Empty:
                    continue
                if line is None:
                    return steps, result
                if not line.startswith("{"):
                    continue
                event = json.loads(line)
                if event.get("event") == "step_started":  # progress only; never counted as a result
                    record({**{k: v for k, v in event.items() if k != "event"}, "status": RUNNING})
                elif event.get("event") == "step":
                    step = {k: v for k, v in event.items() if k != "event"}
                    steps.append(step)
                    record(step)
                elif event.get("event") == "result":
                    result = event
        finally:
            kill_tree(process)


def judge(scenario, steps, result, checks):
    """Passed only when every expected step passed, nothing else went wrong and the data agrees."""
    failed = [s for s in steps if s["status"] != "passed"]
    if failed:
        return FAILED, f"Step '{failed[0]['title']}' failed: {failed[0].get('error', '')}"
    missing = [s for s in scenario.step_ids if s not in {x["step_id"] for x in steps}]
    if result is None:
        return ERROR, "The browser script stopped without reporting a result."
    if missing:
        return ERROR, "The browser script did not run these steps: " + ", ".join(missing)
    if result.get("page_errors"):
        return FAILED, "The application raised an uncaught error in the browser: " + result["page_errors"][0]
    if result.get("server_errors"):
        return FAILED, "The application returned a server error: " + result["server_errors"][0]
    bad = [c for c in checks if not c["passed"]]
    if bad:
        return FAILED, "Database check failed: " + bad[0]["check"]
    if result.get("status") != "passed":
        return ERROR, "The browser script reported failure without a failed step."
    return PASSED, f"{len(steps)} steps and {len(checks)} database checks passed."


def execute(store, run_id, mongodb_uri, timeout_seconds, cancel=None, options=None):
    """Execute a queued run. Returns its final record."""
    cancel = cancel or threading.Event()
    run = store.get(run_id)
    scenario = SCENARIOS.get(run["scenario"])
    database = target_name()
    if not store.start(run_id, database):
        return store.get(run_id)
    folder = EVIDENCE_ROOT / run_id
    folder.mkdir(parents=True, exist_ok=True)
    password = secrets.token_urlsafe(24)
    status, summary, checks, steps = ERROR, "The run did not finish.", [], []
    started = time.monotonic()
    try:
        if scenario is None:
            raise EnvironmentFailed("Unknown scenario.")
        with Target(mongodb_uri, database, password, folder / "application.log", options, cancel) as target:
            steps, result = drive(
                scenario, target.info["url"], folder, password,
                lambda step: store.add_step(run_id, step), started + timeout_seconds, cancel,
            )
            final = target.stop()  # the application has stopped; its database is still readable
            if result is not None and all(s["status"] == "passed" for s in steps):
                checks = scenario.verify(target.client_database(), final)
        status, summary = judge(scenario, steps, result, checks)
    except InterruptedError:
        by = (store.get(run_id).get("stop_requested_by") or {}).get("name")
        status = INTERRUPTED
        summary = f"Stopped by {by} before it finished." if by else "The run was stopped before it finished."
    except EnvironmentFailed as exc:
        summary = str(exc)
    except Exception as exc:  # any other fault is an error of the harness, never a silent pass
        log.exception("functional test run failed")
        summary = f"The test harness failed: {type(exc).__name__}."
    criteria = verdicts(scenario, steps, checks) if scenario else []
    (folder / "summary.json").write_text(
        json.dumps(
            {
                "run_id": run_id, "scenario": run["scenario"], "status": status, "summary": summary,
                "duration_seconds": round(time.monotonic() - started, 1), "criteria": criteria,
                "steps": steps, "checks": checks,
            },
            indent=2,
        ),
        encoding="utf-8",
    )
    store.finish(run_id, status, summary, evidence_manifest(folder), checks, criteria)
    return store.get(run_id)
