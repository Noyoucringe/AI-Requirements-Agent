"""Adaptive exploration. Only the graph owns the execution order and the verdicts."""

import asyncio
import re
import time
from typing import TypedDict

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from ...app.models import Problem
from ..diagnostics import what
from .rules import FIXES, RULES, Choice, Diagnosis, describe, evaluate, identity, options, signature


class State(TypedDict, total=False):
    page: dict
    inventory: dict
    choices: list
    references: list
    proposal: dict
    option: dict
    attempts: int
    tests: list
    history: list
    events: list
    observed: dict
    result: dict
    defects: list
    depth: int
    repeating: bool
    remaining: dict
    cancelled: bool
    reason: str


def counts(tests):
    return {key: sum(t["status"] == key for t in tests)
            for key in ("passed", "failed", "blocked", "unverified", "running")}


def public_choice(option):
    return {k: option[k] for k in ("tool", "feature", "variant", "expected", "rule")}


def evidence(events):
    return {f"D{e['seq']}": what(e)[:320] for e in events if e["kind"] != "dom"
            and (e["kind"] != "network" or e["path"].startswith("/api/") or e.get("status", 0) >= 400)}


def label(option):
    return " ".join(filter(None, [option["tool"], option["feature"], option["variant"]]))


def fingerprint(rule, actual):
    """Confirmation requires the same symptom, not merely two failures."""
    return rule, re.sub(r"\s+", " ", actual.splitlines()[0])[:220]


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
        graph.add_conditional_edges("verify", lambda s: "investigate" if
                                    s["result"]["status"] == "failed" and not s["repeating"] else "coverage")
        graph.add_conditional_edges("investigate", lambda s: "reproduce" if s["repeating"] else "coverage")
        graph.add_conditional_edges("reproduce", lambda s: "execute" if s["option"] else "coverage")
        self.graph = graph.compile()

    def budget(self, s):
        b = self.usage.budget
        return {"actions": self.cfg.functional_tests_max_actions - len(s.get("history", [])),
                "requests": max(0, b.max_requests - b.requests), "tokens": max(0, b.max_tokens - b.tokens),
                "usd": round(max(0, b.max_cost - b.cost), 6),
                "seconds": max(0, round(self.browser.deadline - time.monotonic(), 1))}

    async def initialize(self, s):
        return State(inventory={}, tests=[], history=[], attempts=0, defects=[], depth=0, repeating=False,
                     remaining=self.budget(s), reason="", cancelled=False)

    async def observe(self, s):
        page, _ = await asyncio.to_thread(self.browser.exchange, {"tool": "switch", "actor": "analyst"}, "A0")
        return {"page": page}

    async def discover(self, s):
        page = s["page"]
        inventory = dict(s["inventory"])
        candidates = options(page, self.browser.restricted, self.browser.marker, s["depth"],
                             self.cfg.functional_tests_max_depth)
        fields = [i["name"] for i in page["controls"] if "filled" in i][:20]
        for name, item in {**dict.fromkeys((o["feature"] for o in candidates), {}), **describe(page)}.items():
            key = identity(page) + " · " + name
            if key not in inventory and len(inventory) < 500:
                inventory[key] = {
                    "page": identity(page), "role": page["actor"], "feature": name, "fields": fields,
                    "prerequisites": "Open dialog" if page["modal"] else "Authenticated synthetic account",
                    "status": "untested", "reason": "Disabled" if item.get("disabled") else "Not selected",
                    "expectations": [],
                }
        return {"inventory": inventory, "choices": candidates, "remaining": self.budget(s)}

    async def understand(self, s):
        """Deduplicate by role, page, semantic control and strategy. Permit one stale retry."""
        page, choices = s["page"], []
        for option in s["choices"]:
            key = identity(page) + " · " + option["feature"]
            feature = s["inventory"].get(key)
            if not feature:
                continue
            if option["expected"] not in feature["expectations"]:
                feature["expectations"].append(option["expected"])
            key = list(signature(page, option))
            # A permission probe does not become a new test on every tab.
            if option["tool"] in ("read", "inspect"):
                previous = [h for h in s["history"] if h["signature"][1:] == key[1:]]
            else:
                previous = [h for h in s["history"] if h["signature"] == key]
            if len(previous) >= self.cfg.functional_tests_max_repeats:
                continue
            if not self.replay and previous and not previous[-1].get("stale"):
                continue
            choices.append(option)
        return {"choices": choices}

    async def ground(self, s):
        names = " ".join(o["feature"] for o in s["choices"][:8])
        refs = await asyncio.to_thread(self.browser.references, s["page"], names)
        return {"references": refs}

    async def select(self, s):
        reason = ""
        if self.replay and self.replay["version"] != self.browser.version:
            reason = "Application build changed. Review the test again before replay."
        elif self.replay and len(s["history"]) >= len(self.replay["actions"]):
            reason = "Reviewed test replay finished."
        elif self.replay and not s["choices"]:
            reason = "Reviewed control no longer available. Replay blocked."
        elif not s["choices"]:
            reason = "No further safe, distinct actions on this page."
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
        return {"reason": reason, "attempts": 0, "repeating": False, "option": {}}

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
                    return {"proposal": {"id": i, "tool": choice["tool"], "objective": saved["objective"]}}
            return {"proposal": {}, "reason": "Reviewed preconditions, control or assertion changed. Replay blocked."}
        page = s["page"]
        payload = {
            "task": "choose", "page": identity(page), "dialog": page["modal"], "text": page["text"][:450],
            "messages": page["messages"], "fields": [
                {k: c[k] for k in ("name", "type", "required", "invalid", "filled", "disabled")}
                for c in page["controls"] if "filled" in c][:10],
            "choices": [dict(public_choice(o), id=i) for i, o in enumerate(s["choices"][:40], 1)],
            "recent": [{k: t[k] for k in ("action", "actual", "status")} for t in s["tests"][-3:]],
            "reference_only": s["references"], "remaining": s["remaining"],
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
            "objective": s["proposal"]["objective"], "expected": option["expected"], "source": option["source"],
            "assertion": option["rule"], "action": label(option), "status": "running", "actual": "",
            "references": await asyncio.to_thread(self.browser.references, page, option["feature"]),
            "preconditions": f"Synthetic {page['actor']} at {page['path']} · {page['heading']}",
            "invariants": [RULES["runtime"][1], RULES["server"][1]],
            "before": page["screenshot"], "diagnostics": {}, "screenshots": [], "reproductions": 0,
            "decision": "Check " + option["source"] if option["rule"] != "unknown" else "Explore an unverified control",
        }
        return {"tests": [*s["tests"], test]}

    async def execute(self, s):
        self.browser.check()
        if not await self.service.authorized(self.session, "functional_tests.run_all"):
            raise PermissionError
        option, test = s["option"], s["tests"][-1]
        step = f"A{len(s['history']) + 1}"
        entry = {"step": step, "test": test["id"], "signature": list(signature(s["page"], option)),
                 "tool": option["tool"], "action": label(option), "objective": test["objective"],
                 "expected": option["expected"], "reproduction": s["repeating"], "stale": False}
        history = [*s["history"], entry]
        await self.persist({**s, "history": history})
        observed, events = await asyncio.to_thread(self.browser.exchange, {"tool": option["tool"], **option["args"]}, step)
        entry["stale"] = bool(observed["error"])
        return {"history": history, "observed": observed, "events": events}

    async def observe_result(self, s):
        test, observed = s["tests"][-1], s["observed"]
        test["screenshots"].append(observed["screenshot"])
        test["diagnostics"].update(evidence(s["events"]))
        s["history"][-1].update(after=identity(observed), screenshot=observed["screenshot"],
                                 messages=observed["messages"], dialog=observed["dialog"])
        return {"tests": s["tests"], "history": s["history"], "remaining": self.budget(s)}

    async def verify(self, s):
        observed, test = s["observed"], s["tests"][-1]
        checked = await asyncio.to_thread(self.browser.verify, observed["receipts"])
        status, rule, actual = evaluate(s["option"], s["page"], observed, s["events"], checked)
        result = {"status": status, "rule": rule, "actual": actual}
        s["history"][-1]["result"] = result
        if not s["repeating"]:
            test.update(status=status, actual=actual, checked=rule)
        else:
            test.update(reproductions=1, reproduction=result)
        return {"result": result, "tests": s["tests"], "history": s["history"]}

    async def investigate(self, s):
        test = s["tests"][-1]
        rule = test["checked"]
        defects = list(s["defects"])
        key = fingerprint(rule, test["actual"])
        prior = next((d for d in defects if fingerprint(d["rule"], d["actual"]) == key
                      and d["role"] == test["role"] and d["feature"] == test["feature"]), None)
        if not prior:
            prior = {"id": f"BUG-{len(defects) + 1}", "rule": rule, "feature": test["feature"],
                     "role": test["role"], "severity": "critical" if rule in ("deny", "scope") else "high",
                     "status": "suspected", "description": RULES[rule][0], "expected": RULES[rule][1],
                     "actual": test["actual"], "test": test["id"], "cause": "Unknown",
                     "recommendation": FIXES.get(rule, "Review the observed behavior against the contract."),
                     "preconditions": test["preconditions"],
                     "steps": [h["action"] for h in s["history"]
                               if h["test"] == test["id"] or h["tool"] not in ("read", "inspect")],
                     "diagnostics": test["diagnostics"], "screenshots": test["screenshots"]}
            defects.append(prior)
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
        used = sum(h["signature"] == s["history"][-1]["signature"] for h in s["history"])
        may_repeat = (not self.replay and used < self.cfg.functional_tests_max_repeats
                      and all(remaining[k] > 0 for k in ("requests", "tokens", "usd"))
                      and not self.usage.budget.exhausted and
                      s["remaining"]["actions"] > 0 and rule in ("runtime", "server", "deny", "invalid", "save", "scope")
                      and not re.search(r"\b(delete|remove|revoke|deactivate)\b", test["feature"], re.I))
        return {"defects": defects, "tests": s["tests"], "repeating": may_repeat}

    async def reproduce(self, s):
        """Rebind by semantics only, after observing the changed page. Never replay an arbitrary mutation."""
        page = s["observed"]
        fresh = options(page, self.browser.restricted, self.browser.marker, s["depth"], self.cfg.functional_tests_max_depth)
        same = next((o for o in fresh if signature(page, o) == signature(s["page"], s["option"])), {})
        return {"option": same, "page": page, "repeating": bool(same)}

    async def coverage(self, s):
        test, page = s["tests"][-1], s["observed"]
        if s["repeating"]:
            defect = next(d for d in s["defects"] if d["id"] == test["defect"])
            r = test["reproduction"]
            if r["status"] == "failed" and fingerprint(r["rule"], r["actual"]) == fingerprint(
                    test["checked"], test["actual"]):
                defect["status"] = "confirmed"
            defect.update(reproduction=r, screenshots=test["screenshots"], diagnostics=test["diagnostics"])
        feature = s["inventory"][test["page"] + " · " + test["feature"]]
        status = test["status"]
        previous = feature["reason"] + ", " if feature["status"] != "untested" else ""
        partial = feature["status"] == "partial" or status not in ("passed", "failed")
        feature.update(status="partial" if partial else "tested",
                       reason=previous + test["id"] + " · " + status)
        depth = s["depth"]
        if s["history"][-1]["tool"] in ("back", "switch"):
            depth = 0 if s["history"][-1]["tool"] == "switch" else max(0, depth - 1)
        elif identity(page) != test["page"]:
            depth += 1
        return {"page": page, "inventory": s["inventory"], "depth": depth, "defects": s["defects"]}

    async def report(self, s):
        await self.persist(s)
        return {"remaining": self.budget(s)}

    async def persist(self, s, reason=""):
        self.last = s
        tests, history = s.get("tests", []), s.get("history", [])
        page = s.get("observed") or s.get("page", {})
        data = {"tests": tests, "history": history, "defects": s.get("defects", []),
                "inventory": list(s.get("inventory", {}).values()), "version": self.browser.version,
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
