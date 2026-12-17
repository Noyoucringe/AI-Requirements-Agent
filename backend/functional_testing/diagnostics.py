"""What a run's diagnostics mean, decided by ordinary code.

Each event is ``ok``, ``expected`` (a refusal the scenario requires, or another harmless one),
``unexpected`` (a candidate defect) or a ``warning``. The classification never changes a run's
result: assertions and database checks alone decide that.
"""

import re

OK, EXPECTED, UNEXPECTED, WARNING = "ok", "expected", "unexpected", "warning"
SLOW_MS = 3000
FINDINGS_KEPT = 8


def _declared(event, scenario):
    """The scenario's expectation that this request is meant to be refused, whatever it answered."""
    for item in scenario.expected if scenario else ():
        if (item.step in ("*", event.get("step_id")) and item.method == event.get("method")
                and re.fullmatch(item.path, event.get("path", ""))):
            return item
    return None


def classify(event, scenario):
    """(class, why) for one diagnostic event."""
    kind = event["kind"]
    if kind == "dom":
        return OK, ""
    if kind == "exception":
        return UNEXPECTED, "An uncaught error in the page's script."
    if kind == "console":
        if event.get("level") == "warning":
            return WARNING, ""
        return UNEXPECTED, "The application logged an error."
    status, path = event.get("status", 0), event.get("path", "")
    if event.get("error"):
        if event["error"] == "cancelled" or "ERR_ABORTED" in event["error"]:
            return EXPECTED, "Cancelled when the page changed."
        return UNEXPECTED, "The request did not complete."
    if status < 400:
        return OK, ""
    declared = _declared(event, scenario)
    if declared and status in declared.statuses:
        return EXPECTED, declared.reason
    if status == 401 and path.startswith("/api/auth/"):
        return EXPECTED, "Nobody is signed in yet."
    if status == 404 and (path.startswith("/brand/") or path == "/favicon.ico"):
        return EXPECTED, "An optional picture that is not installed."
    if status >= 500:
        return UNEXPECTED, "The server failed."
    return UNEXPECTED, "The application refused or did not find something no step expects to be refused."


def what(event):
    """One line naming an event."""
    if event["kind"] == "network":
        if event.get("unanswered"):
            return f"{event.get('method')} {event.get('path')} had not finished when the step failed"
        answer = event.get("error") or str(event.get("status"))
        detail = f": {event['detail']}" if event.get("detail") else ""
        return f"{event.get('method')} {event.get('path')} answered {answer}{detail}"
    return event.get("message", "")


def evidence_id(event):
    return f"D{event['seq']}"


def findings(run, steps, events, scenario):
    """Suspected causes that follow from the recorded evidence by rule, strongest first. They are
    suspicions: the run observed these things, it did not prove that one caused the failure."""
    broken = {s["step_id"] for s in steps if s["status"] == "failed"}
    failed_checks = [c for c in run.get("checks") or [] if not c["passed"]]
    if run.get("status") != "failed" and not broken:
        return []
    found, seen = [], set()

    def add(kind, rank, cause, ids, step=None):
        key = (rank, cause)
        if key not in seen:
            seen.add(key)
            found.append({"rank": rank, "kind": kind, "cause": cause, "evidence": ids, "step_id": step,
                          "source": "rule"})

    for event in events:
        if event["kind"] == "dom":
            continue
        here = event.get("step_id") in broken
        declared = _declared(event, scenario) if event["kind"] == "network" else None
        if declared and declared.required and here and 0 < event.get("status", 0) < 300:
            add("allowed", 0, f"The application allowed {event['method']} {event['path']} (answered {event['status']}), "
                   f"which this test requires to be refused: {declared.reason}",
                [evidence_id(event)], event["step_id"])
        if event.get("class") != UNEXPECTED:
            continue
        rank = 1 if here else 4
        if event["kind"] == "exception":
            add("exception", rank, "A script error in the page: " + what(event).split("\n")[0], [evidence_id(event)],
                event.get("step_id"))
        elif event["kind"] == "network" and event.get("status", 0) >= 500:
            add("server_error", rank, "The server failed while handling a request: " + what(event), [evidence_id(event)],
                event.get("step_id"))
        elif event["kind"] == "network":
            kind = "unanswered" if event.get("unanswered") else "request"
            add(kind, rank + 1, "A request did not succeed: " + what(event), [evidence_id(event)], event.get("step_id"))
        else:
            add("console", rank + 2, "The application logged an error: " + what(event), [evidence_id(event)],
                event.get("step_id"))
    for check in failed_checks:
        add("data", 2, f"The stored data is not what was required: {check['check']} {check.get('detail', '')}".strip(), [])
    found.sort(key=lambda item: item["rank"])
    if not found and broken:
        add("unexplained", 9, "No request, script or console error explains it: the screen did not show what the "
                              "step expects.", [], next(iter(broken)))
    return [{k: v for k, v in item.items() if k != "rank"} for item in found[:FINDINGS_KEPT]]
