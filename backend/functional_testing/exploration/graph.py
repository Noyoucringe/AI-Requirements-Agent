"""Adaptive exploration. Only the graph owns the execution order and the verdicts."""

import asyncio
import re
import time
from datetime import UTC, datetime
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from ...app.models import Problem
from ..diagnostics import EXPECTED, OK, classify, what
from .rules import (
    CRITICAL,
    DESTRUCTIVE,
    FAILURE,
    FIXES,
    MINOR,
    REPRODUCIBLE,
    RULES,
    TRAVEL,
    Choice,
    Diagnosis,
    check_expectation,
    describe,
    evaluate,
    identity,
    may_claim,
    options,
    place,
    shared,
    signature,
)

# The only ways a run that was not stopped ends without something left unsaid.
EXPLORED = "No untried safe actions remain on any page reached."
REPLAYED = "Reviewed test replay finished."
PAGES_KEPT = 100
RELOAD = {"feature": "Reload the page", "tool": "refresh", "rule": "unknown", "source": RULES["unknown"][0],
          "expected": "The page reloads.", "variant": "", "priority": 0, "args": {}}
ARRIVALS = ("navigate", "switch", "return", "back", "refresh")


class State(TypedDict, total=False):
    page: dict
    inventory: dict
    frontier: dict
    choices: list
    references: list
    proposal: dict
    option: dict
    attempts: int
    tests: list
    history: list
    events: list
    before: tuple
    observed: dict
    facts: dict
    result: dict
    defects: list
    errors: list
    depth: int
    queue: list
    repeating: bool
    remaining: dict
    cancelled: bool
    reason: str


def counts(tests):
    """Tests that checked behaviour. Moving around and typing count only when they exposed a failure."""
    real = [t for t in tests if t.get("kind", "test") == "test" or t["status"] == "failed"]
    return {key: sum(t["status"] == key for t in real)
            for key in ("passed", "failed", "blocked", "unverified", "running")}


def public_choice(option):
    return {k: option[k] for k in ("tool", "feature", "variant", "expected", "rule")}


def evidence(events):
    return {f"D{e['seq']}": what(e)[:320] for e in events if e["kind"] != "dom"
            and (e["kind"] != "network" or e["path"].startswith("/api/") or e.get("status", 0) >= 400)}


def label(option):
    return " ".join(filter(None, [option["tool"], option["feature"], option["variant"]]))


def fingerprint(rule, actual):
    """Confirmation requires the same symptom. Typed values and record identifiers differ each time."""
    text = re.sub(r"qa-[a-z0-9]+-\d+", "<value>", actual.splitlines()[0] if actual else "")
    text = re.sub(r"\b[A-Z]{2,}-[A-Za-z0-9-]+", "<id>", text)
    route = re.search(r"\b(?:GET|POST|PUT|PATCH|DELETE) /\S+", text)
    if route and rule in ("permission", "deny"):  # one endpoint answering without authorization, however found
        return "access", route[0]
    if route and rule == "rejected":  # one refusal the page ignores, whatever message it shows with it
        return rule, route[0]
    return rule, re.sub(r"\s+", " ", text)[:220]


def unreported(defects, events, facts):
    """The action's events and violations without those that already are findings."""
    known = {fingerprint(d["rule"], d["actual"]) for d in defects}

    def seen(event):
        if event["kind"] == "exception":
            return fingerprint("runtime", event["message"][:350]) in known
        if event["kind"] == "network" and event.get("status", 0) >= 500:
            text = f"{event['method']} {event['path']} returned HTTP {event['status']}."
            return fingerprint("server", text) in known
        return False

    facts = dict(facts, **{rule: [text for text in facts.get(rule, []) if fingerprint(rule, text) not in known]
                           for rule in ("permission", "scope", "consistency")})
    return [event for event in events if not seen(event)], facts


def noted(errors, events, result, test, policy):
    """The errors this step showed, split into expected ones (refusals, cancelled loads) and the rest."""
    errors = list(errors)
    refused = result["status"] == "passed" and result["rule"] in ("deny", "invalid", "requirement")
    for event in events:
        kind, _ = classify(event, policy)
        if kind == OK or len(errors) >= 150:
            continue
        line = what(event)[:300]
        expected = kind == EXPECTED or (refused and event.get("status", 0) in range(400, 500))
        if line and not any(row["text"] == line for row in errors):
            errors.append({"text": line, "test": test, "expected": expected})
    return errors


def area(page, tool, chrome=False):
    """Where a feature is listed. A permission probe belongs to the API, not to each page that offered it."""
    return f"{page['actor']} · API permission checks" if tool == "read" else place(page, chrome)


def explains_absence(events, after):
    """A crash, a server error or a request the test copy refused is why an outcome is missing."""
    return bool(after.get("blocked")) or any(
        e["kind"] == "exception" or (e["kind"] == "network" and e.get("status", 0) >= 500) for e in events)


def criterion_applies(option, detail):
    """A missing outcome counts only after an action that could have produced it."""
    if option["rule"] == "invalid":  # input meant to be refused is not expected to report success
        return bool(FAILURE.search(detail["quote"]))
    return option["tool"] in ("click", "submit", "toggle", "select", "navigate")


def only_navigated(option, before, after, status, facts):
    """A button that just opened another page declares nothing to compare with: navigation, not a check."""
    return (status == "unverified" and option["tool"] == "click" and not may_claim(option)
            and not facts.get("writes") and after["path"] != before["path"])


def reproduction_steps(history, start):
    """What a person does to see it again. A direct read needs nothing before it."""
    trail = history[-1:] if history[-1]["tool"] in ("read", "inspect") else history[start + 1:]
    return [h["action"] for h in trail]


def arrival(history):
    """Where the trail that led to the last action starts: the latest move to a page."""
    return max((i for i, h in enumerate(history[:-1]) if h["tool"] in ARRIVALS), default=-1)


def finding(defects, test, rule, actual, *, expected=None, steps=()):
    defects.append({
        "id": f"BUG-{len(defects) + 1}", "rule": rule, "feature": test["feature"], "role": test["role"],
        "severity": "critical" if rule in CRITICAL else "medium" if rule in MINOR else "high",
        "status": "suspected", "description": RULES[rule][0], "expected": expected or RULES[rule][1],
        "actual": actual, "test": test["id"], "cause": "Unknown",
        "recommendation": FIXES.get(rule, "Review the observed behavior against the contract."),
        "preconditions": test["preconditions"], "steps": list(steps),
        "diagnostics": test["diagnostics"], "screenshots": test["screenshots"],
    })
    return defects[-1]


class Explorer:
    def __init__(self, browser, service, session, target, usage):
        self.browser, self.service, self.cfg = browser, service, service.cfg
        self.session, self.target, self.usage = session, target, usage
        self.replay = session.get("replay")
        self.run_id = browser.run["run_id"]
        self.last = State()
        graph = StateGraph(State)
        for node in (self.initialize, self.discover, self.observe, self.understand, self.ground, self.select,
                     self.generate, self.plan, self.validate, self.execute, self.observe_result, self.verify,
                     self.investigate, self.reproduce, self.coverage, self.report):
            graph.add_node(node.__name__, node)
        for source, dest in ((START, "initialize"), ("initialize", "observe"), ("observe", "discover"),
                             ("discover", "understand"), ("understand", "ground"), ("ground", "select"),
                             ("generate", "plan"), ("plan", "validate"), ("execute", "observe_result"),
                             ("observe_result", "verify"), ("coverage", "discover"), ("report", END)):
            graph.add_edge(source, dest)
        graph.add_conditional_edges("select", lambda s: "report" if s["reason"] else "generate")
        graph.add_conditional_edges("validate", lambda s: "report" if s["reason"] else
                                    "generate" if not s["option"] else "execute")
        graph.add_conditional_edges("verify", lambda s: "reproduce" if s["repeating"] and s["queue"] else
                                    "investigate" if s["result"]["status"] == "failed" and not s["repeating"]
                                    else "coverage")
        graph.add_conditional_edges("investigate", lambda s: "reproduce" if s["repeating"] else "coverage")
        graph.add_conditional_edges("reproduce", lambda s: "execute" if s["option"] else "coverage")
        self.graph = graph.compile()

    def budget(self, s):
        b = self.usage.budget
        return {"actions": self.cfg.functional_tests_max_actions - len(s.get("history", [])),
                "requests": max(0, b.max_requests - b.requests), "tokens": max(0, b.max_tokens - b.tokens),
                "usd": round(max(0, b.max_cost - b.cost), 6),
                "seconds": max(0, round(self.browser.deadline - time.monotonic(), 1))}

    def candidates(self, s, page, frontier):
        def offered(others):
            return options(page, self.browser.restricted, self.browser.marker, s["depth"],
                           self.cfg.functional_tests_max_depth, step=len(s["history"]) + 1,
                           frontier=others, entry=self.browser.entry)

        # Not every page carries the same navigation: what this one does not offer needs a return trip.
        handled = {tuple(row["signature"]) for row in s["history"]} | {signature(page, o) for o in offered(())}
        others = []
        for key, value in frontier.items():
            elsewhere = sum(tuple(row) not in handled for row in value.get("shared", []))
            if key != identity(page) and value["open"] + elsewhere > 0:
                others.append({"page": key, **value, "open": value["open"] + elsewhere})
        found = offered(sorted(others, key=lambda row: -row["open"])[:4])
        return [*found, dict(RELOAD)] if self.replay else found

    async def initialize(self, s):
        return State(inventory={}, frontier={}, tests=[], history=[], attempts=0, defects=[], errors=[], depth=0, queue=[],
                     repeating=False, remaining=self.budget(s), reason="", cancelled=False)

    async def observe(self, s):
        before = await asyncio.to_thread(self.browser.stored)
        page, events = await asyncio.to_thread(
            self.browser.exchange, {"tool": "switch", "actor": "analyst"}, "A0")
        tests, defects = await self.opening(page, events, before)
        return {"page": page, "tests": tests, "defects": defects}

    async def opening(self, page, events, before):
        """What fails while the first page loads is reported, and checked once more by reloading."""
        facts = await asyncio.to_thread(self.browser.facts, page, events, before)
        status, rule, actual = evaluate(RELOAD, page, page, events, facts)
        if status != "failed":
            return [], []
        test = {
            "id": "T001", "feature": "Open the application", "page": identity(page), "role": page["actor"],
            "objective": "Load the first page", "expected": RULES[rule][1], "source": RULES[rule][0],
            "assertion": rule, "action": "open the application", "status": "failed", "actual": actual,
            "kind": "test", "checked": rule, "references": [], "preconditions": f"Synthetic {page['actor']}",
            "invariants": [], "before": page["screenshot"], "diagnostics": evidence(events),
            "screenshots": [page["screenshot"]], "reproductions": 1, "decision": "Observe the first load",
        }
        defects = []
        defect = finding(defects, test, rule, actual, steps=["open the application"])
        test["defect"] = defect["id"]
        before = await asyncio.to_thread(self.browser.stored)
        again, events = await asyncio.to_thread(self.browser.exchange, {"tool": "refresh"}, "A999")
        facts = await asyncio.to_thread(self.browser.facts, again, events, before)
        status, rule, actual = evaluate(RELOAD, page, again, events, facts)
        test["reproduction"] = defect["reproduction"] = {"status": status, "rule": rule, "actual": actual}
        if status == "failed" and fingerprint(rule, actual) == fingerprint(test["checked"], test["actual"]):
            defect["status"] = "confirmed"
        return [test], defects

    async def discover(self, s):
        page = s["page"]
        inventory = dict(s["inventory"])
        # Depth is the shortest way found to a page, so going home and back does not use it up.
        depth = min(s["depth"], s["frontier"].get(identity(page), {}).get("depth", s["depth"]))
        candidates = self.candidates({**s, "depth": depth}, page, s["frontier"])
        fields = [i["name"] for i in page["controls"] if "filled" in i][:20]
        features = {o["feature"]: o["tool"] for o in candidates if o["tool"] not in TRAVEL}
        for name, item in {**dict.fromkeys(features, {}), **describe(page)}.items():
            chrome = bool(item.get("chrome"))
            where = area(page, features.get(name), chrome)
            key = where + " · " + name
            if key not in inventory and len(inventory) < 500:
                inventory[key] = {
                    "page": where, "role": page["actor"], "feature": name,
                    "fields": [] if chrome or features.get(name) == "read" else fields,
                    "prerequisites": "Open dialog" if page["modal"] else "Authenticated synthetic account",
                    "status": "untested", "reason": "Disabled" if item.get("disabled") else "Not selected",
                    "expectations": [],
                }
        return {"inventory": inventory, "choices": candidates, "depth": depth, "remaining": self.budget(s)}

    async def understand(self, s):
        """Deduplicate by role, page, semantic control and strategy, and note what this page still offers."""
        page, choices = s["page"], []
        for option in s["choices"]:
            key = area(page, option["tool"], option.get("chrome")) + " · " + option["feature"]
            feature = s["inventory"].get(key)
            if not feature and option["tool"] not in TRAVEL:
                continue
            if feature and option["expected"] not in feature["expectations"]:
                feature["expectations"].append(option["expected"])
            key = list(signature(page, option))
            # A scope check or a change of account does not become a new test on every page.
            if option["tool"] in ("inspect", "switch"):
                previous = [h for h in s["history"] if h["signature"][1:] == key[1:]]
            else:
                previous = [h for h in s["history"] if h["signature"] == key]
            # A reviewed replay follows its recorded trail; exploration does not repeat itself.
            if not self.replay and previous and (
                    len(previous) >= self.cfg.functional_tests_max_repeats or not previous[-1].get("stale")):
                continue
            choices.append(option)
        frontier = dict(s["frontier"])
        if not page["modal"] and (identity(page) in frontier or len(frontier) < PAGES_KEPT):
            untried = [o for o in choices if o["tool"] not in TRAVEL]
            frontier[identity(page)] = {
                "actor": page["actor"], "path": page["path"], "depth": s["depth"],
                "open": sum(not shared(o) for o in untried),
                "shared": [list(signature(page, o)) for o in untried if shared(o)],
            }
        return {"choices": choices, "frontier": frontier}

    async def ground(self, s):
        names = " ".join(o["feature"] for o in s["choices"][:8])
        refs = await asyncio.to_thread(self.browser.references, s["page"], names)
        return {"references": refs}

    def worthwhile(self, s):
        """Something left to test here, another page with untried actions, or a role not yet seen.
        Refreshing and going back alone do not keep a run going."""
        seen = {row["actor"] for row in s["frontier"].values()}
        return any(o["tool"] not in TRAVEL or o["tool"] in ("return", "dismiss")
                   or (o["tool"] == "switch" and o["args"]["actor"] not in seen) for o in s["choices"])

    async def select(self, s):
        reason = ""
        if self.replay and self.replay["version"] != self.browser.version:
            reason = "Application build changed. Review the test again before replay."
        elif self.replay and len(s["history"]) >= len(self.replay["actions"]):
            reason = REPLAYED
        elif self.replay and not s["choices"]:
            reason = "Reviewed control no longer available. Replay blocked."
        elif not s["choices"] or (not self.replay and not self.worthwhile(s)):
            reason = EXPLORED
        elif s["remaining"]["actions"] <= 0:
            reason = "Browser action limit reached."
        elif not self.replay and (self.usage.budget.exhausted or not all(
                s["remaining"][key] for key in ("requests", "tokens", "usd"))):
            reason = "Model budget reached."
        elif len(s["inventory"]) >= 500:
            reason = "Inventory limit reached."
        elif len(s["history"]) >= 3 and all(h["stale"] for h in s["history"][-3:]):
            reason = "Repeated unavailable actions."
        await self.persist(s, reason)
        return {"reason": reason, "attempts": 0, "repeating": False, "queue": [], "option": {}}

    async def ask(self, payload, schema):
        self.browser.check()
        if not await self.service.authorized(self.session, "functional_tests.run_all"):
            raise PermissionError
        task = asyncio.create_task(self.service.provider.template(
            self.target, "explore", self.browser.clean.data(payload), schema, self.usage, "functional_exploration"))
        try:
            while not task.done():
                await asyncio.wait({task}, timeout=0.2)
                self.browser.check()
            return task.result()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)

    async def generate(self, s):
        """Generate an objective before dispatch. Never accept free-form commands or verdicts."""
        if self.replay:
            saved = self.replay["actions"][len(s["history"])]
            for i, choice in enumerate(s["choices"], 1):
                if list(signature(s["page"], choice)) == saved["signature"] and choice["expected"] == saved["expected"]:
                    return {"proposal": {"id": i, "tool": choice["tool"], "objective": saved["objective"],
                                         "expect": saved.get("expect")}}
            return {"proposal": {}, "reason": "Reviewed preconditions, control or assertion changed. Replay blocked."}
        page = s["page"]
        payload = {
            "task": "choose", "page": identity(page), "dialog": page["modal"], "text": page["text"][:450],
            "messages": page["messages"], "fields": [
                {k: c[k] for k in ("name", "type", "required", "invalid", "filled", "disabled")}
                for c in page["controls"] if "filled" in c][:10],
            "choices": [dict(public_choice(o), id=i) for i, o in enumerate(s["choices"][:40], 1)],
            "recent": [{k: t[k] for k in ("action", "actual", "status")} for t in s["tests"][-3:]],
            "pages_with_untried_actions": sum(row["open"] > 0 for row in s["frontier"].values()),
            "references": [{"ref": i, "requirement": r["requirement_id"], "criterion": r["ref"], "text": r["text"]}
                           for i, r in enumerate(s["references"], 1)],
            "remaining": s["remaining"],
            "correction": "Choose an offered id and its exact tool." if s["attempts"] else "",
        }
        try:
            answer = await self.ask(payload, Choice)
            return {"proposal": self.browser.clean.data(answer.model_dump())}
        except Problem as exc:
            if exc.category == "invalid_structured_output":
                return {"proposal": {}}
            raise

    async def plan(self, s):
        proposal = s["proposal"]
        i = proposal.get("id", 0)
        option = s["choices"][i - 1] if 0 < i <= len(s["choices"]) else {}
        return {"option": option, "attempts": s["attempts"] + 1}

    async def validate(self, s):
        self.browser.check()
        option, page = s["option"], s["page"]
        if not option or s["proposal"]["tool"] != option["tool"] or not s["proposal"]["objective"].strip():
            reason = s["reason"] or ("Invalid planning responses." if s["attempts"] >= 2 else "")
            return {"option": {}, "reason": reason}
        tid = f"T{len(s['tests']) + 1:03d}"
        test = {
            "id": tid, "feature": option["feature"], "page": identity(page), "role": page["actor"],
            "area": area(page, option["tool"], option.get("chrome")),
            "objective": s["proposal"]["objective"], "expected": option["expected"], "source": option["source"],
            "assertion": option["rule"], "action": label(option), "status": "running", "actual": "",
            "kind": "navigation" if option["tool"] in TRAVEL else
                    "input" if option["tool"] in ("fill", "select") else "test",
            "references": await asyncio.to_thread(self.browser.references, page, option["feature"]),
            "preconditions": f"Synthetic {page['actor']} at {page['path']} · {page['heading']}",
            "invariants": [RULES["runtime"][1], RULES["server"][1]],
            "before": page["screenshot"], "diagnostics": {}, "screenshots": [], "reproductions": 0,
            "decision": "Check " + option["source"] if option["rule"] != "unknown" else "Explore an unverified control",
        }
        return {"tests": [*s["tests"], test]}

    async def step(self, history, status, actor):
        """The same action as a run step, so the live view and the diagnostics can name it."""
        entry = history[-1]
        await asyncio.to_thread(self.service.runs.add_step, self.run_id, {
            "seq": len(history), "step_id": entry["step"], "title": f"{entry['action']} · {entry['objective']}"[:200],
            "actor": actor, "status": status, "at": datetime.now(UTC),
        })

    async def execute(self, s):
        self.browser.check()
        if not await self.service.authorized(self.session, "functional_tests.run_all"):
            raise PermissionError
        option, test = s["option"], s["tests"][-1]
        step = f"A{len(s['history']) + 1}"
        entry = {"step": step, "test": test["id"], "signature": list(signature(s["page"], option)),
                 "tool": option["tool"], "action": label(option), "objective": test["objective"],
                 "expected": option["expected"], "expect": s["proposal"].get("expect"),
                 "reproduction": s["repeating"], "stale": False}
        history = [*s["history"], entry]
        await self.persist({**s, "history": history})
        await self.step(history, "running", option["args"].get("actor", s["page"]["actor"]))
        before = await asyncio.to_thread(self.browser.stored)
        observed, events = await asyncio.to_thread(self.browser.exchange, {"tool": option["tool"], **option["args"]}, step)
        entry["stale"] = bool(observed["error"])
        return {"history": history, "observed": observed, "events": events, "before": before}

    async def observe_result(self, s):
        test, observed = s["tests"][-1], s["observed"]
        test["screenshots"].append(observed["screenshot"])
        test["diagnostics"].update(evidence(s["events"]))
        s["history"][-1].update(after=identity(observed), screenshot=observed["screenshot"],
                                messages=observed["messages"], dialog=observed["dialog"])
        facts = await asyncio.to_thread(self.browser.facts, observed, s["events"], s["before"])
        return {"tests": s["tests"], "history": s["history"], "remaining": self.budget(s), "facts": facts}

    async def verify(self, s):
        observed, test, history = s["observed"], s["tests"][-1], s["history"]
        actor = observed["actor"]
        if s["repeating"] and s["queue"]:  # setting the scene again, not a verdict
            history[-1]["result"] = {"status": "preparation", "rule": "", "actual": observed["error"]}
            await self.step(history, "blocked" if observed["error"] else "passed", actor)
            if observed["error"]:
                return {"history": history, "queue": [], "repeating": False, "result": history[-1]["result"]}
            return {"history": history, "result": history[-1]["result"]}
        events, facts = s["events"], s["facts"]
        if not s["repeating"]:  # a fault already reported must not hide what this action itself does
            events, facts = unreported(s["defects"], events, facts)
        status, rule, actual = evaluate(s["option"], s["page"], observed, events, facts)
        result = {"status": status, "rule": rule, "actual": actual}
        defects = s["defects"]
        errors = noted(s["errors"], s["events"], result, test["id"], self.browser.policy)
        if not s["repeating"]:
            test.update(status=status, actual=actual, checked=rule)
            if only_navigated(s["option"], s["page"], observed, status, facts):
                test.update(kind="navigation", actual=f"Opened {observed['path']}. No destination is declared to compare with.")
            checked = check_expectation(history[-1]["expect"], s["references"], s["page"], observed)
            if checked:
                outcome, detail = checked
                test["expectation"] = {**detail, "result": outcome}
                if outcome == "met" and status == "unverified":
                    test.update(status="passed", checked="requirement",
                                actual=f"\"{detail['text']}\" appeared, as {detail['requirement_id']} states.")
                    result = {"status": "passed", "rule": "requirement", "actual": test["actual"]}
                elif (outcome == "unmet" and status != "failed" and criterion_applies(s["option"], detail)
                      and not explains_absence(s["events"], observed)):
                    defects = self.requirement_finding(s, test, detail)
        else:
            test.update(reproductions=1, reproduction=result)
        history[-1]["result"] = result
        await self.step(history, result["status"], actor)
        return {"result": result, "tests": s["tests"], "history": history, "defects": defects, "errors": errors}

    def requirement_finding(self, s, test, detail):
        """A quoted outcome that is not on screen. The model chose the quote and the moment, so this
        stays a suspicion for a person to judge and is never confirmed automatically."""
        defects = list(s["defects"])
        actual = (f"\"{detail['text']}\" was not visible after the action "
                  f"({detail['requirement_id']} {detail['ref']} v{detail['version']}).")
        if not any(d["rule"] == "requirement" and d["actual"] == actual for d in defects):
            found = finding(defects, test, "requirement", actual,
                            expected=f"{detail['requirement_id']} {detail['ref']}: \"{detail['quote']}\"",
                            steps=[h["action"] for h in s["history"][arrival(s["history"]) + 1:]])
            test["defect"] = found["id"]
        return defects

    async def investigate(self, s):
        test, history = s["tests"][-1], s["history"]
        rule = test["checked"]
        defects = list(s["defects"])
        key = fingerprint(rule, test["actual"])
        start = arrival(history)
        # The same symptom through another control or role is the same defect.
        prior = next((d for d in defects if fingerprint(d["rule"], d["actual"]) == key), None)
        test["trail"] = reproduction_steps(history, start)  # kept from the first attempt, before any repeat
        if not prior:
            prior = finding(defects, test, rule, test["actual"], steps=test["trail"])
        test["defect"] = prior["id"]
        await self.persist({**s, "defects": defects})
        if not self.replay and test["diagnostics"] and s["remaining"]["requests"]:
            try:
                answer = await self.ask({"task": "investigate", "expected": prior["expected"],
                                         "actual": test["actual"], "events": test["diagnostics"]}, Diagnosis)
                if answer.evidence in test["diagnostics"] and answer.category != "unknown":
                    prior["lead"] = f"Model suggests checking {answer.category} ({answer.evidence})."
            except Problem:
                pass  # independent evidence survives an unavailable optional diagnosis
        remaining = self.budget(s)
        failing = history[-1]
        used = sum(h["signature"] == failing["signature"] for h in history)
        # What failed on arriving at a page is checked by loading that page again.
        queue = ["reload"] if failing["tool"] in ARRIVALS else [failing["signature"]]
        if failing["tool"] in ("submit", "click", "toggle", "select", "fill"):
            # A form is often cleared by submitting it: reload and set it up again first.
            trail = []
            for earlier in history[start + 1:-1]:
                if (earlier["tool"] in ("fill", "select", "toggle", "click") and not earlier["reproduction"]
                        and earlier["signature"] not in [failing["signature"], *trail]):
                    trail.append(earlier["signature"])
            queue = ["reload", *trail[-6:], failing["signature"]]
        # Repeating uses the browser only, so a spent model budget does not prevent it.
        may_repeat = (not self.replay and used < self.cfg.functional_tests_max_repeats
                      and remaining["actions"] >= len(queue) and rule in REPRODUCIBLE
                      and not DESTRUCTIVE.search(test["feature"]))
        return {"defects": defects, "tests": s["tests"], "repeating": may_repeat, "queue": queue if may_repeat else []}

    async def reproduce(self, s):
        """Rebind by semantics on the page as it is now. Never replay an arbitrary mutation."""
        page = s["observed"]
        head, rest = s["queue"][0], s["queue"][1:]
        if head == "reload":
            option = dict(RELOAD)
        else:
            fresh = options(page, self.browser.restricted, self.browser.marker, s["depth"],
                            self.cfg.functional_tests_max_depth, step=len(s["history"]) + 1, entry=self.browser.entry)
            option = next((o for o in fresh if list(signature(page, o)) == head), {})
        return {"option": option, "page": page, "queue": rest if option else [], "repeating": bool(option)}

    async def coverage(self, s):
        test, page, history = s["tests"][-1], s["observed"], s["history"]
        if s["repeating"] and test.get("reproduction"):
            defect = next(d for d in s["defects"] if d["id"] == test["defect"])
            r = test["reproduction"]
            same = r["status"] == "failed" and fingerprint(r["rule"], r["actual"]) == fingerprint(
                test["checked"], test["actual"])
            # A later test that hits a known fault may confirm it, and never weakens what is already recorded.
            takes_over = same and defect["status"] != "confirmed" and defect["test"] != test["id"]
            if takes_over:
                defect.update(test=test["id"], feature=test["feature"], role=test["role"],
                              preconditions=test["preconditions"], steps=test.get("trail", []))
            if takes_over or defect["test"] == test["id"]:
                defect.update(reproduction=r, screenshots=test["screenshots"], diagnostics=test["diagnostics"])
            if same:
                defect["status"] = "confirmed"
        feature = s["inventory"].get(test.get("area", test["page"]) + " · " + test["feature"])
        if feature:
            status = test["status"]
            previous = feature["reason"] + ", " if feature["status"] != "untested" else ""
            partial = feature["status"] == "partial" or status not in ("passed", "failed")
            feature.update(status="partial" if partial else "tested",
                           reason=previous + test["id"] + " · " + status)
        depth, moved = s["depth"], history[-1]["tool"]
        if moved in ("switch", "return"):
            depth = 0
        elif moved == "back":
            depth = max(0, depth - 1)
        elif identity(page) != test["page"]:
            depth += 1
        frontier = dict(s["frontier"])
        if moved == "return" and test["status"] != "passed":
            # The address does not lead back to that page: stop offering it.
            for key, value in frontier.items():
                if "Return to " + key == test["feature"]:
                    frontier[key] = {**value, "open": 0, "shared": []}
        return {"page": page, "inventory": s["inventory"], "depth": depth, "defects": s["defects"],
                "frontier": frontier, "queue": [], "repeating": False}

    async def report(self, s):
        await self.persist(s)
        return {"remaining": self.budget(s)}

    async def persist(self, s, reason=""):
        self.last = s
        tests, history = s.get("tests", []), s.get("history", [])
        page = s.get("observed") or s.get("page", {})
        data = {"tests": tests, "history": history, "defects": s.get("defects", []), "errors": s.get("errors", []),
                "inventory": list(s.get("inventory", {}).values()), "version": self.browser.version,
                "pages": [{"page": key, "open": value["open"]} for key, value in s.get("frontier", {}).items()],
                "page": identity(page) if page else "", "remaining": self.budget(s), "counts": counts(tests),
                "elapsed": round(self.cfg.functional_tests_timeout_seconds - self.budget(s)["seconds"], 1),
                "usage": self.usage.totals(),
                "cancelled": self.browser.cancel.is_set(), "reason": reason or s.get("reason", ""),
                "run_id": self.run_id, "local": bool(self.target and self.target.local)}
        await asyncio.to_thread(self.service.runs.sessions.update_one,
                                {"session_id": self.session["session_id"], "active": True},
                                {"$set": {"exploration": data}})
        return data

    async def run(self):
        with tracing_context(enabled=False):
            async for state in self.graph.astream({"reason": ""}, {
                "recursion_limit": 30 * self.cfg.functional_tests_max_actions + 40,
            }, stream_mode="values"):
                self.last = state
                self.browser.check()
        return self.last["reason"]
