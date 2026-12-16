"""Investigating a failed run with a model, from its recorded evidence alone.

A LangGraph graph: collect the evidence, ask for suspected causes, and keep only those that cite
evidence that exists. It is held to the same per-request budget, cumulative ledger and deadline as
planning, with tracing off. The model reads only what a throwaway copy with synthetic people
produced, and its answer is text shown as a suspicion: nothing executes it and no result changes.
"""

import asyncio
import logging
from typing import Annotated, Literal, TypedDict

from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context
from pydantic import Field, StringConstraints

from ..app.budget import EXHAUSTED
from ..app.models import Problem, Strict
from ..app.prompt_registry import REGISTRY
from . import diagnostics

log = logging.getLogger("functional_testing")

PROMPT = "investigate_failure"
STAGE = "functional_test_analysis"
EVENTS_SENT = 40
CAUSES_KEPT = 3


class Hypothesis(Strict):
    cause: Annotated[str, StringConstraints(min_length=1, max_length=400)]
    evidence: list[Annotated[str, StringConstraints(max_length=16)]] = Field(default_factory=list, max_length=10)
    confidence: Literal["low", "medium", "high"] = "low"
    next_check: Annotated[str, StringConstraints(max_length=400)] = ""


class Investigation(Strict):
    hypotheses: list[Hypothesis] = Field(default_factory=list, max_length=5)
    explanation: Annotated[str, StringConstraints(max_length=600)] = ""


class State(TypedDict, total=False):
    run: dict
    steps: list
    events: list
    scenario: object
    target: object
    usage: object
    payload: dict
    answer: object
    result: dict


def evidence(run, steps, events, scenario):
    """What is sent: the failure, the events that are not ordinary successes, and the screen."""
    broken = [s for s in steps if s["status"] == "failed"]
    ids = {s["step_id"] for s in broken}
    notable = [e for e in events if e["kind"] != "dom" and (e.get("class") != diagnostics.OK or e.get("step_id") in ids)]
    notable.sort(key=lambda e: (e.get("class") != diagnostics.UNEXPECTED, e.get("step_id") not in ids, e["seq"]))
    screens = [e for e in events if e["kind"] == "dom" and e.get("step_id") in ids][:3]
    criteria = (run.get("scenario_snapshot") or {}).get("criteria") or []
    return {
        "test": scenario.title if scenario else run.get("scenario"),
        "failed_steps": [
            {"title": s["title"], "error": s.get("error", ""),
             "required": [c["text"] for c in criteria if s["step_id"] in c.get("steps", [])]}
            for s in broken
        ],
        "failed_database_checks": [c for c in run.get("checks") or [] if not c["passed"]],
        "events": [
            {"id": diagnostics.evidence_id(e), "kind": e["kind"], "actor": e.get("actor"),
             "during_failed_step": e.get("step_id") in ids, "class": e.get("class"),
             "what": diagnostics.what(e)[:600]}
            for e in notable[:EVENTS_SENT]
        ],
        "rule_findings": diagnostics.findings(run, steps, events, scenario),
        "screens": [
            {key: e.get(key) for key in ("actor", "path", "headings", "dialogs", "messages", "buttons")}
            for e in screens
        ],
    }


class Investigator:
    def __init__(self, planner):
        self.planner = planner  # the same provider, per-request limits and budget as planning
        graph = StateGraph(State)
        graph.add_node("collect", self.collect)
        graph.add_node("ask", self.ask)
        graph.add_node("verify", self.verify)
        graph.add_edge(START, "collect")
        graph.add_edge("collect", "ask")
        graph.add_conditional_edges("ask", lambda s: END if s.get("result") else "verify", ["verify", END])
        graph.add_edge("verify", END)
        self.graph = graph.compile()

    def collect(self, state):
        return {"payload": evidence(state["run"], state["steps"], state["events"], state["scenario"])}

    async def ask(self, state):
        try:
            answer = await self.planner.provider.template(
                state["target"], PROMPT, state["payload"], Investigation, state["usage"], STAGE
            )
        except Problem as exc:
            reason = "budget_exhausted" if exc.category == EXHAUSTED else "model_unavailable"
            return {"result": {"unavailable": exc.message, "reason": reason}}
        return {"answer": answer}

    def verify(self, state):
        """A cause that cites nothing, or anything that was not sent, is dropped."""
        sent = {e["id"] for e in state["payload"]["events"]}
        kept, dropped = [], 0
        for item in state["answer"].hypotheses:
            cited = list(dict.fromkeys(item.evidence))
            if cited and set(cited) <= sent and len(kept) < CAUSES_KEPT:
                kept.append(dict(item.model_dump(), evidence=cited, source="model"))
            else:
                dropped += 1
        return {"result": {"hypotheses": kept, "dropped": dropped, "explanation": state["answer"].explanation}}

    async def investigate(self, run, steps, events, scenario, *, preferences, usage):
        """The verified suspicions, or why there are none. Never raises for anything about the model."""
        state = {"run": run, "steps": steps, "events": events, "scenario": scenario, "usage": usage}
        try:
            state["target"] = self.planner.target(preferences)
            with tracing_context(enabled=False):
                done = await asyncio.wait_for(
                    self.graph.ainvoke(state, {"recursion_limit": 8}),
                    self.planner.cfg.functional_tests_plan_timeout_seconds,
                )
            result = done["result"]
        except TimeoutError:
            result = {"unavailable": "The investigation took longer than its time limit.", "reason": "timed_out"}
        except Problem as exc:
            result = {"unavailable": exc.message, "reason": "model_unavailable"}
        except Exception as exc:
            log.warning("failure investigation failed: %s", type(exc).__name__)
            result = {"unavailable": "The investigation failed. See the server log.", "reason": "model_unavailable"}
        records = usage.records
        totals = usage.totals()
        return {
            "hypotheses": [], "dropped": 0, "explanation": "", "unavailable": "", "reason": "", **result,
            "model": records[-1].get("model") if records else None,
            "requests": sum(r.get("attempts", 0) for r in records),
            "tokens": totals["total_tokens"],
            "cost_usd": totals["estimated_cost_usd"],
            "prompt_version": REGISTRY[PROMPT].version,
        }
