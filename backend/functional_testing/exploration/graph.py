"""Adaptive exploration. Only the graph owns the execution order and the verdicts."""

import asyncio
import re
import time
from collections import Counter
from datetime import UTC, datetime
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from ...app.models import Problem
from ..diagnostics import EXPECTED, OK, classify, what
from ..driven import oracle
from ..driven.cases import feature_of
from ..grounding import outcomes
from . import workflow
from .rules import (
    CRITICAL,
    DESTRUCTION,
    DESTRUCTIVE,
    ENTRY,
    EXPERIMENT,
    FAILURE,
    FIXES,
    MINOR,
    REPEAT,
    REPRODUCIBLE,
    RULES,
    TRAVEL,
    VIEW,
    VIOLATIONS,
    Diagnosis,
    Plan,
    check_expectation,
    describe,
    evaluate,
    identity,
    may_claim,
    options,
    place,
    signature,
    stated_outcome,
)

# The only ways a run that was not stopped ends without something left unsaid.
EXPLORED = "No untried safe actions remain on any page reached."
REPLAYED = "Reviewed test replay finished."
PAGES_KEPT = 100
RELOAD = {"feature": "Reload the page", "tool": "refresh", "rule": "unknown", "source": RULES["unknown"][0],
          "expected": "The page reloads.", "variant": "", "priority": 0, "args": {}, "tier": None, "once": False,
          "name": ""}
ARRIVALS = ("navigate", "switch", "return", "back", "refresh")
ASK = "ask"  # the next step needs a decision from the model
CHOICES_SENT = 24
CHOSEN_BY = {"model": "chosen by the model", "plan": "planned by the model", "code": "routine step, no model request",
             "replay": "reviewed replay"}
# Why code takes these steps itself, shown as the test's objective.
ROUTINE = {"read": "Confirm the account is refused: {}", "inspect": "Compare the project list with the memberships",
           "return": "Finish the untried actions: {}", "switch": "Explore the other role's workspace: {}",
           "dismiss": "Close the dialog", "view": "Check that the view still works: {}",
           "workflow": "Fill in what the form needs: {}", "send": "Send the completed form: {}",
           "restore": "Put a valid value back: {}", "check": "Look at where the record should now be listed: {}"}
# Why a requirement-derived case could not be settled, in words that say what would settle it.
INPUT_WHY = {
    "no_signal": "Nothing the page showed says whether the value was accepted or refused.",
    "input_not_kept": "The field did not hold the value, so the case could not be checked.",
    "blocked": "This environment does not allow the form to be submitted, and nothing at the field settled it.",
    "other_field": "The page refused the form for a reason that names another field, so it is not known that this "
                   "value was the one refused.",
}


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
    pick: dict
    offered: list
    agenda: list
    planned: str
    flow: dict


def counts(tests):
    """Tests that checked behaviour. Moving around and typing count only when they exposed a failure."""
    real = [t for t in tests if t.get("kind", "test") == "test" or t["status"] == "failed"]
    return {key: sum(t["status"] == key for t in real)
            for key in ("passed", "failed", "blocked", "unverified", "running")}


def public_choice(number, option):
    """What the model needs to choose: nothing the verdict rests on has to be repeated per choice."""
    row = {"id": number, "tool": option["tool"], "feature": option["feature"]}
    if option["variant"]:
        row["variant"] = option["variant"]
    if option["tool"] == "submit":
        row["checks"] = option["rule"]
    return row


def matching(choices, step):
    """The option a planned step meant, on the page as it is now. A form's state may have changed."""
    for option in choices:
        if option["tool"] != step["tool"] or option["feature"] != step["feature"]:
            continue
        if option["tool"] in ("fill", "select", "toggle") and not option["once"] and option["variant"] != step["variant"]:
            continue
        return option
    return {}


def untried(value, handled):
    """The ranks of a remembered page's actions that have not been run since it was seen."""
    return [rank for rank, *row in value["untried"] if tuple(row) not in handled]


def evidence(events):
    return {f"D{e['seq']}": what(e)[:320] for e in events if e["kind"] != "dom"
            and (e["kind"] != "network" or e["path"].startswith("/api/") or e.get("status", 0) >= 400)}


def label(option):
    """The action as a person would do it. A requirement-derived case says the value entered."""
    if case := option.get("case"):
        if option["tool"] == "upload":
            return f"Attach the synthetic file {case['value']} to {option['name']}"
        if case["value"] == "":
            return f"Leave {option['name']} empty and move to the next field"
        return f"Enter {oracle.shown(case['value'])} in {option['name']} and move to the next field"
    return " ".join(filter(None, [option["tool"], option["feature"], option["variant"]]))


def fingerprint(rule, actual):
    """Confirmation requires the same symptom. Typed values and record identifiers differ each time."""
    text = re.sub(r"qa-[a-z0-9]+-\d+", "<value>", actual.splitlines()[0] if actual else "")
    text = re.sub(r"\b[A-Z]{2,}-[A-Za-z0-9-]+", "<id>", text)
    route = re.search(r"\b(?:GET|POST|PUT|PATCH|DELETE) /\S+", text)
    if route and rule in ("permission", "deny"):  # one endpoint answering without authorization, however found
        return "access", route[0]
    if route and rule in ("rejected", "affordance"):  # one refusal, whatever control or message shows it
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
                           for rule in VIOLATIONS})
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


def refusals(observed):
    """Requests the test environment refused that could have changed the outcome: a change, or a page outside the
    permitted part. A script or image from another origin that the page asked for is noted, but it stops nothing."""
    return [b for b in observed.get("blocked") or [] if not str(b).startswith("outside http")]


def explains_absence(events, after):
    """A crash, a server error or a request the test copy refused is why an outcome is missing."""
    return bool(refusals(after)) or any(
        e["kind"] == "exception" or (e["kind"] == "network" and e.get("status", 0) >= 500) for e in events)


def criterion_applies(option, detail):
    """A missing outcome counts only after an action that could have produced it."""
    if option["rule"] == "invalid":  # input meant to be refused is not expected to report success
        return bool(FAILURE.search(detail["quote"]))
    return option["tool"] in ("click", "submit", "toggle", "select", "navigate")


def opened_view(before, after):
    """What a click that changed nothing else opened: another page, a dialog, or nothing."""
    if after["path"] != before["path"]:
        return f"Opened {after['path']}."
    if after["modal"] and not before["modal"]:
        return f"Opened the dialog \"{after['heading']}\"."
    return ""


def only_navigated(option, before, after, status, facts):
    """A button that just opened another page or a dialog declares nothing to compare with: it is the
    way into a workflow, navigation and not a check."""
    return (status == "unverified" and option["tool"] == "click" and not may_claim(option)
            and not facts.get("writes") and bool(opened_view(before, after)))


PERMISSION_REFUSAL = re.compile(r"\b(permission|not allowed|not authori[sz]ed|forbidden|access denied)\b", re.I)


def why_unverified(option, observed, facts):
    """(code, text): why no verdict could be reached, in words that say what would settle it."""
    refused = any(w.get("status") == 403 for w in facts.get("writes", []))
    if refused or any(PERMISSION_REFUSAL.search(m) for m in observed["messages"]):
        return "refused", "The server refused the action for this account, so its outcome could not be observed."
    rule = option["rule"]
    if rule == "unknown":
        return "no_expectation", ("No approved criterion, declared constraint or documented rule covers this "
                                  "control, so there is nothing to compare its effect with.")
    if rule in ("fill", "select", "toggle"):
        return "input_not_kept", "The control did not keep or show the input in the expected way."
    if rule == "invalid":
        return "no_acceptance_signal", "A request succeeded, but nothing shows that the invalid input was accepted."
    return "inconclusive", "The evidence available does not show whether the expected outcome occurred."


def established(option):
    """What a test establishes, in the words of the check that gives its verdict. The model's own wording
    is kept apart as its intent: a verdict is never reported against an objective nothing checked."""
    if option["rule"] == "unknown":
        return f"Observe {label(option)}. No expected outcome is established."
    return f"{option['source']}: {label(option)}"


def reproduction_steps(history, start):
    """What a person does to see it again. A direct read needs nothing before it."""
    trail = history[-1:] if history[-1]["tool"] in ("read", "inspect") else history[start + 1:]
    return [h["action"] for h in trail]


def arrival(history):
    """Where the trail that led to the last action starts: the latest move to a page."""
    return max((i for i, h in enumerate(history[:-1]) if h["tool"] in ARRIVALS), default=-1)


UI_VARIANTS = ("maximum length", "below minimum", "malformed", "empty")
INVARIANTS = frozenset({"permission", "scope", "consistency", "persist", "duplicate", "phantom", "rejected", "deny",
                        "affordance", "runtime", "server", "link", "save"})


def authority_of(option, case):
    """What entitles a test to its expectation: an approved requirement, a constraint the page itself declares,
    an invariant every application must keep, or nothing (the behaviour is only observed)."""
    if case:
        return case["authority"]
    if option["rule"] == "invalid" or option["variant"] in UI_VARIANTS:
        return "ui_constraint"
    if option["rule"] in INVARIANTS:
        return "invariant"
    return "unknown" if option["rule"] == "unknown" else "convention"


def finding(defects, test, rule, actual, *, expected=None, steps=()):
    defects.append({
        "id": f"BUG-{len(defects) + 1}", "rule": rule, "feature": test["feature"], "role": test["role"],
        "severity": "critical" if rule in CRITICAL else "medium" if rule in MINOR else "high",
        "status": "suspected", "description": RULES[rule][0], "expected": expected or RULES[rule][1],
        "actual": actual, "test": test["id"], "cause": "Unknown",
        "recommendation": FIXES.get(rule, "Review the observed behavior against the contract."),
        "preconditions": test["preconditions"], "steps": list(steps),
        "diagnostics": test["diagnostics"], "screenshots": test["screenshots"],
        "requirement": test.get("requirement"), "authority": test.get("authority", ""),
    })
    return defects[-1]


class Explorer:
    def __init__(self, browser, service, session, target, usage):
        self.browser, self.service, self.cfg = browser, service, service.cfg
        self.session, self.target, self.usage = session, target, usage
        self.replay = session.get("replay")
        self.driven = browser.driven
        self.run_id = browser.run["run_id"]
        self.diagnosed = set()  # defects the model has been asked about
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
        # A value typed and then sent is two actions of the same limit, not one.
        used = sum(h.get("count", 1) for h in s.get("history", []))
        return {"actions": self.cfg.functional_tests_max_actions - used,
                "requests": max(0, b.max_requests - b.requests), "tokens": max(0, b.max_tokens - b.tokens),
                "usd": round(max(0, b.max_cost - b.cost), 6),
                "seconds": max(0, round(self.browser.deadline - time.monotonic(), 1))}

    def offer(self, page, depth, step, frontier=(), *, visited=frozenset(), opened=frozenset(), again=False):
        """What this page offers: its controls, and the cases the approved requirements call for on its fields."""
        rows = options(page, self.browser.restricted, self.browser.marker, depth, self.cfg.functional_tests_max_depth,
                       step=step, frontier=frontier, entry=self.browser.entry, visited=visited, opened=opened,
                       roles=self.browser.roles, driven=self.driven.offer(page, again=again),
                       in_scope=getattr(self.browser, "in_scope", None))
        permits = getattr(self.browser, "permits", None)  # an authorized application may limit what is tried
        return [row for row in rows if permits is None or permits(row, page)]

    def candidates(self, s, page, frontier):
        history, actor = s["history"], page["actor"]
        visited = {row["path"] for row in frontier.values() if row["actor"] == actor} | {page["path"]}
        opened = {tuple(h["opened"]) for h in history if h.get("opened") and h["role"] == actor}

        def offered(others):
            return self.offer(page, s["depth"], len(history) + 1, others, visited=visited, opened=opened)

        # Not every page carries the same navigation: what this one does not offer needs a return trip.
        handled = {tuple(row["signature"]) for row in history} | {signature(page, o) for o in offered(())}
        others = []
        for key, value in frontier.items():
            left = untried(value, handled)
            if key != identity(page) and left:
                others.append({"page": key, **value, "open": len(left), "best": min(left)})
        found = offered(sorted(others, key=lambda row: (row["best"] >= VIEW, row["actor"] != actor, row["best"],
                                                        -row["open"]))[:4])
        return [*found, dict(RELOAD)] if self.replay else found

    async def initialize(self, s):
        return State(inventory={}, frontier={}, tests=[], history=[], attempts=0, defects=[], errors=[], depth=0, queue=[],
                     repeating=False, remaining=self.budget(s), reason="", cancelled=False, agenda=[], planned="",
                     flow=workflow.new_memory())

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
            if option["tier"] == REPEAT and not self.replay:
                if feature and feature["status"] == "untested":
                    feature["reason"] = "Cosmetic, or opens what another control already opened"
                continue
            key = list(signature(page, option))
            # A scope check or a change of account does not become a new test on every page.
            if option["tool"] in ("inspect", "switch"):
                previous = [h for h in s["history"] if h["signature"][1:] == key[1:]]
            else:
                previous = [h for h in s["history"] if h["signature"] == key]
            # Going back and closing a dialog are repeated as needed. Only an attempt that failed counts.
            if option["tool"] == "return":
                previous = [h for h in previous if "Return to " + h.get("after", "") != option["feature"]]
            elif option["tool"] == "dismiss":
                previous = [h for h in previous if h.get("after") == identity(page)]
            # A reviewed replay follows its recorded trail; exploration does not repeat itself.
            if not self.replay and previous and (
                    len(previous) >= self.cfg.functional_tests_max_repeats or not previous[-1].get("stale")):
                if feature and option["once"] and feature["status"] == "untested":
                    feature["reason"] = "Same control as " + previous[-1]["test"]
                continue
            choices.append(option)
        frontier = dict(s["frontier"])
        if not page["modal"] and (identity(page) in frontier or len(frontier) < PAGES_KEPT):
            left = {}
            for o in choices:
                if o["tool"] not in TRAVEL:
                    key = signature(page, o)
                    left[key] = min(o["tier"], left.get(key, o["tier"]))
            frontier[identity(page)] = {"actor": page["actor"], "path": page["path"], "depth": s["depth"],
                                        "untried": [[rank, *key] for key, rank in left.items()]}
        return {"choices": choices, "frontier": frontier}

    async def ground(self, s):
        features = [o["feature"] for o in self.worth_asking(s)[:8]]
        refs = await asyncio.to_thread(self.browser.page_references, s["page"], features)
        return {"references": refs}

    def worth_asking(self, s):
        """What on this page is worth a model request, most useful first."""
        ranked = [o for o in s["choices"] if o["tool"] not in (*TRAVEL, "try", "upload") and o["tier"] < VIEW]
        return sorted(ranked, key=lambda o: (o["tier"], -o["priority"]))

    def unseen_role(self, s):
        seen = {row["actor"] for row in s["frontier"].values()}
        return next((o for o in s["choices"] if o["tool"] == "switch" and o["args"]["actor"] not in seen), None)

    def workflow_step(self, s):
        """The next step of a form being completed: fill in what it needs, then send it. These are the
        steps the page exists for, and they need no decision, so code takes them before anything else."""
        page, choices, history = s["page"], s["choices"], s["history"]
        selected = {tuple(row["signature"][:2]) for row in history if row["tool"] == "select"}
        entries = [o for o in choices if o["tool"] in ("fill", "select", "toggle") and o["tier"] == ENTRY
                   and not (o["tool"] == "select" and tuple(signature(page, o)[:2]) in selected)]
        if entries:
            return self.routine(entries[0], "workflow")
        last = history[-1] if history else None
        if last and last["tool"] in ("fill", "select", "toggle") and last["role"] == page["actor"] and not last["stale"]:
            sends = [o for o in choices if o["tool"] == "submit" and o["rule"] in ("save", "invalid")]
            if sends:
                return self.routine(sends[0], "send")
        return None

    def case_step(self, s):
        """The next case an approved requirement calls for on this page, or what it needs first. These are the
        tests the product exists for, and they need no decision, so code takes them before anything else."""
        tries = [o for o in s["choices"] if o["tool"] in ("try", "upload")]
        if not tries:
            return None
        best = max(tries, key=lambda o: o["priority"])
        if first := self.driven.prepare(s["page"], s["choices"], best):
            return self.routine(first, "restore" if first.get("restores") else "workflow")
        return {"option": best, "tool": best["tool"], "expect": None, "by": "code", "objective": best["case"]["title"][:160]}

    def claim_check(self, s):
        """After a page says a record was kept, look at the list that should hold it: a claim is checked, not believed."""
        path = workflow.next_check(s.get("flow") or workflow.new_memory(), s["page"])
        if not path:
            return None
        offered = self.offer(s["page"], s["depth"], len(s["history"]) + 1, again=True)
        by_index = {c["index"]: c for c in s["page"]["controls"]}
        link = next((o for o in offered if o["tool"] == "navigate"
                     and by_index.get(o["args"].get("index"), {}).get("to") == path), None)
        return self.routine(link, "check") if link else None

    def routine(self, option, kind=""):
        """A step that needs no decision: a fixed check, or moving to where untried actions are."""
        return {"option": option, "tool": option["tool"], "expect": None, "by": "code",
                "objective": ROUTINE[kind or option["tool"]].format(option["feature"])[:160]}

    def next_step(self, s):
        """(step, rest of the plan). The step is one code takes itself, the model's next planned step,
        ASK for a new plan, or None when nothing is left."""
        page, choices, agenda = s["page"], s["choices"], s.get("agenda") or []
        probe = next((o for o in choices if o["tool"] in ("read", "inspect")), None)
        if probe:
            return self.routine(probe), agenda
        if case := self.case_step(s):
            return case, agenda
        if check := self.claim_check(s):
            return check, agenda
        if s.get("planned") == identity(page):  # a new page ends the plan
            for i, step in enumerate(agenda):
                if option := matching(choices, step):
                    return {**step, "option": option, "by": "plan"}, agenda[i + 1:]
            agenda = []
        # Where an approved criterion applies, the model plans first so that it can quote what it expects.
        # Otherwise the work a page exists for is done before anything else, with no request.
        grounded = bool(s["references"]) and s.get("planned") != identity(page)
        if not grounded and (workflow := self.workflow_step(s)):
            return workflow, agenda
        here = self.worth_asking(s)
        # A way back to real work, in this role before the other one.
        back = min((o for o in choices if o["tool"] == "return" and o["tier"] is not None), default=None,
                   key=lambda o: (o["tier"] >= VIEW, o["args"]["actor"] != page["actor"], o["tier"]))
        switch = self.unseen_role(s)
        if switch and len(s["history"]) >= self.cfg.functional_tests_max_actions // 2:
            return self.routine(switch), []  # leave budget for the other role
        # Go elsewhere first for an experiment found there, or to explore before destroying anything here.
        elsewhere = (here and back and back["args"]["actor"] == page["actor"] and back["tier"] < here[0]["tier"]
                     and (back["tier"] <= EXPERIMENT or here[0]["tier"] == DESTRUCTION))
        if here and not elsewhere:
            return ASK, []
        if back and back["tier"] < VIEW:
            return self.routine(back), []
        if switch:
            return self.routine(switch), []
        if page["modal"] and (close := next((o for o in choices if o["tool"] == "dismiss"), None)):
            return self.routine(close), []
        if view := next((o for o in choices if o["tool"] not in TRAVEL and o["tier"] == VIEW), None):
            return self.routine(view, "view"), []
        return (self.routine(back), []) if back else (None, [])

    async def select(self, s):
        reason, step, agenda, offered = "", {}, [], []
        if self.replay and self.replay["version"] != self.browser.version:
            reason = "Application build changed. Review the test again before replay."
        elif self.replay and len(s["history"]) >= len(self.replay["actions"]):
            reason = REPLAYED
        elif self.replay and not s["choices"]:
            reason = "Reviewed control no longer available. Replay blocked."
        elif not self.replay:
            step, agenda = self.next_step(s)
            if step is None:
                reason = EXPLORED
        if reason:
            pass
        elif s["remaining"]["actions"] <= 0:
            reason = "Browser action limit reached."
        elif step == ASK and (self.usage.budget.exhausted or not all(
                s["remaining"][key] for key in ("requests", "tokens", "usd"))):
            reason = "Model budget reached."
        elif len(s["inventory"]) >= 500:
            reason = "Inventory limit reached."
        elif len(s["history"]) >= 3 and all(h["stale"] for h in s["history"][-3:]):
            reason = "Repeated unavailable actions."
        if step == ASK:
            switch = self.unseen_role(s)
            offered = self.worth_asking(s)[:CHOICES_SENT - 1] + ([switch] if switch else [])
        await self.persist(s, reason)
        return {"reason": reason, "attempts": 0, "repeating": False, "queue": [], "option": {},
                "pick": step if isinstance(step, dict) else {}, "agenda": agenda, "offered": offered}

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
        """Ask the model for a short plan of the page. Routine, planned and replayed steps need no request."""
        if self.replay:
            saved = self.replay["actions"][len(s["history"])]
            for choice in s["choices"]:
                if list(signature(s["page"], choice)) == saved["signature"] and choice["expected"] == saved["expected"]:
                    return {"pick": {"option": choice, "tool": choice["tool"], "objective": saved["objective"],
                                     "expect": saved.get("expect"), "by": "replay"}}
            return {"proposal": {}, "reason": "Reviewed preconditions, control or assertion changed. Replay blocked."}
        if s["pick"]:
            return {}
        page = s["page"]
        payload = {
            "task": "choose", "page": identity(page), "text": page["text"][:450], "messages": page["messages"],
            "fields": [{k: c[k] for k in ("name", "required", "invalid", "filled")}
                       for c in page["controls"] if "filled" in c and (c["required"] or c["invalid"] or c["filled"])][:8],
            "choices": [public_choice(i, o) for i, o in enumerate(s["offered"], 1)],
            "recent": [{"action": t["action"], "actual": t["actual"][:160], "status": t["status"]}
                       for t in s["tests"][-3:]],
            "references": [{"ref": i, "requirement": r["requirement_id"], "criterion": r["ref"], "text": r["text"]}
                           for i, r in enumerate(s["references"], 1)],
            "remaining": {key: s["remaining"][key] for key in ("actions", "requests")},
            "correction": "Each step needs an offered id and its exact tool." if s["attempts"] else "",
        }
        try:
            answer = await self.ask(payload, Plan)
            return {"proposal": self.browser.clean.data(answer.model_dump())}
        except Problem as exc:
            if exc.category in ("invalid_structured_output", "output_truncated"):
                return {"proposal": {}}
            raise

    async def plan(self, s):
        """Bind the step to an action on offer. The first usable step of a reply runs now, the rest wait."""
        attempts = s["attempts"] + 1
        if pick := s["pick"]:
            return {"option": pick["option"], "proposal": pick, "attempts": attempts}
        steps = []
        for step in s["proposal"].get("steps", []):
            option = s["offered"][step["id"] - 1] if 0 < step["id"] <= len(s["offered"]) else {}
            if option and step["tool"] == option["tool"] and step["objective"].strip():
                steps.append({"option": option, "tool": option["tool"], "feature": option["feature"],
                              "variant": option["variant"], "objective": step["objective"],
                              "expect": step.get("expect"), "references": s["references"]})
        if not steps:
            return {"option": {}, "attempts": attempts}
        first, *rest = steps
        return {"option": first["option"], "proposal": {**first, "by": "model"}, "agenda": rest,
                "planned": identity(s["page"]), "attempts": attempts}

    async def validate(self, s):
        self.browser.check()
        option, page = s["option"], s["page"]
        if not option:
            reason = s["reason"] or ("Invalid planning responses." if s["attempts"] >= 2 else "")
            return {"option": {}, "reason": reason}
        proposal = s["proposal"]
        intent = "Check " + option["source"] if option["rule"] != "unknown" else "Explore an unverified control"
        tid = f"T{len(s['tests']) + 1:03d}"
        references = await asyncio.to_thread(self.browser.references, page, option["feature"])
        case = option.get("case")
        test = {
            "id": tid, "feature": option["feature"], "page": identity(page), "role": page["actor"],
            "area": area(page, option["tool"], option.get("chrome")),
            "objective": proposal["objective"] if proposal["by"] in ("code", "replay") else established(option),
            "intent": proposal["objective"] if proposal["by"] in ("model", "plan") else "",
            "expected": option["expected"], "source": option["source"],
            "assertion": option["rule"], "action": label(option), "status": "running", "actual": "",
            "kind": "navigation" if option["tool"] in TRAVEL else
                    "input" if option["tool"] in ("fill", "select") else "test",
            "references": references,
            "outcomes": outcomes(references),
            "requirement": {"requirement_id": case["source"]["requirement_id"], "version": case["source"]["version"],
                            "ref": case["source"]["ref"], "rule": case["rule"], "clause": case["clause"],
                            "objective_id": case["id"], "category": case["category"]} if case else None,
            "authority": authority_of(option, case),
            "preconditions": f"Synthetic {page['actor']} at {page['path']} · {page['heading']}",
            "invariants": [RULES["runtime"][1], RULES["server"][1]],
            "before": page["screenshot"], "diagnostics": {}, "screenshots": [], "reproductions": 0,
            "decision": f"{intent} · {CHOSEN_BY[proposal['by']]}",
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
                 "by": "code" if s["repeating"] else s["proposal"]["by"], "role": s["page"]["actor"],
                 "reproduction": s["repeating"], "stale": False}
        history = [*s["history"], entry]
        await self.persist({**s, "history": history})
        await self.step(history, "running", option["args"].get("actor", s["page"]["actor"]))
        before = await asyncio.to_thread(self.browser.stored)
        observed, events = await asyncio.to_thread(self.browser.exchange, {"tool": option["tool"], **option["args"]}, step)
        entry["stale"] = bool(observed["error"])
        if (observed.get("trial") or {}).get("attempted"):  # a value that raised no signal was sent with its form
            entry["count"], entry["action"] = 2, entry["action"] + ", then press the form's button"
        if option.get("restores"):
            self.driven.restored(option)
        return {"history": history, "observed": observed, "events": events, "before": before}

    async def observe_result(self, s):
        test, observed = s["tests"][-1], s["observed"]
        test["screenshots"].append(observed["screenshot"])
        test["diagnostics"].update(evidence(s["events"]))
        s["history"][-1].update(after=identity(observed), screenshot=observed["screenshot"],
                                messages=observed["messages"], dialog=observed["dialog"])
        facts = await asyncio.to_thread(self.browser.facts, observed, s["events"], s["before"])
        option, page = s["option"], s["page"]
        # What a button opened without changing anything, so the same way in is not explored again.
        if option["tool"] in ("click", "navigate") and not observed["error"] and not facts.get("writes"):
            kind = "dialog" if observed["modal"] and not page["modal"] else (
                "page" if observed["path"] != page["path"] else "")
            if kind:
                s["history"][-1]["opened"] = [kind, option["name"], page["path"]]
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
        # What the approved criteria for this control said, before it was used, the screen would show.
        stated = None if s["repeating"] else stated_outcome(test["outcomes"], s["page"], observed)
        if stated and facts.get("affordance"):  # the requirement documents the refusal the page showed
            facts = {**facts, "affordance": []}
        status, rule, actual = evaluate(s["option"], s["page"], observed, events, facts)
        reason, trial = None, {}
        if s["option"]["rule"] == "input" and status not in ("failed", "blocked"):
            status, rule, actual, reason, trial = self.judge_case(s, observed, facts)
        # What the action changed, against what was seen before it: totals, removals, records said to be saved.
        found = None if s["repeating"] or status == "blocked" or observed["error"] else workflow.judge(
            (s.get("flow") or workflow.new_memory()), s["option"], s["page"], observed)
        if found and status != "failed":
            status, rule, actual = "failed", found["rule"], found["actual"]
            test.update(feature=found["feature"], expected=found["expected"], source=RULES[rule][0], assertion=rule,
                        authority="invariant")
        result = {"status": status, "rule": rule, "actual": actual}
        defects = s["defects"]
        errors = noted(s["errors"], s["events"], result, test["id"], self.browser.policy)
        if not s["repeating"]:
            test.update(status=status, actual=actual, checked=rule)
            if only_navigated(s["option"], s["page"], observed, status, facts):
                test.update(kind="navigation",
                            actual=f"{opened_view(s['page'], observed)} No destination is declared to compare with.")
            # A planned step quotes the criteria it was planned with.
            references = s["proposal"].get("references", s["references"])
            applies = {(r["requirement_id"], r["ref"]) for r in test["references"]}
            checked = check_expectation(history[-1]["expect"], references, s["page"], observed, applies)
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
            # The criteria grounded for this control named a text before it was used, and it appeared.
            if (stated and test["status"] == "unverified" and test["kind"] != "navigation" and not test.get("defect")
                    and s["option"]["rule"] != "input"):
                said = (f"\"{stated['text']}\" appeared, as {stated['requirement_id']} {stated['ref']} "
                        f"v{stated['version']} states.")
                test.update(status="passed", checked="requirement", actual=said, expectation={**stated, "result": "met"})
                result = {"status": "passed", "rule": "requirement", "actual": said}
        else:
            test.update(reproductions=1, reproduction=result)
        if s["option"].get("case") and not s["repeating"]:
            test["input"] = {key: trial.get(key) for key in ("typed", "kept", "error", "invalid", "attempted") if key in trial}
            if observed.get("blocked"):  # which requests the test environment refused, so a person can see why
                test["input"]["refused"] = [str(b)[:160] for b in observed["blocked"]][:5]
            if status != "blocked" and not observed["error"]:
                self.driven.finish(s["page"], s["option"]["case"], test["id"], test["status"], trial)
        if test["status"] == "unverified" and not s["repeating"]:
            code, text = ((reason, INPUT_WHY.get(reason, INPUT_WHY["no_signal"])) if reason
                          else why_unverified(s["option"], observed, facts))
            test.update(reason_code=code, reason=text)
        history[-1]["result"] = result
        await self.step(history, result["status"], actor)
        return {"result": result, "tests": s["tests"], "history": history, "defects": defects, "errors": errors,
                "flow": workflow.remember((s.get("flow") or workflow.new_memory()), s["option"], s["page"], observed) if not observed["error"] else s.get("flow") or workflow.new_memory()}

    def judge_case(self, s, observed, facts):
        """The verdict of a requirement-derived case: what the page did with the value against what the rule says.
        Returns (status, rule, actual, reason code, the observation of the field)."""
        page, case = s["page"], s["option"]["case"]
        trial = dict(observed.get("trial") or {})
        names = {str(c["index"]): feature_of(c) for c in page["controls"]}
        trial["watched"] = {names[i]: v for i, v in (trial.get("watched") or {}).items() if i in names and v is not None}
        trial["watched_before"] = self.driven.seen.get((identity(page), case["feature"]), {})
        trial["blocked"] = bool(refusals(observed))
        status, rule, actual, why = oracle.judge(case, trial, page, observed, facts)
        return status, rule, actual, why, trial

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
        proven = bool(prior and prior["status"] == "confirmed")
        test["trail"] = reproduction_steps(history, start)  # kept from the first attempt, before any repeat
        if not prior:
            prior = finding(defects, test, rule, test["actual"], steps=test["trail"],
                            expected=test["expected"] if rule in ("input", "requirement") and test.get("requirement") else None)
        test["defect"] = prior["id"]
        await self.persist({**s, "defects": defects})
        # A defect is diagnosed once. The same symptom met again adds nothing to ask.
        if (not self.replay and test["diagnostics"] and s["remaining"]["requests"]
                and prior["id"] not in self.diagnosed):
            self.diagnosed.add(prior["id"])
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
        if failing["tool"] in ("submit", "click", "toggle", "select", "fill", "try", "upload"):
            # A form is often cleared by submitting it: reload and set it up again first. A value put back after a
            # case is not part of it: setting the form up again leaves valid values anyway.
            trail = []
            for earlier in history[start + 1:-1]:
                if (earlier["tool"] in ("fill", "select", "toggle", "click") and not earlier["reproduction"]
                        and earlier["signature"][-1] != "restore"
                        and earlier["signature"] not in [failing["signature"], *trail]):
                    trail.append(earlier["signature"])
            queue = ["reload", *trail[-6:], failing["signature"]]
        # Repeating uses the browser only, so a spent model budget does not prevent it. A defect that was
        # already reproduced is not reproduced again each time another control shows it.
        may_repeat = (not self.replay and not proven and used < self.cfg.functional_tests_max_repeats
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
            fresh = self.offer(page, s["depth"], len(s["history"]) + 1, again=True)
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
        if moved == "return" and (test["status"] != "passed" or test["feature"] != "Return to " + identity(page)):
            # The address does not lead back to that page: stop offering it.
            for key, value in frontier.items():
                if "Return to " + key == test["feature"]:
                    frontier[key] = {**value, "untried": []}
        # A plan made before something went wrong no longer describes the page.
        agenda = [] if test["status"] == "failed" or history[-1]["stale"] else s["agenda"]
        return {"page": page, "inventory": s["inventory"], "depth": depth, "defects": s["defects"],
                "frontier": frontier, "queue": [], "repeating": False, "agenda": agenda}

    async def report(self, s):
        await self.persist(s)
        return {"remaining": self.budget(s)}

    async def persist(self, s, reason=""):
        self.last = s
        tests, history = s.get("tests", []), s.get("history", [])
        page = s.get("observed") or s.get("page", {})
        data = {"tests": tests, "history": history, "defects": s.get("defects", []), "errors": s.get("errors", []),
                "inventory": list(s.get("inventory", {}).values()), "version": self.browser.version,
                "pages": [{"page": key, "open": len(untried(value, {tuple(h["signature"]) for h in history}))}
                          for key, value in s.get("frontier", {}).items()],
                "page": identity(page) if page else "", "remaining": self.budget(s), "counts": counts(tests),
                "reasons": dict(Counter(t["reason_code"] for t in tests
                                        if t["status"] == "unverified" and t.get("kind", "test") == "test"
                                        and t.get("reason_code"))),
                "coverage": self.driven.coverage(tests),
                "elapsed": round(self.cfg.functional_tests_timeout_seconds - self.budget(s)["seconds"], 1),
                "usage": self.usage.totals(),
                "cancelled": self.browser.cancel.is_set(), "reason": reason or s.get("reason", ""),
                "run_id": self.run_id, "local": bool(self.target and self.target.local),
                "device": getattr(self.browser, "device", "desktop")}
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
