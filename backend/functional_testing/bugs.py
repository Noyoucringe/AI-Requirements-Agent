"""The bugs of failed runs, derived by rule from what those runs recorded.

One per failed step and per database check that did not hold; when neither explains a failed run, one
for the browser or server error that failed it. Severity follows the acceptance criteria that failed.
A suspected cause is stated only when recorded evidence points to one, and a model's opinion, where
one was asked for, is carried along and labelled as unverified.
"""

import re

from . import diagnostics
from .scenarios import CRITICAL, HIGH, MEDIUM, SEVERITIES
from .storage import FAILED

ANSI = re.compile(r"\x1b\[[0-9;]*[A-Za-z]")
ERRORS_KEPT = 4
NO_CAUSE = "Not established: no request, script or console error explains it."

RECOMMENDATIONS = {
    "allowed": "Refuse this request on the server (answer 403): check the route's permission guard and the "
               "role's permissions, then run the tests again.",
    "server_error": "Find the traceback for this request in the run's application.log, fix the failing handler and "
                    "add a test for this input.",
    "exception": "Fix the script error shown in the console evidence and add a component test for the screen that "
                 "raised it.",
    "request": "Check why the request was refused or not found: the route's permission and validation rules, and "
               "what the screen sends.",
    "unanswered": "The request had not answered when the step failed: look for a hang or a slow query in the route.",
    "console": "Trace the logged error to the component that raised it; the screen carried on but reported a fault.",
    "data": "The screen looked right but the stored records are not: check the code that writes them.",
    "unexplained": "Compare the failure screenshot with the expected behaviour: check what the screen renders and "
                   "whether the control or text the step looks for has changed.",
}


def outcome(error):
    """The part of a browser error that says what happened, without the call log or colour codes."""
    text = ANSI.sub("", str(error or "")).split("Call log:")[0]
    lines = [line.rstrip() for line in text.split("\n") if line.strip()]
    return "\n".join(lines[:8])[:700]


def worst(*severities):
    found = [s for s in severities if s in SEVERITIES]
    return min(found, key=SEVERITIES.index) if found else HIGH


def actor_name(actor):
    return str(actor or "").replace("_", " ").title()


def _severity(kind, criteria):
    severity = worst(*(c.get("severity", HIGH) for c in criteria))
    if kind == "allowed":
        return CRITICAL
    if kind == "server_error":
        return worst(severity, HIGH)
    if kind == "exception":
        return worst(severity, MEDIUM)
    return severity


def _line(event):
    return f"{diagnostics.evidence_id(event)}: {diagnostics.what(event)}".split("\n")[0][:400]


def _happened(kind, event):
    """What the cited request did, in words, ahead of the assertion's own message."""
    if event is None or event.get("kind") != "network":
        return ""
    where = f"{event.get('method')} {event.get('path')}"
    if kind == "allowed":
        return f"The application accepted {where} (answered {event.get('status')}) instead of refusing it.\n"
    if kind == "server_error":
        return f"The server answered {event.get('status')} to {where}.\n"
    return ""


def _title(kind, event, fallback):
    if event is None:
        return fallback
    where = f"{event.get('method')} {event.get('path')}"
    if kind == "allowed":
        return f"A request that must be refused was allowed: {where}"
    if kind == "server_error":
        return f"Server error {event.get('status')} on {where}"
    if kind == "exception":
        return "Script error in the page: " + str(event.get("message", "")).split("\n")[0][:160]
    if kind == "request":
        return f"Request failed: {where} ({event.get('error') or event.get('status')})"
    return fallback


def of_run(run, steps, events, scenario, order=0):
    """The bugs of one run, without numbers. ``order`` is the scenario's place in its session."""
    if run.get("status") != FAILED:
        return []
    definition = run.get("scenario_snapshot") or (scenario.snapshot() if scenario else {})
    planned = definition.get("steps", [])
    feature = definition.get("title") or run["scenario"]
    criteria = run.get("criteria") or []
    failed_criteria = [c for c in criteria if c.get("verdict") == "failed"]
    found = diagnostics.findings(run, steps, events, scenario)
    by_id = {diagnostics.evidence_id(e): e for e in events}
    bugs = []

    def reproduce(upto, step_id=None):
        """The steps up to the failure, what the failing one sent, and the script that replays them."""
        lines = [f"{number}. {step['title']} (as {actor_name(step.get('actor'))})"
                 for number, step in enumerate(planned[:upto], 1)]
        sent = dict.fromkeys(
            diagnostics.what(e) for e in events
            if step_id and e.get("step_id") == step_id and e.get("kind") == "network"
            and e.get("method") not in ("GET", "HEAD", "OPTIONS") and not str(e.get("path")).startswith("/api/auth/"))
        if sent:
            lines.append(f"Requests sent in step {upto}: " + "; ".join(list(sent)[:ERRORS_KEPT]).rstrip(".") + ".")
        if step_id and scenario:
            lines.append(f"To replay: {scenario.script}, step {step_id}.")
        return lines

    def bug(position, step_title, kind, finding, criteria_hit, expected, actual, errors, screenshots, fallback,
            upto, step_id=None):
        cited = [by_id[i] for i in (finding or {}).get("evidence", []) if i in by_id]
        lines = list(dict.fromkeys([_line(e) for e in cited] + errors))[:ERRORS_KEPT]
        cause = finding["cause"] if finding and finding["kind"] not in ("unexplained", "data") else ""
        return {
            "severity": _severity(kind, criteria_hit),
            "scenario_id": run["scenario"], "feature": feature, "run_id": run["run_id"],
            "step": step_title, "kind": kind,
            "title": _title(kind, cited[0] if cited else None, fallback),
            "expected": expected,
            "actual": _happened(kind, cited[0] if cited else None) + actual,
            "errors": lines,
            "cause": cause.split("\n")[0][:600],
            "cause_evidence": finding["evidence"] if cause else [],
            "model_causes": [],
            "recommendation": RECOMMENDATIONS[kind],
            "reproduce": reproduce(upto, step_id),
            "screenshots": screenshots,
            "criteria": [c["criterion_id"] for c in criteria_hit],
            "order": (order, position),
        }

    for step in (s for s in steps if s["status"] == "failed"):
        position = next((i for i, s in enumerate(planned, 1) if s["step_id"] == step["step_id"]), len(planned))
        here = [f for f in found if f["step_id"] == step["step_id"]]
        finding = here[0] if here else None
        hit = [c for c in failed_criteria if step["step_id"] in c.get("steps", [])]
        expected = " ".join(c["text"] for c in hit) or definition.get("expected_behaviour", "")
        errors = [_line(e) for e in events
                  if e.get("step_id") == step["step_id"] and e.get("class") == diagnostics.UNEXPECTED]
        kind = finding["kind"] if finding and finding["kind"] != "data" else "unexplained"
        message = outcome(step.get("error"))
        bugs.append(bug(
            position, step["title"], kind, finding, hit, expected,
            message or "The step did not succeed and no message was recorded.", errors,
            step.get("screenshots") or [], f"Step failed: {step['title']}", position, step["step_id"],
        ))

    for check in (c for c in run.get("checks") or [] if not c["passed"]):
        hit = [c for c in failed_criteria if check["check"] in c.get("checks", [])]
        errors = [_line(e) for e in events if e.get("class") == diagnostics.UNEXPECTED]
        detail = check.get("detail") or "nothing"
        bugs.append(bug(
            len(planned) + 1, "Stored data, checked after the last step", "data", None, hit,
            f"In the database, {check['check']}.", f"It did not hold. The database holds: {detail}", errors,
            [], f"Stored data is wrong: {check['check']}", len(planned),
        ))

    if not bugs:  # failed for an error the browser or server raised although every step and check held
        finding = next((f for f in found if f["kind"] in ("exception", "server_error")), found[0] if found else None)
        kind = finding["kind"] if finding and finding["kind"] != "data" else "unexplained"
        errors = [_line(e) for e in events if e.get("class") == diagnostics.UNEXPECTED]
        bugs.append(bug(
            len(planned) + 1, "Any step", kind, finding, failed_criteria,
            definition.get("expected_behaviour", "No error in the browser or from the server."),
            run.get("summary") or "The run failed.", errors, [], run.get("summary", "The run failed.")[:160],
            len(planned),
        ))

    analysis = run.get("analysis") or {}
    if analysis.get("hypotheses"):
        first = bugs[0]
        first["model_causes"] = [
            f"{item['cause']} ({item['confidence']} confidence, unverified, {analysis.get('model') or 'model'})"
            + (f" To confirm: {item['next_check']}" if item.get("next_check") else "")
            for item in analysis["hypotheses"]
        ]
    return bugs


def numbered(bugs):
    """Worst first, then in the order the scenarios ran; numbered BUG-1 onwards."""
    ordered = sorted(bugs, key=lambda bug: (SEVERITIES.index(bug["severity"]), bug["order"]))
    return [
        {"bug_id": f"BUG-{number}", **{k: v for k, v in bug.items() if k != "order"}}
        for number, bug in enumerate(ordered, 1)
    ]
