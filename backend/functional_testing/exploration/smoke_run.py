"""Running an approved smoke suite on an authorized application.

A suite is a person's approved list of cases, each a few steps in a small fixed grammar (see ``smoke.py``). Here the same
browser the explorer uses carries them out, one step at a time, on the latest observation of the page: a control is found by
the label the sheet gives, never by a selector. When a label is not found, ``heal`` may accept one control that is plainly
the same (same words, the only candidate) for this run only; anything less certain is reported as unverified for a person
to decide, and a recorded step is never rewritten. Result and defects use the shape the reports already read.
"""

import asyncio
import time
from datetime import UTC, datetime

from ..environment import EnvironmentFailed
from ..heal import heal
from ..runner import BrowserLost, TimedOut
from . import graph as g

EDITABLE = ("textbox", "spinbutton", "searchbox")
SEVERITY = {"critical": "critical", "high": "high", "medium": "medium", "low": "low"}


def describe(step):
    kind = step["kind"]
    if kind == "open":
        return f"open {step['path']}"
    if kind == "click":
        return f'click "{step["label"]}"'
    if kind == "fill":
        return f'fill "{step["label"]}" with "{step["value"]}"'
    if kind == "select":
        return f'select "{step["label"]}" option "{step["value"]}"'
    if kind == "expect_text":
        return f'expect text "{step["text"]}"'
    return f"expect page {step['path']}"


class Stop(Exception):
    """A step that cannot continue the case: how it ended and why."""

    def __init__(self, status, why, code=""):
        super().__init__(why)
        self.status, self.why, self.code = status, why, code


class SmokeRunner:
    DONE = "Smoke suite finished."

    def __init__(self, browser, service, session, suite, usage):
        self.browser, self.service, self.session, self.suite, self.usage = browser, service, session, suite, usage
        self.cfg = service.cfg
        self.run_id = browser.run["run_id"]
        self.last = {"tests": [], "history": [], "defects": [], "inventory": {}}
        self.counter = 0
        self.healed = []
        self.focus = None  # the form whose field was filled last: the button a case means is the one in that form

    def command(self, command):
        self.browser.check()
        self.counter += 1
        observed, events = self.browser.exchange(command, f"A{self.counter}")
        return observed, events

    def carry_out(self, step, page):
        """One step on the latest page. Returns (page, events, note)."""
        kind, note = step["kind"], ""
        if kind == "open":
            self.focus = None
            if not self.browser.in_scope(step["path"]):
                raise Stop("blocked", f"{step['path']} is outside the part of the application that may be tested.", "scope")
            observed, events = self.command({"tool": "open", "path": step["path"]})
        elif kind in ("expect_text", "expect_page"):
            return page, [], ""
        else:
            roles = EDITABLE if kind == "fill" else ("combobox",) if kind == "select" else ()
            controls = [c for c in page["controls"] if not c["disabled"]
                        and (c["role"] in roles if roles else c["role"] not in (*EDITABLE, "combobox", "file"))]
            verdict, control, why = heal(step, controls)
            if verdict == "refused" and kind == "click" and self.focus is not None:
                narrowed = [c for c in controls if c["form"] == self.focus]
                if narrowed and len(narrowed) < len(controls):
                    verdict, control, why = heal(step, narrowed)
            if verdict == "refused":
                raise Stop("unverified", why, "not_found")
            if verdict == "healed":
                note = why
                self.healed.append({"step": describe(step), "used": control["name"]})
            if kind == "fill":
                self.focus = control["form"] if control["form"] >= 0 else None
                observed, events = self.command({"tool": "fill", "index": control["index"], "value": step["value"]})
            elif kind == "select":
                wanted = next((o for o in control.get("options") or [] if o["label"].strip().lower() == step["value"].lower()), None)
                if wanted is None:
                    raise Stop("unverified", f'"{control["name"]}" has no option "{step["value"]}".', "not_found")
                observed, events = self.command({"tool": "select", "index": control["index"], "option": wanted["i"]})
            else:
                tool = "submit" if control.get("type") == "submit" else "click"
                observed, events = self.command({"tool": tool, "index": control["index"]})
        if observed["error"]:
            raise Stop("blocked", observed["error"], "unavailable")
        return observed, events, note

    def check(self, step, page):
        """Whether an expectation holds on this page; the reason when it does not."""
        if step["kind"] == "expect_text":
            seen = " ".join([page.get("text", ""), *page.get("messages", [])]).lower()
            if step["text"].lower() not in seen:
                shown = "; ".join(page.get("messages") or []) or page.get("heading", "")
                return f'"{step["text"]}" was not shown on {page["path"]}. The page showed: {shown[:200]}'
        elif step["kind"] == "expect_page" and page["path"].rstrip("/") != step["path"].rstrip("/"):
            return f"The page is {page['path']}, not {step['path']}."
        return ""

    def case_sync(self, number, case, page):
        events_all, steps_done, notes, screenshots = [], [], [], []
        status, actual, code = "passed", "", ""
        for step in case["steps"]:
            text = describe(step)
            try:
                page_after, events, note = self.carry_out(step, page)
            except Stop as stop:
                status, actual, code = stop.status, f"At the step {text}: {stop.why}", stop.code
                break
            except (BrowserLost, EnvironmentFailed, InterruptedError, TimedOut, TimeoutError):
                raise  # a browser that is lost or a run that was stopped ends the run, not just the case
            except Exception:
                status, actual, code = "blocked", f"At the step {text}: the action could not be carried out.", "unavailable"
                break
            if page_after is not page:
                page = page_after
            events_all += events
            if page.get("screenshot"):
                screenshots.append(page["screenshot"])
            steps_done.append(text + (f" (healed: {note})" if note else ""))
            if note:
                notes.append(note)
            if problem := self.check(step, page):
                status, actual = "failed", f"At the step {text}: {problem}"
                break
        if status == "passed":
            actual = f"All {len(case['steps'])} steps passed." + (" " + " ".join(notes) if notes else "")
        return page, status, actual, code, steps_done, screenshots, events_all

    async def run(self):
        cases = self.suite["cases"]
        tests, defects, history = [], [], []
        page, _ = await asyncio.to_thread(self.browser.exchange, {"tool": "switch", "actor": "tester"}, "A0")
        for number, case in enumerate(cases, 1):
            self.browser.check()
            page, status, actual, code, steps, shots, events = await asyncio.to_thread(self.case_sync, number, case, page)
            test = {
                "id": f"T{number:03d}", "feature": case["title"], "page": g.identity(page), "role": "tester", "kind": "test",
                "objective": case["title"], "preconditions": f"Approved smoke suite {self.suite['suite_id']}, case {case['case_id']}",
                "action": " → ".join(steps) or "no step ran", "expected": case.get("expected") or "Every step and expectation of the case holds.",
                "source": "approved smoke case", "assertion": "smoke", "checked": "smoke", "authority": "requirement",
                "status": status, "actual": actual, "references": [], "invariants": [], "before": "", "screenshots": shots[-3:],
                "diagnostics": g.evidence(events), "reproductions": 0, "decision": "Run an approved case", "case": case["case_id"],
                "priority": case.get("priority", ""),
                **({"reason_code": code, "reason": actual} if status in ("unverified", "blocked") else {}),
            }
            tests.append(test)
            history.append({"step": f"C{number}", "test": test["id"], "tool": "smoke", "action": test["action"][:300],
                            "objective": case["title"], "role": "tester", "signature": ["smoke", case["case_id"]],
                            "reproduction": False, "stale": False, "result": {"status": status, "actual": actual}})
            if status == "failed":
                bug = g.finding(defects, test, "smoke", actual, expected=test["expected"], steps=steps)
                severity = SEVERITY.get((case.get("priority") or "").lower())
                if severity:
                    bug["severity"] = severity
                test["defect"] = bug["id"]
                bug["status"] = "suspected"
            self.last = {"tests": tests, "history": history, "defects": defects, "inventory": {}, "page": page}
            await self.persist(self.last)
        return self.DONE

    async def persist(self, s, reason=""):
        self.last = s
        tests = s.get("tests", [])
        page = s.get("page") or {}
        inventory = [{"page": t["page"], "role": "tester", "feature": t["feature"], "fields": [],
                      "status": "tested" if t["status"] in ("passed", "failed") else "partial",
                      "reason": t["id"] + " · " + t["status"], "expectations": []} for t in tests]
        data = {"tests": tests, "history": s.get("history", []), "defects": s.get("defects", []), "errors": [],
                "inventory": inventory, "version": self.browser.version, "pages": [],
                "page": g.identity(page) if page else "",
                "remaining": {"actions": 0, "requests": 0, "tokens": 0, "usd": 0, "seconds": max(0, round(self.browser.deadline - time.monotonic(), 1))},
                "counts": g.counts(tests), "reasons": {}, "coverage": {}, "healed": self.healed,
                "smoke": {"suite_id": self.suite["suite_id"], "name": self.suite["name"], "cases": len(self.suite["cases"])},
                "elapsed": round(self.cfg.functional_tests_timeout_seconds - max(0, self.browser.deadline - time.monotonic()), 1),
                "usage": self.usage.totals(), "cancelled": self.browser.cancel.is_set(), "reason": reason or s.get("reason", ""),
                "run_id": self.run_id, "local": False, "device": getattr(self.browser, "device", "desktop"),
                "updated_at": datetime.now(UTC).isoformat()}
        await asyncio.to_thread(self.service.runs.sessions.update_one,
                                {"session_id": self.session["session_id"], "active": True}, {"$set": {"exploration": data}})
        return data
