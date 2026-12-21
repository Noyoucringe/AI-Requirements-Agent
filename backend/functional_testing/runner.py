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
from datetime import UTC, datetime, timedelta
from queue import Empty

from ..app.config import ROOT, STATE
from . import diagnostics, reports
from .environment import EnvironmentFailed, Target, child_environment, kill_tree, lines_of, spawn, target_name
from .environments import ISOLATED, no_desktop, unavailable
from .redaction import Redactor
from .scenarios import SCENARIOS, verdicts
from .storage import BLOCKED, CANCELLED, FAILED, PASSED, RUNNING

log = logging.getLogger("requirements_studio.functional_testing")

EVIDENCE_ROOT = STATE / "functional-tests"
EVIDENCE_TYPES = {
    ".png": "image/png", ".json": "application/json", ".log": "text/plain", ".txt": "text/plain",
    ".zip": "application/zip", ".webm": "video/webm",
}
RAW = "raw"  # traces as the browser wrote them: never listed or served, always removed
STOP_GRACE_SECONDS = 20
PREVIEW = "preview"  # the latest frame of a watched run: temporary, never evidence
EVENTS_KEPT = 2000
DIAGNOSTICS_KEPT = 1500
WATCHED_TIME_FACTOR = 2  # watching slows the browser down, not what it has to do


class TimedOut(Exception):
    """The run used up its time."""


class BrowserLost(Exception):
    """The browser closed or crashed: nothing is known about the application from then on."""


def evidence_manifest(folder):
    rows = []
    for path in sorted(folder.iterdir()):
        if path.is_file() and path.suffix in EVIDENCE_TYPES:
            data = path.read_bytes()
            rows.append({"name": path.name, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)})
    return rows


def salvage(run_id, keep=()):
    """What an interrupted run may keep. Its traces and logs were never cleaned of credentials, and
    the values needed to clean them are gone with the process, so they are removed. Screenshots,
    which only ever show the screen, stay as evidence. Returns the manifest of what is left."""
    folder = EVIDENCE_ROOT / run_id
    if not folder.is_dir():
        return []
    shutil.rmtree(folder / RAW, ignore_errors=True)
    shutil.rmtree(folder / PREVIEW, ignore_errors=True)
    for path in folder.iterdir():
        if path.is_file() and path.suffix != ".png" and path.name not in keep:
            path.unlink(missing_ok=True)
    return evidence_manifest(folder)


def purge_evidence(store, organization_id, days, keep, failed_days=None):
    """Delete the files of finished runs that are older than ``days`` or beyond the newest ``keep``.
    Failed runs are kept for ``failed_days`` instead and do not count towards ``keep``. Records,
    verdicts and reviews stay. Returns the runs whose files were removed."""
    removed, position = [], 0
    for row in store.with_evidence(organization_id):
        if failed_days and row["status"] == FAILED:
            if row["finished_at"] >= datetime.now(UTC) - timedelta(days=failed_days):
                continue
        else:
            position += 1
            if position <= keep and row["finished_at"] >= datetime.now(UTC) - timedelta(days=days):
                continue
        folder = EVIDENCE_ROOT / row["run_id"]
        try:
            if folder.is_dir():
                shutil.rmtree(folder)
        except OSError as exc:  # a file held open: tried again at the next purge
            log.warning("could not remove evidence of %s: %s", row["run_id"], type(exc).__name__)
            continue
        store.evidence_removed(row["run_id"])
        removed.append(row["run_id"])
    return removed


def keep_traces(folder, redactor):
    """Store each trace without credentials and remove the original. Returns those that were lost."""
    lost = []
    for source in sorted((folder / RAW).glob("trace-*.zip")):
        try:
            redactor.trace(source, folder / source.name)
        except Exception as exc:
            log.warning("could not make %s safe to keep: %s", source.name, type(exc).__name__)
            (folder / source.name).unlink(missing_ok=True)
            lost.append(source.name)
    shutil.rmtree(folder / RAW, ignore_errors=True)
    return lost


def ask_to_stop(process, output, take):
    """Give the browser script time to save its screenshots and traces before it is killed."""
    try:
        process.stdin.write("stop\n")
        process.stdin.flush()
    except OSError:
        return
    deadline = time.monotonic() + STOP_GRACE_SECONDS
    while time.monotonic() < deadline:
        try:
            line = output.get(timeout=0.2)
        except Empty:
            continue
        if line is None:
            return
        take(line)


def drive(scenario, url, folder, password, steps, record, watch, deadline, cancel, mode="headless", slow_mo=0):
    """Run the browser script and return its own result. Each step is added to ``steps`` as it is
    reported, so what happened is kept even when the run is stopped."""
    node = shutil.which("node")
    if not node:
        raise EnvironmentFailed("Node.js is required to drive the browser and was not found.")
    env = child_environment({
        "STUDIO_TEST_PASSWORD": password, "STUDIO_TEST_EVIDENCE": str(folder), "STUDIO_TEST_MODE": mode,
        "STUDIO_TEST_SLOW_MO": str(slow_mo),
    })
    result = None

    def take(line):
        nonlocal result
        if not line.startswith("{"):
            return
        event = json.loads(line)
        kind = event.pop("event", None)
        if kind == "step_started":  # progress only; never counted as a result
            record({**event, "status": RUNNING})
        elif kind == "step":
            steps.append(event)
            record(event)
        elif kind == "result":
            result = event
        elif kind in ("action", "frame", "browser", "diagnostic"):
            watch(kind, event)
        elif kind == "crashed":
            raise BrowserLost()

    with open(folder / "browser.log", "w", encoding="utf-8") as errors:
        process = spawn([node, str(ROOT / scenario.script), url], env, errors)
        try:
            output = lines_of(process.stdout)
            while True:
                stopped = InterruptedError() if cancel.is_set() else TimedOut() if time.monotonic() > deadline else None
                if stopped:
                    ask_to_stop(process, output, take)
                    raise stopped
                try:
                    line = output.get(timeout=0.5)
                except Empty:
                    continue
                if line is None:
                    return result
                take(line)
        finally:
            kill_tree(process)


def judge(scenario, steps, result, checks):
    """Passed only when every expected step passed, nothing else went wrong and the data agrees."""
    failed = [s for s in steps if s["status"] != "passed"]
    if failed:
        return FAILED, f"Step '{failed[0]['title']}' failed: {failed[0].get('error', '')}"
    missing = [s for s in scenario.step_ids if s not in {x["step_id"] for x in steps}]
    if result is None:
        return BLOCKED, "The browser script stopped without reporting a result."
    if missing:
        return BLOCKED, "The browser script did not run these steps: " + ", ".join(missing)
    if result.get("page_errors"):
        return FAILED, "The application raised an uncaught error in the browser: " + result["page_errors"][0]
    if result.get("server_errors"):
        return FAILED, "The application returned a server error: " + result["server_errors"][0]
    bad = [c for c in checks if not c["passed"]]
    if bad:
        return FAILED, "Database check failed: " + bad[0]["check"]
    if result.get("status") != "passed":
        return BLOCKED, "The browser script reported failure without a failed step."
    return PASSED, f"{len(steps)} steps and {len(checks)} database checks passed."


def watcher(store, run_id, redactor, scenario):
    """Record what the browser reports while it runs."""
    count = found = 0

    def watch(kind, event):
        nonlocal count, found
        event = redactor.data(event)
        if kind == "diagnostic":
            if found < DIAGNOSTICS_KEPT:
                found += 1
                event["class"], event["why"] = diagnostics.classify(event, scenario)
                event["slow"] = event.get("duration_ms", 0) >= diagnostics.SLOW_MS
                store.add_diagnostic(run_id, found, event)
        elif kind == "frame":
            store.set_live(run_id, **{key: event.get(key) for key in ("frame", "actor", "actors", "path", "viewport")})
        elif kind == "browser":
            store.describe_run(run_id, browser={"headless": bool(event.get("headless"))})
            if event.get("note"):
                store.describe_run(run_id, mode_note=event["note"])
        elif count < EVENTS_KEPT:
            count += 1
            event["at"] = datetime.now(UTC).isoformat()
            store.add_event(run_id, count, event)
            store.set_live(run_id, action=event)

    return watch


def execute(store, run_id, mongodb_uri, timeout_seconds, cancel=None, options=None, slow_mo_ms=0):
    """Execute a queued run. Returns its final record."""
    cancel = cancel or threading.Event()
    run = store.get(run_id)
    scenario = SCENARIOS.get(run["scenario"])
    database = target_name()
    if not store.start(run_id, database):
        return store.get(run_id)
    folder = EVIDENCE_ROOT / run_id
    (folder / PREVIEW).mkdir(parents=True, exist_ok=True)
    mode = run.get("mode", "headless")
    if mode == "visible" and (reason := no_desktop()):
        mode = "live"
        store.describe_run(run_id, mode=mode, mode_note=reason + " The live preview is used instead.")
    if scenario:
        store.describe_run(run_id, scenario_snapshot=scenario.snapshot())
    if mode != "headless":
        timeout_seconds *= WATCHED_TIME_FACTOR
    password = secrets.token_urlsafe(24)
    redactor = Redactor(password)
    status, summary, checks, steps = BLOCKED, "The run did not finish.", [], []
    started = time.monotonic()
    try:
        reason = unavailable(run.get("environment", ISOLATED), mongodb_uri)
        if reason:
            raise EnvironmentFailed(reason)
        if scenario is None:
            raise EnvironmentFailed("Unknown scenario.")
        with Target(
            mongodb_uri, database, password, folder / "application.log", scenario.scenario_id, options, cancel
        ) as target:
            result = drive(
                scenario, target.info["url"], folder, password, steps,
                lambda step: store.add_step(run_id, redactor.data(step)), watcher(store, run_id, redactor, scenario),
                started + timeout_seconds, cancel, mode, slow_mo_ms if mode != "headless" else 0,
            )
            final = target.stop()  # the application has stopped; its database is still readable
            if result is not None and all(s["status"] == "passed" for s in steps):
                checks = scenario.verify(target.client_database(), final)
        status, summary = judge(scenario, steps, result, checks)
    except InterruptedError:
        by = (store.get(run_id).get("stop_requested_by") or {}).get("name")
        status = CANCELLED if by else BLOCKED
        summary = f"Stopped by {by} before it finished." if by else "The application stopped before this run finished."
    except TimedOut:
        summary = "The run exceeded its time limit and was stopped."
    except BrowserLost:
        summary = "The browser closed or crashed before the run finished, so the rest was not tested."
    except EnvironmentFailed as exc:
        summary = str(exc)
    except Exception as exc:  # any other fault blocks the run, never a silent pass
        log.exception("functional test run failed")
        summary = f"The test harness failed: {type(exc).__name__}."
    # A step that failed is a result about the application, whatever ended the run afterwards.
    broken = next((s for s in steps if s["status"] == "failed"), None)
    if broken and status != FAILED:
        status, summary = FAILED, f"Step '{broken['title']}' failed: {broken.get('error', '')}"
    shutil.rmtree(folder / PREVIEW, ignore_errors=True)
    lost = keep_traces(folder, redactor)
    if lost:
        summary += f" {len(lost)} trace(s) could not be made safe to keep and were discarded."
    for name in ("application.log", "browser.log"):
        redactor.file(folder / name)
    summary, checks = redactor.text(summary), redactor.data(checks)
    criteria = redactor.data(verdicts(scenario, steps, checks)) if scenario else []
    (folder / "summary.json").write_text(
        json.dumps(
            redactor.data(
                {
                    "run_id": run_id, "scenario": run["scenario"], "environment": run.get("environment", ISOLATED),
                    "status": status, "summary": summary,
                    "duration_seconds": round(time.monotonic() - started, 1), "criteria": criteria,
                    "steps": steps, "checks": checks,
                }
            ),
            indent=2,
        ),
        encoding="utf-8",
    )
    store.finish(run_id, status, summary, evidence_manifest(folder), checks, criteria)
    reports.write_both(store, run_id)
    return store.get(run_id)
