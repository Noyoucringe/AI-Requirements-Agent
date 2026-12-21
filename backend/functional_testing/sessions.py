"""One testing session seen as a whole: each scenario's progress and result, the bugs and the gaps."""

from . import bugs, coverage
from .scenarios import SCENARIOS
from .storage import FAILED, FINISHED, PASSED, RUNNING

OUTCOMES = ("passed", "failed", "blocked", "cancelled", "running", "pending", "not_run")


def gather(store, session, events_of=(FAILED,)):
    """One record per scenario, in the session's order: its entry, run, steps and, for the runs whose
    status is in ``events_of``, their diagnostic events (there can be many)."""
    runs = {run["scenario"]: run for run in store.session_runs(session["session_id"])}
    records = []
    for entry in session["scenarios"]:
        run = runs.get(entry["scenario_id"])
        records.append({
            "entry": entry,
            "run": run,
            "status": run["status"] if run else entry["status"],
            "steps": store.steps_of(run["run_id"]) if run else [],
            "events": store.diagnostics_of(run["run_id"]) if run and run["status"] in events_of else [],
            "scenario": SCENARIOS.get(entry["scenario_id"]),
        })
    return records


def bugs_of(records):
    found = []
    for order, record in enumerate(records):
        if record["run"]:
            found += bugs.of_run(record["run"], record["steps"], record["events"], record["scenario"], order)
    return bugs.numbered(found)


def coverage_of(records):
    """What was and was not exercised, from the acceptance criteria the runs judged."""
    return coverage.rows(
        {c["criterion_id"]: c["verdict"] for r in records for c in (r["run"] or {}).get("criteria") or []})


def totals(records):
    return {outcome: sum(1 for r in records if r["status"] == outcome) for outcome in OUTCOMES}


def brief(session):
    """A session in a list: its outcome, not its contents."""
    return {
        "session_id": session["session_id"], "status": session["status"], "summary": session["summary"],
        "strategy": session.get("strategy", "regression"), "device": session.get("device", "desktop"),
        "environment": session.get("environment"),
        "requested_by": session["requested_by"]["name"], "requested_at": session["requested_at"],
        "finished_at": session["finished_at"],
    }


def one_line(entry, run, steps):
    """A scenario's result in one line, for the list of features."""
    failed = next((s for s in steps if s["status"] == FAILED), None)
    if failed:
        return f"Failed at the step: {failed['title']}."
    return bugs.outcome((run or {}).get("summary") or entry["summary"]).split("\n")[0]


def view(store, session):
    """What the screen shows: progress while it runs, findings as soon as a scenario has failed."""
    if session.get("strategy", "regression") != "regression":
        data = session.get("exploration")
        return {
            **brief(session), "finished": session["status"] in FINISHED,
            "stop_requested_by": (session.get("stop_requested_by") or {}).get("name"),
            "exploration": data, "approvals": list(session.get("approvals", {})),
            "current_run_id": (data or {}).get("run_id"), "scenarios": [],
        }
    records = gather(store, session)
    scenarios, current_run = [], None
    for record in records:
        entry, run, steps = record["entry"], record["run"], record["steps"]
        current = next((s for s in reversed(steps) if s["status"] == RUNNING), None)
        if record["status"] == RUNNING and run:
            current_run = run["run_id"]
        criteria = (run or {}).get("criteria") or []
        scenarios.append({
            "scenario_id": entry["scenario_id"],
            "title": entry["title"],
            "status": record["status"],
            "run_id": run["run_id"] if run else None,
            "summary": one_line(entry, run, steps),
            "steps_total": len(record["scenario"].steps) if record["scenario"] else len(steps),
            "steps_passed": sum(1 for s in steps if s["status"] == PASSED),
            "steps_finished": sum(1 for s in steps if s["status"] != RUNNING),
            "current_step": current and {"title": current["title"], "actor": bugs.actor_name(current.get("actor"))},
            "criteria": {
                verdict: sum(1 for c in criteria if c.get("verdict") == verdict)
                for verdict in ("passed", "failed", "not_verified")
            },
        })
    return {
        **brief(session),
        "started_at": session["started_at"],
        "mode": session["mode"],
        "investigate": session["investigate"],
        "stop_requested_by": (session.get("stop_requested_by") or {}).get("name"),
        "scenarios": scenarios,
        "totals": totals(records),
        "current_run_id": current_run,
        "bugs": bugs_of(records),
        "coverage": coverage_of(records),
        "never_tested": list(coverage.NEVER_TESTED),
        "finished": session["status"] in FINISHED,
    }
